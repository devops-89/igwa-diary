"""
Data Models and Schemas for IGWA Police Case Diary Module.
Zero hardcoding: fully dynamic models driven by input OCR and metadata.
"""

from typing import Dict, List, Optional, Any
from pydantic import BaseModel, Field, field_validator, model_validator


# Daily closure statement of a Case Diary. Appended only when the diary is locked.
DIARY_CLOSING_STATEMENT = "आज का कांड दैनिकी लिखना बंद किया। अनुसंधान जारी है।"


class PartyInfo(BaseModel):
    name: str = Field(..., description="नाम")
    relation_type: Optional[str] = Field(None, description="पिता / पति / पे० / स्व०")
    relative_name: Optional[str] = Field(None, description="पिता/पति का नाम")
    age: Optional[str] = Field(None, description="उम्र (उदा० 42 वर्ष)")
    gender: Optional[str] = Field(None, description="लिंग (पुरुष/महिला)")
    address: Optional[str] = Field(None, description="साकिन/ग्राम/निवास पता")
    police_station: Optional[str] = Field(None, description="थाना")
    district: Optional[str] = Field(None, description="जिला")
    phone: Optional[str] = Field(None, description="मोबाइल नंबर")
    designation: Optional[str] = Field(None, description="पद / पदनाम (पु०नि०, पु०अ०नि० आदि यदि पुलिसकर्मी हो)")


class AccusedInfo(BaseModel):
    name: str = Field("अज्ञात", description="अभियुक्त का नाम")
    alias: Optional[str] = Field(None, description="उपनाम / उर्फ")
    relation_type: Optional[str] = Field(None, description="पिता/पति")
    relative_name: Optional[str] = Field(None, description="पिता/पति का नाम")
    age: Optional[str] = Field(None, description="उम्र")
    address: Optional[str] = Field(None, description="पता / ग्राम / साकिन")
    vehicle_details: Optional[str] = Field(None, description="वाहन विवरण (उदा० मोटरसाइकिल, ट्रैक्टर, जेसीबी)")
    status: Optional[str] = Field("फरार", description="स्थिति: फरार / गिरफ्तार / हिरासत / उपस्थापन")


class SeizureItem(BaseModel):
    description: str = Field(..., description="जप्त सामान का विवरण")
    quantity: Optional[str] = Field(None, description="मात्रा")
    exhibit_mark: Optional[str] = Field(None, description="प्रदर्श मार्क (उदा० प्रदर्श-A, प्रदर्श-B)")
    chassis_no: Optional[str] = Field(None, description="चेचिस नंबर")
    engine_no: Optional[str] = Field(None, description="इंजन नंबर")
    reg_no: Optional[str] = Field(None, description="रजिस्ट्रेशन नंबर")


class SeizureList(BaseModel):
    context: Optional[str] = Field(None, description="प्रसंग (उदा० घटनास्थल से, छापामारी के क्रम में, अभियुक्त के पास से)")
    date_time: Optional[str] = Field(None, description="जप्ती की तिथि व समय")
    location: Optional[str] = Field(None, description="जप्ती का स्थान")
    witnesses: List[PartyInfo] = Field(default_factory=list, description="जप्ती सूची के साक्षी")
    items: List[SeizureItem] = Field(default_factory=list, description="जप्त सामानों की सूची")
    videography_done: bool = Field(True, description="BNSS धारा 105 के अनुसार वीडियोग्राफी संपन्न")


class InquestReport(BaseModel):
    """मृत्यु समीक्षा रिपोर्ट / सुरतेहाल (प्रपत्र 137 / नियम 199(ख) / धारा 194 BNSS / 174 CrPC)"""
    case_ref_and_time: Optional[str] = Field(None, description="1. थाना केश निर्देश एवं जाँच की तिथि और समय")
    deceased_details: Optional[str] = Field(None, description="2. मृतक का नाम, पिता का नाम, निवास, लगभग उम्र, लिंग")
    location_found: Optional[str] = Field(None, description="3. जहाँ शव पाया गया वह स्थान, समय और तिथि")
    body_condition: Optional[str] = Field(None, description="4. शव का विवरण एवं स्थिति (ऊँचाई, आँख, बाल, आदि)")
    injuries_marks: Optional[str] = Field(None, description="5. शरीर पर दिखाई देने वाली चोट/घाव/गोली का विवरण")
    suspicion_circumstances: Optional[str] = Field(None, description="6. कूटकर्म/संदेह की परिस्थितियाँ")
    belongings_clothes: Optional[str] = Field(None, description="7. वस्त्र, आभूषण एवं सामग्रियों की सूची")
    witnesses_opinion: Optional[str] = Field(None, description="8. मृत्यु के कारण के संबंध में गवाहों की राय")
    io_opinion: Optional[str] = Field(None, description="9. मृत्यु के कारण के संबंध में पुलिस पदाधिकारी की राय")


class Boundaries(BaseModel):
    north: Optional[str] = Field(None, description="उत्तर दिशा")
    south: Optional[str] = Field(None, description="दक्षिण दिशा")
    east: Optional[str] = Field(None, description="पूरब दिशा")
    west: Optional[str] = Field(None, description="पश्चिम दिशा")


class SanhaEntry(BaseModel):
    """सनहा / स्टेशन डायरी प्रविष्टि (GD Entry before FIR)"""
    sanha_number: str = Field(..., description="सनहा सं० (उदा० 1292, 901/26)")
    sanha_date: Optional[str] = Field(None, description="सनहा तिथि")
    sanha_time: Optional[str] = Field(None, description="सनहा समय")
    content: Optional[str] = Field(None, description="सनहा का संक्षिप्त विवरण")


class FIRMetadata(BaseModel):
    """Structured Metadata extracted from any Police FIR / OCR Text."""
    state: str = Field("बिहार", description="राज्य")
    district: str = Field(..., description="जिला")
    police_station: str = Field(..., description="थाना")
    fir_number: str = Field(..., description="प्रथम इत्तिला रिपोर्ट सं०")
    fir_year: Optional[str] = Field(None, description="वर्ष")
    fir_date: str = Field(..., description="दिनांक (DD/MM/YY या DD.MM.YY)")
    fir_time: Optional[str] = Field(None, description="प्राथमिकी दर्ज समय")
    acts_and_sections: str = Field(..., description="धाराएं (उदा० 103(1)/61(2)/3(5) BNS & 27 arms act)")
    
    # Offence classification
    offence_type: str = Field("General", description="अपराध प्रकार: Homicide, Theft/Seizure, Unnatural_Death, Assault, Arms, General")
    is_ud_case: bool = Field(False, description="क्या यह यू०डी० कांड (अप्राकृतिक मृत्यु) है?")
    is_fardbeyan: bool = Field(False, description="क्या प्राथमिकी फर्दब्यान पर आधारित है?")
    
    # Event & Crime Scene
    incident_date: Optional[str] = Field(None, description="घटना की तिथि")
    incident_time: Optional[str] = Field(None, description="घटना का समय")
    place_of_occurrence: str = Field(..., description="घटनास्थल")
    distance_from_ps: Optional[str] = Field(None, description="थाना से दूरी व दिशा")
    boundaries: Optional[Boundaries] = Field(None, description="घटनास्थल चौहद्दी")

    # Parties
    complainant: PartyInfo = Field(..., description="वादी / सूचक का विवरण")
    accused: List[AccusedInfo] = Field(default_factory=list, description="अभियुक्तगण")
    deceased: Optional[PartyInfo] = Field(None, description="मृतक / पीड़ित (यदि हत्या या UD केस हो)")
    witnesses: List[PartyInfo] = Field(default_factory=list, description="साक्षीगण")
    
    # Investigating Officer
    investigating_officer_name: str = Field(..., description="अनुसंधानकर्ता (IO) का नाम")
    investigating_officer_rank: str = Field("पु०अ०नि०", description="IO पदनाम (पु०नि०, पु०अ०नि०, पु०स०अ०नि० आदि)")
    sho_name: Optional[str] = Field(None, description="थानाध्यक्ष का नाम")
    
    # Prior Sanha / GD Entry
    sanha_entries: List[SanhaEntry] = Field(default_factory=list, description="पूर्व सनहा प्रविष्टियां")

    # Content & Attachments
    complaint_text: str = Field(..., description="वादी का फर्दब्यान / लिखित आवेदन / स्वलिखित बयान (मूल आधार)")
    sho_order: Optional[str] = Field(None, description="थानाध्यक्ष का प्राथमिकी दर्ज एवं अनुसंधान सौंपने का आदेश")
    seizure: Optional[SeizureList] = Field(None, description="जप्ती सूची")
    inquest: Optional[InquestReport] = Field(None, description="मृत्यु समीक्षा रिपोर्ट")
    
    # Weapons & Evidence
    weapons_recovered: Optional[List[str]] = Field(default_factory=list, description="बरामद हथियार/कारतूस/प्रदर्श")
    evidence_images: Optional[List[str]] = Field(default_factory=list, description="साक्ष्य/जप्ती/घटनास्थल की तस्वीरें (URL, local path, or base64)")
    cctv_details: Optional[str] = Field(None, description="CCTV फुटेज / पेनड्राइव / डिजिटल साक्ष्य विवरण")
    confession_details: Optional[str] = Field(None, description="अभियुक्त का स्वीकारोक्ति बयान विवरण")
    
    # Extra legal meta
    bns_equivalents: Optional[List[Dict[str, str]]] = Field(default_factory=list, description="BNS एवं BNSS कानूनी समकक्ष")
    special_case_no: Optional[str] = Field(None, description="विशेष रिपोर्ट केस सं०")
    vs_name: Optional[str] = Field(None, description="बनाम")
    supplement_label: Optional[str] = Field(None, description="पूरक दैनिकी लेबल (उदा० पूरक-02)")


class CaseDiaryEntry(BaseModel):
    """Single row/paragraph in the Case Diary Form 120A"""
    para_number: str = Field(..., description="पैरा संख्या जैसे (01), (02)")
    date: Optional[str] = Field(None, description="तिथि (बाएं कॉलम हेतु)")
    time: Optional[str] = Field(None, description="समय (बाएं कॉलम हेतु)")
    title: Optional[str] = Field(None, description="Gemini-generated short Hindi title (left column); for progress entries")
    action_location: Optional[str] = Field(None, description="कार्रवाई/स्थान हेडिंग (बाएं कॉलम e.g. प्राथमिकी, घटनास्थल, जप्ती)")
    content: str = Field(..., description="अन्वेषण का अभिलेख (दाएं कॉलम का मुख्य पाठ)")
    images: Optional[List[str]] = Field(default_factory=list, description="साक्ष्य/प्रदर्श/जप्ती की तस्वीरें (file path, URL, or base64)")
    evidence_refs: Optional[List[Dict[str, Any]]] = Field(default_factory=list, description="गैर-छवि साक्ष्य संलग्नक (PDF, audio, video, document references)")
    entry_id: Optional[str] = Field(None, description="MongoDB Entry _id")
    created_at: Optional[str] = Field(None, description="Entry creation timestamp (ISO)")
    updated_at: Optional[str] = Field(None, description="Entry update timestamp (ISO)")


class CaseDiary(BaseModel):
    """Complete Formatted Case Diary (अनुसूची 47, प्रपत्र सं० 120 अ / आ० ह० प्रपत्र सं० 30 अ)"""
    diary_number: str = Field("01", description="केस दैनिकी सं० (उदा० 01, 02, 03)")
    form_title: str = Field("अनुसूची 47, प्रपत्र सं० 120 अ / आ० ह० प्रपत्र सं० 30 अ (नियम - 164)")
    supplement_label: Optional[str] = Field(None, description="पूरक लेबल (उदा० पूरक -02)")
    state: str = Field("बिहार")
    district: str = Field(...)
    police_station: str = Field(...)
    fir_number: str = Field(...)
    fir_date: str = Field(...)
    acts_and_sections: str = Field(...)
    incident_date: Optional[str] = Field(None)
    incident_place: Optional[str] = Field(None)
    special_case_no: Optional[str] = Field(None)
    vs_name: Optional[str] = Field("बिहार सरकार")
    investigating_officer_name: str = Field(...)
    investigating_officer_rank: str = Field(...)
    submission_date: Optional[str] = Field(None, description="समर्पित तिथि (e.g. 05/10/24)")
    diary_date: Optional[str] = Field(None, description="दैनिकी की जांच तिथि (DD/MM/YY or YYYY-MM-DD)")
    is_locked: bool = Field(False, description="Whether diary is explicitly locked")
    locked_at: Optional[str] = Field(None, description="Locking timestamp")
    locking_signature: Optional[Dict[str, Any]] = Field(None, description="Digital signature metadata when locked")
    entries: List[CaseDiaryEntry] = Field(default_factory=list)
    bns_guidance: Optional[List[str]] = Field(default_factory=list)


def clean_payload_keys(d: Dict[str, Any]) -> Dict[str, Any]:
    """Normalizes all dictionary keys (lower, stripped, spaces/dots replaced with underscores)."""
    cleaned = {}
    for k, v in d.items():
        std_key = str(k).strip().lower().replace(".", "").replace(" ", "_").replace("-", "_")
        cleaned[std_key] = v
        cleaned[k] = v
    return cleaned


def parse_fir_metadata_from_dict(raw: Dict[str, Any]) -> Optional[FIRMetadata]:
    """
    Intelligently extracts and normalizes an FIRMetadata instance from any arbitrary dictionary,
    whether provided by the Flutter app team, OCR pipeline, or external MongoDB document.
    Handles exact NestJS metadata fields:
    - fir Number / Case Number
    - Police station
    - District
    - FIR Date
    - Case type
    - Incident Date
    - Incident location.
    - legal section
    - Complaint name
    - accused persons
    - fir Document
    - title
    """
    if not isinstance(raw, dict):
        return None

    # Check if target is inside a nested container
    src = raw
    for key in ["metadata", "fir_metadata", "ocr_metadata", "ocr_result", "data", "payload"]:
        if isinstance(raw.get(key), dict) and len(raw[key]) > 0:
            src = {**raw[key], **{k: v for k, v in raw.items() if k != key and k not in raw[key]}}
            break

    c_src = clean_payload_keys(src)

    # Helper to resolve string from potential multilingual object {en, hi, org}
    def _to_str(val: Any, default: str = "") -> str:
        if isinstance(val, dict):
            return str(val.get("hi") or val.get("en") or val.get("org") or default).strip()
        if val is None:
            return default
        return str(val).strip()

    # 1. Police Station & District
    ps_raw = c_src.get("police_station") or c_src.get("policestation") or c_src.get("ps") or "थाना"
    police_station = _to_str(ps_raw, "थाना").replace("थाना", "").strip() or "थाना"

    dist_raw = c_src.get("district") or c_src.get("dist") or "जिला"
    district = _to_str(dist_raw, "जिला")

    # 2. FIR Number / Case Number & Date
    fir_no = _to_str(
        c_src.get("fir_number") or c_src.get("firnumber") or
        c_src.get("case_number") or c_src.get("casenumber") or "01"
    )
    fir_date = _to_str(c_src.get("fir_date") or c_src.get("firdate") or c_src.get("date") or "")
    fir_time = _to_str(c_src.get("fir_time") or c_src.get("firtime") or "")

    # 3. Legal Sections
    secs = (
        c_src.get("legal_section") or c_src.get("legalsection") or
        c_src.get("legal_sections") or c_src.get("legalsections") or
        c_src.get("acts_and_sections") or c_src.get("actsandsections") or
        c_src.get("sections") or "BNS"
    )
    if isinstance(secs, list):
        acts_and_sections = ", ".join(str(s).strip() for s in secs if s)
    else:
        acts_and_sections = _to_str(secs, "BNS")

    # 4. Incident Location / Place of Occurrence
    po = _to_str(
        c_src.get("incident_location") or c_src.get("incidentlocation") or
        c_src.get("place_of_occurrence") or c_src.get("crime_scene") or
        "थाना क्षेत्र अंतर्गत"
    )

    # 5. Complaint Name / Complainant
    comp_raw = (
        c_src.get("complaint_name") or c_src.get("complaintname") or
        c_src.get("complainant_name") or c_src.get("complainantname") or
        c_src.get("complainant") or c_src.get("firregisteredby") or
        c_src.get("fir_registered_by") or c_src.get("vadi_name") or "वादी"
    )
    if isinstance(comp_raw, PartyInfo):
        complainant = comp_raw
    elif isinstance(comp_raw, dict):
        if "name" in comp_raw:
            complainant = PartyInfo(
                name=_to_str(comp_raw.get("name"), "वादी"),
                relation_type=_to_str(comp_raw.get("relation_type")),
                relative_name=_to_str(comp_raw.get("relative_name")),
                age=_to_str(comp_raw.get("age")),
                gender=_to_str(comp_raw.get("gender")),
                address=_to_str(comp_raw.get("address")),
                police_station=_to_str(comp_raw.get("police_station")),
                district=_to_str(comp_raw.get("district")),
                phone=_to_str(comp_raw.get("phone"))
            )
        else:
            complainant = PartyInfo(name=_to_str(comp_raw, "वादी"))
    else:
        complainant = PartyInfo(name=_to_str(comp_raw, "वादी"))

    # 6. Accused Persons
    accused_list: List[AccusedInfo] = []
    acc_raw = (
        c_src.get("accused_persons") or c_src.get("accusedpersons") or
        c_src.get("accused_names") or c_src.get("accusednames") or
        c_src.get("accused") or c_src.get("accused_list")
    )
    if isinstance(acc_raw, dict):
        names = acc_raw.get("hi") or acc_raw.get("en") or acc_raw.get("org") or []
        if isinstance(names, list):
            acc_raw = names
        else:
            acc_raw = [names]
    
    if isinstance(acc_raw, list):
        for it in acc_raw:
            if isinstance(it, AccusedInfo):
                accused_list.append(it)
            elif isinstance(it, dict):
                accused_list.append(AccusedInfo(
                    name=_to_str(it.get("name") or it.get("accused_name"), "अज्ञात"),
                    alias=_to_str(it.get("alias")),
                    relative_name=_to_str(it.get("relative_name")),
                    relation_type=_to_str(it.get("relation_type")),
                    age=_to_str(it.get("age")),
                    address=_to_str(it.get("address")),
                    status=_to_str(it.get("status") or "फरार")
                ))
            elif it:
                accused_list.append(AccusedInfo(name=str(it).strip()))
    elif acc_raw:
        accused_list.append(AccusedInfo(name=str(acc_raw).strip()))
    
    if not accused_list:
        accused_list = [AccusedInfo(name="अज्ञात")]

    # 7. Investigating Officer
    io_name = _to_str(
        c_src.get("investigating_officer_name") or c_src.get("investigatingofficer") or
        c_src.get("io_name") or c_src.get("investigating_officer") or "अनुसंधान पदाधिकारी"
    )
    io_rank = _to_str(
        c_src.get("investigating_officer_rank") or c_src.get("investigatingofficerrank") or
        c_src.get("io_rank") or "पु०अ०नि०"
    )

    # 8. Dates & Classifications
    incident_date = _to_str(c_src.get("incident_date") or c_src.get("incidentdate") or fir_date)
    incident_time = _to_str(c_src.get("incident_time") or c_src.get("incidenttime"))
    offence_type = _to_str(c_src.get("case_type") or c_src.get("casetype") or c_src.get("offence_type") or "CRIMINAL")
    state = _to_str(c_src.get("state") or "बिहार")

    # 9. Complaint Text / Narrative / Document Narrative / Application
    application_text = _to_str(
        c_src.get("application") or c_src.get("application_text") or c_src.get("applicationtext") or ""
    )
    complaint_text = application_text or _to_str(
        c_src.get("complaint_text") or c_src.get("complainttext") or
        c_src.get("document_narrative") or c_src.get("casepreview") or
        c_src.get("case_preview") or c_src.get("fir_text") or
        c_src.get("full_text") or c_src.get("narrative") or ""
    )

    # If no raw narrative/application was passed, synthesize a fallback FIR application from the metadata
    if not complaint_text or not complaint_text.strip():
        accused_names_str = ", ".join([a.name for a in accused_list]) if accused_list else "अज्ञात व्यक्तियों"
        title_subject = c_src.get("title") or f"{acts_and_sections} के अंतर्गत प्राथमिकी दर्ज करने"
        complaint_text = (
            f"सेवा में,\n"
            f"थाना प्रभारी / थानाध्यक्ष महोदय,\n"
            f"{police_station} थाना, जिला - {district}।\n\n"
            f"विषय: {title_subject} के संबंध में आवेदन।\n\n"
            f"महाशय,\n"
            f"सविनय निवेदन है कि मैं, {complainant.name}, {police_station} थाना क्षेत्र का निवासी हूँ। "
            f"दिनांक {incident_date or fir_date} को स्थान {po} पर घटना घटित हुई। "
            f"उक्त घटना में नामजद अभियुक्तगण {accused_names_str} की संलिप्तता पाई गई है। "
            f"अतः श्रीमान से सादर प्रार्थना है कि उक्त घटना के संबंध में धारा {acts_and_sections} के तहत "
            f"प्राथमिकी दर्ज कर नामजद अभियुक्तों के विरुद्ध कठोर कानूनी कार्रवाई की जाए।"
        )

    # 10. Evidence Images / Document
    images = (
        c_src.get("evidence_images") or c_src.get("evidenceimages") or
        c_src.get("supportedurls") or c_src.get("supported_urls") or
        c_src.get("images") or []
    )
    if isinstance(images, str):
        images = [images]
    elif not isinstance(images, list):
        images = []


    # Construct and return validated model
    return FIRMetadata(
        state=state,
        district=district,
        police_station=police_station,
        fir_number=fir_no,
        fir_date=fir_date,
        fir_time=fir_time or None,
        acts_and_sections=acts_and_sections,
        offence_type=offence_type,
        incident_date=incident_date or None,
        incident_time=incident_time or None,
        place_of_occurrence=po,
        complainant=complainant,
        accused=accused_list,
        investigating_officer_name=io_name,
        investigating_officer_rank=io_rank,
        complaint_text=complaint_text,
        evidence_images=images
    )


class ExtractMetadataRequest(BaseModel):
    fir_text: Optional[str] = Field(None, description="FIR या आवेदन का कच्चा पाठ / OCR टेक्स्ट")
    full_text: Optional[str] = Field(None, description="OCR API alias for fir_text")
    text: Optional[str] = Field(None, description="Generic alias for fir_text")
    metadata: Optional[FIRMetadata] = Field(None, description="संरचित या अपस्ट्रीम OCR से परिवर्तित मेटाडेटा")
    evidence_images: Optional[List[str]] = Field(default_factory=list, description="साक्ष्य/प्रदर्श तस्वीरें (Optional: image URLs, local paths, or base64)")
    case_id: Optional[str] = Field(None, description="Existing case MongoDB _id if already created")
    caseId: Optional[str] = Field(None, description="CamelCase alias for case_id")
    user_id: Optional[str] = Field(None, description="Investigating Officer user ID")
    save_to_db: bool = Field(True, description="Whether to persist case and diary into MongoDB")
    api_key: Optional[str] = Field(None, description="Optional LLM API Key (Gemini/OpenAI/Groq). If omitted, env var or fallback is used.")
    provider: Optional[str] = Field(None, description="LLM provider: gemini | openai | groq | openrouter")
    model: Optional[str] = Field(None, description="Model override (e.g. gemini-1.5-flash, gpt-4o-mini)")

    @model_validator(mode="before")
    @classmethod
    def normalize_keys(cls, data: Any) -> Any:
        if isinstance(data, dict):
            # Normalize caseId alias
            if data.get("caseId") and not data.get("case_id"):
                data["case_id"] = data["caseId"]
            if data.get("userId") and not data.get("user_id"):
                data["user_id"] = data["userId"]

            # Normalize evidence images
            if data.get("evidenceImages") and not data.get("evidence_images"):
                data["evidence_images"] = data["evidenceImages"]

            # Extract fir_text from any aliases
            if not data.get("fir_text"):
                for alias in ["full_text", "text", "ocr_text", "fir_ocr", "content", "document_text"]:
                    if data.get(alias) and isinstance(data[alias], str):
                        data["fir_text"] = data[alias]
                        break
                if not data.get("fir_text"):
                    for container_key in ["ocr_data", "ocr_result", "data", "result", "payload"]:
                        container = data.get(container_key)
                        if isinstance(container, dict):
                            if container.get("full_text") and isinstance(container["full_text"], str):
                                data["fir_text"] = container["full_text"]
                                break
                            elif container.get("text") and isinstance(container["text"], str):
                                data["fir_text"] = container["text"]
                                break

            # If payload has OCR metadata (either under 'metadata' or top-level)
            if not isinstance(data.get("metadata"), FIRMetadata):
                parsed = parse_fir_metadata_from_dict(data)
                if parsed and (parsed.police_station != "थाना" or parsed.fir_number != "01" or parsed.acts_and_sections != "BNS"):
                    data["metadata"] = parsed

        return data


class GenerateDiaryRequest(BaseModel):
    fir_text: Optional[str] = Field(None, description="FIR या आवेदन का कच्चा पाठ")
    full_text: Optional[str] = Field(None, description="OCR API alias for fir_text")
    text: Optional[str] = Field(None, description="Generic alias for fir_text")
    metadata: Optional[FIRMetadata] = Field(None, description="संरचित या एडिटेड मेटाडेटा")
    evidence_images: Optional[List[str]] = Field(default_factory=list, description="साक्ष्य/प्रदर्श तस्वीरें (Optional: image URLs, local paths, or base64)")
    diary_number: str = Field("01", description="केस दैनिकी संख्या (उदा० 01, 02, 03)")
    use_bns_modern: bool = Field(True, description="आधुनिक BNS/BNSS धाराओं व नियमों का उल्लेख जोड़ें")
    custom_io_name: Optional[str] = Field(None, description="यदि IO का नाम बदलना हो")
    custom_io_rank: Optional[str] = Field(None, description="यदि IO का पद बदलना हो")
    custom_entries: Optional[List[CaseDiaryEntry]] = Field(None, description="यदि कोई अतिरिक्त कस्टम पैरा जोड़ना हो")
    case_id: Optional[str] = Field(None, description="Existing case MongoDB _id if linking to existing case")
    caseId: Optional[str] = Field(None, description="CamelCase alias for case_id")
    user_id: Optional[str] = Field(None, description="Investigating Officer user ID")
    userId: Optional[str] = Field(None, description="CamelCase alias for user_id")
    save_to_db: bool = Field(True, description="Whether to persist case and diary into MongoDB")
    raw_payload: Optional[Dict[str, Any]] = Field(None, description="Raw input payload for MongoDB case document")
    api_key: Optional[str] = Field(None, description="Optional LLM API Key for primary extraction")
    provider: Optional[str] = Field(None, description="LLM provider: gemini | openai | groq | openrouter")
    model: Optional[str] = Field(None, description="Model override")

    @model_validator(mode="before")
    @classmethod
    def normalize_keys(cls, data: Any) -> Any:
        if isinstance(data, dict):
            # Save raw payload dictionary copy
            if not data.get("raw_payload"):
                data["raw_payload"] = dict(data)

            # Normalize caseId and userId aliases
            if data.get("caseId") and not data.get("case_id"):
                data["case_id"] = data["caseId"]
            if data.get("userId") and not data.get("user_id"):
                data["user_id"] = data["userId"]
            if data.get("diaryNumber") and not data.get("diary_number"):
                data["diary_number"] = str(data["diaryNumber"])

            # Normalize evidence images
            if data.get("evidenceImages") and not data.get("evidence_images"):
                data["evidence_images"] = data["evidenceImages"]

            # Extract fir_text if present
            if not data.get("fir_text"):
                for alias in ["full_text", "text", "ocr_text", "fir_ocr", "content", "document_text"]:
                    if data.get(alias) and isinstance(data[alias], str):
                        data["fir_text"] = data[alias]
                        break
                if not data.get("fir_text"):
                    for container_key in ["ocr_data", "ocr_result", "data", "result", "payload"]:
                        container = data.get(container_key)
                        if isinstance(container, dict):
                            if container.get("full_text") and isinstance(container["full_text"], str):
                                data["fir_text"] = container["full_text"]
                                break
                            elif container.get("text") and isinstance(container["text"], str):
                                data["fir_text"] = container["text"]
                                break

            # If metadata not already instantiated as FIRMetadata, parse from dict
            if not isinstance(data.get("metadata"), FIRMetadata):
                parsed = parse_fir_metadata_from_dict(data)
                if parsed:
                    data["metadata"] = parsed

        return data


class DiaryEntryResponse(BaseModel):
    """Single diary paragraph entry in the API response."""
    para_number:     str           = Field(..., description="पैरा संख्या e.g. (1), (2)")
    action_location: Optional[str] = Field(None, description="Left-column tag e.g. प्राथमिकी, घटनास्थल")
    content:         str           = Field(..., description="Full paragraph text (Hindi)")


class CaseDiaryResponse(BaseModel):
    """Stripped-down diary object returned to the Flutter/App team."""
    diary_number: str                       = Field("01", description="Case Diary number")
    summary: Optional[str] = Field(None, description="Saved diary summary")
    entries:      List[DiaryEntryResponse]  = Field(default_factory=list, description="Ordered list of diary paragraphs")


class CaseListItem(BaseModel):
    id: str
    status: Optional[str]
    title: Optional[str]
    firNumber: Optional[str]
    firDate: Optional[str]
    firDocument: Optional[str]
    policeStation: Optional[str]
    district: Optional[str]
    firRegisteredBy: Optional[str]
    accusedPersons: list[str]
    legalSections: list[str]
    incidentDate: Optional[str]
    incidentLocation: Optional[str]
    assignedToId: Optional[str]
    assignedAt: Optional[str]
    assignedById: Optional[str]
    casePreview: Optional[str]
    summary: Optional[str]
    casePdfUrl: Optional[str]
    deletedAt: Optional[str]
    createdAt: Optional[str]
    updatedAt: Optional[str]


class CaseListMeta(BaseModel):
    total: int
    page: int
    limit: int
    totalPages: int


class CaseListResponse(BaseModel):
    success: bool
    statusCode: int
    data: list[CaseListItem]
    meta: CaseListMeta


class ApiResponse(BaseModel):
    success:          bool
    message:          str
    case_id:          Optional[str]              = Field(None, description="MongoDB _id of the saved Case document")
    diary_id:         Optional[str]              = Field(None, description="MongoDB _id of the saved Case Diary document")
    pdf_download_url: Optional[str]              = Field(None, description="Vercel Blob URL of the cumulative case PDF (null if the upload failed)")
    download_url:     Optional[str]              = Field(None, description="Alias for pdf_download_url")
    diary_pdf_url:    Optional[str]              = Field(None, description="Vercel Blob URL of this diary's own PDF")
    diary_reused:     Optional[bool]             = Field(False, description="True if the FIR already had a diary and none was created")
    pdf_status:       Optional[str]              = Field(None, description="current | failed")
    pdf_error:        Optional[str]              = Field(None, description="Why the PDF was not published")
    retry_pdf_url:    Optional[str]              = Field(None, description="POST here to publish the PDF without resubmitting")
    db_saved:         Optional[bool]             = Field(False, description="True if case + diary saved to MongoDB")
    case_diary:       Optional[CaseDiaryResponse]= Field(None, description="Generated diary paragraphs")
    markdown:         Optional[str]              = Field(None, description="Markdown version of the diary")
    pdf_base64:       Optional[str]              = Field(None, description="Base64-encoded Form 120A PDF bytes")
    # kept for internal use, excluded from the Flutter-facing docs
    metadata:         Optional[FIRMetadata]      = Field(None, exclude=True)
    _full_diary:      Optional[CaseDiary]        = None


class AddProgressRequest(BaseModel):
    """
    Request schema to add an investigation progress entry.
    Only `progress` is required. Date/time are captured automatically from the
    server clock (Asia/Kolkata). Title is auto-generated by Gemini.
    """
    progress: str = Field(..., min_length=1, description="अन्वेषण प्रगति विवरण / Investigation progress text (required, non-empty)")

    model_config = {
        "json_schema_extra": {
            "examples": [{"progress": "घटनास्थल पर CCTV फुटेज की खोजबीन की गई।"}]
        }
    }

    # ---- kept internal / resolved by the API layer, NOT exposed in Swagger ----
    # activity_date, activity_time, action_location, evidence_ids, created_by, diary_id
    # are resolved automatically and not part of the public request schema.


class UpdateProgressRequest(BaseModel):
    """Request schema to update an investigation progress entry (when diary is OPEN)."""
    description: Optional[str] = Field(None, description="Updated investigation progress description")
    action_location: Optional[str] = Field(None, description="Updated left-column action/location label")
    activity_date: Optional[str] = Field(None, description="Updated investigation activity date")
    activity_time: Optional[str] = Field(None, description="Updated investigation activity time")
    evidence_ids: Optional[List[str]] = Field(None, description="Updated associated evidence IDs")
    updated_by: Optional[str] = Field(None, description="Updating User / Officer ID")
    reason: Optional[str] = Field(None, description="Reason for edit / amendment")


class LockDiaryRequest(BaseModel):
    """Request schema to explicitly lock/close a Case Diary with digital signature."""
    signature_data: Optional[str] = Field(None, description="Digital signature string, hash, or base64 image")


class ChatMessageRequest(BaseModel):
    """Request schema to record a chat history message scoped to a case & user."""
    user_id: Optional[str] = Field(None, description="User / Investigating Officer ID")
    role: str = Field(..., description="Message role: user | assistant | system")
    content: str = Field(..., description="Message text")
    diary_id: Optional[str] = Field(None, description="Optional associated diary ID")
    metadata: Optional[Dict[str, Any]] = Field(default_factory=dict, description="Optional extra metadata")


# ==============================================================================
# Paraphrasing API (stateless)
# ==============================================================================

PARAPHRASE_MAX_CHARS = 5000


class ParaphraseRequest(BaseModel):
    """Request schema for stateless text paraphrasing."""
    text: str = Field(..., min_length=1, max_length=PARAPHRASE_MAX_CHARS, description="Hindi, English or mixed text to paraphrase")

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text cannot be empty or whitespace.")
        return value


class ParaphraseData(BaseModel):
    paraphrased_text: str


class ParaphraseResponse(BaseModel):
    success: bool
    data: ParaphraseData
