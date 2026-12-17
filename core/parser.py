"""Преобразование ответа нейросети в модели данных.

Парсер намеренно «глупый»: он только раскладывает JSON по структурам и
ничего не додумывает. Все вычисления (статусы, динамика, отклонения)
выполняются в :mod:`core.analysis` и :mod:`core.ranges`.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from core.models import (
    MedicalDocument,
    MedicalReport,
    MedicalValue,
)
from core.text import clean_text, normalize_date

# Ключи, которыми разные модели/версии промпта называют список показателей.
_VALUE_KEYS = ("values", "rows", "indicators", "results")


class MedicalParser:
    """Парсер ответа модели в :class:`MedicalReport`."""

    def parse(self, data: Any) -> MedicalReport:
        if not isinstance(data, dict):
            raise ValueError("Некорректный формат ответа нейросети: ожидался объект JSON.")

        documents = self._parse_documents(data)

        report = MedicalReport(
            documents=documents,
            summary=str(data.get("summary") or ""),
            deviations=[
                str(item).strip()
                for item in data.get("deviations") or []
                if str(item).strip()
            ],
            stats=dict(data.get("stats") or {}),
        )

        if not documents:
            raise ValueError(
                "В ответе нейросети не найдено ни одного документа "
                "с показателями."
            )

        return report

    # ------------------------------------------------------------------

    def _parse_documents(self, data: Dict[str, Any]) -> List[MedicalDocument]:
        raw_documents = data.get("documents")

        # Обратная совместимость: ответ без обёртки documents, но со списком строк.
        if not isinstance(raw_documents, list):
            for key in _VALUE_KEYS:
                if isinstance(data.get(key), list):
                    raw_documents = [{"values": data[key]}]
                    break

        if not isinstance(raw_documents, list):
            return []

        documents: List[MedicalDocument] = []
        for item in raw_documents:
            if not isinstance(item, dict):
                continue
            documents.append(self._parse_document(item))
        return documents

    def _parse_document(self, data: Dict[str, Any]) -> MedicalDocument:
        raw_date = _as_text(data.get("date"))
        # Дату приводим к единому виду; если распознать не удалось —
        # оставляем как вернула модель, чтобы не потерять информацию.
        document = MedicalDocument(
            document_type=_as_text(data.get("document_type")),
            title=_as_text(data.get("title")),
            date=normalize_date(raw_date) or clean_text(raw_date),
            source_path=_as_text(data.get("source_path")),
            text=_as_text(data.get("text")),
        )
        document.values = self._parse_values(data)
        return document

    def _parse_values(self, data: Dict[str, Any]) -> List[MedicalValue]:
        rows: Optional[List[Any]] = None
        for key in _VALUE_KEYS:
            if isinstance(data.get(key), list):
                rows = data[key]
                break

        if rows is None:
            return []

        values: List[MedicalValue] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = _as_text(row.get("name"))
            if not name:
                continue
            values.append(
                MedicalValue(
                    name=name,
                    value=_as_text(row.get("value")),
                    unit=_as_text(row.get("unit")),
                    reference=_as_text(row.get("reference")),
                    status=_as_text(row.get("status")),
                    note=_as_text(row.get("note")),
                )
            )
        return values


def _as_text(value: Any) -> str:
    """Аккуратно приводит значение к строке (None -> '')."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        # Модель может вернуть число вместо строки: 118 вместо "118".
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value)
    return str(value).strip()
