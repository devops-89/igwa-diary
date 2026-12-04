"""Diary adapter for IGWA Chatbot's central history MongoDB contract.

The Chatbot resolver, resource authorization and timeline writer import the
Chatbot application. This adapter uses their storage conventions without
importing that application or adding a service dependency.
"""

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Annotated

from bson import ObjectId
from bson.errors import BSONError
from fastapi import HTTPException
from pydantic import BeforeValidator
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError
from pymongo.write_concern import WriteConcern

from igwa_diary.database import case_access_filter, get_db

logger = logging.getLogger(__name__)
CONVERSATION_HELP = (
    "Omit this field or send JSON null to start a conversation. Supply an existing owned ID to continue it. "
    "Invalid or unauthorized IDs return 404. An inconsistent stored ID or a different linked case returns 409. "
    "Successful responses include the resolved conversation_id."
)


def _case_title(case):
    # Use the FIR label, keeping contact details and long identifiers out of the sidebar.
    fir = str(case.get("firNumber") or "")
    fir = re.sub(r"https?://\S+|\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b", " ", fir, flags=re.IGNORECASE)
    fir = re.sub(r"(?<![\w/])\+?\d[\d\s-]{6,}\d(?![\w/])", " ", fir)
    title = " ".join(f"Case diary · {fir}".split()).rstrip(" ·")
    return title if len(title) <= 60 else title[:60].rstrip() + "…"


def validate_conversation_id(value):
    if value is not None and (not isinstance(value, str) or not ObjectId.is_valid(value)):
        raise HTTPException(404, "Conversation not found.")
    return value


ConversationId = Annotated[str | None, BeforeValidator(validate_conversation_id)]


def _now():
    now = datetime.now(timezone.utc)
    return now.replace(microsecond=now.microsecond // 1000 * 1000)


@dataclass(frozen=True)
class DiaryHistory:
    user_id: str
    conversation_id: ObjectId

    @classmethod
    def resolve(cls, user_id, value, *, case=None, session=None, creation_request_id=None):
        """Continue an owned conversation or create one for a validated case."""
        validate_conversation_id(value)
        try:
            if value is None:
                now = _now()
                conversation_object_id = ObjectId()
                fields = {
                    "_id": conversation_object_id, "conversation_id": str(conversation_object_id),
                    "user_id": user_id, "title": _case_title(case), "title_source": "auto",
                    "summary": None, "summary_upto_sequence": 0, "case_context": None,
                    "case_id": str(case["_id"]), "document_id": None, "message_count": 0,
                    "next_sequence": 1, "is_deleted": False, "created_at": now,
                    "updated_at": now, "last_message_at": now, "deleted_at": None,
                }
                conversations = get_db().conversations
                if creation_request_id is not None:
                    # Evidence already treats the same case/user/batch as a retry.
                    key = {"user_id": user_id, "creation_request_id": creation_request_id}
                    try:
                        doc = conversations.find_one_and_update(
                            key, {"$setOnInsert": fields}, upsert=True, return_document=ReturnDocument.AFTER,
                        )
                    except DuplicateKeyError:
                        doc = conversations.find_one(key)
                        if doc is None:
                            raise
                    if not doc["is_deleted"]:
                        history = cls(user_id, doc["_id"])
                        history.require_compatible(fields["case_id"])
                        return history
                return cls(user_id, conversations.insert_one(fields, session=session).inserted_id)

            history = cls(user_id, ObjectId(value))
            if case is None:
                history.owned(session)
            else:
                history.bind(str(case["_id"]), session)
        except PyMongoError:
            if session is not None:
                raise
            raise HTTPException(503, "Conversation history is unavailable.") from None
        return history

    @property
    def scope(self):
        return {"_id": self.conversation_id, "user_id": self.user_id, "is_deleted": False}

    def owned(self, session=None):
        db = get_db()
        doc = db.conversations.find_one(self.scope, session=session)
        if doc is None:
            raise HTTPException(404, "Conversation not found.")
        case_id, document_id = doc.get("case_id"), doc.get("document_id")
        if case_id is not None:
            if not ObjectId.is_valid(case_id) or not db.cases.find_one(
                {"_id": ObjectId(case_id), **case_access_filter(self.user_id)}, {"_id": 1}, session=session,
            ):
                raise HTTPException(404, "Conversation not found.")
        if document_id:
            identities = [{"evidenceId": document_id}]
            if ObjectId.is_valid(document_id):
                identities.append({"_id": ObjectId(document_id)})
            if not case_id or len(list(db.evidences.find(
                {"caseId": case_id, "deletedAt": None, "$or": identities}, {"_id": 1}, session=session,
            ).limit(2))) != 1:
                raise HTTPException(404, "Conversation not found.")
        if "conversation_id" in doc and doc["conversation_id"] != str(doc["_id"]):
            raise HTTPException(409, "Stored conversation ID does not match its MongoDB ID.")
        return doc

    def require_compatible(self, case_id, session=None):
        doc = self.owned(session)
        if doc.get("case_id") is not None and doc["case_id"] != case_id:
            raise HTTPException(409, "Conversation is linked to a different case.")
        return doc

    def bind(self, case_id, session=None):
        """Compare-and-set the same references as Chatbot's HistoryRepo.associate."""
        for _ in range(3):
            doc = self.require_compatible(case_id, session)
            if doc.get("case_id") == case_id:
                return
            result = get_db().conversations.update_one(
                {**self.scope, "case_id": None, "document_id": doc.get("document_id")},
                {"$set": {"case_id": case_id}, "$max": {"updated_at": _now()}},
                session=session,
            )
            if result.matched_count:
                return
        raise HTTPException(409, "Conversation associations changed. Retry the request.")

    @staticmethod
    def transaction(callback):
        with get_db().client.start_session() as session:
            return session.with_transaction(callback, write_concern=WriteConcern("majority"))

    def _append(self, key, source, events, session):
        db = get_db()
        before = db.conversations.find_one_and_update(
            self.scope, {"$inc": {"next_sequence": len(events)}},
            return_document=ReturnDocument.BEFORE, session=session,
        )
        if before is None:
            raise HTTPException(404, "Conversation not found.")
        at = _now()
        sequence = before.get("next_sequence", 1)
        scope = {"conversation_id": self.conversation_id, "user_id": self.user_id}
        db.messages.insert_many([
            {**scope, "role": role, "type": kind, "source": source,
             "status": "completed", "content": content, "references": references,
             "data": data, "metadata": {}, "request_id": key if offset < 2 else f"{key}/diary",
             **({"sources": []} if source == "paraphrase" else {}),
             "sequence_number": sequence + offset, "created_at": at, "updated_at": at}
            for offset, (role, kind, content, references, data) in enumerate(events)
        ], session=session)
        count = db.messages.count_documents({**scope, "status": "completed"}, session=session)
        activity = {"$max": {"message_count": count, "updated_at": at}}
        if before.get("last_message_at") is None:
            activity["$set"] = {"last_message_at": at}
        else:
            activity["$max"]["last_message_at"] = at
        db.conversations.update_one(self.scope, activity, session=session)

    def record(self, operation_id, case_id, events):
        """Retry only history. Insert the turn and reconcile activity in one transaction."""
        key = f"case_diary/{operation_id}"

        def write(session):
            doc = self.require_compatible(case_id, session)
            if doc.get("case_id") != case_id:
                raise HTTPException(409, "Conversation case association is unavailable.")
            db = get_db()
            scope = {"conversation_id": self.conversation_id, "user_id": self.user_id}
            existing = db.messages.find_one({**scope, "role": "user", "request_id": key}, session=session)
            if existing:
                # Resource-derived IDs replay the original immutable timeline result.
                return
            self._append(key, "case_diary", events, session)

        for attempt in range(2):
            try:
                self.transaction(write)
                return True
            except (PyMongoError, HTTPException, BSONError) as exc:
                if attempt or isinstance(exc, HTTPException):
                    logger.error("Diary history write failed for %s (%s).", key, type(exc).__name__)
                    return False

    def paraphrase_result(self, request_id, text, session=None):
        self.owned(session)
        scope = {
            "conversation_id": self.conversation_id, "user_id": self.user_id,
            "request_id": f"paraphrase/{request_id}", "source": "paraphrase",
            "type": "paraphrase", "status": "completed",
        }
        messages = get_db().messages
        user = messages.find_one({**scope, "role": "user"}, {"content": 1}, session=session)
        if user is None:
            return None
        if user["content"] != text:
            raise HTTPException(409, "This request_id was already used with different text.")
        assistant = messages.find_one({**scope, "role": "assistant"}, {"content": 1}, session=session)
        if assistant is None:
            raise HTTPException(503, "The paraphrase history could not be confirmed.")
        return assistant["content"]

    def record_paraphrase(self, request_id, text, result):
        def write(session):
            previous = self.paraphrase_result(request_id, text, session)
            if previous is not None:
                return previous
            self._append(f"paraphrase/{request_id}", "paraphrase", [
                ("user", "paraphrase", text, {}, {}),
                ("assistant", "paraphrase", result, {}, {}),
            ], session)
            return result

        return self.transaction(write)


def record_result(history, response, operation_id, case_id, events):
    response["conversation_id"] = str(history.conversation_id)
    if not history.record(operation_id, case_id, events):
        response["message"] += (
            " The Diary operation was saved, but conversation history could not be confirmed."
            " Do not resubmit the Diary operation to recover history."
        )
    return response


def conversation_error(error, history):
    """Preserve the error body and expose the resolved ID to browser clients."""
    if history is not None:
        error.headers = {
            **(error.headers or {}),
            "X-Conversation-ID": str(history.conversation_id),
            "Access-Control-Expose-Headers": "X-Conversation-ID",
        }
    return error
