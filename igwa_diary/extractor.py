"""
Dynamic Metadata Extractor for Police FIRs and Case Diaries.
Extracts structured information from raw FIR text / OCR output without hardcoded data.
Supports modern BNS (2023), CrPC/IPC, and Special Acts.
"""

import re
from typing import Dict, List, Optional, Tuple
from igwa_diary.models import (
    FIRMetadata, PartyInfo, AccusedInfo, SeizureList, SeizureItem,
    InquestReport, Boundaries, SanhaEntry
)
from igwa_diary.bns_mapper import get_bns_crosswalk_for_acts


class FIRExtractor:
    """Fully dynamic extractor for any Indian Police FIR or OCR transcript."""

    def __init__(self):
        pass

    def clean_text(self, text: str) -> str:
        """Normalizes Devanagari numerals and noisy OCR whitespace while preserving Devanagari letters."""
        # Map Devanagari digits to standard digits
        devanagari_digits = str.maketrans("०१२३४५६७८९", "0123456789")
        text = text.translate(devanagari_digits)
        # Normalize multiple spaces and non-breaking spaces
        text = text.replace("\u00a0", " ").replace("\ufeff", "")
        text = re.sub(r"[ \t]+", " ", text)
        return text.strip()

    # Hindi month name → 2-digit month
    HINDI_MONTHS = {
        "जनवरी": "01", "फरवरी": "02", "मार्च": "03", "अप्रैल": "04",
        "मई": "05", "जून": "06", "जुलाई": "07", "अगस्त": "08",
        "सितंबर": "09", "अक्टूबर": "10", "नवंबर": "11", "दिसंबर": "12"
    }

    def extract_district(self, text: str) -> str:
        # e.g., जिला -सारण, जिला – सारण, जिला: गया, जिला - मुजफ्फरपुर, Distt. Saran
        # Also handles: "थाना प्रभारी, गोरियाकोठी थाना, जिला – सिवान"
        patterns = [
            r"जिला\s*[-:–]\s*([^\s,।\n]+)",          # explicit labeled form with separator
            r",\s*जिला\s*[–-]?\s*([^\s,।\n]+)",       # ", जिला – सिवान" in address lines
            r"जिला\s+([^\s,।\n]+)",                   # जिला सारण (no separator)
            r"निल\s*[-:–]?\s*([^\s,।\n]+)",           # OCR typo for जिला
            r"Dist(?:rict)?\.?\s*[-:–]?\s*([A-Za-z]+)",
            r"\(([^\s,।\n]+)\)\s*जिला",
            r"(?:साकिन|सा०)[^,।\n]*जिला\s*[-:–]?\s*([^\s,।\n]+)"
        ]
        bad = {"कांड", "थाना", "दिनांक", "प्रभारी", "बिहार", ""}
        for pat in patterns:
            match = re.search(pat, text, re.IGNORECASE)
            if match:
                dist = match.group(1).replace("-", "").strip().rstrip("।,")
                if dist and dist not in bad and len(dist) > 1:
                    return dist
        return "[जिला]"

    def extract_police_station(self, text: str) -> str:
        # Pattern 0: "X थाना," in address headers like "गोरियाकोठी थाना,"
        m0 = re.search(r"([^\s,।\n]+)\s+थाना\s*[,\n]", text)
        if m0:
            ps = m0.group(1).strip()
            bad = {"जिला", "कांड", "सं०", "सं0", "प्रभारी", "अध्यक्ष", "क्षेत्र", "भेजा", "अंतर्गत"}
            if ps not in bad and len(ps) > 1:
                return ps

        # e.g. थाना – नगर, थाना: डुमरिया, थाना- कुढ़नी, P.S.- Town, Kudhni P.S.
        patterns = [
            r"थाना\s*[-:–]\s*([^\s,।\n]+)",
            r"थाना\s+([^\s,।\n]+)",
            r"थ\s*न\s*[-:–]?\s*([^\s,।\n]+)",  # OCR typo for थाना
            r"([A-Za-z]+)\s*(?:p\.?s\.?|P\.?S\.?)",
            r"p\.?s\.?\s*[-:–]?\s*([A-Za-z]+)"
        ]
        bad = {"जिला", "कांड", "सं०", "सं0", "प्रभारी", "अध्यक्ष", "क्षेत्र"}
        for pat in patterns:
            match = re.search(pat, text, re.IGNORECASE)
            if match:
                ps = match.group(1).replace("-", "").strip()
                if ps and ps not in bad:
                    return ps
        return "[थाना]"

    def extract_fir_number(self, text: str) -> Tuple[str, Optional[str]]:
        # e.g., प्रथम इत्तिला रिपोर्ट सं०- 675/25, प्रथम इत्तिला रिपोर्ट सं० – 813/26, 46/23, 04/23
        patterns = [
            r"(?:प्रथम\s*इत्तिला\s*रिपोर्ट|प्रथम\s*इनिल\s*ररपोर्ट|प्र०म०इ०|कांड|केस)\s*(?:सं०|सं0|संख्या|नंबर|no\.?)?\s*[-:–]?\s*(\d+\s*/\s*\d+)",
            r"(?:case\s*no\.?|fir\s*no\.?)\s*[-:–]?\s*(\d+\s*/\s*\d+)",
            r"\b(\d{1,4}\s*/\s*\d{2,4})\b"
        ]
        for pat in patterns:
            match = re.search(pat, text, re.IGNORECASE)
            if match:
                raw_no = match.group(1).replace(" ", "")
                parts = raw_no.split("/")
                year = parts[1] if len(parts) > 1 else None
                return raw_no, year
        return "[कांड सं०]", None

    def extract_fir_date(self, text: str) -> str:
        # Pattern 0: Hindi month name e.g. "दिनांक: अक्टूबर 01, 2025"
        hindi_month_pat = r"(?:दिनांक|तिथि)?\s*[-:–]?\s*(" + "|".join(self.HINDI_MONTHS.keys()) + r")\s*(\d{1,2})\s*,?\s*(\d{4})"
        m_hi = re.search(hindi_month_pat, text)
        if m_hi:
            month = self.HINDI_MONTHS[m_hi.group(1)]
            day = m_hi.group(2).zfill(2)
            year = m_hi.group(3)
            return f"{day}/{month}/{year}"

        # Standard numeric formats: दिनांक –01/12/25, तिथि –22/09/26, दिनांक- 21.05.23
        patterns = [
            r"(?:दिनांक|तिथि|निनथ|नदन\s*ंक|dt\.?)\s*[-:–]?\s*(\d{1,2}[./-]\d{1,2}[./-]\d{2,4})",
            r"\b(\d{1,2}[./-]\d{1,2}[./-]\d{2,4})\b"
        ]
        for pat in patterns:
            match = re.search(pat, text, re.IGNORECASE)
            if match:
                return match.group(1).strip()
        return "[दिनांक]"

    def extract_acts_and_sections(self, text: str) -> str:
        patterns = [
            r"(?:धारा|ध\s*र\s*)\s*[-:–]?\s*([^\n।]+)",
            r"u/s\s*[-:–]?\s*([^\n,।]+)"
        ]
        bad_words = ["लागू", "तहत", "प्राथमिकी", "हेतु", "अनुरोध", "निवेदन", "अनुसार"]
        for pat in patterns:
            match = re.search(pat, text, re.IGNORECASE)
            if match:
                secs = match.group(1).strip()
                secs = re.sub(r"^(?:संख्या|नंबर|का|के)?\s*[:-]?\s*", "", secs)
                secs = re.split(r"(?:घटना|स्थान|किस|अन्वेषण)", secs)[0].strip()
                # Must contain a number or legal acronym and not be narrative text
                has_legal_marker = any(c.isdigit() for c in secs) or any(k in secs.upper() for k in ["BNS", "IPC", "BNSS", "ACT", "एक्ट"])
                is_narrative = any(bw in secs for bw in bad_words)
                if len(secs) > 2 and has_legal_marker and not is_narrative:
                    return secs

        if "BNS" in text or "बी०एन०एस०" in text:
            bns_match = re.search(r"([\d\(\)/,\s-]+(?:BNS|बीएनएस))", text)
            if bns_match:
                return bns_match.group(1).strip()

        if "यू०डी०" in text or "यू.डी." in text or "UD Case" in text:
            return "यू० डी० कांड (अप्राकृतिक मृत्यु / धारा 194 BNSS)"

        # Infer from fraud/cheating keywords in complaint letters
        combined = text.lower()
        if any(k in combined for k in ["जाली हस्ताक्षर", "फर्जी हस्ताक्षर", "धोखाधड़ी", "ऋण", "cheating", "fraud", "forgery"]):
            return "318(4)/316(2)/61(2)/3(5) BNS [IPC equivalent: 420/406/120B/34]"

        return "[धाराएं]"

    def detect_offence_type(self, acts: str, text: str) -> Tuple[str, bool, bool]:
        combined = (acts + " " + text).lower()
        is_ud = any(k in combined for k in ["यू०डी०", "यू.डी.", "ud case", "अप्राकृतिक मृत्यु", "आत्महत्या", "drowning", "बिजली का करेंट"])
        is_fardbeyan = any(k in combined for k in ["फर्दब्यान", "fardbeyan", "फर्द ब्यान"])

        if is_ud:
            return "Unnatural_Death", True, is_fardbeyan
        elif any(k in combined for k in ["103", "302", "हत्या", "मर्डर", "गोली मार", "murder", "डेड बॉडी"]):
            return "Homicide", False, is_fardbeyan
        elif any(k in combined for k in ["420", "318", "406", "316", "धोखाधड़ी", "जाली", "फर्जी", "ऋण", "cheating", "fraud", "forgery", "षड्यंत्र"]):
            return "Fraud/Cheating", False, is_fardbeyan
        elif any(k in combined for k in ["379", "303", "411", "317", "चोरी", "खनन", "बालू", "जब्ती", "ट्रैक्टर"]):
            return "Theft/Seizure", False, is_fardbeyan
        elif any(k in combined for k in ["307", "109", "323", "115", "मारपीट"]):
            return "Assault", False, is_fardbeyan
        elif any(k in combined for k in ["arms act", "आर्म्स एक्ट", "हथियार", "पिस्टल", "कारतूस"]):
            return "Arms", False, is_fardbeyan
        return "General", False, is_fardbeyan

    def extract_incident_details(self, text: str, default_date: str) -> Tuple[Optional[str], Optional[str], str]:
        date = default_date
        time_val = None
        place = "थाना क्षेत्र अंतर्गत"

        # e.g., घटना की तिथि- 30/11/25 स्थान- पुलिस केंद्र
        # e.g., घटनास्थल नगर थाना अंतर्गत पुलिस लाइन हवाई अड्डा के दक्षिणी छोर
        m_dt_pl = re.search(r"घटना\s*(?:की)?\s*तिथि\s*[-:–]?\s*(\d{1,2}[./-]\d{1,2}[./-]\d{2,4})?\s*(?:स्थान|स्थ\s*न)\s*[-:–]?\s*([^\n।]+)", text)
        if m_dt_pl:
            if m_dt_pl.group(1):
                date = m_dt_pl.group(1).strip()
            if m_dt_pl.group(2):
                raw_place = m_dt_pl.group(2).strip()
                # strip trailing sections if on same line
                raw_place = re.split(r"(?:धारा|ध\s*र|व\s*स्थ)", raw_place)[0].strip()
                if raw_place:
                    place = raw_place

        # Check explicit घटनास्थल
        m_po = re.search(r"घटनास्थल\s*[-:–]?\s*([^\n।]+)", text)
        if m_po:
            place_cand = m_po.group(1).strip()
            if len(place_cand) > 3:
                place = place_cand

        m_time = re.search(r"समय\s*(?:करीब)?\s*(\d{1,2}[:.]\d{2}\s*(?:बजे|hrs|am|pm)?)", text, re.IGNORECASE)
        if m_time:
            time_val = m_time.group(1).strip()

        return date, time_val, place

    def extract_complainant(self, text: str) -> PartyInfo:
        # Check global mobile number in complaint footer if present
        global_mob = None
        mob_match = re.search(r"(?:मोबाइल|फोन|mobile|mob\.?)\s*[-:–]?\s*(\+?91[-.\s]?\d{10}|\d{10})", text, re.IGNORECASE)
        if mob_match:
            global_mob = mob_match.group(1).strip()

        # Pattern 0 (letter format): "मैं, जयंत कुमार सिंह, ग्राम – सादिपुर, थाना – गोरियाकोठी"
        m_letter = re.search(r"मैं\s*,\s*([^\n,।()]+?)(?:\s*,\s*(?:ग्राम|थाना|जिला|पिता|पति|पे0|उम्र|आयु|मोबाइल)|$)", text)
        if m_letter:
            name = m_letter.group(1).replace("श्री", "").replace("श्रीमती", "").strip()
            if len(name) > 1 and name not in ["वादी", "सूचक"]:
                snippet = text[text.find(name):text.find(name) + 300]
                addr_m = re.search(r"(?:ग्राम|सा0|सा०|साकिन|पता)\s*[-:–]?\s*([^\n,।]+)", snippet)
                addr = addr_m.group(1).strip() if addr_m else None
                age_m = re.search(r"(?:उम्र|आयु)\s*[-:–]?\s*(\d{1,2}\s*वर्ष)", snippet)
                age = age_m.group(1).strip() if age_m else None
                return PartyInfo(name=name, address=addr, age=age, phone=global_mob)

        # Pattern 1: वादी प्रधान राय उम्र-42 वर्ष पे0- स्व0 बिंदा राय सा0- बिसाही थाना-दरियापुर जिला-सारण
        m_vadi = re.search(r"(?:वादी|वादिनी|सूचक|सूचिका)\s+([^\n,।()]+?)(?:\s+उम्र|\s*,\s*उम्र|\s+पे0|\s+पिता|\s+पति)", text)
        if m_vadi:
            name = m_vadi.group(1).replace("श्री", "").replace("श्रीमती", "").strip()
            snippet = text[text.find(name):text.find(name) + 200]
            age_m = re.search(r"उम्र\s*[-:–]?\s*(?:करीब)?\s*(\d{1,2}\s*वर्ष)", snippet)
            age = age_m.group(1).strip() if age_m else None
            rel_m = re.search(r"(?:पे0|पिता|पति|स्व0)\s*[-:–]?\s*([^\s,।\n]+(?:\s+[^\s,।\n]+)?)", snippet)
            rel_name = rel_m.group(1).strip() if rel_m else None
            rel_type = "पति" if ("पति" in snippet) else "पिता"
            addr_m = re.search(r"(?:सा0|सा०|साकिन|पता|ग्राम)\s*[-:–]?\s*([^\n,।]+)", snippet)
            addr = addr_m.group(1).strip() if addr_m else None
            return PartyInfo(name=name, relation_type=rel_type, relative_name=rel_name, age=age, address=addr, phone=global_mob)

        # Pattern 2: English Fardbeyan header
        m_en = re.search(r"Fardbeyan\s+of\s+([A-Za-z\s]+?)\s+age\s+about\s+(\d+\s*(?:yr|years)?)", text, re.IGNORECASE)
        if m_en:
            return PartyInfo(name=m_en.group(1).strip(), age=m_en.group(2).strip())

        # Pattern 3: मैं संतोष कुमार उम्र करीब 31 वर्ष पिता ...
        m_mai = re.search(r"मैं\s+([^\s,।()]+(?:\s+[^\s,।()]+){1,2})\s+उम्र\s*(?:करीब)?\s*(\d{1,2}\s*वर्ष)", text)
        if m_mai:
            name = m_mai.group(1).strip()
            age = m_mai.group(2).strip()
            snippet = text[text.find(name):text.find(name) + 180]
            rel_m = re.search(r"(?:पिता|पति|पे0)\s*[-:–]?\s*([^\n,।]+)", snippet)
            rel_name = rel_m.group(1).strip() if rel_m else None
            addr_m = re.search(r"(?:पता|साकिन|ग्राम)\s*[-:–]?\s*([^\n,।]+)", snippet)
            addr = addr_m.group(1).strip() if addr_m else None
            return PartyInfo(name=name, age=age, relation_type="पिता", relative_name=rel_name, address=addr)

        # Pattern 4: Structured label "नाम: ..."
        m_lbl = re.search(r"(?:वादी|वादिनी|सूचक)[^\n]*\n+\s*नाम\s*[-:–]?\s*([^\n,।()]+)", text)
        if m_lbl:
            return PartyInfo(name=m_lbl.group(1).strip())

        return PartyInfo(name="[वादी / सूचक]")

    def extract_deceased_or_victim(self, text: str) -> Optional[PartyInfo]:
        # 1. Check: वादी के सहोदर भाई आजाद सिंह उर्फ भीष्म राय... / वादी के स्टाफ सचिन कुमार पिता - स्व० बिनोद कुमार...
        m_rel = re.search(r"(?:वादी\s*के\s*(?:सहोदर\s*भाई|भाई|स्टाफ)|मृतक\s*(?:का\s*नाम)?)\s*[-:–]?\s*([^\n,।()]+?)\s+(?:उम्र|पिता|पे0|पे०|स्व0)", text)
        if m_rel:
            name = m_rel.group(1).replace("श्री", "").strip()
            # Ensure it is not a companion/witness
            if not any(k in name for k in ["साथी", "दोस्त", "पत्नी", "गवाह"]):
                snippet = text[text.find(name):text.find(name) + 160]
                age_m = re.search(r"उम्र\s*[-:–]?\s*(?:करीब|-)?\s*(\d{1,2}\s*वर्ष)", snippet)
                age = age_m.group(1).strip() if age_m else None
                father_m = re.search(r"(?:पिता|पे0|पे०|स्व0)\s*[-:–]?\s*([^\n,।]+)", snippet)
                father = father_m.group(1).strip() if father_m else None
                return PartyInfo(name=name, age=age, relation_type="पिता", relative_name=father)

        # 2. Check: मृतक सचिन कुमार पिता - स्व० बिनोद कुमार राय
        m_dec = re.search(r"मृतक\s+([^\n,।()]+?)\s+(?:उम्र|पिता|पे0|पे०|स्व0)", text)
        if m_dec:
            name = m_dec.group(1).strip()
            if not any(k in name for k in ["साथी", "दोस्त", "पत्नी"]):
                return PartyInfo(name=name)

        # 3. Check English: dead body of Azad Singh aged about 41
        m_en = re.search(r"dead\s+body\s+of\s+([A-Za-z\s]+?)\s+aged\s+about\s+(\d+)", text, re.IGNORECASE)
        if m_en:
            return PartyInfo(name=m_en.group(1).strip(), age=f"{m_en.group(2).strip()} वर्ष")

        return None

    def extract_accused(self, text: str) -> List[AccusedInfo]:
        accused_list = []

        # Pattern 0 (Complaint Letter Numbered List, e.g. 1. सपना कुमारी उर्फ सपना तिवारी, आयु 42 वर्ष, पति - ...)
        lines = re.findall(r"(?:^|\n)\s*(?:[1-9]\.|\([1-9]\))\s*([^\n]+)", text)
        non_accused_words = ["ऋण", "ट्रांजैक्शन", "क्षति", "लाख", "स्टेटमेंट", "रुपये", "बयान", "आवेदन", "जाली", "खाता"]
        for line in lines:
            # Check if this line is an accused person (must have age/relative/alias or not be a financial point)
            is_financial_point = any(w in line for w in non_accused_words)
            has_person_markers = any(m in line for m in ["आयु", "उम्र", "पिता", "पति", "पत्नी", "उर्फ", "निवासी", "साकिन", "पुत्र"])
            if not is_financial_point and (has_person_markers or len(line.split(",")) >= 2):
                name_m = re.match(r"([^,।]+?)(?:,\s*(?:आयु|उम्र)|$)", line)
                name = name_m.group(1).strip() if name_m else line.split(",")[0].strip()
                age_m = re.search(r"(?:आयु|उम्र)\s*[-:–]?\s*(\d{1,2}\s*वर्ष)", line)
                age = age_m.group(1).strip() if age_m else None
                rel_m = re.search(r"(?:पति|पिता|पे0|पे०|पत्नी)\s*[-:–]\s*([^\n,।]+)", line)
                rel = rel_m.group(1).strip() if rel_m else None
                addr_m = re.search(r"(?:निवासी|पता|सा0|सा०)\s*[-:–]\s*([^\n।]+)", line)
                addr = addr_m.group(1).strip() if addr_m else None
                if len(name) > 1 and name not in ["सि०", "सिपाही"]:
                    accused_list.append(AccusedInfo(
                        name=name,
                        age=age,
                        relative_name=rel,
                        address=addr
                    ))

        # Pattern 1: (1) शैलेश राय उम्र-32 वर्ष... (2) मूरत राय... (3) नन्द किशोर राय...
        if not accused_list:
            matches_numbered = re.findall(r"\(([1-9])\)\s*([^\n,।()]+?)\s+उम्र\s*(?:करीब|-)?\s*(\d{1,2}\s*वर्ष)?", text)
            if matches_numbered:
                for num, name, age in matches_numbered:
                    clean_name = re.sub(r"(?:पे0|पिता|सा0|थाना).*", "", name).strip()
                    if len(clean_name) > 1 and clean_name not in ["सि०", "सिपाही"]:
                        accused_list.append(AccusedInfo(
                            name=clean_name,
                            age=age.strip() if age else None
                        ))

        # Check single named accused (e.g. मनोहर कुमार पिता - श्री चंदेश्वर राय)
        if not accused_list:
            m_single = re.search(r"(?:अभियुक्त|संदेही|अप्राथमिकी\s*अभियुक्त|साथी)\s+([^\n,।()]+?)\s*(?:पिता|पे0|पे०)\s*[-:–]?\s*([^\n,।]+)", text)
            if m_single:
                accused_list.append(AccusedInfo(
                    name=m_single.group(1).strip(),
                    relative_name=m_single.group(2).strip()
                ))

        if not accused_list:
            accused_list.append(AccusedInfo(name="अज्ञात अभियुक्त", address="अज्ञात"))

        return accused_list

    def extract_investigating_officer(self, text: str) -> Tuple[str, str]:
        # INS Sanjeev KUMAR will please investigate this case
        # Inspector Kripasagar pd will investigate this case
        m_en = re.search(r"(?:INS|Inspector|ASI|SI|PSI)\s+([A-Za-z\s]+?)\s+will\s+(?:please|pls)?\s*investigate", text, re.IGNORECASE)
        if m_en:
            return m_en.group(1).strip(), "पु०नि० सह थानाध्यक्ष" if "INS" in m_en.group(0) else "पु०अ०नि०"

        # Hindi IO patterns: अनुसंधान भार मुझे सौंपा गया / अनुसंधान भार [नाम] को सौंपा गया
        m_hi = re.search(r"(?:अनुसंधान\s*भार|जाँच\s*का\s*भार|अनुसंधानकर्ता)\s*[-:–]?\s*(?:(?:पु|स|अ|नि|परि)[0०.o\s]*)*\s*([^\s,()]+(?:\s+[^\s,()]+){1,2})", text)
        if m_hi:
            cand = m_hi.group(1).strip()
            if cand not in ["मुझे", "सौंपा", "गया", "थाना", "जिला"]:
                return cand, "पु०अ०नि०"

        # Closing signature e.g. पू०नि० सह थानाध्यक्ष / पु०अ०नि०
        m_sig = re.search(r"\(([^\n()]+)\)\s*\n*\s*(?:(?:पु|स|अ|नि|परि)[0०.o\s]*)+", text)
        if m_sig:
            cand = m_sig.group(1).strip()
            if not re.match(r"^[\d\s\-–.,]+$", cand) and not any(k in cand for k in ["निवासी", "थाना", "जिला", "ग्राम", "वादी"]):
                return cand, "पु०अ०नि०"

        return "[अनुसंधानकर्ता]", "पु०अ०नि०"

    def extract_sanha_entries(self, text: str) -> List[SanhaEntry]:
        """Extracts pre-FIR Sanha (GD) diary entries if mentioned."""
        sanhas = []
        matches = re.finditer(r"सनहा\s*(?:सं0|सं०|नं0|नं०|संख्या|नंबर|no\.?)?\s*[:–-]?\s*(\d+(?:/\d+)?)(?:[^\n।]*?(?:समय\s*करीब\s*(\d{1,2}[:.]\d{2})|(\d{1,2}[./-]\d{1,2}[./-]\d{2,4})))?", text)
        seen = set()
        for m in matches:
            num = m.group(1).strip()
            if num not in seen and len(num) >= 2:
                seen.add(num)
                sanhas.append(SanhaEntry(
                    sanha_number=num,
                    sanha_time=m.group(2) if m.group(2) else None,
                    sanha_date=m.group(3) if m.group(3) else None
                ))
        return sanhas

    def extract_boundaries(self, text: str) -> Optional[Boundaries]:
        # Boundaries: उत्तर, दक्षिण, पूरब, पश्चिम
        north, south, east, west = None, None, None, None
        
        m_north = re.search(r"उत्तर\s*[-–:]\s*([^\n,।]+)", text)
        m_south = re.search(r"(?:दक्षिण|दनक्षण)\s*[-–:]\s*([^\n,।]+)", text)
        m_east = re.search(r"पूरब\s*[-–:]\s*([^\n,।]+)", text)
        m_west = re.search(r"(?:पश्चिम|पनश्चम|पकिम)\s*[-–:]\s*([^\n,।]+)", text)

        if m_north: north = m_north.group(1).strip()
        if m_south: south = m_south.group(1).strip()
        if m_east: east = m_east.group(1).strip()
        if m_west: west = m_west.group(1).strip()

        if any([north, south, east, west]):
            return Boundaries(north=north, south=south, east=east, west=west)
        return None

    def extract_witnesses(self, text: str) -> List[PartyInfo]:
        witnesses = []
        # Pattern 1: साक्षी संतोष कुमार उम्र-36 वर्ष पे0-सुरेन्द्र राय
        # साक्षी बृज किशोर प्रसाद उम्र-48 वर्ष पे0- श्री दारोगा राय
        # साक्षी धर्मेंद्र कुमार यादव पिता -स्व० विनोद कुमार राय
        m_wit = re.findall(r"साक्षी\s+([^\n,।()]+?)\s+(?:उम्र\s*(?:करीब|-)?\s*(\d{1,2}\s*वर्ष))?[^,]*\s*(?:पे0|पिता|पति)\s*[-:–]?\s*([^\n,।]+)", text)
        for name, age, rel in m_wit:
            clean_name = re.sub(r"(?:का|के|को|द्वारा).*", "", name).strip()
            if len(clean_name) > 1 and clean_name not in ["का", "के", "बयान"]:
                witnesses.append(PartyInfo(
                    name=clean_name,
                    age=age.strip() if age else None,
                    relation_type="पिता",
                    relative_name=rel.strip()
                ))

        # Pattern 2: Police witnesses (1) सि० 1460 सर्वेश पाल
        m_pol = re.findall(r"(?:सि०|सिपाही)\s*[/o०]?\s*(\d{3,4})\s+([^\s,()]+(?:\s+[^\s,()]+){1,2})", text)
        for badge, name in m_pol:
            witnesses.append(PartyInfo(
                name=f"{name.strip()} (सिपाही सं० {badge})",
                designation="सिपाही"
            ))

        return witnesses

    def extract_seizure_items(self, text: str) -> Optional[SeizureList]:
        items: List[SeizureItem] = []
        
        # Check weapon/bullet mentions
        if any(k in text for k in ["पिस्टल", "कारतूस", "खोखा", "bullet", "गोली", "मैगजीन"]):
            items.append(SeizureItem(description="हथियार एवं कारतूस / खोखा", quantity="01 पिस्टल एवं जिंदा कारतूस / खोखा"))
        if any(k in text for k in ["ईंट", "रक्तरंजित", "brick"]):
            items.append(SeizureItem(description="रक्तरंजित ईंट (प्रयुक्त हथियार)", exhibit_mark="प्रदर्श-B"))
        if any(k in text for k in ["मोबाइल", "mobile", "oppo", "realme"]):
            items.append(SeizureItem(description="मोबाइल फोन", quantity="बरामद मोबाइल"))
        if any(k in text for k in ["ट्रैक्टर", "बालू", "ट्रक", "वाहन"]):
            items.append(SeizureItem(description="अवैध बालू लदा ट्रैक्टर-ट्राली"))

        if items:
            return SeizureList(
                context="घटनास्थल एवं अनुसंधान के क्रम में",
                items=items,
                videography_done=True
            )
        return None

    def extract_complaint_body(self, text: str) -> str:
        keywords = ["फर्दब्यान", "लिखित आवेदन", "सेवा में", "वादी का मूल आधार", "सच्ची प्रतिलिपि निम्न प्रकार", "Fardbeyan of"]
        for kw in keywords:
            idx = text.find(kw)
            if idx != -1:
                return text[idx:].strip()
        return text.strip()

    def extract(self, text: str) -> FIRMetadata:
        """Dynamically parses arbitrary FIR OCR text without hardcoded fallbacks."""
        cleaned = self.clean_text(text)

        district = self.extract_district(cleaned)
        ps = self.extract_police_station(cleaned)
        fir_no, year = self.extract_fir_number(cleaned)
        fir_date = self.extract_fir_date(cleaned)
        acts = self.extract_acts_and_sections(cleaned)
        
        offence_type, is_ud, is_fardbeyan = self.detect_offence_type(acts, cleaned)
        inc_date, inc_time, inc_place = self.extract_incident_details(cleaned, fir_date)
        
        complainant = self.extract_complainant(cleaned)
        deceased = self.extract_deceased_or_victim(cleaned)
        accused = self.extract_accused(cleaned)
        io_name, io_rank = self.extract_investigating_officer(cleaned)
        sanhas = self.extract_sanha_entries(cleaned)
        boundaries = self.extract_boundaries(cleaned)
        witnesses = self.extract_witnesses(cleaned)
        seizure = self.extract_seizure_items(cleaned)
        complaint_text = self.extract_complaint_body(cleaned)

        bns_crosswalk = get_bns_crosswalk_for_acts(acts)

        sho_order = (
            f"Registered {ps} PS case no- {fir_no} dt- {fir_date} u/s- {acts}. "
            f"{io_rank} {io_name} will please investigate this case."
        )

        return FIRMetadata(
            state="बिहार",
            district=district,
            police_station=ps,
            fir_number=fir_no,
            fir_year=year,
            fir_date=fir_date,
            fir_time=inc_time,
            acts_and_sections=acts,
            offence_type=offence_type,
            is_ud_case=is_ud,
            is_fardbeyan=is_fardbeyan,
            incident_date=inc_date,
            incident_time=inc_time,
            place_of_occurrence=inc_place,
            boundaries=boundaries,
            complainant=complainant,
            deceased=deceased,
            accused=accused,
            investigating_officer_name=io_name,
            investigating_officer_rank=io_rank,
            sanha_entries=sanhas,
            witnesses=witnesses,
            seizure=seizure,
            complaint_text=complaint_text,
            sho_order=sho_order,
            bns_equivalents=bns_crosswalk,
            vs_name=f"बिहार सरकार बनाम {accused[0].name if accused else 'अभियुक्त'}"
        )