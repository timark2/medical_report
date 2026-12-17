"""Тесты экспорта PDF-отчёта."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.analysis import enrich
from core.models import MedicalDocument, MedicalReport, MedicalValue
from core.pdf_report import export_pdf


class PdfReportTest(unittest.TestCase):
    def test_exports_pdf_with_cyrillic_and_sections(self):
        report = enrich(MedicalReport(documents=[
            MedicalDocument(title="Общий анализ крови", date="12.03.2026", values=[
                MedicalValue(name="Гемоглобин", value="118", unit="г/л", reference="120-160"),
                MedicalValue(name="Гематокрит", value="40", unit="%", reference="36-48"),
            ]),
            MedicalDocument(title="Общий анализ крови", date="15.03.2026", values=[
                MedicalValue(name="Гемоглобин", value="121", unit="г/л", reference="120-160"),
            ]),
        ]))
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.pdf"
            export_pdf(report, output)
            contents = output.read_bytes()
            self.assertTrue(contents.startswith(b"%PDF-"))
            self.assertGreater(len(contents), 1000)

    def test_empty_report_exports_pdf(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "empty.pdf"
            export_pdf(MedicalReport(), output)
            self.assertTrue(output.exists())
            self.assertTrue(output.read_bytes().startswith(b"%PDF-"))


if __name__ == "__main__":
    unittest.main()
