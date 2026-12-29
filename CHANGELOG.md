# Changelog

All notable changes to **Virtual ASR 733** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [0.1.1] - 2026-12-29

### Added
- **Optional NUL Timing-Fill Filter (`--nul-fill` / `--dx10-nul-fill`)**:
  - Added `ASR733Engine.ignore_nul_fill` / `set_ignore_nul_fill()` (`asr733_emu/engine.py`), wired to `run_gui(..., ignore_nul_fill=...)` (`asr733_emu/gui.py`) and CLI flag `--nul-fill` / `--dx10-nul-fill` (`asr733.py`).
  - When enabled in `LF` text mode, ignores `0x00` NUL timing-pad bytes inserted by 1200-baud TI DX10 `DSR733` (`ASRHAN`/`CASHAN`) between `DLE` (`0x10`) and its command byte (and after each character for 30 cps Silent 700 pacing), while preserving raw `0x00` bytes in `CONT` (binary) mode and leaving default behavior unchanged when the flag is omitted.
  - Added unit tests in `tests/test_asr733.py` covering CLI argument parsing, 3-NUL-padded `DLE 6` / `DLE <` / `DC2` / `DC4` sequences, and `CONT` binary preservation.

## [0.1.0] - 2026-12-27

### Added
- **Core ASR 733 Cassette Model (`asr733_emu/cassette.py`)**:
  - 86-byte physical block model with `CONT` (continuous 8-bit binary) and `LF` (LF-delimited line) tape formats, plus configurable `CR` / `CRLF` delimiters.
  - BOT/EOT clear-leader `END` and `READY` semantics, write-enable tab interlocks, and lossless format reframing.
  - File load/save support from arbitrary file or directory paths.
- **ASR 733 Controller & Data Bus Engine (`asr733_emu/engine.py`)**:
  - Authentic 4-device `LINE / OFF / LOCAL` bus routing (`KEYBOARD`, `PLAYBACK`, `RECORD`, `PRINTER`) with master `ON-LINE/OFF` switch and `FULL / HALF` duplex modes.
  - Dual cassette `PLAYBACK / RECORD` role switching with hardware busy interlocks.
  - 86-byte record buffer with `TAPE ◄` / `TAPE ►` cursor editing, 8-bit `CHARACTER` readout, `PRINT`, `ERASE`, and full-cassette erase.
  - Playback controller (`CONT START / STOP`, `BLOCK FWD / REV`, `CHAR FWD`) with selectable baud pacing (`110`, `150`, `300`, `1200`, `MAX`).
  - Remote Device Control (`RDC / ADC`) supporting `DC1`–`DC4`, `DLE 1`–`8`, `DLE :`, `DLE ;`, and `DLE <` 7-bit status character responses.
- **Connection / Transport API (`asr733_emu/transport.py`)**:
  - `NamedPTYTransport` (Linux PTY + named symlink).
  - `SerialTTYTransport` (`pyserial` + raw `termios` fallback for real TTYs and existing PTYs).
  - `TelnetClientTransport` and `TelnetServerTransport` with RFC 854 `TelnetCodec` (binary `IAC` escaping & option negotiation, plus optional Raw TCP mode).
- **Tkinter / Tcl GUI (`asr733_emu/gui.py`) & CLI Launcher (`asr733.py`)**:
  - Retro TI Silent 700 Model 733 ASR upper switch panel, animated Cassette 1 & 2 decks, 8-LED `CHARACTER` bar, `CONT (Binary)` / `LF Delimited` toggle buttons, 80-column thermal printer paper with `Hex/Ctrl` view, KSR controls, Appendix C presets, and top Line Interface bar.
  - CLI options for startup connection (`--connect`, `--path`, `--baud`, `--host`, `--port`, `--raw-tcp`), tape preloading (`--cassette1`, `--cassette2`), and initial format (`--format cont|lf`).
- **Tests & Documentation**:
  - Automated unit and live PTY/TTY/Telnet loopback test suite (`tests/test_asr733.py`).
  - Project documentation: `README.md`, `NOTES.md`, `REFERENCES.md`, `CREDITS.md`, `CHANGELOG.md`, and `.gitignore`.
  - Sample test text (`ipsumlorem.txt`) and cassette animation assets (`Animation/`).

### Fixed
- Replaced invalid tuple `pady=(0, 8)` in `tk.Frame(...)` constructor in `asr733_emu/gui.py` with scalar frame `pady` + `.pack(pady=(0, 4))` to prevent `_tkinter.TclError: bad screen distance "0 8"` on startup.
- Standardized Tkinter font family references to built-in `TkDefaultFont` / `TkFixedFont`.
