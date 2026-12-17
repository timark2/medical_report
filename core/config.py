"""Конфигурация приложения MedReport.

Порядок приоритетов (от низкого к высокому):

1. значения по умолчанию из этого модуля;
2. файл ``config.json`` рядом с проектом;
3. переменные окружения ``MEDREPORT_*``.

Пример::

    set MEDREPORT_MODEL=qwen3-vl:8b-instruct
    set MEDREPORT_NUM_CTX=8192
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.json"

ENV_PREFIX = "MEDREPORT_"

_LOG = logging.getLogger("medreport.config")


@dataclass
class AppConfig:
    """Все настраиваемые параметры приложения."""

    # --- Ollama / модель -------------------------------------------------
    # Базовая модель по умолчанию: самая лёгкая и уже совместимая с 8 ГБ VRAM.
    # Рекомендуемые апгрейды (см. README): qwen3-vl:8b-instruct, qwen3.5:9b.
    model: str = "qwen2.5vl:3b"
    ollama_url: str = "http://127.0.0.1:11434"
    # 600 с с запасом: модель на 9B при 8 ГБ VRAM частично выгружается в
    # оперативную память (на RTX 5060 сервер показал 15%/85% CPU/GPU),
    # и один фрагмент может считаться несколько минут.
    request_timeout: int = 600
    max_retries: int = 2
    temperature: float = 0.0
    num_ctx: int = 8192
    num_predict: int = 2048
    # Модель остаётся в памяти между запусками: загрузка 3B занимает ~90 с,
    # а сама страница обрабатывается за 5–6 с, поэтому удержание критично.
    keep_alive: str = "1h"
    # Структурированный вывод: Ollama принимает JSON-схему в поле "format".
    # Если модель её не поддерживает — автоматически используется "format": "json".
    use_json_schema: bool = True
    # Управление режимом рассуждений для «думающих» моделей (qwen3.5 и др.):
    # None — не передавать параметр; False — отключить рассуждения.
    # По умолчанию отключено: для переноса таблицы рассуждения не нужны, а их
    # длина съедает num_predict целиком — модель не успевает вернуть JSON
    # (проверено на qwen3.5:9b: 5860 символов «размышлений» и пустой ответ).
    think: Optional[bool] = False

    # --- Подготовка изображений -----------------------------------------
    # Ограничиваем только ширину: высота не уменьшается, документ режется
    # на горизонтальные фрагменты, поэтому мелкий текст не теряется.
    max_width: int = 1600
    strip_height: int = 1100
    strip_overlap: int = 120
    min_strip_height: int = 350
    # Порог «пустой строки» (яркость 0..255) и минимальная высота пустой полосы.
    blank_threshold: int = 245
    blank_min_run: int = 8
    image_format: str = "PNG"
    jpeg_quality: int = 95
    enhance_images: bool = True
    contrast: float = 1.12
    sharpness: float = 1.15

    # --- Прочее ----------------------------------------------------------
    # Кэш результатов по хешу файла: повторный анализ того же документа
    # выполняется мгновенно, без обращения к модели.
    use_cache: bool = True
    save_raw_answers: bool = True
    log_level: str = "INFO"
    data_dir: str = str(PROJECT_ROOT / "data")

    # ------------------------------------------------------------------
    # Пути
    # ------------------------------------------------------------------

    @property
    def data_path(self) -> Path:
        return Path(self.data_dir)

    @property
    def reports_dir(self) -> Path:
        return self.data_path / "reports"

    @property
    def logs_dir(self) -> Path:
        return self.data_path / "logs"

    @property
    def raw_answers_dir(self) -> Path:
        return self.logs_dir / "raw"

    @property
    def cache_dir(self) -> Path:
        return self.data_path / "cache"

    @property
    def chat_url(self) -> str:
        return self.ollama_url.rstrip("/") + "/api/chat"

    @property
    def tags_url(self) -> str:
        return self.ollama_url.rstrip("/") + "/api/tags"

    def ensure_dirs(self) -> None:
        """Создаёт каталоги данных, если их ещё нет."""
        for path in (self.data_path, self.reports_dir, self.logs_dir):
            try:
                path.mkdir(parents=True, exist_ok=True)
            except OSError as error:  # pragma: no cover - зависит от ФС
                _LOG.warning("Не удалось создать каталог %s: %s", path, error)
        wanted = [self.logs_dir] if not self.save_raw_answers else [self.raw_answers_dir]
        if self.use_cache:
            wanted.append(self.cache_dir)
        for path in wanted:
            try:
                path.mkdir(parents=True, exist_ok=True)
            except OSError as error:  # pragma: no cover
                _LOG.warning("Не удалось создать каталог %s: %s", path, error)

    # ------------------------------------------------------------------
    # Загрузка / сохранение
    # ------------------------------------------------------------------

    @classmethod
    def field_names(cls) -> List[str]:
        return [f.name for f in dataclasses.fields(cls)]

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "AppConfig":
        """Читает config.json (если есть) и накладывает переменные окружения."""
        config_path = Path(path) if path else DEFAULT_CONFIG_PATH
        data: Dict[str, Any] = {}

        if config_path.exists():
            try:
                with config_path.open("r", encoding="utf-8") as file:
                    loaded = json.load(file)
                if isinstance(loaded, dict):
                    data = loaded
                else:
                    _LOG.warning("config.json должен содержать объект JSON")
            except (OSError, json.JSONDecodeError) as error:
                _LOG.warning("Не удалось прочитать %s: %s", config_path, error)

        known = set(cls.field_names())
        unknown = sorted(set(data) - known)
        if unknown:
            _LOG.warning("Неизвестные параметры в config.json: %s",
                         ", ".join(unknown))

        config = cls(**{key: value for key, value in data.items() if key in known})
        config.apply_env()
        return config

    def apply_env(self, environ: Optional[Dict[str, str]] = None) -> "AppConfig":
        """Переопределяет параметры переменными окружения MEDREPORT_*."""
        env = os.environ if environ is None else environ
        types = {f.name: f.type for f in dataclasses.fields(self)}

        for name in self.field_names():
            raw = env.get(ENV_PREFIX + name.upper())
            if raw is None:
                continue
            current = getattr(self, name)
            try:
                if isinstance(current, bool) or current is None and _looks_boolean(raw):
                    value: Any = raw.strip().lower() in {"1", "true", "yes", "on", "да"}
                elif isinstance(current, int):
                    value = int(raw)
                elif isinstance(current, float):
                    value = float(raw)
                else:
                    value = raw
            except ValueError:
                _LOG.warning("Некорректное значение %s=%r, оставлено %r",
                             name, raw, current)
                continue
            setattr(self, name, value)
        return self

    def save(self, path: Optional[Path] = None) -> Path:
        """Сохраняет текущую конфигурацию в config.json."""
        config_path = Path(path) if path else DEFAULT_CONFIG_PATH
        with config_path.open("w", encoding="utf-8") as file:
            json.dump(self.to_dict(), file, ensure_ascii=False, indent=2)
        return config_path

    def to_dict(self) -> Dict[str, Any]:
        return dataclasses.asdict(self)

    # ------------------------------------------------------------------
    # Представление
    # ------------------------------------------------------------------

    def describe(self) -> str:
        return (
            f"модель={self.model}, url={self.ollama_url}, "
            f"num_ctx={self.num_ctx}, num_predict={self.num_predict}, "
            f"strip={self.strip_height}px, ширина<={self.max_width}px"
        )

    def warnings(self) -> List[str]:
        """Проверки «здравого смысла» для текущих параметров."""
        problems: List[str] = []
        if self.num_predict < 512:
            problems.append(
                "num_predict слишком мал: плотная таблица может обрезаться"
            )
        if self.num_ctx < 4096:
            problems.append(
                "num_ctx слишком мал для изображения и промпта"
            )
        if self.strip_overlap >= self.strip_height:
            problems.append(
                "strip_overlap должен быть меньше strip_height"
            )
        if self.min_strip_height < 50:
            problems.append(
                "min_strip_height слишком мал: возможны фрагменты-обрезки"
            )
        return problems


def load_config(path: Optional[Path] = None) -> AppConfig:
    """Удобная обёртка над :meth:`AppConfig.load`."""
    return AppConfig.load(path)


def _looks_boolean(value: str) -> bool:
    """True, если строка похожа на логическое значение.

    Нужно для необязательных полей (``think: Optional[bool]``): без этого
    ``MEDREPORT_THINK=false`` превратилось бы в непустую строку, то есть
    в «истину».
    """
    return str(value).strip().lower() in {
        "1", "0", "true", "false", "yes", "no", "on", "off", "да", "нет",
    }
