from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import escape

from docx import Document
from docx.shared import Pt
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

from .api import format_clock, transcript_as_text
from .models import Meeting


def format_srt_time(seconds: float) -> str:
    milliseconds = max(0, round(seconds * 1000))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def export_txt(meeting: Meeting, destination: Path) -> None:
    content = f"{meeting.title}\n\n"
    if meeting.summary:
        content += f"COMPTE RENDU\n\n{meeting.summary}\n\nTRANSCRIPTION\n\n"
    content += transcript_as_text(meeting.segments)
    destination.write_text(content, encoding="utf-8")


def export_srt(meeting: Meeting, destination: Path) -> None:
    blocks: list[str] = []
    for index, segment in enumerate(meeting.segments, start=1):
        blocks.append(
            f"{index}\n{format_srt_time(segment.start)} --> "
            f"{format_srt_time(segment.end)}\n{segment.speaker} : {segment.text}"
        )
    destination.write_text("\n\n".join(blocks) + "\n", encoding="utf-8")


def export_docx(meeting: Meeting, destination: Path) -> None:
    document = Document()
    document.add_heading(meeting.title, level=0)
    normal = document.styles["Normal"]
    normal.font.name = "Aptos"
    normal.font.size = Pt(10.5)
    document.add_paragraph(
        f"Duree : {format_clock(meeting.duration_seconds)}  |  "
        f"Intervenants : {len(meeting.speakers)}"
    )
    if meeting.summary:
        document.add_heading("Compte rendu", level=1)
        for paragraph in meeting.summary.split("\n"):
            if paragraph.strip():
                document.add_paragraph(paragraph.strip())
    document.add_heading("Transcription", level=1)
    for segment in meeting.segments:
        paragraph = document.add_paragraph()
        paragraph.add_run(f"[{format_clock(segment.start)}] {segment.speaker}\n").bold = True
        paragraph.add_run(segment.text)
    document.save(destination)


def _pdf_font() -> str:
    candidates = [
        Path(r"C:\Windows\Fonts\arial.ttf"),
        Path(r"C:\Windows\Fonts\segoeui.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ]
    for candidate in candidates:
        if candidate.exists():
            try:
                pdfmetrics.registerFont(TTFont("VerbatimFont", str(candidate)))
                return "VerbatimFont"
            except Exception:
                continue
    return "Helvetica"


def export_pdf(meeting: Meeting, destination: Path) -> None:
    font_name = _pdf_font()
    document = SimpleDocTemplate(
        str(destination),
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=meeting.title,
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "VerbatimTitle",
        parent=styles["Title"],
        fontName=font_name,
        fontSize=22,
        leading=26,
        textColor="#14213D",
        spaceAfter=10,
        alignment=TA_LEFT,
    )
    heading_style = ParagraphStyle(
        "VerbatimHeading",
        parent=styles["Heading1"],
        fontName=font_name,
        textColor="#22577A",
        spaceBefore=8,
        spaceAfter=8,
    )
    body_style = ParagraphStyle(
        "VerbatimBody",
        parent=styles["BodyText"],
        fontName=font_name,
        fontSize=9.5,
        leading=13,
        textColor="#263238",
        spaceAfter=7,
    )
    story = [
        Paragraph(escape(meeting.title), title_style),
        Paragraph(
            escape(
                f"Duree : {format_clock(meeting.duration_seconds)} | "
                f"Intervenants : {len(meeting.speakers)}"
            ),
            body_style,
        ),
        Spacer(1, 5 * mm),
    ]
    if meeting.summary:
        story.append(Paragraph("Compte rendu", heading_style))
        for paragraph in meeting.summary.split("\n"):
            if paragraph.strip():
                story.append(Paragraph(escape(paragraph.strip()), body_style))
        story.append(PageBreak())
    story.append(Paragraph("Transcription", heading_style))
    for segment in meeting.segments:
        label = escape(f"[{format_clock(segment.start)}] {segment.speaker}")
        text = escape(segment.text)
        story.append(Paragraph(f"<b>{label}</b><br/>{text}", body_style))
    document.build(story)


EXPORTERS = {
    ".txt": export_txt,
    ".srt": export_srt,
    ".docx": export_docx,
    ".pdf": export_pdf,
}


def export_meeting(meeting: Meeting, destination: Path) -> None:
    exporter = EXPORTERS.get(destination.suffix.casefold())
    if not exporter:
        raise ValueError("Format d'export non pris en charge.")
    exporter(meeting, destination)


