"""Modal dialogs: key capture, action editor, remap editor, recording overlay."""
from __future__ import annotations

import copy
import queue
import tkinter as tk
from tkinter import messagebox, ttk

from . import theme as T
from .bindings import REMAP_TYPES
from .engine import ACTION_MENU, ACTION_SPECS, BUTTON_NAMES, new_action, validate_key
from .keys import HUB, SUPER, format_combo

KEY_HINT = ("Key names: a–z, 0–9, space, enter, tab, esc, backspace, delete, shift, ctrl, alt, "
            f"{SUPER}, up, down, left, right, home, end, page up, page down, f1–f20, "
            "caps lock, num 0–9… Combos use +, e.g. ctrl+shift+s.")

DELAY_PRESETS = (10, 50, 100, 250, 500, 1000, 2000, 5000)


class Dialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, title: str):
        super().__init__(parent)
        self.withdraw()
        self.parent = parent
        self.title(title)
        self.configure(bg=T.BG)
        self.transient(parent.winfo_toplevel())
        self.resizable(False, False)
        try:
            self.attributes("-topmost", bool(parent.winfo_toplevel().attributes("-topmost")))
        except tk.TclError:
            pass
        self.result = None
        self.body = ttk.Frame(self, padding=18)
        self.body.pack(fill="both", expand=True)
        self.protocol("WM_DELETE_WINDOW", self.cancel)

    def buttons(self, ok_text: str = "OK", row_parent: tk.Misc | None = None) -> ttk.Frame:
        bar = ttk.Frame(row_parent or self.body)
        ttk.Button(bar, text="Cancel", command=self.cancel).pack(side="right")
        ttk.Button(bar, text=ok_text, style="Accent.TButton", command=self.ok).pack(side="right", padx=(0, 8))
        self.bind("<Return>", lambda e: None if isinstance(e.widget, tk.Text) else self.ok())
        self.bind("<Escape>", lambda e: self.cancel())
        return bar

    def show(self):
        self.update_idletasks()
        top = self.parent.winfo_toplevel()
        x = top.winfo_rootx() + (top.winfo_width() - self.winfo_reqwidth()) // 2
        y = top.winfo_rooty() + max(0, (top.winfo_height() - self.winfo_reqheight()) // 3)
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.deiconify()
        self.grab_set()
        self.focus_set()
        self.wait_window()
        return self.result

    def ok(self):
        self.destroy()

    def cancel(self):
        self.result = None
        self.destroy()


class CaptureDialog(Dialog):
    """Waits for a key / key combo (or a mouse side button) and returns its name."""

    def __init__(self, parent, bindings, prompt: str = "Press the key or key combination…",
                 allow_mouse: bool = False):
        super().__init__(parent, "Capture key")
        self.bindings = bindings
        ttk.Label(self.body, text=prompt).pack(anchor="w")
        ttk.Label(self.body, text="Hold modifiers (ctrl / shift / alt) first, then the key. "
                                  "It's saved when you let go.", style="Muted.TLabel",
                  font=T.FONT_SMALL).pack(anchor="w", pady=(2, 0))
        self.preview = ttk.Label(self.body, text="waiting…", style="Big.TLabel")
        self.preview.pack(pady=18)
        if allow_mouse:
            row = ttk.Frame(self.body)
            row.pack(fill="x", pady=(0, 12))
            ttk.Label(row, text="Or use a mouse button:", style="Muted.TLabel").pack(side="left")
            for trig, label in (("mouse:x1", "Side 1 (back)"), ("mouse:x2", "Side 2 (forward)"),
                                ("mouse:middle", "Middle")):
                ttk.Button(row, text=label, style="Small.TButton",
                           command=lambda t=trig: self._finish(t)).pack(side="left", padx=(6, 0))
        bar = ttk.Frame(self.body)
        bar.pack(fill="x")
        ttk.Button(bar, text="Cancel", command=self.cancel).pack(side="right")
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self._q: queue.Queue = queue.Queue()
        self._done = False
        self._held: set[str] = set()
        self._combo: list[str] = []
        bindings.suspend()
        HUB.add_tap(self._on_key)
        self.after(40, self._poll)

    def _on_key(self, name: str, down: bool, repeat: bool) -> None:
        # Runs on the keyboard hook thread: only touch plain data here.
        if down:
            self._held.add(name)
            if name not in self._combo:
                self._combo.append(name)
        else:
            self._held.discard(name)
            if not self._held and self._combo:
                self._q.put(format_combo(self._combo))
                self._combo = []

    def _poll(self):
        if self._done:
            return
        try:
            hk = self._q.get_nowait()
        except queue.Empty:
            self.preview.configure(text=format_combo(self._combo) or "waiting…")
            self.after(40, self._poll)
            return
        HUB.remove_tap(self._on_key)
        self.preview.configure(text=hk)
        self.after(250, lambda: self._finish(hk))

    def _finish(self, value):
        if self._done:
            return
        self._done = True
        HUB.remove_tap(self._on_key)
        self.result = value
        self.bindings.resume()
        self.destroy()

    def cancel(self):
        if not self._done:
            self._done = True
            HUB.remove_tap(self._on_key)
            self.bindings.resume()
        self.result = None
        self.destroy()


def capture(parent, bindings, allow_mouse=False, prompt="Press the key or key combination…"):
    return CaptureDialog(parent, bindings, prompt, allow_mouse).show()


def _spin(parent, var, lo=0, hi=10_000_000, step=1, width=12):
    return ttk.Spinbox(parent, from_=lo, to=hi, increment=step, textvariable=var, width=width)


class ActionDialog(Dialog):
    def __init__(self, parent, app, action: dict):
        super().__init__(parent, "Action")
        self.app = app
        self.action = copy.deepcopy(action)
        self.vars: dict[str, tuple[str, object]] = {}
        self._labels = {ACTION_SPECS[t][0]: t for t in ACTION_MENU if t}

        top = ttk.Frame(self.body)
        top.pack(fill="x")
        ttk.Label(top, text="Action", font=T.FONT_H2).pack(side="left")
        self.type_var = tk.StringVar(value=ACTION_SPECS[self.action["type"]][0])
        cb = ttk.Combobox(top, textvariable=self.type_var, values=list(self._labels), state="readonly", width=26)
        cb.pack(side="left", padx=(12, 0))
        cb.bind("<<ComboboxSelected>>", self._type_changed)

        ttk.Separator(self.body).pack(fill="x", pady=12)
        self.fields = ttk.Frame(self.body)
        self.fields.pack(fill="x")
        self.extra = ttk.Frame(self.body)
        self.extra.pack(fill="x")
        self.enabled = tk.BooleanVar(value=self.action.get("enabled", True))
        ttk.Checkbutton(self.body, text="Enabled", variable=self.enabled).pack(anchor="w", pady=(10, 0))
        ttk.Separator(self.body).pack(fill="x", pady=12)
        self.buttons("Save").pack(fill="x")
        self._pos_job = None
        self._build()

    def _type_changed(self, _e=None):
        new_type = self._labels[self.type_var.get()]
        if new_type == self.action["type"]:
            return
        old = self._collect(validate=False) or {}
        fresh = new_action(new_type)
        for k in fresh:
            if k in old and k != "type":
                fresh[k] = old[k]
        self.action = fresh
        self._build()

    def _build(self):
        for w in list(self.fields.winfo_children()) + list(self.extra.winfo_children()):
            w.destroy()
        if self._pos_job:
            self.after_cancel(self._pos_job)
            self._pos_job = None
        self.vars.clear()
        t = self.action["type"]
        _, spec = ACTION_SPECS[t]
        if not spec:
            ttk.Label(self.fields, text="Marks the end of the nearest 'Repeat' block above it.",
                      style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        first = None
        for r, field in enumerate(spec):
            name, label, kind, default = field[:4]
            val = self.action.get(name, default)
            ttk.Label(self.fields, text=label).grid(row=r, column=0, sticky="w", pady=5, padx=(0, 14))
            if kind in ("key", "combo"):
                var = tk.StringVar(value=val or "")
                w = ttk.Entry(self.fields, textvariable=var, width=26)
                w.grid(row=r, column=1, sticky="we")
                ttk.Button(self.fields, text="Capture…", style="Small.TButton",
                           command=lambda v=var: self._capture(v)).grid(row=r, column=2, padx=(8, 0))
            elif kind == "text":
                var = None
                w = tk.Text(self.fields, width=40, height=4, bg=T.FIELD, fg=T.FG, insertbackground=T.FG,
                            relief="flat", wrap="word", font=T.FONT, highlightthickness=1,
                            highlightbackground=T.BORDER, highlightcolor=T.ACCENT, padx=6, pady=4)
                w.insert("1.0", str(val))
                w.grid(row=r, column=1, columnspan=2, sticky="we")
                self.vars[name] = (kind, w)
                first = first or w
                continue
            elif kind == "int":
                var = tk.StringVar(value=str(val))
                signed = name in ("x", "y", "dx", "dy")
                step = 10 if name.endswith("_ms") or name == "ms" else 1
                w = _spin(self.fields, var, lo=-100_000 if signed else 0, step=step)
                w.grid(row=r, column=1, sticky="w")
            elif kind == "optint":
                var = tk.StringVar(value="" if val is None else str(val))
                w = ttk.Entry(self.fields, textvariable=var, width=12)
                w.grid(row=r, column=1, sticky="w")
            elif kind == "choice":
                var = tk.StringVar(value=val)
                w = ttk.Combobox(self.fields, textvariable=var, values=field[4], state="readonly", width=12)
                w.grid(row=r, column=1, sticky="w")
            elif kind == "bool":
                var = tk.BooleanVar(value=bool(val))
                w = ttk.Checkbutton(self.fields, variable=var)
                w.grid(row=r, column=1, sticky="w")
            elif kind == "macro":
                names = [m["name"] for m in self.app.profile["macros"] if m is not self.app.current_macro()]
                var = tk.StringVar(value=val or (names[0] if names else ""))
                w = ttk.Combobox(self.fields, textvariable=var, values=names, state="readonly", width=26)
                w.grid(row=r, column=1, sticky="w")
            else:
                continue
            self.vars[name] = (kind, var)
            first = first or w

        names = {f[0] for f in spec}
        if t == "delay":
            row = ttk.Frame(self.extra)
            row.pack(fill="x", pady=(10, 0))
            ttk.Label(row, text="Quick:", style="Muted.TLabel").pack(side="left", padx=(0, 6))
            for ms in DELAY_PRESETS:
                label = f"{ms // 1000} s" if ms >= 1000 else f"{ms} ms"
                ttk.Button(row, text=label, style="Small.TButton",
                           command=lambda v=ms: self.vars["ms"][1].set(str(v))).pack(side="left", padx=2)
        if {"x", "y"} <= names:
            row = ttk.Frame(self.extra)
            row.pack(fill="x", pady=(10, 0))
            self.pick_btn = ttk.Button(row, text="⌖ Pick position (3 s)", style="Small.TButton",
                                       command=self._pick)
            self.pick_btn.pack(side="left")
            self.pos_lbl = ttk.Label(row, text="", style="Muted.TLabel", font=T.FONT_SMALL)
            self.pos_lbl.pack(side="left", padx=10)
            self._track_pos()
        if names & {"key", "combo"}:
            ttk.Label(self.extra, text=KEY_HINT, style="Muted.TLabel", font=T.FONT_SMALL,
                      wraplength=460, justify="left").pack(anchor="w", pady=(10, 0))
        if t == "type_text":
            ttk.Label(self.extra, text="Line breaks are typed as Enter.", style="Muted.TLabel",
                      font=T.FONT_SMALL).pack(anchor="w", pady=(8, 0))
        if first is not None:
            self.after(50, first.focus_set)

    def _track_pos(self):
        try:
            x, y = self.app.macros.mouse.position
            self.pos_lbl.configure(text=f"mouse is at ({int(x)}, {int(y)})")
        except Exception:
            pass
        self._pos_job = self.after(100, self._track_pos)

    def _pick(self, n=3):
        if n > 0:
            self.pick_btn.configure(text=f"Move the mouse there… {n}", state="disabled")
            self.after(1000, lambda: self._pick(n - 1))
            return
        x, y = self.app.macros.mouse.position
        self.vars["x"][1].set(str(int(x)))
        self.vars["y"][1].set(str(int(y)))
        self.pick_btn.configure(text="⌖ Pick position (3 s)", state="normal")
        self.lift()

    def _capture(self, var):
        hk = capture(self, self.app.bindings)
        if hk:
            var.set(hk)

    def _collect(self, validate=True):
        out = {"type": self.action["type"], "enabled": bool(self.enabled.get())}
        for name, (kind, var) in self.vars.items():
            if kind == "text":
                out[name] = var.get("1.0", "end-1c")
                continue
            raw = var.get()
            if kind in ("key", "combo"):
                raw = raw.strip().lower()
                if validate and not validate_key(raw):
                    messagebox.showerror("Unknown key", f"'{raw}' isn't a key name I know.\n\n{KEY_HINT}",
                                         parent=self)
                    return None
                out[name] = raw
            elif kind == "int":
                try:
                    out[name] = int(float(str(raw).strip() or 0))
                except ValueError:
                    if validate:
                        messagebox.showerror("Not a number", f"'{raw}' isn't a whole number.", parent=self)
                        return None
                    out[name] = 0
            elif kind == "optint":
                raw = str(raw).strip()
                try:
                    out[name] = int(float(raw)) if raw else None
                except ValueError:
                    if validate:
                        messagebox.showerror("Not a number", f"'{raw}' isn't a whole number.", parent=self)
                        return None
                    out[name] = None
            elif kind == "bool":
                out[name] = bool(raw)
            else:
                out[name] = raw
        if validate and "x" in out and "y" in out and (out["x"] is None) != (out["y"] is None):
            messagebox.showerror("Position", "Fill in both X and Y, or leave both blank.", parent=self)
            return None
        if validate and out["type"] == "run_macro" and not out.get("macro"):
            messagebox.showerror("Pick a macro", "Choose which macro to run.", parent=self)
            return None
        return out

    def ok(self):
        out = self._collect()
        if out is None:
            return
        self.result = out
        self.destroy()

    def destroy(self):
        if self._pos_job:
            self.after_cancel(self._pos_job)
            self._pos_job = None
        super().destroy()


class RemapDialog(Dialog):
    def __init__(self, parent, app, remap: dict | None):
        super().__init__(parent, "Key remap")
        self.app = app
        r = copy.deepcopy(remap) if remap else {"source": "", "type": "key", "target": "", "enabled": True}
        self._labels = {v: k for k, v in REMAP_TYPES.items()}
        g = ttk.Frame(self.body)
        g.pack(fill="x")
        ttk.Label(g, text="When I press").grid(row=0, column=0, sticky="w", pady=6, padx=(0, 14))
        self.src = tk.StringVar(value=r["source"])
        ttk.Entry(g, textvariable=self.src, width=24).grid(row=0, column=1, sticky="we")
        ttk.Button(g, text="Capture…", style="Small.TButton",
                   command=lambda: self._cap(self.src)).grid(row=0, column=2, padx=(8, 0))
        ttk.Label(g, text="Instead").grid(row=1, column=0, sticky="w", pady=6)
        self.kind = tk.StringVar(value=REMAP_TYPES.get(r["type"], REMAP_TYPES["key"]))
        cb = ttk.Combobox(g, textvariable=self.kind, values=list(self._labels), state="readonly", width=24)
        cb.grid(row=1, column=1, sticky="w")
        cb.bind("<<ComboboxSelected>>", lambda e: self._build_target())
        self.target_row = ttk.Frame(g)
        self.target_row.grid(row=2, column=0, columnspan=3, sticky="we", pady=6)
        self.target = tk.StringVar(value=r.get("target", ""))
        self.enabled = tk.BooleanVar(value=r.get("enabled", True))
        ttk.Checkbutton(self.body, text="Enabled", variable=self.enabled).pack(anchor="w", pady=(6, 0))
        self.hint = ttk.Label(self.body, text="", style="Muted.TLabel", font=T.FONT_SMALL, wraplength=440,
                              justify="left")
        self.hint.pack(anchor="w", pady=(8, 0))
        ttk.Separator(self.body).pack(fill="x", pady=12)
        self.buttons("Save").pack(fill="x")
        self._build_target(initial=True)

    def _cap(self, var):
        hk = capture(self, self.app.bindings)
        if hk:
            var.set(hk)

    def _type(self):
        return self._labels[self.kind.get()]

    def _build_target(self, initial=False):
        for w in self.target_row.winfo_children():
            w.destroy()
        t = self._type()
        if not initial:
            self.target.set("")
        hints = {
            "key": "Holding the key holds the new key too — works for games.",
            "combo": "e.g. ctrl+c. The combo is held while the key is held.",
            "text": "Types this text every time you press the key.",
            "macro": "Runs the macro using that macro's own mode (once / repeat / toggle / hold).",
            "mouse": "The key acts like a mouse button (hold to drag).",
            "disable": "The key does nothing while bindings are on.",
        }
        self.hint.configure(text=hints[t] + "\n" + KEY_HINT)
        if t == "disable":
            return
        ttk.Label(self.target_row, text={"key": "Key", "combo": "Combo", "text": "Text", "macro": "Macro",
                                         "mouse": "Button"}[t], width=13).pack(side="left")
        if t in ("key", "combo"):
            ttk.Entry(self.target_row, textvariable=self.target, width=24).pack(side="left")
            ttk.Button(self.target_row, text="Capture…", style="Small.TButton",
                       command=lambda: self._cap(self.target)).pack(side="left", padx=(8, 0))
        elif t == "text":
            ttk.Entry(self.target_row, textvariable=self.target, width=36).pack(side="left")
        elif t == "macro":
            names = [m["name"] for m in self.app.profile["macros"]]
            if not self.target.get() and names:
                self.target.set(names[0])
            ttk.Combobox(self.target_row, textvariable=self.target, values=names, state="readonly",
                         width=26).pack(side="left")
        elif t == "mouse":
            if not self.target.get():
                self.target.set("left")
            ttk.Combobox(self.target_row, textvariable=self.target, values=BUTTON_NAMES, state="readonly",
                         width=12).pack(side="left")

    def ok(self):
        src = self.src.get().strip().lower()
        t = self._type()
        target = self.target.get().strip()
        if not validate_key(src):
            messagebox.showerror("Unknown key", f"'{src}' isn't a key name I know.\n\n{KEY_HINT}", parent=self)
            return
        if t in ("key", "combo"):
            target = target.lower()
            if not validate_key(target):
                messagebox.showerror("Unknown key", f"'{target}' isn't a key name I know.", parent=self)
                return
        if t in ("text", "macro") and not target:
            messagebox.showerror("Missing", "Fill in what the key should do.", parent=self)
            return
        self.result = {"source": src, "type": t, "target": target, "enabled": bool(self.enabled.get())}
        self.destroy()


class RecordOverlay(tk.Toplevel):
    """Small always-on-top window shown while recording."""

    def __init__(self, root, stop_key: str, on_stop):
        super().__init__(root)
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.configure(bg=T.CARD, highlightthickness=2, highlightbackground=T.BAD)
        f = tk.Frame(self, bg=T.CARD, padx=16, pady=12)
        f.pack()
        self.title_lbl = tk.Label(f, text="Get ready…", bg=T.CARD, fg=T.BAD, font=T.FONT_TITLE)
        self.title_lbl.pack(anchor="w")
        self.info = tk.Label(f, text=f"Press {stop_key.upper()} or click Stop to finish.", bg=T.CARD,
                             fg=T.MUTED, font=T.FONT_SMALL)
        self.info.pack(anchor="w", pady=(2, 8))
        self.count = tk.Label(f, text="0 events", bg=T.CARD, fg=T.FG, font=T.FONT_SMALL)
        self.count.pack(anchor="w")
        ttk.Button(f, text="■ Stop recording", style="Danger.TButton", command=on_stop).pack(fill="x", pady=(8, 0))
        self.update_idletasks()
        sw = self.winfo_screenwidth()
        self.geometry(f"+{sw - self.winfo_reqwidth() - 24}+24")

    def rect(self):
        x, y = self.winfo_rootx(), self.winfo_rooty()
        return (x - 4, y - 4, x + self.winfo_width() + 4, y + self.winfo_height() + 4)
