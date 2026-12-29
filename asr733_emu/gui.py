"""Authentic TI Silent 700 Model 733 ASR Tkinter/Tcl GUI.

Visual design inspired by TI Manual 959227-9701 Rev. C Figures 1-1 and 4-2:
- Upper ASR Bezel: Cassette 1 Deck | 3-Row ASR Switch Panel | Cassette 2 Deck
- Lower KSR Unit: 80-Column Thermal Printer | KSR Switches | Special Keys
- Top Line Interface Bar: Named PTY / Real TTY / Telnet Client / Telnet Server
"""

from __future__ import annotations

import math
import os
import queue
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Callable, Optional

from .cassette import BLOCK_SIZE, LineDelimiter, TapeFormat, TapeTransport
from .engine import ASR733Engine, DeviceMode, DuplexMode
from .transport import TransportConfig


# TI Silent 700 retro color palette
BG_HOUSING = "#D6D1C4"      # Warm putty/beige outer shell
BG_BEZEL = "#232528"        # Dark charcoal ASR upper bezel
BG_PANEL = "#1B1D20"        # Recessed switch panel black-slate
BG_DECK = "#2C2F33"         # Cassette bay metal frame
BG_CARD = "#32363B"         # Secondary control plate
FG_SILKSCREEN = "#ECE8DE"   # Crisp silk-screen ivory text
FG_MUTED = "#A6A39B"        # Secondary label grey
BORDER_LINE = "#6D7075"     # Technical schematic lines on panel

# Lamp colors
LED_OFF = "#3A3D42"
LED_RED_ON = "#FF3B30"
LED_GREEN_ON = "#34D058"
LED_AMBER_ON = "#FFB020"
LED_BLUE_ON = "#4DA6FF"

# Button colors
BTN_BG = "#3C4047"
BTN_FG = "#F0ECE1"
BTN_ACTIVE = "#525862"
BTN_ROCKER_ON = "#C97A16"
BTN_ROCKER_GREEN = "#2A7A42"
BTN_ROCKER_RED = "#A8322D"
BTN_ROCKER_BLUE = "#26649E"

# Thermal paper colors
PAPER_BG = "#FAF5E6"
PAPER_FG = "#262133"
PAPER_RULER_BG = "#EAE2CC"
PAPER_RULER_FG = "#6F6757"


class LEDLamp(tk.Canvas):
    """Circular retro panel indicator lamp."""

    def __init__(
        self,
        master: tk.Widget,
        diameter: int = 14,
        on_color: str = LED_RED_ON,
        bg: str = BG_PANEL,
    ) -> None:
        super().__init__(
            master,
            width=diameter + 4,
            height=diameter + 4,
            bg=bg,
            highlightthickness=0,
            bd=0,
        )
        self._on_color = on_color
        self._state = False
        pad = 2
        self._ring = self.create_oval(
            pad - 1, pad - 1, diameter + pad + 1, diameter + pad + 1,
            outline="#6B6E73", fill="#141517", width=1,
        )
        self._bulb = self.create_oval(
            pad + 1, pad + 1, diameter + pad - 1, diameter + pad - 1,
            outline="", fill=LED_OFF,
        )
        self._glint = self.create_oval(
            pad + 3, pad + 2, pad + max(4, diameter // 3) + 1, pad + max(4, diameter // 3),
            outline="", fill="#5A5E66",
        )

    def set_on(self, on: bool, on_color: Optional[str] = None) -> None:
        if on_color is not None:
            self._on_color = on_color
        self._state = bool(on)
        self.itemconfigure(self._bulb, fill=self._on_color if self._state else LED_OFF)
        self.itemconfigure(
            self._glint,
            fill="#FFFFFF" if self._state else "#5A5E66",
        )


class CassetteVisual(tk.Canvas):
    """Animated retro digital cassette deck window."""

    def __init__(self, master: tk.Widget, unit_id: int) -> None:
        super().__init__(
            master,
            width=216,
            height=96,
            bg="#151719",
            highlightthickness=1,
            highlightbackground="#5A5E66",
        )
        self.unit_id = unit_id
        self._draw_static()

    def _draw_static(self) -> None:
        # Outer cassette shell
        self.create_rectangle(10, 8, 206, 88, fill="#2A2D32", outline="#686C73", width=1)
        # Label strip at top of cassette
        self.create_rectangle(18, 13, 198, 30, fill="#E7E0CC", outline="#9A9485", width=1)
        self._label_id = self.create_text(
            108, 21, text=f"TI DIGITAL CASSETTE {self.unit_id}",
            fill="#22201C", font=("TkFixedFont", 8, "bold"),
        )
        # Center viewing window
        self.create_rectangle(26, 35, 190, 74, fill="#111315", outline="#4F535A", width=1)
        # Tape spools (takeup on left, supply on right per Sec 4-4.2)
        self._left_pack = self.create_oval(44, 41, 74, 71, fill="#3D2B1F", outline="#5E4636")
        self._right_pack = self.create_oval(142, 41, 172, 71, fill="#3D2B1F", outline="#5E4636")
        self._left_hub = self.create_oval(51, 48, 67, 64, fill="#D9D5CB", outline="#8B877E")
        self._right_hub = self.create_oval(149, 48, 165, 64, fill="#D9D5CB", outline="#8B877E")
        self._spokes_left = [
            self.create_line(59, 56, 59, 49, fill="#2B2D30", width=2) for _ in range(3)
        ]
        self._spokes_right = [
            self.create_line(157, 56, 157, 49, fill="#2B2D30", width=2) for _ in range(3)
        ]
        # Progress bar in window center
        self.create_rectangle(82, 52, 134, 60, fill="#202328", outline="#4E525A")
        self._prog_bar = self.create_rectangle(83, 53, 83, 59, fill="#E09F3E", outline="")
        self._status_text = self.create_text(
            108, 81, text="EMPTY", fill="#C9C5B8", font=("TkFixedFont", 7),
        )
        # No-tape overlay
        self._empty_cover = self.create_rectangle(
            10, 8, 206, 88, fill="#191B1E", outline="#44484E", state="hidden"
        )
        self._empty_text = self.create_text(
            108, 48, text="NO CASSETTE INSERTED", fill="#777B82",
            font=("TkFixedFont", 8, "bold"), state="hidden",
        )

    def update_view(self, transport: TapeTransport, role: str) -> None:
        if not transport.inserted or transport.cassette is None:
            self.itemconfigure(self._empty_cover, state="normal")
            self.itemconfigure(self._empty_text, state="normal")
            return

        self.itemconfigure(self._empty_cover, state="hidden")
        self.itemconfigure(self._empty_text, state="hidden")

        cass = transport.cassette
        short_name = cass.name
        if len(short_name) > 22:
            short_name = "..." + short_name[-19:]
        mod = "*" if cass.modified else ""
        self.itemconfigure(self._label_id, text=f"{short_name}{mod}")

        frac = transport.progress_fraction
        # Takeup reel (left) grows with frac; supply reel (right) shrinks
        r_left = 9 + int(9 * frac)
        r_right = 18 - int(9 * frac)
        self.coords(self._left_pack, 59 - r_left, 56 - r_left, 59 + r_left, 56 + r_left)
        self.coords(self._right_pack, 157 - r_right, 56 - r_right, 157 + r_right, 56 + r_right)

        # Rotate spokes
        ang_rad = math.radians(transport.reel_angle)
        for i, line_id in enumerate(self._spokes_left):
            a = ang_rad + i * (2.0 * math.pi / 3.0)
            self.coords(line_id, 59, 56, 59 + 7 * math.cos(a), 56 + 7 * math.sin(a))
        for i, line_id in enumerate(self._spokes_right):
            a = ang_rad + i * (2.0 * math.pi / 3.0)
            self.coords(line_id, 157, 56, 157 + 7 * math.cos(a), 56 + 7 * math.sin(a))

        # Progress bar
        bar_w = int(50 * frac)
        self.coords(self._prog_bar, 83, 53, 83 + bar_w, 59)

        wp = "RW" if cass.write_enabled else "RO"
        blk_tot = len(cass.blocks)
        pos_tag = "BOT" if transport.at_bot_leader else ("EOT" if transport.at_eot_leader else f"B{transport.block_index}/{blk_tot}")
        self.itemconfigure(
            self._status_text,
            text=f"{role} · {pos_tag} · {cass.total_bytes()}B · {wp}",
        )


class ThreeWaySwitch(tk.Frame):
    """Vertical 3-position LINE / OFF / LOCAL switch (Figure 4-2 Bottom Row)."""

    def __init__(
        self,
        master: tk.Widget,
        title: str,
        initial: DeviceMode,
        on_change: Callable[[DeviceMode], None],
    ) -> None:
        super().__init__(master, bg=BG_PANEL, padx=6, pady=2)
        self._on_change = on_change
        self._buttons: dict[DeviceMode, tk.Button] = {}

        for mode in (DeviceMode.LINE, DeviceMode.OFF, DeviceMode.LOCAL):
            btn = tk.Button(
                self,
                text=mode.value,
                width=6,
                font=("TkFixedFont", 7, "bold"),
                relief=tk.RAISED,
                bd=1,
                padx=2,
                pady=1,
                bg=BTN_BG,
                fg=BTN_FG,
                activebackground=BTN_ACTIVE,
                activeforeground="#FFFFFF",
                command=lambda m=mode: self._select(m),
            )
            btn.pack(pady=1)
            self._buttons[mode] = btn

        tk.Label(
            self,
            text=title,
            bg=BG_PANEL,
            fg=FG_SILKSCREEN,
            font=("TkDefaultFont", 8, "bold"),
        ).pack(pady=(3, 0))
        self.set_value(initial)

    def _select(self, mode: DeviceMode) -> None:
        self._on_change(mode)

    def set_value(self, mode: DeviceMode) -> None:
        colors = {
            DeviceMode.LINE: BTN_ROCKER_BLUE,
            DeviceMode.OFF: "#484C54",
            DeviceMode.LOCAL: BTN_ROCKER_ON,
        }
        for m, btn in self._buttons.items():
            if m is mode:
                btn.configure(bg=colors[m], fg="#FFFFFF", relief=tk.SUNKEN)
            else:
                btn.configure(bg=BTN_BG, fg=FG_MUTED, relief=tk.RAISED)


class ASR733App:
    """Main Tkinter application window for the TI Silent 700 Model 733 ASR."""

    def __init__(self, root: tk.Tk, engine: Optional[ASR733Engine] = None) -> None:
        self.root = root
        self.engine = engine or ASR733Engine()
        self._ui_queue: queue.Queue = queue.Queue()

        # Bind engine callbacks to thread-safe queue
        self.engine.on_print = lambda data: self._ui_queue.put(("print", data))
        self.engine.on_state_change = lambda: self._ui_queue.put(("state", None))
        self.engine.on_log = lambda msg: self._ui_queue.put(("log", msg))
        self.engine.on_tx_activity = lambda data: self._ui_queue.put(("tx", len(data)))
        self.engine.on_rx_activity = lambda data: self._ui_queue.put(("rx", len(data)))

        # Printer state
        self._paper_col: int = 0
        self._hex_view_var = tk.BooleanVar(value=False)
        self._enter_mode_var = tk.StringVar(value="LF")
        self._rdc_var = tk.BooleanVar(value=self.engine.rdc_enabled)
        self._delim_var = tk.StringVar(value=self.engine.line_delimiter.value)
        self._speed_var = tk.StringVar(value="300")
        self._duplex_var = tk.StringVar(value="FULL")

        # Connection variables
        self._conn_kind_var = tk.StringVar(value="pty")
        self._pty_path_var = tk.StringVar(value="/tmp/asr733")
        self._tty_path_var = tk.StringVar(value="/dev/ttyUSB0")
        self._tty_baud_var = tk.StringVar(value="1200")
        self._tty_frame_var = tk.StringVar(value="8N1")
        self._telnet_host_var = tk.StringVar(value="127.0.0.1")
        self._telnet_port_var = tk.StringVar(value="2323")
        self._telnet_iac_var = tk.BooleanVar(value=True)

        # Cassette path entry vars
        self._cass_path_vars = {
            1: tk.StringVar(value=""),
            2: tk.StringVar(value=""),
        }
        self._cass_write_vars = {
            1: tk.BooleanVar(value=True),
            2: tk.BooleanVar(value=True),
        }

        self._tx_blink_until = 0
        self._rx_blink_until = 0
        self._tick_count = 0

        self._configure_window()
        self._build_menu()
        self._build_ui()
        self._refresh_ui()
        self._poll_queue()

    def _configure_window(self) -> None:
        self.root.title("Texas Instruments Silent 700 — Model 733 ASR Emulator")
        self.root.configure(bg=BG_HOUSING)
        self.root.minsize(1060, 740)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------------
    # Menu Bar with Appendix C Quick Presets
    # ------------------------------------------------------------------
    def _build_menu(self) -> None:
        menubar = tk.Menu(self.root)

        file_menu = tk.Menu(menubar, tearoff=0)
        file_menu.add_command(label="Load Cassette 1...", command=lambda: self._browse_and_load(1))
        file_menu.add_command(label="Save Cassette 1...", command=lambda: self._save_cassette_dialog(1, True))
        file_menu.add_separator()
        file_menu.add_command(label="Load Cassette 2...", command=lambda: self._browse_and_load(2))
        file_menu.add_command(label="Save Cassette 2...", command=lambda: self._save_cassette_dialog(2, True))
        file_menu.add_separator()
        file_menu.add_command(label="Save Printer Paper Transcript...", command=self._save_paper_transcript)
        file_menu.add_command(label="Clear Printer Paper", command=self._clear_paper)
        file_menu.add_separator()
        file_menu.add_command(label="Quit", command=self._on_close)
        menubar.add_cascade(label="File", menu=file_menu)

        preset_menu = tk.Menu(menubar, tearoff=0)
        preset_menu.add_command(
            label="Local: Keyboard -> Tape & Printer (Sec 5-1.1)",
            command=lambda: self._apply_preset("local_rec_kbd"),
        )
        preset_menu.add_command(
            label="Local: Playback Tape -> Printer (Sec 5-1.3)",
            command=lambda: self._apply_preset("local_play_prt"),
        )
        preset_menu.add_command(
            label="Local: Duplicate C1 -> C2 & Print (Sec 5-1.4)",
            command=lambda: self._apply_preset("local_dup_prt"),
        )
        preset_menu.add_command(
            label="Local: High-Speed Duplicate C1 -> C2 (Sec 5-1.5)",
            command=lambda: self._apply_preset("local_dup_fast"),
        )
        preset_menu.add_separator()
        preset_menu.add_command(
            label="On-Line: Interactive Terminal (KBD + PRT)",
            command=lambda: self._apply_preset("online_term"),
        )
        preset_menu.add_command(
            label="On-Line: Playback Tape -> Line & Print (Sec 5-2.8)",
            command=lambda: self._apply_preset("online_play"),
        )
        preset_menu.add_command(
            label="On-Line: Record from Line & Print (Sec 5-2.5)",
            command=lambda: self._apply_preset("online_rec"),
        )
        preset_menu.add_command(
            label="On-Line: Simultaneous Send & Receive Tapes (Sec 5-2.10)",
            command=lambda: self._apply_preset("online_dual"),
        )
        menubar.add_cascade(label="ASR Presets", menu=preset_menu)

        help_menu = tk.Menu(menubar, tearoff=0)
        help_menu.add_command(label="Quick Operation Guide", command=self._show_help)
        menubar.add_cascade(label="Help", menu=help_menu)

        self.root.config(menu=menubar)

    def _apply_preset(self, name: str) -> None:
        e = self.engine
        if name == "local_rec_kbd":
            e.set_device_mode("keyboard", DeviceMode.LOCAL)
            e.set_device_mode("playback", DeviceMode.OFF)
            e.set_device_mode("record", DeviceMode.LOCAL)
            e.set_device_mode("printer", DeviceMode.LOCAL)
        elif name == "local_play_prt":
            e.set_device_mode("keyboard", DeviceMode.OFF)
            e.set_device_mode("playback", DeviceMode.LOCAL)
            e.set_device_mode("record", DeviceMode.OFF)
            e.set_device_mode("printer", DeviceMode.LOCAL)
        elif name == "local_dup_prt":
            e.set_device_mode("keyboard", DeviceMode.OFF)
            e.set_device_mode("playback", DeviceMode.LOCAL)
            e.set_device_mode("record", DeviceMode.LOCAL)
            e.set_device_mode("printer", DeviceMode.LOCAL)
        elif name == "local_dup_fast":
            e.set_device_mode("keyboard", DeviceMode.OFF)
            e.set_device_mode("playback", DeviceMode.LOCAL)
            e.set_device_mode("record", DeviceMode.LOCAL)
            e.set_device_mode("printer", DeviceMode.OFF)
            self._speed_var.set("MAX")
            e.set_baud_rate(0)
        elif name == "online_term":
            e.set_online_switch(True)
            e.set_device_mode("keyboard", DeviceMode.LINE)
            e.set_device_mode("playback", DeviceMode.OFF)
            e.set_device_mode("record", DeviceMode.OFF)
            e.set_device_mode("printer", DeviceMode.LINE)
        elif name == "online_play":
            e.set_online_switch(True)
            e.set_device_mode("keyboard", DeviceMode.OFF)
            e.set_device_mode("playback", DeviceMode.LINE)
            e.set_device_mode("record", DeviceMode.OFF)
            e.set_device_mode("printer", DeviceMode.LINE)
        elif name == "online_rec":
            e.set_online_switch(True)
            e.set_device_mode("keyboard", DeviceMode.LINE)
            e.set_device_mode("playback", DeviceMode.OFF)
            e.set_device_mode("record", DeviceMode.LINE)
            e.set_device_mode("printer", DeviceMode.LINE)
        elif name == "online_dual":
            e.set_online_switch(True)
            e.set_duplex(DuplexMode.FULL)
            self._duplex_var.set("FULL")
            e.set_device_mode("keyboard", DeviceMode.OFF)
            e.set_device_mode("playback", DeviceMode.LINE)
            e.set_device_mode("record", DeviceMode.LINE)
            e.set_device_mode("printer", DeviceMode.LINE)
        self._append_log(f"Applied preset: {name}")

    # ------------------------------------------------------------------
    # Main Layout Construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        # 1. Top Connection / Line Interface Bar
        self._build_connection_bar()

        # 2. ASR Upper Unit (Cassette 1 | Switch Panel | Cassette 2)
        upper_outer = tk.Frame(self.root, bg=BG_HOUSING, padx=10, pady=6)
        upper_outer.pack(fill=tk.X)

        bezel = tk.Frame(
            upper_outer, bg=BG_BEZEL, padx=10, pady=8,
            highlightthickness=2, highlightbackground="#4D5056",
        )
        bezel.pack(fill=tk.X)

        # Title strip inside bezel
        hdr = tk.Frame(bezel, bg=BG_BEZEL)
        hdr.pack(fill=tk.X, pady=(0, 6))
        tk.Label(
            hdr,
            text="TEXAS INSTRUMENTS   silent 700®   MODEL 733 ASR",
            bg=BG_BEZEL, fg=FG_SILKSCREEN, font=("TkDefaultFont", 10, "bold"),
        ).pack(side=tk.LEFT)
        self._format_badge = tk.Label(
            hdr,
            text="FORMAT: LF-DELIMITED",
            bg="#26649E", fg="#FFFFFF", font=("TkFixedFont", 8, "bold"),
            padx=8, pady=1,
        )
        self._format_badge.pack(side=tk.RIGHT)

        upper_grid = tk.Frame(bezel, bg=BG_BEZEL)
        upper_grid.pack(fill=tk.X)
        upper_grid.columnconfigure(0, weight=1)
        upper_grid.columnconfigure(1, weight=2)
        upper_grid.columnconfigure(2, weight=1)

        self._deck_visuals: dict[int, CassetteVisual] = {}
        self._build_cassette_deck(upper_grid, unit_id=1).grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self._build_switch_panel(upper_grid).grid(row=0, column=1, sticky="nsew", padx=4)
        self._build_cassette_deck(upper_grid, unit_id=2).grid(row=0, column=2, sticky="nsew", padx=(8, 0))

        # 3. Lower KSR Thermal Printer & Console Unit
        lower_outer = tk.Frame(self.root, bg=BG_HOUSING, padx=10, pady=4)
        lower_outer.pack(fill=tk.BOTH, expand=True, pady=(0, 4))

        self._build_ksr_unit(lower_outer)

    # ------------------------------------------------------------------
    # 1. Line Interface / Connection Bar (Named PTY, Real TTY, Telnet)
    # ------------------------------------------------------------------
    def _build_connection_bar(self) -> None:
        bar = tk.Frame(self.root, bg="#181A1D", padx=10, pady=6)
        bar.pack(fill=tk.X)

        tk.Label(
            bar, text="LINE INTERFACE:", bg="#181A1D", fg="#D9D5CB",
            font=("TkDefaultFont", 8, "bold"),
        ).pack(side=tk.LEFT, padx=(0, 6))

        modes = [
            ("Named PTY", "pty"),
            ("Real TTY / Serial", "tty"),
            ("Telnet Client", "telnet"),
            ("Telnet Server", "telnet_server"),
        ]
        self._conn_combo = ttk.Combobox(
            bar,
            values=[label for label, _ in modes],
            state="readonly",
            width=16,
        )
        self._conn_mode_map = {label: val for label, val in modes}
        self._conn_rev_map = {val: label for label, val in modes}
        self._conn_combo.set("Named PTY")
        self._conn_combo.pack(side=tk.LEFT, padx=(0, 8))
        self._conn_combo.bind("<<ComboboxSelected>>", self._on_conn_kind_change)

        # Dynamic parameter frame
        self._conn_params = tk.Frame(bar, bg="#181A1D")
        self._conn_params.pack(side=tk.LEFT, fill=tk.X, expand=True)

        # Right side connect button + LEDs + status
        right = tk.Frame(bar, bg="#181A1D")
        right.pack(side=tk.RIGHT)

        self._btn_connect = tk.Button(
            right, text="Connect", width=10,
            bg=BTN_ROCKER_GREEN, fg="#FFFFFF", font=("TkDefaultFont", 8, "bold"),
            relief=tk.RAISED, command=self._toggle_connect,
        )
        self._btn_connect.pack(side=tk.LEFT, padx=(6, 8))

        tk.Label(right, text="TX", bg="#181A1D", fg=FG_MUTED, font=("TkFixedFont", 7, "bold")).pack(side=tk.LEFT)
        self._tx_led = LEDLamp(right, diameter=10, on_color=LED_AMBER_ON, bg="#181A1D")
        self._tx_led.pack(side=tk.LEFT, padx=(2, 6))

        tk.Label(right, text="RX", bg="#181A1D", fg=FG_MUTED, font=("TkFixedFont", 7, "bold")).pack(side=tk.LEFT)
        self._rx_led = LEDLamp(right, diameter=10, on_color=LED_GREEN_ON, bg="#181A1D")
        self._rx_led.pack(side=tk.LEFT, padx=(2, 8))

        self._conn_status_lbl = tk.Label(
            right, text="Disconnected", bg="#181A1D", fg="#E8C26A",
            font=("TkFixedFont", 8), anchor="e",
        )
        self._conn_status_lbl.pack(side=tk.LEFT)

        self._render_conn_params()

    def _on_conn_kind_change(self, _event=None) -> None:
        label = self._conn_combo.get()
        kind = self._conn_mode_map.get(label, "pty")
        self._conn_kind_var.set(kind)
        if kind == "telnet_server" and self._telnet_port_var.get() == "2323":
            self._telnet_port_var.set("7330")
        elif kind == "telnet" and self._telnet_port_var.get() == "7330":
            self._telnet_port_var.set("2323")
        self._render_conn_params()

    def _render_conn_params(self) -> None:
        for w in self._conn_params.winfo_children():
            w.destroy()

        kind = self._conn_kind_var.get()
        if kind == "pty":
            tk.Label(self._conn_params, text="PTY Symlink Path:", bg="#181A1D", fg=FG_SILKSCREEN, font=("TkDefaultFont", 8)).pack(side=tk.LEFT)
            tk.Entry(self._conn_params, textvariable=self._pty_path_var, width=24, bg="#2B2E33", fg="#FFFFFF", insertbackground="#FFFFFF", font=("TkFixedFont", 8)).pack(side=tk.LEFT, padx=4)
            tk.Button(
                self._conn_params, text="Copy Path", bg=BTN_BG, fg=BTN_FG,
                font=("TkDefaultFont", 7), command=self._copy_pty_path,
            ).pack(side=tk.LEFT, padx=2)
        elif kind == "tty":
            tk.Label(self._conn_params, text="Device:", bg="#181A1D", fg=FG_SILKSCREEN, font=("TkDefaultFont", 8)).pack(side=tk.LEFT)
            tk.Entry(self._conn_params, textvariable=self._tty_path_var, width=18, bg="#2B2E33", fg="#FFFFFF", insertbackground="#FFFFFF", font=("TkFixedFont", 8)).pack(side=tk.LEFT, padx=4)
            tk.Label(self._conn_params, text="Baud:", bg="#181A1D", fg=FG_SILKSCREEN, font=("TkDefaultFont", 8)).pack(side=tk.LEFT, padx=(4, 2))
            ttk.Combobox(
                self._conn_params, textvariable=self._tty_baud_var, width=7, state="readonly",
                values=["110", "150", "300", "1200", "2400", "4800", "9600", "19200", "38400", "115200"],
            ).pack(side=tk.LEFT, padx=2)
            tk.Label(self._conn_params, text="Mode:", bg="#181A1D", fg=FG_SILKSCREEN, font=("TkDefaultFont", 8)).pack(side=tk.LEFT, padx=(4, 2))
            ttk.Combobox(
                self._conn_params, textvariable=self._tty_frame_var, width=5, state="readonly",
                values=["8N1", "7E1", "7O1", "7N2", "8N2"],
            ).pack(side=tk.LEFT, padx=2)
        else:
            lbl = "Bind Host:" if kind == "telnet_server" else "Host:"
            tk.Label(self._conn_params, text=lbl, bg="#181A1D", fg=FG_SILKSCREEN, font=("TkDefaultFont", 8)).pack(side=tk.LEFT)
            tk.Entry(self._conn_params, textvariable=self._telnet_host_var, width=16, bg="#2B2E33", fg="#FFFFFF", insertbackground="#FFFFFF", font=("TkFixedFont", 8)).pack(side=tk.LEFT, padx=4)
            tk.Label(self._conn_params, text="Port:", bg="#181A1D", fg=FG_SILKSCREEN, font=("TkDefaultFont", 8)).pack(side=tk.LEFT)
            tk.Entry(self._conn_params, textvariable=self._telnet_port_var, width=6, bg="#2B2E33", fg="#FFFFFF", insertbackground="#FFFFFF", font=("TkFixedFont", 8)).pack(side=tk.LEFT, padx=4)
            tk.Checkbutton(
                self._conn_params, text="Telnet IAC", variable=self._telnet_iac_var,
                bg="#181A1D", fg=FG_SILKSCREEN, selectcolor="#2B2E33",
                activebackground="#181A1D", activeforeground="#FFFFFF", font=("TkDefaultFont", 8),
            ).pack(side=tk.LEFT, padx=4)

    def _copy_pty_path(self) -> None:
        path = self._pty_path_var.get().strip()
        if not path and self.engine.transport is not None:
            path = getattr(self.engine.transport, "slave_name", "")
        if path:
            self.root.clipboard_clear()
            self.root.clipboard_append(path)
            self._append_log(f"Copied PTY path to clipboard: {path}")

    def _toggle_connect(self) -> None:
        if self.engine.transport_connected:
            self.engine.disconnect()
            return

        kind = self._conn_kind_var.get()
        frame_str = self._tty_frame_var.get()
        bytesize = int(frame_str[0]) if len(frame_str) >= 1 else 8
        parity = frame_str[1] if len(frame_str) >= 2 else "N"
        stopbits = float(frame_str[2]) if len(frame_str) >= 3 else 1.0

        try:
            port = int(self._telnet_port_var.get().strip())
        except ValueError:
            messagebox.showerror("Invalid Port", "Please enter a valid numeric TCP port.")
            return

        cfg = TransportConfig(
            kind=kind,
            path=self._pty_path_var.get().strip() if kind == "pty" else self._tty_path_var.get().strip(),
            baudrate=int(self._tty_baud_var.get()),
            bytesize=bytesize,
            parity=parity,
            stopbits=stopbits,
            host=self._telnet_host_var.get().strip(),
            port=port,
            telnet_iac=self._telnet_iac_var.get(),
        )
        try:
            info = self.engine.connect(cfg)
            self._append_log(f"Line connected: {info}")
        except Exception as exc:
            messagebox.showerror("Connection Error", str(exc))

    # ------------------------------------------------------------------
    # 2A. Cassette Deck Wing (Cassette 1 & Cassette 2)
    # ------------------------------------------------------------------
    def _build_cassette_deck(self, parent: tk.Widget, unit_id: int) -> tk.Frame:
        frame = tk.Frame(
            parent, bg=BG_DECK, padx=8, pady=6,
            highlightthickness=1, highlightbackground=BORDER_LINE,
        )
        tk.Label(
            frame, text=f"CASSETTE {unit_id} DECK",
            bg=BG_DECK, fg=FG_SILKSCREEN, font=("TkDefaultFont", 9, "bold"),
        ).pack(pady=(0, 4))

        vis = CassetteVisual(frame, unit_id=unit_id)
        vis.pack(pady=(0, 6))
        self._deck_visuals[unit_id] = vis

        # Editable file/directory path entry
        path_row = tk.Frame(frame, bg=BG_DECK)
        path_row.pack(fill=tk.X, pady=(0, 4))
        tk.Entry(
            path_row, textvariable=self._cass_path_vars[unit_id],
            bg="#191B1E", fg="#F0ECE1", insertbackground="#FFFFFF",
            font=("TkFixedFont", 8),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)

        # Load / Save / New / Eject buttons
        btn_row1 = tk.Frame(frame, bg=BG_DECK)
        btn_row1.pack(fill=tk.X, pady=1)
        tk.Button(
            btn_row1, text="Load File", bg=BTN_ROCKER_BLUE, fg="#FFFFFF",
            font=("TkDefaultFont", 8, "bold"), padx=4, pady=2,
            command=lambda u=unit_id: self._load_from_path_or_dialog(u),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 2))
        tk.Button(
            btn_row1, text="Save File", bg=BTN_ROCKER_GREEN, fg="#FFFFFF",
            font=("TkDefaultFont", 8, "bold"), padx=4, pady=2,
            command=lambda u=unit_id: self._save_cassette_dialog(u, ask_if_empty=True),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(2, 0))

        btn_row2 = tk.Frame(frame, bg=BG_DECK)
        btn_row2.pack(fill=tk.X, pady=(3, 0))
        tk.Button(
            btn_row2, text="Save As...", bg=BTN_BG, fg=BTN_FG,
            font=("TkDefaultFont", 7), padx=3, pady=1,
            command=lambda u=unit_id: self._save_cassette_dialog(u, force_dialog=True),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 2))
        tk.Button(
            btn_row2, text="New Blank", bg=BTN_BG, fg=BTN_FG,
            font=("TkDefaultFont", 7), padx=3, pady=1,
            command=lambda u=unit_id: self._new_blank(u),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)
        tk.Button(
            btn_row2, text="Eject", bg=BTN_BG, fg=BTN_FG,
            font=("TkDefaultFont", 7), padx=3, pady=1,
            command=lambda u=unit_id: self.engine.eject_cassette(u),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(2, 0))

        # Write-enable tab checkbox
        tk.Checkbutton(
            frame, text="Write-Enable Tab Installed",
            variable=self._cass_write_vars[unit_id],
            bg=BG_DECK, fg=FG_MUTED, selectcolor="#191B1E",
            activebackground=BG_DECK, activeforeground="#FFFFFF",
            font=("TkDefaultFont", 7),
            command=lambda u=unit_id: self.engine.set_write_enabled(u, self._cass_write_vars[u].get()),
        ).pack(anchor="w", pady=(3, 0))

        return frame

    def _load_from_path_or_dialog(self, unit_id: int) -> None:
        raw = self._cass_path_vars[unit_id].get().strip()
        expanded = os.path.expanduser(raw) if raw else ""
        if expanded and os.path.isfile(expanded):
            self._do_load_file(unit_id, expanded)
            return
        initial_dir = expanded if (expanded and os.path.isdir(expanded)) else os.getcwd()
        self._browse_and_load(unit_id, initial_dir=initial_dir)

    def _browse_and_load(self, unit_id: int, initial_dir: Optional[str] = None) -> None:
        path = filedialog.askopenfilename(
            title=f"Load File into Cassette {unit_id}",
            initialdir=initial_dir or os.getcwd(),
            filetypes=[("All Files", "*.*"), ("Text / ASCII", "*.txt *.asc *.asm *.bas"), ("Binary / Tape", "*.bin *.tap *.cas")],
        )
        if path:
            self._do_load_file(unit_id, path)

    def _do_load_file(self, unit_id: int, path: str) -> None:
        try:
            cass = self.engine.load_file_to_cassette(
                unit_id, path, write_enabled=self._cass_write_vars[unit_id].get()
            )
            self._cass_path_vars[unit_id].set(cass.filepath or path)
        except Exception as exc:
            messagebox.showerror("Load Error", f"Could not load Cassette {unit_id}:\n{exc}")

    def _save_cassette_dialog(
        self,
        unit_id: int,
        ask_if_empty: bool = True,
        force_dialog: bool = False,
    ) -> None:
        tr = self.engine.cassettes[unit_id]
        if not tr.inserted or tr.cassette is None:
            messagebox.showwarning("No Tape", f"Cassette {unit_id} has no tape inserted.")
            return

        entered = self._cass_path_vars[unit_id].get().strip()
        target = os.path.expanduser(entered) if entered else (tr.cassette.filepath or "")

        if force_dialog or not target or os.path.isdir(target):
            initial_dir = target if (target and os.path.isdir(target)) else os.getcwd()
            default_name = f"cassette_{unit_id}.{'bin' if self.engine.tape_format is TapeFormat.CONT else 'txt'}"
            chosen = filedialog.asksaveasfilename(
                title=f"Save Cassette {unit_id} to File",
                initialdir=initial_dir,
                initialfile=default_name,
                filetypes=[("All Files", "*.*"), ("Text / LF", "*.txt"), ("Binary / Tape", "*.bin *.tap")],
            )
            if not chosen:
                return
            target = chosen
        elif not ask_if_empty and not target:
            return

        try:
            saved = self.engine.save_cassette_to_file(unit_id, target)
            self._cass_path_vars[unit_id].set(saved)
        except Exception as exc:
            messagebox.showerror("Save Error", f"Could not save Cassette {unit_id}:\n{exc}")

    def _new_blank(self, unit_id: int) -> None:
        self.engine.new_blank_cassette(unit_id)
        self._cass_path_vars[unit_id].set("")
        self._cass_write_vars[unit_id].set(True)

    # ------------------------------------------------------------------
    # 2B. Authentic 3-Row ASR Upper Switch Panel (Figure 4-2)
    # ------------------------------------------------------------------
    def _build_switch_panel(self, parent: tk.Widget) -> tk.Frame:
        panel = tk.Frame(
            parent, bg=BG_PANEL, padx=10, pady=6,
            highlightthickness=1, highlightbackground=BORDER_LINE,
        )

        # ---- TOP ROW: CASSETTE 1 | ROLE SWITCH | CASSETTE 2 ----
        row1 = tk.Frame(panel, bg=BG_PANEL)
        row1.pack(fill=tk.X, pady=(0, 5))

        # Cassette 1 motion & lamps
        c1_grp = tk.Frame(row1, bg=BG_PANEL)
        c1_grp.pack(side=tk.LEFT, expand=True)
        tk.Label(c1_grp, text="CASSETTE 1", bg=BG_PANEL, fg=FG_SILKSCREEN, font=("TkDefaultFont", 8, "bold")).grid(row=0, column=0, columnspan=4, pady=(0, 3))

        self._make_rocker(c1_grp, "REWIND", "STOP", lambda: self.engine.cassette_rewind(1), lambda: self.engine.cassette_stop(1)).grid(row=1, column=0, padx=3)
        self._make_rocker(c1_grp, "LOAD/FF", "STOP", lambda: self.engine.cassette_load_ff(1), lambda: self.engine.cassette_stop(1)).grid(row=1, column=1, padx=3)

        c1_lamps = tk.Frame(c1_grp, bg=BG_PANEL)
        c1_lamps.grid(row=1, column=2, padx=(6, 2))
        self._c1_rec_led = self._labeled_led(c1_lamps, "RECORD", LED_RED_ON, side="left")
        self._c1_rdy_led = self._labeled_led(c1_lamps, "READY", LED_GREEN_ON, side="left")
        self._c1_end_led = self._labeled_led(c1_lamps, "END", LED_AMBER_ON, side="left")
        self._c1_ply_led = self._labeled_led(c1_lamps, "PLAYBACK", LED_GREEN_ON, side="left")

        # Center role selector rocker
        mid_role = tk.Frame(row1, bg=BG_PANEL, padx=8)
        mid_role.pack(side=tk.LEFT)
        tk.Label(mid_role, text="MODE", bg=BG_PANEL, fg=FG_MUTED, font=("TkDefaultFont", 7, "bold")).pack(pady=(0, 4))
        self._btn_role_c1_rec = tk.Button(
            mid_role, text="C1 REC\nC2 PLAY", width=8,
            bg=BTN_BG, fg=BTN_FG, font=("TkFixedFont", 7, "bold"),
            command=lambda: self.engine.set_cassette_roles(playback_unit=2),
        )
        self._btn_role_c1_rec.pack(pady=1)
        self._btn_role_c1_ply = tk.Button(
            mid_role, text="C1 PLAY\nC2 REC", width=8,
            bg=BTN_BG, fg=BTN_FG, font=("TkFixedFont", 7, "bold"),
            command=lambda: self.engine.set_cassette_roles(playback_unit=1),
        )
        self._btn_role_c1_ply.pack(pady=1)

        # Cassette 2 lamps & motion
        c2_grp = tk.Frame(row1, bg=BG_PANEL)
        c2_grp.pack(side=tk.LEFT, expand=True)
        tk.Label(c2_grp, text="CASSETTE 2", bg=BG_PANEL, fg=FG_SILKSCREEN, font=("TkDefaultFont", 8, "bold")).grid(row=0, column=0, columnspan=4, pady=(0, 3))

        c2_lamps = tk.Frame(c2_grp, bg=BG_PANEL)
        c2_lamps.grid(row=1, column=0, padx=(2, 6))
        self._c2_ply_led = self._labeled_led(c2_lamps, "PLAYBACK", LED_GREEN_ON, side="right")
        self._c2_rdy_led = self._labeled_led(c2_lamps, "READY", LED_GREEN_ON, side="right")
        self._c2_end_led = self._labeled_led(c2_lamps, "END", LED_AMBER_ON, side="right")
        self._c2_rec_led = self._labeled_led(c2_lamps, "RECORD", LED_RED_ON, side="right")

        self._make_rocker(c2_grp, "REWIND", "STOP", lambda: self.engine.cassette_rewind(2), lambda: self.engine.cassette_stop(2)).grid(row=1, column=1, padx=3)
        self._make_rocker(c2_grp, "LOAD/FF", "STOP", lambda: self.engine.cassette_load_ff(2), lambda: self.engine.cassette_stop(2)).grid(row=1, column=2, padx=3)

        # Horizontal divider
        tk.Frame(panel, bg=BORDER_LINE, height=1).pack(fill=tk.X, pady=4)

        # ---- MIDDLE ROW: PLAYBACK CONTROL | RECORD CONTROL ----
        row2 = tk.Frame(panel, bg=BG_PANEL)
        row2.pack(fill=tk.X, pady=2)

        # Left: PLAYBACK CONTROL
        pb_box = tk.Frame(row2, bg=BG_PANEL)
        pb_box.pack(side=tk.LEFT, expand=True, padx=(0, 8))
        tk.Label(pb_box, text="PLAYBACK CONTROL", bg=BG_PANEL, fg=FG_SILKSCREEN, font=("TkDefaultFont", 8, "bold")).grid(row=0, column=0, columnspan=4, pady=(0, 4))

        self._make_rocker(
            pb_box, "CONT\nSTART", "STOP",
            self.engine.playback_cont_start, self.engine.playback_stop,
            top_color=BTN_ROCKER_GREEN, bot_color=BTN_ROCKER_RED,
        ).grid(row=1, column=0, padx=3)
        self._make_rocker(
            pb_box, "BLOCK\nFWD", "REV",
            self.engine.playback_block_fwd, self.engine.playback_block_rev,
        ).grid(row=1, column=1, padx=3)

        char_col = tk.Frame(pb_box, bg=BG_PANEL)
        char_col.grid(row=1, column=2, padx=3)
        tk.Button(
            char_col, text="CHAR\nFWD", width=6, height=3,
            bg=BTN_BG, fg=BTN_FG, font=("TkFixedFont", 7, "bold"),
            activebackground=BTN_ACTIVE, activeforeground="#FFFFFF",
            command=self.engine.playback_char_fwd,
        ).pack()

        pb_lamps = tk.Frame(pb_box, bg=BG_PANEL)
        pb_lamps.grid(row=1, column=3, padx=(6, 0))
        tk.Label(pb_lamps, text="ON", bg=BG_PANEL, fg=FG_SILKSCREEN, font=("TkFixedFont", 7, "bold")).pack()
        self._pb_on_led = LEDLamp(pb_lamps, diameter=14, on_color=LED_GREEN_ON)
        self._pb_on_led.pack(pady=(1, 8))
        tk.Label(pb_lamps, text="ERROR", bg=BG_PANEL, fg=FG_SILKSCREEN, font=("TkFixedFont", 7, "bold")).pack()
        self._pb_err_led = LEDLamp(pb_lamps, diameter=14, on_color=LED_RED_ON)
        self._pb_err_led.pack(pady=(1, 0))

        # Vertical divider
        tk.Frame(row2, bg=BORDER_LINE, width=1).pack(side=tk.LEFT, fill=tk.Y, padx=6)

        # Right: RECORD CONTROL
        rec_box = tk.Frame(row2, bg=BG_PANEL)
        rec_box.pack(side=tk.LEFT, expand=True, padx=(8, 0))
        tk.Label(rec_box, text="RECORD CONTROL", bg=BG_PANEL, fg=FG_SILKSCREEN, font=("TkDefaultFont", 8, "bold")).grid(row=0, column=0, columnspan=3, pady=(0, 3))

        # CHARACTER 8-LED indicator bar + TAPE FORMAT switch
        char_fmt = tk.Frame(rec_box, bg=BG_PANEL)
        char_fmt.grid(row=1, column=0, padx=(0, 8))

        tk.Label(char_fmt, text="CHARACTER  (BIT 1 → BIT 8)", bg=BG_PANEL, fg=FG_MUTED, font=("TkFixedFont", 7, "bold")).pack()
        led_bar = tk.Frame(char_fmt, bg="#101214", padx=5, pady=3, highlightthickness=1, highlightbackground="#52565E")
        led_bar.pack(pady=(1, 2))
        self._char_leds: list[LEDLamp] = []
        for _ in range(8):
            lamp = LEDLamp(led_bar, diameter=11, on_color=LED_RED_ON, bg="#101214")
            lamp.pack(side=tk.LEFT, padx=2)
            self._char_leds.append(lamp)

        self._char_hex_lbl = tk.Label(
            char_fmt, text="0x00  NUL", bg=BG_PANEL, fg="#E8C26A",
            font=("TkFixedFont", 7, "bold"),
        )
        self._char_hex_lbl.pack(pady=(0, 4))

        # Prominent CONT (Binary) vs LF Delimited toggle buttons!
        tk.Label(char_fmt, text="TAPE FORMAT", bg=BG_PANEL, fg=FG_SILKSCREEN, font=("TkDefaultFont", 7, "bold")).pack()
        fmt_row = tk.Frame(char_fmt, bg=BG_PANEL)
        fmt_row.pack(pady=(2, 0))
        self._btn_fmt_cont = tk.Button(
            fmt_row, text="CONT (Binary)", width=13,
            bg=BTN_BG, fg=BTN_FG, font=("TkFixedFont", 7, "bold"),
            command=lambda: self.engine.set_tape_format(TapeFormat.CONT),
        )
        self._btn_fmt_cont.pack(side=tk.LEFT, padx=(0, 2))
        self._btn_fmt_lf = tk.Button(
            fmt_row, text="LF Delimited", width=12,
            bg=BTN_BG, fg=BTN_FG, font=("TkFixedFont", 7, "bold"),
            command=lambda: self.engine.set_tape_format(TapeFormat.LF),
        )
        self._btn_fmt_lf.pack(side=tk.LEFT, padx=(2, 0))

        # PRINT / ERASE rocker
        self._make_rocker(
            rec_box, "PRINT", "ERASE",
            self.engine.record_print_buffer, self.engine.record_erase_buffer,
        ).grid(row=1, column=1, padx=3)

        # RECORD ON / OFF + ON lamp
        rec_on_col = tk.Frame(rec_box, bg=BG_PANEL)
        rec_on_col.grid(row=1, column=2, padx=3)
        self._rec_on_led = LEDLamp(rec_on_col, diameter=14, on_color=LED_RED_ON)
        self._rec_on_led.pack(pady=(0, 3))
        self._make_rocker(
            rec_on_col, "ON", "OFF",
            self.engine.record_set_on, lambda: self.engine.record_off(flush=True),
            top_color=BTN_ROCKER_RED, bot_color=BTN_BG,
        ).pack()

        # Horizontal divider
        tk.Frame(panel, bg=BORDER_LINE, height=1).pack(fill=tk.X, pady=4)

        # ---- BOTTOM ROW: DEVICE FUNCTION SWITCHES (LINE / OFF / LOCAL) ----
        row3 = tk.Frame(panel, bg=BG_PANEL)
        row3.pack(fill=tk.X, pady=(2, 0))

        self._dev_switches: dict[str, ThreeWaySwitch] = {}
        for dev, label in (
            ("keyboard", "KEYBOARD"),
            ("playback", "PLAYBACK"),
            ("record", "RECORD"),
            ("printer", "PRINTER"),
        ):
            sw = ThreeWaySwitch(
                row3,
                title=label,
                initial=getattr(self.engine, f"{dev}_mode"),
                on_change=lambda m, d=dev: self.engine.set_device_mode(d, m),
            )
            sw.pack(side=tk.LEFT, expand=True)
            self._dev_switches[dev] = sw

        return panel

    def _make_rocker(
        self,
        parent: tk.Widget,
        top_text: str,
        bot_text: str,
        top_cmd: Callable[[], object],
        bot_cmd: Callable[[], object],
        top_color: str = BTN_BG,
        bot_color: str = BTN_BG,
    ) -> tk.Frame:
        box = tk.Frame(parent, bg="#121315", padx=2, pady=2, highlightthickness=1, highlightbackground="#52565E")
        tk.Button(
            box, text=top_text, width=7, height=2,
            bg=top_color, fg=BTN_FG, font=("TkFixedFont", 7, "bold"),
            activebackground=BTN_ACTIVE, activeforeground="#FFFFFF",
            bd=1, relief=tk.RAISED, command=top_cmd,
        ).pack(pady=(0, 1))
        tk.Button(
            box, text=bot_text, width=7, height=1,
            bg=bot_color, fg=BTN_FG, font=("TkFixedFont", 7, "bold"),
            activebackground=BTN_ACTIVE, activeforeground="#FFFFFF",
            bd=1, relief=tk.RAISED, command=bot_cmd,
        ).pack()
        return box

    def _labeled_led(
        self,
        parent: tk.Widget,
        text: str,
        color: str,
        side: str = "left",
    ) -> LEDLamp:
        row = tk.Frame(parent, bg=BG_PANEL)
        row.pack(fill=tk.X, pady=1)
        lamp = LEDLamp(row, diameter=12, on_color=color)
        lbl = tk.Label(row, text=text, bg=BG_PANEL, fg=FG_SILKSCREEN, font=("TkFixedFont", 7, "bold"), width=9, anchor="w" if side == "left" else "e")
        if side == "left":
            lamp.pack(side=tk.LEFT, padx=(0, 3))
            lbl.pack(side=tk.LEFT)
        else:
            lbl.pack(side=tk.LEFT, padx=(0, 3))
            lamp.pack(side=tk.LEFT)
        return lamp

    # ------------------------------------------------------------------
    # 3. Lower KSR Thermal Printer, Controls & Special Keys
    # ------------------------------------------------------------------
    def _build_ksr_unit(self, parent: tk.Widget) -> None:
        ksr_main = tk.Frame(parent, bg=BG_HOUSING)
        ksr_main.pack(fill=tk.BOTH, expand=True)

        # Left: 80-Column Thermal Printer Paper
        printer_frame = tk.Frame(
            ksr_main, bg="#4A4D52", padx=3, pady=3,
            highlightthickness=1, highlightbackground="#33363A",
        )
        printer_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 8))

        # 80-column ruler header
        ruler_bar = tk.Frame(printer_frame, bg=PAPER_RULER_BG, padx=4, pady=2)
        ruler_bar.pack(fill=tk.X)
        ruler_str = "".join(
            str((i // 10) % 10) if i % 10 == 0 and i > 0 else ("+" if i % 5 == 0 else ".")
            for i in range(1, 81)
        )
        tk.Label(
            ruler_bar, text=ruler_str, bg=PAPER_RULER_BG, fg=PAPER_RULER_FG,
            font=("TkFixedFont", 10), anchor="w",
        ).pack(side=tk.LEFT)
        self._col_lbl = tk.Label(
            ruler_bar, text="COL 01", bg=PAPER_RULER_BG, fg="#3C362B",
            font=("TkFixedFont", 8, "bold"),
        )
        self._col_lbl.pack(side=tk.RIGHT)

        # Paper Text widget
        paper_wrap = tk.Frame(printer_frame, bg=PAPER_BG)
        paper_wrap.pack(fill=tk.BOTH, expand=True)
        self._paper = tk.Text(
            paper_wrap,
            width=82,
            height=16,
            bg=PAPER_BG,
            fg=PAPER_FG,
            insertbackground="#A8322D",
            font=("TkFixedFont", 10),
            wrap=tk.NONE,
            bd=0,
            padx=6,
            pady=4,
            undo=False,
        )
        scroll_y = tk.Scrollbar(paper_wrap, command=self._paper.yview)
        self._paper.configure(yscrollcommand=scroll_y.set)
        scroll_y.pack(side=tk.RIGHT, fill=tk.Y)
        self._paper.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        # Capture direct keyboard typing on the thermal paper!
        self._paper.bind("<Key>", self._on_paper_key)

        # Special ASR Keyboard Keys + Record Buffer Preview under paper
        kbd_bar = tk.Frame(printer_frame, bg="#2A2D31", padx=6, pady=4)
        kbd_bar.pack(fill=tk.X)

        keys = [
            ("TAPE ◄", self.engine.tape_edit_backspace),
            ("TAPE ►", self.engine.tape_edit_forward),
            ("PAPER ADV", self.engine.paper_advance),
            ("CR", lambda: self.engine.send_keyboard_bytes(b"\r")),
            ("LF", lambda: self.engine.send_keyboard_bytes(b"\n")),
            ("ESC", lambda: self.engine.send_keyboard_bytes(b"\x1b")),
            ("RUBOUT", lambda: self.engine.send_keyboard_bytes(b"\x7f")),
            ("HERE IS", self.engine.send_here_is),
            ("BREAK", self.engine.send_break),
        ]
        for lbl, cmd in keys:
            tk.Button(
                kbd_bar, text=lbl, bg=BTN_BG, fg=BTN_FG,
                font=("TkFixedFont", 7, "bold"), padx=5, pady=1,
                command=cmd,
            ).pack(side=tk.LEFT, padx=2)

        tk.Button(
            kbd_bar, text="Clear Paper", bg="#503535", fg="#FFFFFF",
            font=("TkDefaultFont", 7), padx=5, pady=1, command=self._clear_paper,
        ).pack(side=tk.RIGHT, padx=2)
        tk.Checkbutton(
            kbd_bar, text="Hex/Ctrl", variable=self._hex_view_var,
            bg="#2A2D31", fg=FG_SILKSCREEN, selectcolor="#181A1D",
            activebackground="#2A2D31", activeforeground="#FFFFFF",
            font=("TkDefaultFont", 7),
        ).pack(side=tk.RIGHT, padx=4)

        # Record Buffer live preview line
        buf_bar = tk.Frame(printer_frame, bg="#1E2023", padx=6, pady=3)
        buf_bar.pack(fill=tk.X)
        self._rec_buf_lbl = tk.Label(
            buf_bar, text="REC BUF [00/86]:", bg="#1E2023", fg="#B5E890",
            font=("TkFixedFont", 8), anchor="w",
        )
        self._rec_buf_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)

        # Right: KSR Switches & Settings Plate
        ksr_side = tk.Frame(
            ksr_main, bg=BG_BEZEL, padx=10, pady=8, width=230,
            highlightthickness=1, highlightbackground=BORDER_LINE,
        )
        ksr_side.pack(side=tk.RIGHT, fill=tk.Y)
        ksr_side.pack_propagate(False)

        tk.Label(
            ksr_side, text="KSR TERMINAL CONTROLS", bg=BG_BEZEL, fg=FG_SILKSCREEN,
            font=("TkDefaultFont", 8, "bold"),
        ).pack(pady=(0, 6))

        # ON-LINE & POWER switches (Figure 4-3)
        pwr_row = tk.Frame(ksr_side, bg=BG_BEZEL)
        pwr_row.pack(fill=tk.X, pady=(0, 8))

        onl_box = tk.Frame(pwr_row, bg=BG_PANEL, padx=6, pady=4)
        onl_box.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 3))
        self._online_led = LEDLamp(onl_box, diameter=12, on_color=LED_GREEN_ON)
        self._online_led.pack()
        self._btn_online = tk.Button(
            onl_box, text="ON-LINE", width=9, font=("TkFixedFont", 7, "bold"),
            command=lambda: self.engine.set_online_switch(not self.engine.online_switch),
        )
        self._btn_online.pack(pady=(3, 0))

        pwr_box = tk.Frame(pwr_row, bg=BG_PANEL, padx=6, pady=4)
        pwr_box.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(3, 0))
        self._power_led = LEDLamp(pwr_box, diameter=12, on_color=LED_RED_ON)
        self._power_led.pack()
        self._btn_power = tk.Button(
            pwr_box, text="POWER ON", width=9, font=("TkFixedFont", 7, "bold"),
            command=lambda: self.engine.set_power(not self.engine.power_on),
        )
        self._btn_power.pack(pady=(3, 0))

        # Under-cover KSR settings
        settings = tk.Frame(ksr_side, bg=BG_PANEL, padx=8, pady=6)
        settings.pack(fill=tk.X, pady=(0, 6))

        # DUPLEX
        r = tk.Frame(settings, bg=BG_PANEL)
        r.pack(fill=tk.X, pady=2)
        tk.Label(r, text="DUPLEX:", bg=BG_PANEL, fg=FG_SILKSCREEN, font=("TkDefaultFont", 8), width=10, anchor="w").pack(side=tk.LEFT)
        dp_cb = ttk.Combobox(r, textvariable=self._duplex_var, values=["FULL", "HALF"], state="readonly", width=8)
        dp_cb.pack(side=tk.RIGHT)
        dp_cb.bind("<<ComboboxSelected>>", lambda _e: self.engine.set_duplex(DuplexMode(self._duplex_var.get())))

        # SPEED (Baud)
        r = tk.Frame(settings, bg=BG_PANEL)
        r.pack(fill=tk.X, pady=2)
        tk.Label(r, text="SPEED:", bg=BG_PANEL, fg=FG_SILKSCREEN, font=("TkDefaultFont", 8), width=10, anchor="w").pack(side=tk.LEFT)
        sp_cb = ttk.Combobox(r, textvariable=self._speed_var, values=["110", "150", "300", "1200", "MAX"], state="readonly", width=8)
        sp_cb.pack(side=tk.RIGHT)
        sp_cb.bind(
            "<<ComboboxSelected>>",
            lambda _e: self.engine.set_baud_rate(0 if self._speed_var.get() == "MAX" else int(self._speed_var.get())),
        )

        # LINE DELIMITER
        r = tk.Frame(settings, bg=BG_PANEL)
        r.pack(fill=tk.X, pady=2)
        tk.Label(r, text="LINE DELIM:", bg=BG_PANEL, fg=FG_SILKSCREEN, font=("TkDefaultFont", 8), width=10, anchor="w").pack(side=tk.LEFT)
        dl_cb = ttk.Combobox(r, textvariable=self._delim_var, values=["LF", "CR", "CRLF"], state="readonly", width=8)
        dl_cb.pack(side=tk.RIGHT)
        dl_cb.bind(
            "<<ComboboxSelected>>",
            lambda _e: self.engine.set_line_delimiter(LineDelimiter(self._delim_var.get())),
        )

        # ENTER KEY SENDS
        r = tk.Frame(settings, bg=BG_PANEL)
        r.pack(fill=tk.X, pady=2)
        tk.Label(r, text="ENTER KEY:", bg=BG_PANEL, fg=FG_SILKSCREEN, font=("TkDefaultFont", 8), width=10, anchor="w").pack(side=tk.LEFT)
        ttk.Combobox(r, textvariable=self._enter_mode_var, values=["LF", "CR", "CRLF"], state="readonly", width=8).pack(side=tk.RIGHT)

        # RDC / ADC toggle
        tk.Checkbutton(
            settings, text="Remote Device Ctrl (DC1-4 / DLE)",
            variable=self._rdc_var, bg=BG_PANEL, fg=FG_SILKSCREEN,
            selectcolor="#151719", activebackground=BG_PANEL, activeforeground="#FFFFFF",
            font=("TkDefaultFont", 7),
            command=self._on_rdc_toggle,
        ).pack(anchor="w", pady=(4, 0))

        # Erase full record cassette button (Sec 4-7)
        tk.Button(
            ksr_side, text="Erase Record Cassette...", bg="#6B2B2B", fg="#FFFFFF",
            font=("TkDefaultFont", 8, "bold"), command=self._confirm_erase_tape,
        ).pack(fill=tk.X, pady=(4, 6))

        # Event Log box
        tk.Label(ksr_side, text="ACTIVITY LOG", bg=BG_BEZEL, fg=FG_MUTED, font=("TkDefaultFont", 7, "bold")).pack(anchor="w")
        self._log_box = tk.Text(
            ksr_side, height=6, bg="#131517", fg="#B5BAC4",
            font=("TkFixedFont", 7), wrap=tk.WORD, state=tk.DISABLED, bd=0,
        )
        self._log_box.pack(fill=tk.BOTH, expand=True)

    def _on_rdc_toggle(self) -> None:
        self.engine.rdc_enabled = self._rdc_var.get()
        self._append_log(f"RDC/ADC {'ENABLED' if self.engine.rdc_enabled else 'DISABLED'}")

    def _confirm_erase_tape(self) -> None:
        u = self.engine.record_unit
        if messagebox.askyesno(
            "Erase Cassette",
            f"Erase all blocks on Cassette {u} (current RECORD transport)?",
        ):
            self.engine.record_erase_tape()

    # ------------------------------------------------------------------
    # Keyboard Handling & Thermal Printer Output
    # ------------------------------------------------------------------
    def _on_paper_key(self, event: tk.Event) -> str:
        # Allow Ctrl+C to send ETX (0x03) on terminal, or standard control chars
        ks = event.keysym
        state = event.state
        ctrl = bool(state & 0x0004)

        if ks in ("Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R", "Caps_Lock", "Super_L", "Super_R"):
            return "break"

        if ks in ("Return", "KP_Enter"):
            mode = self._enter_mode_var.get()
            raw = b"\r\n" if mode == "CRLF" else (b"\r" if mode == "CR" else b"\n")
            self.engine.send_keyboard_bytes(raw)
            return "break"

        if ks == "BackSpace":
            # In LOCAL recording mode, BackSpace moves record cursor (TAPE <-) or sends BS
            if self.engine.record_on and self.engine.effective_mode("record") is DeviceMode.LOCAL:
                self.engine.tape_edit_backspace()
            else:
                self.engine.send_keyboard_bytes(b"\x08")
            return "break"

        if ks == "Escape":
            self.engine.send_keyboard_bytes(b"\x1b")
            return "break"

        if ks == "Tab":
            self.engine.send_keyboard_bytes(b"\t")
            return "break"

        if ks == "Delete":
            self.engine.send_keyboard_bytes(b"\x7f")
            return "break"

        if ctrl and len(ks) == 1 and ks.isalpha():
            code = ord(ks.upper()) - 64
            if 1 <= code <= 26:
                self.engine.send_keyboard_bytes(bytes([code]))
                return "break"

        if event.char:
            raw = event.char.encode("latin-1", errors="ignore")
            if raw:
                self.engine.send_keyboard_bytes(raw)
        return "break"

    def _print_bytes_to_paper(self, data: bytes) -> None:
        hex_mode = self._hex_view_var.get()
        for b in data:
            if hex_mode:
                if 0x20 <= b <= 0x7E:
                    ch = chr(b)
                elif b == 0x0A:
                    ch = "<LF>\n"
                elif b == 0x0D:
                    ch = "<CR>"
                else:
                    ch = f"<{b:02X}>"
                self._paper.insert(tk.END, ch)
                if b == 0x0A:
                    self._paper_col = 0
                else:
                    self._paper_col = (self._paper_col + len(ch)) % 80
                continue

            if b == 0x0D:  # CR
                self._paper_col = 0
            elif b == 0x0A:  # LF
                self._paper.insert(tk.END, "\n")
                self._paper_col = 0
            elif b == 0x08:  # BS
                if self._paper_col > 0:
                    self._paper_col -= 1
            elif b == 0x07:  # BEL
                try:
                    self.root.bell()
                except Exception:
                    pass
            elif b == 0x09:  # TAB (8-col stops)
                spaces = 8 - (self._paper_col % 8)
                self._paper.insert(tk.END, " " * spaces)
                self._paper_col += spaces
            elif 0x20 <= b <= 0x7E:
                if self._paper_col >= 80:
                    self._paper.insert(tk.END, "\n")
                    self._paper_col = 0
                self._paper.insert(tk.END, chr(b))
                self._paper_col += 1
            # Non-printable control codes (NUL, DC1-4, etc.) are silently ignored on thermal head

        self._paper.see(tk.END)
        self._col_lbl.configure(text=f"COL {self._paper_col + 1:02d}")

    def _clear_paper(self) -> None:
        self._paper.delete("1.0", tk.END)
        self._paper_col = 0
        self._col_lbl.configure(text="COL 01")

    def _save_paper_transcript(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Save Printer Transcript",
            defaultextension=".txt",
            filetypes=[("Text Files", "*.txt"), ("All Files", "*.*")],
        )
        if not path:
            return
        text = self._paper.get("1.0", tk.END)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        self._append_log(f"Saved paper transcript -> {path}")

    def _append_log(self, msg: str) -> None:
        self._log_box.configure(state=tk.NORMAL)
        self._log_box.insert(tk.END, msg + "\n")
        # Keep last 200 lines
        lines = int(self._log_box.index("end-1c").split(".")[0])
        if lines > 200:
            self._log_box.delete("1.0", f"{lines - 200}.0")
        self._log_box.see(tk.END)
        self._log_box.configure(state=tk.DISABLED)

    # ------------------------------------------------------------------
    # Periodic UI Refresh & Thread-Safe Event Drain
    # ------------------------------------------------------------------
    def _poll_queue(self) -> None:
        self._tick_count += 1
        state_dirty = False
        try:
            for _ in range(128):
                kind, payload = self._ui_queue.get_nowait()
                if kind == "print":
                    self._print_bytes_to_paper(payload)
                elif kind == "state":
                    state_dirty = True
                elif kind == "log":
                    self._append_log(payload)
                elif kind == "tx":
                    self._tx_blink_until = self._tick_count + 4
                    state_dirty = True
                elif kind == "rx":
                    self._rx_blink_until = self._tick_count + 4
                    state_dirty = True
        except queue.Empty:
            pass

        self._tx_led.set_on(self._tick_count <= self._tx_blink_until)
        self._rx_led.set_on(self._tick_count <= self._rx_blink_until)

        if state_dirty or self.engine.playback_on:
            self._refresh_ui()

        self.root.after(25, self._poll_queue)

    def _refresh_ui(self) -> None:
        e = self.engine
        pwr = e.power_on

        # Power & On-Line switches
        self._power_led.set_on(pwr)
        self._btn_power.configure(
            text="POWER ON" if pwr else "POWER OFF",
            bg=BTN_ROCKER_RED if pwr else BTN_BG,
            fg="#FFFFFF" if pwr else FG_MUTED,
        )
        self._online_led.set_on(pwr and e.online_switch)
        self._btn_online.configure(
            text="ON-LINE" if e.online_switch else "OFF-LINE",
            bg=BTN_ROCKER_GREEN if (pwr and e.online_switch) else BTN_BG,
            fg="#FFFFFF" if (pwr and e.online_switch) else FG_MUTED,
        )

        # Cassette 1 & 2 status LEDs
        c1_is_rec = e.record_unit == 1
        self._c1_rec_led.set_on(pwr and c1_is_rec)
        self._c1_ply_led.set_on(pwr and not c1_is_rec)
        self._c1_rdy_led.set_on(pwr and e.is_unit_ready(1))
        self._c1_end_led.set_on(pwr and e.cassettes[1].end_lamp)

        c2_is_rec = e.record_unit == 2
        self._c2_rec_led.set_on(pwr and c2_is_rec)
        self._c2_ply_led.set_on(pwr and not c2_is_rec)
        self._c2_rdy_led.set_on(pwr and e.is_unit_ready(2))
        self._c2_end_led.set_on(pwr and e.cassettes[2].end_lamp)

        # Center role toggle highlight
        self._btn_role_c1_rec.configure(
            bg=BTN_ROCKER_ON if c1_is_rec else BTN_BG,
            relief=tk.SUNKEN if c1_is_rec else tk.RAISED,
        )
        self._btn_role_c1_ply.configure(
            bg=BTN_ROCKER_ON if not c1_is_rec else BTN_BG,
            relief=tk.SUNKEN if not c1_is_rec else tk.RAISED,
        )

        # Playback & Record control LEDs
        self._pb_on_led.set_on(pwr and e.playback_on)
        self._pb_err_led.set_on(pwr and e.playback_error)
        self._rec_on_led.set_on(pwr and e.record_on)

        # CHARACTER 8-LED bar (BIT 1 LSB on left -> BIT 8 MSB on right)
        val = e.last_char_byte if pwr else 0
        for bit_idx, lamp in enumerate(self._char_leds):
            lamp.set_on(pwr and bool((val >> bit_idx) & 1))
        if 0x20 <= val <= 0x7E:
            desc = f"'{chr(val)}'"
        else:
            ctrl_names = {
                0x00: "NUL", 0x07: "BEL", 0x08: "BS", 0x09: "HT", 0x0A: "LF",
                0x0D: "CR", 0x10: "DLE", 0x11: "DC1", 0x12: "DC2", 0x13: "DC3",
                0x14: "DC4", 0x1B: "ESC", 0x7F: "DEL",
            }
            desc = ctrl_names.get(val, "BIN")
        self._char_hex_lbl.configure(text=f"0x{val:02X}  {desc}")

        # TAPE FORMAT buttons & top badge
        is_cont = e.tape_format is TapeFormat.CONT
        self._btn_fmt_cont.configure(
            bg=BTN_ROCKER_ON if is_cont else BTN_BG,
            fg="#FFFFFF" if is_cont else FG_MUTED,
            relief=tk.SUNKEN if is_cont else tk.RAISED,
        )
        self._btn_fmt_lf.configure(
            bg=BTN_ROCKER_BLUE if not is_cont else BTN_BG,
            fg="#FFFFFF" if not is_cont else FG_MUTED,
            relief=tk.SUNKEN if not is_cont else tk.RAISED,
        )
        if is_cont:
            self._format_badge.configure(text="FORMAT: CONT (BINARY 8-BIT)", bg=BTN_ROCKER_ON)
        else:
            self._format_badge.configure(
                text=f"FORMAT: {e.line_delimiter.value}-DELIMITED (LINE)", bg=BTN_ROCKER_BLUE
            )

        # Bottom-row Device switches
        for dev, sw in self._dev_switches.items():
            sw.set_value(getattr(e, f"{dev}_mode"))

        # Cassette visual decks
        self._deck_visuals[1].update_view(e.cassettes[1], "REC" if c1_is_rec else "PLAY")
        self._deck_visuals[2].update_view(e.cassettes[2], "REC" if c2_is_rec else "PLAY")

        # Record buffer preview
        buf_bytes = bytes(e.record_buffer)
        preview = "".join(chr(b) if 0x20 <= b <= 0x7E else "." for b in buf_bytes)
        self._rec_buf_lbl.configure(
            text=f"REC BUF [{len(buf_bytes):02d}/{BLOCK_SIZE}] @ {e.record_cursor:02d}: {preview}"
        )

        # Connection bar status
        if e.transport_connected:
            self._btn_connect.configure(text="Disconnect", bg=BTN_ROCKER_RED)
            self._conn_status_lbl.configure(
                text=f"{e.transport_status}  (TX:{e.tx_bytes} RX:{e.rx_bytes})",
                fg="#7CE89A",
            )
        else:
            self._btn_connect.configure(text="Connect", bg=BTN_ROCKER_GREEN)
            self._conn_status_lbl.configure(text=e.transport_status, fg="#E8C26A")

    def _show_help(self) -> None:
        messagebox.showinfo(
            "TI Silent 700 Model 733 ASR — Quick Guide",
            (
                "1. CASSETTES (Left & Right Decks):\n"
                "   • Type a file or directory path and click 'Load File' to load any file onto Cassette 1 or 2.\n"
                "   • Click 'Save File' / 'Save As...' to save recorded or edited tape contents to disk.\n\n"
                "2. TAPE FORMAT (Middle Row):\n"
                "   • CONT (Binary): raw 8-bit binary mode in 86-byte blocks.\n"
                "   • LF Delimited: line-oriented mode terminated by LF (or CR/CRLF in KSR settings).\n\n"
                "3. DEVICE BUS (Bottom Row):\n"
                "   • Set KEYBOARD / PLAYBACK / RECORD / PRINTER to LOCAL for off-line operations\n"
                "     (or use ASR Presets in the menu bar), or LINE with ON-LINE enabled for external I/O.\n\n"
                "4. LINE INTERFACE (Top Bar):\n"
                "   • Named PTY: creates a Linux PTY + symlink (e.g. /tmp/asr733).\n"
                "   • Real TTY / Serial: connects to /dev/ttyUSB0, /dev/pts/N, etc.\n"
                "   • Telnet Client / Server: connects over TCP with optional RFC 854 IAC."
            ),
        )

    def apply_transport_config(self, cfg: TransportConfig) -> None:
        self._conn_kind_var.set(cfg.kind)
        if cfg.kind in self._conn_rev_map:
            self._conn_combo.set(self._conn_rev_map[cfg.kind])
        if cfg.kind == "pty":
            self._pty_path_var.set(cfg.path)
        elif cfg.kind == "tty":
            self._tty_path_var.set(cfg.path)
            self._tty_baud_var.set(str(cfg.baudrate))
            self._tty_frame_var.set(f"{cfg.bytesize}{cfg.parity}{int(cfg.stopbits)}")
        else:
            self._telnet_host_var.set(cfg.host)
            self._telnet_port_var.set(str(cfg.port))
            self._telnet_iac_var.set(cfg.telnet_iac)
        self._render_conn_params()

    def _on_close(self) -> None:
        self.engine.shutdown()
        self.root.destroy()


def run_gui(
    initial_config: Optional[TransportConfig] = None,
    cassette1_path: Optional[str] = None,
    cassette2_path: Optional[str] = None,
    initial_format: Optional[TapeFormat] = None,
    ignore_nul_fill: bool = False,
) -> None:
    root = tk.Tk()
    app = ASR733App(root)
    if ignore_nul_fill:
        app.engine.set_ignore_nul_fill(True)
    if initial_format is not None:
        app.engine.set_tape_format(initial_format)
    if cassette1_path:
        app._do_load_file(1, cassette1_path)
    if cassette2_path:
        app._do_load_file(2, cassette2_path)
    if initial_config is not None:
        app.apply_transport_config(initial_config)
        try:
            app.engine.connect(initial_config)
        except Exception as exc:
            app._append_log(f"Startup connect failed: {exc}")
    root.mainloop()
