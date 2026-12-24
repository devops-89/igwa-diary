"""Isolated tests for Diary writes on the Chatbot timeline."""

import importlib.util
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from bson import ObjectId
from fastapi.testclient import TestClient
from pymongo.errors import AutoReconnect

from diary_test_support import IsolatedDiaryTest, USER_A, USER_B, token
from igwa_diary import api
from igwa_diary.history import DiaryHistory
from test_evidence import image_bytes


ROOT = "/python/api"


class ConversationHistoryTests(IsolatedDiaryTest):
    def setUp(self):
        super().setUp()
        self.db.messages.create_index(
            [("conversation_id", 1), ("sequence_number", 1)], unique=True,
        )
        self.db.messages.create_index(
            [("conversation_id", 1), ("role", 1), ("request_id", 1)], unique=True,
        )
        self.payload = {
            "firNumber": "HISTORY/01", "policeStation": "Kasba", "district": "Purnia",
            "fIRDate": datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%d/%m/%y"),
            "complaintName": "Test complainant",
        }

    def conversation(self, *, user=USER_A, deleted=False, case_id=None):
        created = datetime(2025, 1, 1)
        return str(self.db.conversations.insert_one({
            "user_id": user, "is_deleted": deleted, "case_id": case_id, "document_id": None,
            "title": "Existing title", "summary": "Existing summary", "next_sequence": 1,
            "created_at": created, "updated_at": created, "last_message_at": created, "message_count": 0,
        }).inserted_id)

    def create(self, client, **fields):
        result = client.post(f"{ROOT}/process-fir-payload", json={**self.payload, **fields})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def messages(self, cid):
        return list(self.db.messages.find({"conversation_id": ObjectId(cid)}).sort("sequence_number", 1))

    def assert_stored_conversation_id(self, cid):
        doc = self.db.conversations.find_one({"_id": ObjectId(cid)})
        self.assertIsNotNone(doc)
        self.assertIsInstance(doc["_id"], ObjectId)
        self.assertIsInstance(doc["conversation_id"], str)
        self.assertEqual(doc["conversation_id"], str(doc["_id"]))
        self.assertEqual(doc["conversation_id"], cid)

    def test_missing_and_null_start_owned_conversations(self):
        with self.client() as client:
            ids = []
            for fields in ({}, {"conversation_id": None}):
                case = self.create(client, **fields)
                ids.append(case["conversation_id"])
                self.assertEqual(self.db.conversations.find_one({"_id": ObjectId(ids[-1])})["case_id"], case["case_id"])
                self.assertEqual(len(self.messages(ids[-1])), 4 if not fields else 2)
                result = client.post(f"{ROOT}/case/{case['case_id']}/progress",
                                     json={"progress": "Test progress", **fields})
                self.assertEqual(result.status_code, 200, result.text)
                ids.append(result.json()["conversation_id"])
                self.assertEqual(len(self.messages(ids[-1])), 2)
            alias = client.post(f"{ROOT}/diary/{case['diary_id']}/progress", json={
                "progress": "Progress through the diary", "conversation_id": ids[-1],
            })
            self.assertEqual(alias.status_code, 200, alias.text)
            self.assertEqual(alias.json()["conversation_id"], ids[-1])
            alias = client.post(f"{ROOT}/diary/{case['diary_id']}/progress", json={
                "progress": "Start a conversation through the diary",
            })
            self.assertEqual(alias.status_code, 200, alias.text)
            ids.append(alias.json()["conversation_id"])
            result = client.post(f"{ROOT}/diary/{case['diary_id']}/lock")
            self.assertEqual(result.status_code, 200, result.text)
            ids.append(result.json()["conversation_id"])
            self.assertEqual([row["type"] for row in self.messages(ids[-1])], ["text", "diary_locked"])
            self.assertEqual(client.post(f"{ROOT}/diary/{case['diary_id']}/lock").status_code, 400)
        self.assertEqual(len(set(ids)), 6)
        for cid in ids:
            self.assert_stored_conversation_id(cid)
        self.assertEqual(self.db.conversations.count_documents({"user_id": USER_A}), 6)
        self.assertEqual(self.db.cases.count_documents({}), 1)

    def test_evidence_without_id_creates_and_replays_conversation(self):
        with self.client() as client:
            case = self.create(client)
            case_id = case["case_id"]
            path = f"{ROOT}/{case_id}/evidence/upload"
            file = {"files": ("scene.png", image_bytes(), "image/png")}
            invalid = client.post(path, files=file, data={"evidence_category": "PDF_REPORT"})
            self.assertEqual(invalid.status_code, 422, invalid.text)
            self.assertEqual(self.db.conversations.count_documents({}), 1)
            for _ in range(2):
                result = client.post(path, files=file, data={"evidence_category": "PHOTOGRAPH"})
                self.assertEqual(result.status_code, 200, result.text)
                cid = result.json()["conversation_id"]
                self.assert_stored_conversation_id(cid)
                self.assertNotEqual(cid, case["conversation_id"])
                self.assertEqual([row["type"] for row in self.messages(cid)], ["evidence_upload", "evidence_added"])
        self.assertEqual(self.db.conversations.count_documents({"user_id": USER_A}), 2)
        self.assertEqual(self.db.evidences.count_documents({}), 1)

    def test_inconsistent_stored_ids_are_rejected_after_ownership_check(self):
        owned = self.conversation()
        other = self.conversation(user=USER_B)
        for cid, stored_id, status in ((owned, str(ObjectId()), 409), (owned, ObjectId(owned), 409),
                                       (other, str(ObjectId()), 404)):
            with self.subTest(cid=cid, stored_id=stored_id):
                key = {"_id": ObjectId(cid)}
                self.db.conversations.update_one(key, {"$set": {"conversation_id": stored_id}})
                with self.client() as client:
                    result = client.post(f"{ROOT}/process-fir-payload", json={**self.payload, "conversation_id": cid})
                self.assertEqual(result.status_code, status, result.text)
                self.assertEqual(self.db.conversations.find_one(key)["conversation_id"], stored_id)
        self.assertEqual(self.db.conversations.count_documents({}), 2)
        self.assertEqual(self.db.cases.count_documents({}), 0)
        self.assertEqual(self.db.messages.count_documents({}), 0)

    def test_uncommitted_fir_and_recoverable_progress_error(self):
        with self.client() as client:
            with patch.object(DiaryHistory, "transaction", side_effect=AutoReconnect("offline")):
                result = client.post(f"{ROOT}/process-fir-payload", json=self.payload)
            self.assertEqual(result.status_code, 503, result.text)
            self.assertNotIn("X-Conversation-ID", result.headers)
            self.assertEqual(self.db.cases.count_documents({}), 0)
            self.assertEqual(self.db.conversations.count_documents({}), 0)
            case = self.create(client)
            path = f"{ROOT}/case/{case['case_id']}/progress"
            invalid = client.post(path, json={"progress": "    "})
            self.assertEqual(invalid.status_code, 422)
            self.assertEqual(self.db.conversations.count_documents({}), 1)
            with patch.object(api, "add_progress_entry_to_mongodb", side_effect=ValueError("Temporary write failure")):
                result = client.post(path, json={"progress": "First update"})
            self.assertEqual(result.status_code, 400, result.text)
            cid = result.headers["X-Conversation-ID"]
            self.assertEqual(self.messages(cid), [])
            recovered = client.post(path, json={"progress": "First update", "conversation_id": cid})
            self.assertEqual(recovered.status_code, 200, recovered.text)
            self.assertEqual(recovered.json()["conversation_id"], cid)
            self.assertEqual(len(self.messages(cid)), 2)

    def test_bad_conversation_ids_and_auth_cannot_create_case(self):
        missing = str(ObjectId())
        other = self.conversation(user=USER_B)
        deleted = self.conversation(deleted=True)
        owned = self.conversation()
        path = f"{ROOT}/process-fir-payload"
        with self.client() as client:
            for cid in ("", "malformed", 123, {"$ne": None}, missing, other, deleted):
                with self.subTest(cid=cid):
                    result = client.post(path, json={**self.payload, "conversation_id": cid})
                    self.assertEqual(result.status_code, 404, result.text)
            result = client.post(path, headers={"Authorization": "Bearer invalid"},
                                 json={**self.payload, "conversation_id": owned})
            self.assertEqual(result.status_code, 401)
        with TestClient(api.app, cookies={"accessToken": token()}) as client:
            result = client.post(path, json={**self.payload, "conversation_id": owned})
            self.assertEqual(result.status_code, 403)
        self.assertEqual(self.db.cases.count_documents({}), 0)
        self.assertEqual(self.db.messages.count_documents({}), 0)
        self.assertEqual(self.db.conversations.count_documents({}), 3)

    def test_linked_fir_progress_evidence_and_lock_share_one_timeline(self):
        cid = self.conversation()
        original = "  घटनास्थल का निरीक्षण किया गया।  "
        with self.client() as client:
            case = self.create(client, conversation_id=cid)
            case_id, diary_id = case["case_id"], case["diary_id"]
            self.assertEqual(case["conversation_id"], cid)
            self.assertTrue(case["db_saved"])
            progress = client.post(f"{ROOT}/case/{case_id}/progress",
                                   json={"progress": original, "conversation_id": cid})
            self.assertEqual(progress.status_code, 200, progress.text)
            progress = progress.json()
            files = [("files", (name, image_bytes(), "image/png"))
                     for name in ("scene.png", "detail.png")]
            path = f"{ROOT}/{case_id}/evidence/upload"
            form = {"conversation_id": cid, "evidence_category": ["PHOTOGRAPH", "PHOTOGRAPH"]}
            evidence = client.post(path, files=files, data=form)
            self.assertEqual(evidence.status_code, 200, evidence.text)
            evidence = evidence.json()
            self.assertEqual(evidence["count"], 2)
            replay = client.post(path, files=files, data=form)
            self.assertEqual(replay.status_code, 200, replay.text)
            self.assertEqual(self.db.evidences.count_documents({}), 2)
            lock_path = f"{ROOT}/diary/{diary_id}/lock"
            lock = client.post(lock_path, json={"conversation_id": cid})
            self.assertEqual(lock.status_code, 200, lock.text)
            self.assertTrue(lock.json()["is_locked"])
            self.assertEqual(client.post(lock_path, json={"conversation_id": cid}).status_code, 400)
            self.assertEqual(client.get(f"{ROOT}/download-pdf/{diary_id}").status_code, 200)
            self.assertEqual(client.get(f"{ROOT}/case/{case_id}/evidence").status_code, 200)
        expected = {"diary_id": diary_id, "diaryNo": "01", "isDiaryLocked": False}
        for response in (case, progress, evidence, replay.json()):
            self.assertEqual(response["diary_details"], expected)
        self.assertEqual(lock.json()["diary_details"], {**expected, "isDiaryLocked": True})
        for response in (progress, evidence, lock.json()):
            self.assertEqual(response["conversation_id"], cid)
            self.assertEqual(response["pdf_status"], "current")
        rows = self.messages(cid)
        self.assertEqual([row["type"] for row in rows], [
            "text", "case_created", "diary_request", "diary_generated", "progress_request",
            "progress_added", "evidence_upload", "evidence_added", "text", "diary_locked",
        ])
        self.assertEqual([row["sequence_number"] for row in rows], list(range(1, 11)))
        self.assertEqual(rows[4]["content"], original)
        self.assertEqual(rows[5]["references"]["entry_id"], progress["entry_id"])
        self.assertEqual([item["evidence_id"] for item in rows[7]["data"]["evidence"]],
                         [item["evidenceId"] for item in evidence["evidence"]])
        self.assertEqual(rows[9]["references"]["diary_id"], diary_id)
        self.assertTrue(all(row["source"] == "case_diary" and row["user_id"] == USER_A for row in rows))
        conversation = self.db.conversations.find_one({"_id": ObjectId(cid)})
        self.assertEqual(conversation["case_id"], case_id)
        self.assertEqual(conversation["message_count"], 10)
        self.assertEqual(conversation["next_sequence"], 11)
        self.assertEqual(conversation["last_message_at"], rows[-1]["updated_at"])
        self.assertGreaterEqual(conversation["updated_at"], conversation["last_message_at"])
        self.assertEqual(conversation["title"], "Existing title")
        self.assertEqual(conversation["summary"], "Existing summary")
        self.validate_chatbot_schema(rows)

    def validate_chatbot_schema(self, rows):
        path = Path(__file__).resolve().parents[2] / "igwa-chatbot/backend/history_schema.py"
        if not path.is_file():
            return
        spec = importlib.util.spec_from_file_location("chatbot_history_schema", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for row in rows:
            message = {**row, "message_id": str(row["_id"]), "conversation_id": str(row["conversation_id"])}
            parsed = module.MessageOut.model_validate(message)
            self.assertEqual(parsed.type, row["type"])
            self.assertEqual(parsed.references, row["references"])

    def test_case_conflicts_and_independent_resource_authorization(self):
        cid = self.conversation()
        with self.client() as client, self.client(USER_B) as other:
            case = self.create(client, conversation_id=cid)
            path = f"{ROOT}/process-fir-payload"
            result = client.post(path, json={**self.payload, "firNumber": "DIFFERENT", "conversation_id": cid})
            self.assertEqual(result.status_code, 409)
            self.assertEqual(self.db.cases.count_documents({}), 1)
            other_case = self.create(other)
            request = {"conversation_id": cid, "progress": "Unauthorised"}
            progress = client.post(f"{ROOT}/case/{other_case['case_id']}/progress", json=request)
            self.assertEqual(progress.status_code, 404)
            # An owned case is still incompatible when another case is linked.
            unrelated = self.create(client, firNumber="OTHER-OWNED")
            result = client.post(f"{ROOT}/case/{unrelated['case_id']}/progress", json=request)
            self.assertEqual(result.status_code, 409)
            evidence = client.post(f"{ROOT}/{case['case_id']}/evidence/upload",
                                   files={"files": ("scene.png", image_bytes(), "image/png")},
                                   data={"conversation_id": "", "evidence_category": "PHOTOGRAPH"})
            self.assertEqual(evidence.status_code, 404)
            self.assertEqual(len(self.messages(cid)), 4)
        self.assertEqual(self.db.evidences.count_documents({}), 0)

    def test_history_retry_never_repeats_committed_progress(self):
        with self.client() as client:
            case = self.create(client)
            cid = self.conversation()
            path = f"{ROOT}/case/{case['case_id']}/progress"
            transaction = DiaryHistory.transaction
            def fail_once(callback):
                if retry.call_count == 1:
                    raise AutoReconnect("offline")
                return transaction(callback)

            with patch.object(DiaryHistory, "transaction", side_effect=fail_once) as retry:
                with patch.object(api, "add_progress_entry_to_mongodb",
                                  wraps=api.add_progress_entry_to_mongodb) as write_progress:
                    response = client.post(path, json={"progress": "First update", "conversation_id": cid})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(write_progress.call_count, 1)
                self.assertEqual(retry.call_count, 2)
            self.assertEqual(len(self.messages(cid)), 2)
            with patch.object(DiaryHistory, "transaction", side_effect=AutoReconnect("offline")):
                response = client.post(path, json={"progress": "Second update", "conversation_id": cid})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn("operation was saved", response.json()["message"])
            self.assertIsNotNone(self.db.case_diary_entries.find_one({"_id": ObjectId(response.json()["entry_id"])}))
            self.assertEqual(len(self.messages(cid)), 2)

    def test_concurrent_turns_use_existing_sequence_and_completed_count(self):
        case_id = str(self.db.cases.insert_one({"createdById": USER_A}).inserted_id)
        cid = self.conversation(case_id=case_id)
        self.db.conversations.update_one({"_id": ObjectId(cid)}, {"$set": {"next_sequence": 3, "message_count": 1}})
        self.db.messages.insert_many([
            {"conversation_id": ObjectId(cid), "user_id": USER_A, "role": role,
             "sequence_number": index, "status": status, "request_id": "chat-test", "source": "chatbot"}
            for index, (role, status) in enumerate([("user", "completed"), ("assistant", "failed")], 1)
        ])
        history = DiaryHistory.resolve(USER_A, cid)
        refs = {"case_id": case_id}

        def record(index):
            return history.record(f"test/{index}", case_id, [
                ("user", "progress_request", "Test input", refs, {}),
                ("assistant", "progress_added", "Test result", refs, {}),
            ])

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertTrue(all(pool.map(record, range(8))))
        rows = self.messages(cid)
        self.assertEqual([row["sequence_number"] for row in rows], list(range(1, 19)))
        self.assertEqual([row["source"] for row in rows[:2]], ["chatbot", "chatbot"])
        for start in range(2, len(rows), 2):
            user, assistant = rows[start:start + 2]
            self.assertEqual((user["role"], assistant["role"]), ("user", "assistant"))
            self.assertEqual(user["request_id"], assistant["request_id"])
        self.assertEqual(self.db.conversations.find_one({"_id": ObjectId(cid)})["message_count"], 17)

