"""Тесты метрик качества (модуль для экспериментальной части)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:  # поддержка запуска и как tests.test_x, и как отдельного файла
    from tests.helpers import temp_dir
except ImportError:  # pragma: no cover
    from helpers import temp_dir

from core.evaluation import (  # noqa: E402
    ImageResult,
    aggregate,
    character_error_rate,
    compare_rows,
    levenshtein,
    read_labels,
    values_match,
    write_labels_template,
)
from core.models import MedicalValue  # noqa: E402
from core.ranges import STATUS_LOW, STATUS_NORMAL  # noqa: E402


class LevenshteinTest(unittest.TestCase):

    def test_basic(self):
        self.assertEqual(levenshtein("", ""), 0)
        self.assertEqual(levenshtein("кот", "кот"), 0)
        self.assertEqual(levenshtein("кот", "код"), 1)
        self.assertEqual(levenshtein("", "abc"), 3)
        self.assertEqual(levenshtein("гемоглобин", "гемоглабин"), 1)

    def test_cer(self):
        self.assertAlmostEqual(character_error_rate(["abcd"], ["abcd"]), 0.0)
        self.assertAlmostEqual(character_error_rate(["abcd"], ["abce"]), 0.25)
        self.assertAlmostEqual(character_error_rate([], []), 0.0)


class ValuesMatchTest(unittest.TestCase):

    def test_numeric_equivalence(self):
        self.assertTrue(values_match("5,4", "5.4"))
        self.assertTrue(values_match("118", "118,0"))
        self.assertFalse(values_match("118", "119"))

    def test_tolerance(self):
        self.assertTrue(values_match("118", "118.4", tolerance=0.5))
        self.assertFalse(values_match("118", "119", tolerance=0.5))

    def test_text(self):
        self.assertTrue(values_match("отрицательный", "отрицательный"))
        self.assertFalse(values_match("отрицательный", "положительный"))


class CompareRowsTest(unittest.TestCase):

    def setUp(self):
        self.labels = [
            _label("Гемоглобин", "118", "г/л", "120-160", status="ниже"),
            _label("Гематокрит", "40", "%", "36-48", status="норма"),
            _label("Тромбоциты", "250", "10^9/л", "180-320"),
        ]
        self.predicted = [
            MedicalValue(name="Гемоглобин", value="118", unit="г/л",
                         reference="120-160", status=STATUS_LOW),
            MedicalValue(name="Гематокрит", value="14", unit="%",
                         reference="36-48", status=STATUS_LOW),
            MedicalValue(name="СОЭ", value="10", unit="мм/ч",
                         reference="2-15", status=STATUS_NORMAL),
        ]

    def test_detection_metrics(self):
        result = compare_rows(self.predicted, self.labels)
        self.assertEqual(result["expected"], 3)
        self.assertEqual(result["predicted"], 3)
        self.assertEqual(result["matched"], 2)
        self.assertEqual(result["missing"], 1)     # тромбоциты не найдены
        self.assertEqual(result["extra"], 1)       # СОЭ лишний

    def test_field_metrics(self):
        result = compare_rows(self.predicted, self.labels)
        self.assertEqual(result["value_ok"], 1)
        self.assertEqual(result["unit_ok"], 2)
        self.assertEqual(result["reference_ok"], 2)
        self.assertEqual(result["status_checked"], 2)
        self.assertEqual(result["status_ok"], 1)   # гемоглобин угадан

    def test_aggregate(self):
        result = compare_rows(self.predicted, self.labels)
        metrics = aggregate([ImageResult(image="a.png", model="m", **result)])
        self.assertAlmostEqual(metrics["precision"], 2 / 3, places=3)
        self.assertAlmostEqual(metrics["recall"], 2 / 3, places=3)
        self.assertAlmostEqual(metrics["f1"], 2 / 3, places=3)
        self.assertAlmostEqual(metrics["value_accuracy"], 0.5, places=3)
        self.assertAlmostEqual(metrics["hallucination_rate"], 1 / 3, places=3)
        self.assertEqual(metrics["images"], 1)

    def test_empty_expected(self):
        result = compare_rows(self.predicted, [])
        self.assertEqual(result["matched"], 0)
        self.assertEqual(result["extra"], 3)
        self.assertEqual(result["cer_value"], 0.0)


class LabelsIoTest(unittest.TestCase):

    def test_read_semicolon_csv(self):
        content = (
            "image;indicator;value;unit;reference;date;status\n"
            "scan1.jpg;Гемоглобин;118;г/л;120-160;12.03.2026;ниже\n"
            "scan1.jpg;Гематокрит;40;%;36-48;12.03.2026;\n"
            "scan2.jpg;Гемоглобин;131;г/л;120-160;15.04.2026;норма\n"
        )
        with temp_dir() as folder:
            path = Path(folder) / "labels.csv"
            path.write_text(content, encoding="utf-8")
            grouped = read_labels(path)

        self.assertEqual(set(grouped), {"scan1.jpg", "scan2.jpg"})
        self.assertEqual(len(grouped["scan1.jpg"]), 2)
        self.assertEqual(grouped["scan1.jpg"][0].status_key, STATUS_LOW)
        self.assertEqual(grouped["scan2.jpg"][0].status_key, STATUS_NORMAL)

    def test_read_comma_csv(self):
        content = "image,indicator,value\nscan1.jpg,Гемоглобин,118\n"
        with temp_dir() as folder:
            path = Path(folder) / "labels.csv"
            path.write_text(content, encoding="utf-8")
            grouped = read_labels(path)
        self.assertEqual(grouped["scan1.jpg"][0].value, "118")

    def test_missing_columns_raise(self):
        with temp_dir() as folder:
            path = Path(folder) / "labels.csv"
            path.write_text("a;b\n1;2\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                read_labels(path)

    def test_template(self):
        with temp_dir() as folder:
            path = Path(folder) / "labels.csv"
            write_labels_template(["a.png", "b.png"], path)
            text = path.read_text(encoding="utf-8-sig")
        self.assertIn("image;indicator;value;unit;reference;date;status", text)
        self.assertIn("a.png", text)


def _label(indicator, value, unit, reference, status=""):
    from core.evaluation import LabelRow
    return LabelRow(
        image="scan1.jpg",
        indicator=indicator,
        value=value,
        unit=unit,
        reference=reference,
        status=status,
    )


if __name__ == "__main__":
    unittest.main()
