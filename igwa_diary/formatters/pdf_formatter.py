"""
Official Bihar Police Form 120A PDF Formatter for IGWA Case Diary Engine.
Generates authentic, court-admissible PDF documents matching Schedule 47, Form 120A.
Uses Headless Chromium Engine (Google Skia + HarfBuzz with Noto Sans Devanagari)
for 100% pixel-perfect Indic/Devanagari text, conjuncts, and matra shaping,
with pure-Python ReportLab fallback.
"""

import os
import io
import shutil
import tempfile
import subprocess
import logging
from pathlib import Path
from typing import Optional, List, Tuple

from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, KeepTogether, PageBreak
)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from igwa_diary.models import CaseDiary
from igwa_diary.formatters.html_formatter import format_diary_to_html, format_complete_case_diary_to_html

logger = logging.getLogger("igwa_diary.pdf")


# ==============================================================================
# Primary Engine: Headless Chromium (Google HarfBuzz + Skia Indic Shaping)
# ==============================================================================

def _find_browser_binary() -> Optional[str]:
    """Finds installed Chromium/Chrome/Brave/Edge browser executable for pixel-perfect Indic rendering."""
    # 1. Standard macOS and Windows application paths
    candidate_paths = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe"),
    ]
    for p in candidate_paths:
        if p and os.path.exists(p) and (os.name == "nt" or os.access(p, os.X_OK)):
            return p

    # 2. PATH search for Linux / Docker / Windows / Homebrew
    for bin_name in ["google-chrome", "google-chrome-stable", "chrome", "chromium", "chromium-browser", "msedge", "brave-browser"]:
        path = shutil.which(bin_name)
        if path:
            return path

    return None


def _render_html_via_browser(html_content: str, output_path: Optional[str] = None) -> Optional[bytes]:
    """
    Renders Form 120A HTML to PDF using headless Chromium engine.
    This guarantees 100% authentic Devanagari ligatures (matras, halants, conjuncts like प्र, स्त, क्ष, ज्ञ).
    """
    if os.environ.get("DISABLE_BROWSER_PDF", "false").lower() in ["true", "1"]:
        return None

    browser_bin = _find_browser_binary()
    if not browser_bin:
        return None

    with tempfile.TemporaryDirectory() as tmpdir:
        html_path = os.path.join(tmpdir, "diary.html")
        pdf_path = os.path.join(tmpdir, "diary.pdf")

        with open(html_path, "w", encoding="utf-8") as f:
            f.write(html_content)

        cmd = [
            browser_bin,
            "--headless",
            "--no-sandbox",
            "--disable-gpu",
            "--no-pdf-header-footer",
            f"--print-to-pdf={pdf_path}",
            Path(html_path).as_uri()
        ]

        try:
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
            if os.path.exists(pdf_path) and os.path.getsize(pdf_path) > 1000:
                with open(pdf_path, "rb") as pf:
                    pdf_bytes = pf.read()

                if output_path:
                    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
                    with open(output_path, "wb") as out_f:
                        out_f.write(pdf_bytes)

                logger.info(f"✅ Generated authentic Indic PDF via Chromium engine ({len(pdf_bytes)} bytes)")
                return pdf_bytes
            else:
                logger.warning(f"Browser PDF generation exited with code {res.returncode}: {res.stderr.decode('utf-8', errors='ignore')}")
        except Exception as e:
            logger.warning(f"Browser PDF generation error: {e}")

    return None


def _format_diary_via_browser(diary: CaseDiary, output_path: Optional[str] = None) -> Optional[bytes]:
    return _render_html_via_browser(format_diary_to_html(diary), output_path=output_path)


# ==============================================================================
# Fallback Engine: ReportLab Pure Python Renderer
# ==============================================================================

_FONTS_REGISTERED = False
_FONT_REGULAR = "Helvetica"
_FONT_BOLD = "Helvetica-Bold"


def _register_fonts() -> Tuple[str, str]:
    """Registers Devanagari TTF/TTC fonts for Hindi text rendering, with built-in Helvetica fallback."""
    global _FONTS_REGISTERED, _FONT_REGULAR, _FONT_BOLD
    if _FONTS_REGISTERED:
        return _FONT_REGULAR, _FONT_BOLD

    ttc_font_paths = [
        ("/System/Library/Fonts/Supplemental/DevanagariMT.ttc", 0, 1),
        ("/System/Library/Fonts/Supplemental/Devanagari Sangam MN.ttc", 0, 1),
        (r"C:\Windows\Fonts\Nirmala.ttc", 0, 1),
    ]

    ttf_font_paths = [
        (r"C:\Windows\Fonts\Nirmala.ttf", r"C:\Windows\Fonts\NirmalaB.ttf"),
        (r"C:\Windows\Fonts\mangal.ttf", r"C:\Windows\Fonts\mangalb.ttf"),
        (r"C:\Windows\Fonts\utsaah.ttf", r"C:\Windows\Fonts\utsaahb.ttf"),
        (r"C:\Windows\Fonts\aparaj.ttf", r"C:\Windows\Fonts\aparajb.ttf"),
        ("/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf",
         "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf"),
        ("/usr/share/fonts/truetype/freefont/FreeSerif.ttf",
         "/usr/share/fonts/truetype/freefont/FreeSerifBold.ttf"),
    ]

    registered = False

    for path, reg_idx, bold_idx in ttc_font_paths:
        if os.path.exists(path):
            try:
                pdfmetrics.registerFont(TTFont("DevaRegular", path, subfontIndex=reg_idx))
                try:
                    pdfmetrics.registerFont(TTFont("DevaBold", path, subfontIndex=bold_idx))
                except Exception:
                    pdfmetrics.registerFont(TTFont("DevaBold", path, subfontIndex=reg_idx))
                registered = True
                break
            except Exception:
                continue

    if not registered:
        for reg_path, bold_path in ttf_font_paths:
            if os.path.exists(reg_path):
                try:
                    pdfmetrics.registerFont(TTFont("DevaRegular", reg_path))
                    bold_target = bold_path if os.path.exists(bold_path) else reg_path
                    pdfmetrics.registerFont(TTFont("DevaBold", bold_target))
                    registered = True
                    break
                except Exception:
                    continue

    if registered:
        _FONT_REGULAR = "DevaRegular"
        _FONT_BOLD = "DevaBold"
    else:
        logger.warning("No Devanagari TTF/TTC font found; falling back to built-in Helvetica.")
        _FONT_REGULAR = "Helvetica"
        _FONT_BOLD = "Helvetica-Bold"

    _FONTS_REGISTERED = True
    return _FONT_REGULAR, _FONT_BOLD


def _append_diary_story_to_reportlab(story: list, diary: CaseDiary, usable_width: float):
    """Appends a single daily CaseDiary section to a ReportLab story strictly matching Form 120A and reference PDF."""
    font_reg, font_bold = _register_fonts()
    left_col_w = usable_width * 0.17
    right_col_w = usable_width * 0.83

    style_form_title = ParagraphStyle("FormTitle", fontName=font_bold, fontSize=9, leading=11, alignment=0)
    style_supp = ParagraphStyle("SuppLabel", fontName=font_bold, fontSize=9.5, leading=11.5, alignment=2)
    style_meta = ParagraphStyle("MetaText", fontName=font_reg, fontSize=8.5, leading=11)
    style_meta_bold = ParagraphStyle("MetaTextBold", fontName=font_bold, fontSize=8.5, leading=11)
    style_diary_no = ParagraphStyle("DiaryNo", fontName=font_bold, fontSize=9, leading=11, alignment=0)
    style_special = ParagraphStyle("SpecialReport", fontName=font_bold, fontSize=8.5, leading=11, alignment=2)
    style_th_left = ParagraphStyle("THLeft", fontName=font_bold, fontSize=8, leading=10, alignment=1)
    style_th_right = ParagraphStyle("THRight", fontName=font_bold, fontSize=8.5, leading=10.5, alignment=1)
    style_cell_left = ParagraphStyle("CellLeft", fontName=font_reg, fontSize=8, leading=10.5, alignment=1)
    style_cell_left_bold = ParagraphStyle("CellLeftBold", fontName=font_bold, fontSize=8, leading=10.5, alignment=1)
    style_para_num = ParagraphStyle("ParaNum", fontName=font_bold, fontSize=9, leading=11, alignment=1)
    style_content = ParagraphStyle("Content", fontName=font_reg, fontSize=8.5, leading=11.5, alignment=4)
    style_sig = ParagraphStyle("Signature", fontName=font_reg, fontSize=8, leading=10.5, alignment=1)
    style_sig_bold = ParagraphStyle("SignatureBold", fontName=font_bold, fontSize=8.5, leading=11, alignment=1)

    # --------------------------------------------------------------------------
    # Official Header Rows (Rows 0-3 inside the table so repeatRows repeats them on all pages)
    # --------------------------------------------------------------------------
    supp_text = diary.supplement_label or ""
    row0 = [
        Paragraph("अनुसूची 47, प्रपत्र संख्या 120 अ", style_form_title),
        Paragraph(supp_text, style_supp)
    ]

    special_txt = f"विशेष रिपोर्ट: {diary.special_case_no}" if diary.special_case_no else "विशेष रिपोर्ट"
    inner_r1 = Table(
        [[
            Paragraph(f"केस-दैनिकी सं0 {diary.diary_number}", style_diary_no),
            Paragraph(special_txt, style_special)
        ]],
        colWidths=[right_col_w * 0.50, right_col_w * 0.50],
        style=[
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]
    )
    row1 = [
        Paragraph("आ०ह० प्रपत्र संख्या 30 अ &nbsp;&nbsp; (नियम-164)", style_meta),
        inner_r1
    ]

    row2 = [
        Paragraph(f"<b>थाना-</b> {diary.police_station} &nbsp;&nbsp; <b>जिला-</b> {diary.district}", style_meta),
        Paragraph(f"<b>प्रथम इत्तिला रिपोर्ट सं-</b> {diary.fir_number} &nbsp;&nbsp; <b>तिथि-</b> {diary.fir_date}", style_meta_bold)
    ]

    inc_dt = diary.incident_date or "पूर्ववत"
    inc_pl = diary.incident_place or "पूर्ववत"
    row3 = [
        Paragraph(f"<b>घटना की तिथि और स्थान-</b> {inc_dt}, {inc_pl}", style_meta),
        Paragraph(f"<b>धारा-</b> {diary.acts_and_sections}", style_meta_bold)
    ]

    # Row 4: Column Headers
    row4 = [
        Paragraph("किस तिथि को (समय सहित) कार्रवाई की गई और किन-किन स्थान पर जाकर देखा गया", style_th_left),
        Paragraph("अन्वेषण का अभिलेख", style_th_right),
    ]

    table_rows = [row0, row1, row2, row3, row4]

    # --------------------------------------------------------------------------
    # Content Rows (Rows 5 to end)
    # --------------------------------------------------------------------------
    prev_date = None
    for idx_e, entry in enumerate(diary.entries):
        content_text = entry.content.strip()
        paragraphs = content_text.split("\n")
        chunks = []
        current_chunk = []
        current_len = 0
        for p in paragraphs:
            p_len = len(p)
            if current_len + p_len > 650 and current_chunk:
                chunks.append("\n".join(current_chunk))
                current_chunk = [p]
                current_len = p_len
            else:
                current_chunk.append(p)
                current_len += p_len + 1
        if current_chunk:
            chunks.append("\n".join(current_chunk))

        is_last_entry = (idx_e == len(diary.entries) - 1)
        for chunk_idx, chunk in enumerate(chunks):
            left_flowables = []
            if chunk_idx == 0:
                if entry.date and (idx_e == 0 or entry.date != prev_date):
                    if idx_e == 0:
                        left_flowables.append(Paragraph("दिनांक", style_cell_left))
                    left_flowables.append(Paragraph(f"<b>{entry.date}</b>", style_cell_left_bold))
                    prev_date = entry.date
                if entry.time:
                    left_flowables.append(Paragraph(entry.time, style_cell_left))
                # Show Gemini-generated title if available, otherwise fall back to action_location
                left_label = entry.title or entry.action_location
                if left_label:
                    left_flowables.append(Paragraph(left_label, style_cell_left))

            if not left_flowables:
                left_flowables.append(Paragraph("", style_cell_left))

            right_flowables = []
            if chunk_idx == 0:
                right_flowables.append(Paragraph(f"<b>{entry.para_number}</b>", style_para_num))
                right_flowables.append(Spacer(1, 2))

            formatted_content = chunk.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            formatted_content = formatted_content.replace("\n\n", "<br/><br/>").replace("\n", "<br/>")
            right_flowables.append(Paragraph(formatted_content, style_content))

            if chunk_idx == len(chunks) - 1:
                # Supporting document images embedded inside narrative
                if entry.images:
                    from reportlab.platypus import Image as RLImage
                    import base64 as b64mod
                    import io as iomod
                    from PIL import Image as PILImage
                    for img_idx, img_item in enumerate(entry.images, 1):
                        try:
                            raw_bytes = None
                            if img_item.startswith("data:image"):
                                _, b64data = img_item.split(",", 1)
                                raw_bytes = b64mod.b64decode(b64data)
                            elif os.path.exists(img_item):
                                with open(img_item, "rb") as f_img:
                                    raw_bytes = f_img.read()

                            if raw_bytes:
                                pil_im = PILImage.open(iomod.BytesIO(raw_bytes))
                                orig_w, orig_h = pil_im.size
                                max_w = right_col_w - 24
                                max_h = 360
                                scale = min(max_w / orig_w, max_h / orig_h, 1.0)
                                target_w = max(40, orig_w * scale)
                                target_h = max(30, orig_h * scale)
                                right_flowables.append(Spacer(1, 4))
                                right_flowables.append(RLImage(iomod.BytesIO(raw_bytes), width=target_w, height=target_h))
                        except Exception as img_err:
                            logger.warning(f"ReportLab image embed error: {img_err}")

                # Non-image evidence attachments references
                if entry.evidence_refs:
                    for ref in entry.evidence_refs:
                        ref_line = f"संलग्न साक्ष्य [{ref.get('type', 'दस्तावेज')}]: {ref.get('evidenceId', '')} — {ref.get('filename') or ref.get('url', '')}"
                        right_flowables.append(Spacer(1, 2))
                        right_flowables.append(Paragraph(ref_line, style_meta))

                # Submission closing block on last entry
                if is_last_entry:
                    sub_dt = diary.submission_date or diary.diary_date or diary.fir_date
                    io_name = f"({diary.investigating_officer_name})" if (diary.investigating_officer_name and diary.investigating_officer_name != "[अनुसंधानकर्ता]") else ""
                    io_rank = diary.investigating_officer_rank or "पु०अ०नि०"
                    ps_line = f"{diary.police_station} थाना"

                    sig_flowables = [
                        Paragraph("समर्पित", style_sig_bold),
                    ]

                    # Digital Signature Asset
                    if diary.locking_signature:
                        sig_src = diary.locking_signature
                        sig_b64 = None
                        if isinstance(sig_src, dict):
                            sig_b64 = sig_src.get("base64") or sig_src.get("signatureUrl")
                        elif isinstance(sig_src, str):
                            sig_b64 = sig_src

                        if sig_b64 and sig_b64.startswith("data:image"):
                            try:
                                import base64 as b64mod
                                import io as iomod
                                _, b64raw = sig_b64.split(",", 1)
                                sig_bytes = b64mod.b64decode(b64raw)
                                sig_flowables.append(Spacer(1, 2))
                                sig_flowables.append(RLImage(iomod.BytesIO(sig_bytes), width=100, height=36, kind='proportional'))
                            except Exception as sig_err:
                                logger.warning(f"Signature render error: {sig_err}")

                    if io_name:
                        sig_flowables.append(Paragraph(io_name, style_sig))
                    sig_flowables.append(Paragraph(sub_dt, style_sig))
                    sig_flowables.append(Paragraph(io_rank, style_sig))
                    sig_flowables.append(Paragraph(ps_line, style_sig))

                    right_flowables.append(Spacer(1, 10))
                    sig_tbl = Table([[Paragraph("", style_meta), sig_flowables]], colWidths=[right_col_w * 0.58, right_col_w * 0.42])
                    sig_tbl.setStyle(TableStyle([
                        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                        ('LEFTPADDING', (0, 0), (-1, -1), 0),
                        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                        ('TOPPADDING', (0, 0), (-1, -1), 0),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
                    ]))
                    right_flowables.append(sig_tbl)

            table_rows.append([left_flowables, right_flowables])

    t_main = Table(table_rows, colWidths=[left_col_w, right_col_w], repeatRows=5)
    t_main.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 4),
        ('RIGHTPADDING', (0, 0), (-1, -1), 4),
        ('TOPPADDING', (0, 0), (-1, -1), 2),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
        # Header rows 0-3: borderless
        ('BOTTOMPADDING', (0, 3), (1, 3), 4),
        # Row 4: Column Headers Box
        ('LINEABOVE', (0, 4), (1, 4), 1.0, colors.black),
        ('LINEBELOW', (0, 4), (1, 4), 1.0, colors.black),
        ('LINEBEFORE', (0, 4), (0, 4), 1.0, colors.black),
        ('LINEBEFORE', (1, 4), (1, 4), 1.0, colors.black),
        ('LINEAFTER', (1, 4), (1, 4), 1.0, colors.black),
        ('TOPPADDING', (0, 4), (1, 4), 4),
        ('BOTTOMPADDING', (0, 4), (1, 4), 4),
        # Content Rows (5 to end): Outer borders and vertical divider, NO horizontal lines between entries
        ('LINEBEFORE', (0, 5), (0, -1), 1.0, colors.black),
        ('LINEBEFORE', (1, 5), (1, -1), 1.0, colors.black),
        ('LINEAFTER', (1, 5), (1, -1), 1.0, colors.black),
        ('LINEBELOW', (0, -1), (1, -1), 1.0, colors.black),
        ('TOPPADDING', (0, 5), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 5), (-1, -1), 3),
    ]))
    story.append(t_main)


def _format_diary_via_reportlab(diary: CaseDiary, output_path: Optional[str] = None) -> bytes:
    """Fallback pure-Python PDF renderer using ReportLab."""
    return _format_complete_via_reportlab([diary], output_path=output_path)


def _format_complete_via_reportlab(diaries: List[CaseDiary], output_path: Optional[str] = None) -> bytes:
    """Fallback pure-Python multi-diary PDF renderer using ReportLab."""
    _register_fonts()

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        output_path if output_path else buffer,
        pagesize=A4,
        leftMargin=14,
        rightMargin=14,
        topMargin=14,
        bottomMargin=14
    )

    usable_width = A4[0] - 28
    story = []
    for idx, d in enumerate(diaries):
        _append_diary_story_to_reportlab(story, d, usable_width)
        if idx < len(diaries) - 1:
            story.append(PageBreak())

    doc.build(story)

    if output_path:
        with open(output_path, "rb") as f:
            return f.read()
    else:
        buffer.seek(0)
        return buffer.getvalue()


# ==============================================================================
# Public Entrypoint
# ==============================================================================

def format_diary_to_pdf(diary: CaseDiary, output_path: Optional[str] = None) -> bytes:
    """
    Renders official Bihar Police Form 120A PDF.
    Primary: Headless Chromium engine (Google Skia + HarfBuzz) for 100% perfect Indic/Devanagari text.
    Fallback: ReportLab pure-Python renderer if no browser engine is installed.
    """
    browser_pdf = _format_diary_via_browser(diary, output_path=output_path)
    if browser_pdf and len(browser_pdf) > 1000:
        return browser_pdf

    logger.info("Browser engine not available; using ReportLab fallback.")
    return _format_diary_via_reportlab(diary, output_path=output_path)


def format_complete_case_diary_to_pdf(diaries: List[CaseDiary], output_path: Optional[str] = None) -> bytes:
    """
    Combines all chronological daily Case Diaries for a case into one official Form 120A PDF.
    """
    if not diaries:
        raise ValueError("No diaries provided to format.")
    html_content = format_complete_case_diary_to_html(diaries)
    browser_pdf = _render_html_via_browser(html_content, output_path=output_path)
    if browser_pdf and len(browser_pdf) > 1000:
        return browser_pdf

    logger.info("Browser engine not available; using ReportLab fallback for complete diary.")
    return _format_complete_via_reportlab(diaries, output_path=output_path)
