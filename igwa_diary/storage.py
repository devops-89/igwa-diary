"""
Vercel Blob Storage Integration for IGWA Case Diary PDF Artifacts.
Uploads generated court-admissible Form 120A PDFs to Vercel Blob CDN
and returns a permanent, globally distributed HTTPS download URL.

Blob URLs of a public store are readable by anyone who holds them, so they are
never written to the logs. The access token is never logged either.
"""

import base64
import hmac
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
_EVIDENCE_LINK_TTL_SECONDS = 300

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


def _evidence_blob_credentials():
    token = os.environ.get("EVIDENCE_BLOB_READ_WRITE_TOKEN", "").strip()
    parts = token.split("_")
    if len(parts) < 5 or not re.fullmatch(r"[A-Za-z0-9]+", parts[3]):
        raise OSError("Private evidence Blob store is not configured.")
    return token, parts[3]


def _evidence_blob_request(path, method, data, token, store_id, headers, action, timeout=15):
    request = urllib.request.Request(
        f"https://vercel.com/api/blob{path}",
        data=data,
        method=method,
        headers={"Authorization": f"Bearer {token}", "x-api-version": BLOB_API_VERSION,
                 "x-vercel-blob-store-id": store_id, **headers},
    )
    _, raw = _send_with_retries(request, timeout, 1 if method == "POST" else 0, action)
    try:
        payload = json.loads(raw) if raw else None
    except (ValueError, UnicodeError):
        payload = None
    if not isinstance(payload, dict):
        raise OSError(f"Private evidence Blob {action} failed.")
    return payload


def upload_evidence_blob(pathname: str, original: bytes, mime: str) -> str:
    """
    Upload unchanged evidence bytes to the public store that holds the diary PDFs
    (BLOB_READ_WRITE_TOKEN). Anyone holding the returned URL can open the file; the
    random suffix keeps the URL from being guessed.
    """
    token = get_blob_token()
    parts = (token or "").split("_")
    if len(parts) < 5:
        raise OSError("Evidence Blob store is not configured. Set BLOB_READ_WRITE_TOKEN.")
    # This endpoint serves images, PDFs, audio and video for viewing in the browser, not as downloads.
    url = _evidence_blob_request(
        "/?" + urllib.parse.urlencode({"pathname": pathname}), "PUT", original, token, parts[3],
        {"Content-Type": mime, "x-content-type": mime, "x-vercel-blob-access": "public",
         "x-add-random-suffix": "1", "x-cache-control-max-age": "60"},
        "upload", timeout=15 + len(original) // (128 * 1024),  # allows large files on a slow uplink
    ).get("url")
    if not _is_public_evidence_url(url):
        raise OSError("Evidence Blob upload failed.")
    return url


def _is_public_evidence_url(url: Optional[str]) -> bool:
    if not is_blob_url(url):
        return False
    parsed = urllib.parse.urlsplit(url)
    return ".public.blob." in (parsed.hostname or "") and parsed.path.startswith("/evidences/")


def _private_evidence_path(url: str, store_id: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme != "https" or parsed.netloc.lower() != f"{store_id.lower()}.private.blob.vercel-storage.com"
            or not parsed.path.startswith("/evidence/") or parsed.query or parsed.fragment):
        raise OSError("Invalid private evidence Blob URL.")
    return urllib.parse.unquote(parsed.path[1:])


def sign_evidence_blob_url(url: str) -> str:
    """
    The link to one evidence object: a public blob's own URL, or for an object in a
    private store a short-lived, GET-only signed link.
    """
    if _is_public_evidence_url(url):
        return url
    token, store_id = _evidence_blob_credentials()
    pathname = _private_evidence_path(url, store_id)
    expires = int((time.time() + _EVIDENCE_LINK_TTL_SECONDS) * 1000)
    payload = _evidence_blob_request(
        "/signed-token", "POST",
        json.dumps({"pathname": pathname, "operations": ["get"], "validUntil": expires}).encode(),
        token, store_id, {"Content-Type": "application/json"}, "sign",
    )
    delegation = payload.get("delegationToken")
    signing_key = payload.get("clientSigningToken")
    valid_until = payload.get("validUntil")
    if (not isinstance(delegation, str) or not delegation or not isinstance(signing_key, str)
            or not signing_key or not isinstance(valid_until, int) or not time.time() * 1000 < valid_until <= expires):
        raise OSError("Invalid private evidence Blob delegation.")
    # With the delegation's expiry, the SDK signs only the operation and pathname.
    canonical = f"operation=get\npathname={pathname}".encode()
    digest = hmac.digest(signing_key.encode(), canonical, "sha256")
    signature = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    return url + "?" + urllib.parse.urlencode({
        "vercel-blob-delegation": delegation, "vercel-blob-signature": signature,
    })


def delete_evidence_blob(url: str) -> bool:
    return delete_blob(url)


def delete_blob(url: str, timeout: int = 5, retries: int = 1, *, token: Optional[str] = None) -> bool:
    """
    Deletes one blob by its URL. Returns True if it is gone, False otherwise.
    Never raises.
    """
    token = token or get_blob_token()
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
