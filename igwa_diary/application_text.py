"""
Display-only reflow of the complainant's application for the Form 120A PDF.

The application reaches the service with the hard line breaks of the scanned original
(OCR), so a body paragraph is split into short lines. In the PDF every such break would
start a new line before the right column is full. `reflow_application` turns the breaks
inside a running paragraph into spaces and leaves the browser to wrap the text to the
column width.

Rules: deterministic, no AI, and only whitespace changes. A newline is replaced by a space
(or by nothing, when the line already ended with a space), so every word, number,
punctuation mark and character stays. A break is replaced **only when it is confidently a
wrap**; in any doubt it is kept. The stored application is never changed: this runs while
rendering only.
"""

import re
from typing import Optional

# Keep adjacent long, already flowing paragraphs separate.
MAX_WRAPPED_LINE = 160

_ENDS_BLOCK = ("॥", ":", ";", "-", "–", "—", "…")
_ENDS_SENTENCE = ("।", ".", "?", "!")

_INDENT = re.compile(r"^(?: {2,}|\t)")
_WORD_END = r"(?![\wऀ-ॿ])"
# "(1)", "1.", "१)", "(क)", "a)", "- ", "• " ...
_LIST_ITEM = re.compile(
    r"^\s*(?:[\(\[]?(?:\d{1,3}|[०-९]{1,3}|[A-Za-z]|[क-ह])[\)\]]|(?:\d{1,3}|[०-९]{1,3})[.)]|[-–—•*·●○▪])\s"
)
# Salutations, closings and labels: a new line starting like this is a new block.
_BLOCK_START = re.compile(
    r"^\s*(?:"
    # Salutations and closings. Latin words must be capitalised, so a wrapped "to ..." or "sir" is not one.
    r"(?:सेवा\s+में|महोदय|महोदया|महाशय|माननीय|श्रीमान|श्रीमती|भवदीय|भवदीया|प्रार्थी|प्रार्थिनी|निवेदक|आपका|आपकी|"
    r"धन्यवाद|विषय|संलग्न|Dear|DEAR|Respected|RESPECTED|Sir|SIR|Madam|MADAM|Yours|YOURS|Sincerely|SINCERELY|"
    r"Regards|REGARDS|Thanking|THANKING|Thanks|THANKS|Enclosures?|ENCLOSURES?|Subject|SUBJECT|Sub|SUB)" + _WORD_END + r"|"
    # Labels need their delimiter: "Date:", "To,", "नाम -" ...
    r"(?:दिनांक|तिथि|स्थान|नाम|पता|मोबाइल|फोन|हस्ताक्षर|Date|DATE|Place|PLACE|Name|NAME|Address|ADDRESS|"
    r"Mobile|MOBILE|Phone|PHONE|Ref|REF|To|TO|From|FROM)\s*[:,\-–.।]"
    r")"
)


_ADDRESS = re.compile(
    r"^\s*(?:थानाध्यक्ष|थाना\s+प्रभारी|प्रभारी\s+निरीक्षक|(?:The\s+)?(?:Station House Officer|Officer in Charge))"
    + _WORD_END, re.IGNORECASE
)
_HEADING = re.compile(
    r"(?:घटना का विवरण|आवेदन पत्र|प्रार्थना पत्र|प्रार्थना|संलग्नक|विवरण|"
    r"Application|Statement|Incident Details|Enclosures)\s*[:\-]?", re.IGNORECASE
)


def _continues(previous: str, line: str, wrapped: bool) -> bool:
    """True if `line` is the continuation of the running paragraph that `previous` ends."""
    before, after = previous.strip(), line.strip()
    if not before or not after or _INDENT.match(line) or _LIST_ITEM.match(line):
        return False
    if before.endswith(_ENDS_BLOCK) or min(len(before), len(after)) > MAX_WRAPPED_LINE:
        return False
    # Structural lines need a boundary on both sides, even when very short.
    if any(_BLOCK_START.match(part) or _ADDRESS.match(part) or _HEADING.fullmatch(part)
           for part in (before, after)):
        return False
    if before.endswith(_ENDS_SENTENCE):
        # Within an OCR-wrapped paragraph, a sentence can end exactly at a scan break.
        return wrapped and len(after.split(None, 2)) >= 3
    # Avoid turning a column of isolated names or identifiers into a sentence.
    return len(before) >= 30 or " " in before or " " in after


def reflow_application(text: str) -> str:
    """The application with the line breaks inside running paragraphs replaced by spaces."""
    if not text or "\n" not in text and "\r" not in text:
        return text
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    result = [lines[0]]
    wrapped = False
    for previous, line in zip(lines, lines[1:]):
        wrapped = _continues(previous, line, wrapped)
        if wrapped:
            if not previous[-1].isspace() and not line[0].isspace():
                result.append(" ")
        else:
            result.append("\n")
        result.append(line)
    return "".join(result)


def reflow_in_content(content: str, application: Optional[str]) -> str:
    """
    `content` (the stored text of paragraph 02) with only the application inside it reflowed.
    The introduction and the heading are left alone. If the application is not found right
    after the heading line `...:-`, nothing is changed.
    """
    if not content or not application:
        return content
    start = content.find(application)
    if start <= 0 or not content[:start].endswith(":-\n"):
        return content
    return content[:start] + reflow_application(application) + content[start + len(application):]
