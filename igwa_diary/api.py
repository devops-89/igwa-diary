"""
IGWA Police Case Diary — Python Microservice API
-------------------------------------------------
Single primary endpoint for the App/Flutter Team.
Accepts the 13-field OCR metadata payload, then in PARALLEL:
  1. Saves the case document to MongoDB 'cases' collection.
  2. Generates the official Form 120A Case Diary paragraphs + PDF.
Saves diary to 'case_diaries' and entries to 'case_diary_entries'.
Returns: case_id, diary_id, pdf_download_url.
"""

from fastapi import FastAPI, APIRouter, Depends, HTTPException, Request, Response, UploadFile, File, Form, Path, Query
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import APIKeyCookie, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, WithJsonSchema, field_validator
from typing import Annotated, List, Optional, Any
import os
import re
import hashlib
import json
import shutil
import asyncio
import threading
import urllib.parse
import logging
import datetime
import zoneinfo
from typing import Dict, Tuple
from uuid import uuid4
from contextlib import asynccontextmanager
from bson import ObjectId
from bson.errors import BSONError
from pymongo.errors import PyMongoError

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from igwa_diary.evidence import (
    EvidenceCategory, MAX_BATCH_SIZE, MAX_DESCRIPTION_LENGTH, MAX_FILES, validate_evidence_file,
)
from igwa_diary.auth import AuthenticatedRoute, AuthenticatedUser, trusted_origins
from igwa_diary.case_list import list_user_cases
from igwa_diary.history import CONVERSATION_HELP, ConversationId, DiaryHistory, conversation_error, record_result
from igwa_diary.models import (
    FIRMetadata, ApiResponse, CaseDiary, CaseDiaryEntry, CaseDiaryResponse, CaseListResponse, DiaryEntryResponse,
    AddProgressRequest, UpdateProgressRequest, LockDiaryRequest,
    parse_fir_metadata_from_dict,
    ParaphraseRequest, ParaphraseData, ParaphraseResponse
)
from igwa_diary import get_diary_markdown, get_diary_html, get_diary_pdf
from igwa_diary.generator import CaseDiaryGenerator
from igwa_diary.storage import upload_evidence_blob, sign_evidence_blob_url, delete_evidence_blob
from igwa_diary.formatters.pdf_formatter import PdfRenderError
from igwa_diary.publisher import (
    final_diary_pdf, render_case_pdf,
    publish_diary_pdf, publish_case_pdf, blob_pdf_filename, PdfPublishError,
)
from igwa_diary.llm_client import generate_progress_title, paraphrase_text, ParaphraseError
from igwa_diary.database import (
    get_db,
    validate_mongo_configuration,
    case_access_filter,
    is_db_connected,
    build_case_document,
    create_case_diary_once,
    find_case_for_fir,
    _fir_creation_lock,
    load_case_pdf_parts,
    finalized_pdf_url,
    latest_case_pdf_url,
    get_diary_from_mongodb,
    get_case_from_mongodb,
    get_entries_for_diary_from_mongodb,
    add_progress_entry_to_mongodb,
    update_progress_entry_in_mongodb,
    lock_diary_in_mongodb,
    current_pdf_url,
    _case_write_lock,
    changing_case_pdf_content,
    get_or_create_diary_for_date,
    reserve_evidence_numbers,
    save_evidence_batch,
    list_evidence_for_case,
    get_evidence_by_id,
    get_evidence_by_url,
    build_case_diary_model_from_db,
)

logger = logging.getLogger("igwa_diary.api")


# ==============================================================================
# Request Schema — Exact 13-field OCR Payload (as given by App Team)
# ==============================================================================

class FIRPayload(BaseModel):
    """FIR OCR metadata and the optional frontend diary summary."""
    conversation_id: ConversationId = Field(None, description=CONVERSATION_HELP)
    firNumber:       str            = Field(...,  alias="firNumber",        description="FIR Registration Number (e.g. 675/25)")
    policeStation:   str            = Field(...,  alias="policeStation",     description="थाना नाम (e.g. नगर, कंकड़बाग)")
    district:         str            = Field(...,  alias="district",           description="जिला (e.g. सारण, पटना)")
    caseNumber:      Optional[str]  = Field(None, alias="caseNumber",        description="Case / कांड सं० (यदि अलग हो)")
    firDate:         str            = Field(...,  alias="fIRDate",           description="FIR दर्ज होने की तिथि (DD/MM/YYYY or YYYY-MM-DD)")
    diaryDate:       Optional[str]  = Field(None, alias="diaryDate",         description="दैनिकी की तिथि (यदि FIR तिथि से अलग हो)")
    caseType:        Optional[str]  = Field(None, alias="caseType",          description="CRIMINAL | CYBER_CRIME | FINANCIAL_FRAUD | DOMESTIC_VIOLENCE | CIVIL | OTHER")
    incidentDate:    Optional[str]  = Field(None, alias="incidentDate",      description="घटना की तिथि")
    incidentLocation:Optional[str]  = Field(None, alias="incidentLocation", description="घटना का स्थान / Place of Occurrence")
    legalSection:    Optional[str]  = Field(None, alias="legalSection",      description="लागू धाराएं (e.g. धारा 303(2) BNS, 103(1) BNS)")
    complaintName:   str            = Field(...,  alias="complaintName",     description="वादी / शिकायतकर्ता का नाम")
    accusedPersons:  Optional[List[str]] = Field(None, alias="accusedPersons", description="अभियुक्त व्यक्तियों के नाम (list of strings)")
    firDocument:     Optional[str]  = Field(None, alias="firDocument",       description="FIR PDF दस्तावेज़ (file.pdf / URL / base64)")
    application:     Optional[str]  = Field(None, alias="application",       description="वादी का मूल आवेदन / प्रार्थना पत्र (Full Application Text)")
    title:           Optional[str]  = Field(None, alias="title",              description="केस शीर्षक / Case title")
    summary:         Optional[str]  = Field(None, description="Frontend-provided diary summary, stored as received")

    model_config = {"populate_by_name": True}


# ==============================================================================
# App Setup
# ==============================================================================

@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_mongo_configuration()
    yield


app = FastAPI(
    title="IGWA Police Case Diary API",
    description=(
        "**Single-endpoint Python Microservice** for the IGWA App Team.\n\n"
        "POST the 13-field OCR metadata payload → get `case_id`, `diary_id` and "
        "`pdf_download_url` back. The API stores the case in MongoDB **and** generates "
        "the Form 120A Case Diary PDF **in parallel**."
    ),
    version="3.0.0",
    lifespan=lifespan,
)

app.state.diary_origins = trusted_origins()
app.add_middleware(
    CORSMiddleware,
    allow_origins=app.state.diary_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT"],
    allow_headers=["*"],
)

generator = CaseDiaryGenerator()

# In-memory + disk PDF store
GENERATED_PDFS: Dict[str, Tuple[bytes, str]] = {}
OUTPUT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "output", "diaries")
EVIDENCE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "output", "evidence")
os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(EVIDENCE_DIR, exist_ok=True)


def _pdf_cache_path(diary_id: str) -> str:
    """
    Disk cache location of a diary PDF. The `.v3` suffix retires files cached before
    Form 120A got its single renderer.
    """
    return os.path.join(OUTPUT_DIR, f"{diary_id}.v3.pdf")


# Counts invalidations per diary, so a render started before a change is not cached after it.
_PDF_CACHE_GENERATION: Dict[str, int] = {}
_PDF_CACHE_LOCK = threading.Lock()


def _invalidate_diary_pdf_cache(diary_id: str) -> None:
    """Clears in-memory and disk PDF cache when diary entries or lock status change."""
    with _PDF_CACHE_LOCK:
        _PDF_CACHE_GENERATION[diary_id] = _PDF_CACHE_GENERATION.get(diary_id, 0) + 1
        GENERATED_PDFS.pop(diary_id, None)
        disk_path = _pdf_cache_path(diary_id)
        if os.path.exists(disk_path):
            try:
                os.remove(disk_path)
            except Exception:
                pass


def _serialize_doc(doc: Any) -> Any:
    """Recursively converts ObjectId and datetime to JSON-safe strings."""
    if isinstance(doc, ObjectId):
        return str(doc)
    if isinstance(doc, datetime.datetime):
        return doc.isoformat()
    if isinstance(doc, dict):
        return {k: _serialize_doc(v) for k, v in doc.items()}
    if isinstance(doc, list):
        return [_serialize_doc(v) for v in doc]
    return doc


def _get_base_url() -> str:
    """Returns the public base URL for constructing absolute PDF download links stored in DB."""
    base = os.environ.get("BASE_URL", "").rstrip("/")
    if not base:
        # Auto-derive from NGROK_DOMAIN if BASE_URL not set
        domain = os.environ.get("NGROK_DOMAIN", "")
        if domain:
            base = f"https://{domain.replace('https://', '').replace('http://', '')}"
    return base


def _retry_pdf_url(diary_id: str) -> str:
    return f"/python/api/diary/{diary_id}/sync-pdf"


def _publish_pdfs(case_id: str, diary_id: str, *, preserve_locked: bool = False) -> Dict[str, Any]:
    """
    Publishes the cumulative case PDF and the changed diary's own PDF, and returns the
    PDF response fields. Never raises: the change is already saved, and an error status
    would invite the client to submit it a second time.
    """
    urls: Dict[str, Optional[str]] = {"case": None, "diary": None}
    errors: List[str] = []
    # The diary goes first, so the cumulative PDF can copy a newly locked diary's final pages.
    for kind, publish, record_id in (("diary", publish_diary_pdf, diary_id),
                                     ("case", publish_case_pdf, case_id)):
        try:
            if kind == "diary" and preserve_locked:
                urls[kind] = publish(record_id, preserve_locked=True)
            else:
                urls[kind] = publish(record_id)
        except Exception as e:
            reason = str(e) if isinstance(e, PdfPublishError) else "The PDF could not be published."
            logger.warning(f"{kind} PDF not published for {kind} {record_id}: {reason}")
            errors.append(reason)

    fields: Dict[str, Any] = {
        "case_pdf_url": urls["case"],
        "case_pdf_status": "current" if urls["case"] else "failed",
        "pdf_download_url": urls["case"],
        "download_url": urls["case"],
        "diary_pdf_url": urls["diary"],
        "pdf_status": "current" if urls["case"] else "failed",
    }
    if errors:
        fields["pdf_error"] = errors[0]
        fields["retry_pdf_url"] = _retry_pdf_url(diary_id)
    return fields


def _publish_after_change(case_id: str, diary_id: str) -> Dict[str, Any]:
    _invalidate_diary_pdf_cache(diary_id)
    return _publish_pdfs(str(case_id), str(diary_id))


def _case_pdf_fields(case_id: str) -> Dict[str, Any]:
    """Read-only view of the cumulative PDF: its URL only while it is current."""
    url = latest_case_pdf_url(str(case_id))
    return {"case_pdf_url": url, "case_pdf_status": "current" if url else "outdated"}


# ==============================================================================
# Health Checks
# ==============================================================================

@app.get("/", tags=["Health"], summary="Root Health Check")
@app.get("/python", tags=["Health"], summary="Python Service Status")
@app.get("/python/health", tags=["Health"], summary="Python Service Health")
def health():
    db_ok = False
    try:
        db_ok = is_db_connected()
    except Exception:
        pass
    return {
        "service": "IGWA Police Case Diary API",
        "status": "online",
        "version": "3.0.0",
        "database": "connected" if db_ok else "disconnected",
        "primary_endpoint": "POST /python/api/process-fir-payload",
        "docs": "/docs"
    }


# ==============================================================================
# Main Router
# ==============================================================================

router = APIRouter(route_class=AuthenticatedRoute)
evidence_listing_router = APIRouter(route_class=AuthenticatedRoute)
case_listing_router = APIRouter(route_class=AuthenticatedRoute)


def _require_case(case_id: str, authenticated_user: str) -> Dict[str, Any]:
    case = get_case_from_mongodb(case_id, user_id=authenticated_user)
    if not case:
        raise HTTPException(404, "Case not found.")
    return case


def _require_diary(diary_id: str, authenticated_user: str, *, case_id: Optional[str] = None,
                   detail: str = "Case diary not found.") -> Dict[str, Any]:
    diary = get_diary_from_mongodb(diary_id)
    if (not diary or diary.get("deletedAt") is not None
            or (case_id is not None and diary.get("caseId") != case_id)
            or not get_case_from_mongodb(diary.get("caseId"), user_id=authenticated_user)):
        raise HTTPException(404, detail)
    return diary


def _require_entry(entry_id: str, authenticated_user: str, *, case_id: Optional[str] = None,
                   diary_id: Optional[str] = None) -> None:
    entry = (get_db()["case_diary_entries"].find_one({"_id": ObjectId(entry_id), "deletedAt": None})
             if ObjectId.is_valid(entry_id) else None)
    if (not entry or not entry.get("caseDiaryId")
            or (diary_id is not None and entry["caseDiaryId"] != diary_id)):
        raise HTTPException(404, "Progress entry not found.")
    diary = _require_diary(entry["caseDiaryId"], authenticated_user, case_id=case_id,
                           detail="Progress entry not found.")
    if entry.get("caseId") and entry["caseId"] != diary.get("caseId"):
        raise HTTPException(404, "Progress entry not found.")


def _diary_response(diary, summary: Optional[str] = None) -> CaseDiaryResponse:
    """The clean diary object returned to the app (only what Flutter needs)."""
    return CaseDiaryResponse(
        diary_number=diary.diary_number,
        summary=summary,
        entries=[
            DiaryEntryResponse(
                para_number=e.para_number,
                action_location=e.action_location,
                content=e.content
            )
            for e in diary.entries
        ]
    )


def _existing_diary_response(case_id: str, diary_doc: Dict[str, Any]) -> ApiResponse:
    """Answer to a repeated FIR: the case's latest diary; no diary or case data is written."""
    diary_id = str(diary_doc["_id"])
    case_doc = get_case_from_mongodb(case_id)
    entries = get_entries_for_diary_from_mongodb(diary_id)
    diary = build_case_diary_model_from_db(
        case_doc, diary_doc, entries, include_evidence_preview=not finalized_pdf_url(diary_doc, entries),
    )
    return ApiResponse(
        success=True,
        message=(
            f"A case diary already exists for this FIR. No new diary was created; "
            f"returning the latest one (Diary {diary.diary_number})."
        ),
        case_id=case_id,
        diary_id=diary_id,
        db_saved=True,
        diary_reused=True,
        case_diary=_diary_response(diary, diary_doc.get("summary")),
        markdown=get_diary_markdown(diary, include_checklist=True),
        **_publish_pdfs(case_id, diary_id, preserve_locked=True),
    )


class DiaryDetails(BaseModel):
    diary_id: str
    diaryNo: str
    isDiaryLocked: bool


def _diary_details(doc):
    number = doc.get("diaryNo")
    locked = doc.get("isLocked")
    if not doc.get("_id") or not str(number).isdigit() or not isinstance(locked, bool):
        return {}
    return {"diary_details": DiaryDetails(
        diary_id=str(doc["_id"]), diaryNo=str(number).zfill(2), isDiaryLocked=locked,
    ).model_dump()}


class FIRResponse(ApiResponse):
    diary_details: Optional[DiaryDetails] = None
    conversation_id: str


def _check_fir_conversation(history, case_data, session=None):
    existing_case = find_case_for_fir(case_data, history.user_id, session=session)
    history.require_compatible(str(existing_case["_id"]) if existing_case else None, session)
    return existing_case


def _save_linked_fir(user_id, history, case_data, diary, diary_id, summary):
    attempted_result = None

    def save(session):
        nonlocal attempted_result
        existing_case = (_check_fir_conversation(history, case_data, session) if history
                         else find_case_for_fir(case_data, user_id, session=session))
        # Each transaction attempt gets its own mutable case input.
        result = create_case_diary_once(
            dict(case_data), diary, diary_id, _pdf_cache_path(diary_id),
            user_id=user_id, summary=summary, session=session,
        )
        case_id, existing_diary, saved = result
        if not case_id or not (saved or existing_diary):
            raise HTTPException(503, "The case and diary could not be saved.")
        resolved = DiaryHistory.resolve(
            user_id, str(history.conversation_id) if history else None,
            case={**case_data, "_id": case_id}, session=session,
        )
        attempted_result = result, existing_case is None, resolved
        return attempted_result

    try:
        with _fir_creation_lock:
            return DiaryHistory.transaction(save)
    except PyMongoError as exc:
        if exc.has_error_label("UnknownTransactionCommitResult"):
            # Verify the proposed diary before the caller can treat this as retryable.
            if attempted_result:
                (case_id, existing_diary, _), _, resolved = attempted_result
                try:
                    if (resolved.owned().get("case_id") == case_id
                            and (existing_diary or get_diary_from_mongodb(diary_id))):
                        return attempted_result
                except (PyMongoError, HTTPException):
                    pass
            logger.error("FIR transaction commit was not confirmed for diary %s", diary_id)
            raise HTTPException(503, "Case diary save outcome is uncertain. Check the case before resubmitting.") from None
        raise HTTPException(503, "The case and diary could not be saved.") from None


def _record_fir(history, response, fir_number, operation_id, case_created):
    case_ref = {"case_id": response.case_id}
    diary_ref = {**case_ref, "diary_id": response.diary_id}
    fir = {"fir_number": fir_number}
    events = []
    if case_created:
        events.extend([
            ("user", "text", "Create a case from this FIR.", case_ref, {**fir, "action": "case_creation_request"}),
            ("assistant", "case_created", "Case created successfully.", case_ref, fir),
        ])
    events.extend([
        ("user", "diary_request", "Generate a case diary from this FIR.", diary_ref, fir),
        ("assistant", "diary_generated", response.message, diary_ref,
         {**fir, "diary_number": response.case_diary.diary_number, "diary_reused": response.diary_reused,
          "pdf_status": response.pdf_status, "pdf_download_url": response.pdf_download_url}),
    ])
    fields = _diary_details(get_diary_from_mongodb(response.diary_id) or {})
    return FIRResponse(**fields, **record_result(history, response.model_dump(), f"fir/{operation_id}", response.case_id, events))


@router.post(
    "/process-fir-payload",
    response_model=FIRResponse,
    summary="Process OCR FIR Payload → Generate Diary + Save to DB",
    description=(
        "**Primary endpoint for the Flutter/App Team.**\n\n"
        "Send the 13-field OCR metadata payload. The API will:\n"
        "- **Save** the case document into MongoDB `cases` collection (NestJS schema).\n"
        "- **Generate** the official Form 120A Case Diary paragraphs and PDF.\n"
        "- **Persist** the diary into `case_diaries` and entries into `case_diary_entries`.\n\n"
        "Returns `case_id`, `diary_id` (unique MongoDB ObjectIds), `pdf_download_url` (cumulative case PDF) "
        "and `diary_pdf_url`.\n\n"
        "If this FIR (same number, police station and district) already has a diary, nothing new is "
        "created: the latest diary is returned with `diary_reused` = true. "
        + CONVERSATION_HELP
    ),
    responses={404: {"description": "Conversation not found or unavailable to this user"},
               409: {"description": "Conversation linked to a different case"}},
)
async def process_fir_payload(payload: FIRPayload, authenticated_user: AuthenticatedUser):
    """
    Accepts the 13-field OCR FIR payload, generates Case Diary 01 and saves it.
    """
    committed_history = None
    try:
        history = None
        if payload.conversation_id is not None:
            history = await asyncio.to_thread(DiaryHistory.resolve, authenticated_user, payload.conversation_id)
        # Convert the typed Pydantic model → dict (using field aliases as keys)
        raw = payload.model_dump(by_alias=True, exclude={"summary", "conversation_id"})

        # Parse into FIRMetadata (the internal rich model used by the generator)
        meta = parse_fir_metadata_from_dict(raw)
        if meta is None:
            raise HTTPException(status_code=400, detail="Could not parse FIR metadata from payload.")

        # Build the MongoDB 'cases' document matching the NestJS Case entity schema
        case_data = build_case_document(meta, raw_payload=raw, user_id=authenticated_user)
        if history:
            try:
                await asyncio.to_thread(_check_fir_conversation, history, case_data)
            except PyMongoError:
                raise HTTPException(503, "Conversation history is unavailable.") from None

        def _generate_diary():
            diary = generator.generate(meta, diary_number="01", use_bns_modern=True)
            md  = get_diary_markdown(diary, include_checklist=True)
            try:
                pdf = get_diary_pdf(diary)
            except PdfRenderError as e:
                # The case is still saved; retry_pdf_url publishes the PDF later.
                logger.error(f"Initial diary PDF failed: {e}")
                pdf = None
            return diary, md, pdf

        diary, md_output, pdf_bytes = await asyncio.to_thread(_generate_diary)

        # ------------------------------------------------------------------
        # Persistence: one case per FIR, and no second Diary 01
        # ------------------------------------------------------------------
        diary_id = str(ObjectId())
        (case_id, existing_diary, db_saved), case_created, committed_history = await asyncio.to_thread(
            _save_linked_fir, authenticated_user, history, case_data, diary, diary_id, payload.summary,
        )

        if existing_diary:
            response = await asyncio.to_thread(_existing_diary_response, case_id, existing_diary)
            return await asyncio.to_thread(
                _record_fir, committed_history, response, payload.firNumber, diary_id, case_created,
            )

        filename = blob_pdf_filename(diary.fir_number, diary_id)

        if pdf_bytes:
            # 1. Memory cache
            GENERATED_PDFS[diary_id] = (pdf_bytes, filename)

            # 2. Local disk cache
            try:
                with open(_pdf_cache_path(diary_id), "wb") as f:
                    f.write(pdf_bytes)
            except Exception as e:
                logger.warning(f"PDF disk write error: {e}")

        # 3. Vercel Blob. No fallback to the microservice URL: without a Blob URL none is returned.
        pdf = await asyncio.to_thread(_publish_pdfs, case_id, diary_id)
        message = "Case saved to MongoDB and Case Diary 01 generated successfully."
        if pdf["pdf_status"] == "failed":
            message += (" The PDF could not be generated." if pdf.get("pdf_error") == "PDF generation failed."
                        else " The PDF could not be uploaded to Blob Storage.")
            message += " Do not resubmit this request; call retry_pdf_url."

        response = ApiResponse(
            success=True,
            message=message,
            case_id=case_id,
            diary_id=diary_id,
            db_saved=db_saved,
            case_diary=_diary_response(diary, payload.summary),
            markdown=md_output,
            **pdf,
        )
        return await asyncio.to_thread(
            _record_fir, committed_history, response, payload.firNumber, diary_id, case_created,
        )
    except HTTPException as exc:
        raise conversation_error(exc, committed_history)
    except Exception as e:
        logger.error(f"process_fir_payload error: {e}", exc_info=True)
        raise conversation_error(HTTPException(500, f"Internal error: {str(e)}"), committed_history)


# ==============================================================================
# PDF Download  — Flutter calls this URL to get the Form 120A PDF
# ==============================================================================

@router.get(
    "/download-pdf/{diary_id}",
    summary="Download Form 120A PDF by Diary ID (Flutter)",
    description="Returns the court-admissible Bihar Police Schedule 47 Form 120A PDF for the given `diary_id`."
)
def download_pdf(diary_id: str, authenticated_user: AuthenticatedUser):
    """
    Retrieval order:
    1. In-memory cache (instant)
    2. Disk cache  output/diaries/<diary_id>.v3.pdf
    3. MongoDB reconstruction on demand
    """
    diary_doc = _require_diary(diary_id, authenticated_user, detail="Case Diary PDF not found.")

    generation = _PDF_CACHE_GENERATION.get(diary_id, 0)

    # 1. Memory
    item = GENERATED_PDFS.get(diary_id)
    if item:
        pdf_bytes, filename = item
        return _pdf_response(pdf_bytes, filename)

    # 2. Disk
    disk_path = _pdf_cache_path(diary_id)
    if os.path.exists(disk_path):
        with open(disk_path, "rb") as f:
            pdf_bytes = f.read()
        filename = f"case_diary_{diary_id}.pdf"
        GENERATED_PDFS[diary_id] = (pdf_bytes, filename)
        return _pdf_response(pdf_bytes, filename)

    # 3. A locked diary's published file, otherwise a render of the persisted content
    try:
        case_doc = get_case_from_mongodb(diary_doc.get("caseId"))
        if case_doc:
            entries_docs = get_entries_for_diary_from_mongodb(diary_id)
            final_url = finalized_pdf_url(diary_doc, entries_docs)
            if final_url:
                pdf_bytes = final_diary_pdf(final_url)
                filename = f"case_diary_{diary_id}.pdf"
            else:
                diary = build_case_diary_model_from_db(case_doc, diary_doc, entries_docs)
                pdf_bytes = get_diary_pdf(diary)
                safe_fir = diary.fir_number.replace("/", "_").replace("[", "").replace("]", "").strip() or "01"
                filename = f"case_diary_{diary.police_station}_{safe_fir}_{diary.diary_number}.pdf"
            with _PDF_CACHE_LOCK:
                if _PDF_CACHE_GENERATION.get(diary_id, 0) == generation:
                    GENERATED_PDFS[diary_id] = (pdf_bytes, filename)
                    try:
                        with open(disk_path, "wb") as f:
                            f.write(pdf_bytes)
                    except Exception:
                        pass
            return _pdf_response(pdf_bytes, filename)
    except Exception as e:
        logger.error(f"DB PDF reconstruction error for {diary_id}: {type(e).__name__}: {e}")
        raise HTTPException(
            status_code=503,
            detail=f"The Case Diary PDF could not be produced. Retry with {_retry_pdf_url(diary_id)}.",
        ) from None

    raise HTTPException(status_code=404, detail="Case Diary PDF not found.")


def _pdf_response(pdf_bytes: bytes, filename: str) -> Response:
    ascii_name = "case_diary_form_120a.pdf"
    encoded = urllib.parse.quote(filename)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{encoded}"}
    )


# ==============================================================================
# Lookup Endpoints (Flutter / NestJS read-side)
# ==============================================================================

@case_listing_router.get(
    "/cases",
    response_model=CaseListResponse,
    summary="List cases visible to the authenticated user",
    openapi_extra={"security": [{"EvidenceBearer": []}, {"EvidenceCookie": []}]},
    responses={
        401: {"description": "Missing, invalid or expired access token"},
        200: {"content": {"application/json": {"examples": {
            "success": {"value": {
                "success": True, "statusCode": 200,
                "data": [{
                    "id": "6b0c20daa2d7ce4569c928bc", "conversation_id": "6b1138e3249320690cd61e8d",
                    "status": "ASSIGNED",
                    "title": "Case 0286/2026", "firNumber": "0286/2026",
                    "firDate": "2026-12-01T00:00:00Z", "firDocument": None,
                    "policeStation": "कसबा", "district": "पूर्णियाँ", "firRegisteredBy": "परीक्षण",
                    "accusedPersons": ["अज्ञात"], "legalSections": ["BNS 303"],
                    "incidentDate": "2026-12-01T00:00:00Z", "incidentLocation": None,
                    "assignedToId": "111111111111111111111111", "assignedAt": "2026-12-01T08:00:00Z",
                    "assignedById": "111111111111111111111111", "casePreview": None,
                    "summary": "Initial scene inspection.", "casePdfUrl": None,
                    "case_pdf_url": None, "case_pdf_status": "outdated", "deletedAt": None,
                    "createdAt": "2026-12-01T08:00:00Z", "updatedAt": "2026-12-01T08:00:00Z",
                }],
                "meta": {
                    "total": 1, "page": 1, "limit": 10, "totalPages": 1,
                    "has_next": False, "has_previous": False,
                },
            }},
            "empty": {"value": {
                "success": True, "statusCode": 200, "data": [],
                "meta": {
                    "total": 0, "page": 1, "limit": 10, "totalPages": 0,
                    "has_next": False, "has_previous": False,
                },
            }},
        }}}},
    },
)
def get_case_list(
    authenticated_user: AuthenticatedUser,
    page: int = Query(1, ge=1, description="One-based page number. Pages beyond the last return an empty array."),
    limit: int = Query(10, ge=1, le=100, description="Number of cases per page, from 1 to 100."),
) -> CaseListResponse:
    """List active cases newest first using Bearer authentication or an accessToken cookie."""
    return list_user_cases(authenticated_user, page, limit)


@router.get(
    "/case/{case_id}/diaries",
    summary="List all Diaries for a Case"
)
def list_case_diaries(case_id: str, authenticated_user: AuthenticatedUser):
    """
    Returns all generated diary records (with download URLs, dates, and lock status) for a given `case_id`.
    `pdf_url` / `download_url` are null while `pdf_status` is `outdated`.
    """
    _require_case(case_id, authenticated_user)
    try:
        db = get_db()
        diaries = []
        for d in db["case_diaries"].find({"caseId": str(case_id), "deletedAt": None}).sort("diaryNo", 1):
            d_id = str(d["_id"])
            entries = get_entries_for_diary_from_mongodb(d_id)
            pdf_url = finalized_pdf_url(d, entries) or current_pdf_url(d, entries)
            diaries.append({
                "diary_id": d_id,
                **_diary_details(d),
                "case_id": d.get("caseId"),
                "diary_no": d.get("diaryNo"),
                "diary_number": str(d.get("diaryNo", 1)).zfill(2),
                "diary_date": d.get("diaryDate"),
                "summary": d.get("summary"),
                "status": "LOCKED" if d.get("isLocked", False) else d.get("status", "OPEN"),
                "is_locked": d.get("isLocked", False),
                "locked_at": d.get("lockedAt").isoformat() if isinstance(d.get("lockedAt"), datetime.datetime) else d.get("lockedAt"),
                "entry_count": len(entries),
                "para_range": f"{entries[0].get('paraNumber')} - {entries[-1].get('paraNumber')}" if entries else None,
                "pdf_url": pdf_url,
                "diary_pdf_url": pdf_url,
                "download_url": pdf_url,
                "pdf_status": "current" if pdf_url else "outdated",
                "created_at": d.get("createdAt").isoformat() if isinstance(d.get("createdAt"), datetime.datetime) else d.get("createdAt"),
                "updated_at": d.get("updatedAt").isoformat() if isinstance(d.get("updatedAt"), datetime.datetime) else d.get("updatedAt"),
            })
        case_pdf = _case_pdf_fields(case_id)
        return {"success": True, "case_id": case_id, "count": len(diaries), "diaries": diaries,
                "pdf_download_url": case_pdf["case_pdf_url"], **case_pdf}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get(
    "/diary/{diary_id}",
    summary="Get Diary Details & Paragraph Entries"
)
def get_diary_details(diary_id: str, authenticated_user: AuthenticatedUser):
    """
    Returns diary metadata, lock status, download URL, and all paragraph entries for a `diary_id`.
    The download URLs are null while `pdf_status` is `outdated`.
    """
    diary_doc = _require_diary(diary_id, authenticated_user)

    entries = []
    entry_docs = get_entries_for_diary_from_mongodb(diary_id)
    for e in entry_docs:
        content = e.get("entryText", {}).get("hi") if isinstance(e.get("entryText"), dict) else str(e.get("entryText", ""))
        entries.append({
            "entry_id": str(e["_id"]),
            "diary_id": diary_id,
            "case_id": e.get("caseId") or diary_doc.get("caseId"),
            "entry_number": e.get("entryNumber"),
            "para_number": e.get("paraNumber"),
            "action_location": e.get("actionLocation"),
            "activity_date": e.get("activityDate"),
            "activity_time": e.get("activityTime"),
            "content": content,
            "category": e.get("category"),
            "evidence_ids": e.get("evidenceIds", []),
            "supported_urls": e.get("supportedUrls", []),
            "created_by": e.get("createdById"),
            "created_at": e.get("createdAt").isoformat() if isinstance(e.get("createdAt"), datetime.datetime) else e.get("createdAt"),
            "updated_at": e.get("updatedAt").isoformat() if isinstance(e.get("updatedAt"), datetime.datetime) else e.get("updatedAt"),
        })

    pdf_url = finalized_pdf_url(diary_doc, entry_docs) or current_pdf_url(diary_doc, entry_docs)
    return {
        "success": True,
        "diary_id": str(diary_doc["_id"]),
        "case_id": diary_doc.get("caseId"),
        "diary_no": diary_doc.get("diaryNo"),
        "diary_number": str(diary_doc.get("diaryNo", 1)).zfill(2),
        "diary_date": diary_doc.get("diaryDate"),
        "summary": diary_doc.get("summary"),
        "status": "LOCKED" if diary_doc.get("isLocked", False) else diary_doc.get("status", "OPEN"),
        "is_locked": diary_doc.get("isLocked", False),
        "locked_at": diary_doc.get("lockedAt").isoformat() if isinstance(diary_doc.get("lockedAt"), datetime.datetime) else diary_doc.get("lockedAt"),
        "locking_signature": _serialize_doc(diary_doc.get("lockingSignature")),
        "pdf_download_url": pdf_url,
        "diary_pdf_url": pdf_url,
        "download_url": pdf_url,
        "pdf_status": "current" if pdf_url else "outdated",
        **_case_pdf_fields(diary_doc.get("caseId")),
        "created_at": diary_doc.get("createdAt").isoformat() if isinstance(diary_doc.get("createdAt"), datetime.datetime) else diary_doc.get("createdAt"),
        "updated_at": diary_doc.get("updatedAt").isoformat() if isinstance(diary_doc.get("updatedAt"), datetime.datetime) else diary_doc.get("updatedAt"),
        "entries": entries
    }


# ==============================================================================
# Complete Case Diary APIs (JSON & PDF across all chronological daily diaries)
# ==============================================================================

class CompleteDiaryEvidenceRef(BaseModel):
    model_config = ConfigDict(extra="allow")

    evidenceId: Optional[str] = None
    url: Optional[str] = None
    type: Optional[str] = None
    filename: Optional[str] = None
    uploadedEvidence: Optional[bool] = None
    typeLabel: Optional[str] = None
    uploadDate: Optional[str] = None
    uploadTime: Optional[str] = None
    photoStatement: Optional[str] = None
    description: Optional[str] = None


class CompleteDiaryEntryResponse(CaseDiaryEntry):
    evidence_refs: Optional[list[CompleteDiaryEvidenceRef]] = Field(default_factory=list)


class CompleteDiaryItemResponse(CaseDiary):
    diary_id: str
    summary: Optional[str] = None
    entries: list[CompleteDiaryEntryResponse]


class CompleteDiaryResponse(BaseModel):
    success: bool
    case_id: str
    fir_number: Optional[str]
    total_diaries: int
    pdf_url: str
    case_pdf_url: Optional[str]
    case_pdf_status: str
    diaries: list[CompleteDiaryItemResponse]


@router.get(
    "/case/{case_id}/complete-diary",
    summary="Get Complete Case Diary by Case ID (JSON)",
    responses={200: {"model": CompleteDiaryResponse}},
)
def get_complete_case_diary_json(case_id: str, authenticated_user: AuthenticatedUser):
    """Returns all daily diaries and their entries for `case_id` in chronological order."""
    case_doc = _require_case(case_id, authenticated_user)

    db = get_db()
    diary_docs = list(db["case_diaries"].find({"caseId": str(case_id), "deletedAt": None}).sort("diaryNo", 1))
    if not diary_docs:
        raise HTTPException(status_code=404, detail="No diaries found for this case.")

    evidence_docs = list_evidence_for_case(case_id)
    evidence_by_id = {doc["evidenceId"]: doc for doc in evidence_docs if doc.get("evidenceId")}
    evidence_by_url = {doc[key]: doc for doc in evidence_docs
                       for key in ("url", "fileUrl", "blobUrl") if doc.get(key)}
    diaries_out = []
    for d in diary_docs:
        d_id = str(d["_id"])
        entries_docs = get_entries_for_diary_from_mongodb(d_id)
        model = build_case_diary_model_from_db(case_doc, d, entries_docs, include_evidence_preview=False)
        diary = model.model_dump()
        for entry in diary["entries"]:
            for ref in entry["evidence_refs"] or []:
                ref.pop("preview", None)
                url = ref.get("url") or ""
                evidence = (evidence_by_url.get(url) or evidence_by_url.get(url.partition("?")[0])
                            or evidence_by_id.get(ref.get("evidenceId")))
                if evidence:
                    ref["url"] = _resolve_evidence_url(evidence)
        diaries_out.append({
            "diary_id": d_id,
            "summary": d.get("summary"),
            **diary
        })

    return {
        "success": True,
        "case_id": case_id,
        "fir_number": case_doc.get("firNumber"),
        "total_diaries": len(diaries_out),
        "pdf_url": f"/python/api/case/{case_id}/complete-diary/pdf",
        **_case_pdf_fields(case_id),
        "diaries": diaries_out,
    }


@router.get(
    "/case/{case_id}/complete-diary/pdf",
    summary="Get Complete Case Diary by Case ID (PDF)"
)
def get_complete_case_diary_pdf_endpoint(case_id: str, authenticated_user: AuthenticatedUser):
    """Combines all chronological daily diaries for `case_id` into one official Form 120A PDF."""
    case_doc = _require_case(case_id, authenticated_user)

    if not get_db()["case_diaries"].find_one({"caseId": str(case_id), "deletedAt": None}):
        raise HTTPException(status_code=404, detail="No diaries found for this case.")
    try:
        _, models, final_urls = load_case_pdf_parts(str(case_id))
        pdf_bytes = render_case_pdf(models, final_urls)
    except Exception as e:
        logger.error(f"Complete diary PDF failed for case {case_id}: {type(e).__name__}: {e}")
        raise HTTPException(status_code=503, detail="The complete Case Diary PDF could not be produced.") from None
    safe_fir = str(case_doc.get("firNumber", case_id)).replace("/", "_").strip()
    return _pdf_response(pdf_bytes, f"complete_case_diary_{safe_fir}.pdf")


# ==============================================================================
# Investigation Progress APIs (Date-wise Diary + Sequential Numbering + History)
# ==============================================================================

_PROGRESS_RESPONSES = {
    200: {
        "description": (
            "Progress saved. `case_pdf_url`, `pdf_download_url` and `download_url` give the current cumulative "
            "case PDF. `diary_pdf_url` gives the PDF of the diary which received the entry. "
            "A null URL comes with `pdf_error` and `retry_pdf_url`; the progress must not be submitted again. "
            "The response includes the resolved `conversation_id`."
        ),
        "content": {"application/json": {"example": {
            "success": True,
            "message": "Investigation progress recorded.",
            "entry_id": "6b0c0db277098d26f5a3a327",
            "diary_id": "6b0c0db277098d26f5a3a325",
            "case_id": "6b0c0db277098d26f5a3a324",
            "conversation_id": "692eb1a4f02c71a79e91b001",
            "title": "CCTV फुटेज की खोजबीन",
            "para_number": "(05)",
            "diary_number": "02",
            "diary_date": "30/11/26",
            "activity_date": "29/11/26",
            "activity_time": "14:30:05",
            "created_at": "2026-11-29T09:00:05.123000",
            "case_pdf_url": "https://STORE_ID.public.blob.vercel-storage.com/case_diaries/case_diary_0086_2026_complete_6b0c0db277098d26f5a3a324-UNIQUE_SUFFIX.pdf",
            "case_pdf_status": "current",
            "pdf_download_url": "https://STORE_ID.public.blob.vercel-storage.com/case_diaries/case_diary_0086_2026_complete_6b0c0db277098d26f5a3a324-UNIQUE_SUFFIX.pdf",
            "download_url": "https://STORE_ID.public.blob.vercel-storage.com/case_diaries/case_diary_0086_2026_complete_6b0c0db277098d26f5a3a324-UNIQUE_SUFFIX.pdf",
            "diary_pdf_url": "https://STORE_ID.public.blob.vercel-storage.com/case_diaries/case_diary_0086_2026_6b0c0db277098d26f5a3a325-UNIQUE_SUFFIX.pdf",
            "pdf_status": "current",
        }}},
    },
    404: {"description": "Case, diary, or owned conversation not found."},
    409: {"description": "Conversation linked to a different case."},
}


class ConversationProgressRequest(AddProgressRequest):
    conversation_id: ConversationId = Field(None, description=CONVERSATION_HELP)


class CaseProgressRequest(ConversationProgressRequest):
    progress_date: Optional[str] = Field(
        None, pattern=r"^[0-9]{2}-[0-9]{2}-[0-9]{4}$",
        description="Progress date (DD-MM-YYYY). Defaults to today's date in Asia/Kolkata.",
    )

    @field_validator("progress_date")
    @classmethod
    def validate_progress_date(cls, value: Optional[str]) -> Optional[str]:
        if value is not None:
            datetime.datetime.strptime(value, "%d-%m-%Y")
        return value


@router.post(
    "/case/{case_id}/progress",
    summary="Add Investigation Progress (Auto-resolves Date-wise Diary)",
    responses={
        **_PROGRESS_RESPONSES,
        200: {
            **_PROGRESS_RESPONSES[200],
            "content": {"application/json": {"example": {
                **_PROGRESS_RESPONSES[200]["content"]["application/json"]["example"],
                "progress_date": "29-11-2026",
            }}},
        },
    },
)
def add_case_progress(case_id: str, req: CaseProgressRequest, authenticated_user: AuthenticatedUser):
    """
    Adds an investigation progress entry for `case_id`.

    - `progress` is the only required field.
    - `progress_date` selects the date in DD-MM-YYYY and defaults to today in Asia/Kolkata.
    - Entries keep their selected dates and share the latest diary until it is locked.
      The next entry after locking starts a new numbered diary.
    - `pdf_download_url` / `download_url`: Blob URL of the cumulative case PDF (all diaries).
    - `diary_pdf_url`: Blob URL of the diary that received the entry.
    - The daily closure statement is not added here; it is added when the diary is locked.
    - `activity_time` comes from the server clock in Asia/Kolkata.
    - A short Hindi title is auto-generated via Gemini and stored once in MongoDB.
    - Assigns the next sequential paragraph number.
    """
    return _add_progress(
        case_id, req, authenticated_user,
        requested_progress_date=getattr(req, "progress_date", None),
        include_progress_date=True,
    )


def _add_progress(case_id: str, req: AddProgressRequest, authenticated_user: str, *,
                  requested_progress_date: Optional[str] = None, include_progress_date: bool = False):
    # Validate progress is non-empty / non-whitespace
    if not req.progress or not req.progress.strip():
        raise HTTPException(status_code=422, detail="progress cannot be empty or whitespace.")

    case_doc = _require_case(case_id, authenticated_user)
    history_case_id = str(case_doc["_id"])
    history = DiaryHistory.resolve(authenticated_user, getattr(req, "conversation_id", None), case=case_doc)

    # --- Auto-generate date and time from server clock (Asia/Kolkata) ---
    try:
        import zoneinfo
        ist = zoneinfo.ZoneInfo("Asia/Kolkata")
    except Exception:
        import datetime as _dt
        ist = _dt.timezone(datetime.timedelta(hours=5, minutes=30))
    now_ist = datetime.datetime.now(ist)
    progress_date = requested_progress_date
    if progress_date is None:
        progress_date = now_ist.strftime("%d-%m-%Y")
    logger.debug("Progress date received=%r resolved=%s", requested_progress_date, progress_date)
    auto_time = now_ist.strftime("%H:%M:%S")        # HH:MM:SS

    # --- Generate short Hindi title via Gemini (never fails the request) ---
    from igwa_diary.llm_client import generate_progress_title
    title = generate_progress_title(req.progress.strip())

    try:
        entry_doc = add_progress_entry_to_mongodb(
            case_id=case_id,
            progress=req.progress.strip(),
            activity_time=auto_time,
            action_location=title,          # title goes into left-column action_location
            evidence_ids=[],
            created_by=authenticated_user,
            diary_id=None,
            title=title,
            progress_date=progress_date,
        )
        pdf = _publish_after_change(case_id, entry_doc["caseDiaryId"])
        target = get_diary_from_mongodb(entry_doc["caseDiaryId"]) or {}
        message = "Investigation progress recorded."
        if pdf["pdf_status"] == "failed":
            message += (" The updated PDF could not be published. Do not resubmit the progress; "
                        "call retry_pdf_url.")
        response = {
            "success": True,
            "message": message,
            "entry_id": str(entry_doc["_id"]),
            "diary_id": entry_doc["caseDiaryId"],
            **_diary_details(target),
            "case_id": case_id,
            "title": entry_doc.get("title", ""),
            "para_number": entry_doc["paraNumber"],
            "diary_number": str(target.get("diaryNo", "")).zfill(2) if target else None,
            "diary_date": target.get("diaryDate"),
            "activity_date": entry_doc["activityDate"],
            "activity_time": entry_doc["activityTime"],
            "created_at": entry_doc["createdAt"].isoformat(),
            **pdf,
        }
        if include_progress_date:
            response["progress_date"] = entry_doc["progressDate"]
        case_ref = {"case_id": history_case_id}
        entry_ref = {**case_ref, "diary_id": response["diary_id"], "entry_id": response["entry_id"]}
        return record_result(history, response, f"progress/{response['entry_id']}", history_case_id, [
            ("user", "progress_request", req.progress, case_ref, {}),
            ("assistant", "progress_added", message, entry_ref,
             {key: response[key] for key in ("diary_number", "para_number", "title", "activity_date",
                                              "activity_time", "pdf_status", "pdf_download_url")}),
        ])
    except PermissionError as pe:
        raise conversation_error(HTTPException(403, str(pe)), history)
    except ValueError as ve:
        raise conversation_error(HTTPException(400, str(ve)), history)
    except Exception as e:
        raise conversation_error(HTTPException(500, str(e)), history)


@router.post(
    "/diary/{diary_id}/progress",
    summary="Add Investigation Progress to a Diary",
    responses=_PROGRESS_RESPONSES,
)
def add_diary_progress(diary_id: str, req: ConversationProgressRequest, authenticated_user: AuthenticatedUser):
    """
    Adds progress to the current open diary for this case, creating one after a lock.
    The response identifies the diary that received the entry.
    """
    diary_doc = _require_diary(diary_id, authenticated_user)
    return _add_progress(str(diary_doc["caseId"]), req, authenticated_user)


@router.get(
    "/diary/{diary_id}/progress",
    summary="Retrieve Investigation Progress & History for a Diary"
)
def get_diary_progress(diary_id: str, authenticated_user: AuthenticatedUser):
    """Returns all investigation progress entries and their edit history for `diary_id`."""
    diary_doc = _require_diary(diary_id, authenticated_user)

    entries = get_entries_for_diary_from_mongodb(diary_id)
    items = []
    for e in entries:
        text = e.get("entryText", {}).get("hi") if isinstance(e.get("entryText"), dict) else str(e.get("entryText", ""))
        items.append({
            "entry_id": str(e["_id"]),
            "case_id": e.get("caseId") or diary_doc.get("caseId"),
            "diary_id": diary_id,
            "para_number": e.get("paraNumber"),
            "action_location": e.get("actionLocation"),
            "description": text,
            "activity_date": e.get("activityDate"),
            "activity_time": e.get("activityTime"),
            "created_by": e.get("createdById"),
            "created_at": e.get("createdAt").isoformat() if isinstance(e.get("createdAt"), datetime.datetime) else e.get("createdAt"),
            "updated_at": e.get("updatedAt").isoformat() if isinstance(e.get("updatedAt"), datetime.datetime) else e.get("updatedAt"),
            "evidence_ids": e.get("evidenceIds", []),
            "supported_urls": e.get("supportedUrls", []),
            "history": _serialize_doc(e.get("history", [])),
        })
    return {
        "success": True,
        "diary_id": diary_id,
        "case_id": diary_doc.get("caseId"),
        "is_locked": diary_doc.get("isLocked", False),
        "count": len(items),
        "progress": items,
    }


@router.put(
    "/progress/{entry_id}",
    summary="Update Investigation Progress Entry (if Diary is OPEN)"
)
def update_progress(entry_id: str, req: UpdateProgressRequest, authenticated_user: AuthenticatedUser):
    """
    Updates an investigation progress entry. Blocked if the diary is LOCKED (403).
    Only entries created through the Progress API can be edited: the case introduction with
    the original application (paragraph 02), the opening and closing paragraphs and evidence
    paragraphs are protected (403).
    """
    _require_entry(entry_id, authenticated_user)
    try:
        updated = update_progress_entry_in_mongodb(
            entry_id=entry_id,
            description=req.description,
            action_location=req.action_location,
            activity_date=req.activity_date,
            activity_time=req.activity_time,
            evidence_ids=req.evidence_ids,
            updated_by=authenticated_user,
            reason=req.reason,
        )
        diary_doc = get_diary_from_mongodb(updated["caseDiaryId"]) or {}
        pdf = _publish_after_change(updated.get("caseId") or diary_doc.get("caseId"), updated["caseDiaryId"])
        message = "Progress entry updated."
        if pdf["pdf_status"] == "failed":
            message += " The updated PDF could not be published; call retry_pdf_url."
        return {
            "success": True,
            "message": message,
            "entry": _serialize_doc(updated),
            **_diary_details(diary_doc),
            **pdf,
        }
    except PermissionError as pe:
        raise HTTPException(status_code=403, detail=str(pe))
    except ValueError as ve:
        raise HTTPException(status_code=404, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ==============================================================================
# Diary Lock & Digital Signature API
# ==============================================================================

class ConversationLockRequest(LockDiaryRequest):
    conversation_id: ConversationId = Field(None, description=CONVERSATION_HELP)


@router.post(
    "/diary/{diary_id}/lock",
    summary="Explicitly Lock Case Diary with Signature",
    responses={200: {"description": "Diary locked. The response includes the resolved conversation_id."},
               404: {"description": "Diary or conversation not found"},
               409: {"description": "Conversation linked to a different case"}},
)
def lock_diary(diary_id: str, authenticated_user: AuthenticatedUser, req: Optional[ConversationLockRequest] = None):
    """
    Explicitly locks a Case Diary. Records timestamp, officer, digital signature,
    and audit trail, making that diary (only) read-only. Later progress goes to the
    next numbered diary.

    On a successful lock the statement
    `आज का कांड दैनिकी लिखना बंद किया। अनुसंधान जारी है।`
    is appended as the final paragraph. Locking an already locked diary returns 400
    and changes nothing.

    The cumulative case PDF and the final diary PDF are then uploaded. If only the upload fails, the diary
    stays locked, `pdf_status` is `failed` and `retry_pdf_url` publishes it.
    """
    diary_doc = _require_diary(diary_id, authenticated_user)
    case_id = diary_doc["caseId"]
    conversation_id = getattr(req, "conversation_id", None)
    case_doc = _require_case(case_id, authenticated_user)
    history = None
    try:
        with _case_write_lock(case_id):
            # Avoid creating an empty conversation for a known repeat lock.
            current = get_diary_from_mongodb(diary_id)
            if conversation_id is not None or (current and not current.get("isLocked")):
                history = DiaryHistory.resolve(authenticated_user, conversation_id, case=case_doc)
            locked_doc = lock_diary_in_mongodb(
                diary_id=diary_id,
                locked_by=authenticated_user,
                signature_data=req.signature_data if req else None,
            )
            if history is None:
                history = DiaryHistory.resolve(authenticated_user, None, case=case_doc)
        pdf = _publish_after_change(locked_doc.get("caseId"), diary_id)
        message = "Case Diary locked successfully."
        if pdf["pdf_status"] == "failed":
            message += " The final PDF could not be published; call retry_pdf_url."
        response = {
            "success": True,
            "message": message,
            "diary_id": diary_id,
            "is_locked": True,
            "status": "LOCKED",
            "locked_at": locked_doc.get("lockedAt").isoformat() if isinstance(locked_doc.get("lockedAt"), datetime.datetime) else locked_doc.get("lockedAt"),
            "locking_signature": _serialize_doc(locked_doc.get("lockingSignature")),
            **_diary_details(locked_doc),
            **pdf,
        }
        refs = {"case_id": case_id, "diary_id": str(locked_doc["_id"])}
        return record_result(history, response, f"lock/{refs['diary_id']}", case_id, [
            ("user", "text", "Lock this case diary.", refs, {"action": "diary_lock_request"}),
            ("assistant", "diary_locked", message, refs,
             {key: response[key] for key in ("is_locked", "status", "locked_at", "pdf_status", "pdf_download_url")}),
        ])
    except HTTPException as exc:
        raise conversation_error(exc, history)
    except ValueError as ve:
        raise conversation_error(HTTPException(400, str(ve)), history)
    except Exception as e:
        raise conversation_error(HTTPException(500, str(e)), history)


@router.post(
    "/diary/{diary_id}/sync-pdf",
    summary="Publish the Latest Diary PDF to Blob Storage (safe to retry)",
    responses={404: {"description": "Case diary not found."},
               502: {"description": "The PDF could not be published; retry later."}},
)
def sync_diary_pdf(diary_id: str, authenticated_user: AuthenticatedUser):
    """
    Recovery for `pdf_status` = `failed` or `outdated`. Publishes the cumulative case PDF
    and this diary's PDF. Changes no diary content and never adds entries. PDFs that are
    already current are returned without a new upload.
    """
    diary_doc = _require_diary(diary_id, authenticated_user)
    pdf = _publish_pdfs(str(diary_doc.get("caseId")), diary_id)
    if "pdf_error" in pdf:
        raise HTTPException(status_code=502, detail=pdf["pdf_error"])
    return {"success": True, "diary_id": diary_id, **_diary_details(diary_doc), **pdf}


# ==============================================================================
# Evidence Upload & Retrieval APIs
# ==============================================================================

# Swagger UI needs a binary format on array items to show file pickers. Exposing
# categories as patterned strings gives each file an ordered, repeatable row.
EvidenceUploadFile = Annotated[UploadFile, WithJsonSchema({"type": "string", "format": "binary"})]
EvidenceCategoryInput = Annotated[EvidenceCategory, WithJsonSchema({
    "type": "string",
    "pattern": "^(" + "|".join(category.value for category in EvidenceCategory) + ")$",
})]


class EvidenceUploadItem(BaseModel):
    id: str = Field(alias="_id")
    caseId: str
    firNumber: str
    evidenceNo: int
    evidenceId: str
    evidenceCategory: str
    description: str
    originalFilename: str
    storedFilename: str
    fileSize: int
    mimeType: str
    uploadedById: str
    uploadedBy: str
    createdAt: str
    updatedAt: str
    uploadedAt: str
    deletedAt: Optional[str]
    diaryId: str
    paragraphNo: Optional[int] = None
    url: str


class EvidenceUploadResponse(BaseModel):
    diary_details: Optional[DiaryDetails] = None
    success: bool
    message: str
    case_id: str
    diary_id: str
    diary_no: int
    diary_date: str
    count: int
    evidence: list[EvidenceUploadItem]
    pdf_download_url: Optional[str]
    case_pdf_url: Optional[str]
    case_pdf_status: str
    diary_pdf_url: Optional[str]
    pdf_status: str
    pdf_error: Optional[str] = None
    retry_pdf_url: Optional[str] = None
    conversation_id: str


async def _evidence_conversation_id(
    request: Request,
    conversation_id: Optional[str] = Form(None, description=CONVERSATION_HELP),
):
    # FastAPI maps an empty form value to None. An explicit empty ID is malformed.
    if conversation_id is None:
        conversation_id = (await request.form()).get("conversation_id")
    return conversation_id


@router.post(
    "/{case_id}/evidence/upload",
    summary="Upload Evidence and Update Case Diary PDFs",
    openapi_extra={"requestBody": {"content": {"multipart/form-data": {
        "encoding": {"evidence_category": {"style": "form", "explode": True}},
    }}}},
    dependencies=[
        Depends(HTTPBearer(auto_error=False, scheme_name="EvidenceBearer")),
        Depends(APIKeyCookie(name="accessToken", auto_error=False, scheme_name="EvidenceCookie")),
    ],
    responses={200: {"description": "Evidence saved and both diary PDFs published", "model": EvidenceUploadResponse},
               401: {"description": "Invalid or missing authentication"},
               403: {"description": "CSRF validation failed"},
               404: {"description": "Case or conversation not found"},
               409: {"description": "Evidence was already processed and deleted, the diary changed, or the conversation is linked to a different case"},
               413: {"description": "Evidence file or batch exceeds upload limits"},
               502: {"description": "Evidence saved. Use retry_pdf_url to publish the PDFs.",
                     "model": EvidenceUploadResponse},
               503: {"description": "Evidence storage is unavailable"}},
)
def upload_evidence(
    authenticated_user: AuthenticatedUser,
    case_id: str = Path(..., description="ID of the case receiving the evidence."),
    files: list[EvidenceUploadFile] = File(..., description="Add one file item per upload."),
    evidence_category: list[EvidenceCategoryInput] = Form(
        ..., description="Add one category per file, in the same order. Values may repeat. "
        "Use one of " + ", ".join(category.value for category in EvidenceCategory) + ".",
    ),
    description: Optional[str] = Form(None, max_length=MAX_DESCRIPTION_LENGTH),
    conversation_id: Optional[str] = Depends(_evidence_conversation_id),
):
    """Upload one or more files with one matching category per file, in the same order.
    Originals are stored privately and appended to the applicable
    diary before publishing both PDFs. If publishing fails, use retry_pdf_url to recover.
    """
    if conversation_id is not None:
        DiaryHistory.resolve(authenticated_user, conversation_id)
    if not ObjectId.is_valid(case_id):
        raise HTTPException(404, "Case not found.")
    try:
        case = get_db()["cases"].find_one({"_id": ObjectId(case_id), **case_access_filter(authenticated_user)})
    except PyMongoError:
        raise HTTPException(503, "Evidence storage is unavailable. Retry the same request.") from None
    if not case:
        raise HTTPException(404, "Case not found.")
    case_id = str(case["_id"])
    if not files or len(files) > MAX_FILES:
        raise HTTPException(422, f"Upload between 1 and {MAX_FILES} evidence files.")
    if len(files) != len(evidence_category):
        raise HTTPException(422, "Provide exactly one evidence_category per file, in the same order.")
    description = (description or "").strip()
    if description.lower() == "null":
        description = ""
    validated = []
    remaining = MAX_BATCH_SIZE
    for index, (upload, category) in enumerate(zip(files, evidence_category)):
        try:
            file = validate_evidence_file(upload, category, remaining)
        except HTTPException as exc:
            raise HTTPException(exc.status_code, f"files[{index}]: {exc.detail}") from None
        remaining -= file["sizeBytes"]
        validated.append(file)

    categories = {file["category"] for file in validated}
    # Keep matching prior uploads, including mixed batches from the previous API.
    batch_category = next(iter(categories)) if len(categories) == 1 else None
    content = [batch_category, description, None, None, [
        [file["originalFilename"], file["sha256"]] for file in validated
    ]]
    fingerprint = hashlib.sha256(json.dumps(content, ensure_ascii=False).encode("utf-8")).hexdigest()
    batch_key = hashlib.sha256(json.dumps(["content", fingerprint]).encode("utf-8")).hexdigest()
    batch_query = {"caseId": case_id, "uploadedById": authenticated_user, "uploadBatchKey": batch_key}

    with _case_write_lock(case_id):
        try:
            records = list(get_db()["evidences"].find(batch_query).sort("evidenceNo", 1))
        except PyMongoError:
            raise HTTPException(503, "Evidence storage is unavailable. Retry the same request.") from None
        new_upload = not records
        if records:
            if any(record.get("deletedAt") is not None for record in records):
                raise HTTPException(409, "This evidence upload has already been processed.")
            target = get_diary_from_mongodb(records[0]["diaryId"])
            if not target:
                raise HTTPException(404, "The diary for this evidence upload is unavailable.")
        else:
            base = _get_base_url()
            parsed = urllib.parse.urlsplit(base)
            secure_origin = parsed.scheme == "https" or (
                parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
            )
            if (not secure_origin or not parsed.hostname or parsed.username
                    or parsed.password or parsed.query or parsed.fragment):
                raise HTTPException(503, "Configure BASE_URL for permanent authenticated evidence links.")
            fir_number = str(case.get("firNumber") or "").strip()
            if not fir_number:
                raise HTTPException(422, "The case does not have an FIR number.")
        history = DiaryHistory.resolve(
            authenticated_user, conversation_id, case=case,
            creation_request_id=f"case_diary/evidence/{case_id}/{batch_key}",
        )
        if new_upload:
            try:
                target, records = _store_evidence_upload(
                    case_id, fir_number, authenticated_user, description, validated, base, batch_key,
                )
            except HTTPException as exc:
                raise conversation_error(exc, history)

    selected_diary_id = str(target["_id"])
    if new_upload:
        _invalidate_diary_pdf_cache(selected_diary_id)
    # A new upload was committed while the target was open. If it locked before
    # publication, either request can publish its final snapshot. Replays reuse it.
    pdf = _publish_pdfs(case_id, selected_diary_id, preserve_locked=not new_upload)
    failed = bool(pdf.get("pdf_error"))
    if failed:
        pdf["pdf_status"] = "failed"
    response = {
        "success": not failed,
        "message": ("Evidence saved. Use retry_pdf_url to complete PDF publication."
                    if failed else "Evidence uploaded successfully"),
        "case_id": case_id,
        "diary_id": selected_diary_id,
        **_diary_details(get_diary_from_mongodb(selected_diary_id) or {}),
        "diary_no": int(target["diaryNo"]),
        "diary_date": target["diaryDate"],
        "count": len(records),
        "evidence": [_serialize_evidence_item(record) for record in records],
        **{key: value for key, value in pdf.items() if key != "download_url"},
    }
    case_ref = {"case_id": case_id}
    diary_ref = {**case_ref, "diary_id": selected_diary_id}
    items = [
        {"evidence_id": record["evidenceId"], "filename": record["originalFilename"],
         "category": record["evidenceCategory"]}
        for record in records
    ]
    record_result(history, response, f"evidence/{records[0]['_id']}", case_id, [
        ("user", "evidence_upload", "Upload evidence.", case_ref,
         {"description": description, "files": [
             {"filename": file["originalFilename"], "category": file["category"]} for file in validated
         ]}),
        ("assistant", "evidence_added", response["message"], diary_ref,
         {"evidence": items, "count": len(items), "pdf_status": pdf["pdf_status"]}),
    ])
    return JSONResponse(status_code=502, content=response) if failed else response


def _store_evidence_upload(case_id, fir_number, user_id, description, files, base, batch_key):
    stored_paths = []
    stored_blobs = []
    records = []
    cleanup = True
    try:
        next_no = reserve_evidence_numbers(case_id, len(files))
        folder = os.path.join(EVIDENCE_DIR, case_id)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        for offset, file in enumerate(files):
            oid = ObjectId()
            evidence_no = next_no + offset
            evidence_id = f"{fir_number}-EVE-{evidence_no:02d}"
            safe_id = re.sub(r"[^A-Za-z0-9_.-]", "_", evidence_id)
            stored_name = safe_id + os.path.splitext(file["originalFilename"])[1]
            path = os.path.join(folder, stored_name)
            with open(path, "xb") as original:
                stored_paths.append(path)
                shutil.copyfileobj(file["source"], original)
                original.flush()
                os.fsync(original.fileno())
            if file["preview"] is not None:
                preview_path = path + ".preview.png"
                with open(preview_path, "xb") as preview:
                    stored_paths.append(preview_path)
                    preview.write(file["preview"])
                    preview.flush()
                    os.fsync(preview.fileno())
            with open(path, "rb") as original:
                blob_url = upload_evidence_blob(
                    f"evidences/{case_id}/{stored_name}", original.read(), file["mimeType"])
            stored_blobs.append(blob_url)
            blob_key = urllib.parse.unquote(urllib.parse.urlsplit(blob_url).path[1:])  # with its random suffix
            now = datetime.datetime.now(datetime.timezone.utc)
            now = now.replace(microsecond=now.microsecond // 1000 * 1000)
            file_url = f"{base}/python/api/evidence/{oid}/file"
            records.append({
                "_id": oid, "caseId": case_id, "firNumber": fir_number,
                "evidenceNo": evidence_no, "evidenceId": evidence_id,
                "category": file["category"], "evidenceCategory": file["category"],
                "description": description, "status": "stored",
                "originalFilename": file["originalFilename"], "storedFilename": stored_name,
                "originalFileName": file["originalFilename"], "fileSize": file["sizeBytes"],
                "mimeType": file["mimeType"], "sizeBytes": file["sizeBytes"], "sha256": file["sha256"],
                "localPath": path, "storageKey": blob_key, "blobUrl": blob_url, "url": file_url, "fileUrl": file_url,
                "uploadedById": user_id, "uploadedBy": user_id, "createdAt": now, "updatedAt": now,
                "uploadedAt": now, "deletedAt": None, "uploadBatchKey": batch_key,
                "uploadBatchIndex": offset,
            })

        local_time = records[0]["uploadedAt"].astimezone(
            datetime.timezone(datetime.timedelta(hours=5, minutes=30)),
        )
        day = local_time.strftime("%d/%m/%y")
        try:
            with changing_case_pdf_content(case_id):
                target, _ = get_or_create_diary_for_date(case_id, day, user_id=user_id)
                save_evidence_batch(records, target)
        except PyMongoError as exc:
            if exc.has_error_label("UnknownTransactionCommitResult"):
                cleanup = False
            raise
        cleanup = False
        return target, records
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    except (OSError, PyMongoError) as exc:
        logger.warning("Could not save evidence batch (%s)", type(exc).__name__)
        raise HTTPException(503, "Evidence storage is unavailable. Retry the same request.") from None
    finally:
        if cleanup:
            for blob in reversed(stored_blobs):
                try:
                    if not delete_evidence_blob(blob):
                        logger.warning("Could not remove a staged evidence Blob.")
                except OSError:
                    logger.warning("Could not remove a staged evidence Blob.")
            for path in reversed(stored_paths):
                try:
                    os.unlink(path)
                except OSError:
                    logger.warning("Could not remove a staged evidence file.")


def _evidence_metadata(doc):
    private = {"localPath", "blobUrl", "uploadBatchKey", "uploadBatchIndex", "uploadFingerprint"}
    return _serialize_doc({key: value for key, value in doc.items() if key not in private})


_EVIDENCE_LIST_FIELDS = (
    "_id", "caseId", "firNumber", "evidenceNo", "evidenceId", "evidenceCategory",
    "description", "originalFilename", "storedFilename", "fileSize", "mimeType",
    "uploadedById", "uploadedBy", "createdAt", "updatedAt", "uploadedAt", "deletedAt",
    "diaryId", "paragraphNo",
)


def _serialize_evidence_item(doc):
    fields = {key: doc[key] for key in _EVIDENCE_LIST_FIELDS if key in doc}
    # Fresh uploads have timezone-aware timestamps; MongoDB reads return naive UTC.
    for key in ("createdAt", "updatedAt", "uploadedAt", "deletedAt"):
        value = fields.get(key)
        if isinstance(value, datetime.datetime) and value.tzinfo is not None:
            fields[key] = value.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    item = _serialize_doc(fields)
    # Display name only: the stored file keeps its internal name and path.
    if doc.get("evidenceId") and doc.get("storedFilename"):
        original_name = doc.get("originalFilename") or doc["storedFilename"]
        item["storedFilename"] = doc["evidenceId"] + os.path.splitext(original_name)[1]
    item["url"] = _resolve_evidence_url(doc)
    return item


def _resolve_evidence_url(doc):
    if doc.get("blobUrl"):
        try:
            url = sign_evidence_blob_url(doc["blobUrl"])
        except OSError as exc:
            raise HTTPException(503, f"Private evidence Blob links are unavailable. {exc} "
                                     "Check EVIDENCE_BLOB_READ_WRITE_TOKEN.") from None
    else:
        base = _get_base_url()
        parsed = urllib.parse.urlsplit(base)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.query or parsed.fragment:
            raise HTTPException(503, "Evidence links are unavailable. Set BASE_URL to the public HTTPS API address.")
        url = f"{base}/python/api/evidence/{doc['_id']}/file"
    return url


@evidence_listing_router.get(
    "/case/{case_id}/evidence",
    summary="List All Evidence for a Case",
    openapi_extra={"security": [{"EvidenceBearer": []}, {"EvidenceCookie": []}]},
    responses={503: {"description": "Private Blob evidence links could not be issued"}},
)
def get_case_evidence_list(
    case_id: str,
    authenticated_user: AuthenticatedUser,
):
    """Returns non-deleted evidence in number order, including locked diaries.

    Blob evidence returns its Blob URL. Legacy evidence uses the authenticated file route.
    """
    _require_case(case_id, authenticated_user)
    evidence = [_serialize_evidence_item(doc) for doc in list_evidence_for_case(case_id)]
    return {
        "success": True,
        "case_id": case_id,
        "count": len(evidence),
        "evidence": evidence,
    }


@router.get(
    "/evidence/by-url",
    summary="Get Evidence Details by URL"
)
def get_evidence_details_by_url(authenticated_user: AuthenticatedUser, url: str = Query(..., description="Evidence file URL")):
    """Retrieves evidence metadata matching the given URL."""
    doc = get_evidence_by_url(url)
    if not doc or not get_case_from_mongodb(doc.get("caseId"), user_id=authenticated_user):
        raise HTTPException(status_code=404, detail="Evidence not found for the given URL.")
    return {"success": True, "evidence": _evidence_metadata(doc)}


@router.get(
    "/evidence/{evidence_id:path}/file",
    summary="Download / Stream Evidence File"
)
def download_evidence_file(evidence_id: str, authenticated_user: AuthenticatedUser, case_id: Optional[str] = Query(None)):
    """Streams the stored evidence file from local disk."""
    doc = get_evidence_by_id(evidence_id, case_id=case_id, user_id=authenticated_user)
    if not doc:
        raise HTTPException(status_code=404, detail="Evidence not found.")
    local_path = doc.get("localPath")
    if not local_path or not os.path.exists(local_path):
        raise HTTPException(status_code=404, detail="Evidence file not found on disk.")
    mime = doc.get("mimeType") or "application/octet-stream"
    disposition = "inline" if mime == "application/pdf" or mime.startswith(("video/", "audio/", "image/")) else "attachment"
    return FileResponse(
        local_path, media_type=mime, content_disposition_type=disposition,
        filename=doc.get("originalFilename") or doc.get("storedFilename") or "evidence",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get(
    "/evidence/{evidence_id:path}",
    summary="Get Individual Evidence Details by ID"
)
def get_evidence_details(evidence_id: str, authenticated_user: AuthenticatedUser, case_id: Optional[str] = Query(None)):
    """Retrieves metadata for a single evidence item by `evidenceId` or MongoDB `_id`."""
    doc = get_evidence_by_id(evidence_id, case_id=case_id, user_id=authenticated_user)
    if not doc:
        raise HTTPException(status_code=404, detail="Evidence not found.")
    return {"success": True, "evidence": _evidence_metadata(doc)}


# ==============================================================================
# Paraphrasing API (stateless — no database access, nothing stored)
# ==============================================================================

class _NoInputEchoRoute(AuthenticatedRoute):
    """Keeps FastAPI's 422 error shape but never echoes the submitted text back."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def _handle(request: Request):
            try:
                return await handler(request)
            except RequestValidationError as exc:
                errors = [{k: e[k] for k in ("type", "loc", "msg")} for e in exc.errors()]
                return JSONResponse(status_code=422, content={"detail": errors})

        return _handle


class ConversationParaphraseRequest(ParaphraseRequest):
    conversation_id: ConversationId = Field(
        None, description="Existing owned conversation. Omit or send null to paraphrase without saving history.",
    )
    request_id: Optional[str] = Field(
        None, min_length=1, max_length=128, description="Reuse the same ID with the same text to retry a saved turn.",
    )


async def paraphrase(req: ConversationParaphraseRequest, authenticated_user: AuthenticatedUser):
    """
    Rewrites `text` (Hindi, English or mixed) in professional police documentation
    language using Gemini. Returns the original text if paraphrasing fails.
    """
    try:
        history = None
        result = None
        if req.conversation_id is not None:
            history = DiaryHistory(authenticated_user, ObjectId(req.conversation_id))
            request_id = req.request_id or uuid4().hex
            result = await asyncio.to_thread(history.paraphrase_result, request_id, req.text)
        if result is None:
            try:
                result = await asyncio.to_thread(paraphrase_text, req.text.strip())
            except ParaphraseError:
                # The Gemini client has already logged the provider failure.
                result = req.text
            except Exception as e:
                logger.warning("Unexpected paraphrase provider error (%s).", type(e).__name__)
                result = req.text
            if history is not None:
                result = await asyncio.to_thread(history.record_paraphrase, request_id, req.text, result)
    except (PyMongoError, BSONError) as e:
        logger.error("Paraphrase history could not be confirmed (%s).", type(e).__name__)
        raise HTTPException(503, "The paraphrase history could not be confirmed.") from None
    return ParaphraseResponse(
        success=True, data=ParaphraseData(paraphrased_text=result), conversation_id=req.conversation_id,
    )


router.add_api_route(
    "/paraphrase",
    paraphrase,
    methods=["POST"],
    response_model=ParaphraseResponse,
    summary="Paraphrase Text (Gemini)",
    responses={404: {"description": "Conversation not found"},
               409: {"description": "Inconsistent conversation or conflicting request ID"},
               503: {"description": "Conversation history unavailable"}},
    route_class_override=_NoInputEchoRoute,
)


# ==============================================================================
# Mount Router
# ==============================================================================

app.include_router(router, prefix="/python/api", tags=["Case Diary Engine"])
app.include_router(evidence_listing_router, prefix="/python/api", tags=["Case Diary Engine"])
app.include_router(case_listing_router, prefix="/python/api", tags=["Case Diary Engine"])
app.include_router(router, prefix="/api/python", include_in_schema=False)
app.include_router(router, prefix="/api",        include_in_schema=False)
