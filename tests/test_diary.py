"""
Unit and Integration Tests for IGWA Case Diary Module.
Tests dynamic extraction, generation, parallel MongoDB storage, and PDF streaming.
"""

import unittest
import asyncio
import datetime
from zoneinfo import ZoneInfo
from diary_test_support import IsolatedDiaryTest, USER_A
from igwa_diary import extract_metadata, generate_case_diary, get_diary_markdown, get_diary_html, get_diary_pdf
from igwa_diary.bns_mapper import map_ipc_section, map_crpc_section
from igwa_diary.models import FIRMetadata, CaseDiary
from igwa_diary.api import process_fir_payload, health, download_pdf, FIRPayload


# Real Case 1: Nagar Thana Saran Case 675/25 (Homicide / BNS 103 / Fardbeyan)
RAW_OCR_SARAN_675 = """
अनुसूची-47प्रपत्रसं0-120अ आ0
ह0 प्रपत्र सं0- 30 अ कांड दैनिकी ......1.............
.........बनाम ..........
थाना – नगर जिला -सारण प्रथम इत्तिला रिपोर्ट सं0- 675/25 तिथि –01/12/25
घटना की तिथि- 30/11/25 स्थान- पुलिस केंद्र धारा-103(1)/61(2)/3(5) BNS & 27 arms act
दिनांक - 01/12/25 01:30 बजे
प्राथमिकी
(1)
पार्श्व में अंकित तिथि एवं समय को वादी प्रधान राय उम्र-42 वर्ष पे0- स्व0 बिंदा राय सा0- बिसाही थाना-दरियापुर जिला-सारण के फर्दब्यान के आधार पर अपरथानाध्यक्ष द्वारा नगर थाना कांड सं0-675/25 दिनांक -01/12/25 धारा 103(1)/61(2)/3(5) BNS & 27 आर्म्स एक्ट के अंतर्गत (1) शैलेश राय उम्र-32 वर्ष पे0-स्व0 विक्रम राय (2) मूरत राय उम्र-27 वर्ष पिता- स्व0 सुरेन्द्र राय दोनों सा0- बिसाही थाना- दरियापुर (3) नन्द किशोर राय उर्फ शिकारी पे0- रवीद्र राय सा0- अख्तियारपुर थाना-गरखा तीनों जिला-सारण (4) पप्पू राय उम्र-37 वर्ष पिता – न मालूम जिला- मुजफ्फरपुर एवं अन्य दो अज्ञात के विरुद्ध वादी के सहोदर भाई आजाद सिंह उर्फ भीष्म राय उम्र-41 वर्ष पिता स्व0 बिंदा राय उर्फ कृष्ण सिंह सा0-बिसाही थाना-दरियापुर जिला-सारण गोली मारकर हत्या कर देने के आरोप में प्रतिवेदित किया गया। कांड का अनुसंधान भार मुझे सौंपा गया।
Registered TOWN PS case no- 675 /25 dt-01/12/25 u/s-103(1)/61(2)/3(5) BNS & 27 arms act INS Sanjeev KUMAR will please investigate this case .
(2)
सनहा सं0- 1292
उल्लेखनीय हैं कि कल दिनांक-30/11/25 को समय करीब 14:50 बजे सूचना मिली की पुलीस लाइन के थोड़ा आगे पूरब दिशा में एक व्यक्ति की हत्या गोली मार कर हत्या कर दिया हैं। उक्त घटना का सनहा सं0- 1292 दर्ज करते हुए अनुसंधान हेतु प्रस्थान किया।
(3)
घटनास्थल:
इस कांड में घटनास्थल का निरीक्षण आस-पास के लोगो के समक्ष किया। इस कांड का घटनास्थल थाना से करीब ग्राम-छोटा तेलपा स्थित परशुराम राय का ईंट छतदार मकान हैं।
चौहदी:
उत्तर – नाला एवं गांधी चौक जाने वाली पक्की सड़क व पुलिस लाइन की बाउंड्री हैं।
दक्षिण – कपिल राय पे0-स्व0 सीता राम राय का कर्कट का घर
पूरब - राजकिशोर राय पे0- स्व0 जमींदार राय सा0- छोटा तेलपा का मकान
पश्चिम – रणजीत राय पे0-स्व0 रामपती राय का खटाल हैं।
"""

# Real Case 2: Nagar Thana Saran Case 813/26 (Homicide / Brick / Confession)
RAW_OCR_SARAN_813 = """
अनुसूची 47 , प्रपत्र सं० 120 अ केस-दैनिकी सं० 01
थाना– नगर, जिला – सारण, प्रथम इत्तिला रिपोर्ट सं० – 813/26 तिथि –22/09/26
धारा - 103(1)/3(5)/61(2) BNS
दिनांक 22/09/26 04:05 am
प्राथमिकी
(1)
पार्श्व में अंकित तिथि एवं समय को वादी संतोष कुमार उम्र करीब 31 वर्ष पिता - रामईकबाल राय पता - रानी खैरा बनुआ थाना मीनापुर जिला - मुजफ्फरपुर नगर आए एवं एक टंकित आवेदन थाना पर दिए जिसके आधार पर अपर थानाध्यक्ष महोदय, नगर थाना द्वारा अज्ञात के विरुद्ध वादी के स्टाफ सचिन कुमार पिता - स्व० बिनोद कुमार राय पता - नरमा चक्की थाना - रामपुर हरी जिला - मुजफ्फरपुर का हत्या करने के आरोप में दर्ज कर नगर थाना कांड संख्या - 813/26 , दिनांक - 22/09/26 धारा - 103(1)/3(5)/61(2) BNS दर्ज कर कांड का अनुसंधान भार मुझे सौंपा गया।
(2)
सनहा नं० - 901/26 21/09/26
इस समय मृतक का साथी मनोहर कुमार पिता - श्री चंदेश्वर राय पता - नरमा चक्की थाना - हरीरामपुर जिला - मुजफ्फरपुर समय 23:30 बजे थाना आए एवं आवेदन दिया।
(4)
घटनास्थल: पुलिस लाइन हवाई अड्डा के दक्षिणी छोर
चौहदी:
उत्तर -हवाई अड्डा का रनवे
दक्षिण -अजीत कुमार पिता गोपाल महतो का ईट छतदार मकान
पूरब -ब्लॉक की तरफ जाने का रास्ता
पश्चिम -पुलिस लाइन और फायर ब्रिगेड जाने का रास्ता
"""


class TestDynamicCaseDiary(IsolatedDiaryTest):

    def test_fir_summary_is_stored_verbatim_and_returned_with_diary_details(self):
        from bson import ObjectId

        root = "/python/api"
        payload = {
            "policeStation": "कसबा", "district": "पूर्णियाँ", "fIRDate": "01/12/26",
            "complaintName": "परीक्षण",
        }
        scenarios = [
            ("plain", {"summary": "Initial scene inspection."}),
            ("omitted", {}),
            ("empty", {"summary": ""}),
            ("mixed", {"summary": "  स्थल निरीक्षण — CCTV saved.\nपुनः जांच।  "}),
        ]
        with self.client() as client:
            for label, fields in scenarios:
                with self.subTest(summary=label):
                    request = {**payload, **fields, "firNumber": f"SUMMARY-{label}/26"}
                    response = client.post(root + "/process-fir-payload", json=request)
                    self.assertEqual(response.status_code, 200, response.text)
                    case = response.json()
                    case_id, diary_id = case["case_id"], case["diary_id"]
                    expected = fields.get("summary")
                    self.assertTrue(case["db_saved"])
                    self.assertEqual(case["case_diary"]["summary"], expected)
                    self.assertTrue(case["case_diary"]["entries"])
                    stored = self.db.case_diaries.find_one({"_id": ObjectId(diary_id)})
                    self.assertEqual(stored["caseId"], case_id)
                    self.assertEqual(stored["summary"], expected)
                    case_doc = self.db.cases.find_one({"_id": ObjectId(case_id)})
                    self.assertNotIn("summary", case_doc)
                    self.assertNotIn("summary", case_doc["rawFirMetadata"])
                    if label == "omitted":
                        self.db.case_diaries.update_one({"_id": stored["_id"]}, {"$unset": {"summary": ""}})
                    for path, collection in (
                        (f"/diary/{diary_id}", None),
                        (f"/case/{case_id}/diaries", "diaries"),
                        (f"/case/{case_id}/complete-diary", "diaries"),
                    ):
                        reply = client.get(root + path)
                        self.assertEqual(reply.status_code, 200, reply.text)
                        diary = reply.json() if collection is None else reply.json()[collection][0]
                        self.assertEqual(diary["summary"], expected)
                    if label == "mixed":
                        repeated = client.post(root + "/process-fir-payload",
                                               json={**request, "summary": "Replacement"})
                        self.assertTrue(repeated.json()["diary_reused"])
                        self.assertEqual(repeated.json()["diary_id"], diary_id)
                        self.assertEqual(repeated.json()["case_diary"]["summary"], expected)
                        self.assertEqual(self.db.case_diaries.find_one({"_id": stored["_id"]})["summary"], expected)
            schema = client.get("/openapi.json").json()["components"]["schemas"]["FIRPayload"]
            self.assertIn("summary", schema["properties"])
            self.assertNotIn("summary", schema["required"])

    def test_bns_mappings(self):
        """Verify statutory section mapping between legacy and modern criminal laws."""
        self.assertEqual(map_ipc_section("379")["bns"], "303(2)")
        self.assertEqual(map_ipc_section("302")["bns"], "103(1)")
        self.assertEqual(map_crpc_section("161")["bnss"], "180")
        self.assertEqual(map_crpc_section("172")["bnss"], "192")

    def test_dynamic_extraction_saran_675(self):
        """Test extraction of Case 675/25 without hardcoded data."""
        meta = extract_metadata(RAW_OCR_SARAN_675)
        self.assertEqual(meta.police_station, "नगर")
        self.assertEqual(meta.district, "सारण")
        self.assertEqual(meta.fir_number, "675/25")
        self.assertEqual(meta.fir_date, "01/12/25")
        self.assertIn("103(1)", meta.acts_and_sections)
        self.assertIn("BNS", meta.acts_and_sections)
        self.assertEqual(meta.offence_type, "Homicide")
        self.assertTrue(meta.is_fardbeyan)
        self.assertEqual(meta.complainant.name, "प्रधान राय")
        self.assertIn("Sanjeev KUMAR", meta.investigating_officer_name)
        self.assertIsNotNone(meta.boundaries)
        self.assertIn("गांधी चौक", meta.boundaries.north)
        self.assertEqual(len(meta.sanha_entries), 1)
        self.assertEqual(meta.sanha_entries[0].sanha_number, "1292")

    def test_dynamic_extraction_saran_813(self):
        """Test extraction of Case 813/26 without hardcoded data."""
        meta = extract_metadata(RAW_OCR_SARAN_813)
        self.assertEqual(meta.police_station, "नगर")
        self.assertEqual(meta.district, "सारण")
        self.assertEqual(meta.fir_number, "813/26")
        self.assertEqual(meta.fir_date, "22/09/26")
        self.assertEqual(meta.complainant.name, "संतोष कुमार")
        self.assertIsNotNone(meta.deceased)
        self.assertIn("सचिन कुमार", meta.deceased.name)
        self.assertIsNotNone(meta.boundaries)
        self.assertIn("हवाई अड्डा का रनवे", meta.boundaries.north)

    def test_dynamic_diary_01_generation(self):
        """Test Case Diary 01 generation: official Form 120A format, no closure before locking."""
        diary = generate_case_diary(RAW_OCR_SARAN_675, diary_number="01")
        self.assertIsInstance(diary, CaseDiary)
        self.assertEqual(diary.police_station, "नगर")
        self.assertEqual(diary.district, "सारण")
        self.assertEqual(diary.fir_number, "675/25")

        # A new Day 01 has 2 paragraphs: (01) Opening, (02) कांड दैनिकी अवलोकन. Closure is added on lock.
        self.assertEqual(len(diary.entries), 2)
        self.assertEqual([e.para_number for e in diary.entries], ["(01)", "(02)"])
        action_tags = [e.action_location for e in diary.entries if e.action_location]
        self.assertEqual(action_tags, ["कांड दैनिकी अवलोकन"])
        self.assertFalse(any("दैनिकी लिखना बंद किया" in e.content for e in diary.entries))

        # Check rendered HTML
        html = get_diary_html(diary)
        self.assertIn("अनुसूची 47, प्रपत्र संख्या 120 अ", html)
        self.assertIn("आ०ह० प्रपत्र संख्या 30 अ", html)
        self.assertIn("केस-दैनिक सं0 01", html)
        self.assertIn("नगर", html)
        self.assertIn("सारण", html)
        self.assertIn("675/25", html)
        self.assertIn("विशेष रिपोर्ट.....................", html)  # dotted blank, as in the reference form

    def test_subsequent_diary_02_generation(self):
        """Test Case Diary 02 generation with 'पूर्ववत' and reference to Diary 01."""
        meta = extract_metadata(RAW_OCR_SARAN_675)
        diary_02 = generate_case_diary(meta, diary_number="02")
        self.assertEqual(diary_02.diary_number, "02")
        self.assertEqual(diary_02.acts_and_sections, "पूर्ववत")
        self.assertIn("कांड दैनिकी संख्या-01", diary_02.entries[0].content)

    def test_api_endpoints_dynamism(self):
        """Verify health check and primary API."""
        h = health()
        self.assertEqual(h["status"], "online")
        self.assertEqual(h["primary_endpoint"], "POST /python/api/process-fir-payload")

    def test_app_team_ocr_payload_flow(self):
        """Verify end-to-end 13-field OCR payload → parallel DB save + diary generation."""
        payload = FIRPayload(**{
            "firNumber":         "FIR-UNITTEST/2026",
            "policeStation":     "सिगरा",
            "district":           "वाराणसी",
            "caseNumber":        "कांड सं० UNIT/2026",
            "fIRDate":           "2026-11-20",
            "caseType":          "CRIMINAL",
            "incidentDate":      "2026-11-19",
            "incidentLocation": "लहुराबीर मार्केट, वाराणसी",
            "legalSection":      "धारा 303(2) BNS",
            "complaintName":     "अजय कुमार",
            "accusedPersons":    ["दीपक शर्मा"],
            "firDocument":       "https://example.com/fir.pdf",
            "title":              "चोरी की प्राथमिकी",
        })
        res = asyncio.run(process_fir_payload(payload, USER_A))
        self.assertTrue(res.success)
        self.assertIsNotNone(res.case_id)
        self.assertIsNotNone(res.diary_id)
        # A Blob URL when the upload worked; otherwise no URL at all (never a local fallback).
        if res.pdf_status == "current":
            self.assertIn(".blob.vercel-storage.com/", res.pdf_download_url)
        else:
            self.assertIsNone(res.pdf_download_url)
        self.assertTrue(res.db_saved)

        # Verify PDF download by diary_id
        pdf_resp = download_pdf(res.diary_id, USER_A)
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertEqual(pdf_resp.media_type, "application/pdf")
        self.assertTrue(len(pdf_resp.body) > 1000)

        # Clean up unittest records from DB
        from igwa_diary.database import get_db
        from bson import ObjectId
        db = get_db()
        db["cases"].delete_one({"_id": ObjectId(res.case_id)})
        db["case_diaries"].delete_one({"_id": ObjectId(res.diary_id)})
        db["case_diary_entries"].delete_many({"caseDiaryId": res.diary_id})

    def test_llm_fallback_resilience(self):
        """Verify fallback to regex parser works seamlessly if LLM fails."""
        meta = extract_metadata(RAW_OCR_SARAN_675, api_key="invalid_dummy_test_key_12345")
        self.assertEqual(meta.police_station, "नगर")
        self.assertEqual(meta.district, "सारण")
        self.assertEqual(meta.fir_number, "675/25")
        diary = generate_case_diary(RAW_OCR_SARAN_675, api_key="invalid_dummy_test_key_12345")
        self.assertEqual(diary.fir_number, "675/25")
        self.assertEqual(len(diary.entries), 2)

    def test_evidence_images_support(self):
        """Verify evidence images are embedded into diary entry and rendered in HTML & PDF."""
        sample_img_b64 = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        diary = generate_case_diary(
            RAW_OCR_SARAN_813,
            evidence_images=[sample_img_b64]
        )

        obs_entries = [e for e in diary.entries if "कांड दैनिकी अवलोकन" in (e.action_location or "")]
        self.assertEqual(len(obs_entries), 1)
        self.assertEqual(len(obs_entries[0].images), 1)
        self.assertEqual(obs_entries[0].images[0], sample_img_b64)

        html = get_diary_html(diary)
        self.assertIn("evidence-gallery", html)

    def test_complete_multi_diary_html_and_sequential_numbering(self):
        """Verify multi-date diaries preserve continuous paragraph numbering and reference format."""
        from igwa_diary import get_diary_markdown
        from igwa_diary.formatters.html_formatter import format_complete_case_diary_to_html
        meta = extract_metadata(RAW_OCR_SARAN_675)
        d1 = generate_case_diary(meta, diary_number="01")
        last_p1 = int(d1.entries[-1].para_number.strip("()"))
        d2 = self._gen_subsequent(meta, "02", last_p1 + 1, "07/10/24")
        self.assertEqual(d2.entries[0].para_number, f"({last_p1 + 1:02d})")
        html = format_complete_case_diary_to_html([d1, d2])
        self.assertIn("केस-दैनिक सं0 01", html)
        self.assertIn("केस-दैनिक सं0 02", html)
        self.assertIn("समर्पित", html)

    def _gen_subsequent(self, meta, num, start_para, dt):
        from igwa_diary.generator import CaseDiaryGenerator
        return CaseDiaryGenerator().generate_subsequent_diary(
            meta, diary_number=num, start_para_number=start_para, diary_date=dt
        )

    def test_end_to_end_progress_lock_evidence_chat_and_complete_pdf(self):
        """Verify date-wise diaries, continuous numbering, lock enforcement, evidence, chat isolation, & complete PDF."""
        from fastapi.testclient import TestClient
        from igwa_diary.api import app
        from igwa_diary.database import get_db
        from bson import ObjectId

        client = self.client()

        # 1. Create Case + Diary 01
        res = client.post("/python/api/process-fir-payload", json={
            "firNumber": "TEST-118/21",
            "policeStation": "कसबा",
            "district": "पूर्णियाँ",
            "fIRDate": datetime.datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%d/%m/%y"),
            "caseType": "CRIMINAL",
            "incidentDate": "15/06/21",
            "incidentLocation": "कसबा पेट्रोल पंप से पहले में रोड",
            "legalSection": "392/401/413 IPC",
            "complaintName": "मो० रिजवान",
            "accusedPersons": ["चंदन तिवारी"],
        })
        self.assertEqual(res.status_code, 200)
        data = res.json()
        case_id = data["case_id"]
        diary1_id = data["diary_id"]

        try:
            # TEST 1 & 2: Day 01 progress is its own paragraph (03); it is never merged into (02)
            d1_before = client.get(f"/python/api/diary/{diary1_id}").json()
            self.assertEqual(len(d1_before["entries"]), 2)
            intro_before = d1_before["entries"][1]["content"]
            prog_day1 = client.post(f"/python/api/case/{case_id}/progress", json={
                "progress": "अतिरिक्त अवलोकन: वादी द्वारा प्रस्तुत मोबाइल नंबर का विवरण संलग्न किया गया।",
            })
            self.assertEqual(prog_day1.status_code, 200)
            self.assertEqual(prog_day1.json()["diary_id"], diary1_id)
            self.assertEqual(prog_day1.json()["para_number"], "(03)")
            d1_after = client.get(f"/python/api/diary/{diary1_id}").json()
            self.assertEqual(len(d1_after["entries"]), 3)
            self.assertEqual(d1_after["entries"][1]["content"], intro_before)
            self.assertNotIn("अतिरिक्त अवलोकन", d1_after["entries"][1]["content"])
            self.assertIn("अतिरिक्त अवलोकन", d1_after["entries"][2]["content"])

            # Upload real image and PDF fixtures after the Day 01 progress check.
            from io import BytesIO
            from PIL import Image
            image = BytesIO()
            Image.new("RGB", (100, 60), "green").save(image, "PNG")
            evd_img = client.post(
                f"/python/api/{case_id}/evidence/upload",
                data={"description": "Scene photo", "evidence_category": "PHOTOGRAPH"},
                files={"files": ("scene.png", image.getvalue(), "image/png")},
            )
            self.assertEqual(evd_img.status_code, 200)
            evd_img_id = evd_img.json()["evidence"][0]["evidenceId"]
            self.assertEqual(evd_img_id, "TEST-118/21-EVE-01")

            evd_pdf = client.post(
                f"/python/api/{case_id}/evidence/upload",
                data={"description": "Report PDF", "evidence_category": "PDF_REPORT"},
                files={"files": ("report.pdf", client.get(f"/python/api/download-pdf/{diary1_id}").content, "application/pdf")},
            )
            self.assertEqual(evd_pdf.status_code, 200)
            self.assertEqual(evd_pdf.json()["evidence"][0]["evidenceId"], "TEST-118/21-EVE-02")

            # Verify Evidence List, Get by ID, Get by URL
            evd_list = client.get(f"/python/api/case/{case_id}/evidence")
            self.assertEqual(evd_list.status_code, 200)
            self.assertEqual(evd_list.json()["count"], 2)
            self.assertEqual(client.get(f"/python/api/evidence/{evd_img_id}").status_code, 200)
            self.assertEqual(client.get("/python/api/evidence/by-url", params={"url": get_db()["evidences"].find_one({"caseId": case_id, "evidenceId": evd_img_id})["fileUrl"]}).status_code, 200)

            self.assertEqual(client.post(f"/python/api/diary/{diary1_id}/lock", json={}).status_code, 200)

            # TEST 3: Add multiple activities — creates one Diary 02 with continuous paragraph numbering
            prog1 = client.post(f"/python/api/case/{case_id}/progress", json={
                "progress": "काण्ड के अनुसंधान हेतु थाना से प्रस्थान किया। कसबा पेट्रोल पंप पहुँचा और CCTV फुटेज की खोजबीन की गई।",
            })
            self.assertEqual(prog1.status_code, 200)
            diary2_id = prog1.json()["diary_id"]
            entry_id = prog1.json()["entry_id"]
            self.assertNotEqual(diary1_id, diary2_id)
            # Verify auto date/time captured
            self.assertIsNotNone(prog1.json()["activity_date"])
            self.assertIsNotNone(prog1.json()["activity_time"])
            # Verify title returned
            self.assertIsNotNone(prog1.json().get("title"))

            prog2 = client.post(f"/python/api/case/{case_id}/progress", json={
                "progress": "गुप्तचर से संपर्क कर संदिग्ध अपराधियों के संबंध में सूचना संकलित की गई।",
            })
            self.assertEqual(prog2.status_code, 200)
            self.assertEqual(prog2.json()["diary_id"], diary2_id)

            # Update Progress on OPEN Diary 02 -> succeeds and records history
            upd = client.put(f"/python/api/progress/{entry_id}", json={
                "description": "वहाँ पहुँच कर आस-पास CCTV फुटेज की खोजबीन किया एवं अनुरोध पत्र दिया।",
                "updated_by": "IO_TEST",
                "reason": "Clarification",
            })
            self.assertEqual(upd.status_code, 200)
            prog_hist = client.get(f"/python/api/diary/{diary2_id}/progress").json()
            self.assertEqual(len(prog_hist["progress"][1]["history"]), 2)

            # TEST 8: Lock Diary 02 -> adds closure paragraph automatically, records signature, blocks further edits (403)
            lock_res = client.post(f"/python/api/diary/{diary2_id}/lock", json={
                "officer_name": "भरत पासवान",
                "officer_rank": "पु०अ०नि०",
                "signature_data": "SIG_HASH_001",
            })
            self.assertEqual(lock_res.status_code, 200)
            self.assertTrue(lock_res.json()["is_locked"])

            blocked_upd = client.put(f"/python/api/progress/{entry_id}", json={"description": "Should fail"})
            self.assertEqual(blocked_upd.status_code, 403)

            # TEST 4 & 5: Day 03 (14/10/24) -> creates Diary 03, links later evidence receipt, Diary 02 remains unchanged
            prog_day3 = client.post(f"/python/api/case/{case_id}/progress", json={
                "progress": "पूर्व में मांगी गई CCTV फुटेज की प्रति एवं प्रतिवेदन प्राप्त हुआ।",
            })
            self.assertEqual(prog_day3.status_code, 200)
            diary3_id = prog_day3.json()["diary_id"]
            self.assertNotIn(diary3_id, [diary1_id, diary2_id])

            # TEST 6 & 7: Complete Case Diary JSON & PDF (3 diaries, continuous para numbering)
            comp_json = client.get(f"/python/api/case/{case_id}/complete-diary")
            self.assertEqual(comp_json.status_code, 200)
            comp_data = comp_json.json()
            self.assertEqual(comp_data["total_diaries"], 3)
            all_paras = [e["para_number"] for d in comp_data["diaries"] for e in d["entries"]]
            expected_paras = [f"({i:02d})" for i in range(1, len(all_paras) + 1)]
            self.assertEqual(all_paras, expected_paras)

            comp_pdf = client.get(f"/python/api/case/{case_id}/complete-diary/pdf")
            self.assertEqual(comp_pdf.status_code, 200)
            self.assertEqual(comp_pdf.headers["content-type"], "application/pdf")
            self.assertTrue(len(comp_pdf.content) > 1000)

            # 7. Chat History scoped strictly to case_id
            client.post(f"/python/api/case/{case_id}/chat-history", json={
                "user_id": "IO_TEST", "role": "user", "content": "Case 1 question"
            })
            other_case_id = str(ObjectId())
            ch1 = client.get(f"/python/api/case/{case_id}/chat-history").json()
            ch_other = client.get(f"/python/api/case/{other_case_id}/chat-history")
            self.assertEqual(ch1["count"], 1)
            self.assertEqual(ch_other.status_code, 404)
        finally:
            db = get_db()
            db["cases"].delete_one({"_id": ObjectId(case_id)})
            db["case_diaries"].delete_many({"caseId": case_id})
            db["case_diary_entries"].delete_many({"caseId": case_id})
            db["evidences"].delete_many({"caseId": case_id})
            db["chat_histories"].delete_many({"caseId": case_id})

    def test_progress_api_new_schema(self):
        """Test new progress API: progress-only schema, auto date/time, Gemini title, fallback."""
        from igwa_diary.llm_client import generate_progress_title, TITLE_FALLBACK
        from igwa_diary.models import AddProgressRequest

        # 1. Valid Hindi text — schema accepts `progress` only
        req = AddProgressRequest(progress="घटनास्थल पर CCTV फुटेज की खोजबीन की गई।")
        self.assertEqual(req.progress, "घटनास्थल पर CCTV फुटेज की खोजबीन की गई।")

        # 2. Valid English description
        req_en = AddProgressRequest(progress="Witness statement recorded at police station.")
        self.assertEqual(req_en.progress, "Witness statement recorded at police station.")

        # 3. Empty description must fail Pydantic validation
        from pydantic import ValidationError
        with self.assertRaises(ValidationError):
            AddProgressRequest(progress="")

        # 4. Whitespace-only description — API layer rejects it (422)
        try:
            from fastapi.testclient import TestClient
            from igwa_diary.api import app
            client = self.client()
            resp = client.post("/python/api/case/000000000000000000000000/progress",
                               json={"progress": "   "})
            self.assertEqual(resp.status_code, 422)
            # 5. Invalid case_id returns 404
            resp_404 = client.post("/python/api/case/000000000000000000000000/progress",
                                   json={"progress": "कुछ अनुसंधान किया।"})
            self.assertEqual(resp_404.status_code, 404)
        except RuntimeError:
            # httpx not available; test API-layer validation via the route function directly
            from igwa_diary.api import add_case_progress
            from igwa_diary.models import AddProgressRequest as APR
            import asyncio, fastapi
            try:
                asyncio.run(add_case_progress("000000000000000000000000", APR(progress="   "), USER_A))
            except fastapi.HTTPException as he:
                self.assertEqual(he.status_code, 422)
            except Exception:
                pass  # 404 path, case not found is fine

        # 6. Title generation — Gemini failure returns TITLE_FALLBACK gracefully
        fallback = generate_progress_title("test", api_key="INVALID_KEY_FORCE_FALLBACK")
        self.assertEqual(fallback, TITLE_FALLBACK)

        # 7. Title generation — no key configured also returns TITLE_FALLBACK
        import os
        orig = os.environ.pop("GEMINI_API_KEY", None)
        orig2 = os.environ.pop("LLM_API_KEY", None)
        try:
            title_no_key = generate_progress_title("अभियुक्त की गिरफ्तारी की गई।", api_key=None)
            self.assertEqual(title_no_key, TITLE_FALLBACK)
        finally:
            if orig:
                os.environ["GEMINI_API_KEY"] = orig
            if orig2:
                os.environ["LLM_API_KEY"] = orig2

        # 8. CaseDiaryEntry now has title field
        from igwa_diary.models import CaseDiaryEntry
        entry = CaseDiaryEntry(
            para_number="(04)",
            date="27/11/26",
            time="18:03:00",
            title="CCTV फुटेज की खोजबीन",
            action_location="CCTV फुटेज की खोजबीन",
            content="घटनास्थल पर CCTV फुटेज की खोजबीन की गई।",
        )
        self.assertEqual(entry.title, "CCTV फुटेज की खोजबीन")

        # 9. CaseDiaryEntry without title still works (backward compat for old records)
        entry_old = CaseDiaryEntry(
            para_number="(05)",
            date="27/11/26",
            action_location="अन्वेषण प्रगति",
            content="पुराना प्रगति रिकॉर्ड।",
        )
        self.assertIsNone(entry_old.title)

        # 10. HTML renders title in left column via action-tag class
        from igwa_diary.models import CaseDiary
        from igwa_diary import get_diary_html
        diary = CaseDiary(
            diary_number="02",
            district="जमुई",
            police_station="खैरा",
            fir_number="74/24",
            fir_date="22/02/24",
            acts_and_sections="BNS",
            investigating_officer_name="अनुसंधान पदाधिकारी",
            investigating_officer_rank="पु०अ०नि०",
            entries=[entry, entry_old],
        )
        html = get_diary_html(diary)
        self.assertIn("CCTV फुटेज की खोजबीन", html)
        self.assertIn("action-tag", html)

    def test_application_and_firdocument_payload(self):
        """Verify the application field is inserted as received and firDocument is accepted."""
        full_app = (
            "सेवा में,\n"
            "    थानाध्यक्ष महोदय,\n"
            "    खैरा थाना, जिला - जमुई।\n\n"
            "विषय: मोटरसाइकिल चोरी के संबंध में।\n\n"
            "महाशय,\n"
            "    सविनय निवेदन है कि दिनांक 18-02-2024 को मेरी मोटरसाइकिल ग्राम कह्रडीह मुसहर्री से चोरी हो गई। "
            "कृपया प्राथमिकी दर्ज कर उचित कानूनी कार्रवाई की जाए।\n\n"
            "भवदीय,\n"
            "नवीन पाण्डेय"
        )
        payload = FIRPayload(
            firNumber="74/24",
            policeStation="खैरा",
            district="जमुई",
            fIRDate="2024-02-22",
            incidentDate="2024-02-18",
            incidentLocation="ग्राम कह्रडीह मुसहर्री थाना खैरा जिला जमुई",
            legalSection="BNS",
            complaintName="नवीन पाण्डेय",
            application=full_app,
            firDocument="file.pdf",
        )
        from igwa_diary.models import parse_fir_metadata_from_dict
        from igwa_diary.generator import CaseDiaryGenerator
        from igwa_diary import get_diary_html
        meta = parse_fir_metadata_from_dict(payload.model_dump(by_alias=True))
        self.assertIsNotNone(meta)
        self.assertEqual(meta.complaint_text, full_app)

        gen = CaseDiaryGenerator()
        diary = gen.generate_diary_01(meta)
        para2 = diary.entries[1].content
        self.assertIn(full_app, para2)
        self.assertNotIn("संपर्क/संलिप्तता पाई गई है", para2)

        html = get_diary_html(diary)
        self.assertIn("width: 112.4pt", html)  # 19.5% investigation date column
        self.assertIn("white-space: pre-wrap", html)


if __name__ == "__main__":
    unittest.main()
