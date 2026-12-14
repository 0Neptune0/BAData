"""BAData executable. Keep the bundle root anchored at this entry point."""
from pathlib import Path


def main():
    from badata_ui.app.bootstrap import main as run
    return run(Path(__file__).resolve().parent)


if __name__ == '__main__':
    from multiprocessing import freeze_support
    freeze_support()
    raise SystemExit(main())


def __getattr__(name):
    # Older extensions and tests imported UI classes directly from main.
    if name.startswith('__'):
        raise AttributeError(name)
    if name == 'MainWindow':
        from badata_ui.app.main_window import MainWindow
        return MainWindow
    from badata_ui.app import legacy
    return getattr(legacy, name)
