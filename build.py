"""Build a standalone, zipped Macro Studio for the current OS.

    python build.py

Output: dist/MacroStudio-<os>-<arch>.zip  (nothing else needs to be installed to run it)
A macOS build must be made on a Mac (or by the GitHub Actions workflow in .github/workflows).
"""
import platform
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
APP = "Macro Studio"

MAC_README = """Macro Studio for macOS
======================

1. Drag "Macro Studio.app" into your Applications folder.

2. First launch: macOS blocks apps that aren't from the App Store or a paid Apple
   developer account. To open it anyway:
     - Double-click the app, then click "Done" on the warning.
     - Open System Settings -> Privacy & Security, scroll down and click "Open Anyway"
       next to the Macro Studio message. Confirm with your password.
   If macOS instead says the app "is damaged", open Terminal and run:
       xattr -cr "/Applications/Macro Studio.app"
   then open it again.

3. Give it permission to use the keyboard and mouse
   (System Settings -> Privacy & Security):
     - Accessibility       -> turn on Macro Studio
     - Input Monitoring    -> turn on Macro Studio
   Then quit Macro Studio (Cmd+Q) and open it again.

Safety keys: F8 stops all macros, Ctrl+Alt+P pauses every hotkey and remap.
On many Macs the F-keys need the fn key held (fn+F8), or change it in the app's Settings tab.
"""

WIN_README = """Macro Studio for Windows
========================

1. Extract this whole zip somewhere (e.g. Documents). Keep the files together.
2. Double-click "Macro Studio.exe" inside the "Macro Studio" folder.
   If Windows SmartScreen warns you, click "More info" -> "Run anyway"
   (it shows this for any app that isn't from a paid publisher).
3. If a game ignores the macros, right-click Macro Studio.exe -> "Run as administrator".

Safety keys: F8 stops all macros, Ctrl+Alt+P pauses every hotkey and remap.
"""


def run(*cmd):
    print(">", " ".join(map(str, cmd)))
    subprocess.check_call(cmd, cwd=ROOT)


def main():
    if not (ROOT / "assets" / "icon.png").exists():
        run(sys.executable, "tools/make_icon.py")
    shutil.rmtree(ROOT / "build", ignore_errors=True)
    shutil.rmtree(DIST, ignore_errors=True)
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "macro_studio.spec")

    arch = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(
        platform.machine().lower(), platform.machine().lower())
    if sys.platform == "darwin":
        name = f"MacroStudio-macOS-{'AppleSilicon' if arch == 'arm64' else 'Intel'}"
        stage = DIST / name
        stage.mkdir()
        # ditto keeps the app bundle's symlinks and permissions intact
        run("ditto", DIST / f"{APP}.app", stage / f"{APP}.app")
        (stage / "READ ME FIRST.txt").write_text(MAC_README)
        out = DIST / f"{name}.zip"
        run("ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", stage, out)
    elif sys.platform == "win32":
        name = f"MacroStudio-Windows-{arch}"
        out = DIST / f"{name}.zip"
        folder = DIST / APP
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("READ ME FIRST.txt", WIN_README)
            for f in folder.rglob("*"):
                z.write(f, Path(APP) / f.relative_to(folder))
    else:
        name = f"MacroStudio-Linux-{arch}"
        out = Path(shutil.make_archive(str(DIST / name), "zip", DIST, APP))
    print(f"\nBuilt {out}  ({out.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
