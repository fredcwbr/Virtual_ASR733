"""Automated tests for the TI Silent 700 Model 733 ASR emulator."""

from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest

from asr733_emu.cassette import BLOCK_SIZE, LineDelimiter, TapeCassette, TapeFormat
from asr733_emu.engine import ASR733Engine, DC1, DC2, DC3, DC4, DLE, DeviceMode, DuplexMode
from asr733_emu.transport import (
    NamedPTYTransport,
    SerialTTYTransport,
    TelnetClientTransport,
    TelnetCodec,
    TelnetServerTransport,
    TransportConfig,
)


class TestCassetteFormats(unittest.TestCase):
    def test_lf_delimited_and_cont_binary_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # 1. LF-delimited text file
            txt_path = os.path.join(tmp, "sample.txt")
            src_text = b"LINE ONE\nLINE TWO\nLINE THREE\n"
            with open(txt_path, "wb") as f:
                f.write(src_text)

            cass = TapeCassette.from_file(txt_path, tape_format=TapeFormat.LF)
            self.assertEqual(len(cass.blocks), 3)
            self.assertEqual(bytes(cass.blocks[0]), b"LINE ONE\n")
            self.assertEqual(bytes(cass.blocks[1]), b"LINE TWO\n")
            self.assertEqual(bytes(cass.blocks[2]), b"LINE THREE\n")
            self.assertEqual(cass.to_bytes(), src_text)

            # Switch to CONT binary and back to LF without data loss
            cass.reframe(TapeFormat.CONT)
            self.assertEqual(len(cass.blocks), 1)
            self.assertEqual(cass.to_bytes(), src_text)
            cass.reframe(TapeFormat.LF)
            self.assertEqual(len(cass.blocks), 3)

            # 2. Pure binary file (all 256 byte values 0x00..0xFF)
            bin_path = os.path.join(tmp, "allbytes.bin")
            raw_bin = bytes(range(256))
            with open(bin_path, "wb") as f:
                f.write(raw_bin)

            bcass = TapeCassette.from_file(bin_path, tape_format=TapeFormat.CONT)
            # 256 bytes / 86 bytes per block = 3 blocks (86 + 86 + 84)
            self.assertEqual([len(b) for b in bcass.blocks], [BLOCK_SIZE, BLOCK_SIZE, 256 - 2 * BLOCK_SIZE])
            self.assertEqual(bcass.to_bytes(), raw_bin)

            out_path = os.path.join(tmp, "saved.bin")
            bcass.save_to_file(out_path)
            with open(out_path, "rb") as f:
                self.assertEqual(f.read(), raw_bin)


class TestASR733Engine(unittest.TestCase):
    def test_local_keyboard_record_edit_and_playback_lf(self) -> None:
        eng = ASR733Engine()
        eng.set_baud_rate(0)  # MAX speed for test
        eng.set_tape_format(TapeFormat.LF)
        eng.set_device_mode("keyboard", DeviceMode.LOCAL)
        eng.set_device_mode("record", DeviceMode.LOCAL)
        eng.set_device_mode("printer", DeviceMode.LOCAL)
        eng.set_device_mode("playback", DeviceMode.OFF)

        printed = bytearray()
        eng.on_print = lambda d: printed.extend(d)

        # Record onto Cassette 2 (default record unit)
        self.assertTrue(eng.record_set_on())
        eng.send_keyboard_bytes(b"12X4")
        # Edit 'X' -> '3' using TAPE <- (Sec 4-5.8)
        self.assertTrue(eng.tape_edit_backspace())  # cursor now at '4'
        self.assertTrue(eng.tape_edit_backspace())  # cursor now at 'X'
        eng.send_keyboard_bytes(b"3")               # overwrite 'X' with '3'
        self.assertTrue(eng.tape_edit_forward())    # advance past '4'
        eng.send_keyboard_bytes(b"\n")              # LF terminates block
        eng.send_keyboard_bytes(b"SECOND LINE\n")
        eng.record_off(flush=True)

        c2 = eng.cassettes[2].cassette
        self.assertIsNotNone(c2)
        self.assertEqual(len(c2.blocks), 2)
        self.assertEqual(bytes(c2.blocks[0]), b"1234\n")
        self.assertEqual(bytes(c2.blocks[1]), b"SECOND LINE\n")

        # Swap Cassette 2 to PLAYBACK, rewind & load, play back one block at a time
        self.assertTrue(eng.set_cassette_roles(playback_unit=2))
        self.assertTrue(eng.cassette_rewind(2))
        self.assertTrue(eng.cassettes[2].end_lamp)
        self.assertEqual(eng.cassette_load_ff(2), "LOADED")
        self.assertFalse(eng.cassettes[2].end_lamp)

        eng.set_device_mode("playback", DeviceMode.LOCAL)
        printed.clear()
        self.assertTrue(eng.playback_block_fwd())
        time.sleep(0.05)
        self.assertEqual(bytes(printed), b"1234\n")

        # BLOCK REV and replay block 0
        self.assertTrue(eng.playback_block_rev())
        printed.clear()
        self.assertTrue(eng.playback_block_fwd())
        time.sleep(0.05)
        self.assertEqual(bytes(printed), b"1234\n")
        eng.shutdown()

    def test_tape_to_tape_duplication_binary(self) -> None:
        eng = ASR733Engine()
        eng.set_baud_rate(0)
        eng.set_tape_format(TapeFormat.CONT)
        eng.set_device_mode("playback", DeviceMode.LOCAL)
        eng.set_device_mode("record", DeviceMode.LOCAL)
        eng.set_device_mode("printer", DeviceMode.OFF)

        payload = bytes(range(256)) + b"\x00\xFF\x0A\x0D\x11\x13"
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "in.bin")
            dst = os.path.join(tmp, "out.bin")
            with open(src, "wb") as f:
                f.write(payload)

            eng.load_file_to_cassette(1, src)
            eng.new_blank_cassette(2)
            self.assertTrue(eng.record_set_on())
            self.assertTrue(eng.playback_cont_start())

            deadline = time.time() + 3.0
            while eng.playback_on and time.time() < deadline:
                time.sleep(0.01)
            self.assertFalse(eng.playback_on)
            eng.record_off(flush=True)

            eng.save_cassette_to_file(2, dst)
            with open(dst, "rb") as f:
                self.assertEqual(f.read(), payload)
        eng.shutdown()

    def test_rdc_status_and_commands(self) -> None:
        eng = ASR733Engine()
        eng.set_online_switch(True)
        eng.set_device_mode("playback", DeviceMode.LINE)
        eng.set_device_mode("record", DeviceMode.LINE)
        eng.set_device_mode("printer", DeviceMode.LINE)

        tx_out = bytearray()
        eng.on_tx_activity = lambda d: tx_out.extend(d)

        # DLE '<' requests 7-bit status byte (Figure 4-5)
        eng.on_line_bytes_received(bytes([DLE, ord("<")]))
        self.assertEqual(len(tx_out), 1)
        status = tx_out[0]
        # BIAS1 (0x40) | PRNTR_RDY (0x20) | RCRD_RDY (0x10) | PLYBK_RDY (0x01)
        self.assertEqual(status, 0x40 | 0x20 | 0x10 | 0x01)

        # DLE '5' -> C1=RECORD, C2=PLAYBACK
        eng.on_line_bytes_received(bytes([DLE, ord("5")]))
        self.assertEqual(eng.record_unit, 1)
        self.assertEqual(eng.playback_unit, 2)

        # DC2 -> Record On, Printer Off; DC4 -> Record Off, Printer On
        eng.on_line_bytes_received(bytes([DC2]))
        self.assertTrue(eng.record_on)
        eng.on_line_bytes_received(b"REMOTE DATA\n")
        eng.on_line_bytes_received(bytes([DC4]))
        self.assertFalse(eng.record_on)
        self.assertEqual(eng.cassettes[1].cassette.to_bytes(), b"REMOTE DATA\n")
        eng.shutdown()


class TestTransports(unittest.TestCase):
    def test_named_pty_and_serial_tty_loopback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            link = os.path.join(tmp, "asr733_test_pty")
            got_pty = bytearray()
            got_tty = bytearray()
            ev_pty = threading.Event()
            ev_tty = threading.Event()

            def on_pty(data: bytes) -> None:
                got_pty.extend(data)
                if len(got_pty) >= 11:
                    ev_pty.set()

            def on_tty(data: bytes) -> None:
                got_tty.extend(data)
                if len(got_tty) >= 12:
                    ev_tty.set()

            pty_tr = NamedPTYTransport(link_path=link, on_data=on_pty)
            tty_tr = SerialTTYTransport(device_path=link, baudrate=1200, on_data=on_tty)
            try:
                info = pty_tr.open()
                self.assertIn(link, info)
                self.assertTrue(os.path.islink(link))

                tty_tr.open()
                pty_tr.write(b"HELLO FROM 1")
                tty_tr.write(b"REPLY TO 733")

                self.assertTrue(ev_tty.wait(2.0), f"TTY got: {got_tty!r}")
                self.assertTrue(ev_pty.wait(2.0), f"PTY got: {got_pty!r}")
                self.assertEqual(bytes(got_tty), b"HELLO FROM 1")
                self.assertEqual(bytes(got_pty), b"REPLY TO 733")
            finally:
                tty_tr.close()
                pty_tr.close()
            self.assertFalse(os.path.exists(link))

    def test_telnet_server_and_client_binary_iac_loopback(self) -> None:
        got_srv = bytearray()
        got_cli = bytearray()
        ev_srv = threading.Event()
        ev_cli = threading.Event()

        payload_c2s = b"ABC\xff\x00\x0aXYZ"
        payload_s2c = b"\xff\xffOK\r\n"

        def on_srv(d: bytes) -> None:
            got_srv.extend(d)
            if len(got_srv) >= len(payload_c2s):
                ev_srv.set()

        def on_cli(d: bytes) -> None:
            got_cli.extend(d)
            if len(got_cli) >= len(payload_s2c):
                ev_cli.set()

        srv = TelnetServerTransport(host="127.0.0.1", port=0, telnet_iac=True, on_data=on_srv)
        cli = None
        try:
            srv.open()
            cli = TelnetClientTransport(
                host="127.0.0.1", port=srv.bound_port, telnet_iac=True, on_data=on_cli
            )
            cli.open()
            time.sleep(0.1)  # allow accept & initial IAC negotiation

            cli.write(payload_c2s)
            self.assertTrue(ev_srv.wait(2.0), f"Server got: {got_srv!r}")
            self.assertEqual(bytes(got_srv), payload_c2s)

            srv.write(payload_s2c)
            self.assertTrue(ev_cli.wait(2.0), f"Client got: {got_cli!r}")
            self.assertEqual(bytes(got_cli), payload_s2c)
        finally:
            if cli is not None:
                cli.close()
            srv.close()

    def test_telnet_codec_unit(self) -> None:
        codec = TelnetCodec(enabled=True)
        self.assertEqual(codec.encode_outgoing(b"\x01\xff\x02"), b"\x01\xff\xff\x02")
        payload, reply = codec.decode_incoming(b"\xff\xfd\x00A\xff\xffB")
        self.assertEqual(payload, b"A\xffB")
        self.assertEqual(reply, b"\xff\xfb\x00")  # IAC WILL BINARY

    def test_dx10_nul_fill_rdc_and_cli_flag(self) -> None:
        import asr733 as cli

        self.assertFalse(cli.parse_args([]).ignore_nul_fill)
        self.assertTrue(cli.parse_args(["--nul-fill"]).ignore_nul_fill)
        self.assertTrue(cli.parse_args(["--dx10-nul-fill"]).ignore_nul_fill)

        eng = ASR733Engine()
        printed = bytearray()
        tx_replies = bytearray()
        eng.on_print = lambda b: printed.extend(b)
        eng.on_tx_activity = lambda b: tx_replies.extend(b)
        eng.set_online_switch(True)
        for d in ("keyboard", "printer", "playback", "record"):
            eng.set_device_mode(d, DeviceMode.LINE)
        eng.set_tape_format(TapeFormat.LF)
        eng.set_ignore_nul_fill(True)

        # Simulate TI DX10 DSR733 3-NUL-padded sequence:
        # DLE 00 00 00 '6' -> DLE 00 00 00 '<' -> DC2 00 00 00 'H' 00 00 00 'I' 00 00 00 '\n' DC4
        wire = (
            b"\x10\x00\x00\x006"
            b"\x10\x00\x00\x00<"
            b"\x12\x00\x00\x00H\x00\x00\x00I\x00\x00\x00\n\x14"
            b"O\x00\x00\x00K\x00\x00\x00"
        )
        eng.on_line_bytes_received(wire)

        self.assertEqual(eng.playback_unit, 1)
        self.assertEqual(eng.record_unit, 2)
        self.assertEqual(bytes(tx_replies), bytes([0x71]))
        self.assertEqual(eng.cassettes[2].cassette.to_bytes(), b"HI\n")
        self.assertEqual(bytes(printed), b"OK")

        # In CONT (binary) mode, 0x00 bytes must still pass through unstripped
        eng.set_tape_format(TapeFormat.CONT)
        eng.new_blank_cassette(2, "BIN")
        eng.record_set_on()
        eng.on_line_bytes_received(b"\x01\x00\x02")
        eng.record_off(flush=True)
        self.assertEqual(eng.cassettes[2].cassette.to_bytes(), b"\x01\x00\x02")


if __name__ == "__main__":
    unittest.main()
