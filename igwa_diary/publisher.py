"""
Publishes Form 120A PDFs to Vercel Blob Storage and records their URLs:
- the cumulative PDF of a case (all its diaries), on the case document;
- the PDF of a single diary, in the diary's `pdfUrl` / `downloadUrl`.
"""

import re
import logging
import threading
import urllib.parse
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from igwa_diary import get_diary_pdf, get_complete_case_diary_pdf
from igwa_diary.formatters.pdf_formatter import merge_pdfs
from igwa_diary.models import CaseDiary
from igwa_diary.database import (
    get_db,
    load_diary_snapshot,
    current_pdf_url,
    finalized_pdf_url,
    latest_case_pdf_url,
    save_published_pdf,
    forget_superseded_pdf,
    load_case_pdf_parts,
    case_pdf_fingerprint,
    current_case_pdf_url,
    save_published_case_pdf,
    forget_superseded_case_pdf,
    build_case_diary_model_from_db,
)
from igwa_diary.storage import upload_pdf_to_blob, download_blob, delete_blob, is_blob_url

logger = logging.getLogger("igwa_diary.publisher")

UPLOAD_RETRIES = 2            # three attempts in total
PDF_CACHE_MAX_AGE = 60        # seconds (Blob minimum): limits how long a deleted version stays cached
_MAX_ROUNDS = 3               # re-renders if the content changes while publishing
_LOCK_WAIT_SECONDS = 120

_publish_locks: Dict[str, Any] = {}
_publish_locks_guard = threading.Lock()


class PdfPublishError(Exception):
    """The latest PDF could not be published. The message is safe to show to clients."""


class PdfUploadError(PdfPublishError):
    """Blob Storage did not accept the upload."""


@dataclass
class _Target:
    """One PDF (diary or cumulative case) as read from the database at one moment."""
    label: str
    current_url: Optional[str]                    # set if the stored PDF is up to date
    render: Callable[[], Tuple[bytes, str]]       # -> (pdf bytes, file name)
    save: Callable[[str], bool]                   # False if the content changed meanwhile
    stored_url: Callable[[], Optional[str]]
    superseded: List[str]
    forget: Callable[[str], None]


def blob_pdf_filename(fir_number: str, record_id: str) -> str:
    """case_diary_<FIR>_<id>.pdf (Blob appends a random suffix to the stored name)."""
    safe_fir = (fir_number or "").replace("/", "_").replace("[", "").replace("]", "").strip() or "01"
    clean_fir = re.sub(r"[^a-zA-Z0-9_\-]", "_", safe_fir).strip("_") or "fir"
    return f"case_diary_{clean_fir}_{record_id}.pdf"


def final_diary_pdf(url: str) -> bytes:
    """Read the published PDF of a locked diary."""
    pdf_bytes = download_blob(url)
    if not pdf_bytes or not pdf_bytes.startswith(b"%PDF"):
        raise PdfPublishError("The final PDF of a locked diary could not be retrieved.")
    return pdf_bytes


def render_case_pdf(models: List[CaseDiary], final_urls: List[Optional[str]]) -> bytes:
    """Combine stored final pages with newly rendered diaries in order."""
    parts: List[bytes] = []
    pending: List[CaseDiary] = []
    for model, url in zip(models, final_urls):
        if not url:
            pending.append(model)
            continue
        if pending:
            parts.append(get_complete_case_diary_pdf(pending))
            pending = []
        parts.append(final_diary_pdf(url))
    if pending:
        parts.append(get_complete_case_diary_pdf(pending))
    return merge_pdfs(parts)


def publish_diary_pdf(diary_id: str, *, preserve_locked: bool = False) -> str:
    """
    Returns the Blob URL of a PDF showing the diary's latest saved content, rendering
    and uploading one only if the stored PDF is outdated. Safe to call repeatedly.
    Raises PdfPublishError; the previously published PDF is then left untouched.
    """
    diary_id = str(diary_id)
    return _publish_locked(f"diary {diary_id}", lambda: _diary_target(diary_id, preserve_locked=preserve_locked))


def publish_case_pdf(case_id: str) -> str:
    """Same as publish_diary_pdf, for the cumulative PDF holding every diary of the case."""
    case_id = str(case_id)
    return _publish_locked(f"case {case_id}", lambda: _case_target(case_id),
                           verify=lambda: latest_case_pdf_url(case_id))


def _diary_target(diary_id: str, *, preserve_locked: bool = False) -> _Target:
    diary_doc, case_doc, entries = load_diary_snapshot(diary_id)
    current_url = finalized_pdf_url(diary_doc, entries) or current_pdf_url(diary_doc, entries)
    locked = preserve_locked and diary_doc.get("isLocked")
    if locked and not current_url:
        raise PdfPublishError("The locked diary PDF must be published through PDF recovery.")

    def render():
        diary = build_case_diary_model_from_db(case_doc, diary_doc, entries)
        return get_diary_pdf(diary), blob_pdf_filename(diary.fir_number, diary_id)

    return _Target(
        label=f"diary {diary_id}",
        current_url=current_url,
        render=render,
        save=lambda url: save_published_pdf(diary_doc, url),
        stored_url=lambda: (get_db()["case_diaries"].find_one({"_id": diary_doc["_id"]}) or {}).get("pdfUrl"),
        superseded=[] if locked else [
            u for u in diary_doc.get("supersededPdfUrls") or [] if u != diary_doc.get("pdfUrl")
        ],
        forget=lambda url: forget_superseded_pdf(diary_doc["_id"], url),
    )


def _case_target(case_id: str) -> _Target:
    # The published pages of locked diaries are final: they are copied into the cumulative PDF,
    # and only the other diaries are rendered (the same rule as GET .../complete-diary/pdf).
    case_doc, models, final_urls = load_case_pdf_parts(case_id)
    fingerprint = case_pdf_fingerprint(models, final_urls)

    def render():
        return (render_case_pdf(models, final_urls),
                blob_pdf_filename(models[0].fir_number, f"complete_{case_id}"))

    return _Target(
        label=f"case {case_id}",
        current_url=current_case_pdf_url(case_doc, fingerprint),
        render=render,
        save=lambda url: save_published_case_pdf(case_doc, url, fingerprint),
        stored_url=lambda: (get_db()["cases"].find_one({"_id": case_doc["_id"]}) or {}).get("casePdfUrl"),
        superseded=[u for u in case_doc.get("supersededCasePdfUrls") or [] if u != case_doc.get("casePdfUrl")],
        forget=lambda url: forget_superseded_case_pdf(case_doc["_id"], url),
    )


def _publish_locked(
    key: str, load: Callable[[], _Target], *, verify: Optional[Callable[[], Optional[str]]] = None,
) -> str:
    with _publish_locks_guard:
        lock = _publish_locks.setdefault(key, threading.Lock())
    if not lock.acquire(timeout=_LOCK_WAIT_SECONDS):
        raise PdfPublishError("Another PDF upload for this record is still running.")
    try:
        for _ in range(_MAX_ROUNDS if verify else 1):
            url = _publish(load)
            if verify is None:
                return url
            current = verify()
            if current:
                return current
        raise PdfPublishError("The content kept changing while the PDF was being published.")
    except PdfPublishError:
        raise
    except Exception as e:
        logger.error(f"Publishing {key} failed: {type(e).__name__}")
        raise PdfPublishError("The PDF could not be published.") from e
    finally:
        lock.release()


def _publish(load: Callable[[], _Target]) -> str:
    for _ in range(_MAX_ROUNDS):
        target = load()
        if target.current_url:
            url = target.current_url
            break

        try:
            pdf_bytes, filename = target.render()
        except Exception as e:
            logger.error(f"PDF generation failed for {target.label}: {type(e).__name__}")
            raise PdfPublishError("PDF generation failed.") from e
        if not pdf_bytes or not pdf_bytes.startswith(b"%PDF"):
            raise PdfPublishError("PDF generation failed.")

        new_url = upload_pdf_to_blob(
            pdf_bytes, filename, retries=UPLOAD_RETRIES, cache_max_age=PDF_CACHE_MAX_AGE,
        )
        if not new_url:
            raise PdfUploadError("Upload to Vercel Blob Storage failed.")

        if _save_url(target, new_url):
            url = new_url
            break
        delete_blob(new_url)  # the content changed meanwhile, so this render is already outdated
    else:
        raise PdfPublishError("The content kept changing while the PDF was being published.")

    _delete_superseded(load)
    return url


def _save_url(target: _Target, new_url: str) -> bool:
    try:
        return target.save(new_url)
    except Exception as e:
        # The write may or may not have reached the server: delete the upload only if it is unused.
        try:
            if target.stored_url() != new_url:
                delete_blob(new_url)
        except Exception:
            logger.error(f"Unverified upload left in Blob storage for {target.label}.")
        logger.error(f"Saving the PDF URL of {target.label} failed: {type(e).__name__}")
        raise PdfPublishError("The new PDF URL could not be saved to the database.") from e


def _delete_superseded(load: Callable[[], _Target]) -> None:
    """Deletes replaced versions; failures stay queued and are retried at the next publish."""
    try:
        target = load()
        for old_url in target.superseded:
            # Only diary PDFs are ever deleted here, never evidence or other blobs.
            if not (is_blob_url(old_url) and urllib.parse.urlparse(old_url).path.startswith("/case_diaries/")):
                continue
            if delete_blob(old_url):
                target.forget(old_url)
    except Exception as e:
        logger.warning(f"Cleanup of old PDFs failed: {type(e).__name__}")
