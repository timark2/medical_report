"""PDF-экспорт отчёта MedReport (ReportLab)."""
from __future__ import annotations
import os
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from core.ranges import parse_reference, format_reference

TITLE = "МЕДИЦИНСКИЙ ОТЧЁТ"
DISCLAIMER = ("Отчёт сформирован автоматически по загруженным изображениям. Он носит "
              "информационный характер и не является медицинским заключением. "
              "Результаты необходимо интерпретировать вместе с врачом.")
NAVY = colors.HexColor("#18324B")
PALE_BLUE = colors.HexColor("#EAF2F8")
PALE_RED = colors.HexColor("#FCE8E6")
PALE_YELLOW = colors.HexColor("#FFF4D6")
PALE_GREEN = colors.HexColor("#E6F4EA")
GRID = colors.HexColor("#D7E0E8")
MUTED = colors.HexColor("#526273")


def _register_font():
    candidates = [
        (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\arialbd.ttf"),
        (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\segoeuib.ttf"),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ("/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf", "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"),
        ("/Library/Fonts/Arial.ttf", "/Library/Fonts/Arial Bold.ttf"),
    ]
    for regular, bold in candidates:
        if os.path.isfile(regular):
            try:
                names = pdfmetrics.getRegisteredFontNames()
                if "MedReportFont" not in names:
                    pdfmetrics.registerFont(TTFont("MedReportFont", regular))
                if os.path.isfile(bold) and "MedReportFont-Bold" not in names:
                    pdfmetrics.registerFont(TTFont("MedReportFont-Bold", bold))
                pdfmetrics.registerFontFamily("MedReportFont", normal="MedReportFont",
                    bold="MedReportFont-Bold" if os.path.isfile(bold) else "MedReportFont",
                    italic="MedReportFont", boldItalic="MedReportFont-Bold" if os.path.isfile(bold) else "MedReportFont")
                return "MedReportFont"
            except Exception:
                pass
    raise RuntimeError("Не найден шрифт с поддержкой кириллицы. Установите Arial или DejaVu Sans.")


def _s(value, fallback="—"):
    value = str(value if value is not None else "").strip()
    return value or fallback


def _p(value, style, fallback="—"):
    return Paragraph(escape(_s(value, fallback)).replace("\n", "<br/>").replace("&amp;lt;", "&lt;"), style)


def _reference(value):
    if not value:
        return "—"
    try:
        parsed = parse_reference(value)
        if getattr(parsed, "kind", "unknown") != "unknown":
            return str(format_reference(parsed))
    except Exception:
        pass
    return str(value)


def _status_color(status):
    status = (status or "").lower()
    if any(w in status for w in ("выше", "high", "повыш", "высок", "отклон", "out")):
        return PALE_RED
    if any(w in status for w in ("ниже", "low", "пониж", "низк")):
        return PALE_YELLOW
    if any(w in status for w in ("норма", "normal")):
        return PALE_GREEN
    return colors.white


def _measurement_map(report):
    from core.analysis import normalize_name
    result = {}
    for index, document in enumerate(report.documents):
        for value in document.values:
            key = normalize_name(value.name)
            if not key:
                continue
            item = result.setdefault(key, {"name": value.name, "unit": value.unit,
                                          "reference": value.reference, "values": {}})
            old = item["values"].get(index)
            if old is None or (not old.value and value.value):
                item["values"][index] = value
            if not item["unit"] and value.unit:
                item["unit"] = value.unit
            if not item["reference"] and value.reference:
                item["reference"] = value.reference
    return result


def export_pdf(report, file_path):
    """Экспортирует MedicalReport в PDF и возвращает путь к файлу."""
    path = Path(file_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    font = _register_font()
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="MedTitle", fontName=font, fontSize=19, leading=23,
                              textColor=NAVY, alignment=TA_CENTER, spaceAfter=4*mm))
    styles.add(ParagraphStyle(name="MedSub", fontName=font, fontSize=9, leading=12,
                              textColor=MUTED, alignment=TA_CENTER, spaceAfter=4*mm))
    styles.add(ParagraphStyle(name="MedSection", fontName=font, fontSize=12, leading=15,
                              textColor=NAVY, spaceBefore=4*mm, spaceAfter=2*mm, keepWithNext=True))
    styles.add(ParagraphStyle(name="MedBody", fontName=font, fontSize=8.5, leading=11,
                              textColor=colors.HexColor("#263746"), spaceAfter=1.5*mm))
    styles.add(ParagraphStyle(name="MedSmall", fontName=font, fontSize=7, leading=9,
                              textColor=colors.HexColor("#263746")))
    styles.add(ParagraphStyle(name="MedCell", fontName=font, fontSize=7, leading=9,
                              textColor=colors.HexColor("#263746")))
    styles.add(ParagraphStyle(name="MedHead", fontName=font, fontSize=7, leading=9, textColor=colors.white))
    pagesize = landscape(A4)
    doc = SimpleDocTemplate(str(path), pagesize=pagesize, rightMargin=12*mm, leftMargin=12*mm,
                            topMargin=14*mm, bottomMargin=15*mm, title=TITLE, author="MedReport")
    story = [Paragraph(TITLE, styles["MedTitle"]),
             Paragraph("Сводная таблица • отклонения • динамика", styles["MedSub"]),
             _p(f"Документов: {report.documents_count}  |  Показателей: {report.values_count}  |  "
                f"Отклонений: {len(report.deviations)}  |  Сформирован: {datetime.now():%d.%m.%Y %H:%M}", styles["MedBody"])]
    if report.summary:
        story += [Paragraph("Краткое резюме", styles["MedSection"]), _p(report.summary, styles["MedBody"])]

    docs = report.documents
    story.append(Paragraph("Сводная таблица показателей по датам", styles["MedSection"]))
    headers = ["Показатель", "Ед.", "Референс"] + [_s(d.date, f"Документ {i+1}") for i, d in enumerate(docs)]
    rows = [[_p(h, styles["MedHead"]) for h in headers]]
    mapping = _measurement_map(report)
    if mapping:
        for item in mapping.values():
            row = [_p(item["name"], styles["MedCell"]), _p(item["unit"], styles["MedCell"]),
                   _p(_reference(item["reference"]), styles["MedCell"])]
            for index in range(len(docs)):
                value = item["values"].get(index)
                row.append(_p(((_s(value.value) + ("\n" + value.status if value.status else "")) if value else "—"), styles["MedCell"]))
            rows.append(row)
    else:
        rows.append([_p("Показатели не распознаны", styles["MedCell"])] + [_p("—", styles["MedCell"]) for _ in headers[1:]])
    usable = pagesize[0] - 24*mm
    fixed = [38*mm, 15*mm, 26*mm]
    date_width = max(18*mm, (usable - sum(fixed)) / max(1, len(docs)))
    widths = fixed + [date_width] * len(docs)
    if sum(widths) > usable:
        widths = [w * usable / sum(widths) for w in widths]
    table = Table(rows, colWidths=widths, repeatRows=1, hAlign="LEFT")
    commands = [("BACKGROUND", (0, 0), (-1, 0), NAVY), ("GRID", (0, 0), (-1, -1), .35, GRID),
                ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4), ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, PALE_BLUE])]
    for r, item in enumerate(mapping.values(), start=1):
        for c in range(len(docs)):
            value = item["values"].get(c)
            if value is not None:
                commands.append(("BACKGROUND", (c+3, r), (c+3, r), _status_color(value.status)))
    table.setStyle(TableStyle(commands))
    story += [table, Spacer(1, 3*mm), Paragraph("Отклонения", styles["MedSection"])]
    if report.deviations:
        story.extend(_p("• " + item, styles["MedBody"]) for item in report.deviations)
    elif report.values_count:
        story.append(_p("Отклонений не выявлено среди распознанных показателей.", styles["MedBody"]))
    else:
        story.append(_p("Оценивать нечего: показатели не распознаны. Проверьте ошибки обработки.", styles["MedBody"]))

    if report.groups:
        story.append(Paragraph("Динамика показателей", styles["MedSection"]))
        for group in report.groups:
            story.append(_p(f"{group.name}" + (f" ({group.unit})" if group.unit else ""), styles["MedBody"]))
            vals = []
            for m in group.measurements:
                label = m.date or m.document_label or f"Документ {m.document_index+1}"
                vals.append(f"{label}: {m.value or 'значение не распознано'}")
            if vals:
                story.append(_p(" → ".join(vals), styles["MedSmall"]))
            if group.dynamics:
                story.append(_p("Динамика: " + group.dynamics, styles["MedSmall"]))
            story.append(Spacer(1, 1.5*mm))

    notes = []
    for document in docs:
        for value in document.values:
            if value.note and value.note not in notes:
                notes.append(value.note)
    errors = (report.stats or {}).get("errors") or []
    if notes:
        story.append(Paragraph("Замечания к распознаванию", styles["MedSection"]))
        story.extend(_p("• " + note, styles["MedBody"]) for note in notes)
    if errors:
        story.append(Paragraph("Ошибки обработки", styles["MedSection"]))
        story.extend(_p("• " + error, styles["MedBody"]) for error in errors)
    story += [Spacer(1, 3*mm), _p(DISCLAIMER, styles["MedSmall"])]

    def footer(canvas, template):
        canvas.saveState(); canvas.setStrokeColor(GRID)
        canvas.line(12*mm, 10*mm, pagesize[0]-12*mm, 10*mm)
        canvas.setFont(font, 7); canvas.setFillColor(MUTED)
        canvas.drawString(12*mm, 6*mm, "MedReport • информационный отчёт")
        canvas.drawRightString(pagesize[0]-12*mm, 6*mm, f"Страница {template.page}")
        canvas.restoreState()
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return str(path)
