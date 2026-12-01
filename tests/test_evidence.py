"""Evidence API regression tests using synthetic cases and offline publishing."""

import hashlib
import io
import struct
import wave
import zipfile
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

from diary_test_support import IsolatedDiaryTest, USER_B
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
            self.assertEqual(first["category"], "PHOTOGRAPH")
            batch = self.upload_ok(client, case_id, ["PHOTOGRAPH", "PDF_REPORT"], [photo, report])
            self.assertEqual(batch["total_evidence_uploaded"], 2)
            self.assertEqual(batch["evidence"], batch["evidences"])
            self.assertEqual([item["category"] for item in batch["evidence"]], ["PHOTOGRAPH", "PDF_REPORT"])
            self.assertEqual([item["evidence_category"] for item in batch["evidence"]], ["PHOTOGRAPH", "PDF_REPORT"])
            self.assertEqual([item["paragraph_no"] for item in batch["evidence"]], [4, 5])
            self.assertEqual([item["evidence_id"] for item in batch["evidence"]],
                             ["FIR/0286/2026-EVE-02", "FIR/0286/2026-EVE-03"])
            self.assertEqual(batch["evidence"][1]["file_url"], batch["evidence"][1]["url"])
            self.assertEqual(batch["pdf_status"], "current")
            self.assertEqual(batch["download_url"], batch["pdf_download_url"])
            self.assertTrue(batch["download_url"].startswith("https://test.public.blob.vercel-storage.com/"))
            current_case = self.db.cases.find_one({"_id": ObjectId(case_id)})
            diary = self.db.case_diaries.find_one({"_id": ObjectId(diary_id)})
            self.assertEqual(current_case["casePdfUrl"], batch["download_url"])
            self.assertEqual(diary["pdfUrl"], batch["diary_pdf_url"])
            self.assertEqual(diary["pdfRevision"], diary["contentRevision"])
            self.assertTrue(current_case["casePdfFingerprint"])
            entries = database.get_entries_for_diary_from_mongodb(diary_id)
            self.assertEqual([row["paraNumber"] for row in entries], ["(01)", "(02)", "(03)", "(04)", "(05)"])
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
            self.assertEqual(rolled["evidence_id"], "FIR/0286/2026-EVE-05")
            self.assertEqual(rolled["diary_number"], "03")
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
            self.assertEqual(set(fields["properties"]), {"files", "evidence_category", "description"})
            self.assertEqual(fields["properties"]["files"]["items"], {"type": "string", "format": "binary"})
            category_items = fields["properties"]["evidence_category"]["items"]
            self.assertEqual(category_items["type"], "string")
            self.assertNotIn("enum", category_items)
            self.assertIn("PHOTOGRAPH|PDF_REPORT|DOCUMENT|VIDEO|AUDIO|OTHER", category_items["pattern"])
            self.assertEqual([(param["name"], param["in"], param["required"])
                              for param in operation["parameters"]], [("case_id", "path", True)])

    def test_individual_publish_failure_returns_null_pdf_urls_and_retry(self):
        with self.client() as client, patch.object(api, "publish_diary_pdf", side_effect=ValueError("render failure")):
            case_id = self.create(client)["case_id"]
            failure = self.upload_batch(client, case_id, "OTHER", [("note.txt", b"Sample note", "text/plain")])
            self.assertEqual(failure.status_code, 502)
            response = failure.json()
            self.assertFalse(response["success"])
            self.assertEqual(response["pdf_status"], "failed")
            self.assertTrue(all(response[key] is None for key in ("pdf_download_url", "download_url", "diary_pdf_url")))
            self.assertTrue(self.db.cases.find_one({"_id": ObjectId(case_id)})["casePdfUrl"])
            self.assertEqual(self.db.evidences.count_documents({}), 1)
        with self.client() as client:
            self.assertEqual(client.post(response["retry_pdf_url"]).json()["pdf_status"], "current")
            self.assertEqual(self.db.evidences.count_documents({}), 1)

    def test_categories_and_multifile_batches(self):
        with self.client() as client:
            case = self.create(client)
            case_id = case["case_id"]
            original = image_bytes()
            batches = [
                ("PHOTOGRAPH", [("scene.png", original, "image/png")]),
                ("PHOTOGRAPH", [("front.png", original, "image/png"), ("side.png", original, "image/png")]),
                ("VIDEO", [("scene.mp4", video_bytes(), "video/mp4")]),
                ("VIDEO", [("front.mp4", video_bytes(), "video/mp4"), ("side.mp4", video_bytes(), "video/mp4")]),
                ("AUDIO", [("interview.wav", audio_bytes(), "audio/wav")]),
                ("PDF_REPORT", [("report.pdf", report_bytes(), "application/pdf")]),
                ("DOCUMENT", [("statement.docx", document_bytes(), "application/octet-stream")]),
                ("OTHER", [("note.txt", b"Synthetic note", "text/plain")]),
            ]
            expected_no = 1
            for category, files in batches:
                with self.subTest(category=category, file_count=len(files)):
                    uploads_before = self.upload.call_count
                    result = self.upload_ok(client, case_id, category, files, description="null")
                    self.assertEqual(self.upload.call_count - uploads_before, 2)
                    self.assertEqual(result["pdf_status"], "current")
                    self.assertEqual(result["download_url"], result["pdf_download_url"])
                    self.assertNotEqual(result["download_url"], result["diary_pdf_url"])
                    self.assertEqual(result["total_uploaded"], len(files))
                    for item, file in zip(result["evidences"], files):
                        self.assertEqual(item["evidence_id"], f"FIR/0286/2026-EVE-{expected_no:02d}")
                        self.assertEqual(item["description"], "")
                        record = self.db.evidences.find_one({"_id": ObjectId(item["id"])})
                        link = urlsplit(item["url"])
                        downloaded = client.get(link.path)
                        self.assertEqual(downloaded.content, file[1])
                        self.assertEqual(downloaded.headers["cache-control"], "private, no-store")
                        if category in {"VIDEO", "AUDIO"}:
                            part = client.get(link.path, headers={"Range": "bytes=0-3"})
                            self.assertEqual(part.status_code, 206)
                            self.assertEqual(part.content, file[1][:4])
                        self.assertEqual(record["sha256"], hashlib.sha256(file[1]).hexdigest())
                        self.assertEqual(record["evidenceCategory"], category)
                        self.assertEqual(record["paragraphNo"], item["paragraph_no"])
                        self.assertEqual(record["status"], "stored")
                        self.assertEqual(record["fileSize"], len(file[1]))
                        self.assertEqual(record["fileUrl"], item["file_url"])
                        self.assertEqual(record["diaryId"], result["diary_id"])
                        expected_no += 1
                    if category != "PHOTOGRAPH":
                        data = client.get(f"{ROOT}/download-pdf/{result['diary_id']}").content
                        links = []
                        for page in PdfReader(io.BytesIO(data)).pages:
                            for annot in page.get("/Annots", []):
                                action = annot.get_object().get("/A", {})
                                if action.get("/URI"):
                                    links.append(action["/URI"])
                        self.assertIn(result["evidences"][0]["url"], links)
                        last = self.db.case_diary_entries.find_one({"_id": ObjectId(result["entry_id"])}) if len(files) == 1 else None
                        if last:
                            self.assertEqual(last["entryText"]["hi"], EVIDENCE_STATEMENTS[category])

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
            self.assertEqual(first["evidence_id"], "FIR/0286/2026-EVE-13")
            self.assertEqual(self.upload_ok(client, case_id, "OTHER",
                                           [("first.txt", b"First", "text/plain")])["id"], first["id"])
            self.assertEqual(self.db.evidences.count_documents({"caseId": case_id}), 2)

    def test_legacy_lowercase_category_can_be_filtered(self):
        with self.client() as client:
            case_id = self.create(client)["case_id"]
            self.db.evidences.insert_one({"caseId": case_id, "evidenceId": "EVD-OLD-20261130-0001",
                                          "category": "photograph"})
            url = f"{ROOT}/case/{case_id}/evidence"
            found = client.get(url, params={"category": "PHOTOGRAPH"})
            self.assertEqual(found.json()["count"], 1)
            self.assertEqual(found.json()["evidence"][0]["category"], "photograph")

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
            self.assertEqual(retry.json()["evidences"], first["evidences"])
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
            self.assertIn("Before evidence", entries[1]["entryText"]["hi"])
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
            ids = {batch["evidence_id"] for batch in uploads}
            self.assertEqual(ids, {f"FIR/0286/2026-EVE-{i:02d}" for i in range(2, 8)})

            locked_entries = database.get_entries_for_diary_from_mongodb(first["diary_id"])
            self.assertTrue(database.is_closing_entry(locked_entries[-1]))
            later = self.upload_ok(client, case_id, "OTHER",
                                   [("a.txt", b"Later A", "text/plain"), ("b.txt", b"Later B", "text/plain")])
            self.assertNotEqual(later["diary_id"], first["diary_id"])
            self.assertEqual(later["evidences"][0]["evidence_id"], "FIR/0286/2026-EVE-08")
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
            self.assertEqual(failed_pdf["evidences"][0]["evidence_id"], "FIR/0286/2026-EVE-03")
            self.assertEqual(failed_pdf["pdf_status"], "failed")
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
            self.assertTrue(all(result["evidences"] == failed_pdf["evidences"] for result in retried))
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
            self.assertEqual(heif_result["evidence_id"], "FIR/0286/2026-EVE-02")
            other = self.upload_ok(b, b_case, "OTHER", [("note.txt", b"User B", "text/plain")])
            self.assertEqual(first["evidence_id"], other["evidence_id"])
            self.assertNotEqual(first["url"], other["url"])
            evidence = self.db.evidences.find_one({"_id": ObjectId(first["id"])})
            with Image.open(evidence["localPath"] + ".preview.png") as preview:
                self.assertEqual(preview.size, (400, 100))
            path = urlsplit(first["url"]).path
            self.assertEqual(a.get(path).content, heif.getvalue())
            self.assertEqual(b.get(path).status_code, 404)
            self.assertEqual(logged_out.get(path).status_code, 401)
            self.assertEqual(b.get(f"{ROOT}/evidence/{first['evidence_id']}").json()["evidence"]["caseId"], b_case)

            pdf = a.get(f"{ROOT}/download-pdf/{first['diary_id']}").content
            image_sizes = [(asset.image.width, asset.image.height)
                           for page in PdfReader(io.BytesIO(pdf)).pages for asset in page.images]
            self.assertIn((400, 100), image_sizes)
