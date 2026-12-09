"""Records keyboard and mouse input and turns it into macro actions."""
from __future__ import annotations

import threading
import time
from typing import Callable

from pynput import mouse as pmouse

from .engine import MOUSE_BUTTONS
from .keys import HUB, normalize

_BUTTON_NAME = {v: k for k, v in MOUSE_BUTTONS.items()}


class Recorder:
    def __init__(self, stop_key: str = "f9", record_moves: bool = False, min_delay_ms: int = 5,
                 on_stop_key: Callable[[], None] | None = None):
        self.stop_key = normalize(stop_key)
        self.record_moves = record_moves
        self.min_delay_ms = min_delay_ms
        self.on_stop_key = on_stop_key
        self.events: list[tuple] = []  # (time, kind, data...)
        self._down_keys: set[str] = set()
        self._last_move = 0.0
        self._tapping = False
        self._mouse: pmouse.Listener | None = None
        self._lock = threading.Lock()
        self.recording = False

    @property
    def count(self) -> int:
        return len(self.events)

    def start(self) -> None:
        self.events.clear()
        self._down_keys.clear()
        self.recording = True
        HUB.add_tap(self._on_key)
        self._tapping = True
        self._mouse = pmouse.Listener(on_click=self._on_click, on_scroll=self._on_scroll,
                                      on_move=self._on_move if self.record_moves else None)
        self._mouse.daemon = True
        self._mouse.start()

    def _add(self, *event) -> None:
        if self.recording:
            with self._lock:
                self.events.append((time.perf_counter(), *event))

    def _on_key(self, name: str, down: bool, repeat: bool) -> None:
        if name == self.stop_key:
            if down and self.on_stop_key and self.recording:
                threading.Thread(target=self.on_stop_key, daemon=True).start()
            return
        if down:
            if repeat or name in self._down_keys:  # auto-repeat while held
                return
            self._down_keys.add(name)
            self._add("key_down", name)
        elif name in self._down_keys:
            self._down_keys.discard(name)
            self._add("key_up", name)

    def _on_click(self, x, y, button, pressed) -> None:
        name = _BUTTON_NAME.get(button)
        if name:
            self._add("mouse_down" if pressed else "mouse_up", name, int(x), int(y))

    def _on_scroll(self, x, y, dx, dy) -> None:
        self._add("scroll", int(dx), int(dy), int(x), int(y))

    def _on_move(self, x, y) -> None:
        now = time.perf_counter()
        if now - self._last_move >= 0.02:
            self._last_move = now
            self._add("move", int(x), int(y))

    def stop(self, ignore_rect: tuple[int, int, int, int] | None = None) -> list[dict]:
        """Stop recording and return actions. Clicks inside ignore_rect (x1, y1, x2, y2) are dropped."""
        self.recording = False
        if self._tapping:
            HUB.remove_tap(self._on_key)
            self._tapping = False
        if self._mouse:
            self._mouse.stop()
            self._mouse = None
        with self._lock:
            events = list(self.events)
        if ignore_rect:
            x1, y1, x2, y2 = ignore_rect
            events = [e for e in events
                      if not (e[1] in ("mouse_down", "mouse_up", "move") and
                              x1 <= e[-2] <= x2 and y1 <= e[-1] <= y2)]
        return self._to_actions(events)

    def _to_actions(self, events: list[tuple]) -> list[dict]:
        raw: list[dict] = []
        prev_t = events[0][0] if events else 0.0
        for e in events:
            t, kind, *data = e
            gap = round((t - prev_t) * 1000)
            prev_t = t
            if raw and gap >= self.min_delay_ms:
                raw.append({"type": "delay", "enabled": True, "ms": gap, "random_ms": 0})
            if kind in ("key_down", "key_up"):
                raw.append({"type": kind, "enabled": True, "key": data[0]})
            elif kind in ("mouse_down", "mouse_up"):
                raw.append({"type": kind, "enabled": True, "button": data[0], "x": data[1], "y": data[2]})
            elif kind == "scroll":
                raw.append({"type": "scroll", "enabled": True, "dx": data[0], "dy": data[1]})
            elif kind == "move":
                raw.append({"type": "mouse_move", "enabled": True, "x": data[0], "y": data[1],
                            "relative": False, "duration_ms": 0})
        return self._merge_taps(raw)

    @staticmethod
    def _merge_taps(raw: list[dict]) -> list[dict]:
        """Turn down → (wait) → up of the same key/button into one 'press' / 'click' action."""
        out: list[dict] = []
        i = 0
        while i < len(raw):
            a = raw[i]
            nxt = raw[i + 1] if i + 1 < len(raw) else None
            after = raw[i + 2] if i + 2 < len(raw) else None
            if a["type"] == "key_down":
                if nxt and nxt["type"] == "key_up" and nxt["key"] == a["key"]:
                    out.append({"type": "key_tap", "enabled": True, "key": a["key"], "hold_ms": 0})
                    i += 2
                    continue
                if (nxt and nxt["type"] == "delay" and after and after["type"] == "key_up"
                        and after["key"] == a["key"]):
                    out.append({"type": "key_tap", "enabled": True, "key": a["key"], "hold_ms": nxt["ms"]})
                    i += 3
                    continue
            if a["type"] == "mouse_down":
                def same(b):
                    return (b and b["type"] == "mouse_up" and b["button"] == a["button"]
                            and abs(b["x"] - a["x"]) <= 3 and abs(b["y"] - a["y"]) <= 3)
                hold = None
                if same(nxt):
                    hold, step = 0, 2
                elif nxt and nxt["type"] == "delay" and same(after):
                    hold, step = nxt["ms"], 3
                if hold is not None:
                    out.append({"type": "mouse_click", "enabled": True, "button": a["button"], "clicks": 1,
                                "x": a["x"], "y": a["y"], "hold_ms": hold, "interval_ms": 50})
                    i += step
                    continue
            out.append(a)
            i += 1
        return out
