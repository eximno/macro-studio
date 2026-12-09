# Macro Studio

A desktop macro app with a GUI: remap keys, bind macros to hotkeys, loop them, record them, and tune every delay.

## Start it

- From source: `.\run.cmd`
- Standalone app: see **Packaging** below. The zips need no Python installed.

## Packaging (standalone apps)

```
.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.venv\Scripts\python.exe build.py
```

This makes `dist\MacroStudio-Windows-x64.zip` with `Macro Studio.exe` inside, plus a "READ ME FIRST" for the person you send it to.

**macOS builds have to be made on a Mac.** PyInstaller can't cross-compile. The GitHub Actions workflow in `.github/workflows/build.yml` does it on GitHub's Mac machines: push the repo to GitHub, then open **Actions → Build apps → Run workflow**. Download the zips from the finished run:

- `MacroStudio-macOS-AppleSilicon.zip`: M1/M2/M3/M4 Macs
- `MacroStudio-macOS-Intel.zip`: older Intel Macs
- `MacroStudio-Windows-x64.zip`

Pushing a tag such as `v1.0.0` also attaches them to a GitHub Release. The Mac app isn't signed by a paid Apple developer account, so the first launch needs "Open Anyway" in System Settings. The READ ME FIRST in the Mac zip walks through that and the two permissions it needs.

If a game ignores the macros on Windows, right-click the app and choose **Run as administrator**. Games that run as administrator ignore input from normal apps.

Profiles are saved per user: `%APPDATA%\Macro Studio` on Windows, `~/Library/Application Support/Macro Studio` on macOS.

## What it does

**Macros** tab
- Build a macro from actions: press key, key combo, type text, hold/release key, mouse click (at a position or wherever the mouse is), move mouse (jump or glide), scroll, wait, wait for a key, run another macro.
- **Repeat blocks** loop part of a macro N times or forever, and can be nested. Select actions and use *Wrap in repeat*.
- **Trigger**: any key or combo, or a mouse side/middle button. Modes:
  - *Run once*: one run per press
  - *Repeat N times*: with an optional pause between runs
  - *Toggle loop*: press to start, press again to stop
  - *Loop while held*: runs only while you hold the key
- **Timing**: delay after every action, random "humanize" extra time, playback speed (×2 = twice as fast), and *Scale every delay* to speed up or slow down a whole macro at once.
- Quick wait tools: insert a wait, or set the selected waits (or all of them) to a value in one click. The Wait dialog has preset buttons (10 ms to 5 s).
- **Record**: records your keys and clicks with their real timing, including how long each key or click was held.
- **Test run** (F5) with a countdown so you can switch to the target window first.
- Import/export single macros as `.json`. Ctrl+Z undoes changes.

**Key remaps** tab: make a key send another key, a combo, typed text, a mouse button, or a macro, or disable it.

**Settings** tab: the safety hotkeys and recording options.

## Safety hotkeys (defaults)

| Key | Does |
| --- | --- |
| `F8` | Stop every running macro |
| `Ctrl+Alt+P` | Pause / resume all hotkeys and remaps |
| `F9` | Stop recording |

Any keys or mouse buttons a macro was holding are released when it stops.

## Files

- `macrostudio/engine.py`: actions and macro playback
- `macrostudio/keys.py`: cross-platform keyboard hook, hotkey matching and key sending (pynput)
- `macrostudio/bindings.py`: turns the profile into hotkeys and remaps
- `macrostudio/recorder.py`: input recording
- `macrostudio/gui.py`, `dialogs.py`, `theme.py`: the interface
- `build.py`, `macro_studio.spec`, `assets/`, `tools/make_icon.py`: packaging
