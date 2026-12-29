#!/usr/bin/env python3
"""Launcher for the Texas Instruments Silent 700 Model 733 ASR GUI Emulator."""

from __future__ import annotations

import argparse
from typing import Optional

from asr733_emu.cassette import TapeFormat
from asr733_emu.gui import run_gui
from asr733_emu.transport import TransportConfig


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Texas Instruments Silent 700 Model 733 ASR Terminal Emulator (Tkinter/Tcl GUI)"
    )
    p.add_argument(
        "--connect",
        choices=["pty", "tty", "telnet", "telnet_server"],
        default=None,
        help="Optional transport to connect automatically on startup.",
    )
    p.add_argument("--path", default="/tmp/asr733", help="PTY symlink path or TTY device path.")
    p.add_argument("--baud", type=int, default=1200, help="Serial baud rate for TTY mode.")
    p.add_argument("--host", default="127.0.0.1", help="Host for Telnet client/server mode.")
    p.add_argument("--port", type=int, default=2323, help="TCP port for Telnet client/server mode.")
    p.add_argument("--raw-tcp", action="store_true", help="Disable Telnet IAC negotiation (raw TCP).")
    p.add_argument("--cassette1", default=None, help="Optional file to preload into Cassette 1.")
    p.add_argument("--cassette2", default=None, help="Optional file to preload into Cassette 2.")
    p.add_argument(
        "--format",
        choices=["cont", "lf"],
        default=None,
        help="Initial tape format: 'cont' (continuous binary) or 'lf' (LF-delimited).",
    )
    p.add_argument(
        "--nul-fill",
        "--dx10-nul-fill",
        dest="ignore_nul_fill",
        action="store_true",
        help="Ignore 0x00 NUL timing-fill bytes during RDC/ADC and LF-mode reception (TI DX10 DSR733 3-NUL pacing).",
    )
    return p.parse_args(argv)


def main() -> None:
    args = parse_args()
    cfg: Optional[TransportConfig] = None
    if args.connect:
        cfg = TransportConfig(
            kind=args.connect,
            path=args.path,
            baudrate=args.baud,
            host=args.host,
            port=args.port,
            telnet_iac=not args.raw_tcp,
        )
    fmt = None
    if args.format == "cont":
        fmt = TapeFormat.CONT
    elif args.format == "lf":
        fmt = TapeFormat.LF

    run_gui(
        initial_config=cfg,
        cassette1_path=args.cassette1,
        cassette2_path=args.cassette2,
        initial_format=fmt,
        ignore_nul_fill=args.ignore_nul_fill,
    )


if __name__ == "__main__":
    main()
