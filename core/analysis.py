"""Обогащение данных: слияние дубликатов, статусы, сводка, динамика.

Модуль решает три задачи:

1. **Слияние частичных дубликатов.** При нарезке длинного документа на
   фрагменты одна строка таблицы может попасть в два фрагмента — в одном
   целиком, в другом частично. Раньше такие строки давали мусорный дубликат
   («Гемоглобин» без значения рядом с «Гемоглобин: 118»). Теперь строки
   объединяются по нормализованному названию, а противоречия фиксируются
   в примечании.

2. **Статусы.** Значение сравнивается с референсом детерминированно
   (см. :mod:`core.ranges`), а не «на усмотрение» языковой модели.

3. **Сводка и динамика.** Показатели группируются по всем документам,
   считается изменение между первым и последним измерением.
"""

from __future__ import annotations

import dataclasses
import re
from collections import OrderedDict
from typing import Dict, List, Sequence

from core.models import (
    IndicatorGroup,
    MedicalDocument,
    MedicalReport,
    MedicalValue,
    Measurement,
)
from core.ranges import (
    STATUS_UNKNOWN,
    evaluate_value,
    format_number_ru,
    format_reference,
    is_deviation,
    is_known_status,
    parse_reference,
    worst_status,
)

_PARENTHESIS_RE = re.compile(r"\([^)]*\)")
_NON_ALNUM_RE = re.compile(r"[^0-9a-zа-я]+")
_NUMBER_RE = re.compile(r"[-+]?\d+(?:[.,]\d+)?")

# Латинские синонимы в скобках не должны мешать слиянию:
# «Гемоглобин (HGB)» и «Гемоглобин» — один и тот же показатель.
_MIN_NAME_LENGTH = 2


def normalize_name(name: object) -> str:
    """Нормализует название показателя для сопоставления строк."""
    text = str(name or "").lower().replace("ё", "е").strip()
    if not text:
        return ""
    text = _PARENTHESIS_RE.sub(" ", text)
    text = text.replace("гемоглобин общий", "гемоглобин")
    text = _NON_ALNUM_RE.sub("", text)
    if len(text) < _MIN_NAME_LENGTH:
        return ""
    return text


def normalize_value(text: object) -> str:
    """Нормализует значение для сравнения ('5,4' == '5.4')."""
    if text is None:
        return ""
    normalized = str(text).lower().replace("ё", "е")
    normalized = normalized.replace(",", ".")
    normalized = re.sub(r"\s+", "", normalized)
    return normalized.strip(" .;:")


def merge_rows(values: Sequence[MedicalValue]) -> List[MedicalValue]:
    """Объединяет частичные дубликаты строк внутри одного документа."""
    merged: List[MedicalValue] = []
    by_name: Dict[str, MedicalValue] = {}

    for value in values:
        key = normalize_name(value.name)
        if not key:
            continue
        name = str(value.name or "").strip()
        if not name:
            continue

        if key not in by_name:
            copy = dataclasses.replace(value)
            copy.name = name
            by_name[key] = copy
            merged.append(copy)
            continue

        _combine(by_name[key], value)

    return [value for value in merged if not value.is_empty()]


def _combine(base: MedicalValue, extra: MedicalValue) -> MedicalValue:
    """Дополняет ``base`` недостающими полями из ``extra``."""
    notes: List[str] = []

    extra_value = str(extra.value or "").strip()
    base_value = str(base.value or "").strip()
    if not base_value and extra_value:
        base.value = extra_value
    elif base_value and extra_value and normalize_value(base_value) != normalize_value(extra_value):
        notes.append(
            f"в документе встречены разные значения: {base_value} и {extra_value}"
        )

    for field_name in ("unit", "reference"):
        current = str(getattr(base, field_name) or "").strip()
        candidate = str(getattr(extra, field_name) or "").strip()
        if not current and candidate:
            setattr(base, field_name, candidate)
        elif current and candidate and normalize_value(current) != normalize_value(candidate):
            notes.append(
                f"разные {_FIELD_LABELS[field_name]}: {current} и {candidate}"
            )

    extra_name = str(extra.name or "").strip()
    if extra_name and len(extra_name) > len(base.name):
        # Более полное название (например, с аббревиатурой) информативнее.
        base.name = extra_name

    if notes:
        base.note = "; ".join(part for part in (base.note, *notes) if part)
    return base


_FIELD_LABELS = {
    "unit": "единицы измерения",
    "reference": "референсы",
}


def document_label(index: int, document: MedicalDocument) -> str:
    """Короткая подпись документа для сводки."""
    base = document.title or document.document_type or "Документ"
    if document.date:
        return f"{base} от {document.date}"
    return f"{base} №{index}"


def enrich(report: MedicalReport) -> MedicalReport:
    """Сливает дубликаты, считает статусы, группы и отклонения."""
    for document in report.documents:
        document.values = merge_rows(document.values)
        for value in document.values:
            status, note, number, operator = evaluate_value(
                value.value, value.unit, value.reference
            )
            value.status = status
            value.numeric = number
            value.operator = operator
            if note:
                value.note = "; ".join(
                    part for part in (value.note, note) if part
                )

    report.groups = build_groups(report.documents)
    report.deviations = collect_deviations(report)
    return report


def build_groups(documents: Sequence[MedicalDocument]) -> List[IndicatorGroup]:
    """Сводит показатели всех документов в группы с динамикой."""
    groups: "OrderedDict[str, IndicatorGroup]" = OrderedDict()

    for index, document in enumerate(documents, start=1):
        label = document_label(index, document)
        for value in document.values:
            key = normalize_name(value.name)
            if not key:
                continue

            group = groups.get(key)
            if group is None:
                group = IndicatorGroup(name=value.name)
                groups[key] = group

            if not group.unit and value.unit:
                group.unit = value.unit
            if not group.reference and value.reference:
                group.reference = value.reference

            group.measurements.append(
                Measurement(
                    document_index=index,
                    document_label=label,
                    date=document.date,
                    value=value.value,
                    unit=value.unit or group.unit,
                    status=value.status,
                    numeric=value.numeric,
                )
            )

    result: List[IndicatorGroup] = []
    for group in groups.values():
        # Статус группы считаем по содержательным статусам: один нечитаемый
        # показатель не должен «обнулять» статус всего показателя.
        known = [m.status for m in group.measurements if is_known_status(m.status)]
        group.status = worst_status(known) if known else STATUS_UNKNOWN
        group.dynamics = build_dynamics(group.measurements)
        result.append(group)
    return result


def build_dynamics(measurements: Sequence[Measurement]) -> str:
    """Формирует строку динамики по числовым измерениям."""
    numeric = [item for item in measurements if item.numeric is not None]
    if len(numeric) < 2:
        return ""

    first, last = numeric[0], numeric[-1]
    delta = last.numeric - first.numeric

    parts = [
        f"{format_number_ru(first.numeric)} → {format_number_ru(last.numeric)}",
    ]

    sign = "+" if delta >= 0 else "−"
    delta_text = f"{sign}{format_number_ru(abs(delta))}"
    if first.numeric:
        percent = delta / abs(first.numeric) * 100.0
        percent_sign = "+" if percent >= 0 else "−"
        delta_text += f" ({percent_sign}{format_number_ru(abs(percent), 1)} %)"
    parts.append(delta_text)

    if abs(delta) < 1e-12:
        parts.append("без изменений")
    else:
        parts.append("рост" if delta > 0 else "снижение")

    if first.status and last.status and first.status != last.status:
        parts.append(f"{first.status} → {last.status}")

    return "Динамика: " + ", ".join(parts)


def collect_deviations(report: MedicalReport) -> List[str]:
    """Собирает текстовые описания отклонений по всем документам."""
    result: List[str] = []
    seen = set()

    for index, document in enumerate(report.documents, start=1):
        for value in document.values:
            if not is_deviation(value.status):
                continue
            key = (
                normalize_name(value.name),
                normalize_value(value.value),
                value.status,
            )
            if key in seen:
                continue
            seen.add(key)

            text = f"{value.name}: {value.value}".strip()
            if value.unit:
                text += f" {value.unit}"
            text += f" — {value.status}"
            if value.reference:
                text += f" (референс: {_pretty_reference(value.reference)})"
            where = f"Документ {index}"
            if document.date:
                where += f", {document.date}"
            text += f" [{where}]"
            result.append(text)

    return result


def _pretty_reference(reference: object) -> str:
    """Референс в удобном для чтения виде («120–160» вместо «120-160»)."""
    text = str(reference or "").strip()
    if not text:
        return ""
    parsed = parse_reference(text)
    if parsed.kind == "unknown":
        return text
    return format_reference(parsed)


def count_statuses(report: MedicalReport) -> Dict[str, int]:
    """Считает количество статусов по всем показателям."""
    counts: Dict[str, int] = {}
    for document in report.documents:
        for value in document.values:
            status = value.status or STATUS_UNKNOWN
            counts[status] = counts.get(status, 0) + 1
    return counts


def collect_notes(report: MedicalReport) -> List[str]:
    """Собирает примечания (подозрения на дубликаты, единицы и т. п.)."""
    notes: List[str] = []
    for index, document in enumerate(report.documents, start=1):
        for value in document.values:
            if not value.note:
                continue
            notes.append(f"{value.name} [Документ {index}]: {value.note}")
    return notes
