"""Главное окно MedReport.

Ключевые отличия от первой версии:

* корректный жизненный цикл рабочего потока — окно можно закрыть во время
  анализа без падения процесса (``closeEvent`` + отмена + ожидание);
* кнопка «Остановить» и индикатор прогресса по фрагментам;
* выбор модели из списка, установленного в Ollama;
* сохранение отчёта в TXT / Markdown / JSON.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.analysis import enrich
from core.config import AppConfig, load_config
from core.logging_setup import setup_logging
from core.parser import MedicalParser
from core.report import ReportBuilder
from core.vision import (
    AnalysisCancelled,
    ModelNotFound,
    OllamaUnavailable,
    VisionAnalyzer,
    check_ollama,
)

_LOG = logging.getLogger("medreport.ui")

IMAGE_FILTER = "Изображения (*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff)"


class AnalysisWorker(QThread):
    """Выполняет весь конвейер в отдельном потоке.

    Внимание: сигналы намеренно названы ``resultReady``/``failed``, а не
    ``finished`` — у ``QThread`` уже есть сигнал ``finished``, и его
    перекрытие в подклассе является классической ловушкой.
    """

    resultReady = Signal(object)
    failed = Signal(str)
    cancelled = Signal()
    progressChanged = Signal(int, str)

    def __init__(self, image_paths: List[str], config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.image_paths = list(image_paths)
        self.config = config
        self._cancel_requested = False

    def cancel(self) -> None:
        self._cancel_requested = True

    def is_cancelled(self) -> bool:
        return self._cancel_requested

    def run(self) -> None:  # noqa: D401 - метод Qt
        try:
            analyzer = VisionAnalyzer(
                config=self.config,
                logger=_LOG,
                cancel_cb=self.is_cancelled,
            )
            raw_result = analyzer.analyze_documents(
                self.image_paths,
                progress_cb=lambda percent, message: self.progressChanged.emit(
                    percent, message
                ),
            )
            report = MedicalParser().parse(raw_result)
            report = enrich(report)
            report = ReportBuilder().build(report)
            self.resultReady.emit(report)
        except AnalysisCancelled:
            self.cancelled.emit()
        except (OllamaUnavailable, ModelNotFound) as error:
            self.failed.emit(str(error))
        except Exception as error:  # noqa: BLE001 - показываем пользователю
            _LOG.exception("Ошибка анализа")
            self.failed.emit(f"{type(error).__name__}: {error}")


class ModelListWorker(QThread):
    """Загружает список моделей Ollama, не блокируя интерфейс."""

    modelsReady = Signal(object, str)

    def __init__(self, config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.config = config

    def run(self) -> None:
        try:
            _, models, message = check_ollama(self.config)
            self.modelsReady.emit(models, message)
        except Exception as error:  # noqa: BLE001
            self.modelsReady.emit([], f"{type(error).__name__}: {error}")


class MainWindow(QMainWindow):

    def __init__(self, config: Optional[AppConfig] = None) -> None:
        super().__init__()

        self.config = config or load_config()
        setup_logging(self.config)
        self.config.ensure_dirs()

        self.image_paths: List[str] = []
        self.worker: Optional[AnalysisWorker] = None
        self.model_worker: Optional[ModelListWorker] = None
        self.last_report = None
        self._closing = False

        self.setWindowTitle("MedReport")
        self.resize(1250, 840)

        self.setup_ui()
        self.apply_styles()
        self.refresh_models()

    # =================================================================
    # Интерфейс
    # =================================================================

    def setup_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)

        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(25, 20, 25, 20)
        main_layout.setSpacing(14)

        title = QLabel("MedReport")
        title.setObjectName("title")

        subtitle = QLabel(
            "Автоматизированное формирование структурированных отчётов "
            "по фотографиям медицинских документов"
        )
        subtitle.setObjectName("subtitle")

        main_layout.addWidget(title)
        main_layout.addWidget(subtitle)
        main_layout.addLayout(self._build_model_bar())

        content = QHBoxLayout()
        content.setSpacing(18)
        content.addWidget(self._build_left_panel(), 1)
        content.addWidget(self._build_right_panel(), 2)
        main_layout.addLayout(content)

        footer = QLabel(
            "Локальная обработка • данные не отправляются во внешние "
            "облачные сервисы • отчёт не является медицинским заключением"
        )
        footer.setObjectName("footer")
        main_layout.addWidget(footer)

    def _build_model_bar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        bar.setSpacing(8)

        label = QLabel("Модель:")
        label.setObjectName("smallTitle")

        self.model_combo = QComboBox()
        self.model_combo.setMinimumWidth(260)
        self.model_combo.addItem(self.config.model)
        self.model_combo.currentTextChanged.connect(self.on_model_changed)

        self.refresh_button = QPushButton("Обновить список")
        self.refresh_button.clicked.connect(self.refresh_models)

        self.environment_label = QLabel(f"Ollama: {self.config.ollama_url}")
        self.environment_label.setObjectName("muted")

        bar.addWidget(label)
        bar.addWidget(self.model_combo)
        bar.addWidget(self.refresh_button)
        bar.addWidget(self.environment_label)
        bar.addStretch(1)
        return bar

    def _build_left_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panel")

        layout = QVBoxLayout(panel)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        left_title = QLabel("Медицинские документы")
        left_title.setObjectName("sectionTitle")
        layout.addWidget(left_title)

        description = QLabel(
            "Добавьте фотографии или сканы анализов. Порядок документов "
            "влияет на расчёт динамики показателей."
        )
        description.setWordWrap(True)
        description.setObjectName("muted")
        layout.addWidget(description)

        self.documents_list = QListWidget()
        self.documents_list.setObjectName("documentsList")
        self.documents_list.setMinimumHeight(220)
        self.documents_list.currentRowChanged.connect(self.show_selected_document)
        layout.addWidget(self.documents_list)

        buttons_layout = QHBoxLayout()
        buttons_layout.setSpacing(8)

        self.add_button = QPushButton("Добавить документы")
        self.add_button.clicked.connect(self.add_documents)

        self.remove_button = QPushButton("Удалить")
        self.remove_button.clicked.connect(self.remove_document)

        buttons_layout.addWidget(self.add_button)
        buttons_layout.addWidget(self.remove_button)
        layout.addLayout(buttons_layout)

        preview_title = QLabel("Предпросмотр")
        preview_title.setObjectName("smallTitle")
        layout.addWidget(preview_title)

        self.preview = QLabel("Выберите документ")
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumHeight(170)
        self.preview.setObjectName("preview")
        layout.addWidget(self.preview)

        self.analyze_button = QPushButton("Анализировать документы")
        self.analyze_button.setObjectName("analyzeButton")
        self.analyze_button.clicked.connect(self.start_analysis)
        layout.addWidget(self.analyze_button)

        self.stop_button = QPushButton("Остановить анализ")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop_analysis)
        layout.addWidget(self.stop_button)

        return panel

    def _build_right_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panel")

        layout = QVBoxLayout(panel)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        result_title = QLabel("Результат анализа")
        result_title.setObjectName("sectionTitle")
        layout.addWidget(result_title)

        self.status_label = QLabel("Готово к работе")
        self.status_label.setObjectName("status")
        layout.addWidget(self.status_label)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        layout.addWidget(self.progress_bar)

        self.result_text = QTextEdit()
        self.result_text.setReadOnly(True)
        self.result_text.setPlaceholderText(
            "Здесь появится структурированный отчёт по медицинским документам…"
        )
        layout.addWidget(self.result_text)

        self.save_button = QPushButton("Сохранить отчёт")
        self.save_button.setEnabled(False)
        self.save_button.clicked.connect(self.save_report)
        layout.addWidget(self.save_button)

        return panel

    # =================================================================
    # Модели Ollama
    # =================================================================

    def refresh_models(self) -> None:
        if self.model_worker is not None and self.model_worker.isRunning():
            return
        self.refresh_button.setEnabled(False)
        self.environment_label.setText("Проверяем Ollama…")

        self.model_worker = ModelListWorker(self.config, parent=self)
        self.model_worker.modelsReady.connect(self.on_models_ready)
        self.model_worker.finished.connect(self.on_model_worker_finished)
        self.model_worker.finished.connect(self.model_worker.deleteLater)
        self.model_worker.start()

    def on_models_ready(self, models: object, message: str) -> None:
        self.refresh_button.setEnabled(True)
        names = [str(item) for item in (models or [])]

        if names:
            current = self.config.model
            self.model_combo.blockSignals(True)
            self.model_combo.clear()
            self.model_combo.addItems(names)
            index = self.model_combo.findText(current)
            if index < 0:
                self.model_combo.addItem(current)
                index = self.model_combo.count() - 1
            self.model_combo.setCurrentIndex(index)
            self.model_combo.blockSignals(False)

        self.environment_label.setText(message)
        if not names:
            self.status_label.setText(
                "Модели Ollama недоступны — см. сообщение в верхней строке"
            )

    def on_model_changed(self, name: str) -> None:
        if not name or name == self.config.model:
            return
        self.config.model = name
        _LOG.info("Выбрана модель: %s", name)
        try:
            self.config.save()
        except OSError as error:
            _LOG.warning("Не удалось сохранить config.json: %s", error)
        self.environment_label.setText(f"Выбрана модель: {name}")

    # =================================================================
    # Документы
    # =================================================================

    def add_documents(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self, "Выберите медицинские документы", "", IMAGE_FILTER
        )
        if not files:
            return

        skipped = 0
        for file_path in files:
            if file_path in self.image_paths:
                skipped += 1
                continue
            self.image_paths.append(file_path)
            item = QListWidgetItem(Path(file_path).name)
            item.setToolTip(file_path)
            self.documents_list.addItem(item)

        if self.documents_list.count():
            self.documents_list.setCurrentRow(0)

        message = f"Загружено документов: {len(self.image_paths)}"
        if skipped:
            message += f" (пропущено повторов: {skipped})"
        self.status_label.setText(message)

        self.result_text.clear()
        self.last_report = None
        self.progress_bar.setValue(0)
        self.save_button.setEnabled(False)

    def remove_document(self) -> None:
        row = self.documents_list.currentRow()
        if row < 0:
            return

        self.documents_list.takeItem(row)
        del self.image_paths[row]

        if self.image_paths:
            self.documents_list.setCurrentRow(
                min(row, len(self.image_paths) - 1)
            )
        else:
            self.preview.clear()
            self.preview.setText("Выберите документ")

        self.status_label.setText(
            f"Загружено документов: {len(self.image_paths)}"
        )
        self.save_button.setEnabled(False)

    def show_selected_document(self, row: int) -> None:
        if row < 0 or row >= len(self.image_paths):
            return

        pixmap = QPixmap(self.image_paths[row])
        if pixmap.isNull():
            self.preview.setText("Не удалось открыть изображение")
            return

        self.preview.setPixmap(
            pixmap.scaled(
                self.preview.size(),
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation,
            )
        )

    # =================================================================
    # Анализ
    # =================================================================

    def start_analysis(self) -> None:
        if not self.image_paths:
            QMessageBox.warning(
                self,
                "Нет документов",
                "Сначала добавьте медицинские документы.",
            )
            return

        if self.worker is not None and self.worker.isRunning():
            return

        problems = self.config.warnings()
        if problems:
            QMessageBox.warning(
                self,
                "Проверьте параметры",
                "Найдены сомнительные настройки:\n\n• " + "\n• ".join(problems),
            )

        self._set_busy(True)
        self.result_text.clear()
        self.last_report = None
        self.progress_bar.setValue(0)
        self.status_label.setText("Нейросеть анализирует документы…")

        self.worker = AnalysisWorker(self.image_paths, self.config, parent=self)
        self.worker.resultReady.connect(self.analysis_finished)
        self.worker.failed.connect(self.analysis_error)
        self.worker.cancelled.connect(self.analysis_cancelled)
        self.worker.progressChanged.connect(self.on_progress)
        self.worker.finished.connect(self.on_worker_finished)
        self.worker.finished.connect(self.worker.deleteLater)
        self.worker.start()

    def _set_busy(self, busy: bool) -> None:
        self.analyze_button.setEnabled(not busy)
        self.add_button.setEnabled(not busy)
        self.remove_button.setEnabled(not busy)
        self.model_combo.setEnabled(not busy)
        self.refresh_button.setEnabled(not busy)
        self.save_button.setEnabled(False)
        self.stop_button.setEnabled(busy)

    def stop_analysis(self) -> None:
        if self.worker is None or not self.worker.isRunning():
            return
        self.stop_button.setEnabled(False)
        self.status_label.setText(
            "Останавливаем анализ — дождёмся завершения текущего запроса…"
        )
        self.worker.cancel()

    def on_progress(self, percent: int, message: str) -> None:
        self.progress_bar.setValue(int(percent))
        self.status_label.setText(message)

    def analysis_finished(self, report) -> None:
        self.last_report = report
        self.result_text.setPlainText(report.report_text)
        self.progress_bar.setValue(100)

        stats = report.stats or {}
        seconds = stats.get("seconds")
        requests = stats.get("requests")
        summary = "Анализ завершён"
        if seconds is not None:
            summary += f" за {float(seconds):.1f} с"
        if requests is not None:
            summary += f", запросов к модели: {requests}"
        self.status_label.setText(summary)

        self._set_busy(False)
        self.save_button.setEnabled(True)

    def analysis_error(self, message: str) -> None:
        self.status_label.setText("Ошибка анализа")
        self.result_text.setPlainText(
            "ОШИБКА АНАЛИЗА\n"
            "============================\n\n"
            f"{message}\n\n"
            "Проверьте, что Ollama запущена и модель доступна:\n"
            "  ollama list\n"
            f"  ollama pull {self.config.model}"
        )
        QMessageBox.critical(self, "Ошибка анализа", str(message))
        self._set_busy(False)

    def analysis_cancelled(self) -> None:
        self.status_label.setText("Анализ остановлен пользователем")
        self.result_text.setPlainText(
            "Анализ остановлен. Уже обработанные документы не сохранены — "
            "запустите анализ повторно."
        )
        self.progress_bar.setValue(0)
        self._set_busy(False)

    def on_worker_finished(self) -> None:
        """Поток анализа завершился: если окно закрывают — закрываем окно."""
        self.worker = None
        if self._closing:
            QTimer.singleShot(0, self.close)
            return
        self.stop_button.setEnabled(False)

    def on_model_worker_finished(self) -> None:
        """Фоновое получение списка моделей завершилось."""
        self.model_worker = None
        if self._closing:
            QTimer.singleShot(0, self.close)

    def active_threads(self) -> List[QThread]:
        """Живые фоновые потоки (анализ и загрузка списка моделей)."""
        threads: List[QThread] = []
        for thread in (self.worker, self.model_worker):
            if thread is not None and thread.isRunning():
                threads.append(thread)
        return threads

    def shutdown(self, timeout_ms: int = 15000) -> bool:
        """Останавливает фоновые потоки перед выходом из процесса.

        Уничтожение работающего ``QThread`` приводит к аварийному завершению,
        поэтому при выходе дожидаемся потоков.
        """
        for thread in self.active_threads():
            if thread is self.worker:
                thread.cancel()
        finished = True
        for thread in self.active_threads():
            if not thread.wait(timeout_ms):
                finished = False
                _LOG.warning("Поток %s не завершился за %s мс", thread, timeout_ms)
        return finished

    # =================================================================
    # Сохранение
    # =================================================================

    def save_report(self) -> None:
        if self.last_report is None:
            return

        default_dir = self.config.reports_dir
        try:
            default_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            default_dir = Path.cwd()

        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        default_path = str(default_dir / f"medical_report_{stamp}.pdf")

        file_path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Сохранить отчёт",
            default_path,
            "PDF-документ (*.pdf);;Текстовый отчёт (*.txt);;Markdown (*.md);;JSON (*.json)",
        )
        if not file_path:
            return

        builder = ReportBuilder()
        suffix = Path(file_path).suffix.lower()
        if "PDF" in selected_filter or suffix == ".pdf":
            from core.pdf_report import export_pdf
            if suffix != ".pdf":
                file_path = str(Path(file_path).with_suffix(".pdf"))
            try:
                export_pdf(self.last_report, file_path)
            except Exception as error:
                _LOG.exception("Не удалось сформировать PDF")
                QMessageBox.critical(
                    self,
                    "Ошибка",
                    f"Не удалось сформировать PDF-отчёт:\n\n{error}\n\n"
                    "Проверьте, что установлена зависимость reportlab.",
                )
                return
        elif "JSON" in selected_filter or suffix == ".json":
            payload = builder.to_dict(self.last_report)
            content = json.dumps(payload, ensure_ascii=False, indent=2)
            if suffix != ".json":
                file_path = str(Path(file_path).with_suffix(".json"))
        elif "Markdown" in selected_filter or suffix in {".md", ".markdown"}:
            content = builder.to_markdown(self.last_report)
            if suffix not in {".md", ".markdown"}:
                file_path = str(Path(file_path).with_suffix(".md"))
        else:
            content = self.last_report.report_text
            if suffix != ".txt":
                file_path = str(Path(file_path).with_suffix(".txt"))

        if not ("PDF" in selected_filter or suffix == ".pdf"):
            try:
                with open(file_path, "w", encoding="utf-8") as file:
                    file.write(content)
            except OSError as error:
                QMessageBox.critical(
                    self,
                    "Ошибка",
                    f"Не удалось сохранить отчёт:\n\n{error}",
                )
                return

        QMessageBox.information(
            self,
            "Готово",
            f"Отчёт сохранён:\n{file_path}",
        )

    # =================================================================
    # Завершение работы
    # =================================================================

    def closeEvent(self, event) -> None:  # noqa: N802 - метод Qt
        """Не позволяем уничтожить работающий QThread (иначе падение).

        Учитываются оба фоновых потока: анализ документов и загрузка списка
        моделей. Подтверждение спрашиваем только для длительного анализа;
        окно закрывается автоматически, когда потоки остановятся.
        """
        if not self.active_threads():
            event.accept()
            return

        if not self._closing:
            if self.worker is not None and self.worker.isRunning():
                answer = QMessageBox.question(
                    self,
                    "Идёт анализ",
                    "Анализ ещё выполняется. Прервать его и закрыть программу?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if answer != QMessageBox.Yes:
                    event.ignore()
                    return
                self.worker.cancel()

            self._closing = True
            self.status_label.setText(
                "Завершаем работу — окно закроется автоматически…"
            )
            self.setEnabled(False)

        # Потоки ещё живы: закрытие откладываем до их завершения.
        event.ignore()

    # =================================================================
    # Стили
    # =================================================================

    def apply_styles(self) -> None:
        """Современная светлая тема с бирюзовыми акцентами."""
        self.setStyleSheet("""
            QMainWindow, QWidget {
                background: #f4f7fb;
                color: #203548;
                font-family: "Segoe UI";
                font-size: 14px;
            }
            QLabel#title { font-size: 31px; font-weight: 750; color: #172d3d; }
            QLabel#subtitle { font-size: 14px; color: #758796; margin-bottom: 7px; }
            QLabel#sectionTitle { font-size: 18px; font-weight: 700; color: #20394b; }
            QLabel#smallTitle { font-size: 12px; font-weight: 700; color: #718594; }
            QLabel#muted { color: #8293a0; }
            QLabel#status { color: #168c82; font-weight: 700; padding: 4px 0; }
            QLabel#footer { color: #94a1ac; font-size: 11px; padding-top: 5px; }
            QFrame#panel {
                background: #ffffff;
                border: 1px solid #e1eaf0;
                border-radius: 15px;
            }
            QListWidget#documentsList, QLabel#preview {
                background: #f8fbfc;
                border: 1px solid #e1eaf0;
                border-radius: 10px;
                padding: 7px;
                outline: none;
            }
            QListWidget#documentsList::item { padding: 11px; border-radius: 7px; }
            QListWidget#documentsList::item:selected { background: #e4f5f1; color: #11756d; }
            QLabel#preview { color: #9aa8b2; }
            QTextEdit {
                background: #fbfdfe;
                border: 1px solid #e1eaf0;
                border-radius: 10px;
                padding: 14px;
                color: #30495b;
                selection-background-color: #c9ece5;
                font-family: "Cascadia Code", Consolas, monospace;
                font-size: 12px;
            }
            QComboBox {
                background: #ffffff;
                border: 1px solid #dce6ec;
                border-radius: 9px;
                padding: 9px 12px;
                color: #30495b;
                min-height: 18px;
            }
            QComboBox:hover { border-color: #9ccfc7; }
            QComboBox:disabled { color: #aab5bd; background: #f4f7f9; }
            QComboBox QAbstractItemView {
                background: #ffffff;
                selection-background-color: #e4f5f1;
                selection-color: #11756d;
                border: 1px solid #dce6ec;
                padding: 4px;
            }
            QProgressBar {
                background: #edf3f5;
                border: none;
                border-radius: 7px;
                height: 15px;
                text-align: center;
                color: #526b7c;
                font-size: 10px;
            }
            QProgressBar::chunk { background: #168c82; border-radius: 7px; }
            QPushButton {
                background: #ffffff;
                border: 1px solid #dce6ec;
                border-radius: 9px;
                padding: 10px 14px;
                color: #526b7c;
                font-weight: 600;
            }
            QPushButton:hover { background: #f0f8f7; border-color: #b7ddd7; color: #11756d; }
            QPushButton:pressed { background: #e4f5f1; }
            QPushButton:disabled { background: #f4f7f9; color: #aab5bd; border-color: #e8eef2; }
            QPushButton#analyzeButton {
                background: #168c82;
                border: none;
                color: #ffffff;
                font-weight: 700;
                padding: 13px;
            }
            QPushButton#analyzeButton:hover { background: #11756d; }
            QPushButton#analyzeButton:pressed { background: #0d625b; }
            QPushButton#analyzeButton:disabled { background: #c4ded9; color: #f7fbfa; }
        """)
