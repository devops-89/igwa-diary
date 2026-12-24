"""Evidence API regression tests using synthetic cases and offline publishing."""

import hashlib
import io
import struct
import wave
import zipfile
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from bson import ObjectId
from fastapi.testclient import TestClient
from PIL import Image
from pillow_heif import from_pillow
from pypdf import PdfReader
from pymongo.errors import OperationFailure
from reportlab.pdfgen.canvas import Canvas

from diary_test_support import (
    EVIDENCE_BLOB_ORIGIN, EVIDENCE_BLOB_TOKEN, ORIGIN, PUBLIC_BLOB_ORIGIN, IsolatedDiaryTest, USER_A, USER_B,
)
from igwa_diary import api, database, publisher
from igwa_diary.evidence import EVIDENCE_STATEMENTS


ROOT = "/python/api"


def image_bytes(size=(360, 120)):
    out = io.BytesIO()
    Image.new("RGB", size, (30, 135, 190)).save(out, "PNG")
    return out.getvalue()


def report_bytes():
    out = io.BytesIO()
    report = Canvas(out)
    report.drawString(36, 700, "Synthetic forensic report")
    report.save()
    return out.getvalue()


def video_bytes():
    def box(kind, content):
        return struct.pack(">I4s", 8 + len(content), kind) + content

    track = box(b"trak", box(b"mdia", box(b"hdlr", b"\0" * 8 + b"vide")))
    return box(b"ftyp", b"isom\0\0\0\0mp42") + box(b"moov", track) + box(b"mdat", b"fixture")


def audio_bytes():
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", ""))
        wav.writeframes(b"\x00\x00" * 800)
    return out.getvalue()


def document_bytes():
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as doc:
        doc.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
                     'officedocument.wordprocessingml.document.main+xml"/></Types>')
        doc.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                     '<Relationship Id="rId1" Target="word/document.xml" Type="http://schemas.openxmlformats.org/'
                     'officeDocument/2006/relationships/officeDocument"/></Relationships>')
        doc.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/'
                     'wordprocessingml/2006/main"><w:body><w:p/></w:body></w:document>')
    return out.getvalue()


class EvidenceTests(IsolatedDiaryTest):
    def create(self, client):
        today = datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%d/%m/%y")
        result = client.post(ROOT + "/process-fir-payload", json={
            "firNumber": "FIR/0286/2026", "fIRDate": today, "caseType": "CRIMINAL",
            "policeStation": "कसबा", "district": "पूर्णियाँ", "incidentLocation": "कसबा",
            "complaintName": "परीक्षण", "legalSection": "BNS 303",
        })
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def upload_batch(self, client, case_id, category, files, **fields):
        data = dict(fields)
        if category is not None:
            data["evidence_category"] = [category] * len(files) if isinstance(category, str) else category
        return client.post(
            f"{ROOT}/{case_id}/evidence/upload",
            data=data,
            files=[("files", file) for file in files],
        )

    def upload_ok(self, client, case_id, category, files, **kwargs):
        result = self.upload_batch(client, case_id, category, files, **kwargs)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def test_mixed_categories_publish_without_progress(self):
        with self.client() as client, patch.object(api, "add_progress_entry_to_mongodb") as progress:
            case = self.create(client)
            case_id, diary_id = case["case_id"], case["diary_id"]
            photo = ("crime_scene.png", image_bytes(), "image/png")
            report = ("witness_statement.pdf", report_bytes(), "application/pdf")
            first = self.upload_ok(client, case_id, "PHOTOGRAPH", [photo])
            self.assertEqual(first["diary_id"], diary_id)
            self.assertEqual(first["evidence"][0]["evidenceCategory"], "PHOTOGRAPH")
            batch = self.upload_ok(client, case_id, ["PHOTOGRAPH", "PDF_REPORT"], [photo, report])
            self.assertEqual(batch["count"], 2)
            self.assertTrue({"evidences", "total_evidence_uploaded", "diary_number", "download_url"}.isdisjoint(batch))
            self.assertNotIn("url", first)
            listing = client.get(f"{ROOT}/case/{case_id}/evidence").json()["evidence"]
            self.assertEqual(first["evidence"], listing[:1])
            self.assertEqual(batch["evidence"], listing[1:])
            expected_fields = {"diary_details", "success", "message", "case_id", "count", "diary_id", "diary_no",
                               "diary_date", "evidence", "pdf_download_url", "diary_pdf_url", "pdf_status",
                               "case_pdf_url", "case_pdf_status", "conversation_id"}
            self.assertEqual(set(first), expected_fields)
            self.assertEqual(set(batch), expected_fields)
            self.assertEqual([item["evidenceCategory"] for item in batch["evidence"]], ["PHOTOGRAPH", "PDF_REPORT"])
            self.assertTrue(all({"evidence_category", "file_url"}.isdisjoint(item) for item in batch["evidence"]))
            self.assertEqual([item["paragraphNo"] for item in batch["evidence"]], [3, 4])
            self.assertEqual([item["evidenceId"] for item in batch["evidence"]],
                             ["FIR/0286/2026-EVE-02", "FIR/0286/2026-EVE-03"])
            self.assertEqual(batch["pdf_status"], "current")
            self.assertTrue(batch["pdf_download_url"].startswith("https://test.public.blob.vercel-storage.com/"))
            current_case = self.db.cases.find_one({"_id": ObjectId(case_id)})
            diary = self.db.case_diaries.find_one({"_id": ObjectId(diary_id)})
            self.assertEqual(current_case["casePdfUrl"], batch["pdf_download_url"])
            self.assertEqual(diary["pdfUrl"], batch["diary_pdf_url"])
            self.assertEqual(diary["pdfRevision"], diary["contentRevision"])
            self.assertTrue(current_case["casePdfFingerprint"])
            entries = database.get_entries_for_diary_from_mongodb(diary_id)
            self.assertEqual([row["paraNumber"] for row in entries], ["(01)", "(02)", "(03)", "(04)"])
            self.assertFalse(any(database.is_closing_entry(row) for row in entries))
            pdf = PdfReader(io.BytesIO(client.get(f"{ROOT}/download-pdf/{diary_id}").content))
            text = "\n".join(page.extract_text() for page in pdf.pages)
            for label in ("crime_scene.png", "witness_statement.pdf", "FIR/0286/2026-EVE-01",
                          "FIR/0286/2026-EVE-02", "FIR/0286/2026-EVE-03"):
                self.assertIn(label, text)
            for _ in range(2):
                self.assertEqual(client.post(f"{ROOT}/diary/{diary_id}/lock", json={}).status_code, 200)
                locked_rows = database.get_entries_for_diary_from_mongodb(diary_id)
                self.assertEqual(sum(database.is_closing_entry(row) for row in locked_rows), 1)
                rolled = self.upload_ok(client, case_id, "PDF_REPORT", [report], description=f"Received after {diary_id}")
                self.assertNotEqual(rolled["diary_id"], diary_id)
                self.assertEqual(database.get_entries_for_diary_from_mongodb(diary_id), locked_rows)
                diary_id = rolled["diary_id"]
            self.assertEqual(rolled["evidence"][0]["evidenceId"], "FIR/0286/2026-EVE-05")
            self.assertEqual(rolled["diary_no"], 3)
            paragraphs = [entry.para_number for diary in database.load_case_snapshot(case_id)[1]
                          for entry in diary.entries]
            self.assertEqual(paragraphs, [f"({i:02d})" for i in range(1, len(paragraphs) + 1)])
            progress.assert_not_called()

    def test_minimal_upload_auth_and_documentation(self):
        with self.client() as client, TestClient(api.app) as anonymous:
            case_id = self.create(client)["case_id"]
            file = ("scene.png", image_bytes(), "image/png")
            self.assertEqual(self.upload_batch(anonymous, case_id, "PHOTOGRAPH", [file]).status_code, 401)
            client.cookies.set("csrf-token", "expected-csrf")
            self.assertEqual(self.upload_batch(client, case_id, "PHOTOGRAPH", [file]).status_code, 403)
            client.headers["x-csrf-token"] = "expected-csrf"
            self.assertIn(client.post(ROOT + "/evidence/upload", files={"files": file}).status_code, (404, 405))
            self.assertEqual(self.upload_batch(client, "invalid", "PHOTOGRAPH", [file]).status_code, 404)
            self.assertEqual(self.upload_batch(client, str(ObjectId()), "PHOTOGRAPH", [file]).status_code, 404)
            self.assertEqual(self.upload_batch(client, case_id, None, [file]).status_code, 422)
            mismatch = self.upload_batch(client, case_id, ["PHOTOGRAPH"], [file, file])
            self.assertEqual(mismatch.status_code, 422)
            self.assertIn("exactly one", mismatch.json()["detail"])
            self.assertEqual(self.db.evidences.count_documents({}), 0)
            with patch.object(api, "save_evidence_batch", side_effect=OperationFailure("synthetic storage failure")):
                self.assertEqual(self.upload_batch(client, case_id, "PHOTOGRAPH", [file]).status_code, 503)
            self.assertEqual(self.db.evidences.count_documents({}), 0)
            self.assertEqual(self.db.case_diary_entries.count_documents({"evidenceUpload": True}), 0)
            self.assertFalse(any(path.is_file() for path in Path(api.EVIDENCE_DIR).rglob("*")))
            self.upload_ok(client, case_id, "PHOTOGRAPH", [file])
            schema = client.get("/openapi.json").json()
            self.assertNotIn(ROOT + "/evidence/upload", schema["paths"])
            operation = schema["paths"][ROOT + "/{case_id}/evidence/upload"]["post"]
            multipart = operation["requestBody"]["content"]["multipart/form-data"]
            self.assertEqual(multipart["encoding"]["evidence_category"], {"style": "form", "explode": True})
            body = multipart["schema"]
            fields = schema["components"]["schemas"][body["$ref"].split("/")[-1]]
            self.assertEqual(set(fields["required"]), {"files", "evidence_category"})
            self.assertEqual(set(fields["properties"]), {"files", "evidence_category", "description", "conversation_id"})
            self.assertEqual(fields["properties"]["files"]["items"], {"type": "string", "format": "binary"})
            category_items = fields["properties"]["evidence_category"]["items"]
            self.assertEqual(category_items["type"], "string")
            self.assertNotIn("enum", category_items)
            self.assertIn("PHOTOGRAPH|PDF_REPORT|DOCUMENT|VIDEO|AUDIO|OTHER", category_items["pattern"])
            self.assertEqual([(param["name"], param["in"], param["required"])
                              for param in operation["parameters"]], [("case_id", "path", True)])

    def test_individual_publish_failure_keeps_current_cumulative_url_and_retry(self):
        with self.client() as client, patch.object(api, "publish_diary_pdf", side_effect=ValueError("render failure")):
            case_id = self.create(client)["case_id"]
            failure = self.upload_batch(client, case_id, "OTHER", [("note.txt", b"Sample note", "text/plain")])
            self.assertEqual(failure.status_code, 502)
            response = failure.json()
            self.assertFalse(response["success"])
            self.assertEqual(response["pdf_status"], "failed")
            self.assertIsNone(response["diary_pdf_url"])
            self.assertEqual(response["pdf_download_url"], response["case_pdf_url"])
            self.assertEqual(response["case_pdf_status"], "current")
            self.assertEqual(response["case_pdf_url"], database.latest_case_pdf_url(case_id))
            self.assertTrue(self.db.cases.find_one({"_id": ObjectId(case_id)})["casePdfUrl"])
            self.assertEqual(self.db.evidences.count_documents({}), 1)
        with self.client() as client:
            self.assertEqual(client.post(response["retry_pdf_url"]).json()["pdf_status"], "current")
            self.assertEqual(self.db.evidences.count_documents({}), 1)

    def test_case_publish_fence_rejects_a_snapshot_after_a_concurrent_mutation_starts(self):
        with self.client() as client:
            created = self.create(client)
            case_id = created["case_id"]
            case, models, final_urls = database.load_case_pdf_parts(case_id)
            fingerprint = database.case_pdf_fingerprint(models, final_urls)
            with database.changing_case_pdf_content(case_id):
                with self.assertRaisesRegex(ValueError, "Another change"):
                    with database.changing_case_pdf_content(case_id):
                        self.fail("A second writer entered an active case")
                self.assertIsNone(database.latest_case_pdf_url(case_id))
                self.assertFalse(database.save_published_case_pdf(case, case["casePdfUrl"], fingerprint))
            self.assertFalse(database.save_published_case_pdf(case, case["casePdfUrl"], fingerprint))
            self.assertEqual(database.latest_case_pdf_url(case_id), created["case_pdf_url"])

    def test_cumulative_upload_failure_keeps_the_new_individual_url(self):
        with self.client() as client:
            created = self.create(client)
            case_id = created["case_id"]

            def upload_individual_only(pdf, filename, **options):
                if "_complete_" in filename:
                    return None
                return self.fake_upload(pdf, filename, **options)

            self.upload.side_effect = upload_individual_only
            failure = self.upload_batch(client, case_id, "OTHER", [("note.txt", b"Sample note", "text/plain")])
            self.assertEqual(failure.status_code, 502)
            result = failure.json()
            self.assertIsNone(result["case_pdf_url"])
            self.assertIsNone(result["pdf_download_url"])
            self.assertEqual(result["case_pdf_status"], "failed")
            self.assertEqual(result["diary_pdf_url"], self.db.case_diaries.find_one({
                "_id": ObjectId(result["diary_id"]),
            })["pdfUrl"])
            self.assertIn(result["diary_pdf_url"], self.blobs)
            self.assertIsNone(database.latest_case_pdf_url(case_id))

    def test_categories_and_multifile_batches(self):
        with self.client() as client:
            case = self.create(client)
            case_id = case["case_id"]
            original = image_bytes()
            batches = [
                ("PHOTOGRAPH", [("scene.PNG", original, "image/png")]),
                ("PHOTOGRAPH", [("front.png", original, "image/png"), ("side.png", original, "image/png")]),
                ("VIDEO", [("scene.mp4", video_bytes(), "video/mp4")]),
                ("VIDEO", [("front.mp4", video_bytes(), "video/mp4"), ("side.mp4", video_bytes(), "video/mp4")]),
                ("AUDIO", [("interview.wav", audio_bytes(), "audio/wav")]),
                ("PDF_REPORT", [("report.pdf", report_bytes(), "application/pdf")]),
                ("DOCUMENT", [("statement.docx", document_bytes(), "application/octet-stream")]),
                ("OTHER", [("note.txt", b"Synthetic note", "text/plain")]),
            ]
            expected_no = 1
            originals = {}
            for category, files in batches:
                with self.subTest(category=category, file_count=len(files)):
                    uploads_before = self.upload.call_count
                    result = self.upload_ok(client, case_id, category, files, description="null")
                    self.assertEqual(self.upload.call_count - uploads_before, 2)
                    self.assertEqual(result["pdf_status"], "current")
                    self.assertNotEqual(result["pdf_download_url"], result["diary_pdf_url"])
                    self.assertEqual(result["count"], len(files))
                    for item, file in zip(result["evidence"], files):
                        self.assertEqual(item["evidenceId"], f"FIR/0286/2026-EVE-{expected_no:02d}")
                        self.assertEqual(item["description"], "")
                        record = self.db.evidences.find_one({"_id": ObjectId(item["_id"])})
                        link = urlsplit(record["fileUrl"])
                        downloaded = client.get(link.path)
                        self.assertEqual(downloaded.content, file[1])
                        self.assertEqual(downloaded.headers["cache-control"], "private, no-store")
                        if category in {"VIDEO", "AUDIO"}:
                            part = client.get(link.path, headers={"Range": "bytes=0-3"})
                            self.assertEqual(part.status_code, 206)
                            self.assertEqual(part.content, file[1][:4])
                        self.assertEqual(record["sha256"], hashlib.sha256(file[1]).hexdigest())
                        self.assertEqual(record["evidenceCategory"], category)
                        self.assertEqual(record["paragraphNo"], item["paragraphNo"])
                        self.assertEqual(record["status"], "stored")
                        self.assertEqual(record["fileSize"], len(file[1]))
                        self.assertEqual(record["blobUrl"], item["url"])
                        self.assertEqual(record["diaryId"], result["diary_id"])
                        self.assertEqual(record["storedFilename"],
                                         item["evidenceId"].replace("/", "_") + Path(file[0]).suffix)
                        originals[expected_no] = (file[1], record["mimeType"])
                        expected_no += 1
                    if category != "PHOTOGRAPH":
                        data = client.get(f"{ROOT}/download-pdf/{result['diary_id']}").content
                        links = []
                        for page in PdfReader(io.BytesIO(data)).pages:
                            for annot in page.get("/Annots", []):
                                action = annot.get_object().get("/A", {})
                                if action.get("/URI"):
                                    links.append(action["/URI"])
                        first_record = self.db.evidences.find_one({"_id": ObjectId(result["evidence"][0]["_id"])})
                        self.assertIn(first_record["fileUrl"], links)
                        last = self.db.case_diary_entries.find_one({"_id": ObjectId(first_record["entryId"])}) if len(files) == 1 else None
                        if last:
                            self.assertEqual(last["entryText"]["hi"], EVIDENCE_STATEMENTS[category])
            listing_url = f"{ROOT}/case/{case_id}/evidence"
            first = client.get(listing_url).json()
            self.assertEqual(first["count"], len(originals))
            self.assertEqual([item["evidenceNo"] for item in first["evidence"]], list(originals))
            self.assertEqual({item["evidenceCategory"] for item in first["evidence"]},
                             {category for category, _ in batches})
            refreshed = client.get(listing_url).json()
            for item, fresh in zip(first["evidence"], refreshed["evidence"]):
                self.assertEqual(set(item), {
                    "_id", "caseId", "firNumber", "evidenceNo", "evidenceId", "evidenceCategory",
                    "description", "originalFilename", "storedFilename", "fileSize", "mimeType",
                    "uploadedById", "uploadedBy", "createdAt", "updatedAt", "uploadedAt", "deletedAt",
                    "diaryId", "paragraphNo", "url",
                })
                internal = self.db.evidences.find_one({"_id": ObjectId(item["_id"])})
                self.assertEqual(item["storedFilename"],
                                 item["evidenceId"] + Path(internal["storedFilename"]).suffix)
                self.assertTrue({"category", "status", "originalFileName", "sizeBytes", "sha256",
                                 "storageKey", "fileUrl", "entryId"} <= internal.keys())
                self.assertEqual(fresh["url"], item["url"])
                self.assertEqual(item["url"], internal["blobUrl"])
                self.assertTrue(item["url"].startswith(f"{PUBLIC_BLOB_ORIGIN}/evidences/{case_id}/"))
                self.assertTrue(item["url"].endswith("/" + internal["storageKey"].rsplit("/", 1)[1]))
                self.assertNotEqual(item["url"].rsplit("/", 1)[1], internal["storedFilename"])  # random suffix
                self.assertEqual(self.evidence_blobs[item["url"]], originals[item["evidenceNo"]])

    def test_validation_rejects_whole_batch(self):
        with self.client() as client:
            case_id = self.create(client)["case_id"]
            good = ("real.png", image_bytes(), "image/png")
            cases = [
                ("WRONG", [good], 422),
                ("VIDEO", [good], 422),
                ("PHOTOGRAPH", [good, ("fake.png", b"%PDF-1.4\n%%EOF", "image/png")], 422),
                ("PHOTOGRAPH", [("real.png", good[1], "video/mp4")], 422),
                ("PHOTOGRAPH", [("empty.png", b"", "image/png")], 422),
                ("OTHER", [("unknown.exe", b"MZ", "application/octet-stream")], 422),
                ("OTHER", [("disguised.txt", b"MZ\0\x01", "text/plain")], 422),
                ("DOCUMENT", [("disguised.docx", b"PK\x03\x04", "application/octet-stream")], 422),
                ("PDF_REPORT", [("corrupted.pdf", b"%PDF-1.4\n%%EOF", "application/pdf")], 422),
                ("VIDEO", [("fake.mp4", b"\x00\x00\x00\x10ftypisom\x00\x00\x00\x00", "video/mp4")], 422),
            ]
            for category, files, expected in cases:
                with self.subTest(category=category, filename=files[-1][0]):
                    self.assertEqual(self.upload_batch(client, case_id, category, files).status_code, expected)
            with patch("igwa_diary.evidence.MAX_FILE_SIZE", 64):
                self.assertEqual(self.upload_batch(client, case_id, "PHOTOGRAPH", [good]).status_code, 413)
            self.assertEqual(self.upload_batch(client, case_id, "PHOTOGRAPH", []).status_code, 422)
            self.assertEqual(self.db.evidences.count_documents({}), 0)
            self.assertFalse(Path(api.EVIDENCE_DIR).exists())

    def test_legacy_and_deleted_numbers_seed_the_case_counter(self):
        with self.client() as client:
            case_id = self.create(client)["case_id"]
            self.db.evidences.insert_one({"caseId": case_id, "evidenceId": "EVD-OLD-20261130-0012",
                                          "deletedAt": datetime.now(timezone.utc)})
            first = self.upload_ok(client, case_id, "OTHER", [("first.txt", b"First", "text/plain")])
            self.assertEqual(first["evidence"][0]["evidenceId"], "FIR/0286/2026-EVE-13")
            retried = self.upload_ok(client, case_id, "OTHER", [("first.txt", b"First", "text/plain")])
            self.assertEqual(retried["evidence"], first["evidence"])
            self.assertEqual(self.db.evidences.count_documents({"caseId": case_id}), 2)

    def test_listing_only_requires_case_and_preserves_legacy_evidence(self):
        with self.client() as client:
            case_id = self.create(client)["case_id"]
            url = f"{ROOT}/case/{case_id}/evidence"
            self.assertEqual(client.get(url).json(), {"success": True, "case_id": case_id, "count": 0, "evidence": []})
            legacy = {"caseId": case_id, "evidenceId": "EVD-OLD-20261130-0001", "category": "photograph",
                      "storedFilename": "old.png", "url": "https://old.example/evidence/file"}
            legacy_id = self.db.evidences.insert_one(legacy).inserted_id
            found = client.get(url).json()["evidence"][0]
            self.assertNotIn("category", found)
            self.assertEqual(found["storedFilename"], "EVD-OLD-20261130-0001.png")
            self.assertEqual(found["url"], f"{ORIGIN}{ROOT}/evidence/{legacy_id}/file")
            with patch.dict("os.environ", {"BASE_URL": "", "NGROK_DOMAIN": ""}):
                missing = client.get(url)
            self.assertEqual(missing.status_code, 503)
            self.assertIn("BASE_URL", missing.json()["detail"])
            self.assertEqual(self.db.evidences.find_one({"_id": legacy_id}), legacy)
            operation = client.get("/openapi.json").json()["paths"][f"{ROOT}/case/{{case_id}}/evidence"]["get"]
            self.assertEqual([(p["name"], p["in"]) for p in operation["parameters"]], [("case_id", "path")])
            self.assertNotIn("requestBody", operation)
            for alias in ("/api", "/api/python"):
                self.assertEqual(client.get(f"{alias}/case/{case_id}/evidence").status_code, 404)

    def test_failed_private_upload_cleans_up_staged_blob(self):
        with self.client() as client:
            case_id = self.create(client)["case_id"]
            upload = api.upload_evidence_blob
            calls = 0

            def fail_second(*args):
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise OSError("Store unavailable")
                return upload(*args)

            files = [("first.txt", b"First", "text/plain"), ("second.txt", b"Second", "text/plain")]
            with patch.object(api, "upload_evidence_blob", side_effect=fail_second):
                response = self.upload_batch(client, case_id, "OTHER", files)
            self.assertEqual(response.status_code, 503)
            self.assertFalse(self.evidence_blobs)
            self.assertEqual(self.db.evidences.count_documents({}), 0)

    def test_missing_blob_token_saves_nothing(self):
        with self.client() as client:
            case_id = self.create(client)["case_id"]
            with patch.dict("os.environ", {"BLOB_READ_WRITE_TOKEN": "", "VERCEL_BLOB_TOKEN": ""}):
                response = self.upload_batch(client, case_id, "OTHER", [("note.txt", b"Note", "text/plain")])
            self.assertEqual(response.status_code, 503)
            self.assertEqual(self.db.evidences.count_documents({}), 0)

    def test_earlier_private_blob_evidence_is_still_signed(self):
        with self.client() as client:
            case_id = self.create(client)["case_id"]
            url = f"{EVIDENCE_BLOB_ORIGIN}/evidence/{case_id}/old.txt"
            self.evidence_blobs[url] = (b"Old", "text/plain")
            self.db.evidences.insert_one({"caseId": case_id, "evidenceId": "EVD-OLD-1", "blobUrl": url})
            with patch.dict("os.environ", {"EVIDENCE_BLOB_READ_WRITE_TOKEN": EVIDENCE_BLOB_TOKEN}):
                found = client.get(f"{ROOT}/case/{case_id}/evidence").json()["evidence"][0]
            self.assertEqual(self.read_signed_evidence_blob(found["url"]), (b"Old", "text/plain"))

    def test_complete_diary_resolves_evidence_without_exposing_previews(self):
        with self.client() as client, self.client(USER_B) as other:
            case = self.create(client)
            case_id, diary_id = case["case_id"], case["diary_id"]
            complete_url = f"{ROOT}/case/{case_id}/complete-diary"
            empty = client.get(complete_url)
            self.assertEqual(empty.status_code, 200)
            self.assertTrue(all(not entry["evidence_refs"] for entry in empty.json()["diaries"][0]["entries"]))

            photo = self.upload_ok(client, case_id, "PHOTOGRAPH", [("photo.png", image_bytes(), "image/png")])
            public = photo["evidence"][0]
            current = client.get(complete_url).json()
            self.assertEqual(current["case_pdf_url"], photo["pdf_download_url"])
            self.assertEqual(current["case_pdf_status"], "current")
            pdf = PdfReader(io.BytesIO(client.get(current["pdf_url"]).content))
            self.assertTrue(any(page.images for page in pdf.pages))
            self.assertEqual(client.post(f"{ROOT}/diary/{diary_id}/lock").status_code, 200)

            note = self.upload_ok(client, case_id, "OTHER", [("note.txt", b"Signed note", "text/plain")])
            private = note["evidence"][0]
            self.assertNotEqual(note["diary_id"], diary_id)
            private_blob = f"{EVIDENCE_BLOB_ORIGIN}/evidence/{case_id}/note.txt"
            self.evidence_blobs[private_blob] = (b"Signed note", "text/plain")
            self.db.evidences.update_one({"_id": ObjectId(private["_id"])}, {"$set": {"blobUrl": private_blob}})
            private_doc = self.db.evidences.find_one({"_id": ObjectId(private["_id"])})
            legacy = self.db.evidences.insert_one({
                "caseId": case_id, "diaryId": note["diary_id"], "evidenceId": "EVD-LEGACY",
                "localPath": private_doc["localPath"], "mimeType": "text/plain",
            }).inserted_id
            self.db.case_diary_entries.update_one(
                {"_id": ObjectId(private_doc["entryId"])},
                {"$push": {"supportedUrls": {
                    "evidenceId": "EVD-LEGACY", "type": "OTHER", "description": "Keep this",
                    "preview": "data:image/png;base64,obsolete",
                }}},
            )
            with patch.dict("os.environ", {"EVIDENCE_BLOB_READ_WRITE_TOKEN": EVIDENCE_BLOB_TOKEN}):
                result = client.get(complete_url)
                self.assertEqual(result.status_code, 200, result.text)
                diaries = result.json()["diaries"]
                self.assertEqual(len(diaries), 2)
                refs = {ref["evidenceId"]: ref for d in diaries for entry in d["entries"]
                        for ref in entry["evidence_refs"] or []}
                listing = {item["evidenceId"]: item for item in
                           client.get(f"{ROOT}/case/{case_id}/evidence").json()["evidence"]}
                self.assertEqual(set(refs), set(listing))
                self.assertTrue(all("preview" not in ref for ref in refs.values()))
                self.assertEqual(refs[public["evidenceId"]]["url"], listing[public["evidenceId"]]["url"])
                signed = refs[private["evidenceId"]]["url"]
                self.assertNotEqual(signed, listing[private["evidenceId"]]["url"])
                self.assertEqual(self.read_signed_evidence_blob(signed), (b"Signed note", "text/plain"))
                self.assertEqual(urlsplit(signed).path, urlsplit(listing[private["evidenceId"]]["url"]).path)
                legacy_ref = refs["EVD-LEGACY"]
                self.assertEqual(legacy_ref["description"], "Keep this")
                self.assertEqual(legacy_ref["url"], listing["EVD-LEGACY"]["url"])
                self.assertEqual(client.get(urlsplit(legacy_ref["url"]).path).content, b"Signed note")
                before = len(self.evidence_delegations)
                self.assertEqual(other.get(complete_url).status_code, 404)
                self.assertEqual(other.get(f"{ROOT}/evidence/{legacy}/file").status_code, 404)
                self.assertEqual(len(self.evidence_delegations), before)
            schema = client.get("/openapi.json").json()["components"]["schemas"]["CompleteDiaryEvidenceRef"]
            self.assertNotIn("preview", schema["properties"])

    def test_current_cumulative_pdf_keeps_locked_pages_and_later_evidence_in_order(self):
        from pypdf import PdfReader

        def pages(url):
            return PdfReader(io.BytesIO(self.blobs[url])).pages

        def assert_current(result):
            self.assertEqual(result["case_pdf_status"], "current")
            self.assertEqual(result["case_pdf_url"], result["pdf_download_url"])
            self.assertNotEqual(result["case_pdf_url"], result["diary_pdf_url"])
            stored = self.db.cases.find_one({"_id": ObjectId(result.get("case_id", case_id))})
            self.assertEqual(result["case_pdf_url"], stored["casePdfUrl"])

        with self.client() as client:
            case = self.create(client)
            case_id, first_id = case["case_id"], case["diary_id"]
            assert_current(case)
            first = self.upload_ok(client, case_id, "PHOTOGRAPH", [
                ("first-scene.png", image_bytes(), "image/png"),
            ])
            assert_current(first)
            old_case, old_models, old_final_urls = database.load_case_pdf_parts(case_id)
            self.db.users.insert_one({"_id": ObjectId(USER_A), "firstName": "PDF Test Name"})
            signature = "data:image/png;base64," + b64encode(image_bytes((140, 40))).decode("ascii")
            locked_one = client.post(f"{ROOT}/diary/{first_id}/lock", json={"signature_data": signature}).json()
            assert_current(locked_one)
            first_pages = pages(locked_one["diary_pdf_url"])
            self.assertGreaterEqual(sum(len(page.images) for page in first_pages), 2)
            self.assertIn("PDF Test Name", "\n".join(page.extract_text() for page in first_pages))
            first_rows = database.get_entries_for_diary_from_mongodb(first_id)

            progress = client.post(f"{ROOT}/case/{case_id}/progress", json={
                "progress": "Synthetic progress in the second diary.",
            })
            self.assertEqual(progress.status_code, 200, progress.text)
            progress = progress.json()
            assert_current(progress)
            self.assertNotEqual(first_id, progress["diary_id"])
            self.assertEqual(progress["download_url"], progress["case_pdf_url"])

            second = self.upload_ok(client, case_id, "OTHER", [
                ("second-diary.txt", b"Synthetic evidence", "text/plain"),
            ])
            assert_current(second)
            second_id = second["diary_id"]
            self.assertEqual(progress["diary_id"], second_id)
            locked_two = client.post(f"{ROOT}/diary/{second_id}/lock", json={}).json()
            assert_current(locked_two)
            second_pages = pages(locked_two["diary_pdf_url"])
            second_rows = database.get_entries_for_diary_from_mongodb(second_id)

            with patch("igwa_diary.database.open", side_effect=OSError("Locked preview offline"), create=True):
                third = self.upload_ok(client, case_id, "OTHER", [
                    ("third-diary.txt", b"Later synthetic evidence", "text/plain"),
                ])
            assert_current(third)
            merged = pages(third["case_pdf_url"])
            final_pages = [*first_pages, *second_pages]
            self.assertGreater(len(merged), len(final_pages))
            for expected, actual in zip(final_pages, merged):
                self.assertEqual(actual.get_contents().get_data(), expected.get_contents().get_data())
                self.assertEqual(actual.extract_text(), expected.extract_text())
            tail = "\n".join(page.extract_text() for page in merged[len(final_pages):])
            self.assertIn("third-diary.txt", tail)
            self.assertIn("0286", "\n".join(page.extract_text() for page in merged))
            second_text = "\n".join(page.extract_text() for page in second_pages)
            self.assertIn("second-diary.txt", second_text)
            self.assertIn("Synthetic progress in the second diary.", second_text)
            self.assertEqual(database.get_entries_for_diary_from_mongodb(first_id), first_rows)
            self.assertEqual(database.get_entries_for_diary_from_mongodb(second_id), second_rows)
            self.assertFalse(database.save_published_case_pdf(
                old_case, first["case_pdf_url"],
                database.case_pdf_fingerprint(old_models, old_final_urls),
            ))

            diaries = client.get(f"{ROOT}/case/{case_id}/diaries").json()
            self.assertEqual(diaries["case_pdf_url"], third["case_pdf_url"])
            self.assertEqual(diaries["pdf_download_url"], third["case_pdf_url"])
            self.assertEqual([item["diary_pdf_url"] for item in diaries["diaries"]],
                             [locked_one["diary_pdf_url"], locked_two["diary_pdf_url"], third["diary_pdf_url"]])
            detail = client.get(f"{ROOT}/diary/{third['diary_id']}").json()
            self.assertEqual(detail["pdf_download_url"], third["diary_pdf_url"])
            self.assertEqual(detail["download_url"], third["diary_pdf_url"])
            self.assertEqual(detail["case_pdf_url"], third["case_pdf_url"])
            listed = next(item for item in client.get(f"{ROOT}/cases").json()["data"] if item["id"] == case_id)
            self.assertEqual(listed["case_pdf_url"], third["case_pdf_url"])
            self.assertEqual(listed["casePdfUrl"], third["case_pdf_url"])
            with self.client(USER_B) as other:
                self.assertEqual(other.get(f"{ROOT}/case/{case_id}/diaries").status_code, 404)

    def test_locked_diary_replay_does_not_replace_its_pdf(self):
        with self.client() as client:
            case = self.create(client)
            case_id, diary_id = case["case_id"], case["diary_id"]
            files = [("note.txt", b"Original note", "text/plain")]
            first = self.upload_ok(client, case_id, "OTHER", files)
            with patch.object(api, "publish_diary_pdf", side_effect=ValueError("offline")):
                locked = client.post(f"{ROOT}/diary/{diary_id}/lock", json={})
                self.assertEqual(locked.status_code, 200)
            previous = self.db.case_diaries.find_one({"_id": ObjectId(diary_id)})["pdfUrl"]
            self.assertEqual(previous, first["diary_pdf_url"])
            retry = self.upload_batch(client, case_id, "OTHER", files)
            self.assertEqual(retry.status_code, 502)
            self.assertEqual(retry.json()["evidence"], first["evidence"])
            self.assertEqual(self.db.case_diaries.find_one({"_id": ObjectId(diary_id)})["pdfUrl"], previous)
            self.assertEqual(self.db.evidences.count_documents({}), 1)

    def test_concurrent_uploads_progress_lock_and_roll_forward(self):
        with self.client() as client:
            case = self.create(client)
            case_id = case["case_id"]
            progress_url = f"{ROOT}/case/{case_id}/progress"
            self.assertEqual(client.post(progress_url, json={"progress": "Before evidence"}).status_code, 200)
            first = self.upload_ok(client, case_id, "OTHER", [("first.txt", b"First", "text/plain")])
            self.assertEqual(client.post(progress_url, json={"progress": "After evidence"}).status_code, 200)
            entries = database.get_entries_for_diary_from_mongodb(first["diary_id"])
            # Progress is never merged into the case introduction (01): each entry has its own paragraph.
            self.assertNotIn("Before evidence", entries[0]["entryText"]["hi"])
            self.assertEqual(entries[1]["entryText"]["hi"], "Before evidence")
            self.assertEqual(entries[2]["title"], "साक्ष्य")
            self.assertEqual(entries[3]["entryText"]["hi"], "After evidence")

            def upload_parallel(i):
                return self.upload_ok(client, case_id, "OTHER", [(f"{i}.txt", str(i).encode(), "text/plain")])

            with ThreadPoolExecutor(max_workers=4) as pool:
                lock = pool.submit(client.post, f"{ROOT}/diary/{first['diary_id']}/lock", json={})
                progress = pool.submit(client.post, progress_url, json={"progress": "Concurrent progress"})
                uploads = list(pool.map(upload_parallel, range(6)))
                self.assertEqual(lock.result().status_code, 200)
                self.assertEqual(progress.result().status_code, 200)
            ids = {batch["evidence"][0]["evidenceId"] for batch in uploads}
            self.assertEqual(ids, {f"FIR/0286/2026-EVE-{i:02d}" for i in range(2, 8)})

            locked_entries = database.get_entries_for_diary_from_mongodb(first["diary_id"])
            self.assertTrue(database.is_closing_entry(locked_entries[-1]))
            later = self.upload_ok(client, case_id, "OTHER",
                                   [("a.txt", b"Later A", "text/plain"), ("b.txt", b"Later B", "text/plain")])
            self.assertNotEqual(later["diary_id"], first["diary_id"])
            self.db.evidences.update_one({"_id": ObjectId(later["evidence"][-1]["_id"])},
                                         {"$set": {"deletedAt": datetime.now(timezone.utc)}})
            listing = client.get(f"{ROOT}/case/{case_id}/evidence").json()
            self.assertEqual([item["evidenceNo"] for item in listing["evidence"]], list(range(1, 9)))
            self.assertIn(first["diary_id"], {item["diaryId"] for item in listing["evidence"]})
            self.assertIn(later["diary_id"], {item["diaryId"] for item in listing["evidence"]})
            self.assertEqual(later["diary_details"], {
                "diary_id": later["diary_id"], "diaryNo": "02", "isDiaryLocked": False,
            })
            self.assertEqual(later["evidence"][0]["evidenceId"], "FIR/0286/2026-EVE-08")
            self.assertEqual(locked_entries, database.get_entries_for_diary_from_mongodb(first["diary_id"]))
            new_entries = database.get_entries_for_diary_from_mongodb(later["diary_id"])
            self.assertEqual(new_entries[-1]["activityDate"], locked_entries[2]["activityDate"])
            self.assertNotEqual(new_entries[-1]["activityDate"], later["diary_date"])
            paras = [e["paraNumber"] for e in locked_entries + new_entries]
            self.assertEqual(paras, [f"({i:02d})" for i in range(1, len(paras) + 1)])

    def test_partial_file_failure_and_pdf_retry(self):
        with self.client() as client:
            case = self.create(client)
            case_id = case["case_id"]
            files = [("a.txt", b"A", "text/plain"), ("b.txt", b"B", "text/plain")]
            with patch.object(api.shutil, "copyfileobj", side_effect=[None, OSError("disk full")]):
                failed = self.upload_batch(client, case_id, "OTHER", files)
            self.assertEqual(failed.status_code, 503)
            self.assertFalse(list(Path(api.EVIDENCE_DIR).rglob("*.txt")))
            self.assertEqual(self.db.evidences.count_documents({}), 0)
            self.assertEqual(self.db.case_diary_entries.count_documents({"evidenceUpload": True}), 0)

            previous = client.post(f"{ROOT}/diary/{case['diary_id']}/sync-pdf").json()
            self.upload.side_effect = None
            self.upload.return_value = None
            failure = self.upload_batch(client, case_id, "OTHER", files)
            self.assertEqual(failure.status_code, 502)
            failed_pdf = failure.json()
            self.assertEqual(failed_pdf["evidence"][0]["evidenceId"], "FIR/0286/2026-EVE-03")
            self.assertEqual(failed_pdf["pdf_status"], "failed")
            self.assertEqual(failed_pdf["case_pdf_status"], "failed")
            self.assertIsNone(failed_pdf["case_pdf_url"])
            self.assertIsNone(client.get(f"{ROOT}/case/{case_id}/diaries").json()["case_pdf_url"])
            listed = client.get(f"{ROOT}/cases").json()["data"][0]
            self.assertIsNone(listed["case_pdf_url"])
            self.assertIsNone(listed["casePdfUrl"])
            self.assertFalse(self.delete.called)
            self.assertEqual(self.db.cases.find_one({"_id": ObjectId(case_id)})["casePdfUrl"],
                             previous["pdf_download_url"])
            self.assertEqual(self.db.case_diaries.find_one({"_id": ObjectId(case["diary_id"])})["pdfUrl"],
                             previous["diary_pdf_url"])
            self.assertEqual(self.db.evidences.count_documents({}), 2)
            self.upload.side_effect = self.fake_upload

            with patch.object(publisher, "get_complete_case_diary_pdf", side_effect=ValueError("render failure")):
                self.assertEqual(client.post(failed_pdf["retry_pdf_url"]).status_code, 502)
            recovery = client.post(failed_pdf["retry_pdf_url"])
            self.assertEqual(recovery.status_code, 200, recovery.text)
            self.assertEqual(recovery.json()["pdf_status"], "current")
            calls = self.upload.call_count
            with ThreadPoolExecutor(max_workers=2) as pool:
                retried = list(pool.map(lambda _: self.upload_ok(client, case_id, "OTHER", files), range(2)))
            self.assertTrue(all(result["evidence"] == failed_pdf["evidence"] for result in retried))
            self.assertEqual(self.upload.call_count, calls)
            self.assertEqual(self.db.evidences.count_documents({}), 2)

    def test_heif_and_same_fir_private_file_links(self):
        with self.client() as a, self.client(USER_B) as b, TestClient(api.app) as logged_out:
            a_case, b_case = self.create(a)["case_id"], self.create(b)["case_id"]
            heif = io.BytesIO()
            from_pillow(Image.new("RGB", (400, 100), (70, 130, 80))).save(heif)
            file = ("photo.heic", heif.getvalue(), "image/heic")
            first = self.upload_ok(a, a_case, "PHOTOGRAPH", [file], description="Synthetic photograph")
            heif_result = self.upload_ok(a, a_case, "PHOTOGRAPH", [("photo.heif", heif.getvalue(), "image/heif")])
            self.assertEqual(heif_result["evidence"][0]["evidenceId"], "FIR/0286/2026-EVE-02")
            other = self.upload_ok(b, b_case, "OTHER", [("note.txt", b"User B", "text/plain")])
            self.assertEqual(first["evidence"][0]["evidenceId"], other["evidence"][0]["evidenceId"])
            self.assertNotEqual(first["evidence"][0]["url"], other["evidence"][0]["url"])
            evidence = self.db.evidences.find_one({"_id": ObjectId(first["evidence"][0]["_id"])})
            with Image.open(evidence["localPath"] + ".preview.png") as preview:
                self.assertEqual(preview.size, (400, 100))
            path = urlsplit(evidence["fileUrl"]).path
            self.assertEqual(a.get(path).content, heif.getvalue())
            self.assertEqual(b.get(path).status_code, 404)
            self.assertEqual(logged_out.get(path).status_code, 401)
            evidence_id = first["evidence"][0]["evidenceId"]
            self.assertEqual(b.get(f"{ROOT}/evidence/{evidence_id}").json()["evidence"]["caseId"], b_case)

            pdf = a.get(f"{ROOT}/download-pdf/{first['diary_id']}").content
            image_sizes = [(asset.image.width, asset.image.height)
                           for page in PdfReader(io.BytesIO(pdf)).pages for asset in page.images]
            self.assertIn((400, 100), image_sizes)
