"""GTA V Save Garage launcher.

  GTA5SaveGarage.exe        opens the desktop window
  GTA5SaveGarage.exe list   runs the command line
"""
from __future__ import annotations

import sys

from gta5_garage.cli import main


def run():
    if len(sys.argv) > 1:
        raise SystemExit(main(sys.argv[1:]))
    if getattr(sys, "frozen", False) and sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.ShowWindow(ctypes.windll.kernel32.GetConsoleWindow(), 0)
        except Exception:
            pass
    from gta5_garage.gui import run as gui_run
    gui_run()


if __name__ == "__main__":
    run()
