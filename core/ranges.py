"""Разбор референсных интервалов и сравнение с ними значений.

Модуль отвечает на главный вопрос отчёта: «значение в норме или нет».
Сравнение выполняется детерминированно в Python, а не языковой моделью, —
это принципиально: модель обязана только перенести данные с картинки,
а вся арифметика и трактовка выполняются кодом и проверяются тестами.

Поддерживаются формы записи референсов:

* ``120-160``, ``120 — 160``, ``от 5 до 10`` — интервал;
* ``<5,0``, ``≤5``, ``до 5``, ``не более 5`` — верхняя граница;
* ``>1,0``, ``≥1``, ``более 1``, ``не менее 1`` — нижняя граница;
* ``5,0`` — точное значение;
* ``отрицательный``, ``не обнаружено``, ``норма`` — качественный признак;
* ``1:100`` — титр (сравнивается как строка).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Tuple

# Статусы показателя (единый словарь для отчёта, UI и оценки качества).
STATUS_NORMAL = "в норме"
STATUS_LOW = "ниже нормы"
STATUS_HIGH = "выше нормы"
STATUS_OUT = "вне референса"
STATUS_UNKNOWN = "не определено"
STATUS_NOT_COMPARABLE = "единицы не сопоставлены"

DEVIATION_STATUSES = (STATUS_LOW, STATUS_HIGH, STATUS_OUT)

_NUMBER = r"\d+(?:[.,]\d+)?"

_QUALITATIVE_NORMAL = {
    "отрицательный", "отрицательно", "отр", "отр.", "не обнаружено",
    "не обнаружен", "не обнаружены", "не выявлено", "не выявлен",
    "отсутствует", "норма", "not detected", "negative", "absent",
}
_QUALITATIVE_ABNORMAL = {
    "положительный", "положительно", "полож", "обнаружено", "обнаружен",
    "выявлено", "выявлен", "positive", "detected",
}

_UNIT_ALIASES = {
    "г/л": "g/l",
    "g/l": "g/l",
    "г/дл": "g/dl",
    "g/dl": "g/dl",
    "мг/дл": "mg/dl",
    "mg/dl": "mg/dl",
    "мг/л": "mg/l",
    "mg/l": "mg/l",
    "ммоль/л": "mmol/l",
    "mmol/l": "mmol/l",
    "мкмоль/л": "umol/l",
    "мкмоль/литр": "umol/l",
    "umol/l": "umol/l",
    "моль/л": "mol/l",
    "mol/l": "mol/l",
    "10^9/л": "10^9/l",
    "10*9/л": "10^9/l",
    "10^9/l": "10^9/l",
    "x10^9/л": "10^9/l",
    "×10^9/л": "10^9/l",
    "тыс/мкл": "10^9/l",
    "10^12/л": "10^12/l",
    "10*12/л": "10^12/l",
    "10^12/l": "10^12/l",
    "×10^12/л": "10^12/l",
    "мкл": "ul",
    "ul": "ul",
    "мл": "ml",
    "ml": "ml",
    "сек": "s",
    "сек.": "s",
    "с": "s",
    "мин": "min",
    "мм/ч": "mm/h",
    "мм/час": "mm/h",
    "ммоль": "mmol",
    "ммоль/": "mmol",
    "%": "%",
    "％": "%",
    "процент": "%",
    "фл": "fl",
    "fl": "fl",
    "пг": "pg",
    "pg": "pg",
    "ед/л": "u/l",
    "u/l": "u/l",
    "ме/л": "iu/l",
    "iu/l": "iu/l",
    "нг/мл": "ng/ml",
    "ng/ml": "ng/ml",
    "пг/мл": "pg/ml",
    "pg/ml": "pg/ml",
    "кг/м2": "kg/m2",
    "кг/м²": "kg/m2",
}


@dataclass
class ReferenceRange:
    """Разобранный референсный интервал."""

    kind: str = "unknown"          # range | max | min | exact | qualitative | titer | unknown
    low: Optional[float] = None
    high: Optional[float] = None
    exact: Optional[float] = None
    qualitative_normal: Optional[bool] = None
    raw: str = ""

    def is_empty(self) -> bool:
        return self.kind == "unknown"


def normalize_text(text: object) -> str:
    """Приводит строку к сравнимому виду."""
    if text is None:
        return ""
    value = str(text)
    for dash in ("\u2013", "\u2014", "\u2212", "\u2012"):
        value = value.replace(dash, "-")
    value = value.replace("\u00a0", " ").replace("\u202f", " ")
    return " ".join(value.replace("ё", "е").split()).strip()


_SUPERSCRIPT_DIGITS = {
    "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4",
    "⁵": "5", "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9",
}
_SUPERSCRIPT_RUN = re.compile(r"[⁰¹²³⁴⁵⁶⁷⁸⁹]+")


def _superscript_to_power(text: str) -> str:
    """Превращает надстрочные цифры в степень: «10¹²/л» → «10^12/л».

    В реальных бланках степени печатают именно надстрочными символами,
    поэтому без такой замены единицы вида ``10¹²/л`` не сопоставлялись
    с эталонными «10^12/л».
    """
    return _SUPERSCRIPT_RUN.sub(
        lambda match: "^" + "".join(
            _SUPERSCRIPT_DIGITS[char] for char in match.group(0)
        ),
        text,
    )


def normalize_unit(unit: object) -> str:
    """Канонизирует единицы измерения (г/л ≡ g/l, ×10⁹/л ≡ 10^9/л)."""
    text = normalize_text(unit).lower()
    if not text:
        return ""
    text = _superscript_to_power(text)
    text = text.replace("**", "^").replace("х10", "x10")
    text = re.sub(r"\s+", "", text)
    text = text.replace("×10", "x10")
    if text in _UNIT_ALIASES:
        return _UNIT_ALIASES[text]
    # «10^9/л» в разных начертаниях
    text = re.sub(r"^(?:x)?10\s*[\^*]\s*(\d+)", r"10^\1", text)
    text = text.replace("x10^", "10^")
    if text in _UNIT_ALIASES:
        return _UNIT_ALIASES[text]
    return text


def normalize_number(text: object) -> Optional[float]:
    """Извлекает число из строки, понимая запятую и пробелы-разделители."""
    if text is None:
        return None
    value = normalize_text(text)
    if not value:
        return None
    value = value.replace(",", ".")
    value = re.sub(r"(?<=\d)[\s](?=\d{3}(?!\d))", "", value)
    value = value.replace(" ", "")
    match = re.search(r"[-+]?\d+(?:\.\d+)?", value)
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def parse_value(text: object) -> Tuple[Optional[float], str]:
    """Возвращает (число, оператор), где оператор — '', '<', '>' или '~'.

    Примеры::

        "118"   -> (118.0, "")
        "<5"    -> (5.0, "<")
        "1,2"   -> (1.2, "")
        "отр."  -> (None, "")
    """
    value = normalize_text(text)
    if not value:
        return None, ""
    operator = ""
    if re.search(r"(<|≤|не более|менее|меньше|до)\s*" + _NUMBER, value, re.IGNORECASE):
        operator = "<"
    elif re.search(r"(>|≥|более|больше|не менее)\s*" + _NUMBER, value, re.IGNORECASE):
        operator = ">"
    if "~" in value:
        operator = "~"
    return normalize_number(value), operator


def parse_reference(reference: object) -> ReferenceRange:
    """Разбирает строку референсного интервала."""
    raw = normalize_text(reference)
    result = ReferenceRange(raw=raw)
    if not raw:
        return result

    lowered = raw.lower()

    # Титр вида 1:100 — сравниваем как строку.
    if re.search(r"\d+\s*:\s*\d+", lowered):
        result.kind = "titer"
        return result

    # Качественный признак.
    cleaned = lowered.strip(" .;:")
    if cleaned in _QUALITATIVE_NORMAL:
        result.kind = "qualitative"
        result.qualitative_normal = True
        return result
    if cleaned in _QUALITATIVE_ABNORMAL:
        result.kind = "qualitative"
        result.qualitative_normal = False
        return result

    # Интервал: 120-160, 5 - 10, от 5 до 10.
    match = re.search(
        r"(" + _NUMBER + r")\s*(?:-|до)\s*(" + _NUMBER + r")",
        lowered,
    )
    if match:
        low = normalize_number(match.group(1))
        high = normalize_number(match.group(2))
        if low is not None and high is not None:
            if low > high:
                low, high = high, low
            result.kind = "range"
            result.low = low
            result.high = high
            return result

    # Составные границы («не более», «не менее») проверяем раньше одиночных
    # слов, иначе «не менее 1» разбиралось бы как верхняя граница из-за «менее».
    match = re.search(
        r"(?:не\s+более|не\s+выше|не\s+больше)\s*(" + _NUMBER + r")",
        lowered,
    )
    if match:
        high = normalize_number(match.group(1))
        if high is not None:
            result.kind = "max"
            result.high = high
            return result

    match = re.search(
        r"(?:не\s+менее|не\s+ниже)\s*(" + _NUMBER + r")",
        lowered,
    )
    if match:
        low = normalize_number(match.group(1))
        if low is not None:
            result.kind = "min"
            result.low = low
            return result

    # Верхняя граница.
    match = re.search(
        r"(?:<|≤|до|менее|меньше|ниже)\s*(" + _NUMBER + r")",
        lowered,
    )
    if match:
        high = normalize_number(match.group(1))
        if high is not None:
            result.kind = "max"
            result.high = high
            return result

    # Нижняя граница.
    match = re.search(
        r"(?:>|≥|от|более|больше|выше)\s*(" + _NUMBER + r")",
        lowered,
    )
    if match:
        low = normalize_number(match.group(1))
        if low is not None:
            result.kind = "min"
            result.low = low
            return result

    # Одиночное число — точное значение.
    numbers = re.findall(_NUMBER, lowered)
    if len(numbers) == 1:
        exact = normalize_number(numbers[0])
        if exact is not None:
            result.kind = "exact"
            result.exact = exact
            return result

    return result


def format_number_ru(value: Optional[float], digits: int = 2) -> str:
    """Форматирует число в русской нотации (запятая, без хвостовых нулей).

    ``digits`` — сколько знаков после запятой оставлять максимум.
    """
    if value is None:
        return ""
    text = f"{float(value):.{max(0, int(digits))}f}".rstrip("0").rstrip(".")
    if text in ("", "-"):
        text = "0"
    return text.replace(".", ",")


def format_reference(reference: ReferenceRange) -> str:
    """Готовит референс к печати в отчёте."""
    if reference.kind == "range":
        return f"{format_number_ru(reference.low)}–{format_number_ru(reference.high)}"
    if reference.kind == "max":
        return f"< {format_number_ru(reference.high)}"
    if reference.kind == "min":
        return f"> {format_number_ru(reference.low)}"
    if reference.kind == "exact":
        return format_number_ru(reference.exact)
    if reference.kind == "qualitative":
        return "отрицательный" if reference.qualitative_normal else "положительный"
    return reference.raw


def _qualitative_status(value: str, reference: ReferenceRange) -> Tuple[str, str]:
    cleaned = normalize_text(value).lower().strip(" .;:")
    if not cleaned:
        return STATUS_UNKNOWN, ""
    normal = reference.qualitative_normal
    if cleaned in _QUALITATIVE_NORMAL:
        value_is_normal = True
    elif cleaned in _QUALITATIVE_ABNORMAL:
        value_is_normal = False
    else:
        return STATUS_UNKNOWN, ""
    if normal is None:
        return STATUS_UNKNOWN, ""
    if value_is_normal == normal:
        return STATUS_NORMAL, ""
    return STATUS_OUT, "качественный признак отличается от референса"


def evaluate_value(
    value: object,
    unit: object = "",
    reference: object = "",
) -> Tuple[str, str, Optional[float], str]:
    """Сравнивает значение с референсом.

    Возвращает кортеж ``(статус, примечание, число, оператор)``.
    Статусы — константы ``STATUS_*`` этого модуля.
    """
    parsed = parse_reference(reference)
    number, operator = parse_value(value)

    if parsed.kind == "unknown":
        return STATUS_UNKNOWN, "", number, operator

    if parsed.kind == "qualitative":
        status, note = _qualitative_status(str(value), parsed)
        return status, note, None, operator

    if parsed.kind == "titer":
        left = normalize_text(value).lower().replace(" ", "")
        right = parsed.raw.lower().replace(" ", "")
        if not left:
            return STATUS_UNKNOWN, "", None, operator
        if left == right:
            return STATUS_NORMAL, "", None, operator
        return STATUS_OUT, "титр отличается от референса", None, operator

    if number is None:
        return STATUS_UNKNOWN, "значение не удалось прочитать как число", None, operator

    # Проверка сопоставимости единиц измерения.
    value_unit = normalize_unit(unit)
    reference_unit = _reference_unit(reference)
    if value_unit and reference_unit and value_unit != reference_unit:
        return (
            STATUS_NOT_COMPARABLE,
            f"единицы значения ({unit}) и референса ({reference_unit}) различаются",
            number,
            operator,
        )

    if parsed.kind == "range":
        low, high = parsed.low, parsed.high
        if operator == "<" and low is not None and number >= low:
            return STATUS_NORMAL, "", number, operator
        if operator == ">" and high is not None and number <= high:
            return STATUS_NORMAL, "", number, operator
        if number < low:
            return STATUS_LOW, "", number, operator
        if number > high:
            return STATUS_HIGH, "", number, operator
        return STATUS_NORMAL, "", number, operator

    if parsed.kind == "max":
        if number > parsed.high:
            return STATUS_HIGH, "", number, operator
        return STATUS_NORMAL, "", number, operator

    if parsed.kind == "min":
        if number < parsed.low:
            return STATUS_LOW, "", number, operator
        return STATUS_NORMAL, "", number, operator

    if parsed.kind == "exact":
        tolerance = max(abs(parsed.exact) * 0.001, 1e-9)
        if abs(number - parsed.exact) <= tolerance:
            return STATUS_NORMAL, "", number, operator
        if number < parsed.exact:
            return STATUS_LOW, "", number, operator
        return STATUS_HIGH, "", number, operator

    return STATUS_UNKNOWN, "", number, operator


#: Слова, которые не являются единицами измерения и не должны ими считаться
#: (иначе «до 15» давало бы «единицу» — «до»).
_UNIT_STOPWORDS = {
    "до", "от", "не", "более", "менее", "больше", "меньше", "выше", "ниже",
    "норма", "норме", "нормы", "нормальный", "лет", "года", "год", "мес",
    "месяцев", "дней", "сутки", "недели", "и", "или", "при", "на", "в", "по",
    "для", "общий", "общая", "референс", "реф", "значение", "результат",
    "муж", "жен", "мужчины", "женщины", "взрослые", "дети",
}

#: Единицы без косой черты, которые всё же нужно узнавать.
_UNIT_WORDS = {
    "ммоль", "мкмоль", "моль", "мм", "мкл", "мл", "мг", "мкг", "нг", "пг",
    "фл", "ед", "ме", "тыс", "сек", "мин", "с", "клеток", "копий", "уе",
    "г", "мкед",
}


def _reference_unit(reference: object) -> str:
    """Пытается вытащить единицы измерения из строки референса.

    Из строки удаляются числа-значения (в том числе диапазоны), после чего
    ищется похожий на единицы измерения токен. Числа внутри единиц
    (например, ``10^9/л``) сохраняются.
    """
    text = normalize_text(reference)
    if not text:
        return ""

    cleaned = re.sub(
        r"\d+(?:[.,]\d+)?\s*[-–—]\s*\d+(?:[.,]\d+)?", " ", text
    )
    # Убираем одиночные числа, но не трогаем «10^9» и «10*9».
    cleaned = re.sub(r"(?<![\d^*])\d+(?:[.,]\d+)?(?![\d^*])", " ", cleaned)

    for token in re.split(r"[\s,|;]+", cleaned):
        token = token.strip(" .;:()[]")
        if not token or len(token) > 14:
            continue

        lowered = token.lower()
        if lowered in _UNIT_STOPWORDS:
            continue

        candidate = normalize_unit(lowered)
        if not candidate:
            continue

        alias = _UNIT_ALIASES.get(candidate)
        if alias:
            return alias
        if candidate in _UNIT_ALIASES.values():
            return candidate

        # Единица со слэшем или степенью обязана содержать букву или цифру:
        # иначе голая «/» из записи «130,0-160,0 / 120,0-140,0» (мужской и
        # женский интервалы) принималась за единицу измерения и ломала
        # сравнение значений.
        has_alnum = bool(re.search(r"[0-9a-zа-яё]", candidate))
        if has_alnum and ("/" in candidate or "%" in candidate or "^" in candidate):
            return candidate
        if any("a" <= char <= "z" or char == "µ" for char in candidate):
            return candidate
        if lowered in _UNIT_WORDS:
            return candidate

    return ""


def status_rank(status: str) -> int:
    """Ранг «серьёзности» статуса для сводки по показателю."""
    order = {
        STATUS_NORMAL: 0,
        STATUS_UNKNOWN: 1,
        STATUS_NOT_COMPARABLE: 2,
        STATUS_OUT: 3,
        STATUS_LOW: 4,
        STATUS_HIGH: 4,
    }
    return order.get(status, 1)


def worst_status(statuses) -> str:
    """Возвращает самый «серьёзный» статус из списка."""
    known = [status for status in statuses if status and status != STATUS_UNKNOWN]
    if not known:
        return STATUS_UNKNOWN
    return max(known, key=status_rank)


def is_known_status(status: str) -> bool:
    """True, если статус содержателен (значение удалось сравнить).

    «Не определено» и пустая строка не считаются известным статусом:
    иначе один нечитаемый показатель «обнулял» бы статус всей группы.
    """
    return status in (STATUS_NORMAL, STATUS_LOW, STATUS_HIGH, STATUS_OUT,
                      STATUS_NOT_COMPARABLE)


def is_deviation(status: str) -> bool:
    return status in DEVIATION_STATUSES
