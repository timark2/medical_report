"""Вспомогательные функции тестов.

``tempfile.TemporaryDirectory()`` в этом окружении непригоден: песочница
запрещает удалять файлы в системном временном каталоге. Поэтому временные
файлы создаются в подкаталоге проекта ``data/_test_tmp``.
"""

from __future__ import annotations

import shutil
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TMP_ROOT = PROJECT_ROOT / "data" / "_test_tmp"


@contextmanager
def temp_dir() -> Iterator[Path]:
    """Временный каталог внутри проекта, который удаляется после теста."""
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    path = TMP_ROOT / uuid.uuid4().hex[:8]
    path.mkdir(parents=True, exist_ok=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)
