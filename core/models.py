"""Модели данных MedReport.

Структура: документ → показатели (``MedicalValue``) → сводные группы
показателей (``IndicatorGroup``) с динамикой по нескольким документам.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class MedicalValue:
    """Один показатель из медицинского документа."""

    name: str
    value: str = ""
    unit: str = ""
    reference: str = ""
    status: str = ""
    note: str = ""
    numeric: Optional[float] = None
    operator: str = ""

    def is_empty(self) -> bool:
        return not any(
            (self.value.strip(), self.unit.strip(), self.reference.strip())
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "value": self.value,
            "unit": self.unit,
            "reference": self.reference,
            "status": self.status,
            "note": self.note,
            "numeric": self.numeric,
            "operator": self.operator,
        }


@dataclass
class MedicalDocument:
    """Один медицинский документ (файл, скан, фото)."""

    document_type: str = ""
    title: str = ""
    date: str = ""
    values: List[MedicalValue] = field(default_factory=list)
    text: str = ""
    source_path: str = ""

    @property
    def label(self) -> str:
        """Человекочитаемое название документа."""
        base = self.title or self.document_type or "Медицинский документ"
        if self.date:
            return f"{base} от {self.date}"
        return base

    @property
    def file_name(self) -> str:
        if not self.source_path:
            return ""
        return self.source_path.replace("\\", "/").rsplit("/", 1)[-1]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "document_type": self.document_type,
            "title": self.title,
            "date": self.date,
            "source_path": self.source_path,
            "values": [value.to_dict() for value in self.values],
        }


@dataclass
class Measurement:
    """Значение показателя в конкретном документе."""

    document_index: int
    document_label: str
    date: str = ""
    value: str = ""
    unit: str = ""
    status: str = ""
    numeric: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "document_index": self.document_index,
            "document_label": self.document_label,
            "date": self.date,
            "value": self.value,
            "unit": self.unit,
            "status": self.status,
            "numeric": self.numeric,
        }


@dataclass
class IndicatorGroup:
    """Один показатель, сведённый по всем документам."""

    name: str
    unit: str = ""
    reference: str = ""
    status: str = ""
    measurements: List[Measurement] = field(default_factory=list)
    dynamics: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "unit": self.unit,
            "reference": self.reference,
            "status": self.status,
            "dynamics": self.dynamics,
            "measurements": [m.to_dict() for m in self.measurements],
        }


@dataclass
class MedicalReport:
    """Итоговый отчёт по всем загруженным документам."""

    documents: List[MedicalDocument] = field(default_factory=list)
    summary: str = ""
    deviations: List[str] = field(default_factory=list)
    groups: List[IndicatorGroup] = field(default_factory=list)
    report_text: str = ""
    stats: Dict[str, Any] = field(default_factory=dict)

    @property
    def values_count(self) -> int:
        return sum(len(document.values) for document in self.documents)

    @property
    def documents_count(self) -> int:
        return len(self.documents)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "summary": self.summary,
            "deviations": list(self.deviations),
            "stats": dict(self.stats),
            "documents": [document.to_dict() for document in self.documents],
            "groups": [group.to_dict() for group in self.groups],
        }
