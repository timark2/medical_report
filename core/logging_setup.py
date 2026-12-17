"""Логирование и сохранение «сырых» ответов модели.

Сырые ответы (JSONL) нужны для двух вещей:

* разбор ошибок распознавания без повторного запуска модели;
* расчёт метрик качества в :mod:`tools.evaluate` — без сохранённых
  ответов измерить точность невозможно, поэтому это включено по умолчанию.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from core.config import AppConfig

LOG_FORMAT = "%(asctime)s %(levelname)-8s %(name)s: %(message)s"
LOGGER_NAME = "medreport"


def setup_logging(config: AppConfig) -> logging.Logger:
    """Настраивает логирование в файл и консоль (идемпотентно)."""
    logger = logging.getLogger(LOGGER_NAME)
    level = getattr(logging, str(config.log_level).upper(), logging.INFO)
    logger.setLevel(level)

    if logger.handlers:
        return logger

    formatter = logging.Formatter(LOG_FORMAT)

    try:
        config.ensure_dirs()
        file_handler = logging.handlers.RotatingFileHandler(
            config.logs_dir / "medreport.log",
            maxBytes=2_000_000,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    except OSError as error:  # pragma: no cover - зависит от ФС
        logging.getLogger(LOGGER_NAME).warning(
            "Файловый лог недоступен: %s", error
        )

    console = logging.StreamHandler()
    console.setFormatter(formatter)
    logger.addHandler(console)
    return logger


class RawAnswerLogger:
    """Построчная запись ответов модели в ``data/logs/raw/run_*.jsonl``."""

    def __init__(self, config: AppConfig, model: str) -> None:
        self.config = config
        self.model = model
        self.path: Optional[Path] = None
        if not config.save_raw_answers:
            return
        try:
            config.ensure_dirs()
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            self.path = config.raw_answers_dir / f"run_{stamp}.jsonl"
        except OSError:  # pragma: no cover - зависит от ФС
            self.path = None

    @property
    def enabled(self) -> bool:
        return self.path is not None

    def log(self, **record: Any) -> None:
        if self.path is None:
            return
        record.setdefault("model", self.model)
        record.setdefault("timestamp", datetime.now().isoformat(timespec="seconds"))
        try:
            with self.path.open("a", encoding="utf-8") as file:
                file.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:  # pragma: no cover - зависит от ФС
            pass


def read_raw_answers(path: Path) -> list:
    """Читает JSONL с ответами модели (для инструментов оценки)."""
    records = []
    with Path(path).open("r", encoding="utf-8") as file:
        for line in file:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return records


def summarize_raw_answers(path: Path) -> Dict[str, Any]:
    """Короткая сводка по файлу сырых ответов."""
    records = read_raw_answers(path)
    errors = [item for item in records if item.get("error")]
    return {
        "records": len(records),
        "errors": len(errors),
        "models": sorted({str(item.get("model")) for item in records if item.get("model")}),
        "path": str(path),
    }
