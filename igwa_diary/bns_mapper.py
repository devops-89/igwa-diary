"""
BNS & BNSS Legal Bridge and Statutory Mapper for Indian Police Investigations.
Provides mappings between IPC (1860) <-> BNS (2023) and CrPC (1973) <-> BNSS (2023),
along with procedural guidance for Investigating Officers (IOs).
"""

from typing import Dict, List, Optional
import re

# Comprehensive IPC -> BNS Mapping
IPC_TO_BNS_MAP: Dict[str, Dict[str, str]] = {
    # Offences against Property
    "379": {"bns": "303(2)", "name": "Theft (चोरी)", "bailable": "No", "cognizable": "Yes"},
    "380": {"bns": "305", "name": "Theft in dwelling house (आवास गृह में चोरी)", "bailable": "No", "cognizable": "Yes"},
    "381": {"bns": "306", "name": "Theft by clerk or servant (सेवक द्वारा चोरी)", "bailable": "No", "cognizable": "Yes"},
    "411": {"bns": "317(2)", "name": "Dishonestly receiving stolen property (चुराई संपत्ति प्राप्त करना)", "bailable": "No", "cognizable": "Yes"},
    "414": {"bns": "317(5)", "name": "Assisting in concealment of stolen property (चोरी की संपत्ति छुपाने में सहायता)", "bailable": "No", "cognizable": "Yes"},
    "420": {"bns": "318(4)", "name": "Cheating and dishonestly inducing delivery of property (धोखाधड़ी/ठगी)", "bailable": "No", "cognizable": "Yes"},
    "406": {"bns": "316(2)", "name": "Criminal breach of trust (आपराधिक विश्वासघात)", "bailable": "No", "cognizable": "Yes"},
    "392": {"bns": "309", "name": "Robbery (डकैती/लूट)", "bailable": "No", "cognizable": "Yes"},
    "395": {"bns": "310(2)", "name": "Dacoity (डकैती)", "bailable": "No", "cognizable": "Yes"},
    "397": {"bns": "311", "name": "Robbery/dacoity with attempt to cause death or grievous hurt (घातक हथियार से डकैती/लूट)", "bailable": "No", "cognizable": "Yes"},
    
    # Offences against Human Body
    "302": {"bns": "103(1)", "name": "Murder (हत्या)", "bailable": "No", "cognizable": "Yes"},
    "304": {"bns": "105", "name": "Culpable homicide not amounting to murder (गैर इरादतन हत्या)", "bailable": "No", "cognizable": "Yes"},
    "304A": {"bns": "106(1)", "name": "Causing death by negligence (लापरवाही से मृत्यु)", "bailable": "Yes", "cognizable": "Yes"},
    "304B": {"bns": "80", "name": "Dowry death (दहेज मृत्यु)", "bailable": "No", "cognizable": "Yes"},
    "307": {"bns": "109", "name": "Attempt to murder (हत्या का प्रयास)", "bailable": "No", "cognizable": "Yes"},
    "323": {"bns": "115(2)", "name": "Voluntarily causing hurt (स्वेच्छापूर्वक चोट पहुँचाना)", "bailable": "Yes", "cognizable": "No"},
    "324": {"bns": "118(1)", "name": "Causing hurt by dangerous weapons (खतरनाक हथियार से चोट)", "bailable": "No", "cognizable": "Yes"},
    "325": {"bns": "117(2)", "name": "Voluntarily causing grievous hurt (गंभीर चोट पहुँचाना)", "bailable": "Yes", "cognizable": "Yes"},
    "326": {"bns": "118(2)", "name": "Voluntarily causing grievous hurt by dangerous weapons (हथियार से गंभीर चोट)", "bailable": "No", "cognizable": "Yes"},
    "341": {"bns": "126(2)", "name": "Wrongful restraint (सदोष अवरोध)", "bailable": "Yes", "cognizable": "Yes"},
    "342": {"bns": "127(2)", "name": "Wrongful confinement (सदोष परिरोध)", "bailable": "Yes", "cognizable": "Yes"},
    "363": {"bns": "137(2)", "name": "Kidnapping (अपहरण)", "bailable": "Yes", "cognizable": "Yes"},
    "364": {"bns": "140(1)", "name": "Kidnapping or abducting in order to murder (हत्या के उद्देश्य से अपहरण)", "bailable": "No", "cognizable": "Yes"},
    "364A": {"bns": "140(2)", "name": "Kidnapping for ransom (फिरौती के लिए अपहरण)", "bailable": "No", "cognizable": "Yes"},
    "365": {"bns": "140(3)", "name": "Kidnapping with intent to confine secretly (गुप्त परिरोध हेतु अपहरण)", "bailable": "No", "cognizable": "Yes"},

    # Offences against Women & Children
    "354": {"bns": "74", "name": "Assault or criminal force to woman with intent to outrage modesty (महिला की लज्जा भंग)", "bailable": "No", "cognizable": "Yes"},
    "354A": {"bns": "75", "name": "Sexual harassment (यौन उत्पीड़न)", "bailable": "Yes/No", "cognizable": "Yes"},
    "354B": {"bns": "76", "name": "Assault with intent to disrobe (विवस्त्र करने का प्रयास)", "bailable": "No", "cognizable": "Yes"},
    "354D": {"bns": "78", "name": "Stalking (पीछा करना)", "bailable": "Yes (1st)", "cognizable": "Yes"},
    "376": {"bns": "64", "name": "Rape (बलात्कार)", "bailable": "No", "cognizable": "Yes"},
    "498A": {"bns": "85", "name": "Husband or relative subjecting woman to cruelty (विवाहिता पर क्रूरता)", "bailable": "No", "cognizable": "Yes"},

    # Public Tranquility & Common Intention
    "34": {"bns": "3(5)", "name": "Acts done by several persons in furtherance of common intention (समान आशय)", "bailable": "-", "cognizable": "-"},
    "120B": {"bns": "61(2)", "name": "Criminal conspiracy (आपराधिक षड्यंत्र)", "bailable": "-", "cognizable": "-"},
    "143": {"bns": "189(2)", "name": "Unlawful assembly (विधि विरुद्ध जनसमूह)", "bailable": "Yes", "cognizable": "Yes"},
    "147": {"bns": "191(2)", "name": "Rioting (बलवा)", "bailable": "Yes", "cognizable": "Yes"},
    "148": {"bns": "191(3)", "name": "Rioting armed with deadly weapon (घातक हथियार से बलवा)", "bailable": "Yes", "cognizable": "Yes"},
    "149": {"bns": "190", "name": "Common object in unlawful assembly (विधि विरुद्ध जमाव का सामान्य उद्देश्य)", "bailable": "-", "cognizable": "-"},
    "504": {"bns": "352", "name": "Intentional insult with intent to provoke breach of peace (शांति भंग हेतु अपमान)", "bailable": "Yes", "cognizable": "No"},
    "506": {"bns": "351(2)", "name": "Criminal intimidation (आपराधिक धमकी)", "bailable": "Yes", "cognizable": "No"},
    "279": {"bns": "281", "name": "Rash driving on a public way (उतावलेपन/लापरवाही से वाहन चलाना)", "bailable": "Yes", "cognizable": "Yes"},
    "337": {"bns": "125(a)", "name": "Causing hurt by endangering life (मानव जीवन संकट में डालकर चोट)", "bailable": "Yes", "cognizable": "Yes"},
    "338": {"bns": "125(b)", "name": "Causing grievous hurt by endangering life (मानव जीवन संकट में डालकर गंभीर चोट)", "bailable": "Yes", "cognizable": "Yes"},
}

# CrPC -> BNSS Procedural Mapping
CRPC_TO_BNSS_MAP: Dict[str, Dict[str, str]] = {
    "154": {
        "bnss": "173",
        "title": "Information in cognizable cases / FIR (प्राथमिकी)",
        "guidance": "इलेक्ट्रॉनिक संचार (e-FIR) से प्राप्त सूचना पर 3 दिनों के भीतर हस्ताक्षर अनिवार्य है।"
    },
    "41": {
        "bnss": "35",
        "title": "When police may arrest without warrant (बिना वारंट गिरफ्तारी)",
        "guidance": "7 वर्ष से कम सजा वाले अपराधों में BNSS 35(3) [पूर्व 41A] के तहत उपस्थिति का नोटिस देना अनिवार्य है।"
    },
    "41A": {
        "bnss": "35(3)",
        "title": "Notice of appearance before police officer (उपस्थिति का नोटिस)",
        "guidance": "अभियुक्त को नोटिस तामील कराएं और अनुपालन की स्थिति दैनिकी में दर्ज करें।"
    },
    "100": {
        "bnss": "105",
        "title": "Search and Seizure with mandatory videography (तलाशी एवं जप्ती)",
        "guidance": "विशेष निर्देश: BNSS धारा 105 के अंतर्गत तलाशी, जप्ती तथा जप्ती सूची तैयार करने की ऑडियो-वीडियो रिकॉर्डिंग (मोबाइल/कैमरा द्वारा) अनिवार्य है!"
    },
    "102": {
        "bnss": "107",
        "title": "Power of police officer to seize certain property (संपत्ति जप्ती की शक्ति)",
        "guidance": "जप्त संपत्ति की पूरी सूची, पहचान चिह्न, चेचिस/इंजन नंबर एवं गवाहों के हस्ताक्षर अनिवार्य हैं।"
    },
    "160": {
        "bnss": "179",
        "title": "Police officer's power to require attendance of witnesses (साक्षी को नोटिस)",
        "guidance": "15 वर्ष से कम, 60 वर्ष से अधिक, महिला या दिव्यांग व्यक्ति को उनके निवास स्थान पर ही पूछताछ की जाएगी।"
    },
    "161": {
        "bnss": "180",
        "title": "Examination of witnesses by police (साक्षियों की परीक्षा / बयान)",
        "guidance": "साक्षियों का बयान ऑडियो-वीडियो इलेक्ट्रॉनिक माध्यम से भी रिकॉर्ड किया जा सकता है।"
    },
    "164": {
        "bnss": "183",
        "title": "Recording of confessions and statements by Magistrate (दंडाधिकारी के समक्ष बयान)",
        "guidance": "यौन अपराधों एवं गंभीर मामलों में पीड़िता का 183 BNSS बयान यथाशीघ्र न्यायालय में दर्ज कराएं।"
    },
    "172": {
        "bnss": "192",
        "title": "Diary of proceedings in investigation / Case Diary (केस दैनिकी)",
        "guidance": "केस दैनिकी प्रतिदिन पृष्ठबद्ध (paginated) लिखी जाएगी तथा तिथि, समय, प्रस्थान, आगमन, स्थान एवं साक्षी बयानों का संपूर्ण विवरण प्रपत्र 120A में अंकित होगा।"
    },
    "174": {
        "bnss": "194",
        "title": "Police to enquire and report on suicide / UD Case (मृत्यु समीक्षा रिपोर्ट / यू.डी. कांड)",
        "guidance": "शव का सुरतेहाल (Inquest Report) 9 बिंदुओं पर तैयार कर दो प्रतिष्ठित गवाहों के हस्ताक्षर कराएं एवं शव विच्छेदन (PM) हेतु भेजें।"
    },
    "173": {
        "bnss": "193",
        "title": "Report of police officer on completion of investigation / Chargesheet (अंतिम प्रतिवेदन / आरोप पत्र)",
        "guidance": "अनुसंधान पूर्ण होने पर 90 दिनों के भीतर प्रगति रिपोर्ट वादी को सूचित करना अनिवार्य है।"
    }
}


def map_ipc_section(section: str) -> Optional[Dict[str, str]]:
    """Maps an IPC section string (e.g. '379' or '379 IPC') to its BNS equivalent."""
    clean_sec = re.sub(r"[^\d/A-Za-z]", "", section).upper()
    # Remove 'IPC' if present
    clean_sec = clean_sec.replace("IPC", "").strip()
    return IPC_TO_BNS_MAP.get(clean_sec)


def map_crpc_section(section: str) -> Optional[Dict[str, str]]:
    """Maps a CrPC section string (e.g. '161' or '172') to its BNSS equivalent."""
    clean_sec = re.sub(r"[^\d/A-Za-z]", "", section).upper()
    clean_sec = clean_sec.replace("CRPC", "").strip()
    return CRPC_TO_BNSS_MAP.get(clean_sec)


def get_bns_crosswalk_for_acts(acts_str: str) -> List[Dict[str, str]]:
    """
    Parses a string of sections like '379/411/34 IPC & 21MM(DR) ACT -1957'
    and returns a structured list of corresponding BNS & Special Act citations.
    """
    results = []
    # Find all number sequences (possibly with letters like 498A, 304B)
    tokens = re.findall(r"\b(\d+[A-Za-z]?)\b", acts_str)
    is_ipc = "IPC" in acts_str.upper() or "भा०द०वि०" in acts_str or "भादवि" in acts_str or True
    
    for token in tokens:
        if token in IPC_TO_BNS_MAP:
            info = IPC_TO_BNS_MAP[token]
            results.append({
                "ipc_section": token,
                "bns_section": info["bns"],
                "offence_name": info["name"],
                "bailable": info["bailable"],
                "cognizable": info["cognizable"]
            })
            
    # Check for special acts
    if "21MM" in acts_str.upper() or "MINING" in acts_str.upper() or "खनिज" in acts_str:
        results.append({
            "special_act": "21 MM(DR) Act, 1957 & Bihar Minerals Rules 2021 (Sec 56)",
            "offence_name": "Illegal sand mining & transport (अवैध बालू खनन एवं परिवहन)",
            "procedure_note": "खनन विभाग एवं डीटीओ कार्यालय से सत्यापन व शमन राशि (Penalty/Fine) जमा कराना आवश्यक।"
        })
    if "ARMS" in acts_str.upper() or "शस्त्र" in acts_str:
        results.append({
            "special_act": "Arms Act 1959 (Sec 25/27/35)",
            "offence_name": "Illegal possession/use of firearms (अवैध हथियार/कारतूस)",
            "procedure_note": "बरामद हथियार का बैलिस्टिक परीक्षण एवं आर्म्स मजिस्ट्रेट से अभियोजन स्वीकृति अनिवार्य।"
        })
    if "NDPS" in acts_str.upper() or "मादक" in acts_str:
        results.append({
            "special_act": "NDPS Act 1985",
            "offence_name": "Narcotic drugs possession/smuggling",
            "procedure_note": "धारा 50 NDPS (राजपत्रित पदाधिकारी के समक्ष तलाशी) एवं धारा 57 NDPS प्रतिवेदन 48 घंटे में प्रेषित करें।"
        })

    return results


def get_investigation_checklist(acts_str: str, is_ud_case: bool = False) -> List[str]:
    """Generates procedural guidance & statutory checklist for new-age police officers under BNS & BNSS."""
    checklist = []
    
    if is_ud_case:
        checklist.extend([
            "धारा 194 BNSS (पूर्व 174 CrPC): घटनास्थल का तुरंत मुआयना करें और मृत्यु समीक्षा रिपोर्ट (Surtehaal/Inquest) 9 बिंदुओं पर तैयार करें।",
            "शव के शरीर पर मौजूद चोटों/घाव का सटीक विवरण, कपड़ों एवं आभूषणों की सूची बनाएं।",
            "दो स्वतंत्र स्थानीय गवाहों के समक्ष सुरतेहाल रिपोर्ट पर हस्ताक्षर कराएं।",
            "शव को पोस्टमार्टम हेतु डेड बॉडी चालान के साथ सरकारी मेडिकल कॉलेज/सदर अस्पताल भेजें।",
            "पोस्टमार्टम रिपोर्ट (PM Report) प्राप्त कर मृत्यु का सही कारण (विद्युत आघात, विष, डूबना, आघात आदि) केस दैनिकी में दर्ज करें।",
            "यदि किसी कूटकर्म या अपराध का संदेह न हो, तो वरीय पदाधिकारी के निर्देशानुसार अंतिम प्रतिवेदन (Final Form) समर्पित करें।"
        ])
    else:
        checklist.extend([
            "धारा 192 BNSS (पूर्व 172 CrPC): अनुसंधान का प्रभार लेते ही केस दैनिकी 01 (Form 120A) में वादी का आवेदन व आदेश अंकित करें।",
            "धारा 105 BNSS (नया कानून): तलाशी, जप्ती एवं घटनास्थल की ऑडियो-वीडियो रिकॉर्डिंग (मोबाइल/बॉडी-कैम) अवश्य करें।",
            "धारा 180 BNSS (पूर्व 161 CrPC): वादी का पुनः बयान एवं सभी प्रत्यक्षदर्शी साक्षियों का बयान घटनास्थल पर दर्ज करें।",
            "घटनास्थल का चौहद्दी (उत्तर, दक्षिण, पूरब, पश्चिम) स्पष्ट नक्शा-नजरी सहित दैनिकी में दर्ज करें।",
            "धारा 35(3) BNSS (पूर्व 41A CrPC): यदि अपराध में सजा 7 वर्ष से कम है, तो तत्काल गिरफ्तारी के स्थान पर उपस्थित होने का कानूनी नोटिस जारी करें।"
        ])

        if "379" in acts_str or "411" in acts_str or "MINING" in acts_str.upper() or "21MM" in acts_str.upper():
            checklist.extend([
                "जप्त वाहन का चेचिस नंबर, इंजन नंबर तथा रजिस्ट्रेशन नंबर की भौतिक जाँच करें।",
                "जिला परिवहन कार्यालय (DTO) को वाहन स्वामी सत्यापन एवं टैक्स/परमिट जुर्माने हेतु प्रतिवेदन भेजें।",
                "खनन विभाग को अवैध बालू/खनिज के मूल्यांकन व शमन राशि (Compounding Fine) हेतु पत्र प्रेषित करें।",
                "माननीय न्यायालय द्वारा निर्गत विमुक्ति आदेश (Release Order) प्राप्त होने पर ही वाहन को सुपुर्द करें।"
            ])

        if "302" in acts_str or "307" in acts_str:
            checklist.extend([
                "फॉरेंसिक साइंस लेबोरेटरी (FSL) टीम को घटनास्थल निरीक्षण हेतु बुलाएं एवं साक्ष्य सील करें।",
                "घटनास्थल से खून से सनी मिट्टी, प्रयुक्त हथियार एवं खोखा विधिवत जप्त करें।",
                "घायल/मृतक की मेडिकल इंजरी रिपोर्ट व पीएम रिपोर्ट अविलंब संलग्न करें।"
            ])

    return checklist

