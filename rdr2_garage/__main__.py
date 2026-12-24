import sys

from .cli import main


def run():
    if len(sys.argv) == 1:
        # Double-clicked / no arguments: open the window. Hide the console
        # the one-file exe owns, so it gets out of the way.
        if getattr(sys, 'frozen', False) and sys.platform == 'win32':
            try:
                import ctypes
                ctypes.windll.user32.ShowWindow(ctypes.windll.kernel32.GetConsoleWindow(), 0)
            except Exception:
                pass
        from .gui import run as gui_run
        gui_run()
    else:
        sys.exit(main(sys.argv[1:]))


if __name__ == '__main__':
    run()
