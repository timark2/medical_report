"""Тесты парсера ответа модели и построения отчёта."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.analysis import enrich  # noqa: E402
from core.models import MedicalDocument, MedicalReport  # noqa: E402
from core.parser import MedicalParser  # noqa: E402
from core.report import ReportBuilder  # noqa: E402


def sample_raw():
    return {
        "documents": [
            {
                "document_type": "Общий анализ крови",
                "title": "Общий анализ крови",
                "date": "12.03.2026",
                "source_path": r"C:\scans\scan1.jpg",
                "values": [
                    {"name": "Гемоглобин", "value": "118", "unit": "г/л",
                     "reference": "120-160", "status": ""},
                    {"name": "Гематокрит", "value": "40", "unit": "%",
                     "reference": "36-48", "status": ""},
                ],
            }
        ],
        "summary": "",
        "deviations": [],
        "stats": {"model": "qwen2.5vl:3b", "requests": 3, "seconds": 12.4},
    }


class ParserTest(unittest.TestCase):

    def test_parses_document_and_metadata(self):
        report = MedicalParser().parse(sample_raw())
        self.assertEqual(report.documents_count, 1)
        document = report.documents[0]
        self.assertEqual(document.title, "Общий анализ крови")
        self.assertEqual(document.date, "12.03.2026")
        self.assertEqual(document.file_name, "scan1.jpg")
        self.assertEqual(len(document.values), 2)
        self.assertEqual(report.stats["model"], "qwen2.5vl:3b")

    def test_accepts_rows_key(self):
        raw = {"documents": [{"rows": [{"name": "Гемоглобин", "value": "118"}]}]}
        report = MedicalParser().parse(raw)
        self.assertEqual(report.documents[0].values[0].value, "118")

    def test_accepts_legacy_top_level_rows(self):
        raw = {"rows": [{"name": "Гемоглобин", "value": "118"}]}
        report = MedicalParser().parse(raw)
        self.assertEqual(report.documents_count, 1)
        self.assertEqual(len(report.documents[0].values), 1)

    def test_numeric_values_are_stringified(self):
        raw = {"documents": [{"values": [
            {"name": "Гемоглобин", "value": 118, "reference": 120.0},
            {"name": "Ферритин", "value": 30.5},
        ]}]}
        report = MedicalParser().parse(raw)
        values = report.documents[0].values
        self.assertEqual(values[0].value, "118")
        self.assertEqual(values[0].reference, "120")
        self.assertEqual(values[1].value, "30.5")

    def test_rows_without_name_are_skipped(self):
        raw = {"documents": [{"values": [
            {"name": "", "value": "1"},
            {"name": "Гемоглобин", "value": "118"},
        ]}]}
        report = MedicalParser().parse(raw)
        self.assertEqual(len(report.documents[0].values), 1)

    def test_invalid_payload_raises(self):
        with self.assertRaises(ValueError):
            MedicalParser().parse("не json")
        with self.assertRaises(ValueError):
            MedicalParser().parse({})
        with self.assertRaises(ValueError):
            MedicalParser().parse({"documents": []})

    def test_date_is_normalized(self):
        raw = {"documents": [{
            "date": "2026-03-12",
            "values": [{"name": "Гемоглобин", "value": "118"}],
        }]}
        report = MedicalParser().parse(raw)
        self.assertEqual(report.documents[0].date, "12.03.2026")

    def test_unparsable_date_is_kept(self):
        raw = {"documents": [{
            "date": "12 марта 2026",
            "values": [{"name": "Гемоглобин", "value": "118"}],
        }]}
        report = MedicalParser().parse(raw)
        self.assertEqual(report.documents[0].date, "12 марта 2026")


class ReportTest(unittest.TestCase):

    def setUp(self):
        self.report = enrich(MedicalParser().parse(sample_raw()))
        self.builder = ReportBuilder()
        self.builder.build(self.report)

    def test_text_contains_key_sections(self):
        text = self.report.report_text
        self.assertIn("СТРУКТУРИРОВАННЫЙ МЕДИЦИНСКИЙ ОТЧЁТ", text)
        self.assertIn("ДОКУМЕНТ 1: Общий анализ крови", text)
        self.assertIn("дата: 12.03.2026", text)
        self.assertIn("файл: scan1.jpg", text)
        self.assertIn("СВОДКА ПО ПОКАЗАТЕЛЯМ", text)
        self.assertIn("ВЫЯВЛЕННЫЕ ОТКЛОНЕНИЯ (1)", text)
        self.assertIn("qwen2.5vl:3b", text)
        self.assertIn("не является медицинским заключением", text)

    def test_reference_is_pretty_printed(self):
        self.assertIn("референс: 120–160", self.report.report_text)

    def test_deviation_uses_pretty_reference(self):
        self.assertIn("(референс: 120–160)", self.report.deviations[0])

    def test_no_duplicate_indicator_lines(self):
        # Регресс: раньше в отчёте появлялись две строки «Гемоглобин».
        self.assertEqual(self.report.report_text.count("Гемоглобин"), 3)

    def test_empty_deviations_message(self):
        raw = sample_raw()
        raw["documents"][0]["values"] = [
            {"name": "Гемоглобин", "value": "131", "unit": "г/л",
             "reference": "120-160"}
        ]
        report = enrich(MedicalParser().parse(raw))
        ReportBuilder().build(report)
        self.assertIn("Отклонений не выявлено", report.report_text)

    def test_markdown_export(self):
        markdown = self.builder.to_markdown(self.report)
        self.assertIn("# СТРУКТУРИРОВАННЫЙ МЕДИЦИНСКИЙ ОТЧЁТ", markdown)
        self.assertIn("| Показатель | Значение | Ед. | Референс | Статус |", markdown)
        self.assertIn("### Гемоглобин", markdown)

    def test_json_export(self):
        payload = self.builder.to_dict(self.report)
        self.assertEqual(payload["counts"]["documents"], 1)
        self.assertEqual(payload["counts"]["values"], 2)
        self.assertEqual(payload["counts"]["deviations"], 1)
        self.assertIn("generated_at", payload)
        # Проверяем сериализуемость.
        json.dumps(payload, ensure_ascii=False)

    def test_errors_section_from_stats(self):
        raw = sample_raw()
        raw["stats"]["errors"] = ["Документ 1, фрагмент 2: не удалось получить JSON"]
        report = enrich(MedicalParser().parse(raw))
        ReportBuilder().build(report)
        self.assertIn("ОШИБКИ ОБРАБОТКИ (1)", report.report_text)

    def test_no_recognized_values_is_not_reported_as_normal(self):
        # Регресс: при нуле распознанных показателей отчёт писал
        # «Отклонений не выявлено», что вводит в заблуждение.
        report = MedicalReport(
            documents=[MedicalDocument(source_path="scan.jpg")],
            stats={"errors": ["Документ 1, фрагмент 1: пустой ответ"]},
        )
        ReportBuilder().build(report)
        text = report.report_text
        self.assertIn("ВНИМАНИЕ", text)
        self.assertIn("не распознан", text)
        self.assertNotIn("Отклонений не выявлено", text)
        self.assertIn("ОШИБКИ ОБРАБОТКИ", text)

        markdown = ReportBuilder().to_markdown(report)
        self.assertNotIn("Отклонений не выявлено", markdown)
        self.assertIn("Оценивать нечего", markdown)

    def test_header_counts_values_without_number(self):
        raw = sample_raw()
        raw["documents"][0]["values"].append({
            "name": "Ретикулоциты", "value": "", "unit": "%",
            "reference": "2-10",
        })
        report = enrich(MedicalParser().parse(raw))
        ReportBuilder().build(report)
        self.assertIn("без значения: 1", report.report_text)
        self.assertIn("значение не распознано", report.report_text)

    def test_partial_recognition_is_explained(self):
        raw = sample_raw()
        raw["documents"].append({
            "title": "Биохимия",
            "values": [],
            "source_path": "scan2.jpg",
        })
        raw["documents"][0]["values"] = [
            {"name": "Гемоглобин", "value": "131", "unit": "г/л",
             "reference": "120-160"}
        ]
        report = enrich(MedicalParser().parse(raw))
        ReportBuilder().build(report)
        self.assertIn("среди распознанных показателей", report.report_text)
        self.assertIn("Документы без распознанных показателей: 2",
                      report.report_text)


if __name__ == "__main__":
    unittest.main()
