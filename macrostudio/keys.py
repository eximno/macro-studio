"""Cross-platform keyboard layer (Windows, macOS, Linux) built on pynput.

- Key names: one canonical, layout-independent name per physical key ("a", "space", "ctrl", "f5"…).
- InputHub: one global keyboard hook. It tracks which keys are held, fires hotkeys, applies key
  remaps and can *block* keys from reaching other apps (Windows and macOS).
- Sender: presses / releases / types keys. Events we send ourselves are ignored by the hub, so a
  remap can never trigger itself.
"""
from __future__ import annotations

import os
import queue
import sys
import threading
from dataclasses import dataclass, field
from typing import Callable

from pynput import keyboard as pkb

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

SUPER = "cmd" if IS_MAC else "windows"
MODIFIERS = ("ctrl", "alt", "shift", SUPER)

# ----------------------------------------------------------------------------- names
_ALIASES = {
    "control": "ctrl", "left ctrl": "ctrl", "right ctrl": "ctrl", "lctrl": "ctrl", "rctrl": "ctrl",
    "left shift": "shift", "right shift": "shift", "lshift": "shift", "rshift": "shift",
    "option": "alt", "opt": "alt", "left alt": "alt", "right alt": "alt", "alt gr": "alt", "altgr": "alt",
    "cmd": SUPER, "command": SUPER, "win": SUPER, "windows": SUPER, "left windows": SUPER,
    "right windows": SUPER, "super": SUPER, "meta": SUPER, "left cmd": SUPER, "right cmd": SUPER,
    "return": "enter", "escape": "esc", "del": "delete", "ins": "insert", "spacebar": "space",
    "pgup": "page up", "pgdn": "page down", "pageup": "page up", "pagedown": "page down",
    "page_up": "page up", "page_down": "page down", "capslock": "caps lock", "caps_lock": "caps lock",
    "numlock": "num lock", "scrolllock": "scroll lock", "prtsc": "print screen", "print": "print screen",
    "printscreen": "print screen", "break": "pause", "apps": "menu", "back": "backspace",
    "arrow up": "up", "arrow down": "down", "arrow left": "left", "arrow right": "right",
    "minus": "-", "plus": "=", "equals": "=", "comma": ",", "period": ".", "dot": ".", "slash": "/",
    "backslash": "\\", "semicolon": ";", "quote": "'", "apostrophe": "'", "backtick": "`", "grave": "`",
    "mute": "volume mute", "play": "play/pause", "play pause": "play/pause", "next": "next track",
    "previous": "previous track", "prev track": "previous track",
}

# Keys pynput knows on every OS (attribute names of pynput.keyboard.Key).
_PYNPUT_ATTR = {
    "alt": "alt", "backspace": "backspace", "caps lock": "caps_lock", SUPER: "cmd", "ctrl": "ctrl",
    "delete": "delete", "down": "down", "end": "end", "enter": "enter", "esc": "esc", "home": "home",
    "insert": "insert", "left": "left", "menu": "menu", "num lock": "num_lock", "page down": "page_down",
    "page up": "page_up", "pause": "pause", "print screen": "print_screen", "right": "right",
    "scroll lock": "scroll_lock", "shift": "shift", "space": "space", "tab": "tab", "up": "up",
    "volume up": "media_volume_up", "volume down": "media_volume_down", "volume mute": "media_volume_mute",
    "play/pause": "media_play_pause", "next track": "media_next", "previous track": "media_previous",
    **{f"f{i}": f"f{i}" for i in range(1, 21)},
}

# Windows virtual-key codes.
_WIN_VK: dict[str, int] = {
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{str(d): 0x30 + d for d in range(10)},
    **{f"f{i}": 0x6F + i for i in range(1, 25)},
    "space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "backspace": 0x08, "delete": 0x2E,
    "insert": 0x2D, "home": 0x24, "end": 0x23, "page up": 0x21, "page down": 0x22, "left": 0x25,
    "up": 0x26, "right": 0x27, "down": 0x28, "caps lock": 0x14, "num lock": 0x90, "scroll lock": 0x91,
    "print screen": 0x2C, "pause": 0x13, "menu": 0x5D, "ctrl": 0x11, "shift": 0x10, "alt": 0x12,
    "windows": 0x5B, ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0,
    "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
    **{f"num {d}": 0x60 + d for d in range(10)},
    "num *": 0x6A, "num +": 0x6B, "num -": 0x6D, "num .": 0x6E, "num /": 0x6F,
    "volume mute": 0xAD, "volume down": 0xAE, "volume up": 0xAF, "next track": 0xB0,
    "previous track": 0xB1, "play/pause": 0xB3,
}
_WIN_VK = {k.lower(): v for k, v in _WIN_VK.items()}
_WIN_VK_NAME = {v: k for k, v in _WIN_VK.items()}
_WIN_VK_NAME.update({0xA0: "shift", 0xA1: "shift", 0xA2: "ctrl", 0xA3: "ctrl", 0xA4: "alt", 0xA5: "alt",
                     0x5C: "windows"})

# macOS virtual key codes (physical positions, layout independent).
_MAC_VK: dict[str, int] = {
    "a": 0x00, "s": 0x01, "d": 0x02, "f": 0x03, "h": 0x04, "g": 0x05, "z": 0x06, "x": 0x07, "c": 0x08,
    "v": 0x09, "b": 0x0B, "q": 0x0C, "w": 0x0D, "e": 0x0E, "r": 0x0F, "y": 0x10, "t": 0x11, "1": 0x12,
    "2": 0x13, "3": 0x14, "4": 0x15, "6": 0x16, "5": 0x17, "=": 0x18, "9": 0x19, "7": 0x1A, "-": 0x1B,
    "8": 0x1C, "0": 0x1D, "]": 0x1E, "o": 0x1F, "u": 0x20, "[": 0x21, "i": 0x22, "p": 0x23,
    "enter": 0x24, "l": 0x25, "j": 0x26, "'": 0x27, "k": 0x28, ";": 0x29, "\\": 0x2A, ",": 0x2B,
    "/": 0x2C, "n": 0x2D, "m": 0x2E, ".": 0x2F, "tab": 0x30, "space": 0x31, "`": 0x32,
    "backspace": 0x33, "esc": 0x35, "cmd": 0x37, "shift": 0x38, "caps lock": 0x39, "alt": 0x3A,
    "ctrl": 0x3B, "f17": 0x40, "num .": 0x41, "num *": 0x43, "num +": 0x45, "volume up": 0x48,
    "volume down": 0x49, "volume mute": 0x4A, "num /": 0x4B, "num enter": 0x4C, "num -": 0x4E,
    "f18": 0x4F, "f19": 0x50, "num =": 0x51, "num 0": 0x52, "num 1": 0x53, "num 2": 0x54, "num 3": 0x55,
    "num 4": 0x56, "num 5": 0x57, "num 6": 0x58, "num 7": 0x59, "f20": 0x5A, "num 8": 0x5B,
    "num 9": 0x5C, "f5": 0x60, "f6": 0x61, "f7": 0x62, "f3": 0x63, "f8": 0x64, "f9": 0x65, "f11": 0x67,
    "f13": 0x69, "f16": 0x6A, "f14": 0x6B, "f10": 0x6D, "f12": 0x6F, "f15": 0x71, "insert": 0x72,
    "home": 0x73, "page up": 0x74, "delete": 0x75, "f4": 0x76, "end": 0x77, "f2": 0x78,
    "page down": 0x79, "f1": 0x7A, "left": 0x7B, "right": 0x7C, "down": 0x7D, "up": 0x7E,
}
_MAC_VK_NAME = {v: k for k, v in _MAC_VK.items()}
_MAC_VK_NAME.update({0x36: "cmd", 0x3C: "shift", 0x3D: "alt", 0x3E: "ctrl"})
_MAC_FLAG = {"shift": 0x20000, "ctrl": 0x40000, "alt": 0x80000, "cmd": 0x100000}

KNOWN_NAMES = sorted(set(_PYNPUT_ATTR) | set(_WIN_VK if IS_WIN else _MAC_VK if IS_MAC else {}))


def normalize(name: str) -> str:
    s = str(name).strip()
    n = s.lower() if len(s) <= 1 else " ".join(s.lower().replace("_", " ").split())
    if n.startswith("numpad "):
        n = "num " + n[7:]
    return _ALIASES.get(n, n)


def split_combo(combo: str) -> list[str]:
    """'Ctrl + Shift + A' -> ['ctrl', 'shift', 'a']   (a lone '+' is the '=' key's shifted symbol)."""
    combo = str(combo).strip()
    if not combo:
        return []
    if combo == "+":
        return ["="]
    parts = [normalize(p) for p in combo.split("+") if p.strip()]
    return parts


def is_known(name: str) -> bool:
    if len(name) == 1:
        return True
    if name.startswith("vk") and name[2:].isdigit():
        return True
    if name in _PYNPUT_ATTR and hasattr(pkb.Key, _PYNPUT_ATTR[name]):
        return True
    return name in (_WIN_VK if IS_WIN else _MAC_VK if IS_MAC else {})


def validate_combo(combo: str) -> bool:
    parts = split_combo(combo)
    return bool(parts) and all(is_known(p) for p in parts)


def format_combo(names) -> str:
    names = list(dict.fromkeys(normalize(n) for n in names))
    mods = [m for m in MODIFIERS if m in names]
    rest = [n for n in names if n not in MODIFIERS]
    return "+".join(mods + rest)


def to_pynput(name: str):
    n = normalize(name)
    if n.startswith("vk") and n[2:].isdigit():
        return pkb.KeyCode.from_vk(int(n[2:]))
    attr = _PYNPUT_ATTR.get(n)
    if attr and hasattr(pkb.Key, attr):
        return getattr(pkb.Key, attr)
    if IS_WIN and n in _WIN_VK:
        return pkb.KeyCode.from_vk(_WIN_VK[n])
    if IS_MAC and n in _MAC_VK:
        return pkb.KeyCode.from_vk(_MAC_VK[n])
    if len(n) == 1:
        return pkb.KeyCode.from_char(n)
    raise ValueError(f"unknown key '{name}'")


# ----------------------------------------------------------------------------- hub
@dataclass(eq=False)
class Hotkey:
    mods: frozenset
    trigger: str
    on_press: Callable | None
    on_release: Callable | None
    suppress: bool
    active: bool = field(default=False)


class InputHub:
    def __init__(self):
        self.pressed: set[str] = set()
        self._lock = threading.RLock()
        self._hotkeys: list[Hotkey] = []
        self._remaps: dict[str, Callable[[bool, bool], None]] = {}
        self._taps: list[Callable[[str, bool, bool], None]] = []
        self._swallowed: set[str] = set()   # keys whose press we blocked, so we block the release too
        self._listener = None
        self._jobs: queue.Queue = queue.Queue()
        self._own_pid = os.getpid()
        threading.Thread(target=self._worker, daemon=True, name="input-jobs").start()

    # ---- lifecycle
    def start(self) -> None:
        if self._listener:
            return
        if IS_WIN:
            self._listener = pkb.Listener(win32_event_filter=self._win_filter)
        elif IS_MAC:
            self._listener = pkb.Listener(darwin_intercept=self._mac_intercept)
        else:
            self._listener = pkb.Listener(on_press=lambda k, *a: self._linux(k, True, a),
                                          on_release=lambda k, *a: self._linux(k, False, a))
        self._listener.daemon = True
        self._listener.start()

    def stop(self) -> None:
        if self._listener:
            self._listener.stop()
            self._listener = None

    def is_trusted(self) -> bool:
        """macOS only: has the user granted the Accessibility permission?"""
        if not IS_MAC:
            return True
        try:
            import HIServices
            return bool(HIServices.AXIsProcessTrusted())
        except Exception:
            return True

    # ---- registration (used by bindings / recorder / capture)
    def clear_bindings(self) -> None:
        with self._lock:
            self._hotkeys = []
            self._remaps = {}

    def add_hotkey(self, combo: str, on_press=None, on_release=None, suppress=True) -> None:
        parts = split_combo(combo)
        if not parts or not all(is_known(p) for p in parts):
            raise ValueError(f"unknown key in '{combo}'")
        trigger = parts[-1]
        with self._lock:
            self._hotkeys.append(Hotkey(frozenset(p for p in parts[:-1]), trigger, on_press, on_release, suppress))

    def add_remap(self, key: str, handler: Callable[[bool, bool], None]) -> None:
        """handler(is_down, is_repeat) runs for every press/release of `key`; the key itself is blocked."""
        name = normalize(key)
        if not is_known(name):
            raise ValueError(f"unknown key '{key}'")
        with self._lock:
            self._remaps[name] = handler

    def add_tap(self, fn: Callable[[str, bool, bool], None]) -> None:
        with self._lock:
            self._taps.append(fn)

    def remove_tap(self, fn) -> None:
        with self._lock:
            if fn in self._taps:
                self._taps.remove(fn)

    def is_pressed(self, name: str) -> bool:
        return all(p in self.pressed for p in split_combo(name))

    def run_job(self, fn: Callable, *args) -> None:
        """Run fn off the hook thread, in order with other jobs."""
        self._jobs.put((fn, args))

    def _worker(self):
        while True:
            fn, args = self._jobs.get()
            try:
                fn(*args)
            except Exception:
                pass

    # ---- core decision (runs inside the OS hook: keep it fast)
    def _event(self, name: str | None, down: bool) -> bool:
        """Returns True if the event must be blocked."""
        if not name:
            return False
        with self._lock:
            repeat = down and name in self.pressed
            if down:
                self.pressed.add(name)
            else:
                self.pressed.discard(name)
            for tap in self._taps:
                try:
                    tap(name, down, repeat)
                except Exception:
                    pass

            handler = self._remaps.get(name)
            if handler:
                self.run_job(handler, down, repeat)
                return True

            if down:
                block = False
                mods = frozenset(m for m in self.pressed if m in MODIFIERS and m != name)
                for hk in self._hotkeys:
                    if hk.trigger == name and hk.mods == mods:
                        if not repeat and not hk.active:
                            hk.active = True
                            if hk.on_press:
                                self.run_job(hk.on_press)
                        block = block or hk.suppress
                if block:
                    self._swallowed.add(name)
                return block

            for hk in self._hotkeys:
                if hk.trigger == name and hk.active:
                    hk.active = False
                    if hk.on_release:
                        self.run_job(hk.on_release)
            if name in self._swallowed:
                self._swallowed.discard(name)
                return True
            return False

    # ---- platform adapters
    def _win_filter(self, msg, data):
        block = False
        try:
            injected = data.flags & 0x12  # LLKHF_INJECTED | LLKHF_LOWER_IL_INJECTED
            if not injected and msg in (0x100, 0x101, 0x104, 0x105):
                vk = data.vkCode
                name = _WIN_VK_NAME.get(vk) or f"vk{vk}"
                block = self._event(name, msg in (0x100, 0x104))
        except Exception:
            block = False
        if block:
            self._listener.suppress_event()
        return False  # we don't use pynput's own callbacks

    def _mac_intercept(self, event_type, event):
        try:
            import Quartz as Q
            if Q.CGEventGetIntegerValueField(event, Q.kCGEventSourceUnixProcessID) == self._own_pid:
                return event  # our own output
            if event_type not in (Q.kCGEventKeyDown, Q.kCGEventKeyUp, Q.kCGEventFlagsChanged):
                return event
            code = Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
            name = _MAC_VK_NAME.get(code) or f"vk{code}"
            if event_type == Q.kCGEventFlagsChanged:
                if name == "caps lock":
                    self._event(name, True)
                    self._event(name, False)
                    return event
                mask = _MAC_FLAG.get(name)
                if mask is None:
                    return event
                down = bool(Q.CGEventGetFlags(event) & mask)
            else:
                down = event_type == Q.kCGEventKeyDown
            return None if self._event(name, down) else event
        except Exception:
            return event

    def _linux(self, key, down, extra):
        if extra and extra[0]:  # injected
            return
        try:
            if isinstance(key, pkb.Key):
                rev = {v: k for k, v in _PYNPUT_ATTR.items()}
                name = rev.get(key.name.replace("_l", "").replace("_r", "").replace("_gr", ""), key.name)
            else:
                key = self._listener.canonical(key) if self._listener else key
                name = (key.char or "").lower() or (f"vk{key.vk}" if key.vk else None)
            self._event(name, down)
        except Exception:
            pass


# ----------------------------------------------------------------------------- sender
class Sender:
    def __init__(self):
        self._kb = pkb.Controller()

    def press(self, combo: str) -> None:
        for p in split_combo(combo):
            self._kb.press(to_pynput(p))

    def release(self, combo: str) -> None:
        for p in reversed(split_combo(combo)):
            try:
                self._kb.release(to_pynput(p))
            except Exception:
                pass

    def send(self, combo: str) -> None:
        self.press(combo)
        self.release(combo)

    def type(self, text: str) -> None:
        for ch in text:
            if ch in "\r\n":
                self.send("enter")
            elif ch == "\t":
                self.send("tab")
            elif IS_MAC:
                self._mac_char(ch)
            else:
                self._kb.type(ch)

    @staticmethod
    def _mac_char(ch: str) -> None:
        import Quartz as Q
        for down in (True, False):
            ev = Q.CGEventCreateKeyboardEvent(None, 0, down)
            Q.CGEventKeyboardSetUnicodeString(ev, len(ch.encode("utf-16-le")) // 2, ch)
            Q.CGEventPost(Q.kCGHIDEventTap, ev)


HUB = InputHub()
SENDER = Sender()
