"""Macro engine: the action catalogue and the player that runs macros.

A macro is a plain dict (so it saves straight to JSON):

    {
        "name": "Auto clicker",
        "enabled": True,
        "hotkey": "f6",            # keyboard combo, or "mouse:x1" / "mouse:x2" / "mouse:middle"
        "mode": "toggle",          # once | repeat | toggle | hold
        "repeat_count": 5,         # used by mode "repeat"
        "repeat_delay_ms": 0,      # pause between two full runs of the macro
        "block_hotkey": True,      # stop the trigger key from reaching other apps
        "action_delay_ms": 20,     # pause after every action
        "humanize_ms": 0,          # random 0..N ms added to every pause
        "speed": 1.0,              # divides every pause (2.0 = twice as fast)
        "actions": [ {"type": "mouse_click", ...}, ... ],
    }
"""
from __future__ import annotations

import copy
import random
import sys
import threading
import time
from typing import Callable

from pynput.mouse import Button, Controller as MouseController

from .keys import HUB, SENDER, validate_combo

if sys.platform == "win32":
    # Windows timers tick every ~15.6 ms by default, which would make short delays
    # (e.g. a 10 ms auto-clicker) far too slow. Ask for 1 ms precision while we run.
    try:
        import ctypes
        ctypes.windll.winmm.timeBeginPeriod(1)
    except Exception:
        pass

MOUSE_BUTTONS = {"left": Button.left, "right": Button.right, "middle": Button.middle}
for _name in ("x1", "x2"):
    if hasattr(Button, _name):
        MOUSE_BUTTONS[_name] = getattr(Button, _name)
BUTTON_NAMES = list(MOUSE_BUTTONS)

MODES = {
    "once": "Run once per press",
    "repeat": "Repeat N times per press",
    "toggle": "Toggle loop (press to start / stop)",
    "hold": "Loop while held down",
}

# Field spec: (field, label, kind, default[, choices])
# kinds: key, combo, text, int, optint, choice, bool, macro
ACTION_SPECS: dict[str, tuple[str, list[tuple]]] = {
    "key_tap": ("Press key", [
        ("key", "Key", "key", "a"),
        ("hold_ms", "Hold for (ms)", "int", 20),
    ]),
    "key_down": ("Hold key down", [("key", "Key", "key", "shift")]),
    "key_up": ("Release key", [("key", "Key", "key", "shift")]),
    "hotkey": ("Key combo", [("combo", "Combo", "combo", "ctrl+c")]),
    "type_text": ("Type text", [
        ("text", "Text", "text", "Hello!"),
        ("char_delay_ms", "Delay per character (ms)", "int", 10),
    ]),
    "mouse_click": ("Mouse click", [
        ("button", "Button", "choice", "left", BUTTON_NAMES),
        ("clicks", "Number of clicks", "int", 1),
        ("x", "X (blank = where the mouse is)", "optint", None),
        ("y", "Y (blank = where the mouse is)", "optint", None),
        ("hold_ms", "Hold each click (ms)", "int", 15),
        ("interval_ms", "Between clicks (ms)", "int", 50),
    ]),
    "mouse_down": ("Hold mouse button", [
        ("button", "Button", "choice", "left", BUTTON_NAMES),
        ("x", "X (blank = where the mouse is)", "optint", None),
        ("y", "Y (blank = where the mouse is)", "optint", None),
    ]),
    "mouse_up": ("Release mouse button", [
        ("button", "Button", "choice", "left", BUTTON_NAMES),
        ("x", "X (blank = where the mouse is)", "optint", None),
        ("y", "Y (blank = where the mouse is)", "optint", None),
    ]),
    "mouse_move": ("Move mouse", [
        ("x", "X", "int", 500),
        ("y", "Y", "int", 500),
        ("relative", "Relative to current position", "bool", False),
        ("duration_ms", "Glide time (ms, 0 = jump)", "int", 0),
    ]),
    "scroll": ("Scroll wheel", [
        ("dy", "Vertical (+ up / - down)", "int", -3),
        ("dx", "Horizontal (+ right / - left)", "int", 0),
    ]),
    "delay": ("Wait", [
        ("ms", "Wait (ms)", "int", 100),
        ("random_ms", "Plus random 0..N ms", "int", 0),
    ]),
    "wait_key": ("Wait for key press", [
        ("key", "Key", "key", "space"),
        ("timeout_ms", "Give up after (ms, 0 = never)", "int", 0),
    ]),
    "loop_start": ("Repeat block start", [("count", "Times (0 = until stopped)", "int", 5)]),
    "loop_end": ("Repeat block end", []),
    "run_macro": ("Run another macro", [("macro", "Macro", "macro", "")]),
}

# Menu layout for "Add action" (None = separator).
ACTION_MENU = [
    "key_tap", "hotkey", "type_text", "key_down", "key_up", None,
    "mouse_click", "mouse_move", "scroll", "mouse_down", "mouse_up", None,
    "delay", "wait_key", None,
    "loop_start", "loop_end", "run_macro",
]

LOOP_TYPES = ("loop_start", "loop_end")


def new_action(action_type: str) -> dict:
    _, fields = ACTION_SPECS[action_type]
    action = {"type": action_type, "enabled": True}
    for field in fields:
        action[field[0]] = copy.deepcopy(field[3])
    return action


def new_macro(name: str) -> dict:
    return {
        "name": name,
        "enabled": True,
        "hotkey": "",
        "mode": "once",
        "repeat_count": 5,
        "repeat_delay_ms": 0,
        "block_hotkey": True,
        "action_delay_ms": 20,
        "humanize_ms": 0,
        "speed": 1.0,
        "actions": [],
    }


def _xy(a: dict) -> str:
    if a.get("x") is None or a.get("y") is None:
        return ""
    return f" at ({a['x']}, {a['y']})"


def describe(a: dict) -> tuple[str, str]:
    """Return (title, details) for showing an action in a list."""
    t = a.get("type")
    title = ACTION_SPECS.get(t, (t, []))[0]
    if t == "key_tap":
        d = f"{a.get('key')}" + (f"  · hold {a.get('hold_ms')} ms" if a.get("hold_ms") else "")
    elif t in ("key_down", "key_up"):
        d = str(a.get("key"))
    elif t == "hotkey":
        d = str(a.get("combo"))
    elif t == "type_text":
        text = str(a.get("text", "")).replace("\n", "⏎")
        d = f"“{text[:40]}{'…' if len(text) > 40 else ''}”  · {a.get('char_delay_ms')} ms/char"
    elif t == "mouse_click":
        n = int(a.get("clicks", 1))
        d = f"{a.get('button')} ×{n}{_xy(a)}"
    elif t in ("mouse_down", "mouse_up"):
        d = f"{a.get('button')}{_xy(a)}"
    elif t == "mouse_move":
        rel = "by" if a.get("relative") else "to"
        d = f"{rel} ({a.get('x')}, {a.get('y')})" + (f"  · glide {a.get('duration_ms')} ms" if a.get("duration_ms") else "")
    elif t == "scroll":
        parts = []
        if a.get("dy"):
            parts.append(f"{abs(int(a['dy']))} {'up' if int(a['dy']) > 0 else 'down'}")
        if a.get("dx"):
            parts.append(f"{abs(int(a['dx']))} {'right' if int(a['dx']) > 0 else 'left'}")
        d = ", ".join(parts) or "0"
    elif t == "delay":
        d = f"{a.get('ms')} ms" + (f" + 0–{a.get('random_ms')} ms random" if a.get("random_ms") else "")
    elif t == "wait_key":
        d = str(a.get("key")) + (f"  · timeout {a.get('timeout_ms')} ms" if a.get("timeout_ms") else "")
    elif t == "loop_start":
        n = int(a.get("count", 0))
        title = "Repeat ↓"
        d = "until stopped" if n <= 0 else f"{n} times"
    elif t == "loop_end":
        title = "End repeat ↑"
        d = ""
    elif t == "run_macro":
        d = str(a.get("macro"))
    else:
        d = ""
    return title, d


def find_loop_pairs(actions: list[dict]) -> tuple[dict[int, int], list[str]]:
    """Match loop_start/loop_end markers. Returns ({index: partner}, errors)."""
    pairs: dict[int, int] = {}
    stack: list[int] = []
    errors: list[str] = []
    for i, a in enumerate(actions):
        if a.get("type") == "loop_start":
            stack.append(i)
        elif a.get("type") == "loop_end":
            if not stack:
                errors.append(f"Step {i + 1}: 'End repeat' has no matching 'Repeat' above it.")
            else:
                s = stack.pop()
                pairs[s], pairs[i] = i, s
    for s in stack:
        errors.append(f"Step {s + 1}: 'Repeat' has no matching 'End repeat' below it.")
    return pairs, errors


def loop_depths(actions: list[dict]) -> list[int]:
    depths, depth = [], 0
    for a in actions:
        if a.get("type") == "loop_end":
            depth = max(0, depth - 1)
        depths.append(depth)
        if a.get("type") == "loop_start":
            depth += 1
    return depths


def validate_key(name: str) -> bool:
    return validate_combo(name)


class _Run:
    """State for one playing macro."""

    def __init__(self, stop: threading.Event, macro: dict):
        self.stop = stop
        self.speed = max(0.01, float(macro.get("speed", 1.0) or 1.0))
        self.humanize = max(0, int(macro.get("humanize_ms", 0) or 0))
        self.held_keys: set[str] = set()
        self.held_buttons: set[str] = set()


class MacroManager:
    """Starts / stops macros, each on its own thread."""

    MAX_DEPTH = 8

    def __init__(self, get_macro: Callable[[str], dict | None], log: Callable[[str], None]):
        self._get_macro = get_macro
        self._log = log
        self._running: dict[str, threading.Event] = {}
        self._lock = threading.Lock()
        self.mouse = MouseController()

    # ---- control -------------------------------------------------------
    def is_running(self, name: str) -> bool:
        with self._lock:
            return name in self._running

    def running_names(self) -> set[str]:
        with self._lock:
            return set(self._running)

    def start(self, name: str, countdown_s: float = 0) -> bool:
        macro = self._get_macro(name)
        if macro is None:
            self._log(f"Macro '{name}' not found.")
            return False
        _, errors = find_loop_pairs(macro.get("actions", []))
        if errors:
            self._log(f"Can't run '{name}': " + " ".join(errors))
            return False
        with self._lock:
            if name in self._running:
                return False
            stop = threading.Event()
            self._running[name] = stop
        threading.Thread(target=self._play, args=(macro, stop, countdown_s), daemon=True,
                         name=f"macro:{name}").start()
        return True

    def stop(self, name: str) -> None:
        with self._lock:
            ev = self._running.get(name)
        if ev:
            ev.set()

    def toggle(self, name: str) -> None:
        if self.is_running(name):
            self.stop(name)
        else:
            self.start(name)

    def stop_all(self) -> None:
        with self._lock:
            events = list(self._running.values())
        for ev in events:
            ev.set()
        if events:
            self._log("Stopped all macros.")

    # ---- playback ------------------------------------------------------
    def _play(self, macro: dict, stop: threading.Event, countdown_s: float) -> None:
        name = macro["name"]
        run = _Run(stop, macro)
        try:
            if countdown_s > 0:
                self._log(f"'{name}' starts in {countdown_s:g} s…")
                if stop.wait(countdown_s):
                    return
            mode = macro.get("mode", "once")
            if mode == "repeat":
                total: int | None = max(1, int(macro.get("repeat_count", 1) or 1))
            elif mode in ("toggle", "hold"):
                total = None
            else:
                total = 1
            self._log(f"▶ '{name}' started" + (" (looping until stopped)" if total is None else
                                                f" ({total}×)" if total > 1 else ""))
            done = 0
            while not stop.is_set() and (total is None or done < total):
                began = time.perf_counter()
                self._run_actions(macro, run, depth=0)
                done += 1
                if stop.is_set() or (total is not None and done >= total):
                    break
                self._pause(run, int(macro.get("repeat_delay_ms", 0) or 0))
                if time.perf_counter() - began < 0.001:
                    stop.wait(0.001)  # a run that took no time would otherwise max out a CPU core
            self._log(f"■ '{name}' {'stopped' if stop.is_set() else 'finished'} after {done} run(s).")
        except Exception as exc:  # keep the app alive whatever a macro does
            self._log(f"✖ '{name}' failed: {exc}")
        finally:
            self._release_all(run)
            with self._lock:
                if self._running.get(name) is stop:
                    del self._running[name]

    def _pause(self, run: _Run, ms: float, jitter: bool = True) -> None:
        if jitter and run.humanize:
            ms += random.uniform(0, run.humanize)
        if ms > 0:
            run.stop.wait(ms / 1000.0 / run.speed)

    def _run_actions(self, macro: dict, run: _Run, depth: int) -> None:
        actions = macro.get("actions", [])
        gap = int(macro.get("action_delay_ms", 0) or 0)
        pairs, _ = find_loop_pairs(actions)
        stack: list[list] = []  # [start_index, remaining_repeats (-1 = forever), iteration_start_time]
        pc = 0
        while pc < len(actions):
            if run.stop.is_set():
                return
            a = actions[pc]
            t = a.get("type")
            enabled = a.get("enabled", True)
            if t == "loop_start":
                if enabled:  # a switched-off repeat just runs its body once
                    n = int(a.get("count", 0) or 0)
                    stack.append([pc, n - 1 if n > 0 else -1, time.perf_counter()])
            elif t == "loop_end":
                start = pairs.get(pc)
                if stack and stack[-1][0] == start:
                    top = stack[-1]
                    if top[1] != 0:
                        if top[1] > 0:
                            top[1] -= 1
                        if time.perf_counter() - top[2] < 0.001:
                            run.stop.wait(0.001)  # an empty loop would otherwise max out a CPU core
                        top[2] = time.perf_counter()
                        pc = start + 1
                        continue
                    stack.pop()
            elif enabled:
                self._do(a, run, depth)
                self._pause(run, gap)
            pc += 1

    def _do(self, a: dict, run: _Run, depth: int) -> None:
        t = a["type"]
        if t == "key_tap":
            key = a["key"]
            SENDER.press(key)
            run.held_keys.add(key)
            self._pause(run, int(a.get("hold_ms", 0) or 0), jitter=False)
            SENDER.release(key)
            run.held_keys.discard(key)
        elif t == "key_down":
            SENDER.press(a["key"])
            run.held_keys.add(a["key"])
        elif t == "key_up":
            SENDER.release(a["key"])
            run.held_keys.discard(a["key"])
        elif t == "hotkey":
            SENDER.send(a["combo"])
        elif t == "type_text":
            per_char = int(a.get("char_delay_ms", 0) or 0)
            for ch in str(a.get("text", "")):
                if run.stop.is_set():
                    return
                SENDER.type(ch)
                self._pause(run, per_char, jitter=False)
        elif t == "mouse_click":
            self._move_to(a)
            button = MOUSE_BUTTONS[a.get("button", "left")]
            clicks = max(1, int(a.get("clicks", 1) or 1))
            for i in range(clicks):
                if run.stop.is_set():
                    return
                self.mouse.press(button)
                run.held_buttons.add(a.get("button", "left"))
                self._pause(run, int(a.get("hold_ms", 0) or 0), jitter=False)
                self.mouse.release(button)
                run.held_buttons.discard(a.get("button", "left"))
                if i < clicks - 1:
                    self._pause(run, int(a.get("interval_ms", 0) or 0))
        elif t == "mouse_down":
            self._move_to(a)
            self.mouse.press(MOUSE_BUTTONS[a.get("button", "left")])
            run.held_buttons.add(a.get("button", "left"))
        elif t == "mouse_up":
            self._move_to(a)
            self.mouse.release(MOUSE_BUTTONS[a.get("button", "left")])
            run.held_buttons.discard(a.get("button", "left"))
        elif t == "mouse_move":
            self._glide(a, run)
        elif t == "scroll":
            self.mouse.scroll(int(a.get("dx", 0) or 0), int(a.get("dy", 0) or 0))
        elif t == "delay":
            ms = int(a.get("ms", 0) or 0) + random.uniform(0, int(a.get("random_ms", 0) or 0))
            self._pause(run, ms)
        elif t == "wait_key":
            timeout = int(a.get("timeout_ms", 0) or 0) / 1000.0
            began = time.perf_counter()
            while not run.stop.is_set() and not HUB.is_pressed(a["key"]):
                if timeout and time.perf_counter() - began >= timeout:
                    break
                run.stop.wait(0.01)
        elif t == "run_macro":
            if depth >= self.MAX_DEPTH:
                raise RuntimeError("macros call each other too deeply (loop between macros?)")
            sub = self._get_macro(a.get("macro", ""))
            if sub is None:
                self._log(f"Skipped: macro '{a.get('macro')}' not found.")
                return
            _, errors = find_loop_pairs(sub.get("actions", []))
            if errors:
                raise RuntimeError(f"macro '{sub['name']}': " + " ".join(errors))
            self._run_actions(sub, run, depth + 1)

    def _move_to(self, a: dict) -> None:
        if a.get("x") is not None and a.get("y") is not None:
            self.mouse.position = (int(a["x"]), int(a["y"]))

    def _glide(self, a: dict, run: _Run) -> None:
        x, y = int(a.get("x", 0) or 0), int(a.get("y", 0) or 0)
        sx, sy = self.mouse.position
        tx, ty = (sx + x, sy + y) if a.get("relative") else (x, y)
        duration = int(a.get("duration_ms", 0) or 0) / 1000.0 / run.speed
        if duration <= 0:
            self.mouse.position = (tx, ty)
            return
        steps = max(1, int(duration / 0.008))
        for i in range(1, steps + 1):
            if run.stop.is_set():
                return
            f = i / steps
            f = f * f * (3 - 2 * f)  # ease in/out
            self.mouse.position = (round(sx + (tx - sx) * f), round(sy + (ty - sy) * f))
            run.stop.wait(duration / steps)

    def _release_all(self, run: _Run) -> None:
        for key in list(run.held_keys):
            try:
                SENDER.release(key)
            except Exception:
                pass
        for b in list(run.held_buttons):
            try:
                self.mouse.release(MOUSE_BUTTONS[b])
            except Exception:
                pass
