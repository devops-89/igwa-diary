"""Contract and access checks for the paginated Case List API."""

import datetime
import time

from bson import ObjectId
from fastapi.testclient import TestClient

from diary_test_support import IsolatedDiaryTest, USER_A, USER_B, token
from igwa_diary import api


ROOT = "/python/api"
CASES = ROOT + "/cases"
CASE_FIELDS = {
    "id", "conversation_id", "status", "title", "firNumber", "firDate", "firDocument", "policeStation", "district",
    "firRegisteredBy", "accusedPersons", "legalSections", "incidentDate", "incidentLocation",
    "assignedToId", "assignedAt", "assignedById", "casePreview", "summary", "casePdfUrl",
    "deletedAt", "createdAt", "updatedAt", "case_pdf_url", "case_pdf_status",
}


class CaseListTests(IsolatedDiaryTest):
    def test_case_conversation_is_the_callers_latest_active_thread(self):
        case = self.db.cases.insert_one({"createdById": USER_A}).inserted_id
        other_case = self.db.cases.insert_one({"createdById": USER_A}).inserted_id
        at = datetime.datetime(2026, 12, 4)
        scope = {"case_id": str(case), "user_id": USER_A, "is_deleted": False}
        selected = ObjectId()
        later = at + datetime.timedelta(days=1)
        self.db.conversations.insert_many([
            {**scope, "_id": ObjectId("000000000000000000000001"), "last_message_at": at},
            {**scope, "_id": selected, "conversation_id": str(selected), "last_message_at": at},
            {**scope, "user_id": USER_B, "last_message_at": later},
            {**scope, "is_deleted": True, "last_message_at": later},
            {**scope, "conversation_id": str(ObjectId()), "last_message_at": later},
        ])
        with self.client() as client:
            response = client.get(CASES)
            self.assertEqual(response.status_code, 200, response.text)
            items = {item["id"]: item for item in response.json()["data"]}
            self.assertEqual(items[str(case)]["conversation_id"], str(selected))
            self.assertIsNone(items[str(other_case)]["conversation_id"])

    def test_bearer_cookie_priority_and_invalid_tokens(self):
        mine = self.db.cases.insert_one({"createdById": USER_A}).inserted_id
        theirs = self.db.cases.insert_one({"createdById": ObjectId(USER_B)}).inserted_id
        with TestClient(api.app) as client:
            for headers, status, case_id in (
                ({}, 401, None),
                ({"Authorization": "Bearer invalid"}, 401, None),
                ({"Authorization": f"Bearer {token(exp=int(time.time()) - 10)}"}, 401, None),
                ({"Cookie": "accessToken=invalid"}, 401, None),
                ({"Cookie": f"accessToken={token(USER_A)}"}, 200, mine),
                ({"Authorization": f"Bearer {token(USER_A)}"}, 200, mine),
                ({"Cookie": f"accessToken={token(USER_A)}",
                  "Authorization": f"Bearer {token(USER_B)}"}, 200, theirs),
            ):
                with self.subTest(status=status, case_id=case_id):
                    response = client.get(CASES, headers=headers)
                    self.assertEqual(response.status_code, status, response.text)
                    if status == 200:
                        self.assertEqual([item["id"] for item in response.json()["data"]], [str(case_id)])

    def test_case_filtering_pagination_and_stable_sort(self):
        now = datetime.datetime(2026, 12, 1, 8)
        mine = self.db.cases.insert_one({"createdById": USER_A, "createdAt": now}).inserted_id
        assigned = self.db.cases.insert_one({"assignedToId": ObjectId(USER_A), "createdAt": now}).inserted_id
        older = self.db.cases.insert_one({"createdById": ObjectId(USER_A),
                                         "createdAt": now - datetime.timedelta(days=1)}).inserted_id
        self.db.cases.insert_many([
            {"createdById": USER_B, "assignedToId": USER_A, "createdAt": now},
            {"createdById": USER_A, "deletedAt": now, "createdAt": now},
        ])
        with self.client() as client:
            first = client.get(CASES, params={"page": 1, "limit": 2}).json()
            second = client.get(CASES, params={"page": 2, "limit": 2}).json()
            self.assertEqual(first["meta"], {
                "total": 3, "page": 1, "limit": 2, "totalPages": 2,
                "has_next": True, "has_previous": False,
            })
            self.assertEqual(second["meta"], {
                **first["meta"], "page": 2, "has_next": False, "has_previous": True,
            })
            self.assertEqual([item["id"] for item in first["data"] + second["data"]],
                             [str(assigned), str(mine), str(older)])
            out_of_range = client.get(CASES, params={"page": 3, "limit": 2})
            self.assertEqual(out_of_range.status_code, 200)
            self.assertEqual(out_of_range.json()["data"], [])
            self.assertEqual(out_of_range.json()["meta"], {**second["meta"], "page": 3})
            for params in ({"page": 0}, {"page": -1}, {"page": "1.5"}, {"page": "abc"},
                           {"limit": 0}, {"limit": 101}, {"limit": -1}, {"limit": "2.5"}):
                self.assertEqual(client.get(CASES, params=params).status_code, 422)
        with self.client(USER_B) as client:
            result = client.get(CASES).json()
            self.assertEqual(len(result["data"]), 1)
            self.assertEqual(result["meta"]["total"], 1)
        with self.client("333333333333333333333333") as client:
            self.assertEqual(client.get(CASES).json(), {
                "success": True, "statusCode": 200, "data": [],
                "meta": {
                    "total": 0, "page": 1, "limit": 10, "totalPages": 0,
                    "has_next": False, "has_previous": False,
                },
            })
            empty_second = client.get(CASES, params={"page": 2}).json()
            self.assertEqual(empty_second["data"], [])
            self.assertFalse(empty_second["meta"]["has_previous"])
        self.upload.assert_not_called()

    def test_default_page_caps_results_at_ten(self):
        inserted = self.db.cases.insert_many([{"createdById": USER_A} for _ in range(21)])
        newest_first = [str(case_id) for case_id in reversed(inserted.inserted_ids)]
        with self.client() as client:
            first = client.get(CASES).json()
            second = client.get(CASES, params={"page": 2}).json()
            last = client.get(CASES, params={"page": 3, "limit": 10}).json()
            self.assertEqual(first["meta"], {
                "total": 21, "page": 1, "limit": 10, "totalPages": 3,
                "has_next": True, "has_previous": False,
            })
            self.assertEqual(second["meta"], {**first["meta"], "page": 2, "has_previous": True})
            self.assertEqual(last["meta"], {**second["meta"], "page": 3, "has_next": False})
            self.assertEqual([case["id"] for case in first["data"]], newest_first[:10])
            self.assertEqual([case["id"] for case in second["data"]], newest_first[10:20])
            self.assertEqual([case["id"] for case in last["data"]], newest_first[20:])
            largest = client.get(CASES, params={"limit": 100}).json()
            self.assertEqual(len(largest["data"]), 21)
            self.assertFalse(largest["meta"]["has_next"])

    def test_summary_and_flutter_field_contract(self):
        summary = "  स्थल निरीक्षण — CCTV saved.\nपुनः जांच।  "
        with self.client() as client:
            created = client.post(ROOT + "/process-fir-payload", json={
                "firNumber": "FIR/0286/2026", "policeStation": "कसबा", "district": "पूर्णियाँ",
                "fIRDate": "01/12/26", "complaintName": "परीक्षण", "summary": summary,
            })
            self.assertEqual(created.status_code, 200, created.text)
            saved = created.json()
            case_id = saved["case_id"]
            current = next(item for item in client.get(CASES).json()["data"] if item["id"] == case_id)
            self.assertEqual(current["casePdfUrl"], saved["pdf_download_url"])
            self.assertEqual(current["case_pdf_url"], saved["case_pdf_url"])
            self.assertEqual(current["case_pdf_status"], "current")
            self.db.case_diaries.insert_one({
                "caseId": case_id, "diaryNo": 2, "summary": "Later diary",
            })
            legacy = self.db.cases.insert_one({
                "createdById": USER_A, "title": {"hi": "", "org": "Original title", "en": "English"},
                "fIRDate": "31/10/25", "legalSection": "BNS 303", "incidentDate": "31/02/25",
                "assignedTo": ObjectId(USER_A), "accusedPersons": {"en": ["Alice", 1, "Bob"]},
                "casePreview": {"en": "Existing preview"}, "assignedAt": "2025-10-31T12:30:00+05:30",
                "rawFirMetadata": {"irrelevant": True},
            }).inserted_id
            self.db.case_diaries.insert_one({"case": legacy, "diaryNo": "01", "summary": ""})
            before = self.upload.call_count
            response = client.get(CASES)
            self.assertEqual(response.status_code, 200, response.text)
            items = {item["id"]: item for item in response.json()["data"]}
            self.assertEqual(set(items[case_id]), CASE_FIELDS)
            self.assertEqual(set(items[str(legacy)]), CASE_FIELDS)
            self.assertEqual(items[case_id]["conversation_id"], saved["conversation_id"])
            self.assertIsNone(items[str(legacy)]["conversation_id"])
            self.assertEqual(items[case_id]["summary"], summary)
            self.assertIsNone(items[case_id]["casePdfUrl"])
            self.assertIsNone(items[case_id]["case_pdf_url"])
            self.assertEqual(items[case_id]["case_pdf_status"], "outdated")
            self.assertEqual(items[case_id]["policeStation"], "कसबा")
            old = items[str(legacy)]
            self.assertEqual(old["summary"], "")
            self.assertEqual(old["title"], "Original title")
            self.assertEqual(old["firDate"], "2025-10-31T00:00:00Z")
            self.assertEqual(old["assignedAt"], "2025-10-31T07:00:00Z")
            self.assertEqual(old["legalSections"], ["BNS 303"])
            self.assertEqual(old["accusedPersons"], ["Alice", "Bob"])
            self.assertEqual(old["assignedToId"], USER_A)
            self.assertEqual(old["casePreview"], "Existing preview")
            self.assertIsNone(old["incidentDate"])
            self.assertIsNone(old["firDocument"])
            self.assertIsNone(old["casePdfUrl"])
            self.assertEqual(self.upload.call_count, before)
            spec = client.get("/openapi.json").json()
            operation = spec["paths"][CASES]["get"]
            self.assertNotIn("requestBody", operation)
            self.assertEqual(len(operation["security"]), 2)
            parameters = {parameter["name"]: parameter for parameter in operation["parameters"]}
            self.assertEqual(set(parameters), {"page", "limit"})
            for name, default in (("page", 1), ("limit", 10)):
                self.assertEqual(parameters[name]["in"], "query")
                self.assertEqual(parameters[name]["schema"]["default"], default)
                self.assertEqual(parameters[name]["schema"]["minimum"], 1)
            self.assertEqual(parameters["limit"]["schema"]["maximum"], 100)
            examples = operation["responses"]["200"]["content"]["application/json"]["examples"]
            self.assertEqual(set(examples), {"success", "empty"})
            self.assertEqual(set(spec["components"]["schemas"]["CaseListItem"]["required"]), CASE_FIELDS)
