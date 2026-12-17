"""Метрики качества распознавания — основа экспериментальной части.

Сравнивает результат работы приложения с эталонной разметкой и считает:

* полноту/точность/F1 по строкам показателей (нашёл/не нашёл показатель);
* точность значения, единиц и референса среди найденных строк;
* CER (character error rate) по названиям показателей и по значениям;
* долю лишних строк («галлюцинаций») — показателей, которых нет в эталоне;
* долю верно определённых статусов (норма/ниже/выше), если он размечен;
* время обработки одного документа и число запросов к модели.

Результаты используются в :mod:`tools.evaluate` и в главе с экспериментами.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from statistics import mean
from typing import Any, Dict, Iterable, List, Sequence, Tuple

from core.analysis import normalize_name, normalize_value
from core.models import MedicalValue
from core.ranges import (
    STATUS_HIGH,
    STATUS_LOW,
    STATUS_NORMAL,
    STATUS_OUT,
    STATUS_UNKNOWN,
    parse_value,
)

#: Колонки файла разметки (image и indicator обязательны).
LABEL_COLUMNS = ("image", "indicator", "value", "unit", "reference", "date", "status")

_STATUS_ALIASES_RAW = {
    "норма": STATUS_NORMAL,
    "в норме": STATUS_NORMAL,
    "n": STATUS_NORMAL,
    "normal": STATUS_NORMAL,
    "ниже": STATUS_LOW,
    "ниже нормы": STATUS_LOW,
    "low": STATUS_LOW,
    "↓": STATUS_LOW,
    "выше": STATUS_HIGH,
    "выше нормы": STATUS_HIGH,
    "high": STATUS_HIGH,
    "↑": STATUS_HIGH,
    "вне референса": STATUS_OUT,
    "отклонение": STATUS_OUT,
    "out": STATUS_OUT,
    "не определено": STATUS_UNKNOWN,
    "unknown": STATUS_UNKNOWN,
    "?": STATUS_UNKNOWN,
}

# Ключи приводим к тому же виду, что и значения разметки (без пробелов/регистра).
_STATUS_ALIASES = {
    normalize_value(key): value for key, value in _STATUS_ALIASES_RAW.items()
}


@dataclass
class LabelRow:
    """Одна эталонная строка разметки."""

    image: str
    indicator: str
    value: str = ""
    unit: str = ""
    reference: str = ""
    date: str = ""
    status: str = ""

    @property
    def name_key(self) -> str:
        return normalize_name(self.indicator)

    @property
    def status_key(self) -> str:
        return _STATUS_ALIASES.get(normalize_value(self.status), "")


@dataclass
class ImageResult:
    """Результат оценки одного изображения."""

    image: str
    model: str
    expected: int = 0
    predicted: int = 0
    matched: int = 0
    extra: int = 0
    missing: int = 0
    value_ok: int = 0
    unit_ok: int = 0
    reference_ok: int = 0
    status_ok: int = 0
    status_checked: int = 0
    cer_name: float = 0.0
    cer_value: float = 0.0
    seconds: float = 0.0
    requests: int = 0
    errors: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "image": self.image,
            "model": self.model,
            "expected": self.expected,
            "predicted": self.predicted,
            "matched": self.matched,
            "extra": self.extra,
            "missing": self.missing,
            "value_ok": self.value_ok,
            "unit_ok": self.unit_ok,
            "reference_ok": self.reference_ok,
            "status_ok": self.status_ok,
            "status_checked": self.status_checked,
            "cer_name": round(self.cer_name, 4),
            "cer_value": round(self.cer_value, 4),
            "seconds": round(self.seconds, 2),
            "requests": self.requests,
            "errors": "; ".join(self.errors),
        }


# =====================================================================
# Разметка
# =====================================================================

def read_labels(path: Path) -> Dict[str, List[LabelRow]]:
    """Читает CSV с эталонной разметкой и группирует строки по файлу."""
    text_path = Path(path)
    with text_path.open("r", encoding="utf-8-sig", newline="") as file:
        sample = file.readline()
        file.seek(0)
        delimiter = ";" if sample.count(";") > sample.count(",") else ","
        reader = csv.DictReader(file, delimiter=delimiter)

        if not reader.fieldnames:
            raise ValueError(f"Файл разметки {text_path} пуст.")

        columns = {name.strip().lower(): name for name in reader.fieldnames}
        if "image" not in columns or "indicator" not in columns:
            raise ValueError(
                "В файле разметки должны быть колонки 'image' и 'indicator'. "
                f"Найдено: {', '.join(reader.fieldnames)}"
            )

        grouped: Dict[str, List[LabelRow]] = {}
        for raw in reader:
            image = str(raw.get(columns["image"]) or "").strip()
            indicator = str(raw.get(columns["indicator"]) or "").strip()
            if not image or not indicator:
                continue
            row = LabelRow(
                image=image,
                indicator=indicator,
                value=_get(raw, columns, "value"),
                unit=_get(raw, columns, "unit"),
                reference=_get(raw, columns, "reference"),
                date=_get(raw, columns, "date"),
                status=_get(raw, columns, "status"),
            )
            grouped.setdefault(image, []).append(row)
    return grouped


def _get(raw: Dict[str, Any], columns: Dict[str, str], name: str) -> str:
    key = columns.get(name)
    if not key:
        return ""
    return str(raw.get(key) or "").strip()


def write_labels_template(images: Sequence[str], path: Path) -> Path:
    """Создаёт шаблон разметки: по одной пустой строке на изображение."""
    with Path(path).open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file, delimiter=";")
        writer.writerow(LABEL_COLUMNS)
        for image in images:
            writer.writerow([image, "", "", "", "", "", ""])
    return Path(path)


# =====================================================================
# Сравнение
# =====================================================================

def levenshtein(left: str, right: str) -> int:
    """Расстояние Левенштейна (для CER)."""
    if left == right:
        return 0
    if not left:
        return len(right)
    if not right:
        return len(left)

    previous = list(range(len(right) + 1))
    for i, left_char in enumerate(left, start=1):
        current = [i]
        for j, right_char in enumerate(right, start=1):
            cost = 0 if left_char == right_char else 1
            current.append(
                min(
                    previous[j] + 1,
                    current[j - 1] + 1,
                    previous[j - 1] + cost,
                )
            )
        previous = current
    return previous[-1]


def character_error_rate(expected: Iterable[str], actual: Iterable[str]) -> float:
    """CER по парам строк: сумма расстояний / сумма длин эталона."""
    total_distance = 0
    total_length = 0
    for expected_text, actual_text in zip(expected, actual):
        expected_text = str(expected_text or "")
        actual_text = str(actual_text or "")
        total_distance += levenshtein(expected_text, actual_text)
        total_length += max(1, len(expected_text))
    if not total_length:
        return 0.0
    return total_distance / total_length


def values_match(expected: str, actual: str, tolerance: float = 0.0) -> bool:
    """Сравнивает значения: сначала как числа, затем как строки."""
    expected_number, _ = parse_value(expected)
    actual_number, _ = parse_value(actual)
    if expected_number is not None and actual_number is not None:
        return abs(expected_number - actual_number) <= tolerance
    return normalize_value(expected) == normalize_value(actual)


def compare_rows(
    predicted: Sequence[MedicalValue],
    expected: Sequence[LabelRow],
    value_tolerance: float = 0.0,
) -> Dict[str, Any]:
    """Сопоставляет распознанные строки с эталоном по названию показателя."""
    predicted_map: Dict[str, List[MedicalValue]] = {}
    for value in predicted:
        key = normalize_name(value.name)
        if not key:
            continue
        predicted_map.setdefault(key, []).append(value)

    predicted_total = sum(len(items) for items in predicted_map.values())

    matched = 0
    missing = 0
    extra = 0
    value_ok = 0
    unit_ok = 0
    reference_ok = 0
    status_ok = 0
    status_checked = 0
    name_pairs: List[Tuple[str, str]] = []
    value_pairs: List[Tuple[str, str]] = []

    for label in expected:
        candidates = predicted_map.get(label.name_key)
        if not candidates:
            missing += 1
            name_pairs.append((label.indicator, ""))
            value_pairs.append((label.value, ""))
            continue

        found = candidates.pop(0)
        matched += 1
        name_pairs.append((label.indicator, found.name))
        value_pairs.append((label.value, found.value))

        if values_match(label.value, found.value, value_tolerance):
            value_ok += 1
        if normalize_value(label.unit) == normalize_value(found.unit):
            unit_ok += 1
        if normalize_value(label.reference) == normalize_value(found.reference):
            reference_ok += 1

        expected_status = label.status_key
        if expected_status:
            status_checked += 1
            if expected_status == (found.status or STATUS_UNKNOWN):
                status_ok += 1

    for leftovers in predicted_map.values():
        extra += len(leftovers)

    return {
        "expected": len(expected),
        "predicted": predicted_total,
        "matched": matched,
        "missing": missing,
        "extra": extra,
        "value_ok": value_ok,
        "unit_ok": unit_ok,
        "reference_ok": reference_ok,
        "status_ok": status_ok,
        "status_checked": status_checked,
        "cer_name": character_error_rate(
            [pair[0] for pair in name_pairs], [pair[1] for pair in name_pairs]
        ),
        "cer_value": character_error_rate(
            [pair[0] for pair in value_pairs], [pair[1] for pair in value_pairs]
        ),
    }


# =====================================================================
# Сводка
# =====================================================================

def aggregate(results: Sequence[ImageResult]) -> Dict[str, Any]:
    """Считает итоговые метрики по всем изображениям."""
    if not results:
        return {}

    expected = sum(item.expected for item in results)
    predicted = sum(item.predicted for item in results)
    matched = sum(item.matched for item in results)
    extra = sum(item.extra for item in results)
    missing = sum(item.missing for item in results)
    value_ok = sum(item.value_ok for item in results)
    unit_ok = sum(item.unit_ok for item in results)
    reference_ok = sum(item.reference_ok for item in results)
    status_ok = sum(item.status_ok for item in results)
    status_checked = sum(item.status_checked for item in results)

    precision = matched / predicted if predicted else 0.0
    recall = matched / expected if expected else 0.0
    f1 = (
        2 * precision * recall / (precision + recall)
        if (precision + recall)
        else 0.0
    )

    return {
        "images": len(results),
        "expected_rows": expected,
        "predicted_rows": predicted,
        "matched": matched,
        "extra": extra,
        "missing": missing,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "hallucination_rate": round(extra / predicted, 4) if predicted else 0.0,
        "value_accuracy": round(value_ok / matched, 4) if matched else 0.0,
        "unit_accuracy": round(unit_ok / matched, 4) if matched else 0.0,
        "reference_accuracy": round(reference_ok / matched, 4) if matched else 0.0,
        "status_accuracy": (
            round(status_ok / status_checked, 4) if status_checked else None
        ),
        "status_checked": status_checked,
        "cer_name": round(mean([item.cer_name for item in results]), 4),
        "cer_value": round(mean([item.cer_value for item in results]), 4),
        "seconds_total": round(sum(item.seconds for item in results), 1),
        "seconds_per_image": round(mean([item.seconds for item in results]), 2),
        "requests": sum(item.requests for item in results),
        "errors": sum(len(item.errors) for item in results),
    }


def comparison_table(metrics_by_model: Dict[str, Dict[str, Any]]) -> str:
    """Таблица для главы с экспериментами (Markdown)."""
    columns = [
        ("precision", "Точность"),
        ("recall", "Полнота"),
        ("f1", "F1"),
        ("value_accuracy", "Точность значений"),
        ("reference_accuracy", "Точность референсов"),
        ("hallucination_rate", "Лишние строки"),
        ("cer_value", "CER значений"),
        ("seconds_per_image", "с/документ"),
    ]

    header = "| Модель | " + " | ".join(title for _, title in columns) + " |"
    divider = "| --- | " + " | ".join("---" for _ in columns) + " |"
    lines = [header, divider]

    for model, metrics in metrics_by_model.items():
        cells = []
        for key, _ in columns:
            value = metrics.get(key)
            if value is None:
                cells.append("—")
            elif isinstance(value, float):
                cells.append(f"{value:.3f}" if value <= 1 else f"{value:.1f}")
            else:
                cells.append(str(value))
        lines.append(f"| {model} | " + " | ".join(cells) + " |")

    return "\n".join(lines)
