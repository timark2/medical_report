"""CLI: оценка качества распознавания на размеченном датасете.

Пример запуска (из корня проекта)::

    python tools/evaluate.py --data dataset --labels dataset\\labels.csv ^
        --models qwen2.5vl:3b,qwen3-vl:8b-instruct --out results

Скрипт прогоняет каждый документ датасета через выбранные модели,
сравнивает результат с эталонной разметкой и сохраняет:

* ``results/<модель>/rows.csv`` — построчное сравнение;
* ``results/<модель>/metrics.json`` — метрики;
* ``results/report.md`` — сводная таблица по всем моделям (для диплома).
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
import time
from pathlib import Path
from typing import Dict, List, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.analysis import enrich  # noqa: E402
from core.config import load_config  # noqa: E402
from core.evaluation import (  # noqa: E402
    ImageResult,
    aggregate,
    comparison_table,
    compare_rows,
    read_labels,
)
from core.logging_setup import setup_logging  # noqa: E402
from core.parser import MedicalParser  # noqa: E402
from core.vision import VisionAnalyzer, check_ollama  # noqa: E402

_LOG = logging.getLogger("medreport.evaluate")

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Оценка точности распознавания медицинских документов."
    )
    parser.add_argument("--data", required=True, type=Path,
                        help="каталог с изображениями датасета")
    parser.add_argument("--labels", required=True, type=Path,
                        help="CSV с эталонной разметкой")
    parser.add_argument("--out", type=Path, default=PROJECT_ROOT / "results",
                        help="каталог для результатов (по умолчанию ./results)")
    parser.add_argument("--models", type=str, default="",
                        help="список моделей через запятую: m1,m2 (по умолчанию из config.json)")
    parser.add_argument("--config", type=Path, default=None,
                        help="путь к config.json")
    parser.add_argument("--limit", type=int, default=0,
                        help="ограничить число изображений (0 — все)")
    parser.add_argument("--value-tolerance", type=float, default=0.0,
                        help="допуск при сравнении чисел (по умолчанию точное совпадение)")
    parser.add_argument("--quiet", action="store_true", help="меньше вывода")
    return parser.parse_args(argv)


def collect_images(data_dir: Path, labels: Dict[str, List], limit: int = 0) -> List[Path]:
    """Отбирает изображения, для которых есть разметка."""
    found: List[Path] = []
    for name in labels:
        candidate = data_dir / name
        if candidate.exists():
            found.append(candidate)
            continue
        matches = [
            path for path in data_dir.rglob("*")
            if path.is_file() and path.name == name
        ]
        if matches:
            found.append(matches[0])

    if not found and labels:
        _LOG.warning("Ни одно изображение из разметки не найдено в %s", data_dir)
    if limit:
        found = found[:limit]
    return found


def evaluate_model(
    model: str,
    config,
    images: Sequence[Path],
    labels: Dict[str, List],
    tolerance: float,
    out_dir: Path,
    quiet: bool = False,
) -> Dict[str, object]:
    """Прогоняет датасет через одну модель и возвращает метрики."""
    ok, _, message = check_ollama(
        config.__class__(**{**config.to_dict(), "model": model})
    )
    if not ok:
        _LOG.error("Модель %s недоступна: %s", model, message)
        return {"model": model, "error": message, "results": []}

    analyzer = VisionAnalyzer(config=config, model=model)
    parser = MedicalParser()
    results: List[ImageResult] = []

    for index, image_path in enumerate(images, start=1):
        expected_rows = labels.get(image_path.name, [])
        started = time.perf_counter()
        errors: List[str] = []
        predicted_values = []

        try:
            raw = analyzer.analyze_documents([str(image_path)])
            report = enrich(parser.parse(raw))
            if report.documents:
                predicted_values = report.documents[0].values
            errors = list((raw.get("stats") or {}).get("errors") or [])
        except Exception as error:  # noqa: BLE001 - протокол эксперимента
            errors = [f"{type(error).__name__}: {error}"]

        seconds = time.perf_counter() - started
        compared = compare_rows(predicted_values, expected_rows, tolerance)

        result = ImageResult(
            image=image_path.name,
            model=model,
            seconds=seconds,
            requests=int((analyzer.stats.get("requests") or 0)),
            errors=errors,
            **compared,
        )
        results.append(result)

        if not quiet:
            print(
                f"  [{index}/{len(images)}] {image_path.name}: "
                f"найдено {result.predicted}, эталон {result.expected}, "
                f"значения верны {result.value_ok}/{result.matched}, "
                f"{seconds:.1f} с"
            )

    metrics = aggregate(results)
    metrics["model"] = model

    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "rows.csv").open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(ImageResult(
            image="", model=""
        ).to_dict().keys()), delimiter=";")
        writer.writeheader()
        for result in results:
            row = result.to_dict()
            writer.writerow(row)

    with (out_dir / "metrics.json").open("w", encoding="utf-8") as file:
        json.dump(metrics, file, ensure_ascii=False, indent=2)

    return {"model": model, "metrics": metrics, "results": results}


def print_metrics(model: str, metrics: Dict[str, object]) -> None:
    print(f"\n=== {model} ===")
    for key in (
        "images",
        "expected_rows",
        "predicted_rows",
        "precision",
        "recall",
        "f1",
        "value_accuracy",
        "reference_accuracy",
        "status_accuracy",
        "hallucination_rate",
        "cer_value",
        "seconds_per_image",
    ):
        if key in metrics:
            print(f"  {key:22s} {metrics[key]}")


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    config = load_config(args.config)
    setup_logging(config)

    labels = read_labels(args.labels)
    images = collect_images(args.data, labels, args.limit)
    if not images:
        print("Не найдено изображений с разметкой. Проверьте --data и --labels.")
        return 2

    models = [item.strip() for item in args.models.split(",") if item.strip()]
    if not models:
        models = [config.model]

    print(f"Изображений: {len(images)}; модели: {', '.join(models)}")

    metrics_by_model: Dict[str, Dict[str, object]] = {}
    for model in models:
        print(f"\nПрогон модели {model}…")
        outcome = evaluate_model(
            model=model,
            config=config,
            images=images,
            labels=labels,
            tolerance=args.value_tolerance,
            out_dir=args.out / _safe_name(model),
            quiet=args.quiet,
        )
        if "error" in outcome:
            print(f"  пропущено: {outcome['error']}")
            continue
        metrics = outcome["metrics"]
        metrics_by_model[model] = metrics
        print_metrics(model, metrics)

    if not metrics_by_model:
        print("\nНи одну модель не удалось оценить.")
        return 3

    args.out.mkdir(parents=True, exist_ok=True)
    table = comparison_table(metrics_by_model)
    report_path = args.out / "report.md"
    with report_path.open("w", encoding="utf-8") as file:
        file.write("# Оценка качества распознавания\n\n")
        file.write(f"Изображений: {len(images)}\n\n")
        file.write(table + "\n")

    print("\nСводная таблица:\n")
    print(table)
    print(f"\nРезультаты сохранены: {args.out}")
    return 0


def _safe_name(model: str) -> str:
    return "".join(char if char.isalnum() or char in "-_." else "_" for char in model)


if __name__ == "__main__":
    sys.exit(main())
