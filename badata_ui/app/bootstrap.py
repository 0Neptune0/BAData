import sys
from PySide6.QtWidgets import QApplication, QMessageBox
from badata.core.app_settings import AppSettings
from badata.core.storage_paths import packaged_state_directory, prepare_packaged_state
from badata.i18n.i18n import set_language
from badata_ui.app.main_window import MainWindow
from badata_ui.app.smoke import _smoke_test


def main(default_data_dir):
    app = QApplication(sys.argv)
    app.setStyle("Fusion")

    data_dir = str(default_data_dir)
    if len(sys.argv) == 3 and sys.argv[1] == '--smoke-report':
        try:
            return _smoke_test(app, data_dir, sys.argv[2])
        except (OSError, ValueError, ImportError, RuntimeError) as error:
            print(f'BAData smoke test failed: {error}', file=sys.stderr)
            return 1
    if len(sys.argv) > 1:
        data_dir = sys.argv[1]

    state_dir = None
    if '__compiled__' in globals() or getattr(sys, 'frozen', False):
        state_dir = packaged_state_directory()
        try:
            prepare_packaged_state(state_dir)
        except OSError as error:
            QMessageBox.critical(None, 'BAData', f'{state_dir}\n{error}')
            return 1
    settings = AppSettings(state_dir if state_dir is not None else data_dir)
    set_language(settings.get("language", "zh"))

    win = MainWindow(data_dir, settings, state_dir=state_dir)
    win.show()
    return app.exec()
