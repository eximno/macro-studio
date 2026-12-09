"""Profiles and settings, stored as JSON in the project's data folder."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

from .engine import new_action, new_macro


def _user_data_dir() -> Path:
    """Where profiles live: a per-user, always-writable folder (an app bundle may be read-only)."""
    if os.environ.get("MACROSTUDIO_DATA"):
        return Path(os.environ["MACROSTUDIO_DATA"])
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    path = base / "Macro Studio"
    legacy = Path(__file__).resolve().parent.parent / "data"  # where older versions kept it
    if not path.exists() and (legacy / "profiles").is_dir():
        shutil.copytree(legacy, path)
    return path


DATA_DIR = _user_data_dir()
PROFILE_DIR = DATA_DIR / "profiles"
APP_FILE = DATA_DIR / "app.json"

DEFAULT_SETTINGS = {
    "stop_hotkey": "f8",
    "pause_hotkey": "ctrl+alt+p",
    "record_stop_key": "f9",
    "record_moves": False,
    "record_countdown_s": 3,
    "record_min_delay_ms": 5,
    "test_countdown_s": 2,
    "always_on_top": False,
}


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def safe_name(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', "_", name).strip() or "profile"


def example_profile() -> dict:
    clicker = new_macro("Auto clicker")
    clicker.update(hotkey="f6", mode="toggle", action_delay_ms=0)
    click = new_action("mouse_click")
    click["hold_ms"] = 10
    wait = new_action("delay")
    wait["ms"] = 50
    clicker["actions"] = [click, wait]

    spam = new_macro("Spam E while held")
    spam.update(hotkey="f7", mode="hold", action_delay_ms=0)
    tap = new_action("key_tap")
    tap["key"] = "e"
    wait2 = new_action("delay")
    wait2["ms"] = 80
    spam["actions"] = [tap, wait2]

    hello = new_macro("Type a greeting 3×")
    hello.update(hotkey="", action_delay_ms=30)
    loop = new_action("loop_start")
    loop["count"] = 3
    text = new_action("type_text")
    text["text"] = "Hello from Macro Studio!"
    enter = new_action("key_tap")
    enter["key"] = "enter"
    hello["actions"] = [loop, text, enter, new_action("loop_end")]

    caps = {"source": "caps lock", "type": "disable", "target": "", "enabled": False}
    return {"macros": [clicker, spam, hello], "remaps": [caps]}


def list_profiles() -> list[str]:
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    return sorted(p.stem for p in PROFILE_DIR.glob("*.json"))


def load_profile(name: str) -> dict:
    path = PROFILE_DIR / f"{safe_name(name)}.json"
    if not path.exists():
        data = example_profile() if not list_profiles() else {"macros": [], "remaps": []}
        save_profile(name, data)
        return data
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("macros", [])
    data.setdefault("remaps", [])
    for m in data["macros"]:
        base = new_macro(m.get("name", "Macro"))
        base.update(m)
        m.update(base)
    return data


def save_profile(name: str, data: dict) -> None:
    _write_json(PROFILE_DIR / f"{safe_name(name)}.json", data)


def delete_profile(name: str) -> None:
    path = PROFILE_DIR / f"{safe_name(name)}.json"
    if path.exists():
        path.unlink()


def rename_profile(old: str, new: str) -> None:
    src = PROFILE_DIR / f"{safe_name(old)}.json"
    dst = PROFILE_DIR / f"{safe_name(new)}.json"
    if src.exists():
        os.replace(src, dst)


def load_app() -> dict:
    state = {"profile": "Default", "settings": dict(DEFAULT_SETTINGS), "geometry": ""}
    if APP_FILE.exists():
        try:
            saved = json.loads(APP_FILE.read_text(encoding="utf-8"))
            state.update({k: v for k, v in saved.items() if k != "settings"})
            state["settings"].update(saved.get("settings", {}))
        except (ValueError, OSError):
            pass
    return state


def save_app(state: dict) -> None:
    _write_json(APP_FILE, state)


def export_macro(path: str, macro: dict) -> None:
    _write_json(Path(path), {"macro_studio_macro": 1, "macro": macro})


def import_macro(path: str) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    macro = data.get("macro", data)
    if not isinstance(macro, dict) or "actions" not in macro:
        raise ValueError("That file doesn't contain a Macro Studio macro.")
    base = new_macro(macro.get("name", "Imported macro"))
    base.update(macro)
    return base


def resource_path(rel: str) -> Path:
    """Files shipped with the app (works from source and from a PyInstaller build)."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / rel


def open_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(path)
    else:
        import subprocess
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
