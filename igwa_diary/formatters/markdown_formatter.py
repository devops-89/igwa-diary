"""
Markdown Formatter for Case Diary.
Ideal for conversational responses in the chatbot.
"""

from igwa_diary.models import CaseDiary


def format_diary_to_markdown(diary: CaseDiary, include_checklist: bool = True) -> str:
    """Formats a CaseDiary object into high-readability GitHub-flavored Markdown."""
    lines = []
    
    lines.append("## 📜 केस दैनिकी (Case Diary) — प्रपत्र संख्या 120 अ")
    lines.append(f"**{diary.form_title}**\n")
    
    # Header block
    lines.append("| विवरण | प्रविष्टि | विवरण | प्रविष्टि |")
    lines.append("| :--- | :--- | :--- | :--- |")
    lines.append(f"| **थाना** | {diary.police_station} | **जिला** | {diary.district} |")
    lines.append(f"| **कांड सं०** | {diary.fir_number} | **दिनांक** | {diary.fir_date} |")
    lines.append(f"| **धाराएं** | {diary.acts_and_sections} | **केस दैनिकी सं०** | {diary.diary_number} |")
    lines.append(f"| **घटनास्थल** | {diary.incident_place} | **घटना की तिथि** | {diary.incident_date} |")
    lines.append(f"| **अनुसंधानकर्ता (IO)** | {diary.investigating_officer_name} ({diary.investigating_officer_rank}) | **बनाम** | {diary.vs_name} |")
    lines.append("")
    
    # Table layout for Diary Entries (Official 2-Column layout)
    lines.append("### 📑 अन्वेषण का अभिलेख (प्रपत्र 120A सारणी)")
    lines.append("")
    lines.append("| किस तिथि को (समय सहित) कार्रवाई की गई और स्थान | पैरा | अन्वेषण का अभिलेख (कार्रवाई विवरण) |")
    lines.append("| :--- | :---: | :--- |")
    
    for entry in diary.entries:
        left_col_parts = []
        if entry.date:
            left_col_parts.append(f"**{entry.date}**")
        if entry.time:
            left_col_parts.append(entry.time)
        if entry.action_location:
            left_col_parts.append(f"*{entry.action_location}*")
        
        left_col = "<br>".join(left_col_parts) if left_col_parts else "-"
        # replace newlines in content with <br> for markdown table row
        img_parts = []
        if entry.images:
            for idx, img in enumerate(entry.images, 1):
                img_label = f"📷 प्रदर्श / साक्ष्य छायाचित्र-{idx}"
                img_parts.append(f"<br>*{img_label}*")
        clean_content = entry.content.replace("\n", "<br>") + "".join(img_parts)
        lines.append(f"| {left_col} | **{entry.para_number}** | {clean_content} |")

    lines.append("")
    lines.append(f"**समर्पित:**")
    lines.append(f"**({diary.investigating_officer_name})**  ")
    lines.append(f"{diary.investigating_officer_rank}, {diary.police_station} थाना, {diary.district}  \n")

    # Procedural / BNS Checklist
    if include_checklist and diary.bns_guidance:
        lines.append("---")
        lines.append("### ⚖️ नए पुलिस पदाधिकारियों हेतु BNS/BNSS विधिक दिशा-निर्देश")
        for tip in diary.bns_guidance:
            lines.append(f"- {tip}")

    return "\n".join(lines)

