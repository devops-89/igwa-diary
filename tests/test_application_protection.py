"""
Regression tests: the complainant's application is a source document.

- It is inserted exactly as received, and never generated, paraphrased or completed.
- Paragraph (02) of Diary 01 (case introduction + application) cannot be changed by the
  Progress API, evidence uploads, locking or PDF regeneration.
- Every progress submission is its own paragraph.
"""

import copy
import io
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from urllib.error import URLError

from bson import ObjectId
from PIL import Image
from pypdf import PdfReader

from diary_test_support import IsolatedDiaryTest
from igwa_diary import database
from igwa_diary.generator import CaseDiaryGenerator
from igwa_diary.models import parse_fir_metadata_from_dict

ROOT = "/python/api"
MARKER = "REF7731X"
HEADING = "वादी द्वारा प्रस्तुत मूल लिखित आवेदन का विवरण निम्न प्रकार है :-"
# Text that the removed generator used to invent when no application was sent.
FABRICATED = ("सविनय निवेदन है कि मैं", "सेवा में,\nथाना प्रभारी / थानाध्यक्ष महोदय", "कठोर कानूनी कार्रवाई की जाए")

# Indentation, repeated blank lines, trailing spaces, Hindi + English, markup-like characters.
APPLICATION = (
    "सेवा में,\n"
    "    थानाध्यक्ष महोदय,\n"
    "    कसबा थाना, जिला - पूर्णियाँ।\n"
    "\n\n"
    f"विषय: चोरी के संबंध में। {MARKER}  \n"
    "\n"
    "Sir, my shop was robbed of ₹5,000 & a <phone> on 18-02-2024.\n"
    "    कृपया उचित कार्रवाई की जाए।\n"
    "\n"
    "भवदीय,\n"
    "अजय कुमार"
)


def today():
    return datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%d/%m/%y")


def payload(**extra):
    body = {
        "firNumber": "FIR/0286/2026", "fIRDate": today(), "caseType": "CRIMINAL",
        "policeStation": "कसबा", "district": "पूर्णियाँ", "incidentLocation": "कसबा",
        "complaintName": "अजय कुमार", "legalSection": "BNS 303",
    }
    body.update(extra)
    return body


def pdf_text(content):
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(content)).pages)


def png():
    image = io.BytesIO()
    Image.new("RGB", (100, 60), "green").save(image, "PNG")
    return image.getvalue()


class ApplicationSourceTests(IsolatedDiaryTest):
    """Parsing and generation, without the API."""

    @staticmethod
    def intro(**fields):
        meta = parse_fir_metadata_from_dict(payload(**fields))
        diary = CaseDiaryGenerator().generate_diary_01(meta)
        return meta, diary, diary.entries[1].content

    def test_valid_application_is_inserted_exactly_as_received(self):
        meta, diary, para2 = self.intro(application=APPLICATION)
        self.assertEqual(meta.complaint_text, APPLICATION)
        self.assertIn(HEADING + "\n" + APPLICATION, para2)
        self.assertTrue(para2.startswith("यह कांड वादी अजय कुमार के लिखित आवेदन के आधार पर"))
        self.assertEqual([e.para_number for e in diary.entries], ["(01)", "(02)"])
        for original in ("    थानाध्यक्ष महोदय,", "\n\n\nविषय", f"{MARKER}  \n", "₹5,000 & a <phone>"):
            self.assertIn(original, para2)

    def test_missing_null_empty_and_whitespace_applications_are_not_replaced(self):
        cases = {"missing": {}, "null": {"application": None}, "empty": {"application": ""},
                 "spaces": {"application": "   "}, "blank lines": {"application": "\n\t \r\n  \n"}}
        for name, fields in cases.items():
            with self.subTest(name):
                meta, diary, para2 = self.intro(**fields)
                self.assertEqual(meta.complaint_text, "")
                self.assertNotIn(HEADING, para2)
                self.assertNotIn("मूल लिखित आवेदन", para2)
                for invented in FABRICATED:
                    self.assertNotIn(invented, para2)
                # The case introduction itself stays.
                self.assertTrue(para2.startswith("यह कांड वादी अजय कुमार के लिखित आवेदन के आधार पर"))
                self.assertEqual([e.para_number for e in diary.entries], ["(01)", "(02)"])

    def test_title_and_other_fields_never_become_an_application(self):
        meta, _, para2 = self.intro(title="चोरी का मामला", incidentLocation="बाजार")
        self.assertEqual(meta.complaint_text, "")
        self.assertNotIn("चोरी का मामला", para2)

    def test_markdown_and_html_carry_the_same_application(self):
        from igwa_diary import get_diary_html, get_diary_markdown
        _, diary, _ = self.intro(application=APPLICATION)
        self.assertIn("    थानाध्यक्ष महोदय,", get_diary_html(diary))
        self.assertIn(MARKER, get_diary_markdown(diary))


class ApplicationProtectionTests(IsolatedDiaryTest):
    """End to end through the API (mongomock database, fake Blob, real Chromium)."""

    def create(self, client, **extra):
        result = client.post(ROOT + "/process-fir-payload", json=payload(**extra))
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def entries(self, diary_id):
        return database.get_entries_for_diary_from_mongodb(diary_id)

    def para2(self, diary_id):
        return next(e for e in self.entries(diary_id) if e["paraNumber"] == "(02)")

    def progress(self, client, case_id, text):
        result = client.post(f"{ROOT}/case/{case_id}/progress", json={"progress": text})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    # -- creation ---------------------------------------------------------------------------

    def test_application_is_stored_and_shown_as_received_without_any_ai_call(self):
        with self.client() as client, patch("urllib.request.urlopen", side_effect=URLError("no AI")) as net:
            data = self.create(client, application=APPLICATION)
            net.assert_not_called()
            stored = self.para2(data["diary_id"])["entryText"]
            self.assertEqual(stored["hi"], stored["en"])
            self.assertIn(HEADING + "\n" + APPLICATION, stored["hi"])
            shown = client.get(f"{ROOT}/diary/{data['diary_id']}").json()["entries"][1]["content"]
            self.assertEqual(shown, stored["hi"])
            self.assertEqual(data["case_diary"]["entries"][1]["content"], stored["hi"])
            raw = self.db.cases.find_one({"_id": ObjectId(data["case_id"])})["rawFirMetadata"]
            self.assertEqual(raw["complaint_text"], APPLICATION)

    def test_missing_applications_create_no_application_and_no_heading(self):
        for name, fields in {"missing": {}, "null": {"application": None}, "empty": {"application": ""},
                             "whitespace": {"application": " \n\t "}}.items():
            with self.subTest(name), self.client() as client:
                self.db.client.drop_database(self.db.name)
                data = self.create(client, **fields)
                content = self.para2(data["diary_id"])["entryText"]["hi"]
                self.assertNotIn(HEADING, content)
                for invented in FABRICATED:
                    self.assertNotIn(invented, content)
                self.assertEqual(self.db.cases.find_one()["rawFirMetadata"]["complaint_text"], "")
                self.assertEqual(data["pdf_status"], "current")

    # -- progress is separate ---------------------------------------------------------------

    def test_each_progress_is_its_own_numbered_entry_and_leaves_the_application_untouched(self):
        with self.client() as client:
            data = self.create(client, application=APPLICATION)
            diary_id, case_id = data["diary_id"], data["case_id"]
            before = copy.deepcopy(self.para2(diary_id))

            texts = ["पहला अनुसंधान।", "दूसरा अनुसंधान।", "Third step."]
            results = [self.progress(client, case_id, text) for text in texts]

            self.assertEqual([r["para_number"] for r in results], ["(03)", "(04)", "(05)"])
            self.assertEqual({r["diary_id"] for r in results}, {diary_id})
            self.assertEqual(len({r["entry_id"] for r in results}), 3)
            rows = self.entries(diary_id)
            self.assertEqual([r["paraNumber"] for r in rows], ["(01)", "(02)", "(03)", "(04)", "(05)"])
            self.assertEqual([r["entryText"]["hi"] for r in rows[2:]], texts)
            for row, result in zip(rows[2:], results):
                self.assertEqual(row["activityDate"], result["activity_date"])
                self.assertEqual(row["activityTime"], result["activity_time"])
                self.assertEqual(row["title"], result["title"])
                self.assertEqual(row["history"][0]["action"], "CREATED")
            # Paragraph (02) is byte-for-byte what it was, with no history and no new revision of it.
            self.assertEqual(self.para2(diary_id), before)
            self.assertEqual(before["history"], [])

    def test_progress_without_an_application_does_not_create_one(self):
        with self.client() as client:
            data = self.create(client)
            self.progress(client, data["case_id"], "प्रथम अनुसंधान।")
            rows = self.entries(data["diary_id"])
            self.assertEqual([r["paraNumber"] for r in rows], ["(01)", "(02)", "(03)"])
            self.assertNotIn("प्रथम अनुसंधान", rows[1]["entryText"]["hi"])
            self.assertNotIn(HEADING, rows[1]["entryText"]["hi"])

    def test_progress_response_contract_is_unchanged(self):
        with self.client() as client:
            data = self.create(client, application=APPLICATION)
            result = self.progress(client, data["case_id"], "अनुसंधान।")
            for key in ("success", "message", "entry_id", "diary_id", "case_id", "title", "para_number",
                        "diary_number", "diary_date", "activity_date", "activity_time", "created_at",
                        "pdf_download_url", "download_url", "diary_pdf_url", "pdf_status"):
                self.assertIn(key, result)
            self.assertEqual(result["pdf_status"], "current")

    # -- update / delete --------------------------------------------------------------------

    def test_progress_update_cannot_modify_the_application_or_other_system_paragraphs(self):
        with self.client() as client:
            data = self.create(client, application=APPLICATION)
            diary_id = data["diary_id"]
            opening, intro = self.entries(diary_id)
            before = [copy.deepcopy(opening), copy.deepcopy(intro)]
            for row in (opening, intro):
                for body in ({"description": "बदला हुआ पाठ"}, {"action_location": "x"},
                             {"description": "", "reason": "clear it"}, {"evidence_ids": []}):
                    result = client.put(f"{ROOT}/progress/{row['_id']}", json=body)
                    self.assertEqual(result.status_code, 403, result.text)
                    self.assertIn("protected", result.json()["detail"])
            self.assertEqual(self.entries(diary_id), before)

    def test_progress_entries_remain_editable_and_do_not_touch_the_application(self):
        with self.client() as client:
            data = self.create(client, application=APPLICATION)
            before = copy.deepcopy(self.para2(data["diary_id"]))
            added = self.progress(client, data["case_id"], "पुराना पाठ।")
            result = client.put(f"{ROOT}/progress/{added['entry_id']}",
                                json={"description": "संशोधित पाठ।", "reason": "typo"})
            self.assertEqual(result.status_code, 200, result.text)
            row = next(e for e in self.entries(data["diary_id"]) if str(e["_id"]) == added["entry_id"])
            self.assertEqual(row["entryText"]["hi"], "संशोधित पाठ।")
            self.assertEqual([h["action"] for h in row["history"]], ["CREATED", "UPDATED"])
            self.assertEqual(self.para2(data["diary_id"]), before)

    def test_there_is_no_way_to_delete_entries_or_diaries(self):
        with self.client() as client:
            data = self.create(client, application=APPLICATION)
            before = copy.deepcopy(self.entries(data["diary_id"]))
            added = self.progress(client, data["case_id"], "अनुसंधान।")
            intro = before[1]
            for path in (f"/progress/{intro['_id']}", f"/progress/{added['entry_id']}",
                         f"/diary/{data['diary_id']}/progress", f"/diary/{data['diary_id']}",
                         f"/case/{data['case_id']}"):
                self.assertIn(client.delete(ROOT + path).status_code, (404, 405), path)
            rows = self.entries(data["diary_id"])
            self.assertEqual(rows[:2], before)
            self.assertEqual(len(rows), 3)

    # -- evidence, locking, PDFs ------------------------------------------------------------

    def test_application_survives_evidence_progress_lock_and_pdf_regeneration(self):
        with self.client() as client:
            data = self.create(client, application=APPLICATION)
            diary_id, case_id = data["diary_id"], data["case_id"]
            original = self.para2(diary_id)["entryText"]["hi"]

            self.progress(client, case_id, "प्रथम अनुसंधान।")
            upload = client.post(
                f"{ROOT}/{case_id}/evidence/upload",
                data={"description": "scene", "evidence_category": "PHOTOGRAPH"},
                files={"files": ("scene.png", png(), "image/png")},
            )
            self.assertEqual(upload.status_code, 200, upload.text)
            self.progress(client, case_id, "द्वितीय अनुसंधान।")
            self.assertEqual(self.para2(diary_id)["entryText"]["hi"], original)
            self.assertEqual(self.para2(diary_id)["history"], [])

            self.assertEqual(client.post(f"{ROOT}/diary/{diary_id}/lock", json={}).status_code, 200)
            locked = [copy.deepcopy(e) for e in self.entries(diary_id)]
            self.assertEqual(locked[1]["entryText"]["hi"], original)
            self.assertEqual([e["paraNumber"] for e in locked], ["(01)", "(02)", "(03)", "(04)", "(05)", "(06)"])
            self.assertTrue(locked[-1]["history"][0]["action"] == "CREATED_ON_LOCK")

            # Individual PDF, regenerated PDFs and the cumulative PDF all show it exactly once.
            individual = pdf_text(client.get(f"{ROOT}/download-pdf/{diary_id}").content)
            self.assertEqual(individual.count(MARKER), 1)
            self.assertIn("5,000", individual)
            self.assertEqual(client.post(f"{ROOT}/diary/{diary_id}/sync-pdf").status_code, 200)

            # Work after the lock goes to Diary 02 and does not carry the application there.
            later = self.progress(client, case_id, "लॉक के बाद का अनुसंधान।")
            self.assertNotEqual(later["diary_id"], diary_id)
            self.assertEqual(later["para_number"], "(07)")
            later_entries = self.entries(later["diary_id"])
            self.assertEqual([e["paraNumber"] for e in later_entries], ["(07)"])
            self.assertEqual(later_entries[0]["entryText"]["hi"], "लॉक के बाद का अनुसंधान।")
            cumulative = pdf_text(client.get(f"{ROOT}/case/{case_id}/complete-diary/pdf").content)
            self.assertEqual(cumulative.count(MARKER), 1)
            diary2 = pdf_text(client.get(f"{ROOT}/download-pdf/{later['diary_id']}").content)
            self.assertNotIn(MARKER, diary2)
            self.assertEqual(self.entries(diary_id), locked)

            complete = client.get(f"{ROOT}/case/{case_id}/complete-diary").json()
            self.assertEqual(complete["diaries"][0]["entries"][1]["content"], original)
            self.assertEqual(sum(MARKER in e["content"] for d in complete["diaries"] for e in d["entries"]), 1)

    def test_locked_diary_cannot_be_changed_through_any_progress_operation(self):
        with self.client() as client:
            data = self.create(client, application=APPLICATION)
            diary_id, case_id = data["diary_id"], data["case_id"]
            added = self.progress(client, case_id, "अनुसंधान।")
            self.assertEqual(client.post(f"{ROOT}/diary/{diary_id}/lock", json={}).status_code, 200)
            locked = copy.deepcopy(self.entries(diary_id))
            intro = locked[1]
            for entry_id in (intro["_id"], added["entry_id"]):
                self.assertEqual(client.put(f"{ROOT}/progress/{entry_id}", json={"description": "x"}).status_code, 403)
            self.assertEqual(client.post(f"{ROOT}/diary/{diary_id}/lock", json={}).status_code, 400)
            self.progress(client, case_id, "नया अनुसंधान।")
            self.assertEqual(self.entries(diary_id), locked)

    def test_repeating_the_fir_does_not_replace_the_application(self):
        with self.client() as client:
            first = self.create(client, application=APPLICATION)
            second = self.create(client, application="कोई दूसरा आवेदन")
            self.assertTrue(second["diary_reused"])
            self.assertEqual(second["diary_id"], first["diary_id"])
            self.assertIn(APPLICATION, self.para2(first["diary_id"])["entryText"]["hi"])
            self.assertNotIn("दूसरा आवेदन", self.para2(first["diary_id"])["entryText"]["hi"])

    # -- existing records -------------------------------------------------------------------

    def test_existing_diary_with_progress_merged_into_paragraph_02_is_left_alone(self):
        """Backward compatibility: a diary written by the old consolidation behaviour."""
        with self.client() as client:
            data = self.create(client, application=APPLICATION)
            diary_id, case_id = data["diary_id"], data["case_id"]
            legacy_text = self.para2(diary_id)["entryText"]["hi"] + "\n\n[पुराना] मिला हुआ अनुसंधान (समय: 10:00:00)"
            self.db.case_diary_entries.update_one(
                {"_id": self.para2(diary_id)["_id"]},
                {"$set": {"entryText": {"en": legacy_text, "hi": legacy_text, "org": legacy_text}},
                 "$push": {"history": {"action": "CONSOLIDATED_UPDATE", "appendedText": "x"}}},
            )
            self.db.case_diaries.update_one({"_id": ObjectId(diary_id)}, {"$inc": {"contentRevision": 1}})
            legacy = copy.deepcopy(self.para2(diary_id))

            # Readable, renderable and still protected.
            self.assertEqual(client.get(f"{ROOT}/diary/{diary_id}/progress").status_code, 200)
            self.assertIn("मिला हुआ अनुसंधान", client.get(f"{ROOT}/diary/{diary_id}").json()["entries"][1]["content"])
            self.assertEqual(client.post(f"{ROOT}/diary/{diary_id}/sync-pdf").status_code, 200)
            self.assertEqual(client.get(f"{ROOT}/download-pdf/{diary_id}").status_code, 200)
            self.assertEqual(client.put(f"{ROOT}/progress/{legacy['_id']}", json={"description": "x"}).status_code, 403)

            # New progress is separate; nothing rewrites or "repairs" the merged record.
            result = self.progress(client, case_id, "नया अनुसंधान।")
            self.assertEqual(result["para_number"], "(03)")
            self.assertEqual(self.para2(diary_id), legacy)

    def test_is_progress_entry_recognises_only_progress(self):
        with self.client() as client:
            data = self.create(client, application=APPLICATION)
            self.progress(client, data["case_id"], "अनुसंधान।")
            self.assertEqual([database.is_progress_entry(e) for e in self.entries(data["diary_id"])],
                             [False, False, True])
        self.assertFalse(database.is_progress_entry({"evidenceUpload": True, "history": [{"action": "CREATED"}]}))
        self.assertFalse(database.is_progress_entry({"history": []}))
        self.assertFalse(database.is_progress_entry({}))


if __name__ == "__main__":
    unittest.main()
