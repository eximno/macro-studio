# PyInstaller spec: builds a standalone app for the OS it runs on.
#   Windows -> dist/Macro Studio/Macro Studio.exe
#   macOS   -> dist/Macro Studio.app
# Use build.py rather than calling this directly; it also makes the zip.
import sys

APP = "Macro Studio"
VERSION = "1.0.0"
ICON = "assets/icon.png"  # PyInstaller converts it to .ico / .icns (needs Pillow)

a = Analysis(
    ["main.py"],
    datas=[("assets/icon.png", "assets")],
    hiddenimports=[],
    excludes=["keyboard", "numpy", "PIL"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP,
    console=False,          # no terminal window
    icon=ICON,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(exe, a.binaries, a.datas, name=APP)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name=f"{APP}.app",
        icon=ICON,
        bundle_identifier="com.macrostudio.app",
        version=VERSION,
        info_plist={
            "CFBundleName": APP,
            "CFBundleDisplayName": APP,
            "CFBundleShortVersionString": VERSION,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "11.0",
            "NSAppleEventsUsageDescription": "Macro Studio sends key presses and mouse clicks for your macros.",
            "NSInputMonitoringUsageDescription": "Macro Studio listens for your hotkeys.",
            "NSAccessibilityUsageDescription": "Macro Studio needs this to press keys and click for your macros.",
        },
    )
