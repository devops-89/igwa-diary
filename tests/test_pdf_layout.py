"""
Form 120A layout and publication checks on real rendered PDFs.

They need a Chromium-based browser, run offline and use synthetic content only.
"""

import base64
import io
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pymupdf
from bson import ObjectId
from PIL import Image

from diary_test_support import IsolatedDiaryTest, USER_A
from igwa_diary.formatters import pdf_formatter
from igwa_diary.formatters.pdf_formatter import PdfRenderError, format_complete_case_diary_to_pdf
from igwa_diary.models import CaseDiary, CaseDiaryEntry


ROOT = "/python/api"
# Reference geometry in points.
LEFT, DIVIDER, RIGHT, BOTTOM, HEAD_HEIGHT = 9.9, 122.3, 586.5, 838.5, 46.9


def png(width, height):
    out = io.BytesIO()
    Image.new("RGB", (width, height), (30, 135, 190)).save(out, "PNG")
    return out.getvalue()


def diary(entries, **changes):
    values = dict(district="पूर्णियाँ", police_station="कसबा", fir_number="TEST-1/26", fir_date="01/12/26",
                  acts_and_sections="BNS 303", investigating_officer_name="परीक्षण", entries=entries,
                  investigating_officer_rank="पु०अ०नि०")
    values.update(changes)
    return CaseDiary(**values)


def paragraph(number, text="जांच जारी है।", **changes):
    return CaseDiaryEntry(para_number=f"({number:02d})", content=text, **changes)


class FormLayoutTests(IsolatedDiaryTest):
    def assert_form(self, data):
        """Every page is A4 with the same frame, and nothing leaves its column."""
        document = pymupdf.open(stream=data, filetype="pdf")
        for page in document:
            self.assertAlmostEqual(page.rect.width, 595, delta=1)
            self.assertAlmostEqual(page.rect.height, 841.9, delta=1)
            lines = [d["rect"] for d in page.get_drawings() if d["type"] == "s"]
            vertical = sorted(round(r.x0, 1) for r in lines if r.width < 1 < r.height)
            self.assertEqual(vertical, [LEFT, DIVIDER, RIGHT])
            horizontal = sorted(round(r.y0, 1) for r in lines if r.height < 1 < r.width)
            self.assertEqual(len(horizontal), 3)
            top, head_bottom, bottom = horizontal
            self.assertGreaterEqual(top, 113)
            self.assertAlmostEqual(head_bottom - top, HEAD_HEIGHT, delta=0.2)
            self.assertAlmostEqual(bottom, BOTTOM, delta=0.2)
            for x0, y0, x1, y1, text, *_ in page.get_text("words"):
                self.assertLessEqual(x1, RIGHT + 0.5, text)
                self.assertGreaterEqual(x0, LEFT, text)
                self.assertLessEqual(y1, BOTTOM + 0.5, text)
                if y0 > head_bottom:
                    self.assertTrue(x1 <= DIVIDER or x0 >= DIVIDER, f"{text!r} crosses the column divider")
            labels = sorted((l["bbox"] for b in page.get_text("dict")["blocks"] if b["type"] == 0 for l in b["lines"]
                             if l["bbox"][2] <= DIVIDER and l["bbox"][1] > head_bottom), key=lambda box: box[1])
            for above, below in zip(labels, labels[1:]):  # glyph boxes of adjacent lines may touch slightly
                self.assertGreater(below[1] - above[1], 9, "left-column labels overlap")
            for image in page.get_image_info():
                x0, y0, x1, y1 = image["bbox"]
                self.assertTrue(DIVIDER < x0 and x1 < RIGHT and head_bottom < y0 and y1 < BOTTOM, image["bbox"])
                self.assertAlmostEqual((x1 - x0) / (y1 - y0), image["width"] / image["height"], delta=0.02)
            self.assertNotIn("Nirmala", str(page.get_fonts()))
        return document

    def paragraph_numbers(self, document):
        """Numbers in reading order; each must have content below it on the same page."""
        found = []
        for page in document:
            words = page.get_text("words")
            for x0, y0, x1, y1, text, *_ in words:
                if x0 > DIVIDER and re.fullmatch(r"\(\d\d\)", text) and abs((x0 + x1) / 2 - 353) < 3:
                    found.append(int(text.strip("()")))
                    below = [w for w in words if w[0] > DIVIDER and w[1] > y1]
                    pictures = [i for i in page.get_image_info() if i["bbox"][1] > y1]
                    self.assertTrue(below or pictures, f"{text} is alone at the bottom of a page")
        return found

    def test_long_text_continues_without_loss_across_pages(self):
        tokens = [f"W{i:04d}" for i in range(1400)]
        text = "\n\n".join(" जांच ".join(tokens[i:i + 100]) for i in range(0, len(tokens), 100))
        unbroken = "Z" * 9000
        data = format_complete_case_diary_to_pdf([diary(
            [paragraph(1), paragraph(2, text, action_location="अवलोकन " * 12), paragraph(3, unbroken),
             *[paragraph(n) for n in range(4, 30)]],
        )])
        document = self.assert_form(data)
        self.assertGreater(document.page_count, 3)
        printed = "".join(page.get_text() for page in document)
        self.assertEqual(re.findall(r"W\d{4}", printed), tokens)
        self.assertEqual(printed.count("Z"), len(unbroken))
        self.assertEqual(self.paragraph_numbers(document), list(range(1, 30)))
        for page in document:
            self.assertIn("TEST-1/26", page.get_text())  # the header repeats on every page

    def test_long_final_progress_uses_space_above_each_bottom_border(self):
        tokens = [f"P{i:04d}" for i in range(900)]
        data = format_complete_case_diary_to_pdf([diary([
            paragraph(1, "आवेदन FIR-END"),
            paragraph(2, " जाँच ".join(tokens), progress_date="02-02-2024"),
        ])])
        document = self.assert_form(data)
        self.assertGreater(len(document), 2)
        self.assertIn("P0000", document[0].get_text())
        for index in range(len(document) - 1):
            page = document[index]
            self.assertNotIn("समर्पित", page.get_text())
            # Allow the border padding and a wrapped line, but no signature-sized gap.
            self.assertLess(BOTTOM - max(w[3] for w in page.get_text("words")), 30)
        printed = "".join(page.get_text() for page in document)
        self.assertEqual(re.findall(r"P\d{4}", printed), tokens)
        self.assertEqual(printed.count("समर्पित"), 1)
        self.assertLess(printed.index(tokens[-1]), printed.index("समर्पित"))

    def test_diaries_start_on_new_pages_and_images_stay_in_their_column(self):
        sizes = [(1200, 600), (800, 1200), (60, 40), (1200, 1200), (300, 1200)]
        entries = [paragraph(1)]
        for number, size in enumerate(sizes, 2):
            import base64
            source = "data:image/png;base64," + base64.b64encode(png(*size)).decode()
            entries.append(paragraph(number, images=[source]))
        data = format_complete_case_diary_to_pdf([
            diary(entries),
            diary([paragraph(7)], diary_number="02", supplement_label="पूरक -02"),
        ])
        document = self.assert_form(data)
        pictures = [info for page in document for info in page.get_image_info()]
        self.assertEqual([(info["width"], info["height"]) for info in pictures], sizes)
        small = pictures[2]["bbox"]
        self.assertAlmostEqual(small[2] - small[0], 45, delta=0.5)  # never enlarged: 60 px = 45 pt
        large = pictures[1]["bbox"]
        self.assertGreater(large[3] - large[1], 480)  # portrait evidence uses most of a page
        self.assertEqual(self.paragraph_numbers(document), list(range(1, 8)))
        self.assertIn("02", document[-1].get_text())
        self.assertNotIn("(06)", document[-1].get_text())
        self.assertIn("घटना की तिथि और स्थान-", document[-1].get_text())
        self.assertIn("धारा-", document[-1].get_text())

    def test_iso_dates_normalize_to_police_format_in_pdf(self):
        data = format_complete_case_diary_to_pdf([diary(
            [paragraph(1, date="2025-03-22", time="14:10", action_location="प्राथमिकी")],
            fir_date="2025-03-22", incident_date="2025-03-21", submission_date="2025-03-22",
        )])
        document = self.assert_form(data)
        text = document[0].get_text()
        self.assertIn("22/03/25", text)
        self.assertIn("21/03/25", text)
        self.assertIn("समय- 14:10 बजे", text)
        self.assertNotIn("2025-03-22", text)

    def test_very_long_case_details_stay_inside_the_header(self):
        long = "बहुत लंबा विवरण " * 25
        data = format_complete_case_diary_to_pdf([diary(
            [paragraph(1)], police_station=long, incident_place=long, acts_and_sections=long,
        )])
        document = self.assert_form(data)
        page = document[0]
        top = min(d["rect"].y0 for d in page.get_drawings() if d["type"] == "s")
        self.assertGreater(top, 120)

    def test_render_failures_are_reported(self):
        broken = diary([paragraph(1, images=["data:image/png;base64,bm90IGFuIGltYWdl"])])
        with self.assertRaisesRegex(PdfRenderError, "image could not be loaded"):
            format_complete_case_diary_to_pdf([broken])
        with patch.object(pdf_formatter, "_find_browser_binary", return_value=None), \
                self.assertRaisesRegex(PdfRenderError, "No Chromium"):
            format_complete_case_diary_to_pdf([diary([paragraph(1)])])
        with patch.dict("os.environ", {"PDF_RENDER_TIMEOUT": "0.01"}), \
                self.assertRaisesRegex(PdfRenderError, "did not finish"):
            format_complete_case_diary_to_pdf([diary([paragraph(1)])])


class PublicationTests(IsolatedDiaryTest):
    def create(self, client, fir_number="FIR/0286/2026"):
        today = datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%d/%m/%y")
        return client.post(ROOT + "/process-fir-payload", json={
            "firNumber": fir_number, "fIRDate": today, "policeStation": "कसबा", "district": "पूर्णियाँ",
            "complaintName": "परीक्षण", "legalSection": "BNS 303",
        })

    def upload_photo(self, client, case_id, name="scene.png"):
        return client.post(f"{ROOT}/{case_id}/evidence/upload", data={"evidence_category": "PHOTOGRAPH"},
                           files={"files": (name, png(640, 480), "image/png")})

    def pages(self, data):
        return [page.read_contents() for page in pymupdf.open(stream=data, filetype="pdf")]

    def test_open_fir_reflows_across_dates_until_lock(self):
        with self.client() as client, patch("igwa_diary.llm_client.generate_progress_title", return_value="जाँच"):
            case = client.post(ROOT + "/process-fir-payload", json={
                "firNumber": "124/24", "fIRDate": "01/02/24", "diaryDate": "01/02/24", "policeStation": "कसबा",
                "district": "पूर्णियाँ", "complaintName": "अजय", "legalSection": "BNS 303",
                "application": "महोदय, घटना की जाँच करने की कृपा करें। " * 7 + "FIR-END",
            }).json()
            first, case_id = case["diary_id"], case["case_id"]
            url = f"{ROOT}/case/{case_id}/progress"
            for number, endpoint, fields in [
                (2, url, {"progress": "बयान FIRST", "progress_date": "02-02-2024"}),
                (3, f"{ROOT}/diary/{first}/progress", {"progress": "निरीक्षण SECOND"}),
            ]:
                result = client.post(endpoint, json=fields).json()
                self.assertEqual(result["diary_id"], first)
                self.assertEqual(result["para_number"], f"(0{number})")
                self.assertEqual(result["diary_date"], "01/02/24")
                doc = pymupdf.open(stream=self.blobs[result["pdf_download_url"]], filetype="pdf")
                self.assertEqual(len(doc), 1)
                text = doc[0].get_text()
                self.assertIn("02-02-2024", text)
                self.assertLess(text.index("FIR-END"), text.index("FIRST"))
                self.assertEqual(text.count("समर्पित"), 1)
                self.assertLess(text.index(fields["progress"].split()[-1]), text.index("समर्पित"))

            photo = client.post(f"{ROOT}/{case_id}/evidence/upload", data={"evidence_category": "PHOTOGRAPH"},
                                files={"files": ("small.png", png(160, 100), "image/png")}).json()
            self.assertEqual(photo["diary_id"], first)
            doc = pymupdf.open(stream=self.blobs[photo["pdf_download_url"]], filetype="pdf")
            self.assertEqual(len(doc), 1)
            self.assertTrue(doc[0].get_image_info())
            locked = client.post(f"{ROOT}/diary/{first}/lock", json={}).json()
            final = self.pages(self.blobs[locked["diary_pdf_url"]])
            later = client.post(url, json={"progress": "AFTER", "progress_date": "02-02-2024"}).json()
            self.assertEqual(later["diary_number"], "02")
            cumulative = self.pages(self.blobs[later["pdf_download_url"]])
            self.assertEqual(cumulative[:-1], final)

    def test_renderer_failure_saves_the_case_and_retry_publishes_it(self):
        with self.client() as client:
            with patch.object(pdf_formatter, "_find_browser_binary", return_value=None):
                created = self.create(client)
                self.assertEqual(created.status_code, 200, created.text)
                body = created.json()
                self.assertEqual((body["pdf_status"], body["pdf_error"]), ("failed", "PDF generation failed."))
                self.assertNotIn("pdf_base64", body)
                self.assertIsNone(body["pdf_download_url"])
                self.assertFalse(self.blobs)
                reused = self.create(client).json()
                self.assertEqual(reused["diary_id"], body["diary_id"])
                self.assertNotIn("pdf_base64", reused)
                self.assertEqual(client.get(f"{ROOT}/download-pdf/{body['diary_id']}").status_code, 503)
                self.assertEqual(client.get(f"{ROOT}/case/{body['case_id']}/complete-diary/pdf").status_code, 503)
                self.assertEqual(client.post(body["retry_pdf_url"]).status_code, 502)
            retried = client.post(body["retry_pdf_url"])
            self.assertEqual(retried.json()["pdf_status"], "current", retried.text)
            self.assertEqual(len(self.blobs), 2)

    def test_missing_evidence_preview_publishes_nothing_until_restored(self):
        with self.client() as client:
            case = self.create(client).json()
            published = dict(self.blobs)
            with patch("igwa_diary.database.open", side_effect=OSError("unreadable"), create=True):
                failed = self.upload_photo(client, case["case_id"])
            self.assertEqual(failed.status_code, 502, failed.text)
            self.assertEqual(self.blobs, published)
            self.assertEqual(client.post(failed.json()["retry_pdf_url"]).json()["pdf_status"], "current")

    def test_locked_diary_pages_are_reused_unchanged(self):
        with self.client() as client:
            case = self.create(client).json()
            case_id, first = case["case_id"], case["diary_id"]
            self.assertEqual(self.upload_photo(client, case_id).status_code, 200)
            locked = client.post(f"{ROOT}/diary/{first}/lock", json={}).json()
            self.assertEqual(locked["pdf_status"], "current", locked)
            final = self.blobs[locked["diary_pdf_url"]]
            self.assertEqual(self.pages(self.blobs[locked["pdf_download_url"]]), self.pages(final))
            entries = list(self.db.case_diary_entries.find({"caseDiaryId": first}))

            # Even a changed template or renderer must not touch the finalized pages.
            later = self.upload_photo(client, case_id, "later.png").json()
            self.assertNotEqual(later["diary_id"], first)
            cumulative = self.pages(self.blobs[later["pdf_download_url"]])
            self.assertEqual(cumulative[:len(self.pages(final))], self.pages(final))
            self.assertEqual(len(cumulative), len(self.pages(final)) + len(self.pages(self.blobs[later["diary_pdf_url"]])))
            self.assertEqual(entries, list(self.db.case_diary_entries.find({"caseDiaryId": first})))
            stored = self.db.case_diaries.find_one({"_id": ObjectId(first)})
            self.assertEqual(stored["pdfUrl"], locked["diary_pdf_url"])
            self.assertEqual(client.post(f"{ROOT}/diary/{first}/sync-pdf").json()["diary_pdf_url"],
                             locked["diary_pdf_url"])
            self.assertEqual(client.get(f"{ROOT}/download-pdf/{first}").content, final)
            on_demand = client.get(f"{ROOT}/case/{case_id}/complete-diary/pdf").content
            self.assertEqual(self.pages(on_demand)[:len(self.pages(final))], self.pages(final))

            links = [link["uri"] for page in pymupdf.open(stream=self.blobs[later["pdf_download_url"]], filetype="pdf")
                     for link in page.get_links() if link.get("uri")]
            self.assertEqual(sorted(set(links)), sorted(e["url"] for e in self.db.evidences.find()))

            # An unreadable final file stops publication; it is never silently re-rendered.
            del self.blobs[locked["diary_pdf_url"]]
            failed = self.upload_photo(client, case_id, "third.png")
            self.assertEqual(failed.status_code, 502, failed.text)
            self.assertEqual(self.db.cases.find_one({"_id": ObjectId(case_id)})["casePdfUrl"], later["pdf_download_url"])

    def test_lock_without_officer_keeps_the_case_officer(self):
        with self.client() as client:
            case = self.create(client).json()
            self.assertEqual(client.post(f"{ROOT}/diary/{case['diary_id']}/lock").status_code, 200)
            text = "".join(p.get_text() for p in pymupdf.open(
                stream=client.get(f"{ROOT}/download-pdf/{case['diary_id']}").content, filetype="pdf"))
            stored = self.db.case_diaries.find_one({"_id": ObjectId(case["diary_id"])})
            self.assertEqual(stored["lockingSignature"]["officerName"], "अनुसंधानकर्ता")
            self.assertNotIn("(अनुसंधानकर्ता)", text)

    def test_lock_uses_officer_profile_and_actual_ist_date_in_pdf(self):
        with self.client() as client:
            case = self.create(client).json()
            diary_id = case["diary_id"]
            self.db.users.insert_one({
                "_id": ObjectId(USER_A),
                "firstName": {"hi": "सुनील", "org": "Original", "en": "English"},
                "lastName": {"hi": " ", "org": "कुमार", "en": "Kumar"},
            })
            self.db.user_profiles.insert_one({
                "userId": ObjectId(USER_A), "rank": {"hi": "निरीक्षक", "en": "Inspector"},
            })
            self.db.case_diaries.update_one({"_id": ObjectId(diary_id)}, {"$set": {"diaryDate": "01/01/20"}})
            locked = client.post(f"{ROOT}/diary/{diary_id}/lock", json={"signature_data": "test-signature"})
            self.assertEqual(locked.status_code, 200, locked.text)
            body = locked.json()
            self.assertEqual(body["locking_signature"]["officerId"], USER_A)
            self.assertEqual(body["locking_signature"]["officerName"], "सुनील कुमार")
            self.assertEqual(body["locking_signature"]["officerRank"], "निरीक्षक")
            self.assertEqual(body["locking_signature"]["signatureData"], "test-signature")
            self.assertEqual(body["pdf_status"], "current")
            locked_at = datetime.fromisoformat(body["locked_at"]).replace(tzinfo=timezone.utc)
            date = locked_at.astimezone(timezone(timedelta(hours=5, minutes=30))).strftime("%d/%m/%y")
            pdf = client.get(f"{ROOT}/download-pdf/{diary_id}")
            self.assertEqual(pdf.status_code, 200)
            with pymupdf.open(stream=pdf.content, filetype="pdf") as document:
                text = "\n".join(" ".join(line.split()) for line in document[-1].get_text().splitlines())
            self.assertIn(f"समर्पित\nसुनील कुमार\n{date}\nनिरीक्षक\nकसबा", text)
            schema = client.get("/openapi.json").json()
            self.assertEqual(set(schema["components"]["schemas"]["ConversationLockRequest"]["properties"]),
                             {"signature_data", "conversation_id"})

    def test_lock_renders_png_signature_and_omits_empty_signature_space(self):
        encoded = base64.b64encode(png(111, 37)).decode()
        with self.client() as client:
            self.db.users.insert_one({"_id": ObjectId(USER_A), "firstName": {"hi": "सुनील"},
                                      "lastName": {"hi": "कुमार"}})
            gaps = []
            for index, value in enumerate((encoded, "data:image/png;base64," + encoded, None), 1):
                with self.subTest(format=index):
                    case = self.create(client, f"FIR/SIG{index}/2026").json()
                    diary_id = case["diary_id"]
                    request = {"json": {"signature_data": value}} if value else {}
                    locked = client.post(f"{ROOT}/diary/{diary_id}/lock", **request)
                    self.assertEqual(locked.status_code, 200, locked.text)
                    body = locked.json()
                    self.assertEqual(body["pdf_status"], "current")
                    self.assertEqual(body["locking_signature"]["signatureData"], value or "")
                    self.assertNotIn("base64", body["locking_signature"])
                    downloaded = client.get(f"{ROOT}/download-pdf/{diary_id}")
                    self.assertEqual(downloaded.content, self.blobs[body["diary_pdf_url"]])
                    with pymupdf.open(stream=downloaded.content, filetype="pdf") as pdf:
                        page = pdf[-1]
                        words = page.get_text("words")
                        heading = pymupdf.Rect(next(w[:4] for w in reversed(words) if w[4] == "समर्पित"))
                        name = pymupdf.Rect(next(w[:4] for w in reversed(words) if w[4] == "सुनील"))
                        images = page.get_image_info()
                        gaps.append(name.y0 - heading.y1)
                        if value:
                            self.assertEqual(len(images), 1)
                            image = images[0]
                            self.assertEqual((image["width"], image["height"]), (111, 37))
                            left, top, right, bottom = image["bbox"]
                            self.assertGreater(left, DIVIDER)
                            self.assertLess(right, RIGHT)
                            self.assertLessEqual(heading.y1, top)
                            self.assertLessEqual(bottom, name.y0)
                        else:
                            self.assertFalse(images)
            self.assertLess(gaps[2], min(gaps[:2]))


if __name__ == "__main__":
    import unittest

    unittest.main()
