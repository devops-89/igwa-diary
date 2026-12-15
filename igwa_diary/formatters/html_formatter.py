"""
HTML Formatter for Case Diary.
Renders official Schedule 47 Form 120A layout using Jinja2 templates.

The HTML is self-contained: fonts are embedded, and the page script lays the
diary out into A4 pages, so rendering depends on nothing outside this package.
"""

import base64
import io
import os
import re
from functools import lru_cache
from typing import List, Optional

from jinja2 import Environment, FileSystemLoader
from markupsafe import Markup
from PIL import Image, ImageOps

from igwa_diary.application_text import reflow_in_content
from igwa_diary.models import CaseDiary

PACKAGE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE_DIR = os.path.join(PACKAGE_DIR, "templates")
FONT_DIR = os.path.join(PACKAGE_DIR, "assets", "fonts")
TEMPLATE_NAME = "form_120a_paged.html"

# Latin text uses Roboto, as in the reference diary; Devanagari falls through to Noto Sans.
_FONT_FACES = [
    ("IGWA Latin", "Roboto-Regular.ttf", 400, "normal"),
    ("IGWA Latin", "Roboto-Bold.ttf", 700, "normal"),
    ("IGWA Latin", "Roboto-Italic.ttf", 400, "italic"),
    ("IGWA Latin", "Roboto-BoldItalic.ttf", 700, "italic"),
    ("IGWA Devanagari", "NotoSansDevanagari-Regular.ttf", 400, "normal"),
    ("IGWA Devanagari", "NotoSansDevanagari-Bold.ttf", 700, "normal"),
]


@lru_cache(maxsize=1)
def _font_css() -> Markup:
    rules = []
    for family, filename, weight, style in _FONT_FACES:
        with open(os.path.join(FONT_DIR, filename), "rb") as font:
            data = base64.b64encode(font.read()).decode("ascii")
        rules.append(
            f'@font-face {{ font-family: "{family}"; font-weight: {weight}; font-style: {style}; '
            f'src: url(data:font/ttf;base64,{data}) format("truetype"); }}'
        )
    return Markup("\n".join(rules))


def _image_source(value: str) -> str:
    """
    Turns a local image file into an embedded preview; the file itself is not changed.
    Data and web URLs are returned as they are. Anything that cannot be loaded makes
    the PDF renderer report a failure.
    """
    if value.startswith(("data:", "http://", "https://")) or not os.path.isfile(value):
        return value
    try:
        with Image.open(value) as original:
            preview = ImageOps.exif_transpose(original)
            preview.thumbnail((1600, 1600))
            out = io.BytesIO()
            preview.convert("RGBA").save(out, "PNG")
    except (OSError, ValueError):
        return ""
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode("ascii")


jinja_env = Environment(loader=FileSystemLoader(TEMPLATE_DIR), autoescape=True)
jinja_env.filters["image_source"] = _image_source


_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def _display_date(value: Optional[str]) -> Optional[str]:
    """Display-only: converts ISO YYYY-MM-DD dates to DD/MM/YY to match Form 120A."""
    if not value or not isinstance(value, str):
        return value
    m = _ISO_DATE_RE.fullmatch(value.strip())
    if not m:
        return value
    year, month, day = m.groups()
    return f"{day}/{month}/{year[2:]}"


def _with_display_formatting(diary: CaseDiary) -> CaseDiary:
    """Applies display-only Form 120A date normalization without mutating stored data."""
    entries = [
        entry.model_copy(update={"date": _display_date(entry.date)})
        if entry.date and _ISO_DATE_RE.fullmatch(entry.date.strip()) else entry
        for entry in diary.entries
    ]
    return diary.model_copy(update={
        "fir_date": _display_date(diary.fir_date) or diary.fir_date,
        "incident_date": _display_date(diary.incident_date),
        "submission_date": _display_date(diary.submission_date),
        "diary_date": _display_date(diary.diary_date),
        "entries": entries,
    })


def _render(diaries: List[CaseDiary]) -> str:
    return jinja_env.get_template(TEMPLATE_NAME).render(
        diaries=[
            _with_display_formatting(_with_signature_image(_with_reflowed_application(diary)))
            for diary in diaries
        ],
        font_css=_font_css(),
    )


def _with_reflowed_application(diary: CaseDiary) -> CaseDiary:
    """
    Display-only: re-wraps the application inside paragraph 02 to the column width. Only that
    text changes, and only in this rendering; the stored diary is not touched.
    """
    if not any(entry.application_text for entry in diary.entries):
        return diary
    entries = [
        entry.model_copy(update={"content": reflow_in_content(entry.content, entry.application_text)})
        if entry.application_text else entry
        for entry in diary.entries
    ]
    return diary.model_copy(update={"entries": entries})


def _with_signature_image(diary: CaseDiary) -> CaseDiary:
    signature = diary.locking_signature
    if not isinstance(signature, dict) or signature.get("base64") or signature.get("signatureUrl"):
        return diary
    value = signature.get("signatureData")
    if not isinstance(value, str) or not value.strip():
        return diary
    prefix = "data:image/png;base64,"
    encoded = "".join(value.strip().removeprefix(prefix).split())
    try:
        data = base64.b64decode(encoded, validate=True)
        with Image.open(io.BytesIO(data), formats=["PNG"]) as image:
            image.verify()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return diary
    return diary.model_copy(update={"locking_signature": {**signature, "base64": prefix + encoded}})


def format_diary_to_html(diary: CaseDiary) -> str:
    """Renders a single Case Diary into standalone print-ready HTML matching Form 120A."""
    return _render([diary])


def format_complete_case_diary_to_html(diaries: List[CaseDiary]) -> str:
    """Renders all chronological daily diaries of a case into one print-ready HTML document."""
    return _render(diaries)
