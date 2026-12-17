"""Замер влияния параметров на скорость и точность распознавания.

Инструмент для экспериментальной главы: генерирует синтетический бланк
«Общий анализ крови» с известными значениями, прогоняет его через модель с
разными параметрами подготовки изображения и печатает таблицу
«время / prefill / токены / точность».

Запуск::

    python tools/speed_matrix.py qwen2.5vl:3b
    python tools/speed_matrix.py qwen3.5:9b --variants 2

Результат сохраняется в ``speed_results_<модель>.md`` и может быть перенесён
в пояснительную записку как есть.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from core.analysis import enrich  # noqa: E402
from core.config import AppConfig  # noqa: E402
from core.evaluation import LabelRow, compare_rows  # noqa: E402
from core.parser import MedicalParser  # noqa: E402
from core.vision import VisionAnalyzer  # noqa: E402

#: Эталонные строки бланка: название, значение, единицы, референс.
GROUND_TRUTH: List[Tuple[str, str, str, str]] = [
    ("Гемоглобин (HGB)", "118", "г/л", "120-160"),
    ("Эритроциты (RBC)", "4,1", "10^12/л", "3,8-5,1"),
    ("Гематокрит (HCT)", "36", "%", "36-48"),
    ("Тромбоциты (PLT)", "250", "10^9/л", "180-320"),
    ("Лейкоциты (WBC)", "9,8", "10^9/л", "4,0-9,0"),
    ("СОЭ", "18", "мм/ч", "до 15"),
    ("Ферритин", "12", "нг/мл", "15-150"),
    ("Средний объём эритроцита (MCV)", "82", "фл", "80-100"),
]

VARIANTS: List[Tuple[str, Dict[str, int]]] = [
    ("baseline: 1600px / 1100", {"max_width": 1600, "strip_height": 1100}),
    ("1400px / 1100", {"max_width": 1400, "strip_height": 1100}),
    ("1100px / 1100", {"max_width": 1100, "strip_height": 1100}),
    ("900px / 1100", {"max_width": 900, "strip_height": 1100}),
    ("1600px / 2600 (одним фрагментом)", {"max_width": 1600, "strip_height": 2600}),
    ("1600px / 700 (мелкими фрагментами)", {"max_width": 1600, "strip_height": 700}),
]

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\arial.ttf",
    r"C:\Windows\Fonts\segoeui.ttf",
    r"C:\Windows\Fonts\calibri.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def load_font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    raise RuntimeError("Не найден шрифт с поддержкой кириллицы")


def build_blank(path: Path) -> Path:
    """Рисует бланк анализа, похожий на реальный (A4 при 150 dpi)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    width, height = 1240, 1754
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)

    title_font = load_font(34)
    head_font = load_font(24)
    text_font = load_font(22)
    small_font = load_font(19)

    draw.text((80, 70), "ООО «Городская лаборатория»", font=small_font, fill="black")
    draw.text((80, 105), "ОБЩИЙ АНАЛИЗ КРОВИ", font=title_font, fill="black")
    draw.text((80, 160), "Пациент: Иванов И.И., 1985 г.р.", font=text_font, fill="black")
    draw.text((80, 195), "Дата: 12.03.2026", font=text_font, fill="black")

    top = 270
    columns = [(80, "Показатель"), (700, "Результат"), (870, "Ед."), (990, "Референс")]
    draw.line([(80, top), (1160, top)], fill="black", width=2)

    y = top + 14
    for x, label in columns:
        draw.text((x, y), label, font=head_font, fill="black")
    y += 40
    draw.line([(80, y), (1160, y)], fill="black", width=2)
    y += 14

    for name, value, unit, reference in GROUND_TRUTH:
        draw.text((80, y), name, font=text_font, fill="black")
        draw.text((700, y), value, font=text_font, fill="black")
        draw.text((870, y), unit, font=text_font, fill="black")
        draw.text((990, y), reference, font=text_font, fill="black")
        y += 46
        draw.line([(80, y - 10), (1160, y - 10)], fill=(200, 200, 200), width=1)

    draw.text((80, y + 40), "Врач: Петрова А.С.", font=text_font, fill="black")
    image.save(path)
    return path


def run_variant(blank: Path, expected: Sequence[LabelRow], model: str,
                label: str, params: Dict[str, int], out_dir: Path) -> Dict[str, object]:
    """Один прогон: анализ бланка + сравнение с эталоном."""
    config = AppConfig(
        model=model,
        data_dir=str(out_dir),
        save_raw_answers=False,
        use_cache=False,
        **params,
    )
    config.ensure_dirs()
    analyzer = VisionAnalyzer(config=config)

    started = time.perf_counter()
    raw = analyzer.analyze_documents([str(blank)])
    seconds = time.perf_counter() - started

    stats = analyzer.stats
    report = enrich(MedicalParser().parse(raw))
    values = report.documents[0].values if report.documents else []
    compared = compare_rows(values, expected)

    prefill = float(stats.get("prompt_eval_seconds") or 0.0)
    generation = float(stats.get("eval_seconds") or 0.0)
    tokens = int(stats.get("tokens") or 0)

    return {
        "label": label,
        "seconds": seconds,
        "load": float(stats.get("load_seconds") or 0.0),
        "strips": stats.get("strips"),
        "prefill": prefill,
        "prompt_tokens": stats.get("prompt_tokens"),
        "generation": generation,
        "tokens": tokens,
        "speed": (tokens / generation) if generation else 0.0,
        "matched": compared["matched"],
        "expected": compared["expected"],
        "value_ok": compared["value_ok"],
        "reference_ok": compared["reference_ok"],
        "cer": compared["cer_value"],
        "errors": len(stats.get("errors") or []),
    }


def render_table(results: Sequence[Dict[str, object]]) -> str:
    header = ("| Вариант | Время, с | Загрузка, с | Фрагм. | Prefill, с | "
              "Токенов входа | Генерация, с | Ток/с | Найдено | Значения | "
              "Референсы | CER |")
    divider = ("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | "
               "--- | --- |")
    lines = [header, divider]
    for item in results:
        lines.append(
            "| {label} | {seconds:.1f} | {load:.1f} | {strips} | {prefill:.1f} | "
            "{prompt_tokens} | {generation:.1f} | {speed:.1f} | "
            "{matched}/{expected} | {value_ok}/{matched} | "
            "{reference_ok}/{matched} | {cer:.3f} |".format(**item)
        )
    return "\n".join(lines)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Замер скорости и точности при разных параметрах изображения."
    )
    parser.add_argument("model", nargs="?", default=None,
                        help="модель Ollama (по умолчанию из config.json)")
    parser.add_argument("--variants", type=int, default=0,
                        help="ограничить число вариантов (0 — все)")
    parser.add_argument("--out", type=Path, default=PROJECT_ROOT,
                        help="каталог для бланка и таблицы результатов")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    config = AppConfig.load()
    model = args.model or config.model
    args.out.mkdir(parents=True, exist_ok=True)

    blank_name = f"blank_{model.replace(':', '_').replace('.', '_')}.png"
    blank = build_blank(args.out / blank_name)
    print(f"Бланк: {blank}")

    expected = [
        LabelRow(image=blank.name, indicator=name, value=value, unit=unit,
                 reference=reference)
        for name, value, unit, reference in GROUND_TRUTH
    ]
    print(f"Модель: {model}; эталон: {len(expected)} показателей")

    variants = VARIANTS[: args.variants] if args.variants else VARIANTS
    data_dir = args.out / "speed_data"

    print("Прогрев (загрузка модели в память)…")
    results = [run_variant(blank, expected, model, "прогрев (с загрузкой модели)",
                           {"max_width": config.max_width,
                            "strip_height": config.strip_height}, data_dir)]
    print(f"  прогрев: {results[0]['seconds']:.1f} с, из них загрузка модели "
          f"{results[0]['load']:.1f} с")

    for label, params in variants:
        print(f"Прогон: {label}…")
        results.append(run_variant(blank, expected, model, label, params, data_dir))

    table = render_table(results)
    print("\n" + table + "\n")

    out_path = args.out / f"speed_results_{model.replace(':', '_').replace('.', '_')}.md"
    out_path.write_text(
        f"# Влияние подготовки изображения на скорость ({model})\n\n"
        f"Бланк: {blank.name}; эталон: {len(expected)} показателей\n\n"
        f"{table}\n",
        encoding="utf-8",
    )
    print(f"Таблица сохранена: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
