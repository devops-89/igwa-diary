"""
Vercel Blob Storage Integration for IGWA Case Diary PDF Artifacts.
Uploads generated court-admissible Form 120A PDFs to Vercel Blob CDN
and returns a permanent, globally distributed HTTPS download URL.

Blob URLs of a public store are readable by anyone who holds them, so they are
never written to the logs. The access token is never logged either.
"""

import os
import re
import json
import time
import logging
import http.client
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

logger = logging.getLogger("igwa_diary.storage")

BLOB_API_BASE = "https://blob.vercel-storage.com"
# Delete endpoint and API version as used by the official @vercel/blob SDK.
BLOB_DELETE_URL = "https://vercel.com/api/blob/delete"
BLOB_API_VERSION = "13"

# HTTP statuses that are worth retrying; any other 4xx will fail the same way again.
_TRANSIENT_STATUSES = {408, 429, 500, 502, 503, 504}
_RETRY_BASE_DELAY = 0.5  # seconds, doubled after every failed attempt


def get_blob_token() -> Optional[str]:
    """Retrieves the Vercel Blob read-write token from the environment."""
    token = os.environ.get("BLOB_READ_WRITE_TOKEN") or os.environ.get("VERCEL_BLOB_TOKEN")
    return token.strip() if token else None


def is_blob_url(url: Optional[str]) -> bool:
    """True for an HTTPS URL served by Vercel Blob (public or private store)."""
    if not url or not isinstance(url, str):
        return False
    parsed = urllib.parse.urlparse(url)
    return parsed.scheme == "https" and (parsed.hostname or "").endswith(".blob.vercel-storage.com")


def _send_with_retries(request: urllib.request.Request, timeout: int, retries: int, action: str):
    """
    Sends `request`, retrying temporary failures up to `retries` times.
    Returns (status, response_bytes), or (status_or_None, None) on failure.
    """
    attempts = retries + 1
    status = None
    for attempt in range(1, attempts + 1):
        transient = True
        try:
            with urllib.request.urlopen(request, timeout=timeout) as resp:
                status = resp.status
                if status in (200, 201):
                    return status, resp.read()
                transient = status in _TRANSIENT_STATUSES
                reason = f"HTTP {status}"
        except urllib.error.HTTPError as e:
            status = e.code
            transient = status in _TRANSIENT_STATUSES
            reason = f"HTTP {status}"
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, ConnectionError) as e:
            status = None
            reason = type(e).__name__
        except Exception as e:
            status = None
            transient = False
            reason = type(e).__name__  # messages may contain header values, so only the type is logged

        logger.warning(f"Vercel Blob {action} attempt {attempt}/{attempts} failed ({reason}).")
        if not transient or attempt == attempts:
            break
        time.sleep(_RETRY_BASE_DELAY * 2 ** (attempt - 1))
    return status, None


def upload_pdf_to_blob(
    pdf_bytes: bytes,
    filename: str,
    folder: str = "case_diaries",
    timeout: int = 15,
    retries: int = 0,
    cache_max_age: Optional[int] = None
) -> Optional[str]:
    """
    Uploads raw PDF bytes to Vercel Blob storage.

    Args:
        pdf_bytes: Binary bytes of the generated PDF.
        filename: Target filename (e.g. 'case_diary_675_25_6b0000.pdf').
        folder: Blob path prefix/folder.
        timeout: Network timeout in seconds, per attempt.
        retries: Extra attempts after a temporary failure.
        cache_max_age: Seconds browsers and the CDN may cache the file (Blob default if None).

    Returns:
        Permanent HTTPS URL as returned by Vercel Blob
        (e.g. 'https://...public.blob.vercel-storage.com/...')
        or None if upload fails or token is not configured.
    """
    token = get_blob_token()
    if not token:
        logger.warning("BLOB_READ_WRITE_TOKEN not set; skipping Vercel Blob upload.")
        return None

    # Sanitize pathname to strictly valid ASCII characters for HTTP URL safety
    clean_filename = re.sub(r"[^a-zA-Z0-9_\-\.]", "_", filename).strip("_")
    if not clean_filename.endswith(".pdf"):
        clean_filename += ".pdf"
    clean_folder = re.sub(r"[^a-zA-Z0-9_\-\.]", "_", folder).strip("/")

    pathname = f"{clean_folder}/{clean_filename}"
    upload_url = f"{BLOB_API_BASE}/{pathname}"

    headers = {
        "authorization": f"Bearer {token}",
        "content-type": "application/pdf",
        "x-content-type": "application/pdf",
        "x-add-random-suffix": "1"
    }
    if cache_max_age is not None:
        headers["x-cache-control-max-age"] = str(int(cache_max_age))

    req = urllib.request.Request(
        upload_url,
        data=pdf_bytes,
        headers=headers,
        method="PUT"
    )

    _, raw = _send_with_retries(req, timeout, retries, "upload")
    if raw is None:
        return None

    try:
        blob_url = json.loads(raw.decode("utf-8")).get("url")
    except Exception:
        blob_url = None
    if not is_blob_url(blob_url):
        logger.warning("Vercel Blob upload response did not contain a usable URL.")
        return None

    logger.info(f"✅ Successfully uploaded {folder} file to Vercel Blob.")
    return blob_url


def download_blob(url: str, timeout: int = 15, retries: int = 2) -> Optional[bytes]:
    """Returns the content of one of our blobs, or None if it cannot be read. Never raises."""
    if not is_blob_url(url):
        return None
    headers = {}
    token = get_blob_token()
    # Only private stores need the token; public blobs are fetched without it.
    if token and ".private.blob." in (urllib.parse.urlparse(url).hostname or ""):
        headers["authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers, method="GET")
    _, raw = _send_with_retries(request, timeout, retries, "download")
    return raw


def delete_blob(url: str, timeout: int = 5, retries: int = 1) -> bool:
    """
    Deletes one blob by its URL. Returns True if it is gone, False otherwise.
    Never raises.
    """
    token = get_blob_token()
    if not token or not is_blob_url(url):
        return False

    parts = token.split("_")
    headers = {
        "authorization": f"Bearer {token}",
        "content-type": "application/json",
        "x-api-version": BLOB_API_VERSION,
    }
    if len(parts) > 3:
        headers["x-vercel-blob-store-id"] = parts[3]

    req = urllib.request.Request(
        BLOB_DELETE_URL,
        data=json.dumps({"urls": [url]}).encode("utf-8"),
        headers=headers,
        method="POST"
    )
    status, raw = _send_with_retries(req, timeout, retries, "delete")
    return raw is not None or status == 404  # 404: already deleted
