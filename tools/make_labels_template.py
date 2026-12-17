"""CLI: создание шаблона разметки для датасета.

Пример::

    python tools/make_labels_template.py --data dataset --out dataset\\labels.csv

Скрипт создаёт CSV с колонками:

``image;indicator;value;unit;reference;date;status``

На каждое изображение добавляется одна пустая строка — дальше нужно вписать
эталонные показатели (по строке на показатель). Колонка ``status``
необязательна: если её заполнить (норма/ниже/выше), оценка будет считать
и точность определения отклонений.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.evaluation import write_labels_template  # noqa: E402

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Создать шаблон CSV-разметки для датасета."
    )
    parser.add_argument("--data", required=True, type=Path,
                        help="каталог с изображениями")
    parser.add_argument("--out", required=True, type=Path,
                        help="путь к создаваемому CSV")
    parser.add_argument("--append", action="store_true",
                        help="дописать изображения в существующий файл")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)

    if not args.data.exists():
        print(f"Каталог не найден: {args.data}")
        return 2

    images = sorted(
        path.name
        for path in args.data.rglob("*")
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
    )
    if not images:
        print(f"В каталоге {args.data} не найдено изображений.")
        return 2

    existing: list = []
    if args.append and args.out.exists():
        existing = [
            line.split(";")[0].strip().strip('"')
            for line in args.out.read_text(encoding="utf-8-sig").splitlines()[1:]
            if line.strip()
        ]

    new_images = [name for name in images if name not in existing]
    if args.append and args.out.exists():
        with args.out.open("a", encoding="utf-8-sig", newline="") as file:
            for name in new_images:
                file.write(f"{name};;;;;;\n")
    else:
        write_labels_template(images, args.out)

    print(
        f"Готово: {args.out} "
        f"(изображений: {len(new_images) if args.append else len(images)})"
    )
    print("Впишите эталонные показатели — по строке на показатель.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
