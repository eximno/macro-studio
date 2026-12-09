"""Main window."""
from __future__ import annotations

import copy
import json
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import storage
from . import theme as T
from .bindings import MOUSE_TRIGGERS, REMAP_TYPES, BindingManager, last_key
from .dialogs import ActionDialog, Dialog, RecordOverlay, RemapDialog, capture
from .keys import HUB, IS_MAC, IS_WIN
from .engine import (ACTION_MENU, ACTION_SPECS, LOOP_TYPES, MODES, MacroManager, describe,
                     find_loop_pairs, loop_depths, new_action, new_macro)
from .recorder import Recorder
from .storage import open_folder, resource_path

MODE_SHORT = {"once": "once", "repeat": "repeat", "toggle": "toggle", "hold": "hold"}
MOUSE_LABEL = {"mouse:x1": "Mouse side 1", "mouse:x2": "Mouse side 2", "mouse:middle": "Mouse middle"}
TIMING_KEYS = ("ms", "random_ms", "hold_ms", "char_delay_ms", "interval_ms", "duration_ms")


def pretty_hotkey(hk: str) -> str:
    return MOUSE_LABEL.get(hk, hk) if hk else "—"


def to_int(value, default=0) -> int | None:
    try:
        return int(float(str(value).strip()))
    except (ValueError, TypeError):
        return default


def to_float(value, default=1.0) -> float | None:
    try:
        return float(str(value).strip())
    except (ValueError, TypeError):
        return default


class AskString(Dialog):
    def __init__(self, parent, title, prompt, initial=""):
        super().__init__(parent, title)
        ttk.Label(self.body, text=prompt).pack(anchor="w")
        self.var = tk.StringVar(value=initial)
        e = ttk.Entry(self.body, textvariable=self.var, width=36)
        e.pack(fill="x", pady=(8, 14))
        e.select_range(0, "end")
        self.after(50, e.focus_set)
        self.buttons().pack(fill="x")

    def ok(self):
        v = self.var.get().strip()
        if v:
            self.result = v
            self.destroy()


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Macro Studio")
        T.apply_theme(self)
        self.app_state = storage.load_app()
        self.settings = self.app_state["settings"]
        self.profile_name = self.app_state.get("profile") or "Default"
        self.profile = storage.load_profile(self.profile_name)

        self._log_q: queue.Queue = queue.Queue()
        self.macros = MacroManager(self._lookup_macro, self.log)
        self.bindings = BindingManager(self.macros, self.log)

        self._sel: int | None = None
        self._loading = False
        self._save_job = None
        self._undo: list[str] = []
        self._undo_tag = (None, 0.0)
        self._clip: list[dict] = []
        self._last_running: set[str] = set()
        self._last_active = None
        self._recorder: Recorder | None = None
        self._overlay: RecordOverlay | None = None
        self._rec_stop = threading.Event()

        self._build()
        self.geometry(self.app_state.get("geometry") or "1240x780")
        self.minsize(1040, 660)
        self.attributes("-topmost", bool(self.settings.get("always_on_top")))
        self.refresh_profiles()
        self.refresh_macro_list(select=0 if self.profile["macros"] else None)
        self.refresh_remaps()
        self.apply_now()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self._set_icon()
        self.after(100, self._poll)
        if IS_MAC:
            self.after(1500, self._check_mac_permission)
        self.log(f"Ready. '{self.settings['stop_hotkey'].upper()}' stops every macro, "
                 f"'{self.settings['pause_hotkey']}' pauses all bindings.")

    def _set_icon(self):
        icon = resource_path("assets/icon.png")
        if icon.exists():
            try:
                self._icon = tk.PhotoImage(file=str(icon))
                self.iconphoto(True, self._icon)
            except tk.TclError:
                pass

    def _check_mac_permission(self):
        """macOS: hotkeys and remaps need the Accessibility + Input Monitoring permissions."""
        if HUB.is_trusted():
            self.perm_bar.pack_forget()
            return
        if not self.perm_bar.winfo_ismapped():
            self.perm_bar.pack(fill="x", after=self.header)
            self.log("macOS hasn't given Macro Studio permission to read and send keys yet.")
        self.after(2000, self._check_mac_permission)

    @staticmethod
    def _open_mac_privacy():
        import subprocess
        subprocess.Popen(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"])

    # ================================================================ helpers
    def log(self, msg: str) -> None:
        """Thread-safe log."""
        self._log_q.put((time.strftime("%H:%M:%S"), msg))

    def _lookup_macro(self, name: str):
        for _ in range(3):
            try:
                for m in self.profile["macros"]:
                    if m.get("name") == name:
                        return copy.deepcopy(m)
                return None
            except RuntimeError:  # list changed while reading; try again
                time.sleep(0.005)
        return None

    def current_macro(self) -> dict | None:
        if self._sel is None or self._sel >= len(self.profile["macros"]):
            return None
        return self.profile["macros"][self._sel]

    def mark_dirty(self) -> None:
        if self._save_job:
            self.after_cancel(self._save_job)
        self._save_job = self.after(350, self.apply_now)

    def apply_now(self) -> None:
        self._save_job = None
        storage.save_profile(self.profile_name, self.profile)
        self.app_state["profile"] = self.profile_name
        storage.save_app(self.app_state)
        self.bindings.apply(self.profile, self.settings)

    def push_undo(self, tag: str | None = None) -> None:
        now = time.monotonic()
        if tag and self._undo_tag[0] == tag and now - self._undo_tag[1] < 2:
            self._undo_tag = (tag, now)
            return
        self._undo_tag = (tag, now)
        self._undo.append(json.dumps(self.profile))
        del self._undo[:-80]

    def undo(self, _e=None):
        if not self._undo:
            self.log("Nothing to undo.")
            return "break"
        self.profile = json.loads(self._undo.pop())
        self._undo_tag = (None, 0.0)
        sel = self._sel if self._sel is not None and self._sel < len(self.profile["macros"]) else None
        self.refresh_macro_list(select=sel)
        self.refresh_remaps()
        self.mark_dirty()
        self.log("Undone.")
        return "break"

    # ================================================================== build
    def _build(self):
        # ---- header
        head = ttk.Frame(self, style="Panel.TFrame", padding=(18, 12))
        head.pack(fill="x")
        self.header = head

        # macOS permission banner (shown only when needed)
        self.perm_bar = tk.Frame(self, bg="#4a3a12", padx=16, pady=8)
        tk.Label(self.perm_bar, bg="#4a3a12", fg="#ffe2a8", font=T.FONT, justify="left",
                 text="macOS needs your OK before Macro Studio can use hotkeys and press keys:  System Settings → "
                      "Privacy & Security → turn on Macro Studio under Accessibility AND Input Monitoring, "
                      "then quit and reopen the app.").pack(side="left")
        ttk.Button(self.perm_bar, text="Open Settings", command=self._open_mac_privacy).pack(side="right")
        ttk.Label(head, text="⌨  Macro Studio", style="Title.TLabel").pack(side="left")
        ttk.Label(head, text="Profile", style="PanelMuted.TLabel").pack(side="left", padx=(32, 6))
        self.profile_var = tk.StringVar()
        self.profile_cb = ttk.Combobox(head, textvariable=self.profile_var, state="readonly", width=18)
        self.profile_cb.pack(side="left")
        self.profile_cb.bind("<<ComboboxSelected>>", lambda e: self.switch_profile(self.profile_var.get()))
        pm = ttk.Menubutton(head, text="⋯")
        menu = tk.Menu(pm, tearoff=False)
        menu.add_command(label="New profile…", command=self.new_profile)
        menu.add_command(label="Duplicate profile…", command=self.duplicate_profile)
        menu.add_command(label="Rename profile…", command=self.rename_profile)
        menu.add_command(label="Delete profile", command=self.delete_profile)
        menu.add_separator()
        menu.add_command(label="Open data folder", command=lambda: open_folder(storage.DATA_DIR))
        pm["menu"] = menu
        pm.pack(side="left", padx=6)

        ttk.Button(head, text="■  Stop all", style="Danger.TButton",
                   command=self.macros.stop_all).pack(side="right")
        self.pause_btn = ttk.Button(head, text="Pause bindings", command=self.bindings.toggle_active)
        self.pause_btn.pack(side="right", padx=8)
        self.state_lbl = ttk.Label(head, text="", style="Good.TLabel")
        self.state_lbl.pack(side="right", padx=8)

        # ---- status bar (packed before the notebook so it stays visible)
        bar = ttk.Frame(self, style="Panel.TFrame", padding=(14, 5))
        bar.pack(side="bottom", fill="x")
        self.status_msg = ttk.Label(bar, text="", style="Status.TLabel")
        self.status_msg.pack(side="left")
        self.running_lbl = ttk.Label(bar, text="", style="Status.TLabel")
        self.running_lbl.pack(side="right")

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True)
        self._build_macros_tab()
        self._build_remaps_tab()
        self._build_settings_tab()
        self._build_log_tab()

    def _card(self, parent, **kw) -> ttk.Frame:
        return ttk.Frame(parent, style="Card.TFrame", padding=kw.pop("padding", 14), **kw)

    # ---------------------------------------------------------------- macros
    def _build_macros_tab(self):
        tab = ttk.Frame(self.nb, style="Panel.TFrame")
        self.nb.add(tab, text="  Macros  ")
        paned = ttk.PanedWindow(tab, orient="horizontal")
        paned.pack(fill="both", expand=True)

        # left: macro list
        left = ttk.Frame(paned, style="Panel.TFrame", padding=(14, 12, 6, 12))
        paned.add(left, weight=0)
        ttk.Label(left, text="Your macros", style="H2Panel.TLabel").pack(anchor="w", pady=(0, 8))
        card = self._card(left, padding=0)
        card.pack(fill="both", expand=True)
        self.mtree = ttk.Treeview(card, columns=("hotkey", "mode"), show="tree headings", selectmode="browse")
        self.mtree.heading("#0", text="Name", anchor="w")
        self.mtree.heading("hotkey", text="Trigger", anchor="w")
        self.mtree.heading("mode", text="Mode", anchor="w")
        self.mtree.column("#0", width=170, minwidth=120)
        self.mtree.column("hotkey", width=95, minwidth=60)
        self.mtree.column("mode", width=60, minwidth=50)
        self.mtree.tag_configure("running", foreground=T.GOOD)
        self.mtree.tag_configure("off", foreground=T.MUTED)
        self.mtree.pack(fill="both", expand=True, padx=2, pady=2)
        self.mtree.bind("<<TreeviewSelect>>", self._on_macro_select)
        row = ttk.Frame(left, style="Panel.TFrame")
        row.pack(fill="x", pady=(8, 0))
        ttk.Button(row, text="+ New", style="Accent.TButton", command=self.new_macro).pack(side="left")
        ttk.Button(row, text="Duplicate", command=self.duplicate_macro).pack(side="left", padx=6)
        ttk.Button(row, text="Delete", command=self.delete_macro).pack(side="left")
        row2 = ttk.Frame(left, style="Panel.TFrame")
        row2.pack(fill="x", pady=(6, 0))
        ttk.Button(row2, text="Import…", style="Small.TButton", command=self.import_macro).pack(side="left")
        ttk.Button(row2, text="Export…", style="Small.TButton", command=self.export_macro).pack(side="left", padx=6)

        # right: editor
        right = ttk.Frame(paned, style="Panel.TFrame", padding=(6, 12, 14, 12))
        paned.add(right, weight=1)
        self.editor = right

        # name row
        top = self._card(right, padding=(14, 10))
        top.pack(fill="x")
        ttk.Label(top, text="Name", style="Card.TLabel").pack(side="left")
        self.v_name = tk.StringVar()
        self.name_entry = ttk.Entry(top, textvariable=self.v_name, width=32, font=T.FONT_BOLD)
        self.name_entry.pack(side="left", padx=(10, 16))
        self.name_entry.bind("<Return>", lambda e: self._commit_name())
        self.name_entry.bind("<FocusOut>", lambda e: self._commit_name())
        self.v_enabled = tk.BooleanVar()
        ttk.Checkbutton(top, text="Enabled", variable=self.v_enabled, style="Card.TCheckbutton").pack(side="left")
        self.v_enabled.trace_add("write", lambda *a: self._set_field("enabled", bool(self.v_enabled.get())))
        ttk.Button(top, text="■ Stop", command=self.stop_test).pack(side="right")
        ttk.Button(top, text="▶  Test run", style="Good.TButton", command=self.test_run).pack(side="right", padx=8)

        # trigger + timing cards
        mid = ttk.Frame(right, style="Panel.TFrame")
        mid.pack(fill="x", pady=10)
        mid.columnconfigure(0, weight=1, uniform="c")
        mid.columnconfigure(1, weight=1, uniform="c")

        trig = self._card(mid)
        trig.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        ttk.Label(trig, text="Trigger", style="H2.TLabel").grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 6))
        ttk.Label(trig, text="Hotkey", style="Card.TLabel").grid(row=1, column=0, sticky="w", pady=4)
        self.v_hotkey = tk.StringVar()
        self.hotkey_entry = ttk.Entry(trig, textvariable=self.v_hotkey, state="readonly", width=16)
        self.hotkey_entry.grid(row=1, column=1, sticky="we", padx=8)
        ttk.Button(trig, text="Set…", style="Small.TButton", command=self.set_macro_hotkey).grid(row=1, column=2)
        ttk.Button(trig, text="Clear", style="Small.TButton", command=self.clear_macro_hotkey).grid(row=1, column=3, padx=(4, 0))
        ttk.Label(trig, text="Mode", style="Card.TLabel").grid(row=2, column=0, sticky="w", pady=4)
        self.v_mode = tk.StringVar()
        self.mode_cb = ttk.Combobox(trig, textvariable=self.v_mode, values=list(MODES.values()), state="readonly", width=32)
        self.mode_cb.grid(row=2, column=1, columnspan=3, sticky="we", padx=(8, 0))
        self.mode_cb.bind("<<ComboboxSelected>>", self._on_mode)
        ttk.Label(trig, text="Repeat count", style="Card.TLabel").grid(row=3, column=0, sticky="w", pady=4)
        self.v_repeat = tk.StringVar()
        self.repeat_spin = ttk.Spinbox(trig, from_=1, to=1_000_000, textvariable=self.v_repeat, width=10)
        self.repeat_spin.grid(row=3, column=1, sticky="w", padx=8)
        ttk.Label(trig, text="Pause between runs", style="Card.TLabel").grid(row=4, column=0, sticky="w", pady=4)
        f = ttk.Frame(trig, style="Card.TFrame")
        f.grid(row=4, column=1, columnspan=3, sticky="w", padx=8)
        self.v_repeat_delay = tk.StringVar()
        ttk.Spinbox(f, from_=0, to=10_000_000, increment=50, textvariable=self.v_repeat_delay, width=10).pack(side="left")
        ttk.Label(f, text="ms", style="CardMuted.TLabel").pack(side="left", padx=6)
        self.v_block = tk.BooleanVar()
        ttk.Checkbutton(trig, text="Block the hotkey from reaching other apps", variable=self.v_block,
                        style="Card.TCheckbutton").grid(row=5, column=0, columnspan=4, sticky="w", pady=(6, 0))
        trig.columnconfigure(1, weight=1)

        tim = self._card(mid)
        tim.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        ttk.Label(tim, text="Timing", style="H2.TLabel").grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
        self.v_gap = tk.StringVar()
        self.v_human = tk.StringVar()
        self.v_speed = tk.StringVar()
        rows = (("Delay after every action", self.v_gap, 0, 10_000_000, 5, "ms"),
                ("Humanize: random extra 0 –", self.v_human, 0, 100_000, 5, "ms"),
                ("Playback speed", self.v_speed, 0.1, 50, 0.25, "×   (2 = twice as fast)"))
        for r, (label, var, lo, hi, step, unit) in enumerate(rows, start=1):
            ttk.Label(tim, text=label, style="Card.TLabel").grid(row=r, column=0, sticky="w", pady=4)
            ttk.Spinbox(tim, from_=lo, to=hi, increment=step, textvariable=var, width=10).grid(row=r, column=1, sticky="w", padx=8)
            ttk.Label(tim, text=unit, style="CardMuted.TLabel").grid(row=r, column=2, sticky="w")
        sf = ttk.Frame(tim, style="Card.TFrame")
        sf.grid(row=4, column=0, columnspan=3, sticky="w", pady=(8, 0))
        ttk.Label(sf, text="Scale every delay in this macro ×", style="Card.TLabel").pack(side="left")
        self.v_scale = tk.StringVar(value="0.5")
        ttk.Spinbox(sf, from_=0.05, to=20, increment=0.25, textvariable=self.v_scale, width=6).pack(side="left", padx=6)
        ttk.Button(sf, text="Apply", style="Small.TButton", command=self.scale_timings).pack(side="left")

        for var, key, conv in ((self.v_repeat, "repeat_count", lambda v: max(1, to_int(v, None))),
                               (self.v_repeat_delay, "repeat_delay_ms", lambda v: max(0, to_int(v, None))),
                               (self.v_gap, "action_delay_ms", lambda v: max(0, to_int(v, None))),
                               (self.v_human, "humanize_ms", lambda v: max(0, to_int(v, None))),
                               (self.v_speed, "speed", lambda v: max(0.01, to_float(v, None)))):
            var.trace_add("write", lambda *a, var=var, key=key, conv=conv: self._set_from_var(var, key, conv))
        self.v_block.trace_add("write", lambda *a: self._set_field("block_hotkey", bool(self.v_block.get())))

        # actions
        acts = self._card(right, padding=(12, 10))
        acts.pack(fill="both", expand=True)
        tb = ttk.Frame(acts, style="Card.TFrame")
        tb.pack(fill="x", pady=(0, 8))
        ttk.Label(tb, text="Actions", style="H2.TLabel").pack(side="left", padx=(0, 12))
        add = ttk.Menubutton(tb, text="+ Add action", style="Accent.TMenubutton")
        amenu = tk.Menu(add, tearoff=False)
        for t in ACTION_MENU:
            if t is None:
                amenu.add_separator()
            else:
                amenu.add_command(label=ACTION_SPECS[t][0], command=lambda t=t: self.add_action(t))
        add["menu"] = amenu
        add.pack(side="left")
        for text, cmd in (("Edit", self.edit_action), ("Duplicate", self.duplicate_actions),
                          ("Delete", self.delete_actions), ("▲", lambda: self.move_actions(-1)),
                          ("▼", lambda: self.move_actions(1)), ("On / Off", self.toggle_actions),
                          ("Wrap in repeat", self.wrap_in_loop)):
            ttk.Button(tb, text=text, style="Tool.TButton", command=cmd).pack(side="left", padx=(4, 0))
        ttk.Button(tb, text="●  Record", style="Danger.TButton", command=self.start_record).pack(side="right")

        holder = ttk.Frame(acts, style="Card.TFrame")
        holder.pack(fill="both", expand=True)
        self.atree = ttk.Treeview(holder, columns=("n", "action", "details"), show="headings", selectmode="extended")
        self.atree.heading("n", text="#", anchor="e")
        self.atree.heading("action", text="Action", anchor="w")
        self.atree.heading("details", text="Details", anchor="w")
        self.atree.column("n", width=42, stretch=False, anchor="e")
        self.atree.column("action", width=230, stretch=False)
        self.atree.column("details", width=300)
        self.atree.tag_configure("loop", foreground=T.LOOP)
        self.atree.tag_configure("delay", foreground=T.WARN)
        self.atree.tag_configure("off", foreground="#62647a")
        sb = ttk.Scrollbar(holder, orient="vertical", command=self.atree.yview)
        self.atree.configure(yscrollcommand=sb.set)
        self.atree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.atree.bind("<Double-1>", lambda e: self.edit_action() if self.atree.identify_row(e.y) else None)
        self.atree.bind("<Return>", lambda e: self.edit_action())
        self.atree.bind("<Delete>", lambda e: self.delete_actions())
        self.atree.bind("<Control-d>", lambda e: self.duplicate_actions())
        self.atree.bind("<Control-c>", lambda e: self.copy_actions())
        self.atree.bind("<Control-v>", lambda e: self.paste_actions())
        self.atree.bind("<Control-a>", lambda e: self.atree.selection_set(self.atree.get_children()) or "break")
        self.atree.bind("<Alt-Up>", lambda e: self.move_actions(-1) or "break")
        self.atree.bind("<Alt-Down>", lambda e: self.move_actions(1) or "break")
        self.atree.bind("<space>", lambda e: self.toggle_actions())
        self.bind_all("<Control-z>", self.undo)
        if IS_MAC:  # Mac users reach for Command, not Control
            self.bind_all("<Command-z>", self.undo)
            for seq, fn in (("<Command-d>", self.duplicate_actions), ("<Command-c>", self.copy_actions),
                            ("<Command-v>", self.paste_actions)):
                self.atree.bind(seq, lambda e, fn=fn: fn())
            self.atree.bind("<BackSpace>", lambda e: self.delete_actions())
        self.bind("<F5>", lambda e: self.test_run())

        quick = ttk.Frame(acts, style="Card.TFrame")
        quick.pack(fill="x", pady=(10, 0))
        ttk.Label(quick, text="Wait", style="Card.TLabel").pack(side="left")
        self.v_quick_wait = tk.StringVar(value="100")
        ttk.Spinbox(quick, from_=0, to=10_000_000, increment=50, textvariable=self.v_quick_wait, width=8).pack(side="left", padx=6)
        ttk.Label(quick, text="ms", style="CardMuted.TLabel").pack(side="left")
        ttk.Button(quick, text="+ Insert wait", style="Small.TButton", command=self.insert_wait).pack(side="left", padx=(8, 4))
        ttk.Button(quick, text="Set selected waits", style="Small.TButton",
                   command=lambda: self.set_waits(only_selected=True)).pack(side="left", padx=4)
        ttk.Button(quick, text="Set all waits", style="Small.TButton",
                   command=lambda: self.set_waits(only_selected=False)).pack(side="left", padx=4)
        self.act_warn = ttk.Label(quick, text="", foreground=T.BAD, style="Card.TLabel", font=T.FONT_SMALL)
        self.act_warn.pack(side="right")
        ttk.Label(acts, text="Double-click to edit · Del delete · Space on/off · Alt+↑/↓ move · Ctrl+D duplicate · "
                             "Ctrl+C / Ctrl+V copy & paste · Ctrl+Z undo · F5 test",
                  style="CardMuted.TLabel").pack(anchor="w", pady=(8, 0))

    # ---------------------------------------------------------------- remaps
    def _build_remaps_tab(self):
        tab = ttk.Frame(self.nb, style="Panel.TFrame", padding=16)
        self.nb.add(tab, text="  Key remaps  ")
        ttk.Label(tab, text="Change what your keys do", style="H2Panel.TLabel").pack(anchor="w")
        ttk.Label(tab, text="Make one key act as another, a combo, typed text, a mouse button, a macro — or "
                            "switch it off. Active whenever bindings are on.",
                  style="PanelMuted.TLabel").pack(anchor="w", pady=(2, 10))
        tb = ttk.Frame(tab, style="Panel.TFrame")
        tb.pack(fill="x", pady=(0, 8))
        ttk.Button(tb, text="+ Add remap", style="Accent.TButton", command=self.add_remap).pack(side="left")
        for text, cmd in (("Edit", self.edit_remap), ("Delete", self.delete_remap), ("On / Off", self.toggle_remap)):
            ttk.Button(tb, text=text, command=cmd).pack(side="left", padx=(6, 0))
        card = self._card(tab, padding=2)
        card.pack(fill="both", expand=True)
        self.rtree = ttk.Treeview(card, columns=("src", "does", "target", "on"), show="headings", selectmode="browse")
        for col, text, w in (("src", "When I press", 180), ("does", "It will", 220), ("target", "Target", 260),
                             ("on", "On", 60)):
            self.rtree.heading(col, text=text, anchor="w")
            self.rtree.column(col, width=w, stretch=col == "target")
        self.rtree.tag_configure("off", foreground=T.MUTED)
        self.rtree.pack(fill="both", expand=True)
        self.rtree.bind("<Double-1>", lambda e: self.edit_remap() if self.rtree.identify_row(e.y) else None)
        self.rtree.bind("<Delete>", lambda e: self.delete_remap())

    # -------------------------------------------------------------- settings
    def _build_settings_tab(self):
        tab = ttk.Frame(self.nb, style="Panel.TFrame", padding=16)
        self.nb.add(tab, text="  Settings  ")
        card = self._card(tab, padding=18)
        card.pack(fill="x")
        ttk.Label(card, text="Safety hotkeys", style="H2.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 8))
        self.set_vars: dict[str, tk.Variable] = {}
        hot = (("stop_hotkey", "Stop every running macro"),
               ("pause_hotkey", "Pause / resume all bindings"),
               ("record_stop_key", "Stop recording (single key)"))
        r = 1
        for key, label in hot:
            ttk.Label(card, text=label, style="Card.TLabel").grid(row=r, column=0, sticky="w", pady=4)
            var = tk.StringVar(value=self.settings.get(key, ""))
            self.set_vars[key] = var
            ttk.Entry(card, textvariable=var, state="readonly", width=20).grid(row=r, column=1, sticky="w", padx=10)
            ttk.Button(card, text="Set…", style="Small.TButton",
                       command=lambda k=key: self.set_setting_hotkey(k)).grid(row=r, column=2, sticky="w")
            r += 1
        ttk.Separator(card).grid(row=r, column=0, columnspan=4, sticky="we", pady=12)
        r += 1
        ttk.Label(card, text="Recording & testing", style="H2.TLabel").grid(row=r, column=0, sticky="w", pady=(0, 8))
        r += 1
        nums = (("record_countdown_s", "Countdown before recording", "s", 0, 30, 1),
                ("test_countdown_s", "Countdown before a test run", "s", 0, 30, 1),
                ("record_min_delay_ms", "When recording, skip pauses shorter than", "ms", 0, 1000, 5))
        for key, label, unit, lo, hi, step in nums:
            ttk.Label(card, text=label, style="Card.TLabel").grid(row=r, column=0, sticky="w", pady=4)
            var = tk.StringVar(value=str(self.settings.get(key, 0)))
            self.set_vars[key] = var
            ttk.Spinbox(card, from_=lo, to=hi, increment=step, textvariable=var, width=8).grid(row=r, column=1, sticky="w", padx=10)
            ttk.Label(card, text=unit, style="CardMuted.TLabel").grid(row=r, column=2, sticky="w")
            var.trace_add("write", lambda *a, k=key, v=var: self._set_setting(k, max(0, to_int(v.get(), 0))))
            r += 1
        for key, label in (("record_moves", "Record mouse movement (not just clicks)"),
                           ("always_on_top", "Keep this window on top")):
            var = tk.BooleanVar(value=bool(self.settings.get(key)))
            self.set_vars[key] = var
            ttk.Checkbutton(card, text=label, variable=var, style="Card.TCheckbutton").grid(
                row=r, column=0, columnspan=3, sticky="w", pady=4)
            var.trace_add("write", lambda *a, k=key, v=var: self._set_setting(k, bool(v.get())))
            r += 1

        tips = self._card(tab, padding=18)
        tips.pack(fill="x", pady=(12, 0))
        ttk.Label(tips, text="Tips", style="H2.TLabel").pack(anchor="w", pady=(0, 6))
        for line in (
            "• Modes: Once = run one time per press · Repeat = run N times · Toggle = press to start, press again "
            "to stop · Hold = loops only while you hold the key.",
            "• Pressing the hotkey of a running Once/Repeat macro stops it early.",
            "• Use 'Repeat block' actions to loop part of a macro, and nest them for loops inside loops.",
            ("• If a game ignores the macros, close Macro Studio, right-click it and choose 'Run as administrator' "
             "(games running as admin ignore input from normal apps)." if IS_WIN else
             "• macOS: Macro Studio needs Accessibility and Input Monitoring permission "
             "(System Settings → Privacy & Security). Reopen the app after granting it." if IS_MAC else
             "• Linux: works on X11; keys can't be blocked from other apps, and Wayland isn't supported."),
            "• Everything saves automatically to the data folder (Profile ⋯ → Open data folder).",
        ):
            ttk.Label(tips, text=line, style="Card.TLabel", wraplength=900, justify="left").pack(anchor="w", pady=2)

    # -------------------------------------------------------------------- log
    def _build_log_tab(self):
        tab = ttk.Frame(self.nb, style="Panel.TFrame", padding=16)
        self.nb.add(tab, text="  Log  ")
        top = ttk.Frame(tab, style="Panel.TFrame")
        top.pack(fill="x", pady=(0, 8))
        ttk.Label(top, text="Activity", style="H2Panel.TLabel").pack(side="left")
        ttk.Button(top, text="Clear", style="Small.TButton",
                   command=lambda: self.log_text.delete("1.0", "end")).pack(side="right")
        self.log_text = tk.Text(tab, bg=T.CARD, fg=T.FG, relief="flat", font=T.FONT_MONO, padx=10, pady=8,
                                insertbackground=T.FG, highlightthickness=0, wrap="word")
        self.log_text.pack(fill="both", expand=True)
        self.log_text.tag_configure("time", foreground=T.MUTED)

    # ============================================================ macro list
    def refresh_macro_list(self, select: int | None = None):
        running = self.macros.running_names()
        self.mtree.delete(*self.mtree.get_children())
        for i, m in enumerate(self.profile["macros"]):
            self.mtree.insert("", "end", iid=str(i), text=self._macro_label(m, running),
                              values=(pretty_hotkey(m.get("hotkey", "")), MODE_SHORT.get(m.get("mode"), "")),
                              tags=self._macro_tags(m, running))
        if select is not None and select < len(self.profile["macros"]):
            self.mtree.selection_set(str(select))
            self.mtree.see(str(select))
            self._sel = select
        else:
            self._sel = None
        self.load_editor()

    @staticmethod
    def _macro_label(m, running):
        prefix = "▶ " if m["name"] in running else ""
        return prefix + m["name"] + ("" if m.get("enabled", True) else "  (off)")

    @staticmethod
    def _macro_tags(m, running):
        if m["name"] in running:
            return ("running",)
        return () if m.get("enabled", True) else ("off",)

    def _update_macro_row(self, i: int):
        if not self.mtree.exists(str(i)):
            return
        m = self.profile["macros"][i]
        running = self.macros.running_names()
        self.mtree.item(str(i), text=self._macro_label(m, running), tags=self._macro_tags(m, running),
                        values=(pretty_hotkey(m.get("hotkey", "")), MODE_SHORT.get(m.get("mode"), "")))

    def _on_macro_select(self, _e=None):
        sel = self.mtree.selection()
        new = int(sel[0]) if sel else None
        if new == self._sel:
            return
        self._commit_name()
        self._sel = new
        self.load_editor()

    def _unique_name(self, base: str, skip: int | None = None) -> str:
        names = {m["name"] for i, m in enumerate(self.profile["macros"]) if i != skip}
        if base not in names:
            return base
        n = 2
        while f"{base} {n}" in names:
            n += 1
        return f"{base} {n}"

    def new_macro(self):
        self.push_undo()
        m = new_macro(self._unique_name("New macro"))
        self.profile["macros"].append(m)
        self.refresh_macro_list(select=len(self.profile["macros"]) - 1)
        self.mark_dirty()
        self.name_entry.focus_set()
        self.name_entry.select_range(0, "end")

    def duplicate_macro(self):
        m = self.current_macro()
        if not m:
            return
        self.push_undo()
        dup = copy.deepcopy(m)
        dup["name"] = self._unique_name(m["name"] + " copy")
        dup["hotkey"] = ""
        self.profile["macros"].insert(self._sel + 1, dup)
        self.refresh_macro_list(select=self._sel + 1)
        self.mark_dirty()

    def delete_macro(self):
        m = self.current_macro()
        if not m or not messagebox.askyesno("Delete macro", f"Delete '{m['name']}'?\n(Ctrl+Z can undo.)", parent=self):
            return
        self.push_undo()
        self.macros.stop(m["name"])
        idx = self._sel
        del self.profile["macros"][idx]
        self.refresh_macro_list(select=min(idx, len(self.profile["macros"]) - 1) if self.profile["macros"] else None)
        self.mark_dirty()

    def import_macro(self):
        path = filedialog.askopenfilename(parent=self, title="Import macro",
                                          filetypes=[("Macro files", "*.json"), ("All files", "*.*")])
        if not path:
            return
        try:
            m = storage.import_macro(path)
        except Exception as exc:
            messagebox.showerror("Import failed", str(exc), parent=self)
            return
        self.push_undo()
        m["name"] = self._unique_name(m["name"])
        self.profile["macros"].append(m)
        self.refresh_macro_list(select=len(self.profile["macros"]) - 1)
        self.mark_dirty()
        self.log(f"Imported '{m['name']}'.")

    def export_macro(self):
        m = self.current_macro()
        if not m:
            return
        path = filedialog.asksaveasfilename(parent=self, title="Export macro", defaultextension=".json",
                                            initialfile=storage.safe_name(m["name"]) + ".json",
                                            filetypes=[("Macro files", "*.json")])
        if path:
            storage.export_macro(path, m)
            self.log(f"Exported '{m['name']}' to {path}")

    # ================================================================ editor
    def load_editor(self):
        m = self.current_macro()
        self._loading = True
        try:
            state = "normal" if m else "disabled"
            for w in self._walk(self.editor):
                try:
                    w.configure(state=state)
                except tk.TclError:
                    pass
            if m:
                self.v_name.set(m["name"])
                self.v_enabled.set(m.get("enabled", True))
                self.v_hotkey.set(pretty_hotkey(m.get("hotkey", "")))
                self.v_mode.set(MODES.get(m.get("mode", "once")))
                self.v_repeat.set(str(m.get("repeat_count", 5)))
                self.v_repeat_delay.set(str(m.get("repeat_delay_ms", 0)))
                self.v_block.set(bool(m.get("block_hotkey", True)))
                self.v_gap.set(str(m.get("action_delay_ms", 0)))
                self.v_human.set(str(m.get("humanize_ms", 0)))
                self.v_speed.set(f"{float(m.get('speed', 1.0)):g}")
                self.mode_cb.configure(state="readonly")
                self.hotkey_entry.configure(state="readonly")
                self.repeat_spin.configure(state="normal" if m.get("mode") == "repeat" else "disabled")
            else:
                for v in (self.v_name, self.v_hotkey, self.v_mode, self.v_repeat, self.v_repeat_delay,
                          self.v_gap, self.v_human, self.v_speed):
                    v.set("")
        finally:
            self._loading = False
        self.refresh_actions()

    def _walk(self, w):
        for c in w.winfo_children():
            yield c
            yield from self._walk(c)

    def _set_field(self, key, value):
        m = self.current_macro()
        if self._loading or not m or m.get(key) == value:
            return
        self.push_undo(tag=f"{self._sel}:{key}")
        m[key] = value
        self._update_macro_row(self._sel)
        self.mark_dirty()

    def _set_from_var(self, var, key, conv):
        if self._loading:
            return
        try:
            value = conv(var.get())
        except (TypeError, ValueError):
            return  # half-typed number; wait for a valid one
        self._set_field(key, value)

    def _commit_name(self):
        m = self.current_macro()
        if self._loading or not m:
            return
        new = self.v_name.get().strip()
        if not new or new == m["name"]:
            self.v_name.set(m["name"])
            return
        new = self._unique_name(new, skip=self._sel)
        old = m["name"]
        self.push_undo()
        m["name"] = new
        for other in self.profile["macros"]:
            for a in other.get("actions", []):
                if a.get("type") == "run_macro" and a.get("macro") == old:
                    a["macro"] = new
        for r in self.profile["remaps"]:
            if r.get("type") == "macro" and r.get("target") == old:
                r["target"] = new
        self.v_name.set(new)
        self._update_macro_row(self._sel)
        self.refresh_remaps()
        self.mark_dirty()

    def _on_mode(self, _e=None):
        mode = {v: k for k, v in MODES.items()}[self.v_mode.get()]
        self.repeat_spin.configure(state="normal" if mode == "repeat" else "disabled")
        self._set_field("mode", mode)

    def set_macro_hotkey(self):
        m = self.current_macro()
        if not m:
            return
        hk = capture(self, self.bindings, allow_mouse=True,
                     prompt=f"Press the hotkey for '{m['name']}'…")
        if not hk:
            return
        reserved = {self.settings.get("stop_hotkey"), self.settings.get("pause_hotkey")}
        if hk in reserved:
            messagebox.showwarning("Hotkey in use", f"'{hk}' is a safety hotkey (see Settings).", parent=self)
            return
        clash = [o["name"] for o in self.profile["macros"] if o is not m and o.get("hotkey") == hk]
        if clash and not messagebox.askyesno("Hotkey in use", f"'{hk}' already runs '{clash[0]}'. Use it anyway?",
                                             parent=self):
            return
        self._set_field("hotkey", hk)
        self.v_hotkey.set(pretty_hotkey(hk))

    def clear_macro_hotkey(self):
        self._set_field("hotkey", "")
        self.v_hotkey.set(pretty_hotkey(""))

    # =============================================================== actions
    def refresh_actions(self, select: list[int] | None = None):
        self.atree.delete(*self.atree.get_children())
        m = self.current_macro()
        self.act_warn.configure(text="")
        if not m:
            return
        actions = m["actions"]
        depths = loop_depths(actions)
        _, errors = find_loop_pairs(actions)
        for i, a in enumerate(actions):
            title, details = describe(a)
            tags = []
            if a.get("type") in LOOP_TYPES:
                tags.append("loop")
            elif a.get("type") == "delay":
                tags.append("delay")
            if not a.get("enabled", True):
                tags = ["off"]
                title = "⏸ " + title
            self.atree.insert("", "end", iid=str(i), values=(i + 1, "      " * depths[i] + title, details),
                              tags=tags)
        if errors:
            self.act_warn.configure(text="⚠ " + errors[0])
        if select:
            ids = [str(i) for i in select if 0 <= i < len(actions)]
            if ids:
                self.atree.selection_set(ids)
                self.atree.see(ids[-1])
                self.atree.focus(ids[-1])

    def selected_actions(self) -> list[int]:
        return sorted(int(i) for i in self.atree.selection())

    def _insert_pos(self) -> int:
        sel = self.selected_actions()
        m = self.current_macro()
        return sel[-1] + 1 if sel else len(m["actions"]) if m else 0

    def _insert_actions(self, new: list[dict], pos: int | None = None):
        m = self.current_macro()
        if not m or not new:
            return
        pos = self._insert_pos() if pos is None else pos
        self.push_undo()
        m["actions"][pos:pos] = new
        self.refresh_actions(select=list(range(pos, pos + len(new))))
        self.mark_dirty()

    def _need_macro(self) -> dict | None:
        m = self.current_macro()
        if not m:
            self.new_macro()
            m = self.current_macro()
        return m

    def add_action(self, action_type: str):
        if not self._need_macro():
            return
        if action_type == "loop_end":
            self._insert_actions([new_action("loop_end")])
            return
        res = ActionDialog(self, self, new_action(action_type)).show()
        if not res:
            return
        if res["type"] == "loop_start":
            sel = self.selected_actions()
            if len(sel) > 1:
                self._wrap(sel[0], sel[-1], res)
            else:
                self._insert_actions([res, new_action("loop_end")])
        else:
            self._insert_actions([res])

    def edit_action(self):
        m = self.current_macro()
        sel = self.selected_actions()
        if not m or not sel:
            return
        i = sel[0]
        res = ActionDialog(self, self, m["actions"][i]).show()
        if res:
            self.push_undo()
            m["actions"][i] = res
            self.refresh_actions(select=[i])
            self.mark_dirty()

    def delete_actions(self):
        m = self.current_macro()
        sel = set(self.selected_actions())
        if not m or not sel:
            return
        pairs, _ = find_loop_pairs(m["actions"])
        for i in list(sel):  # removing a repeat marker removes its partner too (keeps the body)
            if m["actions"][i].get("type") in LOOP_TYPES and i in pairs:
                sel.add(pairs[i])
        self.push_undo()
        m["actions"] = [a for i, a in enumerate(m["actions"]) if i not in sel]
        first = min(sel)
        self.refresh_actions(select=[min(first, len(m["actions"]) - 1)] if m["actions"] else None)
        self.mark_dirty()

    def duplicate_actions(self):
        m = self.current_macro()
        sel = self.selected_actions()
        if m and sel:
            self._insert_actions([copy.deepcopy(m["actions"][i]) for i in sel], pos=sel[-1] + 1)
        return "break"

    def copy_actions(self):
        m = self.current_macro()
        sel = self.selected_actions()
        if m and sel:
            self._clip = [copy.deepcopy(m["actions"][i]) for i in sel]
            self.log(f"Copied {len(sel)} action(s).")
        return "break"

    def paste_actions(self):
        if self._clip and self._need_macro():
            self._insert_actions(copy.deepcopy(self._clip))
        return "break"

    def move_actions(self, delta: int):
        m = self.current_macro()
        sel = self.selected_actions()
        if not m or not sel:
            return
        acts = m["actions"]
        if (delta < 0 and sel[0] == 0) or (delta > 0 and sel[-1] == len(acts) - 1):
            return
        self.push_undo(tag=f"move{self._sel}")
        for i in (sel if delta < 0 else reversed(sel)):
            acts[i], acts[i + delta] = acts[i + delta], acts[i]
        self.refresh_actions(select=[i + delta for i in sel])
        self.mark_dirty()

    def toggle_actions(self):
        m = self.current_macro()
        sel = self.selected_actions()
        if not m or not sel:
            return "break"
        self.push_undo()
        pairs, _ = find_loop_pairs(m["actions"])
        state = not m["actions"][sel[0]].get("enabled", True)
        for i in sel:
            m["actions"][i]["enabled"] = state
            if m["actions"][i].get("type") in LOOP_TYPES and i in pairs:
                m["actions"][pairs[i]]["enabled"] = state
        self.refresh_actions(select=sel)
        self.mark_dirty()
        return "break"

    def wrap_in_loop(self):
        sel = self.selected_actions()
        if not sel:
            messagebox.showinfo("Wrap in repeat", "Select the actions to repeat first.", parent=self)
            return
        res = ActionDialog(self, self, new_action("loop_start")).show()
        if res:
            self._wrap(sel[0], sel[-1], res)

    def _wrap(self, lo: int, hi: int, start: dict):
        m = self.current_macro()
        self.push_undo()
        m["actions"].insert(hi + 1, new_action("loop_end"))
        m["actions"].insert(lo, start)
        self.refresh_actions(select=list(range(lo, hi + 3)))
        self.mark_dirty()

    # ---- quick timing tools
    def insert_wait(self):
        if not self._need_macro():
            return
        a = new_action("delay")
        a["ms"] = max(0, to_int(self.v_quick_wait.get(), 100))
        self._insert_actions([a])

    def set_waits(self, only_selected: bool):
        m = self.current_macro()
        if not m:
            return
        ms = max(0, to_int(self.v_quick_wait.get(), 100))
        idx = self.selected_actions() if only_selected else range(len(m["actions"]))
        targets = [i for i in idx if m["actions"][i].get("type") == "delay"]
        if not targets:
            self.log("No waits " + ("selected." if only_selected else "in this macro."))
            return
        self.push_undo()
        for i in targets:
            m["actions"][i]["ms"] = ms
        self.refresh_actions(select=self.selected_actions() or None)
        self.mark_dirty()
        self.log(f"Set {len(targets)} wait(s) to {ms} ms.")

    def scale_timings(self):
        m = self.current_macro()
        factor = to_float(self.v_scale.get(), None)
        if not m or not factor or factor <= 0:
            return
        self.push_undo()
        for a in m["actions"]:
            for k in TIMING_KEYS:
                if isinstance(a.get(k), (int, float)):
                    a[k] = max(0, round(a[k] * factor))
        for k in ("action_delay_ms", "repeat_delay_ms"):
            m[k] = max(0, round(int(m.get(k, 0)) * factor))
        self.load_editor()
        self.mark_dirty()
        self.log(f"Scaled every delay in '{m['name']}' by ×{factor:g}.")

    # ---- run
    def test_run(self):
        m = self.current_macro()
        if not m:
            return
        self._commit_name()
        if self._save_job:
            self.apply_now()
        if self.macros.is_running(m["name"]):
            self.log(f"'{m['name']}' is already running.")
            return
        self.macros.start(m["name"], countdown_s=float(self.settings.get("test_countdown_s", 2)))
        if m.get("mode") in ("toggle", "hold"):
            self.log(f"'{m['name']}' loops until stopped — press {self.settings['stop_hotkey'].upper()} or ■ Stop.")

    def stop_test(self):
        m = self.current_macro()
        if m:
            self.macros.stop(m["name"])

    # ---- recording
    def start_record(self):
        if self._recorder:
            return
        m = self._need_macro()
        if not m:
            return
        self.macros.stop_all()
        self.bindings.suspend()
        s = self.settings
        self._rec_stop.clear()
        self._rec_target = (self._sel, self._insert_pos(), not m["actions"])
        self._recorder = Recorder(stop_key=last_key(s.get("record_stop_key", "f9")),
                                  record_moves=bool(s.get("record_moves")),
                                  min_delay_ms=int(s.get("record_min_delay_ms", 5)),
                                  on_stop_key=self._rec_stop.set)
        self._overlay = RecordOverlay(self, s.get("record_stop_key", "f9"), self._rec_stop.set)
        self.iconify()
        self._record_countdown(int(s.get("record_countdown_s", 3)))

    def _record_countdown(self, n: int):
        if self._rec_stop.is_set():
            self.finish_record()
            return
        if n > 0:
            self._overlay.title_lbl.configure(text=f"Recording in {n}…")
            self.after(1000, lambda: self._record_countdown(n - 1))
            return
        self._overlay.title_lbl.configure(text="●  Recording")
        self._recorder.start()
        self._record_tick()

    def _record_tick(self):
        if not self._recorder:
            return
        if self._rec_stop.is_set():
            self.finish_record()
            return
        self._overlay.count.configure(text=f"{self._recorder.count} events")
        self.after(100, self._record_tick)

    def finish_record(self):
        rec, overlay = self._recorder, self._overlay
        if not rec:
            return
        self._recorder = self._overlay = None
        rect = overlay.rect() if overlay else None
        actions = rec.stop(ignore_rect=rect) if rec.recording else []
        if overlay:
            overlay.destroy()
        self.deiconify()
        self.lift()
        self.bindings.resume()
        sel, pos, was_empty = self._rec_target
        if not actions:
            self.log("Recording stopped — nothing was recorded.")
            return
        if sel is not None and sel < len(self.profile["macros"]):
            self._sel = sel
            self.mtree.selection_set(str(sel))
        m = self.current_macro()
        self.push_undo()
        if was_empty:
            m["action_delay_ms"] = 0  # the recording already contains the real timing
            self.load_editor()
        m["actions"][pos:pos] = actions
        self.refresh_actions(select=list(range(pos, pos + len(actions))))
        self.mark_dirty()
        self.log(f"Recorded {len(actions)} action(s) into '{m['name']}'.")

    # ================================================================ remaps
    def refresh_remaps(self, select: int | None = None):
        self.rtree.delete(*self.rtree.get_children())
        for i, r in enumerate(self.profile["remaps"]):
            target = "—" if r["type"] == "disable" else r.get("target", "")
            self.rtree.insert("", "end", iid=str(i), values=(r["source"], REMAP_TYPES.get(r["type"], r["type"]),
                                                            target, "✓" if r.get("enabled", True) else "off"),
                              tags=() if r.get("enabled", True) else ("off",))
        if select is not None and self.rtree.exists(str(select)):
            self.rtree.selection_set(str(select))

    def _sel_remap(self) -> int | None:
        s = self.rtree.selection()
        return int(s[0]) if s else None

    def add_remap(self):
        res = RemapDialog(self, self, None).show()
        if res:
            self.push_undo()
            self.profile["remaps"].append(res)
            self.refresh_remaps(select=len(self.profile["remaps"]) - 1)
            self.mark_dirty()

    def edit_remap(self):
        i = self._sel_remap()
        if i is None:
            return
        res = RemapDialog(self, self, self.profile["remaps"][i]).show()
        if res:
            self.push_undo()
            self.profile["remaps"][i] = res
            self.refresh_remaps(select=i)
            self.mark_dirty()

    def delete_remap(self):
        i = self._sel_remap()
        if i is None:
            return
        self.push_undo()
        del self.profile["remaps"][i]
        self.refresh_remaps(select=min(i, len(self.profile["remaps"]) - 1))
        self.mark_dirty()

    def toggle_remap(self):
        i = self._sel_remap()
        if i is None:
            return
        self.push_undo()
        r = self.profile["remaps"][i]
        r["enabled"] = not r.get("enabled", True)
        self.refresh_remaps(select=i)
        self.mark_dirty()

    # ============================================================== settings
    def _set_setting(self, key, value):
        if self.settings.get(key) == value:
            return
        self.settings[key] = value
        if key == "always_on_top":
            self.attributes("-topmost", value)
        self.mark_dirty()

    def set_setting_hotkey(self, key):
        single = key == "record_stop_key"
        hk = capture(self, self.bindings, prompt="Press a single key…" if single else "Press the hotkey…")
        if not hk:
            return
        if single:
            hk = last_key(hk)
        self.set_vars[key].set(hk)
        self._set_setting(key, hk)

    # ============================================================== profiles
    def refresh_profiles(self):
        names = storage.list_profiles()
        if self.profile_name not in names:
            names.append(self.profile_name)
        self.profile_cb.configure(values=sorted(names))
        self.profile_var.set(self.profile_name)

    def switch_profile(self, name: str):
        if name == self.profile_name:
            return
        self._commit_name()
        self.apply_now()
        self.macros.stop_all()
        self.profile_name = name
        self.profile = storage.load_profile(name)
        self._undo.clear()
        self.refresh_profiles()
        self.refresh_macro_list(select=0 if self.profile["macros"] else None)
        self.refresh_remaps()
        self.apply_now()
        self.log(f"Switched to profile '{name}'.")

    def new_profile(self):
        name = AskString(self, "New profile", "Profile name:").show()
        if name:
            name = storage.safe_name(name)
            if name in storage.list_profiles():
                messagebox.showerror("Exists", f"There's already a profile called '{name}'.", parent=self)
                return
            storage.save_profile(name, {"macros": [], "remaps": []})
            self.switch_profile(name)

    def duplicate_profile(self):
        name = AskString(self, "Duplicate profile", "Name for the copy:", self.profile_name + " copy").show()
        if name:
            name = storage.safe_name(name)
            if name in storage.list_profiles():
                messagebox.showerror("Exists", f"There's already a profile called '{name}'.", parent=self)
                return
            self.apply_now()
            storage.save_profile(name, copy.deepcopy(self.profile))
            self.switch_profile(name)

    def rename_profile(self):
        name = AskString(self, "Rename profile", "New name:", self.profile_name).show()
        if not name:
            return
        name = storage.safe_name(name)
        if name == self.profile_name:
            return
        if name in storage.list_profiles():
            messagebox.showerror("Exists", f"There's already a profile called '{name}'.", parent=self)
            return
        self.apply_now()
        storage.rename_profile(self.profile_name, name)
        self.profile_name = name
        self.apply_now()
        self.refresh_profiles()

    def delete_profile(self):
        names = storage.list_profiles()
        if len(names) <= 1:
            messagebox.showinfo("Delete profile", "You need at least one profile.", parent=self)
            return
        if not messagebox.askyesno("Delete profile", f"Delete profile '{self.profile_name}' and all its macros?\n"
                                   "This can't be undone.", parent=self):
            return
        old = self.profile_name
        self.macros.stop_all()
        storage.delete_profile(old)
        other = [n for n in names if n != old][0]
        self.profile_name = other
        self.profile = storage.load_profile(other)
        self._undo.clear()
        self.refresh_profiles()
        self.refresh_macro_list(select=0 if self.profile["macros"] else None)
        self.refresh_remaps()
        self.apply_now()
        self.log(f"Deleted profile '{old}', switched to '{other}'.")

    # ================================================================== loop
    def _poll(self):
        last = None
        while True:
            try:
                ts, msg = self._log_q.get_nowait()
            except queue.Empty:
                break
            self.log_text.insert("end", ts + "  ", "time")
            self.log_text.insert("end", msg + "\n")
            last = msg
        if last is not None:
            self.log_text.see("end")
            self.status_msg.configure(text=last)

        running = self.macros.running_names()
        if running != self._last_running:
            self._last_running = running
            for i in range(len(self.profile["macros"])):
                self._update_macro_row(i)
            self.running_lbl.configure(text=f"▶ running: {', '.join(sorted(running))}" if running else "")

        if self.bindings.active != self._last_active:
            self._last_active = self.bindings.active
            if self.bindings.active:
                self.state_lbl.configure(text="●  Bindings on", style="Good.TLabel")
                self.pause_btn.configure(text="Pause bindings")
            else:
                self.state_lbl.configure(text="●  Paused", style="Warn.TLabel")
                self.pause_btn.configure(text="Resume bindings")
        self.after(100, self._poll)

    def on_close(self):
        if self._recorder:
            self.finish_record()
        self._commit_name()
        if self._save_job:
            self.after_cancel(self._save_job)
        storage.save_profile(self.profile_name, self.profile)
        if self.state() == "normal":
            self.app_state["geometry"] = self.geometry()
        storage.save_app(self.app_state)
        self.macros.stop_all()
        self.bindings.shutdown()
        self.destroy()
