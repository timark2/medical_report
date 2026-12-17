"""Нормализация текстовых значений: служебные строки и даты.

Вынесено в отдельный модуль, чтобы и :mod:`core.vision` (разбор ответа
модели), и :mod:`core.parser` (преобразование в модели данных) приводили
даты к одному виду без циклических импортов.
"""

from __future__ import annotations

import re
from typing import Any

__all__ = ["clean_text", "normalize_date", "DATE_FORMAT_HINT"]

DATE_FORMAT_HINT = "ДД.ММ.ГГГГ"

_DATE_PATTERNS = (
    (re.compile(r"(\d{4})-(\d{2})-(\d{2})"), "ymd"),
    (re.compile(r"(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{4})"), "dmy"),
    (re.compile(r"(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{2})\b"), "dmy2"),
)


def clean_text(value: Any) -> str:
    """Аккуратно приводит значение к строке (None → '', числа без '.0')."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip().replace("\n", " ")


def normalize_date(value: Any) -> str:
    """Приводит дату к виду ДД.ММ.ГГГГ.

    Понимает ``2026-03-12`` (ISO), ``12.03.2026``, ``12/03/2026``,
    ``5.3.26``. Если распознать не удалось — возвращает пустую строку,
    решение о сохранении исходного текста принимает вызывающий код.
    """
    text = clean_text(value)
    if not text:
        return ""

    for pattern, kind in _DATE_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue

        first, second, third = match.groups()
        if kind == "ymd":
            year, month, day = int(first), int(second), int(third)
        elif kind == "dmy":
            day, month, year = int(first), int(second), int(third)
        else:
            day, month, year = int(first), int(second), int(third)
            year += 2000 if year < 70 else 1900

        if not (1 <= month <= 12 and 1 <= day <= 31):
            return ""
        return f"{day:02d}.{month:02d}.{year:04d}"

    return ""
