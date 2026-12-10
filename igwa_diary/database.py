"""
MongoDB Database Connection and Operations for IGWA Police Case Diary.
Strictly conforms to NestJS Mongoose Entities:
- Case (collection: 'cases')
- CaseDiary (collection: 'case_diaries')
- CaseDiaryEntry (collection: 'case_diary_entries')
"""

import os
import base64
import re
import logging
import datetime
import functools
import hashlib
import inspect
import json
import threading
import unicodedata
from contextlib import contextmanager, nullcontext
from typing import Optional, Dict, Any, Tuple, List
from bson import ObjectId
from urllib.parse import urlsplit
import pymongo
from pymongo import MongoClient

from igwa_diary.models import FIRMetadata, CaseDiary, CaseDiaryEntry, DIARY_CLOSING_STATEMENT
from igwa_diary.storage import is_blob_url
from igwa_diary.evidence import EvidenceCategory, EVIDENCE_STATEMENTS, EVIDENCE_TYPE_LABELS, photo_preview

logger = logging.getLogger("igwa_diary.database")

LOCK_DEFAULT_OFFICER_NAME = "अनुसंधानकर्ता"
LOCK_DEFAULT_OFFICER_RANK = "पु०अ०नि०"

_client: Optional[MongoClient] = None


# ==============================================================================
# NestJS Mongoose Enums matching exact schema definitions
# ==============================================================================

class CASE_STATUS:
    ASSIGNED = "ASSIGNED"
    UNDER_INVESTIGATION = "UNDER_INVESTIGATION"
    CHARGE_SHEET_FILED = "CHARGE_SHEET_FILED"
    CLOSED = "CLOSED"


class CaseType:
    # --- Criminal & Law Enforcement ---
    CRIMINAL = "CRIMINAL"
    CYBER_CRIME = "CYBER_CRIME"
    FINANCIAL_FRAUD = "FINANCIAL_FRAUD"
    CORRUPTION_BRIBERY = "CORRUPTION_BRIBERY"
    NARCOTICS = "NARCOTICS"
    DOMESTIC_VIOLENCE = "DOMESTIC_VIOLENCE"

    # --- Civil & Commercial ---
    CIVIL = "CIVIL"
    COMMERCIAL_DISPUTE = "COMMERCIAL_DISPUTE"
    BREACH_OF_CONTRACT = "BREACH_OF_CONTRACT"
    PROPERTY_DISPUTE = "PROPERTY_DISPUTE"
    DEBT_RECOVERY = "DEBT_RECOVERY"
    INTELLECTUAL_PROPERTY = "INTELLECTUAL_PROPERTY"

    # --- Corporate & Regulatory Compliance ---
    REGULATORY_COMPLIANCE = "REGULATORY_COMPLIANCE"
    DATA_PRIVACY_BREACH = "DATA_PRIVACY_BREACH"
    ANTITRUST_COMPETITION = "ANTITRUST_COMPETITION"
    ENVIRONMENTAL_VIOLATION = "ENVIRONMENTAL_VIOLATION"
    TAXATION_CUSTOMS = "TAXATION_CUSTOMS"

    # --- Labor & Workplace Relations ---
    EMPLOYMENT_DISPUTE = "EMPLOYMENT_DISPUTE"
    WORKPLACE_HARASSMENT = "WORKPLACE_HARASSMENT"
    WAGE_AND_HOUR = "WAGE_AND_HOUR"

    # --- Consumer & Public Law ---
    CONSUMER_PROTECTION = "CONSUMER_PROTECTION"
    FAMILY_AND_MATRIMONIAL = "FAMILY_AND_MATRIMONIAL"
    ARBITRATION_MEDIATION = "ARBITRATION_MEDIATION"
    INSOLVENCY_BANKRUPTCY = "INSOLVENCY_BANKRUPTCY"
    OTHER = "OTHER"


VALID_CASE_TYPES = {
    CaseType.CRIMINAL, CaseType.CYBER_CRIME, CaseType.FINANCIAL_FRAUD, CaseType.CORRUPTION_BRIBERY,
    CaseType.NARCOTICS, CaseType.DOMESTIC_VIOLENCE, CaseType.CIVIL, CaseType.COMMERCIAL_DISPUTE,
    CaseType.BREACH_OF_CONTRACT, CaseType.PROPERTY_DISPUTE, CaseType.DEBT_RECOVERY,
    CaseType.INTELLECTUAL_PROPERTY, CaseType.REGULATORY_COMPLIANCE, CaseType.DATA_PRIVACY_BREACH,
    CaseType.ANTITRUST_COMPETITION, CaseType.ENVIRONMENTAL_VIOLATION, CaseType.TAXATION_CUSTOMS,
    CaseType.EMPLOYMENT_DISPUTE, CaseType.WORKPLACE_HARASSMENT, CaseType.WAGE_AND_HOUR,
    CaseType.CONSUMER_PROTECTION, CaseType.FAMILY_AND_MATRIMONIAL, CaseType.ARBITRATION_MEDIATION,
    CaseType.INSOLVENCY_BANKRUPTCY, CaseType.OTHER
}


class DIARY_ENTRY_CATEGORY:
    DIARY_RECORD = "DIARY_RECORD"
    EVIDENCE = "EVIDENCE"


def get_evidence_category_from_filename(filename: str, mimetype: Optional[str] = None) -> str:
    """Exact logic from NestJS entity to determine evidence file type."""
    ext = (filename.split('.')[-1].lower() if '.' in filename else '')
    
    if ext in ['jpg', 'jpeg', 'png', 'webp', 'gif', 'bmp', 'tiff', 'svg'] or (mimetype and mimetype.startswith('image/')):
        return EvidenceCategory.PHOTOGRAPH.value

    if ext == 'pdf' or mimetype == 'application/pdf':
        return EvidenceCategory.PDF_REPORT.value

    if ext in ['mp4', 'mov', 'avi', 'mkv', 'webm', '3gp', 'flv', 'wmv'] or (mimetype and mimetype.startswith('video/')):
        return EvidenceCategory.VIDEO.value

    if ext in ['mp3', 'wav', 'aac', 'ogg', 'm4a', 'flac', 'amr', 'wma'] or (mimetype and mimetype.startswith('audio/')):
        return EvidenceCategory.AUDIO.value

    if ext in ['doc', 'docx', 'txt', 'rtf', 'odt', 'xls', 'xlsx', 'csv', 'ppt', 'pptx']:
        return EvidenceCategory.DOCUMENT.value

    return EvidenceCategory.OTHER.value


def normalize_case_type(val: Any) -> str:
    """Normalizes string or enum into valid NestJS CaseType."""
    if not val:
        return CaseType.CRIMINAL
    
    val_upper = str(val).strip().upper().replace(" ", "_").replace("-", "_")
    if val_upper in VALID_CASE_TYPES:
        return val_upper

    if any(k in val_upper for k in ["THEFT", "CHORI", "MURDER", "HOMICIDE", "ASSAULT", "KILL", "CRIM", "GENERAL"]):
        return CaseType.CRIMINAL
    if any(k in val_upper for k in ["FRAUD", "CHEATING", "MONEY", "FINAN", "DHOKHA", "ECONOMIC"]):
        return CaseType.FINANCIAL_FRAUD
    if any(k in val_upper for k in ["CYBER", "ONLINE", "HACK", "TECH"]):
        return CaseType.CYBER_CRIME
    if any(k in val_upper for k in ["DRUG", "NARCO", "GANJA", "NDPS"]):
        return CaseType.NARCOTICS
    if any(k in val_upper for k in ["DISPUTE", "COMMERCIAL"]):
        return CaseType.COMMERCIAL_DISPUTE
    if any(k in val_upper for k in ["DOMESTIC", "DAHEJ", "DOWRY"]):
        return CaseType.DOMESTIC_VIOLENCE

    return CaseType.CRIMINAL


# ==============================================================================
# MongoDB Connection
# ==============================================================================

class MongoConfigurationError(RuntimeError):
    """MongoDB settings are missing or unusable."""


def _required_mongo_setting(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise MongoConfigurationError(f"Missing required MongoDB setting {name}. Set it in .env.")
    return value


def get_mongo_uri() -> str:
    return _required_mongo_setting("MONGODB_URI")


def get_db_name() -> str:
    return _required_mongo_setting("MONGODB_DB_NAME")


def validate_mongo_configuration() -> None:
    get_mongo_uri()
    get_db_name()


def get_mongo_client() -> MongoClient:
    """Returns singleton MongoClient instance with connection pooling."""
    global _client
    if _client is None:
        uri = get_mongo_uri()
        try:
            _client = MongoClient(
                uri,
                serverSelectionTimeoutMS=5000,
                connectTimeoutMS=5000,
                socketTimeoutMS=10000,
                maxPoolSize=50,
                minPoolSize=5
            )
            logger.info("MongoDB client initialized.")
        except Exception:
            raise MongoConfigurationError("Could not initialize MongoDB. Check MONGODB_URI.") from None
    return _client


def get_db():
    """Returns MongoDB database instance."""
    name = get_db_name()
    return get_mongo_client()[name]


def is_db_connected() -> bool:
    """Checks whether MongoDB is alive and responsive."""
    try:
        client = get_mongo_client()
        client.admin.command('ping')
        return True
    except Exception as e:
        logger.warning(f"MongoDB ping check failed: {e}")
        return False


def to_multilingual(val: Any) -> Dict[str, Any]:
    """Helper to convert string or dict to {en, hi, org} multilingual structure."""
    if isinstance(val, dict):
        en = val.get("en", "")
        hi = val.get("hi", val.get("en", ""))
        org = val.get("org", hi or en)
        return {"en": str(en), "hi": str(hi), "org": str(org)}
    
    text = str(val or "").strip()
    return {"en": text, "hi": text, "org": text}


def parse_date_flexible(val: Any) -> Optional[datetime.datetime]:
    """Attempts to parse string date or timestamp to datetime object."""
    if not val:
        return None
    if isinstance(val, datetime.datetime):
        return val
    if isinstance(val, datetime.date):
        return datetime.datetime.combine(val, datetime.time.min)
    if not isinstance(val, str):
        return None

    val_str = val.strip()
    if not val_str:
        return None
    
    # Try ISO formats
    for iso_fmt in [
        "%Y-%m-%dT%H:%M:%S.%fZ",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d"
    ]:
        try:
            return datetime.datetime.strptime(val_str, iso_fmt)
        except ValueError:
            pass

    # Try DD/MM/YY or DD.MM.YYYY formats
    date_match = re.search(r'(\d{1,2})[/\.-](\d{1,2})[/\.-](\d{2,4})', val_str)
    if date_match:
        d, m, y = int(date_match.group(1)), int(date_match.group(2)), int(date_match.group(3))
        if y < 100 and len(date_match.group(3)) < 4:
            y += 2000
        try:
            return datetime.datetime(y, m, d)
        except ValueError:
            pass

    return None


def clean_keys(d: Dict[str, Any]) -> Dict[str, Any]:
    """Creates a dictionary where keys are normalized for flexible retrieval."""
    cleaned = {}
    for k, v in d.items():
        std_key = k.strip().lower().replace(".", "").replace(" ", "_").replace("-", "_")
        cleaned[std_key] = v
        cleaned[k] = v
    return cleaned


# ==============================================================================
# Document Builders & Persistence (NestJS Schema Conforming)
# ==============================================================================

def _require_actor_id(user_id: Optional[str]) -> str:
    if not isinstance(user_id, str) or not ObjectId.is_valid(user_id):
        raise ValueError("A valid authenticated user ID is required.")
    return user_id


def build_case_document(meta: FIRMetadata, raw_payload: Optional[Dict[str, Any]] = None, *,
                        user_id: str) -> Dict[str, Any]:
    """
    Constructs a MongoDB 'cases' collection document matching the NestJS Case entity exactly.
    Handles the 13 specified fields:
    1. fir Number
    2. Police station
    3. District
    4. Case Number
    5. FIR Date
    6. Case type
    7. Incident Date
    8. Incident location.
    9. legal section
    10. Complaint name
    11. accused persons
    12. fir Document
    13. title
    """
    raw = clean_keys(raw_payload or {})
    now = datetime.datetime.utcnow()

    # 1. FIR Number / Case Number
    fir_number = (
        raw.get("fir_number") or raw.get("firnumber") or
        raw.get("case_number") or raw.get("casenumber") or
        meta.fir_number or "01"
    )

    # 2. Police Station
    ps_text = raw.get("police_station") or raw.get("policestation") or meta.police_station or "थाना"
    police_station = to_multilingual(ps_text)

    # 3. District
    dist_text = raw.get("district") or meta.district or "जिला"
    district = to_multilingual(dist_text)

    # 4. Dates
    fir_date_raw = raw.get("fir_date") or raw.get("firdate") or meta.fir_date
    fir_date_dt = parse_date_flexible(fir_date_raw) or now

    incident_date_raw = raw.get("incident_date") or raw.get("incidentdate") or meta.incident_date or meta.fir_date
    incident_date_dt = parse_date_flexible(incident_date_raw) or fir_date_dt

    # 5. Case Type
    raw_case_type = raw.get("case_type") or raw.get("casetype") or meta.offence_type
    case_type = normalize_case_type(raw_case_type)

    # 6. Incident Location
    loc_text = raw.get("incident_location") or raw.get("incidentlocation") or meta.place_of_occurrence or "थाना क्षेत्र अंतर्गत"
    incident_location = to_multilingual(loc_text)

    # 7. Legal Sections
    legal_sections = raw.get("legal_section") or raw.get("legalsection") or raw.get("legal_sections") or raw.get("legalsections") or meta.acts_and_sections or ""

    # 8. Complaint Name / FIR Registered By
    c_name = raw.get("complaint_name") or raw.get("complaintname") or (meta.complainant.name if meta.complainant else None) or raw.get("firregisteredby") or "वादी"
    fir_registered_by = to_multilingual(c_name)

    # 9. Accused Persons
    accused_names = []
    if meta.accused:
        accused_names = [a.name for a in meta.accused if a.name]
    if not accused_names:
        raw_acc = raw.get("accused_persons") or raw.get("accusedpersons") or raw.get("accused")
        if isinstance(raw_acc, list):
            accused_names = [str(x) for x in raw_acc]
        elif isinstance(raw_acc, dict) and "hi" in raw_acc:
            accused_names = raw_acc["hi"]
        elif raw_acc:
            accused_names = [str(raw_acc)]
    if not accused_names:
        accused_names = ["अज्ञात"]

    accused_persons = {
        "en": accused_names,
        "hi": accused_names,
        "org": accused_names
    }

    # 10. FIR Document (URL / attachment path)
    fir_document = raw.get("fir_document") or raw.get("firdocument") or None

    # 11. Title
    title_text = raw.get("title") or f"{ps_text} कांड सं० {fir_number} ({legal_sections})"
    title = to_multilingual(title_text)

    # 12. Case Preview
    preview_text = raw.get("casepreview") or raw.get("case_preview") or meta.complaint_text[:250]
    case_preview = to_multilingual(preview_text)

    # 13. User Assignments (NestJS Schema references)
    assigned_to_id = _require_actor_id(user_id)
    assigned_to_oid = ObjectId(assigned_to_id)

    doc: Dict[str, Any] = {
        "status": raw.get("status") or CASE_STATUS.ASSIGNED,
        "caseType": case_type,
        "title": title,
        "firNumber": fir_number,
        "firDate": fir_date_dt,
        "firDocument": fir_document,
        "policeStation": police_station,
        "district": district,
        "firRegisteredBy": fir_registered_by,
        "accusedPersons": accused_persons,
        "legalSections": legal_sections,
        "incidentDate": incident_date_dt,
        "incidentLocation": incident_location,
        "assignedToId": assigned_to_id,
        "assignedTo": assigned_to_oid,
        "assignedAt": now,
        "assignedById": assigned_to_id,
        "assignedBy": assigned_to_oid,
        "createdById": user_id,
        "casePreview": case_preview,
        "deletedAt": None,
        "createdAt": now,
        "updatedAt": now,
        "__v": 0
    }

    # Store full metadata backup for lossless fidelity
    doc["rawFirMetadata"] = meta.model_dump(exclude_none=True)

    return doc


def _place_names(value: Any) -> set:
    """Comparable forms of a stored or submitted police station / district name."""
    values = value.values() if isinstance(value, dict) else [value]
    names = {"".join(_normalize_text(str(v or "")).replace("थाना", "").split()).casefold() for v in values}
    return names - {""}


def case_access_filter(user_id: str) -> Dict[str, Any]:
    """Use explicit ownership, or a known assignment on legacy cases."""
    identities = [user_id, ObjectId(_require_actor_id(user_id))]
    # Legacy fallback writes assigned cases to and by the same account.
    # A self-assignment without an explicit owner does not establish ownership.
    access = [
        {"createdById": {"$in": identities}},
        {"createdById": None, "assignedToId": {"$in": identities}, "assignedById": {"$nin": identities}},
    ]
    return {"deletedAt": None, "$or": access}


def find_case_for_fir(case_data: Dict[str, Any], user_id: Optional[str] = None, *, session=None) -> Optional[Dict[str, Any]]:
    """
    The existing case of this FIR. FIR numbers repeat between police stations, so the
    police station and district must match as well.
    """
    fir_no = case_data.get("firNumber")
    if not fir_no:
        return None
    query = {"firNumber": fir_no, "deletedAt": None}
    if user_id is not None:
        query.update(case_access_filter(user_id))
    for case in get_db()["cases"].find(query, session=session):
        if all(_place_names(case.get(key)) & _place_names(case_data.get(key))
               for key in ("policeStation", "district")):
            return case
    return None


_fir_creation_lock = threading.RLock()


def create_case_diary_once(
    case_data: Dict[str, Any],
    diary: CaseDiary,
    diary_id: str,
    pdf_path: Optional[str] = None,
    *,
    user_id: Optional[str] = None,
    summary: Optional[str] = None,
    session=None,
) -> Tuple[Optional[str], Optional[Dict[str, Any]], bool]:
    """
    Saves the case and its first diary, unless the FIR's case already has a diary: then
    nothing is written. Returns (case_id, existing_latest_diary_or_None, diary_saved).
    Database errors while saving are logged and reported through the return value.
    """
    user_id = _require_actor_id(user_id)
    with _fir_creation_lock:
        try:
            case = find_case_for_fir(case_data, user_id, session=session)
            if case:
                latest = list(
                    get_db()["case_diaries"]
                    .find({"caseId": str(case["_id"]), "deletedAt": None}, session=session)
                    .sort("diaryNo", -1).limit(1)
                )
                if latest:
                    return str(case["_id"]), latest[0], False
            case_id, _ = save_case_to_mongodb(case_data, user_id=user_id, session=session)
        except Exception as e:
            if session is not None:
                raise
            logger.warning(f"MongoDB case save error: {e}")
            return None, None, False

        with _case_write_lock(case_id):
            try:
                save_case_diary_to_mongodb(
                    case_id=case_id, diary_no=1, diary=diary,
                    download_url=None, pdf_path=pdf_path, diary_id=diary_id, user_id=user_id,
                    summary=summary, session=session,
                )
            except Exception as e:
                if session is not None:
                    raise
                logger.warning(f"MongoDB diary save error: {e}")
                return case_id, None, False
        return case_id, None, True


def save_case_to_mongodb(
    case_data: Dict[str, Any],
    case_id: Optional[str] = None,
    *,
    user_id: Optional[str] = None,
    session=None,
) -> Tuple[str, Dict[str, Any]]:
    """
    Saves or updates case metadata in the 'cases' collection.
    Returns (case_id_str, saved_document).
    """
    user_id = _require_actor_id(user_id)
    db = get_db()
    cases_coll = db["cases"]
    now = datetime.datetime.utcnow()

    access = case_access_filter(user_id)
    ownership_fields = {"createdById", "assignedToId", "assignedTo", "assignedById",
                        "assignedBy", "assignedAt"}
    immutable_fields = {"_id", "createdAt"} | ownership_fields

    # If case_id is provided, try to update existing case
    if case_id:
        try:
            oid = ObjectId(case_id)
            case_data["updatedAt"] = now
            update_fields = {k: v for k, v in case_data.items() if k not in immutable_fields}
            cases_coll.update_one({"_id": oid, **access}, {"$set": update_fields}, session=session)
            existing = cases_coll.find_one({"_id": oid, **access}, session=session)
            if existing:
                return str(existing["_id"]), existing
        except Exception as e:
            if session is not None:
                raise
            logger.warning(f"Failed to update existing case with ID {case_id}: {e}")

    # Check if this FIR already has a case (same number, police station and district)
    fir_no = case_data.get("firNumber")
    existing = find_case_for_fir(case_data, user_id, session=session)
    if existing:
        oid = existing["_id"]
        update_fields = {k: v for k, v in case_data.items() if k not in immutable_fields}
        update_fields["updatedAt"] = now
        result = cases_coll.update_one({"_id": oid, **access}, {"$set": update_fields}, session=session)
        if result.matched_count:
            existing.update(update_fields)
            return str(oid), existing

    # Otherwise insert fresh case
    if "_id" not in case_data:
        case_data["_id"] = ObjectId()
    
    cases_coll.insert_one(case_data, session=session)
    case_id_str = str(case_data["_id"])
    logger.info(f"Created new case in MongoDB with ID: {case_id_str} (FIR: {fir_no})")
    return case_id_str, case_data


def save_case_diary_to_mongodb(
    case_id: str,
    diary_no: int,
    diary: CaseDiary,
    download_url: Optional[str],
    pdf_path: Optional[str] = None,
    user_id: Optional[str] = None,
    diary_id: Optional[str] = None,
    *,
    summary: Optional[str] = None,
    session=None,
) -> Tuple[str, Dict[str, Any], List[Dict[str, Any]]]:
    """
    Inserts a case diary and its individual paragraphs strictly conforming to:
    1. CaseDiary entity ('case_diaries' collection)
    2. CaseDiaryEntry entity ('case_diary_entries' collection)
    
    Returns (diary_id_str, diary_document, entries_documents).
    """
    db = get_db()
    diaries_coll = db["case_diaries"]
    entries_coll = db["case_diary_entries"]
    now = datetime.datetime.utcnow()

    # Determine unique MongoDB ObjectId for the diary
    if diary_id:
        try:
            diary_oid = ObjectId(diary_id)
        except Exception:
            diary_oid = ObjectId()
    else:
        diary_oid = ObjectId()

    diary_id_str = str(diary_oid)
    creator_id = _require_actor_id(user_id)
    creator_oid = ObjectId(creator_id)

    try:
        case_oid = ObjectId(case_id)
    except Exception:
        case_oid = None

    # Opening statement multilingual
    diary_date_str = diary.diary_date or diary.fir_date or now.strftime("%d/%m/%y")
    opening = {
        "en": f"Diary Entry Log for {diary_date_str} (Diary No. {diary_no})",
        "hi": f"केस दैनिकी संख्या {diary_no} - {diary_date_str} (अनुसूची 47, प्रपत्र 120A)",
        "org": f"केस दैनिकी संख्या {diary_no} - {diary_date_str}"
    }

    # 1. Insert Case Diary Document (matching NestJS CaseDiary entity)
    # IMPORTANT: Diary always starts OPEN (isLocked=False) until explicitly locked by authorized user.
    diary_doc: Dict[str, Any] = {
        "_id": diary_oid,
        "caseId": str(case_id),
        "case": case_oid,  # Mongoose ref: 'Case'
        "diaryNo": int(diary_no),
        "diaryDate": diary_date_str,
        "summary": summary,
        "supplementLabel": diary.supplement_label or "",
        "specialReport": diary.special_case_no or "",
        "openingStatement": opening,
        "createdById": creator_id,
        "createdByUser": creator_oid,  # Mongoose ref: 'User'
        "isLocked": False,
        "lockedAt": None,
        "lockedById": None,
        "lockingSignature": None,
        "auditLog": [
            {
                "action": "DIARY_CREATED",
                "timestamp": now,
                "userId": creator_id,
                "details": f"Diary {str(diary_no).zfill(2)} created for date {diary_date_str} in OPEN state."
            }
        ],
        "pdfUrl": download_url,
        "downloadUrl": download_url,
        "contentRevision": 0,
        "pdfRevision": 0 if download_url else None,  # None until a PDF is published
        "pdfPath": pdf_path or "",
        "status": "OPEN",
        "deletedAt": None,
        "createdAt": now,
        "updatedAt": now,
        "__v": 0
    }

    diaries_coll.insert_one(diary_doc, session=session)
    logger.info(f"Saved case diary to MongoDB with ID: {diary_id_str} for case: {case_id}")

    # 2. Insert Individual Diary Entries (matching NestJS CaseDiaryEntry entity)
    saved_entries = []
    if diary.entries:
        for idx, entry in enumerate(diary.entries, start=1):
            entry_oid = ObjectId()
            
            # Check for attached media/evidence URLs
            supported_items = []
            has_media = bool(entry.images and len(entry.images) > 0)
            if has_media:
                for img_url in entry.images:
                    cat = get_evidence_category_from_filename(img_url)
                    supported_items.append({
                        "url": str(img_url),
                        "type": cat
                    })

            entry_doc: Dict[str, Any] = {
                "_id": entry_oid,
                "caseId": str(case_id),
                "caseDiaryId": diary_id_str,
                "caseDiary": diary_oid,  # Mongoose ref: 'CaseDiary'
                "entryNumber": idx,
                "entryText": {
                    "en": entry.content,
                    "hi": entry.content,
                    "org": entry.content
                },
                "category": DIARY_ENTRY_CATEGORY.EVIDENCE if has_media else DIARY_ENTRY_CATEGORY.DIARY_RECORD,
                "supportedUrls": supported_items,  # Matches NestJS @Prop supportedUrls [{url, type}]
                "evidenceIds": [],
                "paraNumber": entry.para_number,
                "actionLocation": entry.action_location or "",
                "activityDate": entry.date or diary_date_str,
                "activityTime": entry.time or "",
                "createdById": creator_id,
                "updatedById": None,
                "history": [],
                "deletedAt": None,
                "createdAt": now,
                "updatedAt": now,
                "__v": 0
            }
            saved_entries.append(entry_doc)

        if saved_entries:
            entries_coll.insert_many(saved_entries, session=session)
            logger.info(f"Saved {len(saved_entries)} entries to case_diary_entries for diary: {diary_id_str}")

    return diary_id_str, diary_doc, saved_entries


def get_diary_from_mongodb(diary_id: str) -> Optional[Dict[str, Any]]:
    """Retrieves a diary document from 'case_diaries' by ID string."""
    try:
        db = get_db()
        return db["case_diaries"].find_one({"_id": ObjectId(diary_id)})
    except Exception as e:
        logger.error(f"Error fetching diary {diary_id}: {e}")
        return None


def get_case_from_mongodb(case_id: str, *, user_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Retrieves a case document from 'cases' by ID string."""
    try:
        db = get_db()
        query = {"_id": ObjectId(case_id)}
        if user_id is not None:
            query.update(case_access_filter(user_id))
        return db["cases"].find_one(query)
    except Exception as e:
        logger.error(f"Error fetching case {case_id}: {e}")
        return None


def get_entries_for_diary_from_mongodb(diary_id: str) -> List[Dict[str, Any]]:
    """Retrieves all paragraphs/entries for a diary sorted by entryNumber."""
    try:
        db = get_db()
        cursor = db["case_diary_entries"].find({"caseDiaryId": str(diary_id), "deletedAt": None}).sort("entryNumber", 1)
        return list(cursor)
    except Exception as e:
        logger.error(f"Error fetching entries for diary {diary_id}: {e}")
        return []


# ==============================================================================
# Write Serialisation & Content Revisions
# ==============================================================================
# `contentRevision` counts changes to a diary; `pdfRevision` is the revision shown
# by the stored `pdfUrl`. The PDF is current only when the two are equal.

_case_locks: Dict[str, Any] = {}
_case_locks_guard = threading.Lock()


def _case_write_lock(case_id: str):
    """Re-entrant lock serialising diary writes of one case within this process."""
    with _case_locks_guard:
        return _case_locks.setdefault(str(case_id), threading.RLock())


@contextmanager
def changing_case_pdf_content(case_id: str):
    """Serialize case content writes across processes and fence cumulative publication."""
    cases = get_db()["cases"]
    query = {"_id": ObjectId(case_id)}
    started = cases.update_one(
        {**query, "casePdfPendingWrites": {"$in": [0, None]}},
        {"$inc": {"casePdfContentRevision": 1}, "$set": {"casePdfPendingWrites": 1}},
    )
    if not started.matched_count and cases.find_one(query, {"_id": 1}):
        raise ValueError("Another change to this case is in progress. Retry the request.")
    try:
        yield
    finally:
        if started.matched_count:
            try:
                cases.update_one(query, {"$set": {"casePdfPendingWrites": 0}})
            except pymongo.errors.PyMongoError:
                # The mutation may already be committed, including references to uploaded evidence.
                logger.exception("Could not clear a pending PDF mutation for case %s", case_id)


def _serialized_per_case(case_id_of):
    """Runs a function under the write lock of the case named by its first argument."""
    def decorate(fn):
        first_name = next(iter(inspect.signature(fn).parameters))

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            key = args[0] if args else kwargs[first_name]
            case_id = case_id_of(key)
            with _case_write_lock(case_id), changing_case_pdf_content(case_id):
                return fn(*args, **kwargs)
        return wrapper
    return decorate


def _case_id_of_diary(diary_id: str) -> str:
    diary = get_diary_from_mongodb(diary_id)
    return str(diary.get("caseId")) if diary else str(diary_id)


def _case_id_of_entry(entry_id: str) -> str:
    try:
        entry = get_db()["case_diary_entries"].find_one({"_id": ObjectId(entry_id)})
    except Exception:
        entry = None
    if not entry:
        return str(entry_id)
    return str(entry.get("caseId") or _case_id_of_diary(entry.get("caseDiaryId")))


def _bump_content_revision(diary_oid: ObjectId) -> None:
    get_db()["case_diaries"].update_one({"_id": diary_oid}, {"$inc": {"contentRevision": 1}})


def _bump_content_revision_safely(diary_oid: ObjectId) -> None:
    """For the bump after a saved change: that change must not be reported as failed."""
    try:
        _bump_content_revision(diary_oid)
    except Exception as e:
        logger.error(f"Could not finalise revision of diary {diary_oid}: {type(e).__name__}")


@contextmanager
def _changing_diary_content(diary_oid: ObjectId):
    """
    Marks the stored PDF outdated before a content change is written, so that an
    interrupted request cannot leave it looking current, and again afterwards so
    that a PDF rendered mid-change by another process is not accepted either.
    """
    _bump_content_revision(diary_oid)
    try:
        yield
    finally:
        _bump_content_revision_safely(diary_oid)


# ==============================================================================
# Date-Wise Diaries, Sequential Paragraph Numbering & Progress Management
# ==============================================================================

def normalize_date_label(date_str: Optional[str]) -> str:
    """Use the diary's short date format where the two-digit year is unambiguous."""
    if not date_str:
        return datetime.datetime.now().strftime("%d/%m/%y")
    dt = parse_date_flexible(date_str)
    if dt:
        if 2000 <= dt.year <= 2099:
            return dt.strftime("%d/%m/%y")
        return f"{dt:%d/%m/}{dt.year:04d}"
    return str(date_str).strip()


def _next_date_label(date_label: str) -> str:
    dt = parse_date_flexible(date_label)
    if not dt:
        raise ValueError(f"Cannot determine the date after '{date_label}'.")
    return normalize_date_label((dt + datetime.timedelta(days=1)).date().isoformat())


def _date_not_after_today(date_label: str) -> str:
    """`date_label`, or today (IST) if that date has not arrived yet."""
    today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5, minutes=30))).date()
    dt = parse_date_flexible(date_label)
    return today.strftime("%d/%m/%y") if dt and dt.date() > today else date_label


def _parse_para_int(para_str: Optional[str]) -> int:
    """Extracts integer paragraph number from '(01)', '(1)', '01', etc."""
    if not para_str:
        return 0
    m = re.search(r"(\d+)", str(para_str))
    return int(m.group(1)) if m else 0


def format_para_number(num: int) -> str:
    """Formats sequential paragraph number as (01), (02), ... matching reference PDF."""
    return f"({str(int(num)).zfill(2)})"


def _normalize_text(text: str) -> str:
    """Unicode- and whitespace-insensitive form used to compare Hindi statements."""
    return " ".join(unicodedata.normalize("NFC", text or "").split())


def _entry_text(entry: Dict[str, Any]) -> str:
    text = entry.get("entryText")
    return (text.get("hi") or "") if isinstance(text, dict) else str(text or "")


def is_closing_entry(entry: Dict[str, Any]) -> bool:
    """True if the entry is a standalone daily closure paragraph."""
    return _normalize_text(_entry_text(entry)) == _normalize_text(DIARY_CLOSING_STATEMENT)


def get_next_para_number_for_case(case_id: str, target_diary_id: Optional[str] = None) -> int:
    """
    Computes the next continuous paragraph number across ALL daily diaries of a case.
    Ensures numbering never restarts at (01) and never duplicates.
    Every other OPEN diary keeps one number reserved after its last paragraph for
    the closure statement it receives when it is locked.
    """
    db = get_db()
    diaries = list(db["case_diaries"].find({"caseId": str(case_id), "deletedAt": None}).sort("diaryNo", 1))
    max_para = 0
    for d in diaries:
        d_id = str(d["_id"])
        entries = list(db["case_diary_entries"].find({"caseDiaryId": d_id, "deletedAt": None}))
        diary_max = max((_parse_para_int(e.get("paraNumber")) for e in entries), default=0)
        awaits_closure = (
            d_id != str(target_diary_id)
            and not d.get("isLocked", False)
            and entries
            and not any(is_closing_entry(e) for e in entries)
        )
        if awaits_closure:
            diary_max += 1
        max_para = max(max_para, diary_max)
    return max_para + 1


def get_or_create_diary_for_date(
    case_id: str,
    activity_date: Optional[str] = None,
    user_id: Optional[str] = None,
    *,
    include_opening_paragraph: bool = True,
) -> Tuple[Dict[str, Any], bool]:
    """
    Returns the open diary that receives work done on `activity_date` (one diary per date):
    - The diary of that date, if it is OPEN.
    - If that diary is LOCKED, the same rule is applied to the next date, and so on.
    - A date without a diary gets a new OPEN one with the next sequential diaryNo.
    Progress callers can start the new diary with the submitted entry.
    Locked diaries are only read, never changed.
    Returns (diary_doc, created_new).
    """
    creator_id = _require_actor_id(user_id)
    db = get_db()
    diaries_coll = db["case_diaries"]
    entries_coll = db["case_diary_entries"]
    now = datetime.datetime.utcnow()
    requested_date = normalize_date_label(activity_date)

    existing_diaries = list(diaries_coll.find({"caseId": str(case_id), "deletedAt": None}).sort("diaryNo", 1))
    norm_date = requested_date
    while True:
        same_date = [
            d for d in existing_diaries
            if d.get("diaryDate") and normalize_date_label(d.get("diaryDate")) == norm_date
        ]
        open_diaries = [d for d in same_date if not d.get("isLocked", False)]
        if open_diaries:
            return open_diaries[-1], False
        if not same_date:
            break
        norm_date = _next_date_label(norm_date)

    # Create a new daily diary for this date
    next_diary_no = max([int(d.get("diaryNo", 0)) for d in existing_diaries], default=0) + 1
    diary_oid = ObjectId()
    diary_id_str = str(diary_oid)
    creator_oid = ObjectId(creator_id)

    try:
        case_oid = ObjectId(case_id)
    except Exception:
        case_oid = None

    opening_hi = f"केस दैनिकी संख्या {str(next_diary_no).zfill(2)} - दिनांक {norm_date}"
    diary_doc: Dict[str, Any] = {
        "_id": diary_oid,
        "caseId": str(case_id),
        "case": case_oid,
        "diaryNo": next_diary_no,
        "diaryDate": norm_date,
        "supplementLabel": "",
        "specialReport": "",
        "openingStatement": {
            "en": f"Daily Case Diary No. {str(next_diary_no).zfill(2)} for {norm_date}",
            "hi": opening_hi,
            "org": opening_hi,
        },
        "createdById": creator_id,
        "createdByUser": creator_oid,
        "isLocked": False,
        "lockedAt": None,
        "lockedById": None,
        "lockingSignature": None,
        "auditLog": [
            {
                "action": "DIARY_CREATED",
                "timestamp": now,
                "userId": creator_id,
                "details": f"Daily diary {str(next_diary_no).zfill(2)} created for {norm_date}."
            }
        ],
        "pdfUrl": None,
        "downloadUrl": None,
        "contentRevision": 0,
        "pdfRevision": None,
        "pdfPath": "",
        "status": "OPEN",
        "deletedAt": None,
        "createdAt": now,
        "updatedAt": now,
        "__v": 0
    }
    diaries_coll.insert_one(diary_doc)

    # Add opening paragraph if this is a subsequent diary (diaryNo > 1) and there was a previous diary
    if include_opening_paragraph and next_diary_no > 1 and existing_diaries:
        prev_d = existing_diaries[-1]
        prev_no = str(prev_d.get("diaryNo", next_diary_no - 1)).zfill(2)
        prev_date = prev_d.get("diaryDate") or ""
        next_para = get_next_para_number_for_case(case_id, diary_id_str)
        open_text = (
            f"आज का कांड दैनिकी लिखना प्रारंभ किया, इस कांड का केस दैनिकी संख्या -{prev_no} "
            f"दिनांक -{prev_date} को समर्पित किया।"
        )
        entries_coll.insert_one({
            "_id": ObjectId(),
            "caseId": str(case_id),
            "caseDiaryId": diary_id_str,
            "caseDiary": diary_oid,
            "entryNumber": 1,
            "entryText": {"en": open_text, "hi": open_text, "org": open_text},
            "category": DIARY_ENTRY_CATEGORY.DIARY_RECORD,
            "supportedUrls": [],
            "evidenceIds": [],
            "paraNumber": format_para_number(next_para),
            "actionLocation": "",
            "activityDate": requested_date,  # when it was written, even if the diary is dated later
            "activityTime": None,
            "createdById": creator_id,
            "updatedById": None,
            "history": [],
            "deletedAt": None,
            "createdAt": now,
            "updatedAt": now,
            "__v": 0
        })

    return diary_doc, True


@_serialized_per_case(str)
def add_progress_entry_to_mongodb(
    case_id: str,
    progress: str,
    activity_date: Optional[str] = None,
    activity_time: Optional[str] = None,
    action_location: Optional[str] = None,
    evidence_ids: Optional[List[str]] = None,
    created_by: Optional[str] = None,
    diary_id: Optional[str] = None,
    title: Optional[str] = None,
    progress_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Adds an investigation progress entry to the appropriate date-wise diary; if that
    diary is locked, to the next date's diary. The entry keeps the actual activity date.
    Every call creates its own entry with the next paragraph number: progress is never
    merged into an existing paragraph, in particular not into the case introduction and
    original application (paragraph 02 of Diary 01).
    Enforces sequential paragraph numbering and full timestamping.
    `title` is the Gemini-generated short Hindi activity title (stored once, reused for PDF).
    """
    creator_id = _require_actor_id(created_by)
    db = get_db()
    diaries_coll = db["case_diaries"]
    entries_coll = db["case_diary_entries"]
    now = datetime.datetime.utcnow()

    if progress_date is not None:
        activity_date = progress_date

    if diary_id:
        diary_doc = get_diary_from_mongodb(diary_id)
        if not diary_doc:
            raise ValueError(f"Diary {diary_id} not found.")
        if str(diary_doc.get("caseId")) != str(case_id):
            raise ValueError("Diary does not belong to the specified case_id.")
        # Another diary takes the entry if this one is locked or belongs to a different date
        wanted_date = activity_date or diary_doc.get("diaryDate")
        if diary_doc.get("isLocked", False) or (
            diary_doc.get("diaryDate")
            and normalize_date_label(wanted_date) != normalize_date_label(diary_doc.get("diaryDate"))
        ):
            diary_doc, _ = get_or_create_diary_for_date(
                case_id, wanted_date, user_id=created_by, include_opening_paragraph=False,
            )
    else:
        diary_doc, _ = get_or_create_diary_for_date(
            case_id, activity_date, user_id=created_by, include_opening_paragraph=False,
        )

    target_diary_id = str(diary_doc["_id"])
    norm_date = normalize_date_label(activity_date or diary_doc.get("diaryDate"))
    act_time = activity_time or None

    existing_entries = get_entries_for_diary_from_mongodb(target_diary_id)

    # Resolve evidence references (deduplicated)
    resolved_urls: List[Dict[str, Any]] = []
    unique_evd_ids: List[str] = []
    seen_ids = set()
    for eid in (evidence_ids or []):
        if eid and eid not in seen_ids:
            seen_ids.add(eid)
            evd = get_evidence_by_id(eid, case_id=case_id)
            if evd:
                unique_evd_ids.append(eid)
                resolved_urls.append({
                    "evidenceId": evd.get("evidenceId"),
                    "url": evd.get("url"),
                    "type": evd.get("category"),
                    "filename": evd.get("originalFilename"),
                })
                # Link evidence to this diary/entry if not already linked
                db["evidences"].update_one(
                    {"_id": evd["_id"], "evidenceNo": {"$exists": False}},
                    {"$set": {"diaryId": target_diary_id, "updatedAt": now}}
                )

    # If a closure entry already exists at the end of an OPEN diary,
    # insert the new progress entry before the closure entry and bump the closure entry's number.
    # (Only diaries created before closure moved to the lock step can contain one.)
    closure_entry = None
    if existing_entries and is_closing_entry(existing_entries[-1]):
        closure_entry = existing_entries[-1]

    if closure_entry:
        insert_entry_no = int(closure_entry.get("entryNumber", len(existing_entries)))
        insert_para_no = (
            _parse_para_int(closure_entry.get("paraNumber"))
            or get_next_para_number_for_case(case_id, target_diary_id)
        )
        next_entry_no = insert_entry_no
        next_para_no = insert_para_no
    else:
        next_entry_no = max([int(e.get("entryNumber", 0)) for e in existing_entries], default=0) + 1
        next_para_no = get_next_para_number_for_case(case_id, target_diary_id)

    entry_oid = ObjectId()
    entry_doc: Dict[str, Any] = {
        "_id": entry_oid,
        "caseId": str(case_id),
        "caseDiaryId": target_diary_id,
        "caseDiary": diary_doc["_id"],
        "entryNumber": next_entry_no,
        "paraNumber": format_para_number(next_para_no),
        "title": title or "",
        "actionLocation": action_location or title or "अन्वेषण प्रगति",
        "activityDate": norm_date,
        "activityTime": act_time,
        "entryText": {
            "en": progress,
            "hi": progress,
            "org": progress,
        },
        "category": DIARY_ENTRY_CATEGORY.EVIDENCE if resolved_urls else DIARY_ENTRY_CATEGORY.DIARY_RECORD,
        "supportedUrls": resolved_urls,
        "evidenceIds": unique_evd_ids,
        "createdById": creator_id,
        "updatedById": None,
        "history": [
            {
                "action": "CREATED",
                "timestamp": now,
                "userId": creator_id,
                "description": progress,  # stored key unchanged for existing records
            }
        ],
        "deletedAt": None,
        "createdAt": now,
        "updatedAt": now,
        "__v": 0
    }
    if progress_date is not None:
        entry_doc["progressDate"] = progress_date
    with _changing_diary_content(diary_doc["_id"]):
        if closure_entry:
            entries_coll.update_one(
                {"_id": closure_entry["_id"]},
                {
                    "$set": {
                        "entryNumber": next_entry_no + 1,
                        "paraNumber": format_para_number(next_para_no + 1),
                        "updatedAt": now,
                    }
                }
            )
        entries_coll.insert_one(entry_doc)
        logger.debug("Progress entry %s persisted progressDate=%r", entry_oid, entry_doc.get("progressDate"))
        diaries_coll.update_one({"_id": diary_doc["_id"]}, {"$set": {"updatedAt": now}})

    return entry_doc


def is_progress_entry(entry: Dict[str, Any]) -> bool:
    """
    True only for entries created through the Progress API. The opening paragraph, the case
    introduction with the original application (paragraph 02 of Diary 01), the closing
    paragraph and evidence paragraphs are system entries. Progress entries are recognised by
    their first history record (`CREATED`), which no system entry has, so this also holds for
    diaries saved before any marker existed. Nothing is added to the stored documents.
    """
    if entry.get("evidenceUpload"):
        return False
    history = entry.get("history") or []
    return bool(history) and isinstance(history[0], dict) and history[0].get("action") == "CREATED"


@_serialized_per_case(_case_id_of_entry)
def update_progress_entry_in_mongodb(
    entry_id: str,
    description: Optional[str] = None,
    action_location: Optional[str] = None,
    activity_date: Optional[str] = None,
    activity_time: Optional[str] = None,
    evidence_ids: Optional[List[str]] = None,
    updated_by: Optional[str] = None,
    reason: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Updates an investigation progress entry ONLY if its parent diary is OPEN (isLocked=False).
    Preserves createdAt and appends full change record to history.
    """
    db = get_db()
    entries_coll = db["case_diary_entries"]
    try:
        oid = ObjectId(entry_id)
    except Exception:
        raise ValueError("Invalid entry_id.")

    entry = entries_coll.find_one({"_id": oid, "deletedAt": None})
    if not entry:
        raise ValueError("Progress entry not found.")
    if entry.get("evidenceUpload"):
        raise PermissionError("Evidence upload entries cannot be edited as progress.")
    if not is_progress_entry(entry):
        raise PermissionError(
            "Only investigation progress entries can be edited. The case introduction, "
            "original application and other system paragraphs are protected."
        )

    diary_doc = get_diary_from_mongodb(entry.get("caseDiaryId"))
    if diary_doc and diary_doc.get("isLocked", False):
        raise PermissionError("Cannot modify progress entry: parent Case Diary is LOCKED.")

    now = datetime.datetime.utcnow()
    updater = _require_actor_id(updated_by)
    old_text = entry.get("entryText", {}).get("hi") if isinstance(entry.get("entryText"), dict) else str(entry.get("entryText", ""))

    update_fields: Dict[str, Any] = {
        "updatedAt": now,
        "updatedById": updater,
    }
    if description is not None:
        update_fields["entryText"] = {"en": description, "hi": description, "org": description}
    if action_location is not None:
        update_fields["actionLocation"] = action_location
    if activity_date is not None:
        update_fields["activityDate"] = normalize_date_label(activity_date)
    if activity_time is not None:
        update_fields["activityTime"] = activity_time

    if evidence_ids is not None:
        resolved_urls = []
        unique_ids = []
        seen = set()
        for eid in evidence_ids:
            if eid and eid not in seen:
                seen.add(eid)
                evd = get_evidence_by_id(
                    eid, case_id=diary_doc["caseId"] if diary_doc else None,
                )
                if evd:
                    unique_ids.append(eid)
                    resolved_urls.append({
                        "evidenceId": evd.get("evidenceId"),
                        "url": evd.get("url"),
                        "type": evd.get("category"),
                        "filename": evd.get("originalFilename"),
                    })
        update_fields["evidenceIds"] = unique_ids
        update_fields["supportedUrls"] = resolved_urls
        update_fields["category"] = DIARY_ENTRY_CATEGORY.EVIDENCE if resolved_urls else DIARY_ENTRY_CATEGORY.DIARY_RECORD

    history_item = {
        "action": "UPDATED",
        "timestamp": now,
        "userId": updater,
        "previousText": old_text,
        "newText": description if description is not None else old_text,
        "reason": reason or "",
    }

    change = {"$set": update_fields, "$push": {"history": history_item}}
    if diary_doc:
        with _changing_diary_content(diary_doc["_id"]):
            entries_coll.update_one({"_id": oid}, change)
            db["case_diaries"].update_one({"_id": diary_doc["_id"]}, {"$set": {"updatedAt": now}})
    else:
        entries_coll.update_one({"_id": oid}, change)

    return entries_coll.find_one({"_id": oid})


def _officer_text(value: Any) -> str:
    variants = (value.get(lang) for lang in ("hi", "org", "en")) if isinstance(value, dict) else (value,)
    return next((part.strip() for part in variants if isinstance(part, str) and part.strip()), "")


@_serialized_per_case(_case_id_of_diary)
def lock_diary_in_mongodb(
    diary_id: str,
    locked_by: str,
    signature_data: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Explicitly locks a Case Diary. Preserves original content, records timestamp,
    officer details, digital signature, and audit trail, and appends the daily
    closure statement as the final paragraph (exactly once).

    The lock is claimed atomically first, so concurrent requests cannot both append
    the statement. If appending fails, the lock is rolled back.
    """
    db = get_db()
    diary_doc = get_diary_from_mongodb(diary_id)
    if not diary_doc:
        raise ValueError("Case diary not found.")
    if diary_doc.get("isLocked", False):
        raise ValueError("Case diary is already LOCKED.")

    locker_id = _require_actor_id(locked_by)
    identities = [ObjectId(locker_id), locker_id]
    officer = db["users"].find_one(
        {"_id": {"$in": identities}}, {"firstName": 1, "lastName": 1},
    ) or {}
    profile = db["user_profiles"].find_one(
        {"userId": {"$in": identities}, "deletedAt": None}, {"rank": 1, "designation": 1},
    ) or {}
    name = " ".join(filter(None, (_officer_text(officer.get(field)) for field in ("firstName", "lastName"))))
    rank = _officer_text(profile.get("rank")) or _officer_text(profile.get("designation"))
    now = datetime.datetime.utcnow()

    sig_obj = {
        "officerId": locker_id,
        "officerName": name or LOCK_DEFAULT_OFFICER_NAME,
        "officerRank": rank or LOCK_DEFAULT_OFFICER_RANK,
        "signatureData": signature_data or "",
        "signedAt": now,
        "remarks": "",
    }
    audit_entry = {
        "action": "DIARY_LOCKED",
        "timestamp": now,
        "userId": locker_id,
        "details": f"Diary locked by {sig_obj['officerName']} ({sig_obj['officerRank']}).",
    }

    lock_fields = {
        "isLocked": True,
        "status": "LOCKED",
        "lockedAt": now,
        "lockedById": locker_id,
        "lockingSignature": sig_obj,
        "updatedAt": now,
    }
    claim = db["case_diaries"].update_one(
        {"_id": diary_doc["_id"], "isLocked": {"$ne": True}},
        {"$set": lock_fields, "$inc": {"contentRevision": 1}, "$push": {"auditLog": audit_entry}},
    )
    if claim.matched_count == 0:
        raise ValueError("Case diary is already LOCKED.")

    closure_oid = ObjectId()
    try:
        _append_closing_entry(diary_doc, closure_oid, locker_id, now)
    except Exception:
        logger.error(f"Closure statement could not be saved; rolling back lock of diary {diary_id}.")
        db["case_diary_entries"].delete_one({"_id": closure_oid})
        db["case_diaries"].update_one(
            {"_id": diary_doc["_id"]},
            {
                "$set": {key: diary_doc.get(key) for key in lock_fields},
                "$inc": {"contentRevision": 1},
                "$pull": {"auditLog": {"action": "DIARY_LOCKED", "timestamp": now}},
            },
        )
        # Nothing changed in the end: a PDF that was current before the attempt stays current.
        previous = diary_doc.get("pdfRevision")
        if previous is not None and previous == diary_doc.get("contentRevision"):
            db["case_diaries"].update_one(
                {"_id": diary_doc["_id"], "pdfRevision": previous, "contentRevision": previous + 2},
                {"$set": {"pdfRevision": previous + 2}},
            )
        raise

    _bump_content_revision_safely(diary_doc["_id"])
    return get_diary_from_mongodb(diary_id)


def _append_closing_entry(
    diary_doc: Dict[str, Any],
    entry_oid: ObjectId,
    user_id: str,
    now: datetime.datetime,
) -> None:
    """Appends the closure paragraph to the end of a diary unless it already has one."""
    db = get_db()
    diary_id = str(diary_doc["_id"])
    case_id = str(diary_doc.get("caseId"))

    # Queried directly so that a read error fails the lock instead of looking like an empty diary.
    entries = list(
        db["case_diary_entries"].find({"caseDiaryId": diary_id, "deletedAt": None}).sort("entryNumber", 1)
    )
    statement = _normalize_text(DIARY_CLOSING_STATEMENT)
    if any(is_closing_entry(e) for e in entries) or (
        entries and _normalize_text(_entry_text(entries[-1])).endswith(statement)
    ):
        return

    # Continue this diary's own numbering; fall back to the case-wide next number
    # if another diary already uses it.
    para_no = max((_parse_para_int(e.get("paraNumber")) for e in entries), default=0) + 1
    other_numbers = {
        _parse_para_int(e.get("paraNumber"))
        for e in db["case_diary_entries"].find({"caseId": case_id, "deletedAt": None})
        if e.get("caseDiaryId") != diary_id
    }
    if not entries or para_no in other_numbers:
        para_no = get_next_para_number_for_case(case_id, diary_id)

    db["case_diary_entries"].insert_one({
        "_id": entry_oid,
        "caseId": case_id,
        "caseDiaryId": diary_id,
        "caseDiary": diary_doc["_id"],
        "entryNumber": max((int(e.get("entryNumber", 0)) for e in entries), default=0) + 1,
        "paraNumber": format_para_number(para_no),
        "actionLocation": "",
        "activityDate": _date_not_after_today(diary_doc.get("diaryDate") or ""),
        "activityTime": None,
        "entryText": {
            "en": DIARY_CLOSING_STATEMENT,
            "hi": DIARY_CLOSING_STATEMENT,
            "org": DIARY_CLOSING_STATEMENT,
        },
        "category": DIARY_ENTRY_CATEGORY.DIARY_RECORD,
        "supportedUrls": [],
        "evidenceIds": [],
        "createdById": user_id,
        "updatedById": None,
        "history": [{
            "action": "CREATED_ON_LOCK",
            "timestamp": now,
            "userId": user_id,
            "description": DIARY_CLOSING_STATEMENT,
        }],
        "deletedAt": None,
        "createdAt": now,
        "updatedAt": now,
        "__v": 0
    })


# ==============================================================================
# Published PDF (Vercel Blob) Bookkeeping
# ==============================================================================

def load_diary_snapshot(diary_id: str) -> Tuple[Dict[str, Any], Dict[str, Any], List[Dict[str, Any]]]:
    """
    Reads (diary, case, entries) consistently for PDF rendering. Unlike the lenient
    getters, read errors propagate, so a failed read never renders as an empty diary.
    """
    db = get_db()
    with _case_write_lock(_case_id_of_diary(diary_id)):
        diary = db["case_diaries"].find_one({"_id": ObjectId(diary_id)})
        if not diary:
            raise ValueError("Case diary not found.")
        case = db["cases"].find_one({"_id": ObjectId(diary.get("caseId"))})
        if not case:
            raise ValueError("Case not found.")
        entries = list(
            db["case_diary_entries"].find({"caseDiaryId": str(diary_id), "deletedAt": None}).sort("entryNumber", 1)
        )
    return diary, case, entries


def current_pdf_url(diary: Dict[str, Any], entries: List[Dict[str, Any]]) -> Optional[str]:
    """The stored Blob URL if that PDF shows the diary's latest content, otherwise None."""
    url = diary.get("pdfUrl")
    if not is_blob_url(url):
        return None
    if "contentRevision" in diary or "pdfRevision" in diary:
        revision = diary.get("pdfRevision")
        return url if revision is not None and revision == (diary.get("contentRevision") or 0) else None
    # Diaries saved before revisions existed: trust the creation PDF only if nothing changed since.
    created = diary.get("createdAt")
    untouched = (
        not diary.get("isLocked", False)
        and created is not None
        and all(e.get("updatedAt") and e["updatedAt"] <= created for e in entries)
        and not any(is_closing_entry(e) for e in entries)
    )
    return url if untouched else None


def finalized_pdf_url(diary: Dict[str, Any], entries: List[Dict[str, Any]]) -> Optional[str]:
    """
    The published PDF of a locked diary. That file is final: it is served and copied,
    never rendered again. None if the diary is open or its final PDF is not published yet.
    """
    if not diary.get("isLocked", False):
        return None
    if "contentRevision" in diary or "pdfRevision" in diary:
        return current_pdf_url(diary, entries)
    url = diary.get("pdfUrl")  # locked before revisions existed: keep the original as it is
    return url if is_blob_url(url) else None


def save_published_pdf(diary: Dict[str, Any], url: str) -> bool:
    """
    Stores `url` as the PDF of the revision held by the `diary` snapshot. Returns False,
    changing nothing, if the content or the stored URL changed since the snapshot.
    The replaced Blob URL is queued for deletion in the same atomic write.
    """
    revision = diary.get("contentRevision") or 0
    previous = diary.get("pdfUrl")
    update: Dict[str, Any] = {"$set": {
        "pdfUrl": url,
        "downloadUrl": url,
        "contentRevision": revision,
        "pdfRevision": revision,
    }}
    if is_blob_url(previous) and previous != url:
        update["$addToSet"] = {"supersededPdfUrls": previous}
    case_id = str(diary.get("caseId"))
    # Finalized URLs are themselves inputs to the cumulative PDF's fingerprint.
    fence = changing_case_pdf_content(case_id) if diary.get("isLocked") else nullcontext()
    with _case_write_lock(case_id), fence:
        result = get_db()["case_diaries"].update_one(
            {
                "_id": diary["_id"],
                "contentRevision": revision if revision else {"$in": [0, None]},
                "pdfUrl": previous,
            },
            update,
        )
    return result.matched_count == 1


def forget_superseded_pdf(diary_oid: ObjectId, url: str) -> None:
    get_db()["case_diaries"].update_one({"_id": diary_oid}, {"$pull": {"supersededPdfUrls": url}})


# ---- Cumulative case PDF (all diaries of a case), recorded on the case document ----

def load_case_snapshot(case_id: str) -> Tuple[Dict[str, Any], List[CaseDiary]]:
    """
    Reads (case, diary models in diary-number order) consistently. Read errors propagate,
    so the cumulative PDF is never rendered with a diary or entry silently missing.
    """
    case, models, _ = load_case_pdf_parts(case_id)
    return case, models


def load_case_pdf_parts(
    case_id: str, *, include_evidence_preview: bool = True,
) -> Tuple[Dict[str, Any], List[CaseDiary], List[Optional[str]]]:
    """load_case_snapshot plus, for each diary, the URL of its final PDF if it has one."""
    db = get_db()
    with _case_write_lock(case_id):
        case = db["cases"].find_one({"_id": ObjectId(case_id)})
        if not case:
            raise ValueError("Case not found.")
        diaries = list(
            db["case_diaries"].find({"caseId": str(case_id), "deletedAt": None})
            .sort([("createdAt", 1), ("_id", 1)])
        )
        diaries.sort(key=lambda diary: int(diary.get("diaryNo", 1)))
        if not diaries:
            raise ValueError("No diaries found for this case.")
        models, final_urls = [], []
        for d in diaries:
            entries = list(
                db["case_diary_entries"]
                .find({"caseDiaryId": str(d["_id"]), "deletedAt": None}).sort("entryNumber", 1)
            )
            final_url = finalized_pdf_url(d, entries)
            models.append(build_case_diary_model_from_db(
                case, d, entries, include_evidence_preview=include_evidence_preview and not final_url,
            ))
            final_urls.append(final_url)
    return case, models, final_urls


def case_pdf_fingerprint(models: List[CaseDiary], final_urls: List[Optional[str]]) -> str:
    """Identifies the exact content a cumulative PDF is rendered from."""
    parts = []
    for model, final_url in zip(models, final_urls):
        if final_url:
            parts.append(final_url)
            continue
        diary = model.model_dump()
        for entry, model_entry in zip(diary["entries"], model.entries):
            if model_entry.progress_date:
                entry["progress_date"] = model_entry.progress_date
            for evidence in entry["evidence_refs"] or []:
                # The immutable evidence reference identifies the stored preview.
                evidence.pop("preview", None)
        parts.append(diary)
    content = json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def current_case_pdf_url(case: Dict[str, Any], fingerprint: str) -> Optional[str]:
    """The stored cumulative Blob URL if it shows the case's latest content, otherwise None."""
    url = case.get("casePdfUrl")
    return url if (
        not case.get("casePdfPendingWrites")
        and case.get("casePdfFingerprint") == fingerprint
        and is_blob_url(url)
        and "@" not in urlsplit(url).netloc
    ) else None


def latest_case_pdf_url(case_id: str) -> Optional[str]:
    try:
        case, models, final_urls = load_case_pdf_parts(case_id, include_evidence_preview=False)
        url = current_case_pdf_url(case, case_pdf_fingerprint(models, final_urls))
        if url and get_db()["cases"].find_one({
            "_id": case["_id"], "casePdfUrl": url,
            "casePdfContentRevision": case.get("casePdfContentRevision"),
            "casePdfPendingWrites": {"$in": [0, None]},
        }, {"_id": 1}):
            return url
        return None
    except ValueError:
        return None


def save_published_case_pdf(case: Dict[str, Any], url: str, fingerprint: str) -> bool:
    """
    Stores the cumulative PDF URL. Returns False, changing nothing, if any diary changed
    since the render or another URL was saved since the `case` snapshot.
    The replaced Blob URL is queued for deletion in the same atomic write.
    """
    previous = case.get("casePdfUrl")
    if case.get("casePdfPendingWrites"):
        return False
    update: Dict[str, Any] = {"$set": {"casePdfUrl": url, "casePdfFingerprint": fingerprint}}
    if is_blob_url(previous) and previous != url:
        update["$addToSet"] = {"supersededCasePdfUrls": previous}
    case_id = str(case["_id"])
    with _case_write_lock(case_id):
        _, models, final_urls = load_case_pdf_parts(case_id, include_evidence_preview=False)
        if case_pdf_fingerprint(models, final_urls) != fingerprint:
            return False
        result = get_db()["cases"].update_one(
            {"_id": case["_id"], "casePdfUrl": previous,
             "casePdfFingerprint": case.get("casePdfFingerprint"),
             "casePdfContentRevision": case.get("casePdfContentRevision"),
             "casePdfPendingWrites": {"$in": [0, None]}},
            update,
        )
    return result.matched_count == 1


def forget_superseded_case_pdf(case_oid: ObjectId, url: str) -> None:
    get_db()["cases"].update_one({"_id": case_oid}, {"$pull": {"supersededCasePdfUrls": url}})


# ==============================================================================
# Evidence Management ('evidences' collection)
# ==============================================================================

def reserve_evidence_numbers(case_id: str, count: int) -> int:
    """Reserve a permanent range in the case document, even if the upload later fails."""
    db = get_db()
    evidences = db["evidences"]
    evidences.create_index(
        [("caseId", 1), ("evidenceNo", 1)], unique=True,
        partialFilterExpression={"evidenceNo": {"$exists": True}},
        name="case_evidence_number",
    )
    cases = db["cases"].with_options(write_concern=pymongo.write_concern.WriteConcern("majority"))
    query = {"_id": ObjectId(case_id), "deletedAt": None}
    case = cases.find_one(query, {"evidenceSequence": 1})
    if not case:
        raise ValueError("Case not found.")
    if case.get("evidenceSequence") is None:
        previous = list(evidences.find({"caseId": case_id}, {"evidenceId": 1, "evidenceNo": 1}))
        high_water_mark = len(previous)
        for item in previous:
            number = item.get("evidenceNo")
            if not isinstance(number, int):
                legacy = re.fullmatch(r"(?:EVD-[A-Za-z0-9]+-\d{8}-|.+-EVE-)(\d+)",
                                      str(item.get("evidenceId") or ""), re.IGNORECASE)
                number = int(legacy[1]) if legacy else 0
            high_water_mark = max(high_water_mark, number)
        cases.update_one(query, {"$max": {"evidenceSequence": high_water_mark}})
    case = cases.find_one_and_update(
        query, {"$inc": {"evidenceSequence": count}},
        return_document=pymongo.ReturnDocument.AFTER,
    )
    if not case:
        raise ValueError("Case not found.")
    return case["evidenceSequence"] - count + 1


def save_evidence_batch(records: List[Dict[str, Any]], diary: Dict[str, Any]) -> None:
    """Commit the original-file records, chronological entries and PDF revision together."""
    db = get_db()
    db["evidences"].create_index(
        [("caseId", 1), ("uploadedById", 1), ("uploadBatchKey", 1), ("uploadBatchIndex", 1)],
        unique=True, partialFilterExpression={"uploadBatchIndex": {"$exists": True}},
        name="case_evidence_upload_batch",
    )
    diary_id = str(diary["_id"])
    case_id = records[0]["caseId"]
    entries = db["case_diary_entries"]
    existing = list(entries.find({"caseDiaryId": diary_id, "deletedAt": None}).sort("entryNumber", 1))
    closure = existing[-1] if existing and is_closing_entry(existing[-1]) else None
    next_entry = max((int(e.get("entryNumber", 0)) for e in existing), default=0) + 1
    next_para = get_next_para_number_for_case(case_id, diary_id)
    if closure:
        next_entry = int(closure["entryNumber"])
        next_para = _parse_para_int(closure.get("paraNumber")) or next_para

    new_entries = []
    for offset, record in enumerate(records):
        text = EVIDENCE_STATEMENTS[record["category"]]
        now = record["createdAt"]
        uploaded_at = now.astimezone(datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
        oid = ObjectId()
        record["entryId"] = str(oid)
        record["diaryId"] = diary_id
        record["paragraphNo"] = next_para + offset
        new_entries.append({
            "_id": oid, "caseId": case_id, "caseDiaryId": diary_id, "caseDiary": diary["_id"],
            "entryNumber": next_entry + offset, "paraNumber": format_para_number(record["paragraphNo"]),
            "title": "साक्ष्य", "actionLocation": "साक्ष्य",
            "activityDate": uploaded_at.strftime("%d/%m/%y"),
            "activityTime": uploaded_at.strftime("%H:%M:%S"),
            "entryText": {"en": text, "hi": text, "org": text},
            "category": DIARY_ENTRY_CATEGORY.EVIDENCE, "evidenceUpload": True,
            "evidenceIds": [str(record["_id"])],
            "supportedUrls": [{
                "evidenceId": record["evidenceId"], "url": record["url"], "type": record["category"],
                "filename": record["originalFilename"], "description": record["description"],
            }],
            "createdById": record["uploadedById"], "updatedById": None,
            "history": [{"action": "CREATED", "timestamp": now, "userId": record["uploadedById"],
                         "description": text}],
            "createdAt": now, "updatedAt": now, "deletedAt": None, "__v": 0,
        })

    def commit(session):
        saved = db["case_diaries"].update_one(
            {"_id": diary["_id"], "isLocked": {"$ne": True}, "deletedAt": None,
             "contentRevision": diary.get("contentRevision")},
            {"$inc": {"contentRevision": 1}, "$set": {"updatedAt": records[-1]["createdAt"]}},
            session=session,
        )
        if not saved.matched_count:
            raise ValueError("The selected diary changed. Retry the evidence request.")
        if closure:
            entries.update_one(
                {"_id": closure["_id"]},
                {"$set": {"entryNumber": next_entry + len(records),
                          "paraNumber": format_para_number(next_para + len(records)),
                          "updatedAt": records[-1]["createdAt"]}},
                session=session,
            )
        db["evidences"].insert_many(records, session=session)
        entries.insert_many(new_entries, session=session)

    with db.client.start_session() as session:
        session.with_transaction(commit, write_concern=pymongo.write_concern.WriteConcern("majority"))


def list_evidence_for_case(case_id: str) -> List[Dict[str, Any]]:
    """List non-deleted case evidence across all diaries."""
    query = {"caseId": str(case_id), "deletedAt": None}
    return list(get_db()["evidences"].find(query).sort([("evidenceNo", 1), ("_id", 1)]))


def get_evidence_by_id(evidence_identifier: str, *, case_id: Optional[str] = None,
                       user_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Finds evidence by either custom evidenceId (EVD-...) or MongoDB ObjectId."""
    db = get_db()
    query = {"deletedAt": None}
    if case_id is not None:
        query["caseId"] = str(case_id)
    if user_id is not None:
        if ObjectId.is_valid(evidence_identifier):
            doc = db["evidences"].find_one({"_id": ObjectId(evidence_identifier), **query})
            if doc and get_case_from_mongodb(doc["caseId"], user_id=user_id):
                return doc
        matches = [
            doc for doc in db["evidences"].find({"evidenceId": str(evidence_identifier), **query})
            if get_case_from_mongodb(doc["caseId"], user_id=user_id)
        ]
        return matches[0] if len(matches) == 1 else None
    doc = db["evidences"].find_one({"evidenceId": str(evidence_identifier), **query})
    if doc:
        return doc
    try:
        return db["evidences"].find_one({"_id": ObjectId(evidence_identifier), **query})
    except Exception:
        return None


def get_evidence_by_url(url: str) -> Optional[Dict[str, Any]]:
    """Finds evidence by its stored URL."""
    db = get_db()
    return db["evidences"].find_one({"url": str(url), "deletedAt": None})


# ==============================================================================
# Consistent DB -> CaseDiary Model Builder (JSON & PDF Parity)
# ==============================================================================

def _legacy_photo_source(case_id: str, url: str) -> str:
    """
    A photograph linked by older entries may sit behind an authenticated evidence URL,
    which the PDF renderer cannot open. If this case holds the file, embed a display
    preview read from private storage; otherwise keep the URL.
    """
    record = get_db()["evidences"].find_one({"caseId": case_id, "url": url, "deletedAt": None})
    path = (record or {}).get("localPath")
    if not path:
        return url
    try:
        if os.path.isfile(path + ".preview.png"):
            with open(path + ".preview.png", "rb") as stored:
                preview = stored.read()
        else:
            with open(path, "rb") as original:
                preview = photo_preview(original.read(), os.path.splitext(path)[1].lower().lstrip("."))
    except Exception as e:
        logger.warning(f"Stored photograph could not be prepared for the PDF: {type(e).__name__}")
        return url
    return "data:image/png;base64," + base64.b64encode(preview).decode("ascii")


def build_case_diary_model_from_db(
    case_doc: Dict[str, Any],
    diary_doc: Dict[str, Any],
    entries_docs: List[Dict[str, Any]],
    *,
    include_evidence_preview: bool = True,
) -> CaseDiary:
    """
    Reconstructs a CaseDiary Pydantic model directly from persisted MongoDB documents,
    ensuring 100% parity between JSON API responses and generated PDFs.
    """
    raw_meta = case_doc.get("rawFirMetadata") or {}
    from igwa_diary.models import parse_fir_metadata_from_dict
    meta = FIRMetadata(**raw_meta) if raw_meta else parse_fir_metadata_from_dict(case_doc)

    diary_no_int = int(diary_doc.get("diaryNo", 1))
    diary_no_str = str(diary_no_int).zfill(2)
    diary_date = diary_doc.get("diaryDate") or (meta.fir_date if meta else "")

    mapped_entries: List[CaseDiaryEntry] = []
    for e in entries_docs:
        # An unlocked diary never shows the closure paragraph (older diaries stored one at creation).
        if not diary_doc.get("isLocked", False) and is_closing_entry(e):
            continue
        txt = e.get("entryText", {}).get("hi") if isinstance(e.get("entryText"), dict) else str(e.get("entryText", ""))
        imgs: List[str] = []
        refs: List[Dict[str, Any]] = []
        for item in (e.get("supportedUrls") or []):
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("type", "")).upper()
            url = item.get("url", "")
            if e.get("evidenceUpload"):
                uploaded_at = e.get("createdAt")
                if isinstance(uploaded_at, datetime.datetime):
                    if uploaded_at.tzinfo is None:
                        uploaded_at = uploaded_at.replace(tzinfo=datetime.timezone.utc)
                    uploaded_at = uploaded_at.astimezone(datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
                else:
                    uploaded_at = None
                ref = {**item, "uploadedEvidence": True, "typeLabel": EVIDENCE_TYPE_LABELS.get(item_type, item_type),
                       "uploadDate": uploaded_at.strftime("%d/%m/%Y") if uploaded_at else e.get("activityDate"),
                       "uploadTime": uploaded_at.strftime("%H:%M") if uploaded_at else e.get("activityTime")}
                if item_type == EvidenceCategory.PHOTOGRAPH:
                    ref["photoStatement"] = EVIDENCE_STATEMENTS[EvidenceCategory.PHOTOGRAPH]
                    if include_evidence_preview:
                        evidence = get_evidence_by_id((e.get("evidenceIds") or [""])[0], case_id=str(case_doc["_id"]))
                        if not evidence or not evidence.get("localPath"):
                            raise ValueError("Stored evidence preview is missing.")
                        with open(evidence["localPath"] + ".preview.png", "rb") as preview:
                            ref["preview"] = "data:image/png;base64," + base64.b64encode(preview.read()).decode("ascii")
                refs.append(ref)
            elif item_type == EvidenceCategory.PHOTOGRAPH or (
                url and any(url.lower().endswith(ext) for ext in [".png", ".jpg", ".jpeg", ".webp", ".gif"])
            ):
                if url:
                    source = _legacy_photo_source(str(case_doc["_id"]), url)
                    if source not in imgs:
                        imgs.append(source)
            else:
                refs.append(item)

        created_iso = e.get("createdAt").isoformat() if isinstance(e.get("createdAt"), datetime.datetime) else None
        updated_iso = e.get("updatedAt").isoformat() if isinstance(e.get("updatedAt"), datetime.datetime) else None
        progress_date = e.get("progressDate")
        if not progress_date and is_progress_entry(e) and created_iso:
            created_at = e["createdAt"]
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=datetime.timezone.utc)
            ist = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
            progress_date = created_at.astimezone(ist).strftime("%d-%m-%Y")
        if progress_date:
            logger.debug("Progress entry %s PDF progress_date=%s", e.get("_id"), progress_date)

        mapped_entries.append(CaseDiaryEntry(
            para_number=e.get("paraNumber") or format_para_number(int(e.get("entryNumber", 1))),
            date=e.get("activityDate") or diary_date,
            time=e.get("activityTime") or None,
            progress_date=progress_date,
            title=e.get("title") or None,
            action_location=e.get("actionLocation") or None,
            content=txt,
            application_text=(
                meta.complaint_text
                if meta and meta.complaint_text and diary_no_int == 1 and e.get("paraNumber") == "(02)"
                and not e.get("evidenceUpload") else None
            ),
            images=imgs,
            evidence_refs=refs,
            entry_id=str(e.get("_id")),
            created_at=created_iso,
            updated_at=updated_iso,
        ))

    locked_at = diary_doc.get("lockedAt")
    locked_iso = locked_at.isoformat() if isinstance(locked_at, datetime.datetime) else None
    submission_date = diary_date
    if diary_doc.get("isLocked") and locked_iso:
        if locked_at.tzinfo is None:
            locked_at = locked_at.replace(tzinfo=datetime.timezone.utc)
        ist = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
        submission_date = locked_at.astimezone(ist).strftime("%d/%m/%y")
    sig = diary_doc.get("lockingSignature")
    if isinstance(sig, dict) and isinstance(sig.get("signedAt"), datetime.datetime):
        sig = {**sig, "signedAt": sig["signedAt"].isoformat()}

    # Placeholders stored when a lock request named no officer must not hide the case's own officer.
    signed = sig if isinstance(sig, dict) else {}
    signed_name = signed.get("officerName")
    signed_rank = signed.get("officerRank")
    if signed_name == LOCK_DEFAULT_OFFICER_NAME:
        signed_name = None
        if signed_rank == LOCK_DEFAULT_OFFICER_RANK:
            signed_rank = None

    return CaseDiary(
        diary_number=diary_no_str,
        supplement_label=diary_doc.get("supplementLabel") or None,
        state=meta.state if meta else "बिहार",
        district=meta.district if meta else "",
        police_station=meta.police_station if meta else "",
        fir_number=meta.fir_number if meta else str(case_doc.get("firNumber", "")),
        fir_date=meta.fir_date if meta else "",
        acts_and_sections=(meta.acts_and_sections if meta else str(case_doc.get("legalSections", ""))) if diary_no_int == 1 else (meta.acts_and_sections if meta else "पूर्ववत"),
        incident_date=meta.incident_date or (meta.fir_date if meta else None),
        incident_place=meta.place_of_occurrence if meta else None,
        special_case_no=diary_doc.get("specialReport") or (meta.special_case_no if meta else None),
        vs_name=meta.vs_name if meta else "बिहार सरकार",
        investigating_officer_name=signed_name or (meta.investigating_officer_name if meta else ""),
        investigating_officer_rank=signed_rank or (meta.investigating_officer_rank if meta else LOCK_DEFAULT_OFFICER_RANK),
        submission_date=submission_date,
        diary_date=diary_date,
        is_locked=bool(diary_doc.get("isLocked", False)),
        locked_at=locked_iso,
        locking_signature=sig,
        entries=mapped_entries,
    )
