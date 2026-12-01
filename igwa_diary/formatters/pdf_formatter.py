"""
Official Bihar Police Form 120A PDF Formatter for IGWA Case Diary Engine.

There is one renderer: headless Chromium (Skia + HarfBuzz) printing the Form 120A
template with embedded fonts. There is deliberately no fallback engine. If the
form cannot be laid out completely, rendering fails and nothing is published.
"""

import io
import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import List, Optional

from pypdf import PdfReader, PdfWriter

from igwa_diary.models import CaseDiary
from igwa_diary.formatters.html_formatter import format_diary_to_html, format_complete_case_diary_to_html

logger = logging.getLogger("igwa_diary.pdf")

DEFAULT_RENDER_TIMEOUT = 60  # seconds; override with PDF_RENDER_TIMEOUT
_LAYOUT_TITLE = re.compile(r"IGWA Form 120A \| pages=(\d+)")


class PdfRenderError(RuntimeError):
    """A correctly formatted Form 120A PDF could not be produced."""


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


def _render_timeout() -> float:
    try:
        return float(os.environ.get("PDF_RENDER_TIMEOUT") or DEFAULT_RENDER_TIMEOUT)
    except ValueError:
        return DEFAULT_RENDER_TIMEOUT


def _verify_layout(pdf_bytes: bytes) -> int:
    """
    The template sets the document title only after every page is laid out with all
    fonts and images loaded. Returns the page count of a verified PDF.
    """
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        title = str((reader.metadata or {}).get("/Title") or "")
        pages = len(reader.pages)
    except Exception as e:
        raise PdfRenderError("The browser did not produce a readable PDF.") from e
    layout = _LAYOUT_TITLE.fullmatch(title)
    if not layout or int(layout[1]) != pages:
        reason = title if title.startswith("IGWA-RENDER-ERROR") else "layout did not finish"
        raise PdfRenderError(f"The Form 120A layout failed ({reason}).")
    return pages


def _render_html_via_browser(html_content: str, output_path: Optional[str] = None) -> bytes:
    """
    Renders Form 120A HTML to PDF using headless Chromium.
    This guarantees correct Devanagari shaping (matras, halants, conjuncts like प्र, स्त, क्ष, ज्ञ).
    """
    if os.environ.get("DISABLE_BROWSER_PDF", "false").lower() in ["true", "1"]:
        raise PdfRenderError("Browser PDF rendering is disabled by DISABLE_BROWSER_PDF.")

    browser_bin = _find_browser_binary()
    if not browser_bin:
        raise PdfRenderError("No Chromium-based browser is installed.")

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        html_path = os.path.join(tmpdir, "diary.html")
        pdf_path = os.path.join(tmpdir, "diary.pdf")

        with open(html_path, "w", encoding="utf-8") as f:
            f.write(html_content)

        cmd = [
            browser_bin,
            "--headless",
            "--no-sandbox",
            "--disable-gpu",
            "--disable-dev-shm-usage",
            # A private profile, so a running desktop browser cannot interfere.
            f"--user-data-dir={os.path.join(tmpdir, 'profile')}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-sync",
            "--disable-background-networking",
            "--disable-component-update",
            "--font-render-hinting=none",
            # Wait for the page script (fonts, images, pagination) before printing.
            "--virtual-time-budget=30000",
            "--no-pdf-header-footer",
            f"--print-to-pdf={pdf_path}",
            Path(html_path).as_uri()
        ]

        try:
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=_render_timeout())
        except subprocess.TimeoutExpired as e:
            raise PdfRenderError(f"The browser did not finish within {e.timeout:g} seconds.") from e
        except OSError as e:
            raise PdfRenderError("The browser could not be started.") from e

        if not os.path.exists(pdf_path):
            logger.error(f"Browser exited with code {res.returncode}: "
                         f"{res.stderr.decode('utf-8', errors='ignore')[-2000:]}")
            raise PdfRenderError("The browser did not produce a PDF.")
        with open(pdf_path, "rb") as pf:
            pdf_bytes = pf.read()

    pages = _verify_layout(pdf_bytes)
    if output_path:
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        with open(output_path, "wb") as out_f:
            out_f.write(pdf_bytes)

    logger.info(f"✅ Generated Form 120A PDF via Chromium ({pages} pages, {len(pdf_bytes)} bytes)")
    return pdf_bytes


# ==============================================================================
# Public Entrypoints
# ==============================================================================

def format_diary_to_pdf(diary: CaseDiary, output_path: Optional[str] = None) -> bytes:
    """Renders the official Bihar Police Form 120A PDF of one diary."""
    return _render_html_via_browser(format_diary_to_html(diary), output_path=output_path)


def format_complete_case_diary_to_pdf(diaries: List[CaseDiary], output_path: Optional[str] = None) -> bytes:
    """
    Combines all chronological daily Case Diaries for a case into one official Form 120A PDF.
    """
    if not diaries:
        raise ValueError("No diaries provided to format.")
    return _render_html_via_browser(format_complete_case_diary_to_html(diaries), output_path=output_path)


def merge_pdfs(parts: List[bytes]) -> bytes:
    """Joins finished PDFs page for page, keeping their layout and clickable links."""
    if len(parts) == 1:
        return parts[0]
    writer = PdfWriter()
    for part in parts:
        writer.append(PdfReader(io.BytesIO(part)))
    writer.add_metadata({"/Title": f"IGWA Form 120A | pages={len(writer.pages)}"})
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
