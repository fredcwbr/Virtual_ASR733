"""Core TI Silent 700 Model 733 ASR Data Bus & Controller Engine.

Implements:
- 4-device LINE/OFF/LOCAL routing bus (KEYBOARD, PLAYBACK, RECORD, PRINTER)
- Master ON-LINE/OFF switch and FULL/HALF duplex rules (Manual 959227-9701)
- Dual cassette transports with RECORD/PLAYBACK role interlock
- 86-byte Record Buffer with TAPE <- / -> editing, CHARACTER 8-bit LED readout,
  PRINT buffer inspection, ERASE buffer, and Erase Tape
- Playback Controller (CONT START/STOP, BLOCK FWD, BLOCK REV, CHAR FWD) with
  selectable baud pacing (110, 150, 300, 1200, or MAX)
- TAPE FORMAT switching between CONT (Continuous/Binary) and LF (LF-delimited)
- Remote Device Control (RDC/ADC: DC1-DC4 & DLE 1..8, :, ;, < status byte)
  per Model 980 / 733 User's Guide 943009-9701 Section 4.3.
"""

from __future__ import annotations

from enum import Enum
import threading
import time
from typing import Callable, Optional

from .cassette import (
    BLOCK_SIZE,
    LineDelimiter,
    TapeCassette,
    TapeFormat,
    TapeTransport,
)
from .transport import BaseTransport, TransportConfig, create_transport


class DeviceMode(str, Enum):
    LINE = "LINE"
    OFF = "OFF"
    LOCAL = "LOCAL"


class DuplexMode(str, Enum):
    FULL = "FULL"
    HALF = "HALF"


# USASCII Control Codes used by ASR 733 RDC/ADC
DLE = 0x10
DC1 = 0x11  # Playback On / Keyboard Off
DC2 = 0x12  # Record On / Printer Off
DC3 = 0x13  # Playback Off / Keyboard On
DC4 = 0x14  # Record Off / Printer On


class ASR733Engine:
    """Thread-safe functional emulation of the TI Silent 700 Model 733 ASR."""

    def __init__(self) -> None:
        self._lock = threading.RLock()

        # Power & Master On-Line switches
        self.power_on: bool = True
        self.online_switch: bool = True
        self.duplex: DuplexMode = DuplexMode.FULL
        self.baud_rate: int = 300  # 110, 150, 300, 1200, or 0 for MAX speed
        self.line_feed_spacing: int = 1  # 1 = single, 2 = double
        self.answerback: str = "TI 733 ASR\r\n"

        # Remote Device Control (RDC / ADC) switches
        self.rdc_enabled: bool = True
        self.adc_enabled: bool = True
        self.ignore_nul_fill: bool = False
        self._rdc_dle_pending: bool = False
        self._rdc_printer_suppressed: bool = False
        self._rdc_keyboard_suppressed: bool = False

        # Bottom-row Device Function switches (LINE / OFF / LOCAL)
        self.keyboard_mode: DeviceMode = DeviceMode.LOCAL
        self.playback_mode: DeviceMode = DeviceMode.LOCAL
        self.record_mode: DeviceMode = DeviceMode.LOCAL
        self.printer_mode: DeviceMode = DeviceMode.LOCAL

        # Dual cassette transports (1 and 2)
        self.cassettes = {
            1: TapeTransport(1),
            2: TapeTransport(2),
        }
        # Default: Cassette 1 = PLAYBACK, Cassette 2 = RECORD
        self.playback_unit: int = 1
        self.record_unit: int = 2

        # Tape Format (CONT = Continuous/Binary, LF = LF-delimited Line format)
        self.tape_format: TapeFormat = TapeFormat.LF
        self.line_delimiter: LineDelimiter = LineDelimiter.LF

        # Playback controller state
        self.playback_on: bool = False
        self.playback_continuous: bool = False
        self.playback_error: bool = False
        self.playback_buffer: bytearray = bytearray()
        self.playback_buf_pos: int = 0
        self._playback_stop_event = threading.Event()
        self._playback_thread: Optional[threading.Thread] = None

        # Record controller state (86-byte record buffer)
        self.record_on: bool = False
        self.record_buffer: bytearray = bytearray()
        self.record_cursor: int = 0  # index of next write position (0..86)
        self.last_char_byte: int = 0x00  # displayed on CHARACTER 8-LED bar

        # External transport
        self.transport: Optional[BaseTransport] = None
        self.transport_status: str = "Disconnected"
        self.transport_connected: bool = False
        self.tx_bytes: int = 0
        self.rx_bytes: int = 0

        # Callbacks (invoked from worker or UI thread)
        self.on_print: Optional[Callable[[bytes], None]] = None
        self.on_state_change: Optional[Callable[[], None]] = None
        self.on_log: Optional[Callable[[str], None]] = None
        self.on_tx_activity: Optional[Callable[[bytes], None]] = None
        self.on_rx_activity: Optional[Callable[[bytes], None]] = None

        # Insert two fresh blank cassettes on power-up so user can start right away
        self.cassettes[1].insert_cassette(
            TapeCassette(name="Cassette 1 (Blank)", tape_format=self.tape_format),
            auto_load=True,
        )
        self.cassettes[2].insert_cassette(
            TapeCassette(name="Cassette 2 (Blank)", tape_format=self.tape_format),
            auto_load=True,
        )

    # ------------------------------------------------------------------
    # Internal notification helpers
    # ------------------------------------------------------------------
    def _notify_state(self) -> None:
        if self.on_state_change:
            try:
                self.on_state_change()
            except Exception:
                pass

    def _log(self, msg: str) -> None:
        if self.on_log:
            try:
                self.on_log(msg)
            except Exception:
                pass

    def _emit_print(self, data: bytes) -> None:
        if data and self.on_print:
            try:
                self.on_print(data)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Effective Device Routing (Sec 4-3.1.3 & Sec 4-3.2)
    # ------------------------------------------------------------------
    def effective_mode(self, device: str) -> DeviceMode:
        """Return effective mode taking master ON-LINE/OFF switch into account."""
        raw = getattr(self, f"{device}_mode")
        if not self.power_on:
            return DeviceMode.OFF
        if self.online_switch:
            return raw
        # When ON-LINE/OFF switch is OFF (Sec 4-3.2):
        # KEYBOARD and PRINTER in LINE become LOCAL; PLAYBACK and RECORD in LINE become OFF.
        if raw is DeviceMode.LINE:
            if device in ("keyboard", "printer"):
                return DeviceMode.LOCAL
            return DeviceMode.OFF
        return raw

    def get_playback_transport(self) -> TapeTransport:
        return self.cassettes[self.playback_unit]

    def get_record_transport(self) -> TapeTransport:
        return self.cassettes[self.record_unit]

    def is_unit_ready(self, unit_id: int) -> bool:
        if not self.power_on:
            return False
        t = self.cassettes[unit_id]
        if unit_id == self.record_unit:
            enabled = self.effective_mode("record") is not DeviceMode.OFF
            return t.is_ready(is_record_role=True, mode_enabled=enabled)
        enabled = self.effective_mode("playback") is not DeviceMode.OFF
        return t.is_ready(is_record_role=False, mode_enabled=enabled)

    # ------------------------------------------------------------------
    # Master / Switch Panel Controls
    # ------------------------------------------------------------------
    def set_power(self, on: bool) -> None:
        with self._lock:
            self.power_on = bool(on)
            if not self.power_on:
                self.playback_stop()
                self.record_off(flush=False)
                self._rdc_dle_pending = False
                self._rdc_printer_suppressed = False
                self._rdc_keyboard_suppressed = False
        self._notify_state()

    def set_online_switch(self, online: bool) -> None:
        with self._lock:
            self.online_switch = bool(online)
            if self.transport and self.transport.connected:
                self.transport.set_dtr(self.online_switch)
            # If playback/record were LINE and we went OFF-LINE, halt them
            if not self.online_switch:
                if self.playback_mode is DeviceMode.LINE and self.playback_on:
                    self.playback_stop()
                if self.record_mode is DeviceMode.LINE and self.record_on:
                    self.record_off(flush=True)
        self._notify_state()

    def set_device_mode(self, device: str, mode: DeviceMode) -> None:
        if device not in ("keyboard", "playback", "record", "printer"):
            raise ValueError(f"Unknown device: {device}")
        with self._lock:
            setattr(self, f"{device}_mode", mode)
            if device == "playback" and self.effective_mode("playback") is DeviceMode.OFF:
                self.playback_stop()
            if device == "record" and self.effective_mode("record") is DeviceMode.OFF:
                self.record_off(flush=True)
        self._notify_state()

    def set_duplex(self, duplex: DuplexMode) -> None:
        with self._lock:
            self.duplex = duplex
        self._notify_state()

    def set_baud_rate(self, baud: int) -> None:
        with self._lock:
            self.baud_rate = int(baud)
        self._notify_state()

    def set_ignore_nul_fill(self, enabled: bool) -> None:
        """Enable/disable ignoring 0x00 NUL timing-fill bytes (e.g. TI DX10 DSR733 3-NUL pacing)."""
        with self._lock:
            self.ignore_nul_fill = bool(enabled)
            self._log(
                f"NUL timing-fill filter {'ENABLED (DX10/30cps pacing)' if self.ignore_nul_fill else 'DISABLED'}."
            )
        self._notify_state()

    def set_tape_format(self, fmt: TapeFormat, reframe_loaded: bool = True) -> None:
        """Switch TAPE FORMAT between CONT (Continuous/Binary) and LF (LF-delimited)."""
        with self._lock:
            self.tape_format = fmt
            if reframe_loaded:
                for unit_id, tr in self.cassettes.items():
                    if tr.inserted and tr.cassette is not None:
                        # Only reframe when idle at BOT or not actively recording/playing
                        is_busy = (unit_id == self.playback_unit and self.playback_on) or (
                            unit_id == self.record_unit and self.record_on
                        )
                        if not is_busy:
                            was_at_bot_leader = tr.at_bot_leader
                            tr.cassette.reframe(fmt, self.line_delimiter)
                            tr.block_index = min(tr.block_index, len(tr.cassette.blocks))
                            tr.at_bot_leader = was_at_bot_leader
                            if tr.block_index < len(tr.cassette.blocks):
                                tr.at_eot_leader = False
            self._log(
                f"TAPE FORMAT set to {'CONT (Binary 8-bit)' if fmt is TapeFormat.CONT else f'LF-Delimited ({self.line_delimiter.value})'}"
            )
        self._notify_state()

    def set_line_delimiter(self, delimiter: LineDelimiter) -> None:
        with self._lock:
            self.line_delimiter = delimiter
            if self.tape_format is TapeFormat.LF:
                self.set_tape_format(TapeFormat.LF, reframe_loaded=True)
        self._notify_state()

    def set_cassette_roles(self, playback_unit: int) -> bool:
        """Assign playback_unit (1 or 2); the other cassette becomes RECORD.

        Per Sec 4-10.3: inhibited while RECORD CONTROL or PLAYBACK CONTROL is ON.
        """
        if playback_unit not in (1, 2):
            return False
        with self._lock:
            if self.record_on or self.playback_on:
                self._log("Role switch inhibited while RECORD or PLAYBACK is ON.")
                return False
            self.playback_unit = playback_unit
            self.record_unit = 2 if playback_unit == 1 else 1
            self.playback_buffer.clear()
            self.playback_buf_pos = 0
            self.playback_error = False
            self._log(
                f"Cassette roles: C{self.playback_unit}=PLAYBACK, C{self.record_unit}=RECORD"
            )
        self._notify_state()
        return True

    def toggle_cassette_roles(self) -> bool:
        return self.set_cassette_roles(2 if self.playback_unit == 1 else 1)

    # ------------------------------------------------------------------
    # Cassette File Load / Save / Eject / Motion Controls
    # ------------------------------------------------------------------
    def load_file_to_cassette(
        self,
        unit_id: int,
        filepath: str,
        write_enabled: bool = True,
    ) -> TapeCassette:
        with self._lock:
            if unit_id == self.playback_unit and self.playback_on:
                self.playback_stop()
            if unit_id == self.record_unit and self.record_on:
                self.record_off(flush=False)
            cass = TapeCassette.from_file(
                filepath,
                tape_format=self.tape_format,
                delimiter=self.line_delimiter,
                write_enabled=write_enabled,
            )
            self.cassettes[unit_id].insert_cassette(cass, auto_load=True)
            if unit_id == self.playback_unit:
                self.playback_buffer.clear()
                self.playback_buf_pos = 0
                self.playback_error = False
            self._log(
                f"Loaded Cassette {unit_id}: {cass.filepath} "
                f"({cass.total_bytes()} bytes, {len(cass.blocks)} blocks, {self.tape_format.value})"
            )
        self._notify_state()
        return cass

    def new_blank_cassette(self, unit_id: int, name: Optional[str] = None) -> TapeCassette:
        with self._lock:
            if unit_id == self.playback_unit and self.playback_on:
                self.playback_stop()
            if unit_id == self.record_unit and self.record_on:
                self.record_off(flush=False)
            cass = TapeCassette(
                name=name or f"Cassette {unit_id} (Blank)",
                tape_format=self.tape_format,
                delimiter=self.line_delimiter,
                write_enabled=True,
            )
            self.cassettes[unit_id].insert_cassette(cass, auto_load=True)
            if unit_id == self.playback_unit:
                self.playback_buffer.clear()
                self.playback_buf_pos = 0
            self._log(f"Inserted blank cassette into Cassette {unit_id}.")
        self._notify_state()
        return cass

    def save_cassette_to_file(
        self,
        unit_id: int,
        filepath: Optional[str] = None,
        flush_record_buffer: bool = True,
    ) -> str:
        with self._lock:
            tr = self.cassettes[unit_id]
            if not tr.inserted or tr.cassette is None:
                raise RuntimeError(f"No cassette inserted in transport {unit_id}.")
            if flush_record_buffer and unit_id == self.record_unit and self.record_buffer:
                self._flush_record_buffer()
            saved_path = tr.cassette.save_to_file(filepath)
            self._log(
                f"Saved Cassette {unit_id} -> {saved_path} "
                f"({tr.cassette.total_bytes()} bytes, {len(tr.cassette.blocks)} blocks)"
            )
        self._notify_state()
        return saved_path

    def eject_cassette(self, unit_id: int) -> None:
        with self._lock:
            if unit_id == self.playback_unit and self.playback_on:
                self.playback_stop()
            if unit_id == self.record_unit and self.record_on:
                self.record_off(flush=True)
            self.cassettes[unit_id].eject_cassette()
            self._log(f"Ejected Cassette {unit_id}.")
        self._notify_state()

    def set_write_enabled(self, unit_id: int, enabled: bool) -> None:
        with self._lock:
            tr = self.cassettes[unit_id]
            if tr.cassette is not None:
                tr.cassette.write_enabled = bool(enabled)
                if not enabled and unit_id == self.record_unit and self.record_on:
                    self.record_off(flush=False)
                self._log(
                    f"Cassette {unit_id} write tab: {'ENABLED' if enabled else 'WRITE-PROTECTED'}"
                )
        self._notify_state()

    def cassette_rewind(self, unit_id: int) -> bool:
        with self._lock:
            if (unit_id == self.record_unit and self.record_on) or (
                unit_id == self.playback_unit and self.playback_on
            ):
                self._log(f"Cassette {unit_id} REWIND inhibited while active.")
                return False
            ok = self.cassettes[unit_id].rewind()
            if ok and unit_id == self.playback_unit:
                self.playback_buffer.clear()
                self.playback_buf_pos = 0
                self.playback_error = False
            if ok:
                self._log(f"Cassette {unit_id} rewound to BOT clear leader (END).")
        self._notify_state()
        return ok

    def cassette_load_ff(self, unit_id: int) -> str:
        with self._lock:
            if (unit_id == self.record_unit and self.record_on) or (
                unit_id == self.playback_unit and self.playback_on
            ):
                self._log(f"Cassette {unit_id} LOAD/FF inhibited while active.")
                return "INHIBITED"
            res = self.cassettes[unit_id].load_or_ff(
                is_record_role=(unit_id == self.record_unit)
            )
            if res == "LOADED":
                if unit_id == self.playback_unit:
                    self.playback_buffer.clear()
                    self.playback_buf_pos = 0
                self._log(f"Cassette {unit_id} LOADED at BOT (READY).")
            elif res == "FAST_FORWARD_EOT":
                self._log(f"Cassette {unit_id} fast-forwarded to EOT (END).")
            elif res == "WRITE_PROTECTED":
                self._log(f"Cassette {unit_id} LOAD inhibited: write-protected.")
        self._notify_state()
        return res

    def cassette_stop(self, unit_id: int) -> None:
        with self._lock:
            self.cassettes[unit_id].stop_motion()
        self._notify_state()

    # ------------------------------------------------------------------
    # Record Controller (Middle Row Right)
    # ------------------------------------------------------------------
    def record_set_on(self) -> bool:
        with self._lock:
            if not self.is_unit_ready(self.record_unit):
                self._log(
                    f"RECORD ON inhibited: Cassette {self.record_unit} is not READY."
                )
                return False
            self.record_on = True
            self.get_record_transport().motion = "RECORD"
            self._log(f"RECORD CONTROL ON (Cassette {self.record_unit}).")
        self._notify_state()
        return True

    def record_off(self, flush: bool = True) -> None:
        with self._lock:
            if flush and self.record_buffer:
                self._flush_record_buffer()
            self.record_on = False
            tr = self.get_record_transport()
            if tr.motion == "RECORD":
                tr.motion = "IDLE"
        self._notify_state()

    def _flush_record_buffer(self) -> bool:
        tr = self.get_record_transport()
        if not self.record_buffer:
            return False
        ok = tr.write_block(bytes(self.record_buffer))
        self.record_buffer.clear()
        self.record_cursor = 0
        if not ok:
            self.record_on = False
            self._log(f"Cassette {self.record_unit} write failed or reached EOT.")
        return ok

    def _record_receive_byte(self, byte_val: int) -> None:
        """Accept a byte into the 86-byte record buffer and flush when triggered."""
        if not self.record_on:
            return
        if not self.is_unit_ready(self.record_unit):
            self.record_on = False
            return

        b = byte_val & 0xFF
        if self.record_cursor < len(self.record_buffer):
            self.record_buffer[self.record_cursor] = b
        else:
            self.record_buffer.append(b)
        self.record_cursor += 1
        self.last_char_byte = b

        # Check block termination trigger (Sec 4-5.4 & B-13.1)
        should_flush = False
        if len(self.record_buffer) >= BLOCK_SIZE:
            should_flush = True
        elif self.tape_format is TapeFormat.LF:
            delim = self.line_delimiter.bytes_value
            if len(self.record_buffer) >= len(delim) and bytes(
                self.record_buffer[-len(delim) :]
            ) == delim:
                should_flush = True

        if should_flush:
            self._flush_record_buffer()

    def record_print_buffer(self) -> bool:
        """PRINT button (Sec 4-5.5): print current record buffer to local printer."""
        with self._lock:
            if (
                self.effective_mode("record") is not DeviceMode.LOCAL
                or self.effective_mode("printer") is not DeviceMode.LOCAL
            ):
                self._log("RECORD PRINT requires RECORD and PRINTER in LOCAL.")
                return False
            data = bytes(self.record_buffer)
            if data:
                self._emit_print(data)
            self._log(f"Printed record buffer ({len(data)} bytes).")
        self._notify_state()
        return True

    def record_erase_buffer(self) -> None:
        """ERASE button (Sec 4-5.6): clear record buffer without modifying tape."""
        with self._lock:
            self.record_buffer.clear()
            self.record_cursor = 0
            self.last_char_byte = 0x00
            self._log("Record buffer erased.")
        self._notify_state()

    def record_erase_tape(self) -> bool:
        """ERASE + OFF sequence (Sec 4-7): erase entire record cassette."""
        with self._lock:
            tr = self.get_record_transport()
            if self.record_on:
                self.record_off(flush=False)
            self.record_buffer.clear()
            self.record_cursor = 0
            ok = tr.erase_all()
            if ok:
                self._log(f"Cassette {self.record_unit} erased (now at END).")
            else:
                self._log(
                    f"Erase inhibited: Cassette {self.record_unit} not ready or write-protected."
                )
        self._notify_state()
        return ok

    def tape_edit_backspace(self) -> bool:
        """TAPE <- key (Sec 4-3.3 & 4-5.8): step backward in record buffer."""
        with self._lock:
            if self.record_cursor > 0:
                self.record_cursor -= 1
                self.last_char_byte = (
                    self.record_buffer[self.record_cursor - 1]
                    if self.record_cursor > 0
                    else 0x00
                )
                self._notify_state()
                return True
            return False

    def tape_edit_forward(self) -> bool:
        """TAPE -> key (Sec 4-3.3 & 4-5.8): step forward in record buffer."""
        with self._lock:
            if self.record_cursor < len(self.record_buffer):
                self.record_cursor += 1
                self.last_char_byte = self.record_buffer[self.record_cursor - 1]
                self._notify_state()
                return True
            return False

    # ------------------------------------------------------------------
    # Playback Controller (Middle Row Left)
    # ------------------------------------------------------------------
    def _char_delay_seconds(self) -> float:
        if self.baud_rate <= 0:
            return 0.0
        # 10 bits per character (1 start + 8 data + 1 stop; 11 at 110 baud)
        bits = 11.0 if self.baud_rate == 110 else 10.0
        return bits / float(self.baud_rate)

    def _emit_playback_byte(self, byte_val: int) -> bool:
        """Route one byte from playback cassette through the ASR bus.

        Returns False if DC3 halted playback.
        """
        b = byte_val & 0xFF
        raw = bytes([b])
        mode = self.effective_mode("playback")

        # ADC DC3 on playback tape halts playback (User's Guide 4.3.1.1)
        stop_after = (
            self.rdc_enabled
            and self.adc_enabled
            and self.tape_format is not TapeFormat.CONT
            and b == DC3
        )

        if mode is DeviceMode.LOCAL:
            self._route_local_bus(raw, source="playback")
        elif mode is DeviceMode.LINE:
            self._transmit_to_line(raw)
            if self.duplex is DuplexMode.HALF:
                self._route_line_rx_to_local_devices(raw, from_local_tx=True)

        return not stop_after

    def _ensure_playback_buffer(self) -> bool:
        """Load next block from playback cassette into playback_buffer if empty."""
        if self.playback_buf_pos < len(self.playback_buffer):
            return True
        tr = self.get_playback_transport()
        blk = tr.read_next_block()
        if blk is None:
            self.playback_buffer.clear()
            self.playback_buf_pos = 0
            return False
        self.playback_buffer = bytearray(blk)
        self.playback_buf_pos = 0
        return True

    def playback_cont_start(self) -> bool:
        """CONT START switch (Sec 4-6.2): start continuous playback."""
        with self._lock:
            if not self.is_unit_ready(self.playback_unit):
                self._log(
                    f"PLAYBACK START inhibited: Cassette {self.playback_unit} not READY."
                )
                return False
            if self.playback_on:
                return True
            self.playback_error = False
            self.playback_on = True
            self.playback_continuous = True
            self.get_playback_transport().motion = "PLAY"
            self._playback_stop_event.clear()
            self._playback_thread = threading.Thread(
                target=self._playback_worker, args=(True,), daemon=True
            )
            self._playback_thread.start()
            self._log(f"PLAYBACK CONT START (Cassette {self.playback_unit}).")
        self._notify_state()
        return True

    def playback_block_fwd(self) -> bool:
        """BLOCK FWD switch (Sec 4-6.3): play next block (or remainder) and stop."""
        with self._lock:
            if not self.is_unit_ready(self.playback_unit):
                self._log(
                    f"BLOCK FWD inhibited: Cassette {self.playback_unit} not READY."
                )
                return False
            if self.playback_on:
                return False
            self.playback_error = False
            self.playback_on = True
            self.playback_continuous = False
            self.get_playback_transport().motion = "PLAY"
            self._playback_stop_event.clear()
            self._playback_thread = threading.Thread(
                target=self._playback_worker, args=(False,), daemon=True
            )
            self._playback_thread.start()
            self._log(f"PLAYBACK BLOCK FWD (Cassette {self.playback_unit}).")
        self._notify_state()
        return True

    def playback_block_rev(self) -> bool:
        """BLOCK REV switch (Sec 4-6.3): back up one block and clear buffer."""
        with self._lock:
            if self.playback_on:
                return False
            tr = self.get_playback_transport()
            self.playback_buffer.clear()
            self.playback_buf_pos = 0
            self.playback_error = False
            ok = tr.step_block_reverse()
            if ok:
                self._log(
                    f"Cassette {self.playback_unit} BLOCK REV -> block {tr.block_index}."
                )
        self._notify_state()
        return ok

    def playback_char_fwd(self) -> Optional[int]:
        """CHAR FWD switch (Sec 4-6.4): step out one character from playback buffer."""
        with self._lock:
            if self.playback_on or not self.is_unit_ready(self.playback_unit):
                return None
            if not self._ensure_playback_buffer():
                self._notify_state()
                return None
            b = self.playback_buffer[self.playback_buf_pos]
            self.playback_buf_pos += 1
            self.last_char_byte = b
            self._emit_playback_byte(b)
        self._notify_state()
        return b

    def playback_stop(self) -> None:
        """STOP switch (Sec 4-6.2): halt continuous or block playback."""
        self._playback_stop_event.set()
        thr = self._playback_thread
        if thr is not None and thr.is_alive() and thr is not threading.current_thread():
            thr.join(timeout=1.0)
        with self._lock:
            self.playback_on = False
            self.playback_continuous = False
            self._playback_thread = None
            tr = self.get_playback_transport()
            if tr.motion == "PLAY":
                tr.motion = "IDLE"
        self._notify_state()

    def _playback_worker(self, continuous: bool) -> None:
        try:
            while not self._playback_stop_event.is_set():
                with self._lock:
                    if not self.is_unit_ready(self.playback_unit):
                        break
                    if not self._ensure_playback_buffer():
                        break
                    b = self.playback_buffer[self.playback_buf_pos]
                    self.playback_buf_pos += 1
                    block_done = self.playback_buf_pos >= len(self.playback_buffer)
                    keep_going = self._emit_playback_byte(b)
                    delay = self._char_delay_seconds()

                if not keep_going:
                    break
                if not continuous and block_done:
                    break

                if delay > 0:
                    # Wait interruptibly so STOP responds immediately
                    if self._playback_stop_event.wait(delay):
                        break
                elif block_done:
                    # Brief yield in MAX speed mode so UI stays responsive
                    time.sleep(0.0005)
        finally:
            with self._lock:
                self.playback_on = False
                self.playback_continuous = False
                tr = self.get_playback_transport()
                if tr.motion == "PLAY":
                    tr.motion = "IDLE"
            self._notify_state()

    # ------------------------------------------------------------------
    # Data Bus Routing (Keyboard, Local Loop, Line TX / RX)
    # ------------------------------------------------------------------
    def _route_local_bus(self, data: bytes, source: str) -> None:
        """Send bytes to LOCAL-connected sinks (PRINTER and RECORD)."""
        if self.effective_mode("printer") is DeviceMode.LOCAL and not self._rdc_printer_suppressed:
            self._emit_print(data)
        if self.effective_mode("record") is DeviceMode.LOCAL and self.record_on:
            for b in data:
                self._record_receive_byte(b)

    def _route_line_rx_to_local_devices(
        self,
        data: bytes,
        from_local_tx: bool = False,
    ) -> None:
        """Process incoming LINE bytes (and optional RDC/ADC sequences)."""
        for b in data:
            if not from_local_tx and self._handle_rdc_byte(b):
                continue
            if (
                self.effective_mode("printer") is DeviceMode.LINE
                and not self._rdc_printer_suppressed
            ):
                self._emit_print(bytes([b]))
            if self.effective_mode("record") is DeviceMode.LINE and self.record_on:
                self._record_receive_byte(b)

    def _transmit_to_line(self, data: bytes) -> None:
        if not data:
            return
        self.tx_bytes += len(data)
        if self.on_tx_activity:
            try:
                self.on_tx_activity(data)
            except Exception:
                pass
        if self.transport and self.transport.connected:
            try:
                self.transport.write(data)
            except Exception as exc:
                self._log(f"Line TX error: {exc}")

    def send_keyboard_bytes(self, data: bytes) -> None:
        """Accept bytes typed on the ASR 733 keyboard."""
        if not data:
            return
        with self._lock:
            if not self.power_on or self._rdc_keyboard_suppressed:
                return
            mode = self.effective_mode("keyboard")
            if mode is DeviceMode.OFF:
                return
            if mode is DeviceMode.LOCAL:
                self._route_local_bus(data, source="keyboard")
            elif mode is DeviceMode.LINE:
                self._transmit_to_line(data)
                if self.duplex is DuplexMode.HALF:
                    self._route_line_rx_to_local_devices(data, from_local_tx=True)
        self._notify_state()

    def send_here_is(self) -> None:
        """HERE IS key (Sec 4-3.3): transmit answer-back string on line."""
        with self._lock:
            if self.power_on and self.online_switch:
                raw = self.answerback.encode("ascii", errors="ignore")
                self._transmit_to_line(raw)
                if self.duplex is DuplexMode.HALF:
                    self._route_line_rx_to_local_devices(raw, from_local_tx=True)
                self._log(f"HERE IS transmitted ({len(raw)} bytes).")
        self._notify_state()

    def send_break(self) -> None:
        with self._lock:
            if self.transport and self.transport.connected:
                self.transport.send_break()
                self._log("BREAK signal sent.")

    def paper_advance(self) -> None:
        """PAPER ADV key (Sec 5-1): advance local paper without transmitting."""
        self._emit_print(b"\r\n")

    def on_line_bytes_received(self, data: bytes) -> None:
        """Entry point for bytes received from PTY / TTY / Telnet transport."""
        if not data:
            return
        with self._lock:
            self.rx_bytes += len(data)
            if self.on_rx_activity:
                try:
                    self.on_rx_activity(data)
                except Exception:
                    pass
            if not self.power_on or not self.online_switch:
                return
            self._route_line_rx_to_local_devices(data, from_local_tx=False)
        self._notify_state()

    # ------------------------------------------------------------------
    # Remote Device Control (RDC / ADC) — User's Guide Sec 4.3
    # ------------------------------------------------------------------
    def build_status_byte(self) -> int:
        """Build 7-bit + BIAS 1 status character per Figure 4-5 (943009-9701)."""
        # Bit 1 (0x01): PLYBK RDY (playback cassette ready & in LINE)
        plybk_rdy = (
            self.effective_mode("playback") is DeviceMode.LINE
            and self.is_unit_ready(self.playback_unit)
        )
        # Bit 2 (0x02): PLYBK ERR
        plybk_err = self.playback_error
        # Bit 3 (0x04): BOEO1 (Cassette 1 on clear leader)
        boeo1 = self.cassettes[1].end_lamp
        # Bit 4 (0x08): BOEO2 (Cassette 2 on clear leader)
        boeo2 = self.cassettes[2].end_lamp
        # Bit 5 (0x10): RCRD RDY (record cassette ready & in LINE)
        rcrd_rdy = (
            self.effective_mode("record") is DeviceMode.LINE
            and self.is_unit_ready(self.record_unit)
        )
        # Bit 6 (0x20): PRNTR RDY (printer in LINE and not suppressed by DC2)
        prntr_rdy = (
            self.effective_mode("printer") is DeviceMode.LINE
            and not self._rdc_printer_suppressed
        )
        # Bit 7 (0x40): BIAS 1 (always 1)
        val = 0x40
        if plybk_rdy:
            val |= 0x01
        if plybk_err:
            val |= 0x02
        if boeo1:
            val |= 0x04
        if boeo2:
            val |= 0x08
        if rcrd_rdy:
            val |= 0x10
        if prntr_rdy:
            val |= 0x20
        return val

    def _handle_rdc_byte(self, b: int) -> bool:
        """Intercept RDC/ADC commands when enabled. Returns True if consumed."""
        if not self.rdc_enabled:
            return False
        b7 = b & 0x7F
        # Optional TI DX10 DSR733 / 30 cps timing-fill filter (--nul-fill / --dx10-nul-fill):
        # ignore 0x00 NUL fill bytes in LF/text mode without canceling a pending DLE sequence.
        if self.ignore_nul_fill and self.tape_format is not TapeFormat.CONT and b7 == 0x00:
            return True
        # Per Appendix B-13.4.2 Note 1, binary CONT mode shouldn't decode ADC/RDC
        # unless the user explicitly leaves RDC active during non-binary control.
        if self._rdc_dle_pending:
            self._rdc_dle_pending = False
            ch = chr(b7)
            if ch == "1":
                self.cassette_rewind(1)
            elif ch == "2":
                self.cassette_rewind(2)
            elif ch == "3":
                self.cassette_load_ff(1)
            elif ch == "4":
                self.cassette_load_ff(2)
            elif ch == "5":
                self.set_cassette_roles(playback_unit=2)  # C1=REC, C2=PLAY
            elif ch == "6":
                self.set_cassette_roles(playback_unit=1)  # C2=REC, C1=PLAY
            elif ch == "7":
                self.playback_block_fwd()
            elif ch == "8":
                self.playback_block_rev()
            elif ch == ":":
                self.adc_enabled = True
                self._log("RDC: ADC enabled (DLE :)")
            elif ch == ";":
                self.adc_enabled = False
                self._log("RDC: ADC disabled (DLE ;)")
            elif ch == "<":
                status = self.build_status_byte()
                self._transmit_to_line(bytes([status]))
                self._log(f"RDC: Status replied 0x{status:02X}")
            return True

        ctrl = b7 if self.ignore_nul_fill else b
        if ctrl == DLE:
            self._rdc_dle_pending = True
            return True

        if not self.adc_enabled:
            return False

        if ctrl == DC1:
            self._rdc_keyboard_suppressed = True
            self.playback_cont_start()
            return True
        if ctrl == DC3:
            self._rdc_keyboard_suppressed = False
            self.playback_stop()
            return True
        if ctrl == DC2:
            self._rdc_printer_suppressed = True
            self.record_set_on()
            return True
        if ctrl == DC4:
            self._rdc_printer_suppressed = False
            self.record_off(flush=False)
            return True

        return False

    # ------------------------------------------------------------------
    # Transport Management API (Named PTY / Real TTY / Telnet)
    # ------------------------------------------------------------------
    def connect(self, config: TransportConfig) -> str:
        """Connect the ASR 733 line interface to PTY, TTY, or Telnet."""
        self.disconnect()
        tr = create_transport(
            config,
            on_data=self.on_line_bytes_received,
            on_status=self._on_transport_status,
        )
        info = tr.open()
        with self._lock:
            self.transport = tr
            self.transport_status = info
            self.transport_connected = True
            tr.set_dtr(self.online_switch)
            self._log(f"Connected: {info}")
        self._notify_state()
        return info

    def _on_transport_status(self, message: str, connected: bool) -> None:
        with self._lock:
            self.transport_status = message
            self.transport_connected = connected
        self._notify_state()

    def disconnect(self) -> None:
        with self._lock:
            tr = self.transport
            self.transport = None
            self.transport_connected = False
            self.transport_status = "Disconnected"
        if tr is not None:
            tr.close()
            self._log("Transport disconnected.")
        self._notify_state()

    def shutdown(self) -> None:
        """Cleanly stop playback threads and close any active PTY/TTY/Telnet."""
        self.playback_stop()
        self.record_off(flush=False)
        self.disconnect()
