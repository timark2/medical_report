"""Анализ изображений медицинских документов локальной моделью через Ollama.

Что изменилось по сравнению с первой версией:

* документ режется на фрагменты **по пустым полосам**, а не «вслепую» каждые
  1100 px с перекрытием — именно из-за перекрытия появлялись дубликаты строк;
* высота изображения не уменьшается (мелкий текст таблиц не теряется),
  ограничивается только ширина;
* ответ модели ограничен JSON-схемой (structured outputs), а при сбое разбора
  выполняются повторные попытки;
* дополнительно извлекаются тип, название и дата документа;
* есть отмена, прогресс, логирование сырых ответов и понятные ошибки
  (модель не найдена / Ollama недоступна).
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import io
import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import requests
from PIL import Image, ImageEnhance, ImageOps

from core.cache import ResultCache
from core.config import AppConfig
from core.logging_setup import RawAnswerLogger
from core.text import clean_text, normalize_date

_LOG = logging.getLogger("medreport.vision")

PROMPT_VERSION = "2026-05-11.1"

#: Схема ответа модели (Ollama structured outputs).
#: Поля метаданных помечены обязательными: иначе небольшие модели
#: (например, qwen2.5vl:3b) их просто пропускают, и в отчёте остаётся
#: безликое «Медицинский документ» без даты. Пустая строка допускается —
#: модель не обязана выдумывать дату, если её нет на изображении.
RESPONSE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "document_type": {"type": "string"},
        "title": {"type": "string"},
        "date": {"type": "string"},
        "rows": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "value": {"type": "string"},
                    "unit": {"type": "string"},
                    "reference": {"type": "string"},
                },
                "required": ["name", "value", "unit", "reference"],
            },
        },
    },
    "required": ["rows", "document_type", "title", "date"],
}

CancelCallback = Callable[[], bool]
ProgressCallback = Callable[[int, str], None]


class AnalysisCancelled(Exception):
    """Анализ прерван пользователем."""


class OllamaUnavailable(RuntimeError):
    """Ollama не отвечает.

    ``retryable=True`` означает, что сбой, скорее всего, временный
    (например, превышено время ожидания) и фрагмент стоит повторить,
    уменьшив изображение. Соединение с сервером не повторяем: если Ollama
    не запущена, ждать бессмысленно.
    """

    def __init__(self, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class ModelNotFound(RuntimeError):
    """Запрошенной модели нет в Ollama."""


class EmptyModelAnswer(RuntimeError):
    """Модель не вернула ответ.

    Типичный случай для «думающих» моделей: весь лимит ``num_predict`` уходит
    на рассуждения, поле ``content`` остаётся пустым, а ``done_reason`` равно
    ``length``. Повторять такой запрос бессмысленно — нужно отключать
    рассуждения или увеличивать лимит.
    """


# =====================================================================
# Промпт
# =====================================================================

PROMPT_TEMPLATE = """\
Ты переносишь данные с изображения медицинского документа в JSON.

Это фрагмент {strip_number} из {total_strips} документа {document_number} из {total_documents}.

ЗАДАЧА
1. Определи тип и название документа (например: «Общий анализ крови»,
   «Биохимический анализ крови», «Общий анализ мочи», «УЗИ», «Приём врача»).
2. Найди дату документа и приведи её к виду ДД.ММ.ГГГГ.
   Если даты на изображении нет — оставь поле пустой строкой.
3. Перенеси ВСЕ показатели из таблиц: название, значение, единицы измерения,
   референсный интервал.

Поля document_type, title и date обязательны в ответе (пусть и пустые),
их отсутствие считается ошибкой.

ЖЁСТКИЕ ПРАВИЛА
1. Не придумывай данные: переноси только то, что видно на изображении.
2. Плохо читаемое значение оставляй пустым — не восстанавливай по смыслу.
3. Не бери значение из соседней строки и не путай колонки.
4. Не придумывай единицы измерения, названия показателей и референсы.
5. Не добавляй показатели, которых нет на изображении.
6. Не ставь диагнозы, не делай медицинских выводов и не оценивай,
   нормальное значение или нет — этим занимается отдельная программа.
7. Числа переноси так, как они написаны в документе (запятую сохраняй).
8. Если строка таблицы видна частично, перенеси только видимые поля.
9. Если на фрагменте нет ни одного показателя, верни "rows": [].

ФОРМАТ ОТВЕТА (только JSON, без пояснений):
{{
  "document_type": "Общий анализ крови",
  "title": "Общий анализ крови",
  "date": "12.03.2026",
  "rows": [
    {{"name": "Гемоглобин", "value": "118", "unit": "г/л", "reference": "120-160"}}
  ]
}}
"""


def build_prompt(
    document_number: int,
    total_documents: int,
    strip_number: int,
    total_strips: int,
) -> str:
    return PROMPT_TEMPLATE.format(
        document_number=document_number,
        total_documents=total_documents,
        strip_number=strip_number,
        total_strips=total_strips,
    )


# =====================================================================
# Проверка окружения
# =====================================================================

def list_models(config: AppConfig, timeout: int = 7) -> List[str]:
    """Список моделей, установленных в Ollama."""
    response = requests.get(config.tags_url, timeout=timeout)
    response.raise_for_status()
    data = response.json()
    models = []
    for item in data.get("models", []) or []:
        name = item.get("name") or item.get("model")
        if name:
            models.append(str(name))
    return models


def check_ollama(config: AppConfig) -> Tuple[bool, List[str], str]:
    """Проверяет доступность Ollama и наличие выбранной модели.

    Возвращает ``(ok, models, message)``.
    """
    try:
        models = list_models(config)
    except requests.exceptions.RequestException as error:
        return False, [], (
            f"Ollama недоступна по адресу {config.ollama_url} ({error}). "
            "Запустите Ollama или измените адрес в config.json."
        )
    except ValueError as error:
        return False, [], f"Ollama вернула некорректный ответ: {error}"

    if not models:
        return False, [], (
            "В Ollama не установлено ни одной модели. "
            f"Выполните: ollama pull {config.model}"
        )

    if config.model not in models:
        available = ", ".join(models[:8]) or "—"
        return False, models, (
            f"Модель «{config.model}» не найдена в Ollama. "
            f"Установленные модели: {available}. "
            f"Выполните: ollama pull {config.model}"
        )

    return True, models, f"Готово: модель «{config.model}» доступна."


# =====================================================================
# Основной класс
# =====================================================================

class VisionAnalyzer:
    """Извлекает показатели из изображений и возвращает «сырой» словарь."""

    def __init__(
        self,
        config: Optional[AppConfig] = None,
        model: Optional[str] = None,
        logger: Optional[logging.Logger] = None,
        cancel_cb: Optional[CancelCallback] = None,
    ) -> None:
        self.config = dataclasses.replace(config, model=model) if (
            config is not None and model
        ) else (config or AppConfig.load())
        self.log = logger or _LOG
        self.cancel_cb = cancel_cb
        self.raw_logger = RawAnswerLogger(self.config, self.config.model)
        self.cache = ResultCache(self.config)
        # Статистика создаётся сразу, чтобы методы обработки фрагментов
        # работали и при прямом вызове (и в тестах).
        self._stats: Dict[str, Any] = self._new_stats()

    def _new_stats(self) -> Dict[str, Any]:
        """Пустая структура статистики запуска."""
        return {
            "model": self.config.model,
            "model_options": {
                "num_ctx": self.config.num_ctx,
                "num_predict": self.config.num_predict,
                "temperature": self.config.temperature,
                "request_timeout": self.config.request_timeout,
            },
            "prompt_version": PROMPT_VERSION,
            "requests": 0,
            "strips": 0,
            "cache_hits": 0,
            "fallback_cuts": 0,
            "errors": [],
            "tokens": 0,
            "eval_seconds": 0.0,
            "prompt_tokens": 0,
            "prompt_eval_seconds": 0.0,
            "load_seconds": 0.0,
            "seconds": 0.0,
            "documents": 0,
        }

    # ------------------------------------------------------------------
    # Публичный интерфейс
    # ------------------------------------------------------------------

    def analyze_documents(
        self,
        image_paths: Sequence[str],
        cancel_cb: Optional[CancelCallback] = None,
        progress_cb: Optional[ProgressCallback] = None,
    ) -> Dict[str, Any]:
        if not image_paths:
            raise ValueError("Не загружены медицинские документы.")

        if cancel_cb is not None:
            self.cancel_cb = cancel_cb

        self._stats = self._new_stats()
        self._stats["documents"] = len(image_paths)
        self._stats["started_at"] = datetime.now().isoformat(timespec="seconds")

        started = time.perf_counter()
        documents: List[Dict[str, Any]] = []

        for index, image_path in enumerate(image_paths, start=1):
            self._check_cancel()
            path = Path(image_path)

            # Повторный анализ того же файла не требует модели.
            cached = self.cache.get(path) if self.cache.enabled else None
            if cached is not None:
                self._stats["cache_hits"] += 1
                self.log.info(
                    "Документ %s/%s (%s): результат взят из кэша",
                    index, len(image_paths), path.name,
                )
                if progress_cb is not None:
                    progress_cb(*self._progress(
                        index, len(image_paths), 1, 1, path
                    ))
                documents.append(cached)
                continue

            document = self._analyze_one_document(
                image_path=image_path,
                document_number=index,
                total_documents=len(image_paths),
                progress_cb=progress_cb,
            )
            self.cache.put(path, document)
            documents.append(document)

        self._stats["seconds"] = round(time.perf_counter() - started, 1)
        self._stats["finished_at"] = datetime.now().isoformat(timespec="seconds")

        return {
            "documents": documents,
            "summary": "",
            "deviations": [],
            "stats": self._stats,
        }

    # ------------------------------------------------------------------
    # Один документ
    # ------------------------------------------------------------------

    def _analyze_one_document(
        self,
        image_path: str,
        document_number: int,
        total_documents: int,
        progress_cb: Optional[ProgressCallback] = None,
    ) -> Dict[str, Any]:
        path = Path(image_path)
        image, image_info = self._prepare_image(path)
        strips = self._split_into_strips(image)

        self._stats["strips"] += len(strips)
        self.log.info(
            "Документ %s/%s: %s×%s → фрагментов: %s",
            document_number,
            total_documents,
            image.width,
            image.height,
            len(strips),
        )

        document_type = ""
        title = ""
        date = ""
        rows: List[Dict[str, str]] = []

        for strip_number, strip in enumerate(strips, start=1):
            self._check_cancel()
            if progress_cb is not None:
                progress_cb(*self._progress(
                    document_number, total_documents, strip_number, len(strips), path
                ))

            result, strip_rows = self._analyze_strip(
                strip=strip,
                document_number=document_number,
                total_documents=total_documents,
                strip_number=strip_number,
                total_strips=len(strips),
                source_name=path.name,
            )

            if not document_type:
                document_type = str(result.get("document_type") or "").strip()
            if not title:
                title = str(result.get("title") or "").strip()
            if not date:
                date = normalize_date(result.get("date"))

            rows.extend(strip_rows)

        if progress_cb is not None:
            progress_cb(*self._progress(
                document_number, total_documents, len(strips), len(strips), path
            ))

        return {
            "document_type": document_type or "Медицинский документ",
            "title": title or document_type or "Медицинский документ",
            "date": date,
            "source_path": str(path),
            "values": rows,
            "image": image_info,
        }

    # ------------------------------------------------------------------
    # Подготовка изображения
    # ------------------------------------------------------------------

    def _prepare_image(self, path: Path) -> Tuple[Image.Image, Dict[str, Any]]:
        if not path.exists():
            raise FileNotFoundError(f"Файл не найден: {path}")

        with Image.open(path) as raw:
            raw.load()
            # Фото с телефона часто повёрнуты: учитываем EXIF.
            image = ImageOps.exif_transpose(raw) or raw
            image = image.copy()
            if image.mode != "RGB":
                image = image.convert("RGB")

        return self._prepare_for_model(image)

    def _prepare_for_model(
        self, image: Image.Image
    ) -> Tuple[Image.Image, Dict[str, Any]]:
        """Масштабирование и улучшение изображения перед отправкой в модель."""
        original_size = image.size
        scale = 1.0

        # Высоту НЕ уменьшаем: документ режется на фрагменты, поэтому
        # разрешение по вертикали сохраняется и мелкий текст не теряется.
        if image.width > self.config.max_width:
            scale = self.config.max_width / float(image.width)
            new_size = (
                max(1, int(image.width * scale)),
                max(1, int(image.height * scale)),
            )
            image = image.resize(new_size, Image.Resampling.LANCZOS)

        if self.config.enhance_images:
            image = ImageEnhance.Contrast(image).enhance(self.config.contrast)
            image = ImageEnhance.Sharpness(image).enhance(self.config.sharpness)

        info = {
            "original_size": list(original_size),
            "processed_size": list(image.size),
            "scale": round(scale, 3),
        }
        return image, info

    # ------------------------------------------------------------------
    # Нарезка на фрагменты
    # ------------------------------------------------------------------

    def _split_into_strips(self, image: Image.Image) -> List[Image.Image]:
        width, height = image.size
        target = max(200, int(self.config.strip_height))

        if height <= target:
            return [image]

        blanks = self._blank_bands(image.convert("L"))
        cuts = self._cut_points(height, blanks)

        strips: List[Image.Image] = []
        for index in range(len(cuts) - 1):
            top, bottom = cuts[index], cuts[index + 1]
            if bottom - top < 3:
                continue
            strips.append(image.crop((0, top, width, bottom)))
        return strips or [image]

    def _blank_bands(self, gray: Image.Image) -> List[Tuple[int, int]]:
        """Ищет горизонтальные полосы из «пустых» строк (start, end)."""
        width, height = gray.size
        if height < 2:
            return []

        # Сжатие по ширине до 1 px даёт среднюю яркость каждой строки.
        rows = gray.resize((1, height), Image.Resampling.BILINEAR)
        getter = getattr(rows, "get_flattened_data", None) or rows.getdata
        values = list(getter())

        threshold = self.config.blank_threshold
        min_run = max(1, int(self.config.blank_min_run))

        bands: List[Tuple[int, int]] = []
        start: Optional[int] = None
        for y, value in enumerate(values):
            is_blank = value >= threshold
            if is_blank and start is None:
                start = y
            elif not is_blank and start is not None:
                if y - start >= min_run:
                    bands.append((start, y))
                start = None
        if start is not None and height - start >= min_run:
            bands.append((start, height))
        return bands

    def _cut_points(self, height: int, blanks: Sequence[Tuple[int, int]]) -> List[int]:
        """Выбирает границы фрагментов: по пустым полосам, иначе по высоте."""
        target = max(200, int(self.config.strip_height))
        min_strip = max(50, int(self.config.min_strip_height))
        overlap = max(0, min(int(self.config.strip_overlap), target // 2))

        if height <= target:
            return [0, height]

        cuts = [0]
        position = 0
        guard = 0

        while position + target < height and guard < 200:
            guard += 1
            desired = position + target

            centers = [
                (start + end) // 2
                for start, end in blanks
                if start >= position + min_strip
                and (start + end) // 2 <= min(height, position + int(target * 1.4))
            ]

            if centers:
                cut = min(centers, key=lambda value: abs(value - desired))
                next_position = cut
            else:
                # Пустой полосы рядом нет — режем по высоте и берём небольшое
                # перекрытие, а частичные дубликаты затем сольёт core.analysis.
                cut = desired
                next_position = cut - overlap
                self._stats["fallback_cuts"] = self._stats.get("fallback_cuts", 0) + 1

            if cut <= position:
                cut = min(position + target, height)
            cuts.append(cut)

            if next_position <= position:
                next_position = cut
            position = next_position

        cuts.append(height)

        # Очень короткий последний фрагмент присоединяем к предыдущему.
        if len(cuts) > 2 and cuts[-1] - cuts[-2] < min_strip:
            cuts.pop(-2)

        return sorted(set(cuts))

    # ------------------------------------------------------------------
    # Запрос к модели
    # ------------------------------------------------------------------

    def _analyze_strip(
        self,
        strip: Image.Image,
        document_number: int,
        total_documents: int,
        strip_number: int,
        total_strips: int,
        source_name: str,
    ) -> Tuple[Dict[str, Any], List[Dict[str, str]]]:
        prompt = build_prompt(
            document_number=document_number,
            total_documents=total_documents,
            strip_number=strip_number,
            total_strips=total_strips,
        )

        attempts = max(1, int(self.config.max_retries) + 1)
        timeout_retries = 1
        attempts_made = 0
        image = strip
        last_error: Optional[Exception] = None

        for attempt in range(attempts):
            self._check_cancel()
            attempts_made += 1
            try:
                encoded = self._encode_image(image)
            except OSError as error:  # pragma: no cover
                raise RuntimeError(f"Не удалось закодировать фрагмент: {error}")

            payload = self._build_payload(
                image_base64=encoded,
                prompt=prompt,
                attempt=attempt,
            )

            started = time.perf_counter()
            try:
                answer, request_metrics = self._request(payload)
            except ModelNotFound:
                raise
            except OllamaUnavailable as error:
                last_error = error
                self._log_attempt(
                    document_number, strip_number, attempt, source_name,
                    error=str(error), duration=time.perf_counter() - started,
                )
                # Таймаут — не повод терять остальные документы: пробуем
                # ещё раз на уменьшенном изображении, затем идём дальше.
                if error.retryable and timeout_retries > 0 and attempt + 1 < attempts:
                    timeout_retries -= 1
                    image = self._downscale(image, 0.7)
                    self.log.warning(
                        "Таймаут на документе %s, фрагмент %s — повтор "
                        "на уменьшенном изображении",
                        document_number, strip_number,
                    )
                    continue
                if not error.retryable:
                    raise
                break
            except RuntimeError as error:
                last_error = error
                self._log_attempt(
                    document_number, strip_number, attempt, source_name,
                    error=str(error), duration=time.perf_counter() - started,
                )
                # Пустой ответ из-за рассуждений не лечится повтором.
                if isinstance(error, EmptyModelAnswer):
                    break
                if attempt + 1 < attempts:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                break

            duration = time.perf_counter() - started
            self._accumulate_metrics(request_metrics)

            try:
                data = extract_json(answer)
                result = coerce_result(data)
            except ValueError as error:
                hint = ""
                if request_metrics.get("done_reason") == "length":
                    hint = (
                        " Ответ обрезан по лимиту num_predict — увеличьте "
                        "num_predict или уменьшите фрагмент."
                    )
                last_error = ValueError(f"{error}{hint}")
                self._log_attempt(
                    document_number, strip_number, attempt, source_name,
                    answer=answer, error=str(last_error), duration=duration,
                    metrics=request_metrics,
                )
                # Перед повтором немного уменьшаем изображение: иногда
                # модель «тонет» в слишком крупном фрагменте.
                if attempt + 1 < attempts:
                    image = self._downscale(image, 0.75)
                    time.sleep(0.5 * (attempt + 1))
                    continue
                break

            rows = result.get("rows", [])
            self._log_attempt(
                document_number, strip_number, attempt, source_name,
                answer=answer, duration=duration, rows=len(rows),
                image_size=list(image.size), metrics=request_metrics,
            )
            self.log.debug(
                "Документ %s, фрагмент %s: строк %s за %.1f с (попытка %s)",
                document_number, strip_number, len(rows), duration, attempt + 1,
            )
            return result, rows

        message = (
            f"Документ {document_number}, фрагмент {strip_number} "
            f"({source_name}): не удалось получить корректный JSON "
            f"за {_plural_attempts(attempts_made)}. "
            f"Последняя ошибка: {last_error}"
        )
        self._stats["errors"].append(message)
        self.log.warning(message)
        return {}, []

    def _build_payload(self, image_base64: str, prompt: str, attempt: int) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": self.config.model,
            "messages": [
                {
                    "role": "user",
                    "content": prompt,
                    "images": [image_base64],
                }
            ],
            "stream": False,
            "keep_alive": self.config.keep_alive,
            "options": {
                "temperature": self.config.temperature,
                "num_ctx": self.config.num_ctx,
                "num_predict": self.config.num_predict,
            },
        }
        # Первая попытка — строгая схема, повторы — просто режим JSON.
        if self.config.use_json_schema and attempt == 0:
            payload["format"] = RESPONSE_SCHEMA
        else:
            payload["format"] = "json"
        # Для «думающих» моделей (например, qwen3.5) длинные рассуждения
        # кратно увеличивают время ответа, а для переноса таблицы не нужны.
        if self.config.think is not None:
            payload["think"] = bool(self.config.think)
        return payload

    def _request(self, payload: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
        """Отправляет запрос и возвращает (ответ, метрики производительности)."""
        self._stats["requests"] = self._stats.get("requests", 0) + 1
        try:
            response = requests.post(
                self.config.chat_url,
                json=payload,
                timeout=self.config.request_timeout,
            )
        except requests.exceptions.Timeout as error:
            raise OllamaUnavailable(
                f"Превышено время ожидания ответа модели "
                f"({self.config.request_timeout} с). Для больших моделей "
                f"увеличьте request_timeout в config.json.",
                retryable=True,
            ) from error
        except requests.exceptions.ConnectionError as error:
            raise OllamaUnavailable(
                f"Не удалось подключиться к Ollama ({self.config.ollama_url}). "
                "Проверьте, что сервис запущен."
            ) from error
        except requests.exceptions.RequestException as error:
            raise OllamaUnavailable(f"Ошибка обращения к Ollama: {error}") from error

        if response.status_code == 404:
            raise ModelNotFound(
                f"Модель «{self.config.model}» не найдена в Ollama. "
                f"Выполните: ollama pull {self.config.model}"
            )
        if response.status_code >= 400:
            body = response.text[:400]
            raise RuntimeError(
                f"Ollama вернула ошибку {response.status_code}: {body}"
            )

        try:
            data = response.json()
        except ValueError as error:
            raise RuntimeError(f"Некорректный ответ Ollama: {error}") from error

        if "message" not in data:
            raise RuntimeError("В ответе Ollama нет поля message.")

        message = data["message"] or {}
        content = str(message.get("content") or "")
        thinking = str(message.get("thinking") or "")

        metrics = _extract_metrics(data)
        metrics["done_reason"] = data.get("done_reason")
        metrics["thinking_chars"] = len(thinking)
        if thinking:
            # Хвост рассуждений храним для разбора причин сбоя.
            metrics["thinking_head"] = thinking[:600]

        if not content:
            if thinking:
                raise EmptyModelAnswer(
                    "Модель израсходовала лимит num_predict на рассуждения "
                    f"({len(thinking)} символов) и не вернула ответ. "
                    "Включите отключение рассуждений (\"think\": false в "
                    "config.json) или увеличьте num_predict."
                )
            raise RuntimeError(
                "Модель вернула пустой ответ (поле content пусто)."
            )

        return content, metrics

    def _accumulate_metrics(self, metrics: Dict[str, Any]) -> None:
        """Накапливает статистику: генерация, обработка изображения, загрузка.

        Для скорости важнее всего ``prompt_eval_seconds``: это время, которое
        модель тратит на «просмотр» картинки. На практике оно в разы больше
        времени генерации ответа.
        """
        self._stats["tokens"] = self._stats.get("tokens", 0) + int(
            metrics.get("eval_count") or 0
        )
        self._stats["eval_seconds"] = round(
            self._stats.get("eval_seconds", 0.0)
            + float(metrics.get("eval_seconds") or 0.0),
            2,
        )
        self._stats["prompt_tokens"] = self._stats.get("prompt_tokens", 0) + int(
            metrics.get("prompt_eval_count") or 0
        )
        self._stats["prompt_eval_seconds"] = round(
            self._stats.get("prompt_eval_seconds", 0.0)
            + float(metrics.get("prompt_eval_seconds") or 0.0),
            2,
        )
        self._stats["load_seconds"] = round(
            self._stats.get("load_seconds", 0.0)
            + float(metrics.get("load_seconds") or 0.0),
            2,
        )

    # ------------------------------------------------------------------
    # Вспомогательное
    # ------------------------------------------------------------------

    def _encode_image(self, image: Image.Image) -> str:
        buffer = io.BytesIO()
        image_format = str(self.config.image_format).upper()
        if image_format == "PNG":
            image.save(buffer, format="PNG", optimize=True)
        else:
            image.save(
                buffer,
                format="JPEG",
                quality=int(self.config.jpeg_quality),
                optimize=True,
            )
        return base64.b64encode(buffer.getvalue()).decode("utf-8")

    @staticmethod
    def _downscale(image: Image.Image, factor: float) -> Image.Image:
        width = max(200, int(image.width * factor))
        height = max(200, int(image.height * factor))
        return image.resize((width, height), Image.Resampling.LANCZOS)

    def _log_attempt(
        self,
        document_number: int,
        strip_number: int,
        attempt: int,
        source_name: str,
        answer: Optional[str] = None,
        error: Optional[str] = None,
        duration: Optional[float] = None,
        rows: Optional[int] = None,
        image_size: Optional[Sequence[int]] = None,
        metrics: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.raw_logger.log(
            document=document_number,
            strip=strip_number,
            attempt=attempt + 1,
            source=source_name,
            prompt_version=PROMPT_VERSION,
            answer=answer,
            error=error,
            duration=round(duration, 2) if duration is not None else None,
            rows=rows,
            image_size=list(image_size) if image_size else None,
            metrics=metrics,
        )

    def _check_cancel(self) -> None:
        if self.cancel_cb is not None and self.cancel_cb():
            raise AnalysisCancelled("Анализ остановлен пользователем.")

    @staticmethod
    def _progress(
        document_number: int,
        total_documents: int,
        strip_number: int,
        total_strips: int,
        path: Path,
    ) -> Tuple[int, str]:
        total = max(1, total_documents)
        done = (document_number - 1) + (strip_number / max(1, total_strips))
        percent = int(min(100.0, max(0.0, done / total * 100.0)))
        message = (
            f"Документ {document_number}/{total_documents} "
            f"({path.name}), фрагмент {strip_number}/{total_strips}"
        )
        return percent, message

    @property
    def stats(self) -> Dict[str, Any]:
        return dict(self._stats)


# =====================================================================
# Разбор ответа модели
# =====================================================================

def extract_json(answer: str) -> Dict[str, Any]:
    """Извлекает JSON-объект из ответа модели.

    Понимает markdown-обёртку, текст до/после JSON и «хвосты» после объекта.
    """
    if answer is None:
        raise ValueError("Нейросеть вернула пустой ответ.")
    text = str(answer).strip()
    if not text:
        raise ValueError("Нейросеть вернула пустой ответ.")

    # ```json ... ```
    if text.startswith("```"):
        lines = [line for line in text.splitlines() if not line.strip().startswith("```")]
        text = "\n".join(lines).strip()

    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass

    # Ищем сбалансированный объект {...} — устойчиво к тексту вокруг.
    for start in (index for index, char in enumerate(text) if char == "{"):
        depth = 0
        in_string = False
        escaped = False
        for position in range(start, len(text)):
            char = text[position]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    candidate = text[start:position + 1]
                    try:
                        data = json.loads(candidate)
                    except json.JSONDecodeError:
                        break
                    if isinstance(data, dict):
                        return data
                    break

    raise ValueError("Не удалось разобрать JSON в ответе нейросети.")


def coerce_result(data: Dict[str, Any]) -> Dict[str, Any]:
    """Приводит распознанный JSON к ожидаемому виду."""
    rows_source = None
    for key in ("rows", "values", "indicators", "results"):
        if isinstance(data.get(key), list):
            rows_source = data[key]
            break
    if rows_source is None:
        raise ValueError("В ответе модели нет списка показателей (rows).")

    rows: List[Dict[str, str]] = []
    for item in rows_source:
        if not isinstance(item, dict):
            continue
        name = clean_text(item.get("name"))
        if not name:
            continue
        rows.append(
            {
                "name": name,
                "value": clean_text(item.get("value")),
                "unit": clean_text(item.get("unit")),
                "reference": clean_text(item.get("reference")),
                "status": "",
            }
        )

    return {
        "document_type": clean_text(data.get("document_type")),
        "title": clean_text(data.get("title")),
        "date": clean_text(data.get("date")),
        "rows": rows,
    }


def _plural_attempts(count: int) -> str:
    """«1 попытка», «2 попытки», «5 попыток»."""
    count = int(count)
    if count % 10 == 1 and count % 100 != 11:
        return f"{count} попытка"
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return f"{count} попытки"
    return f"{count} попыток"


def _extract_metrics(data: Dict[str, Any]) -> Dict[str, Any]:
    """Достаёт из ответа Ollama метрики производительности.

    ``eval_duration``/``total_duration`` приходят в наносекундах;
    они нужны для главы с экспериментами (скорость генерации, время
    загрузки модели в память).
    """
    def seconds(name: str) -> float:
        value = data.get(name)
        try:
            return round(float(value) / 1e9, 3)
        except (TypeError, ValueError):
            return 0.0

    return {
        "eval_count": data.get("eval_count"),
        "prompt_eval_count": data.get("prompt_eval_count"),
        "eval_seconds": seconds("eval_duration"),
        "prompt_eval_seconds": seconds("prompt_eval_duration"),
        "load_seconds": seconds("load_duration"),
        "total_seconds": seconds("total_duration"),
    }


def image_digest(path: Path) -> str:
    """Короткий хеш файла — чтобы связать сырые ответы с изображением."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as file:
        for chunk in iter(lambda: file.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()[:16]
