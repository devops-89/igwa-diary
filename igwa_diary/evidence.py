"""File validation and the fixed Form 120A evidence text."""

import hashlib
import io
import re
import struct
import warnings
import zipfile
from enum import Enum
from pathlib import PurePosixPath

from fastapi import HTTPException, UploadFile
from PIL import Image, ImageOps


class EvidenceCategory(str, Enum):
    PHOTOGRAPH = "PHOTOGRAPH"
    PDF_REPORT = "PDF_REPORT"
    DOCUMENT = "DOCUMENT"
    VIDEO = "VIDEO"
    AUDIO = "AUDIO"
    OTHER = "OTHER"


EVIDENCE_STATEMENTS = {
    EvidenceCategory.PHOTOGRAPH: "प्राप्त छायाचित्र को डिजिटल रूप में सुरक्षित कर लिया गया है।",
    EvidenceCategory.VIDEO: "प्राप्त वीडियो साक्ष्य को डिजिटल रूप में सुरक्षित कर लिया गया है।",
    EvidenceCategory.AUDIO: "प्राप्त ऑडियो साक्ष्य को डिजिटल रूप में सुरक्षित कर लिया गया है।",
    EvidenceCategory.PDF_REPORT: "प्राप्त पीडीएफ रिपोर्ट को डिजिटल रूप में सुरक्षित कर लिया गया है।",
    EvidenceCategory.DOCUMENT: "प्राप्त दस्तावेजी साक्ष्य को डिजिटल रूप में सुरक्षित कर लिया गया है।",
    EvidenceCategory.OTHER: "प्राप्त साक्ष्य को डिजिटल रूप में सुरक्षित कर लिया गया है।",
}

EVIDENCE_TYPE_LABELS = {
    EvidenceCategory.PHOTOGRAPH: "छायाचित्र",
    EvidenceCategory.PDF_REPORT: "पीडीएफ रिपोर्ट",
    EvidenceCategory.DOCUMENT: "दस्तावेज",
    EvidenceCategory.VIDEO: "वीडियो",
    EvidenceCategory.AUDIO: "ऑडियो",
    EvidenceCategory.OTHER: "अन्य",
}

FILE_TYPES = {
    EvidenceCategory.PHOTOGRAPH: {
        "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
        "webp": "image/webp", "heic": "image/heic", "heif": "image/heif", "bmp": "image/bmp",
    },
    EvidenceCategory.PDF_REPORT: {"pdf": "application/pdf"},
    EvidenceCategory.DOCUMENT: {
        "doc": "application/msword",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    },
    EvidenceCategory.VIDEO: {
        "mp4": "video/mp4", "mov": "video/quicktime", "avi": "video/x-msvideo",
        "mkv": "video/x-matroska", "webm": "video/webm", "m4v": "video/x-m4v", "3gp": "video/3gpp",
    },
    EvidenceCategory.AUDIO: {
        "mp3": "audio/mpeg", "wav": "audio/wav", "aac": "audio/aac", "m4a": "audio/mp4",
        "ogg": "audio/ogg", "flac": "audio/flac", "amr": "audio/amr",
    },
    EvidenceCategory.OTHER: {"txt": "text/plain"},
}

MIME_ALIASES = {
    "bmp": {"image/x-ms-bmp"}, "wav": {"audio/x-wav", "audio/wave"},
    "m4a": {"audio/x-m4a", "audio/m4a"}, "m4v": {"video/mp4"},
    "avi": {"video/avi"}, "ogg": {"application/ogg"},
    "heic": {"image/heif"}, "heif": {"image/heic"},
}
MAX_FILE_SIZE = 50 * 1024 * 1024
MAX_BATCH_SIZE = 100 * 1024 * 1024
MAX_FILES = 10
MAX_DESCRIPTION_LENGTH = 2000


def photo_preview(data: bytes, ext: str) -> bytes:
    """An upright PNG copy for display. The original bytes are never changed."""
    formats = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "webp": "WEBP",
               "bmp": "BMP", "heic": "HEIF", "heif": "HEIF"}
    if ext in {"heic", "heif"}:
        from pillow_heif import register_heif_opener

        register_heif_opener()
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(data), formats=[formats[ext]]) as original:
            if original.width * original.height > 40_000_000:
                raise ValueError("Image pixel limit exceeded")
            photo = ImageOps.exif_transpose(original)
            photo.thumbnail((1200, 1200))
            preview = io.BytesIO()
            photo.convert("RGBA").save(preview, "PNG")
            return preview.getvalue()


def _iso_media_matches(data: bytes, ext: str) -> bool:
    """Check the ISO BMFF brand and track handler rather than ftyp alone."""
    def boxes(start, end):
        while start + 8 <= end:
            size, kind = struct.unpack_from(">I4s", data, start)
            header = 8
            if size == 1 and start + 16 <= end:
                size = struct.unpack_from(">Q", data, start + 8)[0]
                header = 16
            elif size == 0:
                size = end - start
            if size < header or start + size > end:
                raise ValueError("Invalid media box")
            yield kind, start + header, start + size
            start += size

    brands, handlers = set(), set()
    has_media = False
    for kind, start, end in boxes(0, len(data)):
        if kind == b"mdat" and end > start:
            has_media = True
        if kind == b"ftyp" and 8 <= end - start <= 4096:
            brands.add(data[start:start + 4])
            brands.update(data[i:i + 4] for i in range(start + 8, end, 4))
        if kind == b"moov":
            for track, ts, te in boxes(start, end):
                if track != b"trak":
                    continue
                for media, ms, me in boxes(ts, te):
                    if media == b"mdia":
                        handlers.update(data[hs + 8:hs + 12] for h, hs, he in boxes(ms, me)
                                        if h == b"hdlr" and he - hs >= 12)
    if not has_media:
        return False
    if ext == "m4a":
        return bool(brands) and b"soun" in handlers and b"vide" not in handlers
    if b"vide" not in handlers:
        return False
    if ext == "mov":
        # Older QuickTime files can omit ftyp.
        return not brands or b"qt  " in brands
    if ext == "3gp":
        return any(brand.startswith(b"3gp") for brand in brands)
    return bool(brands & {b"isom", b"iso2", b"mp41", b"mp42", b"avc1", b"M4V ", b"dash",
                          b"iso4", b"iso5", b"iso6", b"MSNV", b"hev1", b"hvc1"})


def _ebml_video_matches(data: bytes, document_type: bytes) -> bool:
    def elements(start, end):
        while start < end:
            id_size = 9 - data[start].bit_length()
            length_pos = start + id_size
            if id_size > 4 or length_pos >= end:
                raise ValueError("Invalid EBML element ID")
            size_width = 9 - data[length_pos].bit_length()
            body = length_pos + size_width
            if size_width > 8 or body > end:
                raise ValueError("Invalid EBML element size")
            size_mask = (1 << (7 * size_width)) - 1
            size = int.from_bytes(data[length_pos:body], "big") & size_mask
            body_end = end if size == size_mask else body + size
            if body_end > end:
                raise ValueError("Invalid EBML element length")
            yield data[start:length_pos], body, body_end
            start = body_end

    if not data.startswith(b"\x1a\x45\xdf\xa3"):
        return False
    for kind, start, end in elements(0, len(data)):
        if kind == b"\x1a\x45\xdf\xa3" and not any(
            element == b"\x42\x82" and data[begin:stop] == document_type
            for element, begin, stop in elements(start, end)
        ):
            return False
        if kind == b"\x18\x53\x80\x67":  # Segment
            for element, begin, stop in elements(start, end):
                if element != b"\x16\x54\xae\x6b":  # Tracks
                    continue
                return any(
                    field == b"\x83" and data[value:value_end] == b"\x01"  # TrackType = video
                    for track, track_start, track_end in elements(begin, stop) if track == b"\xae"
                    for field, value, value_end in elements(track_start, track_end)
                )
    return False


def _signature_matches(data: bytes, ext: str) -> bool:
    if ext == "pdf":
        if not re.match(rb"%PDF-\d\.\d[\r\n]", data):
            return False
        trailer = re.search(rb"startxref\s+(\d{1,12})\s+%%EOF\s*\Z", data[-4096:])
        if not trailer:
            return False
        offset = int(trailer[1])
        xref = data[offset:offset + 64]
        return xref.startswith((b"xref\r", b"xref\n")) or bool(re.match(rb"\d+\s+\d+\s+obj\b", xref))
    if ext == "doc":
        import olefile

        if not data.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
            return False
        with olefile.OleFileIO(io.BytesIO(data)) as doc:
            return doc.exists("WordDocument") and doc.openstream("WordDocument").read(2) == b"\xec\xa5"
    if ext == "docx":
        if not data.startswith(b"PK\x03\x04"):
            return False
        with zipfile.ZipFile(io.BytesIO(data)) as doc:
            content_types = doc.getinfo("[Content_Types].xml")
            return (
                "word/document.xml" in doc.namelist()
                and content_types.file_size <= 64 * 1024
                and b"wordprocessingml.document.main+xml" in doc.read(content_types)
            )
    if ext in {"mp4", "mov", "m4v", "3gp", "m4a"}:
        return _iso_media_matches(data, ext)
    if ext in {"avi", "wav"}:
        if len(data) < 12 or not data.startswith(b"RIFF"):
            return False
        if struct.unpack_from("<I", data, 4)[0] + 8 > len(data):
            return False
        if ext == "avi":
            return data[8:12] == b"AVI " and b"strh" in data[:65536] and b"vids" in data[:65536]
        return data[8:12] == b"WAVE" and b"fmt " in data[:65536] and b"data" in data
    if ext in {"webm", "mkv"}:
        document_type = b"webm" if ext == "webm" else b"matroska"
        return _ebml_video_matches(data, document_type)
    if ext == "mp3":
        offset = 0
        if data.startswith(b"ID3") and len(data) >= 10 and max(data[6:10]) < 128:
            offset = sum(byte << shift for byte, shift in zip(data[6:10], (21, 14, 7, 0))) + 10
            if data[5] & 0x10:
                offset += 10
        frame = data[offset:offset + 4]
        return (len(frame) == 4 and frame[0] == 0xFF and frame[1] & 0xE0 == 0xE0
                and frame[1] & 0x06 == 0x02 and frame[2] >> 4 not in (0, 15)
                and frame[2] & 0x0C != 0x0C)
    if ext == "aac":
        return len(data) >= 7 and data[0] == 0xFF and data[1] & 0xF6 == 0xF0
    if ext == "ogg":
        if not data.startswith(b"OggS\x00\x02") or len(data) < 28:
            return False
        return data[27 + data[26]:].startswith((b"OpusHead", b"\x01vorbis", b"\x7fFLAC", b"Speex   "))
    if ext == "flac":
        return len(data) >= 42 and data.startswith((b"fLaC\x00\x00\x00\x22", b"fLaC\x80\x00\x00\x22"))
    if ext == "amr":
        return data.startswith((b"#!AMR\n", b"#!AMR-WB\n")) and len(data) > data.index(b"\n") + 1
    if ext == "txt":
        return all(char.isprintable() or char in "\t\r\n" for char in data.decode("utf-8-sig"))
    return False


def validate_evidence_file(upload: UploadFile, category: EvidenceCategory, remaining: int) -> dict:
    name = PurePosixPath((upload.filename or "").replace("\\", "/")).name
    ext = PurePosixPath(name).suffix.lower().lstrip(".")
    mime = FILE_TYPES[category].get(ext)
    if not mime or len(name) > 255 or any(ord(char) < 32 for char in name):
        raise HTTPException(422, "File extension or filename does not match the selected evidence category.")
    declared = (upload.content_type or "").split(";", 1)[0].strip().lower()
    if declared not in {"", "application/octet-stream", mime, *MIME_ALIASES.get(ext, ())}:
        raise HTTPException(422, "File MIME type does not match the evidence extension.")
    limit = min(MAX_FILE_SIZE, remaining)
    data = upload.file.read(limit + 1)
    upload.file.seek(0)
    if len(data) > limit:
        raise HTTPException(413, "Evidence exceeds the file or batch size limit.")
    if not data:
        raise HTTPException(422, "Uploaded evidence file is empty.")

    preview = None
    try:
        if category == EvidenceCategory.PHOTOGRAPH:
            preview = photo_preview(data, ext)
        elif not _signature_matches(data, ext):
            raise ValueError("Signature mismatch")
    except ImportError:
        raise HTTPException(503, "Evidence format validation is unavailable.") from None
    except (OSError, ValueError, KeyError, SyntaxError, RuntimeError, struct.error, zipfile.BadZipFile,
            Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise HTTPException(422, "File contents do not match the evidence extension.") from None
    return {
        "originalFilename": name, "extension": ext, "category": category.value,
        "mimeType": mime, "sizeBytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(), "preview": preview, "source": upload.file,
    }
