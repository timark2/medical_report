"""Тесты кэша результатов распознавания."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:  # поддержка запуска и как tests.test_x, и как отдельного файла
    from tests.helpers import temp_dir
except ImportError:  # pragma: no cover
    from helpers import temp_dir

from PIL import Image  # noqa: E402

from core.cache import ResultCache  # noqa: E402
from core.config import AppConfig  # noqa: E402
from core.vision import VisionAnalyzer  # noqa: E402

DOCUMENT = {
    "document_type": "Общий анализ крови",
    "title": "Общий анализ крови",
    "date": "12.03.2026",
    "source_path": "scan.png",
    "values": [
        {"name": "Гемоглобин", "value": "118", "unit": "г/л",
         "reference": "120-160", "status": ""}
    ],
}


def cache_config(folder, **kwargs) -> AppConfig:
    defaults = dict(
        data_dir=str(folder),
        use_cache=True,
        save_raw_answers=False,
        model="test-model",
    )
    defaults.update(kwargs)
    return AppConfig(**defaults)


def make_image(folder: Path, name: str = "scan.png", color: str = "white") -> Path:
    path = folder / name
    Image.new("RGB", (60, 60), color).save(path)
    return path


class ResultCacheTest(unittest.TestCase):

    def test_roundtrip(self):
        with temp_dir() as folder:
            image = make_image(folder)
            cache = ResultCache(cache_config(folder))
            self.assertIsNone(cache.get(image))
            cache.put(image, DOCUMENT)
            self.assertEqual(cache.get(image), DOCUMENT)

    def test_different_file_is_a_miss(self):
        with temp_dir() as folder:
            first = make_image(folder, "a.png", "white")
            second = make_image(folder, "b.png", "black")
            cache = ResultCache(cache_config(folder))
            cache.put(first, DOCUMENT)
            self.assertIsNone(cache.get(second))

    def test_changed_settings_invalidate(self):
        with temp_dir() as folder:
            image = make_image(folder)
            ResultCache(cache_config(folder)).put(image, DOCUMENT)

            for changed in (
                {"strip_height": 700},
                {"max_width": 900},
                {"num_ctx": 4096},
                {"model": "другая-модель"},
                {"think": True},
                {"think": None},
                {"enhance_images": False},
            ):
                cache = ResultCache(cache_config(folder, **changed))
                self.assertIsNone(
                    cache.get(image), f"кэш не должен совпасть при {changed}"
                )

    def test_same_content_different_name_hits(self):
        with temp_dir() as folder:
            first = make_image(folder, "one.png")
            second = make_image(folder, "two.png")   # то же содержимое
            cache = ResultCache(cache_config(folder))
            cache.put(first, DOCUMENT)
            self.assertEqual(cache.get(second), DOCUMENT)

    def test_disabled_cache(self):
        with temp_dir() as folder:
            image = make_image(folder)
            cache = ResultCache(cache_config(folder, use_cache=False))
            self.assertFalse(cache.enabled)
            cache.put(image, DOCUMENT)
            self.assertIsNone(cache.get(image))

    def test_corrupted_entry_is_ignored(self):
        with temp_dir() as folder:
            image = make_image(folder)
            config = cache_config(folder)
            cache = ResultCache(config)
            cache.put(image, DOCUMENT)
            key = cache.key_for(image)
            (cache.directory / f"{key}.json").write_text("{это не json",
                                                         encoding="utf-8")
            self.assertIsNone(cache.get(image))

    def test_clear(self):
        with temp_dir() as folder:
            image = make_image(folder)
            cache = ResultCache(cache_config(folder))
            cache.put(image, DOCUMENT)
            self.assertEqual(cache.clear(), 1)
            self.assertIsNone(cache.get(image))

    def test_metadata_written(self):
        with temp_dir() as folder:
            image = make_image(folder)
            cache = ResultCache(cache_config(folder))
            cache.put(image, DOCUMENT)
            payload = json.loads(
                (cache.directory / f"{cache.key_for(image)}.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(payload["model"], "test-model")
            self.assertIn("version", payload)


class CacheInPipelineTest(unittest.TestCase):
    """Повторный прогон не должен обращаться к модели."""

    class CountingAnalyzer(VisionAnalyzer):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.calls = 0

        def _analyze_one_document(self, image_path, document_number,
                                  total_documents, progress_cb=None):
            self.calls += 1
            return dict(DOCUMENT, source_path=str(image_path))

    def test_second_run_is_served_from_cache(self):
        with temp_dir() as folder:
            image = make_image(folder)
            config = cache_config(folder)

            first = self.CountingAnalyzer(config=config)
            first.analyze_documents([str(image)])
            self.assertEqual(first.calls, 1)
            self.assertEqual(first.stats["cache_hits"], 0)

            second = self.CountingAnalyzer(config=config)
            result = second.analyze_documents([str(image)])
            self.assertEqual(second.calls, 0)
            self.assertEqual(second.stats["cache_hits"], 1)
            self.assertEqual(
                result["documents"][0]["values"][0]["value"], "118"
            )
            self.assertEqual(result["stats"]["requests"], 0)

    def test_changed_model_calls_model_again(self):
        with temp_dir() as folder:
            image = make_image(folder)
            self.CountingAnalyzer(
                config=cache_config(folder)
            ).analyze_documents([str(image)])

            other = self.CountingAnalyzer(config=cache_config(folder, model="иная"))
            other.analyze_documents([str(image)])
            self.assertEqual(other.calls, 1)
            self.assertEqual(other.stats["cache_hits"], 0)

    def test_progress_reported_for_cached_document(self):
        with temp_dir() as folder:
            image = make_image(folder)
            config = cache_config(folder)
            self.CountingAnalyzer(config=config).analyze_documents([str(image)])

            events = []
            analyzer = self.CountingAnalyzer(config=config)
            analyzer.analyze_documents(
                [str(image)],
                progress_cb=lambda percent, message: events.append(percent),
            )
            self.assertTrue(events)
            self.assertEqual(events[-1], 100)


if __name__ == "__main__":
    unittest.main()
