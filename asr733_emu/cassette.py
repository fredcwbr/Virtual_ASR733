"""Cassette media and transport model for the TI Silent 700 Model 733 ASR.

Based on TI Manual 959227-9701 Rev. C (Dec 1975):
- Physical tape blocks hold up to 86 8-bit characters.
- TAPE FORMAT supports:
  * CONT (Continuous / Binary): 8-bit binary data, fixed 86-byte blocks.
  * LF (Line / LF-delimited): blocks terminated on LF (0x0A) — or optional
    CR (0x0D) / CRLF — or at the 86th character.
- Clear leader at BOT (beginning of tape) and EOT (end of tape) illuminates
  the END indicator and clears READY until LOAD/FF or REWIND repositions tape.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import os
from typing import List, Optional

BLOCK_SIZE = 86
MAX_CASSETTE_BLOCKS = 1800  # ~300 ft cassette, ~6 blocks/ft (Sec 4-5.1)


class TapeFormat(str, Enum):
    CONT = "CONT"  # Continuous / Binary (8-bit, 86-byte blocks)
    LF = "LF"      # LF-delimited (Line format, terminated by LF or 86 chars)


class LineDelimiter(str, Enum):
    LF = "LF"      # 0x0A (default requested)
    CR = "CR"      # 0x0D (classic TI 733 hardware)
    CRLF = "CRLF"  # 0x0D 0x0A

    @property
    def bytes_value(self) -> bytes:
        if self is LineDelimiter.LF:
            return b"\n"
        if self is LineDelimiter.CR:
            return b"\r"
        return b"\r\n"


def split_bytes_into_blocks(
    data: bytes,
    tape_format: TapeFormat,
    delimiter: LineDelimiter = LineDelimiter.LF,
) -> List[bytearray]:
    """Slice raw file bytes into ASR 733 blocks (max 86 bytes each)."""
    if not data:
        return []

    blocks: List[bytearray] = []
    if tape_format is TapeFormat.CONT:
        for i in range(0, len(data), BLOCK_SIZE):
            blocks.append(bytearray(data[i : i + BLOCK_SIZE]))
        return blocks

    # Line / LF-delimited framing
    delim = delimiter.bytes_value
    pos = 0
    n = len(data)
    while pos < n:
        idx = data.find(delim, pos)
        if idx == -1:
            segment = data[pos:]
            pos = n
        else:
            end = idx + len(delim)
            segment = data[pos:end]
            pos = end

        # Enforce 86-character hardware block ceiling
        for i in range(0, len(segment), BLOCK_SIZE):
            blocks.append(bytearray(segment[i : i + BLOCK_SIZE]))
    return blocks


@dataclass
class TapeCassette:
    """In-memory representation of a TI 733 magnetic tape cassette."""

    name: str = "Blank Tape"
    filepath: Optional[str] = None
    write_enabled: bool = True
    tape_format: TapeFormat = TapeFormat.LF
    delimiter: LineDelimiter = LineDelimiter.LF
    blocks: List[bytearray] = field(default_factory=list)
    modified: bool = False

    def total_bytes(self) -> int:
        return sum(len(b) for b in self.blocks)

    def to_bytes(self, pad_blocks_with_null: bool = False) -> bytes:
        if not pad_blocks_with_null:
            return b"".join(bytes(b) for b in self.blocks)
        out = bytearray()
        for blk in self.blocks:
            if len(blk) < BLOCK_SIZE:
                out.extend(blk)
                out.extend(b"\x00" * (BLOCK_SIZE - len(blk)))
            else:
                out.extend(blk[:BLOCK_SIZE])
        return bytes(out)

    def reframe(
        self,
        tape_format: TapeFormat,
        delimiter: Optional[LineDelimiter] = None,
    ) -> None:
        """Re-chunk existing byte stream into the requested tape format."""
        raw = self.to_bytes(pad_blocks_with_null=False)
        self.tape_format = tape_format
        if delimiter is not None:
            self.delimiter = delimiter
        self.blocks = split_bytes_into_blocks(raw, self.tape_format, self.delimiter)

    @classmethod
    def from_file(
        cls,
        filepath: str,
        tape_format: TapeFormat = TapeFormat.LF,
        delimiter: LineDelimiter = LineDelimiter.LF,
        write_enabled: bool = True,
    ) -> "TapeCassette":
        abs_path = os.path.abspath(os.path.expanduser(filepath))
        with open(abs_path, "rb") as fh:
            raw = fh.read()
        blocks = split_bytes_into_blocks(raw, tape_format, delimiter)
        return cls(
            name=os.path.basename(abs_path) or abs_path,
            filepath=abs_path,
            write_enabled=write_enabled,
            tape_format=tape_format,
            delimiter=delimiter,
            blocks=blocks,
            modified=False,
        )

    def save_to_file(
        self,
        filepath: Optional[str] = None,
        pad_blocks_with_null: bool = False,
    ) -> str:
        target = filepath or self.filepath
        if not target:
            raise ValueError("No target file path specified for saving cassette.")
        abs_path = os.path.abspath(os.path.expanduser(target))
        parent = os.path.dirname(abs_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(abs_path, "wb") as fh:
            fh.write(self.to_bytes(pad_blocks_with_null=pad_blocks_with_null))
        self.filepath = abs_path
        self.name = os.path.basename(abs_path) or abs_path
        self.modified = False
        return abs_path


class TapeTransport:
    """Single cassette transport (Cassette 1 or Cassette 2) with ASR 733 semantics."""

    def __init__(self, unit_id: int) -> None:
        self.unit_id = unit_id  # 1 or 2
        self.cassette: Optional[TapeCassette] = None
        self.door_closed: bool = False
        self.block_index: int = 0
        self.at_bot_leader: bool = True
        self.at_eot_leader: bool = False
        self.motion: str = "IDLE"  # IDLE, REWIND, FF, LOAD, PLAY, RECORD, ERASE
        self.reel_angle: float = 0.0  # Visual animation angle in degrees

    @property
    def inserted(self) -> bool:
        return self.cassette is not None

    @property
    def end_lamp(self) -> bool:
        """END lamp illuminates on clear leader at either BOT or EOT."""
        if not self.inserted or not self.door_closed:
            return False
        return self.at_bot_leader or self.at_eot_leader

    def is_ready(self, is_record_role: bool, mode_enabled: bool) -> bool:
        """Section 4-4.4c conditions for READY indicator lamp."""
        if not self.inserted or not self.door_closed:
            return False
        if not mode_enabled:
            return False
        if is_record_role and not self.cassette.write_enabled:
            return False
        if self.at_bot_leader or self.at_eot_leader:
            return False
        if self.motion in ("REWIND", "FF", "LOAD"):
            return False
        return True

    def insert_cassette(
        self,
        cassette: TapeCassette,
        auto_load: bool = True,
    ) -> None:
        """Insert a cassette, close the transport door, and optionally load at BOT."""
        self.cassette = cassette
        self.door_closed = True
        self.block_index = 0
        self.motion = "IDLE"
        if auto_load:
            self.at_bot_leader = False
            self.at_eot_leader = False
        else:
            self.at_bot_leader = True
            self.at_eot_leader = False

    def eject_cassette(self) -> Optional[TapeCassette]:
        """Open transport door and eject cassette."""
        old = self.cassette
        self.cassette = None
        self.door_closed = False
        self.block_index = 0
        self.at_bot_leader = True
        self.at_eot_leader = False
        self.motion = "IDLE"
        return old

    def rewind(self) -> bool:
        """Rewind tape to beginning clear leader (END lamp ON, READY OFF)."""
        if not self.inserted or not self.door_closed:
            return False
        self.block_index = 0
        self.at_bot_leader = True
        self.at_eot_leader = False
        self.motion = "IDLE"
        self.reel_angle = (self.reel_angle - 60.0) % 360.0
        return True

    def load_or_ff(self, is_record_role: bool) -> str:
        """LOAD/FF switch behavior (Table 4-1 & Sec 4-4.4b).

        - If at BOT clear leader: advance past clear leader to BOT marker (LOAD).
          In RECORD mode without write tab, LOAD is inhibited.
        - If already loaded (not on clear leader): slew forward to EOT clear leader (FF).
        - If already at EOT clear leader: inhibited.
        """
        if not self.inserted or not self.door_closed or self.cassette is None:
            return "NO_TAPE"

        if self.at_bot_leader:
            if is_record_role and not self.cassette.write_enabled:
                return "WRITE_PROTECTED"
            self.at_bot_leader = False
            self.at_eot_leader = False
            self.block_index = 0
            self.motion = "IDLE"
            self.reel_angle = (self.reel_angle + 30.0) % 360.0
            return "LOADED"

        if self.at_eot_leader:
            return "AT_EOT"

        # Fast-forward to end of tape (clear leader)
        self.block_index = len(self.cassette.blocks)
        self.at_eot_leader = True
        self.motion = "IDLE"
        self.reel_angle = (self.reel_angle + 120.0) % 360.0
        return "FAST_FORWARD_EOT"

    def stop_motion(self) -> None:
        self.motion = "IDLE"

    def read_next_block(self) -> Optional[bytes]:
        """Read block at current block_index and advance pointer."""
        if not self.inserted or self.cassette is None:
            return None
        if self.at_bot_leader or self.at_eot_leader:
            return None
        if self.block_index >= len(self.cassette.blocks):
            self.at_eot_leader = True
            return None
        blk = bytes(self.cassette.blocks[self.block_index])
        self.block_index += 1
        self.reel_angle = (self.reel_angle + 25.0) % 360.0
        return blk

    def step_block_reverse(self) -> bool:
        """Back up one block on tape (BLOCK REV)."""
        if not self.inserted or self.cassette is None:
            return False
        if self.at_bot_leader:
            return False
        if self.at_eot_leader:
            self.at_eot_leader = False
        if self.block_index > 0:
            self.block_index -= 1
            self.reel_angle = (self.reel_angle - 25.0) % 360.0
            return True
        return False

    def write_block(self, data: bytes) -> bool:
        """Write a block at current block_index (overwriting or appending)."""
        if not self.inserted or self.cassette is None:
            return False
        if not self.cassette.write_enabled:
            return False
        if self.at_bot_leader or self.at_eot_leader:
            return False
        if self.block_index >= MAX_CASSETTE_BLOCKS:
            self.at_eot_leader = True
            return False

        chunk = bytearray(data[:BLOCK_SIZE])
        if self.block_index < len(self.cassette.blocks):
            self.cassette.blocks[self.block_index] = chunk
        else:
            self.cassette.blocks.append(chunk)
        self.block_index += 1
        self.cassette.modified = True
        self.reel_angle = (self.reel_angle + 25.0) % 360.0
        return True

    def erase_all(self) -> bool:
        """Erase entire tape cassette (Sec 4-7) and move to EOT."""
        if not self.inserted or self.cassette is None:
            return False
        if not self.cassette.write_enabled:
            return False
        if self.at_bot_leader or self.at_eot_leader:
            return False
        self.cassette.blocks.clear()
        self.cassette.modified = True
        self.block_index = 0
        self.at_eot_leader = True
        self.motion = "IDLE"
        return True

    @property
    def progress_fraction(self) -> float:
        if not self.inserted or self.cassette is None:
            return 0.0
        if self.at_bot_leader:
            return 0.0
        if self.at_eot_leader:
            return 1.0
        total = len(self.cassette.blocks)
        if total == 0:
            return 0.0
        return min(1.0, max(0.0, self.block_index / total))
