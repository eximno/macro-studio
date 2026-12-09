"""Macro Studio — key remapping, hotkey macros, loops and recording, with a GUI."""
import ctypes
import sys


def _dpi_aware() -> None:
    """Make window pixels match real screen pixels, so recorded mouse positions replay exactly."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def main() -> None:
    _dpi_aware()
    from macrostudio.gui import App

    App().mainloop()


if __name__ == "__main__":
    main()
