# Technical & Operational Notes

This document captures implementation details, hardware behavior comparisons with the original **Texas Instruments Silent 700 Model 733 ASR**, and practical usage notes for Virtual ASR 733.

---

## 1. Tape Format & Block Framing (`cassette.py`)

### Hardware Model (TI `959227-9701` Rev. C, Sec. 4-5 & Appendix B-13)
- The physical 733 ASR records serial data in **86-character blocks** separated by interblock gaps (~6 blocks/ft, up to 1,800 blocks / 310,000 characters across both sides of a 300-foot digital cassette).
- With the **Binary Data Format (Dual Format)** option (Appendix B-13), the `TAPE FORMAT` switch selects between:
  - **`CONT` (Continuous / Binary)**: Records full 8-bit characters and flushes only on the 86th byte (or `RECORD OFF`).
  - **`LINE`**: Flushes a block on end-of-line (CR on original hardware) or at the 86th character.

### Virtual ASR 733 Behavior
- **`CONT (Binary)` button**:
  - Loads raw bytes (`0x00`–`0xFF`) verbatim into 86-byte blocks.
  - Final partial blocks retain their exact byte length on playback and save (no unexpected trailing `NUL` padding injected onto the wire or into saved files).
  - Switching `TAPE FORMAT` between `CONT` and `LF` while idle reframes the in-memory byte stream cleanly with zero byte loss.
- **`LF Delimited` button**:
  - Defaults to **`LF` (`0x0A`)** as the line/block delimiter so Unix/Linux text files map naturally one line per tape block (still honoring the 86-character maximum block length).
  - The KSR panel provides a **`LINE DELIM`** selector (`LF`, `CR`, `CRLF`) for compatibility with classic TI CR-terminated tapes or CRLF streams.
- **Directory / File Path Load & Save**:
  - Typing an existing **file path** into a cassette's path box and clicking **Load File** mounts it directly.
  - Typing a **directory path** and clicking **Load File** opens the file picker inside that directory.
  - Clicking **Save File** writes directly to the entered file path (flushing any unflushed record buffer first), or prompts with a Save dialog if the field is empty or points to a directory.
  - Loading a file automatically seats the cassette past the BOT clear leader (`READY` on) for convenience, while `REWIND` and `LOAD/FF` still exercise the authentic BOT/EOT clear-leader `END` lamp sequence.

---

## 2. Data Bus, Interlocks & Editing (`engine.py`)

- **4-Device Bus (`LINE` / `OFF` / `LOCAL`)**:
  - Devices set to `LOCAL` communicate on the internal loop even while other devices are set to `LINE` (supporting simultaneous Line/Local workflows from Section 5-3 of the Operation Instructions).
  - Master **`ON-LINE/OFF`** switch follows Section 4-3.2: setting it `OFF` automatically reverts `LINE`-selected `KEYBOARD` and `PRINTER` to `LOCAL`, while holding `LINE`-selected `PLAYBACK` and `RECORD` in `OFF`.
  - **`FULL` vs. `HALF` Duplex**: In `FULL` duplex, `KEYBOARD`/`PLAYBACK` transmit to the line while `PRINTER`/`RECORD` receive only from the line; in `HALF` duplex, local transmissions are also echoed to `LINE`-connected `PRINTER` and `RECORD`.
- **Interlocks (Section 4-10)**:
  - Switching `CASSETTE 1` / `CASSETTE 2` between `PLAYBACK` and `RECORD` is inhibited while either `PLAYBACK` or `RECORD` is active.
  - Removing the **Write-Enable Tab** inhibits `RECORD ON`, `LOAD/FF` in Record mode, and `Erase Tape`.
- **Record Buffer Editing (Section 4-5.8)**:
  - The 86-byte record buffer displays the currently addressed character on the 8-LED `CHARACTER` bar (`BIT 1` LSB on left to `BIT 8` MSB on right).
  - `TAPE ◄` and `TAPE ►` move the record cursor backward/forward for strike-over edits before flushing a block.
  - `PRINT` prints the current record buffer locally (requires `RECORD` and `PRINTER` in `LOCAL`); `ERASE` clears the buffer without modifying tape.

---

## 3. Remote Device Control — RDC / ADC (User's Guide `943009-9701` Sec. 4.3)

When **Remote Device Ctrl** is enabled on the KSR panel, incoming line bytes support both subsets:

| Subset | Code | Hex | Function |
|---|---|---|---|
| ADC | `DC1` | `0x11` | Playback On / Keyboard Off |
| ADC | `DC2` | `0x12` | Record On / Printer Off |
| ADC | `DC3` | `0x13` | Playback Off / Keyboard On |
| ADC | `DC4` | `0x14` | Record Off / Printer On |
| DLE | `DLE 1` / `DLE 2` | `0x10 0x31/32` | Rewind Cassette 1 / Cassette 2 |
| DLE | `DLE 3` / `DLE 4` | `0x10 0x33/34` | Load / Fast-Forward Cassette 1 / Cassette 2 |
| DLE | `DLE 5` | `0x10 0x35` | Cassette 1 = Record, Cassette 2 = Playback |
| DLE | `DLE 6` | `0x10 0x36` | Cassette 2 = Record, Cassette 1 = Playback |
| DLE | `DLE 7` / `DLE 8` | `0x10 0x37/38` | Block Forward / Block Reverse |
| DLE | `DLE :` / `DLE ;` | `0x10 0x3A/3B` | Enable / Disable ADC (`DC1`–`DC4`) |
| DLE | `DLE <` | `0x10 0x3C` | Request Status (replies with 7-bit + BIAS 1 byte) |

**Status Character Bit Definition (Figure 4-5):**
- Bit 1 (`0x01`): `PLYBK RDY`
- Bit 2 (`0x02`): `PLYBK ERR`
- Bit 3 (`0x04`): `BOEO1` (Cassette 1 on clear leader)
- Bit 4 (`0x08`): `BOEO2` (Cassette 2 on clear leader)
- Bit 5 (`0x10`): `RCRD RDY`
- Bit 6 (`0x20`): `PRNTR RDY`
- Bit 7 (`0x40`): `BIAS 1` (always `1`)

> **Tip:** Per Appendix B-13.4.2 Note 1, disable **Remote Device Ctrl** when transferring arbitrary binary files in `CONT` mode so binary bytes (`0x10`–`0x14`) are not interpreted as RDC/ADC commands.

---

## 4. Connection / Transport Notes (`transport.py`)

- **Named PTY (`pty`)**:
  - Creates a raw PTY pair via `pty.openpty()` and symlinks the slave `/dev/pts/N` to your chosen path (e.g., `/tmp/asr733`).
  - Refuses to overwrite an existing regular file (only replaces stale symlinks) and cleans up its symlink on disconnect/exit.
  - Connect from another terminal or simulator with e.g. `screen /tmp/asr733`, `minicom -D /tmp/asr733`, or `picocom /tmp/asr733`.
- **Real TTY / Serial (`tty`)**:
  - Uses `pyserial` when installed (supporting baud rates `110`–`115200`, `8N1`/`7E1`/`7O1`/`7N2`/`8N2`, hardware `BREAK`, and `DTR` linked to `ON-LINE`).
  - Also works against an existing PTY slave path (`/dev/pts/N` or another program's symlink).
- **Telnet Client / Server (`telnet`, `telnet_server`)**:
  - Implements an RFC 854 `IAC` state machine that negotiates Binary (`OPT 0`) and Suppress Go Ahead (`OPT 3`) and properly escapes/unescapes `0xFF` (`IAC IAC`) for binary tape transfers.
  - Uncheck **Telnet IAC** (or pass `--raw-tcp`) when bridging to raw TCP sockets without Telnet negotiation.

---

## 5. Local Manuals & OCR Notes

- Downloaded reference PDFs are stored locally under `Downloads/` (excluded from Git via `.gitignore` due to their ~160 MB size).
- 10 of the 12 Bitsavers PDFs already include embedded OCR text layers (extracted to `Downloads/txt/`).
- Two scans (`960129-9701_Rev_E` Nov 1977 Maintenance Manual and `TI-323U-15M` Oct 1978 Price List) are image-only PDFs and can be OCR'd locally with `ocrmypdf --skip-text` once `ocrmypdf` and `tesseract-ocr` are installed.

---

## 6. Roadmap / Future Ideas

- Integrate the custom cassette sprite frames in `Animation/` (`fita01.png`, `fita02.png`, `frame_0001.png`–`frame_0003.png`) as an optional visual skin for the cassette decks.
- Optional synthesized sound effects (quiet thermal printhead stepping and cassette transport slew/click).
- Configurable 86-byte `NUL`-padded tape image export/import for exact raw TI cassette image interchange.
