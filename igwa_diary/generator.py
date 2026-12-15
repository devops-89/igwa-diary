"""
Dynamic Police Case Diary (केस दैनिकी) Generator for IGWA.
Generates authentic Form 120A (अनुसूची 47, प्रपत्र 120 अ) Case Diaries
under BNSS Section 192 (formerly CrPC Section 172) based purely on input metadata.
"""

import re
from typing import List, Optional, Dict
from igwa_diary.models import FIRMetadata, CaseDiary, CaseDiaryEntry, DIARY_CLOSING_STATEMENT
from igwa_diary.bns_mapper import get_investigation_checklist

_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def _format_police_date(value: Optional[str]) -> Optional[str]:
    """Converts ISO YYYY-MM-DD dates to DD/MM/YY for official police diary prose."""
    if not value or not isinstance(value, str):
        return value
    m = _ISO_DATE_RE.fullmatch(value.strip())
    if not m:
        return value
    year, month, day = m.groups()
    return f"{day}/{month}/{year[2:]}"


class CaseDiaryGenerator:
    """Generates structured Case Diary 01 and subsequent diaries dynamically."""

    def __init__(self):
        pass

    def generate_diary_01(self, meta: FIRMetadata, use_bns_modern: bool = True) -> CaseDiary:
        """
        Dynamically generates Case Diary 01 strictly following Page 1 of the official Bihar Police Form 120A reference:
        - Left Column: ONLY 'दिनांक', date, and 'कांड दैनिकी अवलोकन'.
        - Right Column: Exactly TWO numbered paragraphs:
          (01) Opening paragraph (commencement of Case Diary).
          (02) Consolidated 'कांड दैनिकी अवलोकन' narrative with all verified FIR/case details.
        The daily closure statement is NOT added here; it is appended as (03) when
        the diary is locked.
        Never fabricates unverified inspections, witness statements, raids, or arrests.
        """
        entries: List[CaseDiaryEntry] = []
        bnss_ref = " (धारा 192 BNSS)" if use_bns_modern else " (धारा 172 CrPC)"
        seizure_law = "धारा 105 एवं 107 BNSS" if use_bns_modern else "धारा 102/100 CrPC"

        fir_date_disp = _format_police_date(meta.fir_date) or meta.fir_date
        incident_date_disp = _format_police_date(meta.incident_date) or fir_date_disp

        # -------------------------------------------------------------
        # Para (01): Opening Paragraph (Commencement of Case Diary)
        # -------------------------------------------------------------
        ps_label = meta.police_station if meta.police_station.endswith("थाना") else f"{meta.police_station} थाना"
        para_1_content = (
            f"आज का कांड दैनिकी लिखना प्रारंभ किया। "
            f"थानाध्यक्ष महोदय के आदेशानुसार {ps_label} कांड सं०-{meta.fir_number} "
            f"दिनांक-{fir_date_disp} धारा-{meta.acts_and_sections} का अनुसंधान भार ग्रहण कर "
            f"अनुसंधान प्रक्रिया प्रारंभ किया{bnss_ref}।"
        )
        entries.append(CaseDiaryEntry(
            para_number="(01)",
            date=fir_date_disp,
            time=meta.fir_time or None,
            action_location="",
            content=para_1_content
        ))

        # -------------------------------------------------------------
        # Para (02): Consolidated कांड दैनिकी अवलोकन
        # -------------------------------------------------------------
        vadi_doc = "फर्दब्यान" if meta.is_fardbeyan else "लिखित आवेदन"
        accused_names_str = ", ".join([a.name for a in meta.accused if a.name]) if meta.accused else "अज्ञात अभियुक्त"

        c = meta.complainant
        vadi_details = f"{c.name}"
        if c.age:
            vadi_details += f" उम्र-{c.age}"
        if c.relative_name:
            vadi_details += f" {c.relation_type or 'पिता'}- {c.relative_name}"
        if c.address:
            vadi_details += f" सा०- {c.address}"
        if c.police_station:
            vadi_details += f" थाना- {c.police_station}"
        if c.district:
            vadi_details += f" जिला- {c.district}"

        obs_parts: List[str] = [
            f"यह कांड वादी {vadi_details} के {vadi_doc} के आधार पर "
            f"{ps_label} (जिला-{meta.district}) में कांड सं०-{meta.fir_number} "
            f"दिनांक-{fir_date_disp} को धारा {meta.acts_and_sections} के अंतर्गत "
            f"{accused_names_str} के विरुद्ध दर्ज किया गया है। "
            f"घटना की तिथि {incident_date_disp} एवं घटनास्थल {meta.place_of_occurrence} अंकित है।"
        ]

        # The application is a source document: inserted exactly as received, and omitted
        # together with its heading when none was received.
        if meta.complaint_text and meta.complaint_text.strip():
            obs_parts.append(
                f"वादी द्वारा प्रस्तुत मूल {vadi_doc} का विवरण निम्न प्रकार है :-\n"
                f"{meta.complaint_text}"
            )

        if meta.sho_order and meta.sho_order.strip():
            obs_parts.append(f"थानाध्यक्ष का आदेश: {meta.sho_order.strip()}")

        if meta.sanha_entries:
            sanha_strs = [
                f"सनहा सं०-{s.sanha_number}" + (f" दिनांक-{s.sanha_date}" if s.sanha_date else "")
                for s in meta.sanha_entries
            ]
            obs_parts.append(f"पूर्व सनहा प्रविष्टि विवरण: {', '.join(sanha_strs)}।")

        b = meta.boundaries
        if b and (b.north or b.south or b.east or b.west):
            boundary_lines = ["अंकित घटनास्थल की चौहद्दी निम्न प्रकार है :-"]
            if b.north:
                boundary_lines.append(f"उत्तर – {b.north}")
            if b.south:
                boundary_lines.append(f"दक्षिण – {b.south}")
            if b.east:
                boundary_lines.append(f"पूरब – {b.east}")
            if b.west:
                boundary_lines.append(f"पश्चिम – {b.west}")
            obs_parts.append("\n".join(boundary_lines))

        if meta.seizure and meta.seizure.items:
            items_lines = [
                f"{idx}. {it.description}"
                + (f" ({it.exhibit_mark})" if it.exhibit_mark else "")
                + (f" — {it.quantity}" if it.quantity else "")
                for idx, it in enumerate(meta.seizure.items, 1)
            ]
            obs_parts.append(
                f"अंकित जप्ती/प्रदर्श विवरण [{seizure_law}] निम्न प्रकार है :-\n"
                + "\n".join(items_lines)
            )

        if meta.deceased or meta.is_ud_case:
            dec = meta.deceased or meta.complainant
            obs_parts.append(
                f"मृतक/पीड़ित विवरण: {dec.name}"
                + (f", पे०-{dec.relative_name}" if dec.relative_name else "")
                + (f", उम्र-{dec.age}" if dec.age else "")
                + "।"
            )

        if meta.witnesses:
            w_names = ", ".join([w.name for w in meta.witnesses if w.name])
            if w_names:
                obs_parts.append(f"प्राथमिकी में अंकित साक्षीगण: {w_names} (बयान/सत्यापन अनुसंधान में अपेक्षित)।")

        para_2_content = "\n\n".join(obs_parts)
        entries.append(CaseDiaryEntry(
            para_number="(02)",
            date=fir_date_disp,
            time=None,
            action_location="कांड दैनिकी अवलोकन",
            content=para_2_content,
            images=meta.evidence_images or [],
            application_text=meta.complaint_text or None,
        ))

        checklist = get_investigation_checklist(meta.acts_and_sections, is_ud_case=meta.is_ud_case)

        return CaseDiary(
            diary_number="01",
            form_title="अनुसूची 47, प्रपत्र सं० 120 अ / आ० ह० प्रपत्र सं० 30 अ (नियम – 164)",
            supplement_label=getattr(meta, "supplement_label", None) or None,
            state=meta.state,
            district=meta.district,
            police_station=meta.police_station,
            fir_number=meta.fir_number,
            fir_date=meta.fir_date,
            acts_and_sections=meta.acts_and_sections,
            incident_date=meta.incident_date or meta.fir_date,
            incident_place=meta.place_of_occurrence,
            special_case_no=meta.special_case_no or "",
            vs_name=meta.vs_name or "बिहार सरकार",
            investigating_officer_name=meta.investigating_officer_name,
            investigating_officer_rank=meta.investigating_officer_rank,
            submission_date=meta.fir_date,
            diary_date=meta.fir_date,
            entries=entries,
            bns_guidance=checklist
        )

    def generate_subsequent_diary(
        self,
        meta: FIRMetadata,
        diary_number: str = "02",
        previous_diary_date: Optional[str] = None,
        actions_list: Optional[List[Dict[str, str]]] = None,
        use_bns_modern: bool = True,
        start_para_number: Optional[int] = None,
        diary_date: Optional[str] = None,
        include_closure: bool = False
    ) -> CaseDiary:
        """
        Generates Case Diary 02, 03, etc., following standard police procedure:
        - Continuous sequential paragraph numbering across diaries (never restarts at 01)
        - First paragraph acknowledging previous diary submission
        - Only actual recorded/verified activities from actions_list (never fabricates events)
        """
        prev_date = previous_diary_date or meta.fir_date
        prev_num = str(int(diary_number) - 1).zfill(2)
        target_date = diary_date or meta.fir_date

        entries: List[CaseDiaryEntry] = []
        para_idx = start_para_number if start_para_number is not None else 4

        # Opening paragraph: Submission acknowledgment of previous diary
        entries.append(CaseDiaryEntry(
            para_number=f"({para_idx:02d})",
            date=target_date,
            time=None,
            action_location="",
            content=f"आज का कांड दैनिकी लिखना प्रारंभ किया, इस कांड का कांड दैनिकी संख्या-{prev_num} दिनांक- {prev_date} को समर्पित किया जा चुका है।"
        ))
        para_idx += 1

        if actions_list:
            for act in actions_list:
                entries.append(CaseDiaryEntry(
                    para_number=f"({para_idx:02d})",
                    date=act.get("date") or target_date,
                    time=act.get("time") or None,
                    action_location=act.get("tag") or act.get("action_location") or "अन्वेषण प्रगति",
                    content=act.get("content", "")
                ))
                para_idx += 1

        if include_closure:
            entries.append(CaseDiaryEntry(
                para_number=f"({para_idx:02d})",
                date=target_date,
                time=None,
                action_location="",
                content=DIARY_CLOSING_STATEMENT
            ))

        supp_lbl = getattr(meta, "supplement_label", None) or f"पूरक-{diary_number}"
        return CaseDiary(
            diary_number=str(int(diary_number)).zfill(2),
            form_title="अनुसूची 47, प्रपत्र सं० 120 अ / आ० ह० प्रपत्र सं० 30 अ (नियम – 164)",
            supplement_label=supp_lbl,
            state=meta.state,
            district=meta.district,
            police_station=meta.police_station,
            fir_number=meta.fir_number,
            fir_date=meta.fir_date,
            acts_and_sections="पूर्ववत",
            incident_date="पूर्ववत",
            incident_place="पूर्ववत",
            special_case_no=meta.special_case_no or "",
            vs_name=meta.vs_name or "बिहार सरकार",
            investigating_officer_name=meta.investigating_officer_name,
            investigating_officer_rank=meta.investigating_officer_rank,
            submission_date=target_date,
            diary_date=target_date,
            entries=entries
        )

    def generate(self, meta: FIRMetadata, diary_number: str = "01", use_bns_modern: bool = True, start_para_number: Optional[int] = None, diary_date: Optional[str] = None) -> CaseDiary:
        """Main dispatcher."""
        if diary_number in ["01", "1"]:
            return self.generate_diary_01(meta, use_bns_modern=use_bns_modern)
        return self.generate_subsequent_diary(
            meta,
            diary_number=diary_number,
            use_bns_modern=use_bns_modern,
            start_para_number=start_para_number,
            diary_date=diary_date
        )
