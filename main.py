"""Точка входа MedReport.

Запуск::

    python main.py
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication, QMessageBox

# Позволяем запускать приложение как из корня проекта, так и из любого места.
PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import load_config  # noqa: E402
from core.logging_setup import setup_logging  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402

_LOG = logging.getLogger("medreport.main")


def _install_excepthook(app: QApplication) -> None:
    """Показывает и логирует необработанные исключения вместо тихого падения."""

    def handle(exc_type, exc_value, exc_traceback):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_traceback)
            return
        _LOG.critical(
            "Необработанное исключение",
            exc_info=(exc_type, exc_value, exc_traceback),
        )
        QMessageBox.critical(
            None,
            "Непредвиденная ошибка",
            f"{exc_type.__name__}: {exc_value}\n\n"
            "Подробности записаны в data/logs/medreport.log",
        )

    sys.excepthook = handle


def main() -> int:
    config = load_config()
    setup_logging(config)
    _LOG.info("Запуск MedReport, %s", config.describe())

    app = QApplication(sys.argv)
    app.setApplicationName("MedReport")
    _install_excepthook(app)

    window = MainWindow(config)
    window.show()

    code = app.exec()

    # Страховка: перед выходом из процесса в фоновых потоках не должно
    # остаться работы (иначе Qt завершает процесс аварийно).
    window.shutdown()
    return code


if __name__ == "__main__":
    sys.exit(main())
