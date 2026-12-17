"""Тесты слияния дубликатов, статусов, сводки и динамики."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.analysis import (  # noqa: E402
    count_statuses,
    enrich,
    merge_rows,
    normalize_name,
)
from core.models import (  # noqa: E402
    MedicalDocument,
    MedicalReport,
    MedicalValue,
    Measurement,
)
from core.ranges import STATUS_HIGH, STATUS_LOW, STATUS_NORMAL  # noqa: E402


def value(name, val="", unit="", reference=""):
    return MedicalValue(name=name, value=val, unit=unit, reference=reference)


class NormalizeNameTest(unittest.TestCase):

    def test_case_and_parentheses(self):
        self.assertEqual(normalize_name("Гемоглобин (HGB)"), "гемоглобин")
        self.assertEqual(normalize_name("  ГЕМОГЛОБИН  "), "гемоглобин")

    def test_yo_and_punctuation(self):
        self.assertEqual(normalize_name("Объём эритроцитов"), "объемэритроцитов")

    def test_too_short(self):
        self.assertEqual(normalize_name(""), "")
        self.assertEqual(normalize_name("a"), "")
        self.assertEqual(normalize_name(None), "")


class MergeRowsTest(unittest.TestCase):
    """Главный регрессионный тест: дубликаты из-за перекрытия фрагментов."""

    def test_partial_duplicate_is_merged(self):
        rows = [
            value("Гемоглобин", "", "г/л", "120-160"),
            value("Гемоглобин", "118", "г/л", "120-160"),
        ]
        merged = merge_rows(rows)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].value, "118")
        self.assertEqual(merged[0].unit, "г/л")
        self.assertEqual(merged[0].note, "")

    def test_reverse_order_is_merged(self):
        rows = [
            value("Гемоглобин", "118", "г/л", "120-160"),
            value("Гемоглобин", "", "г/л", "120-160"),
        ]
        self.assertEqual(len(merge_rows(rows)), 1)

    def test_conflicting_values_are_flagged(self):
        rows = [
            value("Гемоглобин", "118", "г/л", "120-160"),
            value("Гемоглобин", "120", "г/л", "120-160"),
        ]
        merged = merge_rows(rows)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].value, "118")
        self.assertIn("разные значения", merged[0].note)

    def test_different_indicators_are_not_merged(self):
        rows = [value("Гемоглобин", "118"), value("Гематокрит", "36")]
        self.assertEqual(len(merge_rows(rows)), 2)

    def test_abbreviation_in_parentheses(self):
        rows = [value("Гемоглобин", "118"), value("Гемоглобин (HGB)", "118")]
        merged = merge_rows(rows)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].name, "Гемоглобин (HGB)")

    def test_empty_rows_are_dropped(self):
        rows = [value("Гемоглобин", "", "", ""), value("Гематокрит", "36")]
        merged = merge_rows(rows)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].name, "Гематокрит")

    def test_original_objects_not_mutated(self):
        original = value("Гемоглобин", "", "г/л", "120-160")
        merge_rows([original, value("Гемоглобин", "118")])
        self.assertEqual(original.value, "")


class EnrichTest(unittest.TestCase):

    def _report(self):
        first = MedicalDocument(
            title="Общий анализ крови",
            date="12.03.2026",
            values=[
                value("Гемоглобин", "118", "г/л", "120-160"),
                value("Гематокрит", "40", "%", "36-48"),
            ],
        )
        second = MedicalDocument(
            title="Общий анализ крови",
            date="15.04.2026",
            values=[value("Гемоглобин", "131", "г/л", "120-160")],
        )
        return MedicalReport(documents=[first, second])

    def test_statuses_and_deviations(self):
        report = enrich(self._report())
        statuses = [v.status for v in report.documents[0].values]
        self.assertIn(STATUS_LOW, statuses)
        self.assertIn(STATUS_NORMAL, statuses)

        self.assertEqual(len(report.deviations), 1)
        deviation = report.deviations[0]
        self.assertIn("Гемоглобин", deviation)
        self.assertIn("ниже нормы", deviation)
        self.assertIn("Документ 1", deviation)
        self.assertIn("12.03.2026", deviation)

    def test_groups_and_dynamics(self):
        report = enrich(self._report())
        self.assertEqual(len(report.groups), 2)

        group = next(g for g in report.groups if "Гемоглобин" in g.name)
        self.assertEqual(len(group.measurements), 2)
        self.assertEqual(group.reference, "120-160")
        self.assertIn("118 → 131", group.dynamics)
        self.assertIn("рост", group.dynamics)
        self.assertIn("ниже нормы → в норме", group.dynamics)
        self.assertEqual(group.status, STATUS_LOW)

    def test_no_dynamics_with_single_measurement(self):
        report = enrich(MedicalReport(documents=[
            MedicalDocument(values=[value("Гематокрит", "40", "%", "36-48")])
        ]))
        self.assertEqual(report.groups[0].dynamics, "")

    def test_count_statuses(self):
        report = enrich(self._report())
        counts = count_statuses(report)
        self.assertEqual(counts[STATUS_LOW], 1)
        self.assertEqual(counts[STATUS_NORMAL], 2)


class BuildGroupsTest(unittest.TestCase):

    def test_unit_and_reference_propagated_from_any_document(self):
        first = MedicalDocument(date="01.01.2026", values=[
            MedicalValue(name="Ферритин", value="30")
        ])
        second = MedicalDocument(date="01.02.2026", values=[
            MedicalValue(name="Ферритин", value="45", unit="нг/мл",
                         reference="15-150")
        ])
        report = enrich(MedicalReport(documents=[first, second]))
        groups = report.groups
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].unit, "нг/мл")
        self.assertEqual(groups[0].reference, "15-150")
        # У первого измерения референса не было (статус «не определено»),
        # но статус группы определяется по содержательным статусам.
        self.assertEqual(groups[0].status, STATUS_NORMAL)


class DynamicsTest(unittest.TestCase):

    def test_decrease(self):
        measurements = [
            Measurement(1, "Д1", value="10", numeric=10.0, status=STATUS_HIGH),
            Measurement(2, "Д2", value="5", numeric=5.0, status=STATUS_NORMAL),
        ]
        from core.analysis import build_dynamics
        text = build_dynamics(measurements)
        self.assertIn("снижение", text)
        self.assertIn("10 → 5", text)
        self.assertIn("−5", text)


if __name__ == "__main__":
    unittest.main()
