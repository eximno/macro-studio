"""Global hotkeys and key remaps, built from the current profile."""
from __future__ import annotations

import threading
from typing import Callable

from pynput import mouse as pmouse

from .engine import MOUSE_BUTTONS, MacroManager
from .keys import HUB, SENDER, split_combo

REMAP_TYPES = {
    "key": "Send another key",
    "combo": "Send a key combo",
    "text": "Type text",
    "macro": "Run a macro",
    "mouse": "Press a mouse button",
    "disable": "Do nothing (disable key)",
}

MOUSE_TRIGGERS = {"mouse:middle": "middle", "mouse:x1": "x1", "mouse:x2": "x2"}


def _spawn(fn: Callable, *args) -> None:
    threading.Thread(target=fn, args=args, daemon=True).start()


def last_key(hotkey: str) -> str:
    parts = split_combo(hotkey)
    return parts[-1] if parts else hotkey


class BindingManager:
    def __init__(self, macros: MacroManager, log: Callable[[str], None]):
        self.macros = macros
        self._log = log
        self.active = True          # user pause switch
        self._suspended = 0         # >0 while capturing a hotkey / recording
        self._profile: dict = {"macros": [], "remaps": []}
        self._settings: dict = {}
        self._mouse_listener: pmouse.Listener | None = None
        self._mouse_handlers: dict[str, list[tuple[Callable, Callable]]] = {}
        self._lock = threading.RLock()
        HUB.start()

    # ---- public ----------------------------------------------------------
    def apply(self, profile: dict, settings: dict) -> None:
        with self._lock:
            self._profile, self._settings = profile, settings
            if not self._suspended:
                self._rebuild()

    def set_active(self, active: bool) -> None:
        with self._lock:
            self.active = active
            if not active:
                self.macros.stop_all()
            if not self._suspended:
                self._rebuild()
        self._log("Bindings ON" if active else "Bindings PAUSED (only the pause & stop hotkeys work)")

    def toggle_active(self) -> None:
        self.set_active(not self.active)

    def suspend(self) -> None:
        """Remove every hotkey and remap (used while capturing a key or recording)."""
        with self._lock:
            self._suspended += 1
            self._clear()

    def resume(self) -> None:
        with self._lock:
            self._suspended = max(0, self._suspended - 1)
            if not self._suspended:
                self._rebuild()

    def shutdown(self) -> None:
        with self._lock:
            self._suspended = 1
            self._clear()
            HUB.stop()

    # ---- internals ---------------------------------------------------------
    def _clear(self) -> None:
        HUB.clear_bindings()
        self._mouse_handlers = {}
        if self._mouse_listener:
            self._mouse_listener.stop()
            self._mouse_listener = None

    def _safe(self, what: str, fn: Callable, *args, **kwargs) -> None:
        try:
            fn(*args, **kwargs)
        except Exception as exc:
            self._log(f"⚠ Couldn't bind {what}: {exc}")

    def _rebuild(self) -> None:
        self._clear()
        s = self._settings
        if s.get("stop_hotkey"):
            self._safe(f"stop hotkey '{s['stop_hotkey']}'", HUB.add_hotkey, s["stop_hotkey"],
                       lambda: _spawn(self.macros.stop_all), suppress=False)
        if s.get("pause_hotkey"):
            self._safe(f"pause hotkey '{s['pause_hotkey']}'", HUB.add_hotkey, s["pause_hotkey"],
                       lambda: _spawn(self.toggle_active), suppress=True)
        if not self.active:
            return

        reserved = {s.get("stop_hotkey"), s.get("pause_hotkey")}
        for m in self._profile.get("macros", []):
            hk = (m.get("hotkey") or "").strip()
            if m.get("enabled", True) and hk and hk not in reserved:
                self._bind_macro(m, hk)

        for r in self._profile.get("remaps", []):
            src = (r.get("source") or "").strip()
            if r.get("enabled", True) and src and src not in reserved:
                self._safe(f"remap '{src}'", self._bind_remap, r, src)

        if self._mouse_handlers:
            self._mouse_listener = pmouse.Listener(on_click=self._on_mouse_click)
            self._mouse_listener.daemon = True
            self._mouse_listener.start()

    # -- macros
    def _macro_callbacks(self, name: str, mode: str) -> tuple[Callable, Callable]:
        def on_press():
            if mode == "hold":
                self.macros.start(name)
            elif mode == "toggle":
                self.macros.toggle(name)
            elif self.macros.is_running(name):  # once / repeat: pressing again stops it early
                self.macros.stop(name)
            else:
                self.macros.start(name)

        def on_release():
            if mode == "hold":
                self.macros.stop(name)

        return on_press, on_release

    def _bind_macro(self, m: dict, hk: str) -> None:
        on_press, on_release = self._macro_callbacks(m["name"], m.get("mode", "once"))
        if hk in MOUSE_TRIGGERS:
            self._mouse_handlers.setdefault(MOUSE_TRIGGERS[hk], []).append((on_press, on_release))
            return
        self._safe(f"macro '{m['name']}' to '{hk}'", HUB.add_hotkey, hk, lambda: _spawn(on_press),
                   lambda: _spawn(on_release), suppress=bool(m.get("block_hotkey", True)))

    def _on_mouse_click(self, _x, _y, button, pressed) -> None:
        for name, handlers in self._mouse_handlers.items():
            if MOUSE_BUTTONS.get(name) == button:
                for on_press, on_release in handlers:
                    _spawn(on_press if pressed else on_release)

    # -- remaps
    def _macro_mode(self, name: str) -> str:
        for m in self._profile.get("macros", []):
            if m.get("name") == name:
                return m.get("mode", "once")
        return "once"

    def _bind_remap(self, r: dict, src: str) -> None:
        kind, target = r.get("type", "key"), r.get("target", "")
        mouse = self.macros.mouse

        if kind in ("key", "combo"):
            down, up = (lambda: SENDER.press(target)), (lambda: SENDER.release(target))
        elif kind == "text":
            down, up = (lambda: SENDER.type(target)), None
        elif kind == "mouse":
            btn = MOUSE_BUTTONS.get(target or "left", MOUSE_BUTTONS["left"])
            down, up = (lambda: mouse.press(btn)), (lambda: mouse.release(btn))
        elif kind == "macro":
            p, rel = self._macro_callbacks(target, self._macro_mode(target))
            down, up = (lambda: _spawn(p)), (lambda: _spawn(rel))
        else:  # disable
            down = up = None

        if len(split_combo(src)) == 1:
            # A single key is taken over completely (works with any modifiers, and while held).
            def handler(is_down, is_repeat):
                if is_down:
                    if down and (not is_repeat or kind in ("key", "combo")):
                        down()
                elif up:
                    up()
            HUB.add_remap(src, handler)
        else:
            HUB.add_hotkey(src, down, up, suppress=True)
