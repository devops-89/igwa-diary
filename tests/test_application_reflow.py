"""
Regression tests: the application is re-wrapped to the column width in the PDF only.

OCR leaves a hard line break at the end of every scanned line. The PDF replaces the breaks inside
running paragraphs with spaces (deterministic rules, no AI), keeps the structural ones, and never
changes the stored application or any other paragraph.
"""

import re
import textwrap
import unittest
from collections import Counter
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pymupdf
from bson import ObjectId

from diary_test_support import IsolatedDiaryTest
from igwa_diary import application_text, database, get_diary_pdf
from igwa_diary.application_text import reflow_application, reflow_in_content
from igwa_diary.formatters.html_formatter import _with_reflowed_application
from igwa_diary.generator import CaseDiaryGenerator
from igwa_diary.models import CaseDiary, CaseDiaryEntry, parse_fir_metadata_from_dict

ROOT = "/python/api"
HEADING = "वादी द्वारा प्रस्तुत मूल लिखित आवेदन का विवरण निम्न प्रकार है :-"


def squash(text):
    """Everything except whitespace: reflow may only change whitespace."""
    return "".join(text.split())


def ocr_application(words=150):
    """An English OCR-style application: structural lines, a 44-column wrapped body, a signature."""
    body = " ".join(f"w{i:03d}" for i in range(words)) + "."
    return "\n".join(
        ["To,", "The Station House Officer,", "Kasba Police Station, Purnia.", "",
         "Subject: Theft of motorcycle.", "", "Respected Sir,"]
        + textwrap.wrap(body, 44)
        + ["", "Yours faithfully,", "Ajay Kumar", "Mobile: 9876543210"]
    )


def hindi_application():
    body = "\n".join(
        f"मैंने दिनांक 18-02-2024 को\nरात्रि 09:30 बजे\nअजय कुमार के साथ\n"
        f"घटनास्थल पर जाकर\nCCTV रिकॉर्ड संख्या H{i:03d}\nकी जाँच की।"
        for i in range(36)
    )
    return ("सेवा में,\nथानाध्यक्ष महोदय,\nकसबा थाना, पूर्णियाँ।\n\nविषय: चोरी के संबंध में।\nमहोदय,\n"
            + body + "\n\nभवदीय,\nअजय कुमार\nमोबाइल: 9876543210")


def words_in(data):
    return [w.strip(".,") for page in pymupdf.open(stream=data, filetype="pdf")
            for w in page.get_text("text").split() if re.fullmatch(r"w\d{3,4}\W?", w)]


def line_count(data):
    return sum(len({round(w[1]) for w in page.get_text("words")})
               for page in pymupdf.open(stream=data, filetype="pdf"))


def right_edge(data):
    """Right-most point of the application's body words (not of the page header)."""
    return max(w[2] for page in pymupdf.open(stream=data, filetype="pdf") for w in page.get_text("words")
               if re.fullmatch(r"w\d{3,4}\W?", w[4]))


def render(application, reflow=True):
    meta = parse_fir_metadata_from_dict({
        "firNumber": "74/24", "policeStation": "कसबा", "district": "पूर्णियाँ", "fIRDate": "22/02/24",
        "complaintName": "अजय कुमार", "legalSection": "BNS 303(2)", "application": application})
    diary = CaseDiaryGenerator().generate_diary_01(meta)
    if reflow:
        return get_diary_pdf(diary)
    with patch.object(application_text, "reflow_application", side_effect=lambda text: text):
        return get_diary_pdf(diary)


class ReflowRuleTests(unittest.TestCase):
    def test_short_fragments_survive_mixed_ocr_line_lengths(self):
        sample = hindi_application() + "\n\n" + "लंबा विवरण " * 25 + "।"
        result = self.assertOnlyWhitespaceChanged(sample)
        self.assertIn("महोदय,\nमैंने दिनांक 18-02-2024 को रात्रि 09:30 बजे अजय कुमार के साथ "
                      "घटनास्थल पर जाकर CCTV रिकॉर्ड संख्या H000 की जाँच की।", result)
        self.assertIn("\n\nभवदीय,\nअजय कुमार\nमोबाइल: 9876543210", result)
        self.assertIn("सेवा में,\nथानाध्यक्ष महोदय,\nकसबा थाना, पूर्णियाँ।", result)
        self.assertIn("H000 की जाँच की। मैंने दिनांक", result)

    def assertOnlyWhitespaceChanged(self, original):
        result = reflow_application(original)
        self.assertEqual(squash(result), squash(original))
        self.assertEqual(result.split(), original.split())
        return result

    def test_ocr_short_lines_become_one_paragraph(self):
        original = ("I am the owner of a shop in the main market of the\n"
                    "town and last night an unknown person broke the\n"
                    "lock and stole goods from inside the shop. I\n"
                    "request you to register the case.")
        result = self.assertOnlyWhitespaceChanged(original)
        self.assertEqual(result, original.replace("\n", " "))

    def test_hindi_ocr_lines_are_joined_with_structure_kept(self):
        original = (
            "सेवा में,\nथानाध्यक्ष महोदय,\nकसबा थाना, जिला - पूर्णियाँ।\n\n"
            "विषय: मोटरसाइकिल चोरी के संबंध में।\n\n"
            "महाशय,\n"
            "    सविनय निवेदन है कि मैं अजय कुमार पिता स्व० रामलाल\n"
            "यादव ग्राम बसंतपुर थाना कसबा जिला पूर्णियाँ का स्थायी\n"
            "निवासी हूँ। दिनांक 18-02-2024 को रात्रि करीब 09:30 बजे\n"
            "मैंने अपनी मोटरसाइकिल अपने घर के दरवाजे पर खड़ी की थी।\n\n"
            "भवदीय,\nअजय कुमार\nमोबाइल: 9876543210")
        result = self.assertOnlyWhitespaceChanged(original)
        self.assertEqual(result, (
            "सेवा में,\nथानाध्यक्ष महोदय,\nकसबा थाना, जिला - पूर्णियाँ।\n\n"
            "विषय: मोटरसाइकिल चोरी के संबंध में।\n\n"
            "महाशय,\n"
            "    सविनय निवेदन है कि मैं अजय कुमार पिता स्व० रामलाल यादव ग्राम बसंतपुर थाना कसबा जिला पूर्णियाँ "
            "का स्थायी निवासी हूँ। दिनांक 18-02-2024 को रात्रि करीब 09:30 बजे मैंने अपनी मोटरसाइकिल अपने घर के "
            "दरवाजे पर खड़ी की थी।\n\n"
            "भवदीय,\nअजय कुमार\nमोबाइल: 9876543210"))

    def test_wrapped_english_to_is_not_taken_for_a_salutation(self):
        original = ("I suspect that the motorcycle was stolen by some\n"
                    "unknown persons during the night and I request you\n"
                    "to kindly register the case and take legal action\n"
                    "as per the law.")
        self.assertEqual(self.assertOnlyWhitespaceChanged(original), original.replace("\n", " "))

    def test_paragraph_breaks_are_preserved(self):
        original = "A" * 40 + " one\n" + "B" * 40 + " two.\n\n\n" + "C" * 40 + " three\n" + "D" * 40 + " four."
        result = self.assertOnlyWhitespaceChanged(original)
        self.assertEqual(result.count("\n\n\n"), 1)
        self.assertEqual(result, f"{'A' * 40} one {'B' * 40} two.\n\n\n{'C' * 40} three {'D' * 40} four.")

    def test_numbered_lists_subject_address_and_signature_lines_are_kept(self):
        original = (
            "To,\nThe Station House Officer,\nKasba Police Station\n"
            "Subject: Request to register a case of theft\n"
            "Respected Sir,\n"
            "I request you to take the following action in this matter without any further delay\n"
            "1. Register my complaint as an FIR in the police station\n"
            "2. Examine the CCTV footage of the market near my house\n"
            "(3) Recover my motorcycle as soon as possible from the thieves\n"
            "क) पहला बिंदु जो बहुत महत्वपूर्ण है और जिसे दर्ज किया जाना है\n"
            "Yours faithfully,\nAjay Kumar\nDate: 22/02/2024\nPlace: Purnia")
        result = self.assertOnlyWhitespaceChanged(original)
        self.assertEqual(result, original)

    def test_lines_ending_a_sentence_or_with_a_hyphen_are_kept(self):
        base = "x" * 50
        for end in ("।", ".", "?", "!", ":", ";", "-"):
            with self.subTest(end=end):
                original = f"{base}{end}\n{base}\n{base} end"
                self.assertEqual(reflow_application(original), f"{base}{end}\n{base} {base} end")

    def test_indented_lines_start_a_new_paragraph(self):
        original = ("y" * 50 + "\n" + "y" * 50 + "\n" + "    " + "z" * 50 + "\n" + "z" * 50)
        self.assertEqual(reflow_application(original).count("\n"), 1)

    def test_in_doubt_the_text_is_left_alone(self):
        self.assertEqual(reflow_application("short\nlines\nonly"), "short\nlines\nonly")      # no body lines
        typed = "\n".join(["p" * 200, "q" * 200, "r" * 200])                                 # author's paragraphs
        self.assertEqual(reflow_application(typed), typed)
        self.assertEqual(reflow_application("one line only"), "one line only")
        self.assertEqual(reflow_application(""), "")

    def test_only_whitespace_changes_and_the_result_is_stable(self):
        for sample in (ocr_application(), ocr_application(300), "a b\n\n  \nc d  \ne f",
                       "देवनागरी " * 12 + "\n" + "देवनागरी " * 12 + "\n" + "अंत।"):
            with self.subTest(sample[:30]):
                result = self.assertOnlyWhitespaceChanged(sample)
                self.assertEqual(reflow_application(result), result)

    def test_trailing_space_is_not_doubled_and_crlf_is_understood(self):
        original = "w" * 40 + " \r\n" + "x" * 40 + " end"
        self.assertEqual(reflow_application(original), "w" * 40 + " " + "x" * 40 + " end")

    def test_reflow_touches_only_the_application_after_the_heading(self):
        application = ocr_application()
        content = f"परिचय पंक्ति\nदूसरी पंक्ति\n\n{HEADING}\n{application}\n\nबाद का पाठ\nअगली पंक्ति"
        result = reflow_in_content(content, application)
        self.assertTrue(result.startswith(f"परिचय पंक्ति\nदूसरी पंक्ति\n\n{HEADING}\n"))
        self.assertTrue(result.endswith("\n\nबाद का पाठ\nअगली पंक्ति"))
        self.assertNotEqual(result, content)
        self.assertEqual(squash(result), squash(content))
        # Not found right after the heading, or nothing to find: unchanged.
        self.assertEqual(reflow_in_content(f"{application}\nother", application), f"{application}\nother")
        self.assertEqual(reflow_in_content(content, None), content)
        self.assertEqual(reflow_in_content(content, "not in content"), content)

    def test_other_paragraphs_are_never_reflowed(self):
        progress = "\n".join(textwrap.wrap("progress " * 30, 40))
        entry = CaseDiaryEntry(para_number="(03)", content=progress)
        evidence = CaseDiaryEntry(para_number="(04)", content=progress, application_text=None)
        diary = CaseDiary(district="d", police_station="p", fir_number="1", fir_date="x", acts_and_sections="a",
                          investigating_officer_name="n", investigating_officer_rank="r", entries=[entry, evidence])
        self.assertEqual([e.content for e in _with_reflowed_application(diary).entries], [progress, progress])


class ReflowPdfTests(unittest.TestCase):
    """Real Chromium rendering of the Form 120A page."""

    def test_hindi_fragments_wrap_inside_investigation_column(self):
        application = hindi_application()
        data = render(application)
        document = pymupdf.open(stream=data, filetype="pdf")
        self.assertGreater(len(document), 1)
        printed = "".join(page.get_text() for page in document)
        column = pymupdf.Rect(122.3, 160, 586.5, 838.5)
        body = squash("".join(page.get_text(clip=column) for page in document))
        original = squash(application)
        start = body.index(original[:12])
        self.assertEqual(body[start:start + len(original)], original)
        self.assertEqual(re.findall(r"H\d{3}", printed), [f"H{i:03d}" for i in range(36)])
        self.assertEqual(printed.count("18-02-2024"), 36)
        self.assertEqual(printed.count("09:30"), 36)
        for page in document:
            lines = [line["bbox"] for block in page.get_text("dict")["blocks"] if block["type"] == 0
                     for line in block["lines"] if line["bbox"][0] > 122.3 and line["bbox"][1] > 160]
            self.assertTrue(any(x1 > 555 for _, _, x1, _ in lines))
            for x0, _, x1, y1 in lines:
                self.assertGreaterEqual(x0, 129)
                self.assertLess(x1, 586.5)  # right border, including glyph overhang
                self.assertLess(y1, 838.5)

    def test_application_uses_the_full_column_width(self):
        application = ocr_application()
        before, after = render(application, reflow=False), render(application)
        self.assertLess(line_count(after), line_count(before))
        self.assertLess(right_edge(before), 420)        # 44-column OCR lines stop far from the right edge
        self.assertGreater(right_edge(after), 540)      # reflowed text runs to the column's right edge
        self.assertEqual(words_in(after), [f"w{i:03d}" for i in range(150)])
        self.assertEqual(words_in(before), words_in(after))

    def test_structural_lines_stay_on_their_own_lines(self):
        text = "\n".join(line.strip() for page in pymupdf.open(stream=render(ocr_application()), filetype="pdf")
                         for line in page.get_text("text").splitlines())
        for line in ("To,", "The Station House Officer,", "Subject: Theft of motorcycle.", "Respected Sir,",
                     "Yours faithfully,", "Ajay Kumar", "Mobile: 9876543210"):
            self.assertIn(f"\n{line}\n", f"\n{text}\n")

    def test_long_application_continues_over_pages_without_losing_a_word(self):
        application = ocr_application(1200)
        after, before = render(application), render(application, reflow=False)
        self.assertGreaterEqual(len(pymupdf.open(stream=after, filetype="pdf")), 2)
        self.assertEqual(words_in(after), [f"w{i:03d}" for i in range(1200)])
        self.assertLess(line_count(after), line_count(before))

    def test_empty_and_missing_applications_render_without_an_application(self):
        for name, application in (("missing", None), ("empty", ""), ("whitespace", "  \n \t ")):
            with self.subTest(name):
                data = render(application)
                text = "".join(page.get_text("text") for page in pymupdf.open(stream=data, filetype="pdf"))
                self.assertNotIn("मूल लिखित आवेदन", text.replace("\n", " "))
                self.assertTrue(data.startswith(b"%PDF"))


class ReflowApiTests(IsolatedDiaryTest):
    """Stored data, JSON, individual / cumulative PDFs and locked diaries through the API."""

    def create(self, client, application):
        today = datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%d/%m/%y")
        body = {"firNumber": "FIR/0286/2026", "fIRDate": today, "policeStation": "कसबा",
                "district": "पूर्णियाँ", "complaintName": "अजय कुमार", "legalSection": "BNS 303"}
        if application is not None:
            body["application"] = application
        result = client.post(ROOT + "/process-fir-payload", json=body)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def test_stored_and_returned_application_is_unchanged(self):
        application = ocr_application()
        with self.client() as client:
            data = self.create(client, application)
            para1 = next(e for e in database.get_entries_for_diary_from_mongodb(data["diary_id"])
                         if e["paraNumber"] == "(01)")
            self.assertIn(f"{HEADING}\n{application}", para1["entryText"]["hi"])
            self.assertEqual(self.db.cases.find_one({"_id": ObjectId(data["case_id"])})
                             ["rawFirMetadata"]["complaint_text"], application)
            self.assertIn(f"{HEADING}\n{application}", data["case_diary"]["entries"][0]["content"])
            self.assertIn(application, client.get(f"{ROOT}/diary/{data['diary_id']}").json()["entries"][0]["content"])
            complete = client.get(f"{ROOT}/case/{data['case_id']}/complete-diary").json()
            self.assertIn(f"{HEADING}\n{application}", complete["diaries"][0]["entries"][0]["content"])
            self.assertNotIn("application_text", str(complete) + str(data))
            self.assertNotIn("application_text", self.db.case_diary_entries.find_one({"paraNumber": "(01)"}))
            # Published PDFs show the reflowed text.
            self.assertGreater(right_edge(self.blobs[data["diary_pdf_url"]]), 540)

    def test_individual_and_cumulative_pdfs_are_formatted_alike_and_locked_pages_stay(self):
        application = ocr_application()
        with self.client() as client:
            data = self.create(client, application)
            diary_id, case_id = data["diary_id"], data["case_id"]
            locked = client.post(f"{ROOT}/diary/{diary_id}/lock", json={}).json()
            final = self.blobs[locked["diary_pdf_url"]]
            self.assertEqual(words_in(final), [f"w{i:03d}" for i in range(150)])
            self.assertGreater(right_edge(final), 540)

            # Even if the reflow rules changed later, the finalized pages are copied, not re-rendered.
            with patch.object(application_text, "reflow_application", side_effect=lambda text: text.upper()):
                progress = client.post(f"{ROOT}/case/{case_id}/progress", json={"progress": "अनुसंधान।"})
                self.assertEqual(progress.status_code, 200, progress.text)
                cumulative = self.blobs[progress.json()["pdf_download_url"]]
                on_demand = client.get(f"{ROOT}/case/{case_id}/complete-diary/pdf").content
                self.assertEqual(client.get(f"{ROOT}/download-pdf/{diary_id}").content, final)
            pages = len(pymupdf.open(stream=final, filetype="pdf"))
            for combined in (cumulative, on_demand):
                doc = pymupdf.open(stream=combined, filetype="pdf")
                first = "".join(doc[i].get_text("text") for i in range(pages))
                self.assertEqual(first, "".join(p.get_text("text") for p in pymupdf.open(stream=final, filetype="pdf")))
                self.assertEqual(words_in(combined), [f"w{i:03d}" for i in range(150)])
                self.assertEqual(right_edge(combined), right_edge(final))

    def test_application_is_unchanged_in_mongodb_after_pdf_regeneration(self):
        application = ocr_application()
        with self.client() as client:
            data = self.create(client, application)
            stored = self.db.case_diary_entries.find_one({"caseDiaryId": data["diary_id"], "paraNumber": "(01)"})
            self.assertEqual(client.post(f"{ROOT}/diary/{data['diary_id']}/sync-pdf").status_code, 200)
            self.assertEqual(client.get(f"{ROOT}/download-pdf/{data['diary_id']}").status_code, 200)
            self.assertEqual(self.db.case_diary_entries.find_one({"_id": stored["_id"]}), stored)

    def test_missing_application_through_the_api(self):
        with self.client() as client:
            data = self.create(client, None)
            self.assertEqual(data["pdf_status"], "current")
            self.assertNotIn(HEADING, data["case_diary"]["entries"][0]["content"])


if __name__ == "__main__":
    unittest.main()
