"""Read-side mapping for the app's case list."""

import datetime
from typing import Any, Optional
from urllib.parse import urlsplit

from bson import ObjectId

from igwa_diary.database import case_access_filter, get_db, parse_date_flexible
from igwa_diary.models import CaseListItem, CaseListMeta, CaseListResponse
from igwa_diary.storage import is_blob_url


def _localized(value: Any) -> Any:
    if isinstance(value, dict):
        return value.get("hi") or value.get("org") or value.get("en")
    return value


def _text(value: Any) -> Optional[str]:
    value = _localized(value)
    if isinstance(value, (str, ObjectId)):
        return str(value)
    return None


def _strings(value: Any) -> list[str]:
    value = _localized(value)
    if not isinstance(value, list):
        value = [value]
    return [text for item in value if (text := _text(item))]


def _iso_date(value: Any) -> Optional[str]:
    try:
        if isinstance(value, str):
            try:
                value = datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            except ValueError:
                pass
        date = parse_date_flexible(value)
        if date is None:
            return None
        if date.tzinfo is None:
            date = date.replace(tzinfo=datetime.timezone.utc)
        return date.astimezone(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    except (ValueError, OverflowError):
        return None


def _case_list_item(case: dict, summaries: dict, conversation_id: Optional[str]) -> CaseListItem:
    case_id = str(case["_id"])
    pdf_url = case.get("casePdfUrl")
    try:
        if not is_blob_url(pdf_url) or "@" in urlsplit(pdf_url).netloc:
            pdf_url = None
    except ValueError:
        pdf_url = None
    return CaseListItem(
        id=case_id,
        conversation_id=conversation_id,
        status=_text(case.get("status")),
        title=_text(case.get("title")),
        firNumber=_text(case.get("firNumber")),
        firDate=_iso_date(case.get("firDate") or case.get("fIRDate")),
        firDocument=_text(case.get("firDocument")),
        policeStation=_text(case.get("policeStation")),
        district=_text(case.get("district")),
        firRegisteredBy=_text(case.get("firRegisteredBy")),
        accusedPersons=_strings(case.get("accusedPersons")),
        legalSections=_strings(case.get("legalSections") or case.get("legalSection")),
        incidentDate=_iso_date(case.get("incidentDate")),
        incidentLocation=_text(case.get("incidentLocation")),
        assignedToId=_text(case.get("assignedToId")) or _text(case.get("assignedTo")),
        assignedAt=_iso_date(case.get("assignedAt")),
        assignedById=_text(case.get("assignedById")) or _text(case.get("assignedBy")),
        casePreview=_text(case.get("casePreview")) or None,
        summary=summaries.get(case_id, _text(case.get("summary"))),
        casePdfUrl=pdf_url,
        deletedAt=_iso_date(case.get("deletedAt")),
        createdAt=_iso_date(case.get("createdAt")),
        updatedAt=_iso_date(case.get("updatedAt")),
    )


def list_user_cases(user_id: str, page: int, limit: int) -> CaseListResponse:
    db = get_db()
    query = case_access_filter(user_id)
    total = db["cases"].count_documents(query)
    total_pages = (total + limit - 1) // limit
    offset = (page - 1) * limit
    cases = list(db["cases"].find(query, {"rawFirMetadata": 0}).sort(
        [("createdAt", -1), ("_id", -1)],
    ).skip(offset).limit(limit)) if offset < total else []

    summaries = {}
    conversation_ids = {}
    if cases:
        case_ids = [str(case["_id"]) for case in cases]
        diary_case_ids = [value for case in cases for value in (case["_id"], str(case["_id"]))]
        first_diaries = db["case_diaries"].find({
            "$or": [{"caseId": {"$in": diary_case_ids}}, {"case": {"$in": diary_case_ids}}],
            "diaryNo": {"$in": [1, "1", "01"]},
            "deletedAt": None,
            "summary": {"$exists": True},
        }, {"caseId": 1, "case": 1, "summary": 1}).sort("_id", 1)
        for diary in first_diaries:
            summaries.setdefault(str(diary.get("caseId") or diary.get("case")), _text(diary["summary"]))
        latest_conversations = db["conversations"].aggregate([
            {"$match": {
                "case_id": {"$in": case_ids},
                "user_id": user_id,
                "is_deleted": False,
                "$or": [
                    {"conversation_id": {"$exists": False}},
                    {"$expr": {"$eq": ["$conversation_id", {"$toString": "$_id"}]}},
                ],
            }},
            {"$sort": {"last_message_at": -1, "_id": -1}},
            {"$group": {"_id": "$case_id", "conversation_id": {"$first": "$_id"}}},
        ])
        conversation_ids = {row["_id"]: str(row["conversation_id"]) for row in latest_conversations}

    return CaseListResponse(
        success=True,
        statusCode=200,
        data=[_case_list_item(case, summaries, conversation_ids.get(str(case["_id"]))) for case in cases],
        meta=CaseListMeta(
            total=total,
            page=page,
            limit=limit,
            totalPages=total_pages,
            has_next=page < total_pages,
            has_previous=total_pages > 0 and page > 1,
        ),
    )
