# Virtual ASR 733 — TI Silent 700 Model 733 ASR Emulator

A Python 3 / Tkinter (Tcl/Tk) graphical emulator and connection API mimicking the **Texas Instruments Silent 700 Model 733 ASR** dual-cassette electronic data terminal.

Designed directly from Texas Instruments documentation — **Model 733 ASR/KSR Operation Instructions** (`959227-9701` Rev. C, Dec 1975) and **Model 980 / 733 ASR/KSR User's Guide** (`943009-9701`, Sep 1975) — for interacting with vintage computer simulators (such as TI-980, TI-990, SIMH), real serial hardware, or Telnet endpoints.

---

## Key Features

### Authentic ASR 733 Upper Switch Panel & Dual Cassette Decks
- **Two Cassette Transports (`CASSETTE 1` & `CASSETTE 2`)** with animated spinning reels, progress bar, block/byte counters, write-enable tab toggles, and **Load File / Save File / Save As / New Blank / Eject** buttons with an editable directory/file path field.
- **Top Row — Tape Controls**: `REWIND / STOP`, `LOAD/FF / STOP`, center `RECORD / PLAYBACK` role toggle (with hardware interlock), and `RECORD`, `READY`, `END`, `PLAYBACK` status lamps.
- **Middle Row — Playback & Record Controls**:
  - **Playback**: `CONT START / STOP`, `BLOCK FWD / REV`, `CHAR FWD`, `ON` & `ERROR` lamps.
  - **Record**: 8-LED `CHARACTER` display (`BIT 1 → BIT 8`, LSB to MSB + hex/ASCII readout), `PRINT`, `ERASE`, `ON / OFF`, and dedicated **`CONT (Binary)`** / **`LF Delimited`** `TAPE FORMAT` toggle buttons.
- **Bottom Row — Device Function Bus**: 3-position `LINE / OFF / LOCAL` switches for `KEYBOARD`, `PLAYBACK`, `RECORD`, and `PRINTER`, plus one-click Appendix C presets in the **ASR Presets** menu.

### KSR Thermal Printer & Console
- **80-column thermal paper roll** with column ruler, direct keyboard capture, optional **`Hex/Ctrl`** binary inspection mode, paper clear, and transcript save.
- **ASR Special Keys**: `TAPE ◄`, `TAPE ►` (record-buffer editing), `PAPER ADV`, `CR`, `LF`, `ESC`, `RUBOUT`, `HERE IS`, and `BREAK`.
- **KSR Controls**: Master `ON-LINE/OFF`, `POWER`, `FULL / HALF` duplex, baud pacing (`110`, `150`, `300`, `1200`, `MAX`), configurable line delimiter (`LF`, `CR`, `CRLF`), and **Remote Device Control (RDC/ADC: `DC1`–`DC4`, `DLE 1`–`8`, `DLE :`, `DLE ;`, `DLE <` status character)**.

### Line Interface & Connection API (`asr733_emu.transport`)
- **Named PTY**: Creates a Linux pseudo-terminal (`pty.openpty()`) and binds a named symlink (e.g., `/tmp/asr733`) so external simulators or terminal programs can attach directly.
- **Real TTY / Serial**: Connects to hardware serial ports (`/dev/ttyUSB0`, `/dev/ttyS0`, `/dev/ttyACM0`) or existing `/dev/pts/N` devices via `pyserial` (with raw `termios` fallback), configurable baud/framing, and DTR reflection.
- **Telnet Client & Telnet Server**: Connects to or listens on `host:port` over TCP with RFC 854 Telnet `IAC` binary/SGA negotiation or Raw TCP mode.

---

## Requirements

- **Python 3.10+** with standard-library `tkinter` (Tcl/Tk 8.6)
- **Linux / POSIX** (for `pty` / `termios` Named PTY support)
- **`pyserial`** (recommended for Real TTY / Serial port mode; falls back to raw `termios` if absent)

---

## Quick Start

Launch the GUI with default settings:

```bash
python3 asr733.py
```

### Command-Line Options

```bash
# Preload a file into Cassette 1 in LF-delimited mode and expose a Named PTY at /tmp/asr733
python3 asr733.py --cassette1 ipsumlorem.txt --format lf --connect pty --path /tmp/asr733

# Connect to TI DX10 DSR733 (ignores 3-NUL 30 cps timing-fill padding in RDC/LF mode)
python3 asr733.py --cassette1 ipsumlorem.txt --format lf --nul-fill --connect pty --path /tmp/asr733

# Connect to a real serial port in Continuous (Binary) mode
python3 asr733.py --connect tty --path /dev/ttyUSB0 --baud 1200 --format cont

# Connect to a remote Telnet server (add --raw-tcp to disable RFC 854 IAC)
python3 asr733.py --connect telnet --host 127.0.0.1 --port 2323

# Listen as a Telnet server so another client can connect to the ASR 733
python3 asr733.py --connect telnet_server --host 127.0.0.1 --port 7330
```

### Programmatic API Example

```python
from asr733_emu import ASR733Engine, DeviceMode, TapeFormat, TransportConfig

eng = ASR733Engine()
eng.set_tape_format(TapeFormat.CONT)  # Continuous 8-bit binary (or TapeFormat.LF)
eng.set_device_mode("playback", DeviceMode.LINE)
eng.set_device_mode("record", DeviceMode.LINE)

# Connect to Named PTY, Real TTY, Telnet Client, or Telnet Server
eng.connect(TransportConfig(kind="pty", path="/tmp/asr733"))
eng.load_file_to_cassette(1, "program.bin")
eng.playback_cont_start()
```

---

## Project Structure

```text
Virtual_ASR733/
├── asr733.py              # CLI / GUI launcher
├── asr733_emu/
│   ├── __init__.py        # Public Python API exports
│   ├── cassette.py        # TapeCassette & TapeTransport (86-byte blocks, CONT/LF)
│   ├── engine.py          # ASR733Engine (4-device bus, editing, RDC/ADC, pacing)
│   ├── transport.py       # Named PTY, Real TTY/Serial, Telnet Client/Server & IAC codec
│   └── gui.py             # TI Silent 700 Model 733 ASR Tkinter/Tcl GUI
├── tests/
│   └── test_asr733.py     # Unit & live PTY/TTY/Telnet integration tests
├── Animation/             # Cassette animation frames / visual assets
├── ipsumlorem.txt         # Sample text file for cassette playback/recording tests
├── NOTES.md               # Technical, operational, and emulation design notes
├── REFERENCES.md          # Verified TI 733 ASR manuals, specs & archival links
├── CREDITS.md             # Authorship, archival credits, and acknowledgments
└── CHANGELOG.md           # Version history
```

---

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

The test suite verifies cassette `CONT` (binary) and `LF`-delimited round-trips, local keyboard recording and `TAPE ◄`/`►` editing, tape-to-tape binary duplication, `DC1`–`DC4` / `DLE` Remote Device Control, live Named PTY ↔ Real TTY (`pyserial`) loopback, and live Telnet Server ↔ Client binary `IAC` loopback.

---

## Documentation

- **Technical & Operation Notes**: [NOTES.md](NOTES.md)
- **Manuals & Historical References**: [REFERENCES.md](REFERENCES.md)
- **Credits & Acknowledgments**: [CREDITS.md](CREDITS.md)
- **Changelog**: [CHANGELOG.md](CHANGELOG.md)
