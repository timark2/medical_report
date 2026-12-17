"""Тесты конфигурации и вспомогательных функций обработки изображений."""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:  # поддержка запуска и как tests.test_x, и как отдельного файла
    from tests.helpers import temp_dir
except ImportError:  # pragma: no cover
    from helpers import temp_dir

from PIL import Image  # noqa: E402

from core.config import AppConfig, load_config  # noqa: E402
from core.vision import (  # noqa: E402
    EmptyModelAnswer,
    OllamaUnavailable,
    VisionAnalyzer,
    _extract_metrics,
    build_prompt,
    coerce_result,
    extract_json,
    normalize_date,
)


class ConfigTest(unittest.TestCase):

    def test_defaults(self):
        config = AppConfig()
        self.assertTrue(config.model)
        self.assertGreater(config.num_ctx, 0)
        self.assertIn("/api/chat", config.chat_url)
        self.assertIn("/api/tags", config.tags_url)

    def test_env_override(self):
        config = AppConfig().apply_env({
            "MEDREPORT_MODEL": "qwen3.5:9b",
            "MEDREPORT_NUM_CTX": "16384",
            "MEDREPORT_TEMPERATURE": "0.2",
            "MEDREPORT_SAVE_RAW_ANSWERS": "false",
            "MEDREPORT_UNKNOWN_PARAM": "ignored",
        })
        self.assertEqual(config.model, "qwen3.5:9b")
        self.assertEqual(config.num_ctx, 16384)
        self.assertAlmostEqual(config.temperature, 0.2)
        self.assertFalse(config.save_raw_answers)

    def test_env_bad_value_keeps_default(self):
        config = AppConfig()
        config.apply_env({"MEDREPORT_NUM_CTX": "не число"})
        self.assertEqual(config.num_ctx, AppConfig().num_ctx)

    def test_optional_bool_from_env(self):
        # think: Optional[bool] — строка "true" должна стать True, а не "true".
        config = AppConfig()
        self.assertIs(config.think, False)      # рассуждения отключены по умолчанию
        config.apply_env({"MEDREPORT_THINK": "true"})
        self.assertIs(config.think, True)
        config.apply_env({"MEDREPORT_THINK": "false"})
        self.assertIs(config.think, False)

    def test_env_int_stays_int(self):
        config = AppConfig()
        config.apply_env({"MEDREPORT_NUM_CTX": "1"})
        self.assertEqual(config.num_ctx, 1)
        self.assertIsInstance(config.num_ctx, int)

    def test_roundtrip(self):
        with temp_dir() as folder:
            path = Path(folder) / "config.json"
            config = AppConfig()
            config.model = "qwen3-vl:8b-instruct"
            config.strip_height = 900
            config.save(path)

            restored = load_config(path)
            self.assertEqual(restored.model, "qwen3-vl:8b-instruct")
            self.assertEqual(restored.strip_height, 900)

    def test_unknown_keys_ignored(self):
        with temp_dir() as folder:
            path = Path(folder) / "config.json"
            path.write_text('{"model": "m1", "неизвестно": 1}', encoding="utf-8")
            config = load_config(path)
            self.assertEqual(config.model, "m1")

    def test_warnings(self):
        config = AppConfig()
        self.assertEqual(config.warnings(), [])
        config.strip_overlap = config.strip_height
        self.assertTrue(config.warnings())

    def test_dirs_created(self):
        with temp_dir() as folder:
            config = AppConfig(data_dir=folder)
            config.ensure_dirs()
            self.assertTrue(config.reports_dir.exists())
            self.assertTrue(config.logs_dir.exists())


class ExtractJsonTest(unittest.TestCase):

    def test_plain(self):
        self.assertEqual(extract_json('{"rows": []}'), {"rows": []})

    def test_markdown_fence(self):
        self.assertEqual(extract_json('```json\n{"rows": []}\n```'), {"rows": []})

    def test_text_around(self):
        answer = 'Вот результат:\n{"rows": [{"name": "Гемоглобин"}]}\nГотово.'
        self.assertEqual(
            extract_json(answer)["rows"][0]["name"], "Гемоглобин"
        )

    def test_braces_inside_string(self):
        answer = '{"rows": [{"name": "A {B} C", "value": "1"}]}'
        self.assertEqual(extract_json(answer)["rows"][0]["name"], "A {B} C")

    def test_garbage_raises(self):
        for bad in ("", "   ", "извините, не могу прочитать", None):
            with self.assertRaises(ValueError):
                extract_json(bad)


class CoerceResultTest(unittest.TestCase):

    def test_normalizes_fields(self):
        result = coerce_result({
            "document_type": "Общий анализ крови",
            "date": "2026-03-12",
            "rows": [
                {"name": " Гемоглобин ", "value": 118, "unit": "г/л",
                 "reference": "120-160", "extra": "игнор"},
                {"name": "", "value": "1"},
                "мусор",
            ],
        })
        self.assertEqual(result["document_type"], "Общий анализ крови")
        self.assertEqual(len(result["rows"]), 1)
        self.assertEqual(result["rows"][0]["name"], "Гемоглобин")
        self.assertEqual(result["rows"][0]["value"], "118")
        self.assertEqual(result["rows"][0]["unit"], "г/л")

    def test_missing_rows_raises(self):
        with self.assertRaises(ValueError):
            coerce_result({"document_type": "x"})

    def test_accepts_values_key(self):
        result = coerce_result({"values": [{"name": "Гематокрит", "value": "40"}]})
        self.assertEqual(result["rows"][0]["name"], "Гематокрит")


class NormalizeDateTest(unittest.TestCase):

    def test_common_formats(self):
        self.assertEqual(normalize_date("12.03.2026"), "12.03.2026")
        self.assertEqual(normalize_date("12/03/2026"), "12.03.2026")
        self.assertEqual(normalize_date("2026-03-12"), "12.03.2026")
        self.assertEqual(normalize_date("5.3.26"), "05.03.2026")
        self.assertEqual(normalize_date("Дата: 12.03.2026 г."), "12.03.2026")

    def test_invalid(self):
        for bad in ("", None, "нет даты", "32.13.2026", "2026-13-40"):
            self.assertEqual(normalize_date(bad), "", bad)


class PromptTest(unittest.TestCase):

    def test_contains_fragment_info(self):
        prompt = build_prompt(2, 3, 1, 4)
        self.assertIn("фрагмент 1 из 4", prompt)
        self.assertIn("документа 2 из 3", prompt)
        self.assertIn('"rows"', prompt)

    def test_schema_requires_metadata(self):
        # Регресс: небольшая модель пропускала название и дату документа,
        # поэтому поля метаданных объявлены обязательными.
        from core.vision import RESPONSE_SCHEMA
        self.assertEqual(
            set(RESPONSE_SCHEMA["required"]),
            {"rows", "document_type", "title", "date"},
        )


class PayloadTest(unittest.TestCase):

    def test_schema_on_first_attempt_and_json_on_retry(self):
        analyzer = VisionAnalyzer(config=make_config())
        first = analyzer._build_payload("base64", "промпт", attempt=0)
        retry = analyzer._build_payload("base64", "промпт", attempt=1)
        self.assertIsInstance(first["format"], dict)
        self.assertEqual(retry["format"], "json")

    def test_think_is_disabled_by_default(self):
        # «Думающие» модели иначе тратят весь num_predict на рассуждения
        # и возвращают пустой ответ (проверено на qwen3.5:9b).
        analyzer = VisionAnalyzer(config=make_config())
        payload = analyzer._build_payload("base64", "промпт", attempt=0)
        self.assertIs(payload["think"], False)

    def test_think_can_be_omitted(self):
        analyzer = VisionAnalyzer(config=make_config(think=None))
        payload = analyzer._build_payload("base64", "промпт", attempt=0)
        self.assertNotIn("think", payload)

    def test_num_ctx_and_keep_alive_are_sent(self):
        analyzer = VisionAnalyzer(config=make_config(num_ctx=4096))
        payload = analyzer._build_payload("base64", "промпт", attempt=0)
        self.assertEqual(payload["options"]["num_ctx"], 4096)
        self.assertIn("keep_alive", payload)


def make_config(**kwargs):
    defaults = dict(
        strip_height=300,
        min_strip_height=100,
        strip_overlap=50,
        blank_threshold=245,
        blank_min_run=5,
        enhance_images=False,
        save_raw_answers=False,
        max_width=1000,
    )
    defaults.update(kwargs)
    return AppConfig(**defaults)


class StripSplittingTest(unittest.TestCase):
    """Нарезка должна попадать в пустые полосы, а не резать строки таблицы."""

    def _analyzer(self, **kwargs):
        return VisionAnalyzer(config=make_config(**kwargs))

    def test_splits_on_blank_bands_without_loss(self):
        image = Image.new("RGB", (300, 1000), "white")
        for top, bottom in ((100, 160), (400, 460), (700, 760)):
            for y in range(top, bottom):
                for x in range(20, 280, 10):
                    image.putpixel((x, y), (0, 0, 0))

        analyzer = self._analyzer()
        strips = analyzer._split_into_strips(image)

        self.assertGreaterEqual(len(strips), 3)
        self.assertEqual(sum(strip.height for strip in strips), image.height)

        # Каждая граница фрагмента обязана попадать в белую строку.
        offset = 0
        for strip in strips[:-1]:
            offset += strip.height
            row = image.crop((0, offset, image.width, offset + 1))
            self.assertEqual(row.getextrema(), ((255, 255), (255, 255), (255, 255)),
                             f"граница {offset} разрезала текст")

        self.assertEqual(analyzer.stats.get("fallback_cuts", 0), 0)

    def test_height_is_not_downscaled(self):
        image = Image.new("RGB", (2000, 1800), "white")
        analyzer = self._analyzer(max_width=800)
        prepared, info = analyzer._prepare_for_model(image)
        self.assertEqual(prepared.width, 800)
        self.assertEqual(prepared.height, 720)   # пропорционально, не 2600-лимит
        self.assertEqual(info["original_size"], [2000, 1800])

    def test_fallback_when_no_blank_rows(self):
        image = Image.new("RGB", (300, 1000), "black")
        analyzer = self._analyzer()
        strips = analyzer._split_into_strips(image)
        self.assertGreaterEqual(len(strips), 2)
        self.assertGreater(analyzer.stats.get("fallback_cuts", 0), 0)

    def test_short_document_is_single_strip(self):
        image = Image.new("RGB", (300, 200), "white")
        analyzer = self._analyzer()
        strips = analyzer._split_into_strips(image)
        self.assertEqual(len(strips), 1)
        self.assertEqual(strips[0].size, image.size)


ANSWER = (
    '{"document_type": "Общий анализ крови", "title": "Общий анализ крови",'
    ' "date": "12.03.2026", "rows": [{"name": "Гемоглобин", "value": "118",'
    ' "unit": "г/л", "reference": "120-160"}]}'
)

METRICS = {
    "eval_count": 120,
    "eval_seconds": 4.0,
    "prompt_eval_count": 1500,
    "prompt_eval_seconds": 21.0,
    "load_seconds": 30.0,
    "total_seconds": 35.0,
}


class TimeoutHandlingTest(unittest.TestCase):
    """Медленная модель не должна «убивать» весь анализ.

    Реальный случай: qwen3.5:9b на 8 ГБ VRAM считает фрагмент дольше
    таймаута. Раньше это прерывало обработку всех документов.
    """

    class TimeoutOnce(VisionAnalyzer):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.calls = 0

        def _request(self, payload):
            self.calls += 1
            if self.calls == 1:
                raise OllamaUnavailable("таймаут", retryable=True)
            return ANSWER, dict(METRICS)

    class AlwaysTimeout(VisionAnalyzer):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.calls = 0

        def _request(self, payload):
            self.calls += 1
            raise OllamaUnavailable("таймаут", retryable=True)

    class NoServer(VisionAnalyzer):
        def _request(self, payload):
            raise OllamaUnavailable("нет соединения с Ollama")

    def _image(self):
        return Image.new("RGB", (200, 200), "white")

    def test_timeout_is_retried_on_smaller_image(self):
        analyzer = self.TimeoutOnce(config=make_config(max_retries=2))
        result, rows = analyzer._analyze_strip(
            self._image(), 1, 1, 1, 1, "scan.png"
        )
        self.assertEqual(analyzer.calls, 2)          # повтор состоялся
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["value"], "118")
        self.assertEqual(analyzer.stats["errors"], [])
        # Метрики производительности попадают в статистику.
        self.assertEqual(analyzer.stats["tokens"], 120)
        self.assertAlmostEqual(analyzer.stats["eval_seconds"], 4.0)
        self.assertAlmostEqual(analyzer.stats["load_seconds"], 30.0)
        # Отдельно копится время «просмотра» изображения — главный тормоз.
        self.assertEqual(analyzer.stats["prompt_tokens"], 1500)
        self.assertAlmostEqual(analyzer.stats["prompt_eval_seconds"], 21.0)

    def test_permanent_timeout_records_error_and_continues(self):
        analyzer = self.AlwaysTimeout(config=make_config(max_retries=2))
        result, rows = analyzer._analyze_strip(
            self._image(), 1, 1, 1, 1, "scan.png"
        )
        self.assertEqual(rows, [])
        self.assertTrue(analyzer.stats["errors"])
        self.assertIn("таймаут", analyzer.stats["errors"][0])

    def test_connection_error_is_fatal(self):
        analyzer = self.NoServer(config=make_config())
        with self.assertRaises(OllamaUnavailable):
            analyzer._analyze_strip(self._image(), 1, 1, 1, 1, "scan.png")

    def test_request_timeout_default_has_margin(self):
        self.assertGreaterEqual(AppConfig().request_timeout, 600)

    def test_metrics_extraction(self):
        metrics = _extract_metrics({
            "eval_count": 50,
            "prompt_eval_count": 1500,
            "eval_duration": 1_500_000_000,
            "load_duration": 2_000_000_000,
        })
        self.assertEqual(metrics["eval_count"], 50)
        self.assertAlmostEqual(metrics["eval_seconds"], 1.5)
        self.assertAlmostEqual(metrics["load_seconds"], 2.0)


class FakeResponse:
    def __init__(self, payload, status_code: int = 200):
        self._payload = payload
        self.status_code = status_code
        self.text = ""

    def json(self):
        return self._payload


class RequestDiagnosticsTest(unittest.TestCase):
    """Разбор ответов, из которых непонятно, почему нет данных."""

    def _analyzer(self, **kwargs):
        return VisionAnalyzer(config=make_config(**kwargs))

    def test_thinking_only_answer_gives_actionable_error(self):
        payload = {
            "message": {"content": "", "thinking": "размышления " * 50},
            "done_reason": "length",
            "eval_count": 2048,
        }
        analyzer = self._analyzer()
        with mock.patch("core.vision.requests.post",
                        return_value=FakeResponse(payload)):
            with self.assertRaises(EmptyModelAnswer) as context:
                analyzer._request({"model": "x"})

        message = str(context.exception)
        self.assertIn("рассужден", message)
        self.assertIn("think", message)

    def test_empty_answer_without_thinking_is_retryable_error(self):
        payload = {"message": {"content": "", "thinking": ""}, "done_reason": "stop"}
        analyzer = self._analyzer()
        with mock.patch("core.vision.requests.post",
                        return_value=FakeResponse(payload)):
            with self.assertRaises(RuntimeError) as context:
                analyzer._request({"model": "x"})
        self.assertNotIsInstance(context.exception, EmptyModelAnswer)

    def test_metrics_carry_done_reason_and_thinking(self):
        payload = {
            "message": {"content": '{"rows": []}', "thinking": "коротко"},
            "done_reason": "stop",
            "eval_count": 7,
            "eval_duration": 1_000_000_000,
        }
        analyzer = self._analyzer()
        with mock.patch("core.vision.requests.post",
                        return_value=FakeResponse(payload)):
            content, metrics = analyzer._request({"model": "x"})

        self.assertEqual(content, '{"rows": []}')
        self.assertEqual(metrics["done_reason"], "stop")
        self.assertEqual(metrics["thinking_chars"], 7)
        self.assertEqual(metrics["thinking_head"], "коротко")

    def test_empty_answer_is_not_retried(self):
        analyzer = self.EmptyAnswerAnalyzer(config=make_config(max_retries=2))
        result, rows = analyzer._analyze_strip(
            Image.new("RGB", (200, 200), "white"), 1, 1, 1, 1, "scan.png"
        )
        self.assertEqual(analyzer.calls, 1)     # повторов нет: смысла не имеет
        self.assertEqual(rows, [])
        self.assertTrue(analyzer.stats["errors"])

    class EmptyAnswerAnalyzer(VisionAnalyzer):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.calls = 0

        def _request(self, payload):
            self.calls += 1
            raise EmptyModelAnswer("всё ушло в рассуждения")

    def test_truncated_answer_hints_at_num_predict(self):
        class Truncated(VisionAnalyzer):
            def __init__(self, **kwargs):
                super().__init__(**kwargs)
                self.calls = 0

            def _request(self, payload):
                self.calls += 1
                return '{"rows": [{"name": "Гемоглобин"', {
                    "done_reason": "length", "eval_count": 2048,
                }

        analyzer = Truncated(config=make_config(max_retries=1))
        result, rows = analyzer._analyze_strip(
            Image.new("RGB", (200, 200), "white"), 1, 1, 1, 1, "scan.png"
        )
        self.assertEqual(rows, [])
        self.assertTrue(analyzer.stats["errors"])
        self.assertIn("num_predict", analyzer.stats["errors"][0])


if __name__ == "__main__":
    unittest.main()
