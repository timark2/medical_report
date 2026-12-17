"""Формирование итогового отчёта (единственный источник текста отчёта).

Раньше текст отчёта собирался в двух местах — в парсере и здесь, причём
версия парсера всегда перезаписывалась. Теперь текст собирается только тут.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List

from core.analysis import collect_notes, count_statuses
from core.models import IndicatorGroup, MedicalDocument, MedicalReport
from core.ranges import (
    format_reference,
    parse_reference,
    status_rank,
)

TITLE = "СТРУКТУРИРОВАННЫЙ МЕДИЦИНСКИЙ ОТЧЁТ"
DISCLAIMER = (
    "Отчёт сформирован автоматически на основе загруженных изображений. "
    "Он носит информационный характер и не является медицинским заключением: "
    "интерпретировать результаты должен врач."
)


class ReportBuilder:
    """Собирает текст, Markdown и словарь для экспорта отчёта."""

    def build(self, report: MedicalReport) -> MedicalReport:
        report.report_text = self.to_text(report)
        return report

    # ------------------------------------------------------------------
    # Текст
    # ------------------------------------------------------------------

    def to_text(self, report: MedicalReport) -> str:
        parts: List[str] = []
        parts.append(TITLE)
        parts.append("=" * 60)
        parts.append(self._header_line(report))
        parts.append(f"Сформирован: {datetime.now().strftime('%d.%m.%Y %H:%M')}")
        parts.append("")

        if report.values_count == 0:
            parts.append(
                "ВНИМАНИЕ: ни один показатель не распознан. "
                "Причины перечислены в разделе «Ошибки обработки» ниже."
            )
            parts.append("")

        if report.summary:
            parts.append("КРАТКОЕ РЕЗЮМЕ")
            parts.append(report.summary)
            parts.append("")

        for index, document in enumerate(report.documents, start=1):
            parts.extend(self._document_block(index, document))

        if report.groups:
            parts.append("СВОДКА ПО ПОКАЗАТЕЛЯМ")
            parts.append("-" * 60)
            for group in report.groups:
                parts.extend(self._group_block(group))
            parts.append("")

        parts.append(
            f"ВЫЯВЛЕННЫЕ ОТКЛОНЕНИЯ ({len(report.deviations)})"
        )
        parts.append("-" * 60)
        if report.deviations:
            for deviation in report.deviations:
                parts.append(f"• {deviation}")
        else:
            parts.append(self._empty_deviations_text(report))
        parts.append("")

        notes = collect_notes(report)
        if notes:
            parts.append(f"ЗАМЕЧАНИЯ К РАСПОЗНАВАНИЮ ({len(notes)})")
            parts.append("-" * 60)
            for note in notes:
                parts.append(f"• {note}")
            parts.append("")

        errors = (report.stats or {}).get("errors") or []
        if errors:
            parts.append(f"ОШИБКИ ОБРАБОТКИ ({len(errors)})")
            parts.append("-" * 60)
            for error in errors:
                parts.append(f"• {error}")
            parts.append("")

        parts.extend(self._stats_block(report))

        parts.append("ВАЖНО: " + DISCLAIMER)
        return "\n".join(parts)

    def _header_line(self, report: MedicalReport) -> str:
        stats = report.stats or {}
        model = stats.get("model") or "—"
        line = (
            f"Модель: {model} | Документов: {report.documents_count} | "
            f"Показателей: {report.values_count}"
        )
        without_value = sum(
            1
            for document in report.documents
            for value in document.values
            if not value.value.strip()
        )
        if without_value:
            line += f" (без значения: {without_value})"
        return line + f" | Отклонений: {len(report.deviations)}"

    @staticmethod
    def _empty_deviations_text(report: MedicalReport) -> str:
        """Текст для пустого списка отклонений.

        Важно не писать «отклонений не выявлено», когда показатели вообще не
        распознаны: это вводит в заблуждение (в отчёте появлялось «всё в
        норме» при нуле показателей и ошибках обработки).
        """
        if report.values_count == 0:
            return (
                "Оценивать нечего: ни один показатель не распознан. "
                "Смотрите раздел «Ошибки обработки»."
            )

        without_values = [
            str(index)
            for index, document in enumerate(report.documents, start=1)
            if not document.values
        ]
        if without_values:
            return (
                "Отклонений не выявлено среди распознанных показателей. "
                f"Документы без распознанных показателей: "
                f"{', '.join(without_values)}."
            )

        return (
            "Отклонений не выявлено (все показатели с распознанным "
            "референсом находятся в пределах нормы)."
        )

    def _document_block(self, index: int, document: MedicalDocument) -> List[str]:
        parts: List[str] = []
        title = document.title or document.document_type or "Медицинский документ"
        parts.append(f"ДОКУМЕНТ {index}: {title}")
        meta: List[str] = []
        if document.date:
            meta.append(f"дата: {document.date}")
        if document.file_name:
            meta.append(f"файл: {document.file_name}")
        if meta:
            parts.append(" | ".join(meta))
        parts.append("-" * 60)

        if not document.values:
            parts.append("Показатели не распознаны.")
            parts.append("")
            return parts

        parts.append(f"Показатели ({len(document.values)}):")
        for value in document.values:
            parts.append("  " + self._value_line(value))
        parts.append("")
        return parts

    def _value_line(self, value) -> str:
        line = value.name
        if value.value:
            line += f": {value.value}"
        else:
            line += " — значение не распознано"
        if value.unit:
            line += f" {value.unit}"
        if value.reference:
            line += f" | референс: {self._pretty_reference(value.reference)}"
        if value.status:
            line += f" — {value.status}"
        if value.note:
            line += f" ({value.note})"
        return line

    def _group_block(self, group: IndicatorGroup) -> List[str]:
        parts: List[str] = []
        header = f"  {group.name}"
        if group.unit:
            header += f", {group.unit}"
        if group.reference:
            header += f" — референс: {self._pretty_reference(group.reference)}"
        if group.status:
            header += f" — {group.status}"
        parts.append(header)

        for measurement in group.measurements:
            line = f"      {measurement.value or '(значение не распознано)'}"
            if measurement.unit and measurement.unit != group.unit:
                line += f" {measurement.unit}"
            if measurement.status:
                line += f" — {measurement.status}"
            origin = measurement.document_label
            if measurement.date and measurement.date not in origin:
                origin += f", {measurement.date}"
            line += f" [{origin}]"
            parts.append(line)

        if group.dynamics:
            parts.append(f"      {group.dynamics}")
        parts.append("")
        return parts

    def _stats_block(self, report: MedicalReport) -> List[str]:
        stats = report.stats or {}
        if not stats:
            return []

        parts: List[str] = ["ТЕХНИЧЕСКАЯ ИНФОРМАЦИЯ", "-" * 60]
        model = stats.get("model")
        if model:
            parts.append(f"• Модель: {model}")
        requests = stats.get("requests")
        if requests is not None:
            parts.append(f"• Запросов к модели: {requests}")
        seconds = stats.get("seconds")
        if seconds is not None:
            parts.append(f"• Время обработки: {float(seconds):.1f} с")
        load_seconds = stats.get("load_seconds")
        if load_seconds:
            parts.append(
                f"• Загрузка модели в память: {float(load_seconds):.1f} с"
            )
        prompt_seconds = stats.get("prompt_eval_seconds")
        prompt_tokens = stats.get("prompt_tokens")
        if prompt_seconds:
            parts.append(
                f"• Обработка изображений (prefill): "
                f"{float(prompt_seconds):.1f} с на {int(prompt_tokens or 0)} токенов"
            )
        tokens = stats.get("tokens")
        eval_seconds = stats.get("eval_seconds")
        if tokens and eval_seconds:
            speed = float(tokens) / float(eval_seconds)
            parts.append(
                f"• Скорость генерации: {speed:.1f} ток/с "
                f"({int(tokens)} токенов)"
            )
        documents = stats.get("documents")
        if documents is not None:
            parts.append(f"• Обработано документов: {documents}")
        strips = stats.get("strips")
        if strips is not None:
            parts.append(f"• Фрагментов изображений: {strips}")
        cache_hits = stats.get("cache_hits")
        if cache_hits:
            parts.append(
                f"• Документов из кэша: {int(cache_hits)} "
                f"(модель не вызывалась)"
            )
        counts = count_statuses(report)
        if counts:
            pretty = ", ".join(
                f"{status}: {count}" for status, count in sorted(
                    counts.items(), key=lambda item: status_rank(item[0])
                )
            )
            parts.append(f"• Статусы показателей: {pretty}")
        parts.append("")
        return parts

    @staticmethod
    def _pretty_reference(reference: str) -> str:
        parsed = parse_reference(reference)
        if parsed.kind == "unknown":
            return reference
        return format_reference(parsed)

    # ------------------------------------------------------------------
    # Markdown
    # ------------------------------------------------------------------

    def to_markdown(self, report: MedicalReport) -> str:
        parts: List[str] = []
        parts.append(f"# {TITLE}")
        parts.append("")
        parts.append(f"**{self._header_line(report)}**")
        parts.append("")
        parts.append(f"Сформирован: {datetime.now().strftime('%d.%m.%Y %H:%M')}")
        parts.append("")

        if report.values_count == 0:
            parts.append(
                "> **ВНИМАНИЕ:** ни один показатель не распознан — "
                "причины в разделе «Ошибки обработки»."
            )
            parts.append("")

        if report.summary:
            parts.append("## Краткое резюме")
            parts.append(report.summary)
            parts.append("")

        for index, document in enumerate(report.documents, start=1):
            title = document.title or document.document_type or "Медицинский документ"
            parts.append(f"## Документ {index}: {title}")
            if document.date:
                parts.append(f"Дата: {document.date}")
            if document.file_name:
                parts.append(f"Файл: `{document.file_name}`")
            parts.append("")
            if document.values:
                parts.append("| Показатель | Значение | Ед. | Референс | Статус |")
                parts.append("| --- | --- | --- | --- | --- |")
                for value in document.values:
                    parts.append(
                        "| {name} | {value} | {unit} | {reference} | {status} |".format(
                            name=_md(value.name),
                            value=_md(value.value),
                            unit=_md(value.unit),
                            reference=_md(self._pretty_reference(value.reference)),
                            status=_md(value.status),
                        )
                    )
            else:
                parts.append("_Показатели не распознаны._")
            parts.append("")

        if report.groups:
            parts.append("## Сводка по показателям")
            parts.append("")
            for group in report.groups:
                unit = f", {group.unit}" if group.unit else ""
                parts.append(f"### {group.name}{unit}")
                parts.append("")
                parts.append("| Документ | Дата | Значение | Статус |")
                parts.append("| --- | --- | --- | --- |")
                for measurement in group.measurements:
                    parts.append(
                        "| {label} | {date} | {value} | {status} |".format(
                            label=_md(measurement.document_label),
                            date=_md(measurement.date or "—"),
                            value=_md(measurement.value),
                            status=_md(measurement.status),
                        )
                    )
                parts.append("")
                if group.dynamics:
                    parts.append(f"**{group.dynamics}**")
                    parts.append("")

        parts.append(f"## Выявленные отклонения ({len(report.deviations)})")
        parts.append("")
        if report.deviations:
            for deviation in report.deviations:
                parts.append(f"- {deviation}")
        else:
            parts.append(self._empty_deviations_text(report))
        parts.append("")

        notes = collect_notes(report)
        if notes:
            parts.append(f"## Замечания к распознаванию ({len(notes)})")
            parts.append("")
            for note in notes:
                parts.append(f"- {note}")
            parts.append("")

        parts.append("---")
        parts.append("")
        parts.append(f"> {DISCLAIMER}")
        return "\n".join(parts)

    # ------------------------------------------------------------------
    # Словарь для JSON-экспорта
    # ------------------------------------------------------------------

    def to_dict(self, report: MedicalReport) -> Dict[str, Any]:
        data = report.to_dict()
        data["generated_at"] = datetime.now().isoformat(timespec="seconds")
        data["counts"] = {
            "documents": report.documents_count,
            "values": report.values_count,
            "deviations": len(report.deviations),
            "statuses": count_statuses(report),
        }
        return data


def _md(text: object) -> str:
    """Экранирует вертикальную черту для Markdown-таблиц."""
    return str(text or "").replace("|", "\\|").replace("\n", " ")
