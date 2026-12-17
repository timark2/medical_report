"""Кэш результатов распознавания по содержимому изображения.

Повторный анализ того же файла той же моделью с теми же параметрами не
требует обращения к модели: результат берётся с диска. Это ускоряет
повторные прогоны (отладка, серии экспериментов, повторная сборка отчёта)
и не влияет на корректность: ключ включает хеш файла, имя модели, версию
промпта и все параметры подготовки изображения.
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Dict, Optional

from core.config import AppConfig

_LOG = logging.getLogger("medreport.cache")

#: Меняется при изменении формата хранения или логики разбора.
CACHE_VERSION = 1
_CHUNK = 1 << 16


class ResultCache:
    """Файловый кэш результатов по одному документу."""

    def __init__(self, config: AppConfig) -> None:
        self.directory = config.data_path / "cache"
        self.enabled = bool(getattr(config, "use_cache", False))
        self.params = {
            "version": CACHE_VERSION,
            "model": config.model,
            "prompt_version": _prompt_version(),
            "num_ctx": config.num_ctx,
            "num_predict": config.num_predict,
            "temperature": config.temperature,
            "use_json_schema": config.use_json_schema,
            "think": config.think,
            "max_width": config.max_width,
            "strip_height": config.strip_height,
            "blank_threshold": config.blank_threshold,
            "blank_min_run": config.blank_min_run,
            "image_format": config.image_format,
            "jpeg_quality": config.jpeg_quality,
            "enhance_images": config.enhance_images,
            "contrast": config.contrast,
            "sharpness": config.sharpness,
        }
        if self.enabled:
            try:
                self.directory.mkdir(parents=True, exist_ok=True)
            except OSError as error:  # pragma: no cover - зависит от ФС
                _LOG.warning("Кэш недоступен (%s), работаем без него", error)
                self.enabled = False

    # ------------------------------------------------------------------

    def key_for(self, image_path: Path) -> str:
        """Ключ = хеш файла + параметры обработки."""
        digest = hashlib.sha256()
        with Path(image_path).open("rb") as file:
            for chunk in iter(lambda: file.read(_CHUNK), b""):
                digest.update(chunk)
        payload = json.dumps(
            {"file": digest.hexdigest(), "params": self.params},
            sort_keys=True,
            ensure_ascii=False,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def get(self, image_path: Path) -> Optional[Dict[str, Any]]:
        """Возвращает сохранённый документ или None."""
        if not self.enabled:
            return None
        try:
            key = self.key_for(image_path)
        except OSError:
            return None

        path = self.directory / f"{key}.json"
        if not path.exists():
            return None
        try:
            with path.open("r", encoding="utf-8") as file:
                data = json.load(file)
        except (OSError, json.JSONDecodeError) as error:
            _LOG.warning("Повреждённый кэш %s: %s", path.name, error)
            return None

        if data.get("version") != CACHE_VERSION:
            return None
        document = data.get("document")
        return document if isinstance(document, dict) else None

    def put(self, image_path: Path, document: Dict[str, Any]) -> None:
        """Сохраняет результат обработки документа."""
        if not self.enabled:
            return
        try:
            key = self.key_for(image_path)
            path = self.directory / f"{key}.json"
            with path.open("w", encoding="utf-8") as file:
                json.dump(
                    {
                        "version": CACHE_VERSION,
                        "model": self.params["model"],
                        "source": str(image_path),
                        "document": document,
                    },
                    file,
                    ensure_ascii=False,
                )
        except (OSError, TypeError) as error:  # pragma: no cover
            _LOG.warning("Не удалось сохранить кэш: %s", error)

    def clear(self) -> int:
        """Удаляет все записи кэша, возвращает их количество."""
        if not self.directory.exists():
            return 0
        removed = 0
        for path in self.directory.glob("*.json"):
            try:
                path.unlink()
                removed += 1
            except OSError:  # pragma: no cover
                continue
        return removed


def _prompt_version() -> str:
    # Импорт внутри функции: core.vision импортирует core.cache.
    from core.vision import PROMPT_VERSION

    return PROMPT_VERSION
