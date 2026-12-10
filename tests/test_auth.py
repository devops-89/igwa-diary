import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import jwt
from bson import ObjectId
from fastapi.testclient import TestClient

from diary_test_support import IsolatedDiaryTest, ORIGIN, SECRET, USER_A, USER_B, token
from igwa_diary import api
from igwa_diary.database import MongoConfigurationError


ROOT = "/python/api"
FIR = {
    "firNumber": "TEST-17/24", "policeStation": "Town", "district": "Patna",
    "fIRDate": "2024-10-05", "complaintName": "Test complainant",
}


class TestCaseDiaryAuth(IsolatedDiaryTest):
    def create(self, client):
        response = client.post(ROOT + "/process-fir-payload", json={**FIR, "user_id": USER_B})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["db_saved"])
        return response.json()

    def test_cookie_claims_and_aliases(self):
        for value in (None, "malformed", token(key="another-isolated-test-key" * 2),
                      token(exp=int(time.time()) - 1), token(tokenType="refresh"),
                      token(sub=None), token(sub="non-Mongo-id"), token(iss="other"),
                      token(aud="other"), token(exp=str(int(time.time()) + 600))):
            with self.subTest(has_cookie=value is not None):
                cookies = {"accessToken": value} if value is not None else {}
                with TestClient(api.app, cookies=cookies) as client:
                    for prefix in (ROOT, "/api/python", "/api"):
                        self.assertEqual(client.post(prefix + "/process-fir-payload", content="{").status_code, 401)
        self.assertEqual(self.db.cases.count_documents({}), 0)
        self.upload.assert_not_called()

    def test_bearer_and_cookie_priority(self):
        valid_a, valid_b = token(USER_A), token(USER_B)
        expired = token(exp=int(time.time()) - 1)
        refresh = token(key="isolated-refresh-signing-key" * 2, tokenType="refresh")
        with self.client(USER_A) as a, self.client(USER_B) as b:
            cases = {USER_A: self.create(a)["case_id"], USER_B: self.create(b)["case_id"]}

        with TestClient(api.app) as client:
            for cookie, bearer, expected_user in (
                (valid_a, None, USER_A),
                (None, valid_a, USER_A),
                (valid_a, valid_b, USER_B),
                ("", valid_a, USER_A),
                ("invalid", valid_a, USER_A),
                (expired, valid_a, USER_A),
                (valid_a, "invalid", None),
                (valid_a, expired, None),
                (valid_a, refresh, None),
                (None, "invalid", None),
                (None, expired, None),
                (None, None, None),
                (None, refresh, None),
            ):
                headers = {}
                if cookie is not None:
                    headers["Cookie"] = f"accessToken={cookie}"
                if bearer is not None:
                    headers["Authorization"] = f"bEaReR {bearer}"
                for user, case_id in cases.items():
                    status = 401 if expected_user is None else 200 if expected_user == user else 404
                    self.assertEqual(client.get(f"{ROOT}/case/{case_id}/diaries",
                                                headers=headers).status_code, status)
            path = f"{ROOT}/case/{cases[USER_A]}/progress"
            flutter = {
                "Cookie": f"accessToken={valid_b}; csrf-token=test-flutter-csrf",
                "Authorization": f"Bearer {valid_b}",
                "X-CSRF-TOKEN": "test-flutter-csrf",
            }
            payload = {"progress": "Flutter write"}
            response = client.post(f"{ROOT}/case/{cases[USER_B]}/progress",
                                   headers=flutter, json=payload)
            self.assertEqual(response.status_code, 200)
            entry = self.db.case_diary_entries.find_one({"_id": ObjectId(response.json()["entry_id"])})
            self.assertEqual(entry["createdById"], USER_B)
            flutter["Cookie"] = f"accessToken={valid_a}; csrf-token=test-flutter-csrf"
            self.assertEqual(client.post(path, headers=flutter, json=payload).status_code, 404)
            self.assertEqual(client.post(path, headers={"Cookie": f"accessToken={valid_a}",
                                                       "X-CSRF-TOKEN": "test-flutter-csrf"},
                                         json=payload).status_code, 403)
            response = client.post(path, headers={"Authorization": f"Bearer {valid_a}"},
                                   json={"progress": "Bearer-only write"})
            self.assertEqual(response.status_code, 200)
            entry = self.db.case_diary_entries.find_one({"_id": ObjectId(response.json()["entry_id"])})
            self.assertEqual(entry["createdById"], USER_A)

    def test_legacy_chat_history_routes_are_removed(self):
        route = "/case/{case_id}/chat-history"
        self.assertNotIn(ROOT + route, api.app.openapi()["paths"])
        case_id = self.db.cases.insert_one({"createdById": USER_A}).inserted_id
        with self.client() as client:
            for prefix in (ROOT, "/api/python", "/api"):
                path = prefix + route.format(case_id=case_id)
                self.assertEqual(client.get(path).status_code, 404)
                self.assertEqual(client.post(path, json={"role": "user", "content": "Legacy"}).status_code, 404)
        self.assertEqual(self.db.chat_histories.count_documents({}), 0)

    def test_rejects_ambiguous_or_malformed_credentials(self):
        valid = token()
        bearer = ("Authorization", f"Bearer {valid}")
        cookie = ("Cookie", f"accessToken={valid}")
        with TestClient(api.app) as client:
            for headers in (
                [bearer, bearer],
                [cookie, bearer, bearer],
                [cookie, cookie, bearer],
                [("Cookie", f"accessToken={valid}; accessToken={valid}"), bearer],
                [("Authorization", f"Bearer {valid}, Bearer {valid}")],
                [("Authorization", f"Bearer {valid} extra")],
                [("Authorization", "Bearer")],
                [("Authorization", f"Basic {valid}")],
                [cookie, ("Authorization", "Bearer")],
            ):
                response = client.post(ROOT + "/process-fir-payload", headers=headers, json={})
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.json(), {"detail": "Invalid or missing access token."})

    def test_safe_auth_diagnostics(self):
        cases = (
            (None, "missing_access_cookie"),
            ("malformed", "malformed_or_invalid_claims"),
            (token(key="another-isolated-test-key" * 2), "invalid_signature"),
            (token(key=SECRET * 2, algorithm="HS384"), "invalid_signing_algorithm"),
            (token(exp=int(time.time()) - 1), "expired_access_token"),
            (token(sub=None), "missing_required_claim"),
            (token(sub="invalid"), "invalid_user_id"),
            (token(tokenType="refresh"), "token_type_mismatch"),
            (token(iss="other"), "invalid_issuer"),
            (token(aud="other"), "invalid_audience"),
        )
        with TestClient(api.app) as client:
            for value, event in cases:
                with self.subTest(event=event), self.assertLogs("igwa_diary.auth", "INFO") as logs:
                    headers = {"Cookie": f"accessToken={value}"} if value is not None else {}
                    response = client.post(ROOT + "/process-fir-payload", headers=headers, json={})
                    self.assertEqual(response.status_code, 401)
                    self.assertEqual(response.json(), {"detail": "Invalid or missing access token."})
                    self.assertEqual(logs.records[0].auth_event, event)
                    self.assertNotIn(SECRET, logs.output[0])
                    if value and value != "malformed":
                        self.assertNotIn(value, logs.output[0])
            with self.assertLogs("igwa_diary.auth", "INFO") as logs:
                response = client.post(ROOT + "/process-fir-payload", json={}, headers={
                    "Cookie": f"accessToken={token()}; accessToken={token(USER_B)}",
                })
                self.assertEqual(response.status_code, 401)
                self.assertEqual(logs.records[0].auth_event, "duplicate_access_cookie")
            with (patch.dict(os.environ, {"DIARY_JWT_ACCESS_SECRET": ""}),
                  self.assertLogs("igwa_diary.auth", "INFO") as logs):
                response = client.post(ROOT + "/process-fir-payload", json={},
                                       headers={"Cookie": f"accessToken={token()}"})
                self.assertEqual(response.status_code, 503)
                self.assertEqual(logs.records[0].auth_event, "invalid_auth_configuration")

    def test_access_key_only_without_type_claim(self):
        settings = {
            "DIARY_JWT_USER_CLAIM": "id", "DIARY_JWT_TYPE_CLAIM": "",
            "DIARY_JWT_ACCESS_TYPE": "", "DIARY_JWT_ACCESS_KEY_ONLY": "true",
            "DIARY_JWT_ISSUER": "", "DIARY_JWT_AUDIENCE": "",
        }
        claims = {"id": USER_A, "exp": int(time.time()) + 300}
        with patch.dict(os.environ, settings), TestClient(api.app) as client:
            for value, event, status in (
                (jwt.encode(claims, SECRET, algorithm="HS256"), "authenticated", 422),
                (jwt.encode(claims, "isolated-refresh-signing-key" * 2, algorithm="HS256"),
                 "invalid_signature", 401),
            ):
                headers = {"Cookie": f"accessToken={value}", "X-CSRF-Protection": "1"}
                with self.assertLogs("igwa_diary.auth", "INFO") as logs:
                    self.assertEqual(client.post(ROOT + "/process-fir-payload", headers=headers,
                                                 json={}).status_code, status)
                    self.assertEqual(logs.records[0].auth_event, event)

    def test_node_csrf_validation(self):
        bearer = ("Authorization", f"Bearer {token()}")
        csrf_cookie = ("Cookie", "csrf-token=demo%2Ftoken%3D+")
        csrf_header = ("X-CsRf-ToKeN", "demo/token=+")
        path = ROOT + "/process-fir-payload"
        with TestClient(api.app) as client:
            for headers in ([bearer], [bearer, csrf_cookie, csrf_header]):
                self.assertEqual(client.post(path, headers=headers, json={}).status_code, 422)
            for headers, reason in (
                ([csrf_cookie], "missing_csrf_header"),
                ([csrf_cookie, ("X-CSRF-TOKEN", "different")], "csrf_token_mismatch"),
                ([csrf_cookie, ("X-CSRF-TOKEN", "")], "invalid_csrf_header"),
                ([csrf_cookie, ("X-CSRF-TOKEN", "first, second")], "invalid_csrf_header"),
                ([csrf_cookie, csrf_header, ("X-CSRF-TOKEN", "other")], "duplicate_csrf_header"),
                ([csrf_cookie, csrf_cookie, csrf_header], "duplicate_csrf_cookie"),
                ([("Cookie", "csrf-token=first; csrf-token=second"), csrf_header], "duplicate_csrf_cookie"),
                ([("Cookie", "csrf-token="), csrf_header], "invalid_csrf_cookie"),
                ([("Cookie", "csrf-token"), csrf_header], "invalid_csrf_cookie"),
                ([("Cookie", "csrf-token=%zz"), csrf_header], "invalid_csrf_cookie"),
                ([("Cookie", "csrf-token=%FF"), csrf_header], "invalid_csrf_cookie"),
            ):
                with self.subTest(reason=reason), self.assertLogs("igwa_diary.auth", "WARNING") as logs:
                    response = client.post(path, headers=[bearer, *headers], json={})
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(response.json(), {"detail": "Request failed CSRF validation."})
                    self.assertEqual(logs.records[0].csrf_reason, reason)
                    self.assertNotIn("demo/token=+", logs.output[0])
            invalid = client.post(path, headers=[
                ("Authorization", "Bearer invalid"), csrf_cookie, csrf_header,
            ], json={})
            self.assertEqual(invalid.status_code, 401)

            request = client.post(path, headers=[bearer, csrf_cookie, csrf_header], json=FIR)
            self.assertEqual(request.status_code, 200)
            case_id = request.json()["case_id"]
            read = client.get(f"{ROOT}/case/{case_id}/diaries", headers=[bearer, csrf_cookie])
            self.assertEqual(read.status_code, 200)

    def test_csrf_and_credentialed_cors(self):
        middleware = api.app.user_middleware[0]
        with (patch.object(api.app.state, "diary_origins", [ORIGIN]),
              patch.dict(middleware.kwargs, {"allow_origins": [ORIGIN]}),
              patch.object(api.app, "middleware_stack", None),
              TestClient(api.app, cookies={"accessToken": token()}) as client):
            path = ROOT + "/process-fir-payload"
            with self.assertLogs("igwa_diary.auth", "INFO") as logs:
                self.assertEqual(client.post(path, json=FIR).status_code, 403)
                self.assertEqual(logs.records[0].auth_event, "csrf_validation_failed")
            self.assertEqual(client.post(path, json=FIR, headers={
                "Origin": "https://evil.test", "X-CSRF-Protection": "1",
            }).status_code, 403)
            for origin, status in ((ORIGIN, 200), ("https://evil.test", 400)):
                response = client.options(path, headers={
                    "Origin": origin, "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "authorization, content-type, x-csrf-token",
                })
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.headers.get("Access-Control-Allow-Origin"),
                                 origin if status == 200 else None)
                if status == 200:
                    self.assertIn("authorization", response.headers["Access-Control-Allow-Headers"].lower())
                    self.assertIn("x-csrf-token", response.headers["Access-Control-Allow-Headers"].lower())
            cookie = {"Cookie": f"accessToken={token()}; csrf-token=test-csrf"}
            self.assertEqual(client.post(path, json=FIR, headers={
                **cookie, "Origin": ORIGIN,
            }).status_code, 403)
            self.assertEqual(client.post(path, json=FIR, headers={
                **cookie, "Origin": "https://evil.test", "X-CSRF-TOKEN": "test-csrf",
            }).status_code, 403)
            self.assertEqual(client.post(path, json=FIR, headers={
                **cookie, "Origin": ORIGIN, "X-CSRF-TOKEN": "test-csrf",
            }).status_code, 200)
            allowed = client.post(path, json=FIR, headers={"Origin": ORIGIN})
            self.assertEqual(allowed.status_code, 200)
            self.assertEqual(allowed.headers["Access-Control-Allow-Credentials"], "true")
            self.assertEqual(allowed.headers["Cache-Control"], "private, no-store")

    def test_concurrent_creation_and_repeated_firs(self):
        with self.client(USER_A) as a, self.client(USER_B) as b, ThreadPoolExecutor(2) as pool:
            first, second = list(pool.map(self.create, (a, b)))
            self.assertNotEqual(first["case_id"], second["case_id"])
            for client, own, other, user in ((a, first, second, USER_A), (b, second, first, USER_B)):
                case_id, diary_id = own["case_id"], own["diary_id"]
                repeat = client.post(ROOT + "/process-fir-payload", json=FIR).json()
                self.assertTrue(repeat["diary_reused"])
                self.assertEqual(repeat["case_id"], case_id)
                self.assertEqual(repeat["diary_id"], diary_id)
                self.assertEqual(self.db.cases.find_one({"_id": ObjectId(case_id)})["assignedToId"], user)
                self.assertEqual(self.db.case_diaries.find_one({"_id": ObjectId(diary_id)})["createdById"], user)
                listed = client.get(f"{ROOT}/case/{case_id}/diaries")
                self.assertEqual([d["diary_id"] for d in listed.json()["diaries"]], [diary_id])
                self.assertEqual(client.get(f"{ROOT}/case/{other['case_id']}/diaries").status_code, 404)
            def add_progress(client_and_case):
                client, record = client_and_case
                response = client.post(f"{ROOT}/case/{record['case_id']}/progress",
                                       json={"progress": "Concurrent investigation note"})
                self.assertEqual(response.status_code, 200, response.text)
                return response.json()

            for result, user in zip(pool.map(add_progress, ((a, first), (b, second))), (USER_A, USER_B)):
                diary = self.db.case_diaries.find_one({"_id": ObjectId(result["diary_id"])})
                self.assertEqual(diary["createdById"], user)
        self.assertEqual(self.db.cases.count_documents({}), 2)

    def test_known_ids_and_nested_references(self):
        with self.client(USER_A) as a, self.client(USER_B) as b:
            own = self.create(a)
            other = self.create(b)
            case_id, diary_id = own["case_id"], own["diary_id"]
            progress = a.get(f"{ROOT}/diary/{diary_id}/progress").json()["progress"]
            entry_id = progress[-1]["entry_id"]
            uploaded = a.post(f"{ROOT}/{case_id}/evidence/upload", data={
                "user_id": USER_B,
                "evidence_category": "OTHER",
            }, files={"files": ("note.txt", b"private evidence", "text/plain")})
            self.assertEqual(uploaded.status_code, 200, uploaded.text)
            evidence = uploaded.json()["evidence"][0]
            evidence_id = evidence["evidenceId"]
            stored_evidence = self.db.evidences.find_one({"evidenceId": evidence_id})
            self.assertEqual(stored_evidence["uploadedById"], USER_A)
            self.assertEqual(a.get(f"{ROOT}/evidence/{evidence_id}/file").content, b"private evidence")
            self.assertEqual(a.get(f"{ROOT}/download-pdf/{diary_id}").content[:4], b"%PDF")
            calls = self.upload.call_count
            for method, path, kwargs in (
                ("GET", f"/diary/{diary_id}", {}),
                ("GET", f"/diary/{diary_id}/progress", {}),
                ("GET", f"/download-pdf/{diary_id}", {}),
                ("GET", f"/case/{case_id}/complete-diary", {}),
                ("GET", f"/case/{case_id}/complete-diary/pdf", {}),
                ("GET", f"/case/{case_id}/evidence", {}),
                ("GET", f"/evidence/{evidence_id}", {}),
                ("GET", f"/evidence/{evidence['_id']}", {}),
                ("GET", f"/evidence/{evidence_id}/file", {}),
                ("GET", "/evidence/by-url", {"params": {"url": stored_evidence["fileUrl"]}}),
                ("POST", f"/case/{case_id}/progress", {"json": {"progress": "Denied"}}),
                ("POST", f"/diary/{diary_id}/progress", {"json": {"progress": "Denied"}}),
                ("PUT", f"/progress/{entry_id}", {"json": {"updated_by": USER_A, "description": "Denied"}}),
                ("POST", f"/diary/{diary_id}/lock", {"json": {"locked_by": USER_A}}),
                ("POST", f"/diary/{diary_id}/sync-pdf", {}),
            ):
                with self.subTest(method=method, path=path):
                    self.assertEqual(b.request(method, ROOT + path, **kwargs).status_code, 404)
            response = b.post(f"{ROOT}/{case_id}/evidence/upload",
                              data={"evidence_category": "OTHER"},
                              files={"files": ("note.txt", b"denied", "text/plain")})
            self.assertEqual(response.status_code, 404)
            self.assertEqual(self.upload.call_count, calls)
            b_entry = b.post(f"{ROOT}/case/{other['case_id']}/progress", json={"progress": "B's progress"}).json()["entry_id"]
            res = b.put(f"{ROOT}/progress/{b_entry}", json={"evidence_ids": [evidence_id], "updated_by": USER_A})
            self.assertEqual(res.status_code, 200, res.text)
            self.assertEqual(res.json()["entry"]["evidenceIds"], [])
            self.assertEqual(res.json()["entry"]["updatedById"], USER_B)
            locked = a.post(f"{ROOT}/diary/{diary_id}/lock", json={"locked_by": USER_B})
            self.assertEqual(locked.status_code, 200, locked.text)
            self.assertEqual(locked.json()["locking_signature"]["officerId"], USER_A)
            sync = a.post(f"{ROOT}/diary/{diary_id}/sync-pdf")
            self.assertEqual(sync.status_code, 200, sync.text)
            self.assertEqual(sync.json()["pdf_status"], "current")
            self.delete.assert_called()

    def test_unknown_legacy_case_and_orphan_disk_pdf(self):
        case = self.db.cases.insert_one({"assignedToId": USER_B, "assignedById": USER_B}).inserted_id
        assigned = self.db.cases.insert_one({"assignedToId": ObjectId(USER_A)}).inserted_id
        orphan = str(ObjectId())
        Path(api._pdf_cache_path(orphan)).write_bytes(b"%PDF private")
        with self.client(USER_B) as b, self.client(USER_A) as a:
            self.assertEqual(b.get(f"{ROOT}/case/{case}/diaries").status_code, 404)
            self.assertEqual(a.get(f"{ROOT}/case/{assigned}/diaries").status_code, 200)
            self.assertEqual(a.get(f"{ROOT}/download-pdf/{orphan}").status_code, 404)

    def test_startup_requires_mongodb_configuration(self):
        for name in ("MONGODB_URI", "MONGODB_DB_NAME"):
            for value in (None, "   "):
                with self.subTest(setting=name, value=value), patch.dict(os.environ):
                    if value is None:
                        os.environ.pop(name)
                    else:
                        os.environ[name] = value
                    with self.assertRaisesRegex(MongoConfigurationError, name), TestClient(api.app):
                        self.fail("The app started with missing MongoDB configuration.")
