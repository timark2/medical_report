"""Тесты разбора референсных интервалов и сравнения значений."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.ranges import (  # noqa: E402
    STATUS_HIGH,
    STATUS_LOW,
    STATUS_NORMAL,
    STATUS_NOT_COMPARABLE,
    STATUS_OUT,
    STATUS_UNKNOWN,
    evaluate_value,
    format_number_ru,
    format_reference,
    normalize_number,
    normalize_unit,
    parse_reference,
    parse_value,
    worst_status,
)


class NormalizeNumberTest(unittest.TestCase):

    def test_comma_decimal(self):
        self.assertAlmostEqual(normalize_number("5,4"), 5.4)

    def test_thousand_spaces(self):
        self.assertAlmostEqual(normalize_number("1 234,5"), 1234.5)

    def test_no_digits(self):
        self.assertIsNone(normalize_number("г/л"))
        self.assertIsNone(normalize_number(""))
        self.assertIsNone(normalize_number(None))

    def test_parse_value_operator(self):
        self.assertEqual(parse_value("<5"), (5.0, "<"))
        self.assertEqual(parse_value("≤0,5"), (0.5, "<"))
        self.assertEqual(parse_value(">1,2"), (1.2, ">"))
        self.assertEqual(parse_value("118"), (118.0, ""))
        self.assertEqual(parse_value("отр."), (None, ""))


class NormalizeUnitTest(unittest.TestCase):

    def test_case_and_language(self):
        self.assertEqual(normalize_unit("Г/Л"), "g/l")
        self.assertEqual(normalize_unit("g/L"), "g/l")

    def test_powers(self):
        self.assertEqual(normalize_unit("×10^9/л"), "10^9/l")
        self.assertEqual(normalize_unit("10*12/л"), "10^12/l")
        self.assertEqual(normalize_unit("тыс/мкл"), "10^9/l")

    def test_empty(self):
        self.assertEqual(normalize_unit(""), "")
        self.assertEqual(normalize_unit(None), "")


class ParseReferenceTest(unittest.TestCase):

    def test_range_variants(self):
        for text in ("120-160", "120 – 160", "120 — 160", "от 120 до 160",
                     "120 - 160"):
            parsed = parse_reference(text)
            self.assertEqual(parsed.kind, "range", text)
            self.assertEqual((parsed.low, parsed.high), (120.0, 160.0), text)

    def test_range_reversed(self):
        parsed = parse_reference("160-120")
        self.assertEqual((parsed.low, parsed.high), (120.0, 160.0))

    def test_max_bounds(self):
        for text in ("<5,0", "≤5", "до 5", "не более 5", "не выше 5", "менее 5"):
            parsed = parse_reference(text)
            self.assertEqual(parsed.kind, "max", text)
            self.assertEqual(parsed.high, 5.0, text)

    def test_min_bounds(self):
        for text in (">1,0", "≥1", "не менее 1", "не ниже 1", "более 1", "от 1"):
            parsed = parse_reference(text)
            self.assertEqual(parsed.kind, "min", text)
            self.assertEqual(parsed.low, 1.0, text)

    def test_exact(self):
        parsed = parse_reference("5,0")
        self.assertEqual(parsed.kind, "exact")
        self.assertEqual(parsed.exact, 5.0)

    def test_qualitative(self):
        for text in ("отрицательный", "отр.", "не обнаружено", "норма"):
            parsed = parse_reference(text)
            self.assertEqual(parsed.kind, "qualitative", text)
            self.assertTrue(parsed.qualitative_normal, text)

        parsed = parse_reference("положительный")
        self.assertEqual(parsed.kind, "qualitative")
        self.assertFalse(parsed.qualitative_normal)

    def test_titer_and_unknown(self):
        self.assertEqual(parse_reference("1:100").kind, "titer")
        self.assertEqual(parse_reference("").kind, "unknown")
        self.assertEqual(parse_reference("см. комментарий").kind, "unknown")

    def test_format(self):
        self.assertEqual(format_reference(parse_reference("120,0-160,0")), "120–160")
        self.assertEqual(format_reference(parse_reference("<5,0")), "< 5")
        self.assertEqual(format_reference(parse_reference("отрицательный")),
                         "отрицательный")


class EvaluateValueTest(unittest.TestCase):

    def test_range(self):
        self.assertEqual(evaluate_value("118", "г/л", "120-160")[0], STATUS_LOW)
        self.assertEqual(evaluate_value("131", "г/л", "120-160")[0], STATUS_NORMAL)
        self.assertEqual(evaluate_value("131", "г/л", "120-160")[2], 131.0)
        self.assertEqual(evaluate_value("170", "", "120-160")[0], STATUS_HIGH)

    def test_decimal_comma(self):
        status, _, number, _ = evaluate_value("5,4", "10^9/л", "4,0-9,0")
        self.assertEqual(status, STATUS_NORMAL)
        self.assertAlmostEqual(number, 5.4)

    def test_bounded_value_inside_range(self):
        self.assertEqual(evaluate_value("<5", "", "5-10")[0], STATUS_NORMAL)
        self.assertEqual(evaluate_value(">10", "", "5-10")[0], STATUS_NORMAL)
        self.assertEqual(evaluate_value("<5", "", "6-10")[0], STATUS_LOW)

    def test_max_min(self):
        self.assertEqual(evaluate_value("10", "", "<5")[0], STATUS_HIGH)
        self.assertEqual(evaluate_value("5", "", "≤5")[0], STATUS_NORMAL)
        self.assertEqual(evaluate_value("2", "", ">5")[0], STATUS_LOW)
        self.assertEqual(evaluate_value("7", "", "не менее 5")[0], STATUS_NORMAL)

    def test_exact(self):
        self.assertEqual(evaluate_value("5", "", "5")[0], STATUS_NORMAL)
        self.assertEqual(evaluate_value("6", "", "5")[0], STATUS_HIGH)

    def test_qualitative(self):
        self.assertEqual(
            evaluate_value("отр.", "", "отрицательный")[0], STATUS_NORMAL
        )
        self.assertEqual(
            evaluate_value("обнаружено", "", "отрицательный")[0], STATUS_OUT
        )

    def test_unit_mismatch(self):
        status, note, _, _ = evaluate_value("5", "г/л", "5 мг/дл")
        self.assertEqual(status, STATUS_NOT_COMPARABLE)
        self.assertIn("единиц", note)

    def test_unreadable_value(self):
        self.assertEqual(evaluate_value("не читается", "", "120-160")[0], STATUS_UNKNOWN)
        self.assertEqual(evaluate_value("118", "", "")[0], STATUS_UNKNOWN)

    def test_titer(self):
        self.assertEqual(evaluate_value("1:100", "", "1:100")[0], STATUS_NORMAL)
        self.assertEqual(evaluate_value("1:200", "", "1:100")[0], STATUS_OUT)


class WorstStatusTest(unittest.TestCase):

    def test_picks_most_severe(self):
        self.assertEqual(worst_status([STATUS_NORMAL, STATUS_LOW]), STATUS_LOW)
        self.assertEqual(worst_status([STATUS_NORMAL, STATUS_HIGH]), STATUS_HIGH)
        self.assertEqual(worst_status([]), STATUS_UNKNOWN)
        self.assertEqual(worst_status([STATUS_NORMAL]), STATUS_NORMAL)


class ReferenceUnitTest(unittest.TestCase):
    """Регресс: слова вроде «до» раньше принимались за единицы измерения."""

    def test_preposition_is_not_a_unit(self):
        # «до 15» — верхняя граница без единиц, значит сравнение возможно.
        status, note, number, _ = evaluate_value("18", "мм/ч", "до 15")
        self.assertEqual(status, STATUS_HIGH, note)
        self.assertEqual(number, 18.0)

    def test_unit_inside_reference_is_detected(self):
        self.assertEqual(evaluate_value("10", "мм/ч", "2-15 мм/ч")[0], STATUS_NORMAL)
        self.assertEqual(evaluate_value("20", "мм/ч", "2-15 мм/ч")[0], STATUS_HIGH)

    def test_power_unit_with_reference_numbers(self):
        status, note, _, _ = evaluate_value("7,5", "10^9/л", "4,0-9,0 10^9/л")
        self.assertEqual(status, STATUS_NORMAL, note)

    def test_superscript_units_from_real_scans(self):
        # В настоящих бланках степень печатают надстрочными цифрами.
        self.assertEqual(normalize_unit("10¹²/л"), "10^12/l")
        self.assertEqual(normalize_unit("10⁹/л"), "10^9/l")

    def test_two_reference_ranges_for_male_and_female(self):
        # «130,0–160,0 / 120,0–140,0»: голая «/» — не единица измерения,
        # иначе сравнение ломалось («единицы не сопоставлены»).
        status, note, number, _ = evaluate_value(
            "118", "г/л", "130,0–160,0 / 120,0–140,0"
        )
        self.assertEqual(status, STATUS_LOW, note)
        self.assertEqual(number, 118.0)

    def test_word_units(self):
        self.assertEqual(evaluate_value("10", "сек", "5-15 сек")[0], STATUS_NORMAL)
        self.assertEqual(evaluate_value("3", "сек", "5-15 сек")[0], STATUS_LOW)

    def test_no_unit_in_reference_means_no_unit_check(self):
        # Разные единицы, но в референсе единиц нет — сравниваем числа.
        self.assertEqual(evaluate_value("7", "г/л", "5-10")[0], STATUS_NORMAL)


class FormatNumberTest(unittest.TestCase):

    def test_russian_notation(self):
        self.assertEqual(format_number_ru(120.0), "120")
        self.assertEqual(format_number_ru(5.4), "5,4")
        self.assertEqual(format_number_ru(None), "")

    def test_digits_limit(self):
        self.assertEqual(format_number_ru(11.0169, 1), "11")
        self.assertEqual(format_number_ru(11.45, 1), "11,4")
        self.assertEqual(format_number_ru(0.0), "0")


if __name__ == "__main__":
    unittest.main()
