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

# A line counts as "full" (cut by the scanner at its page width, not by the author) when it
# is at least this share of the longest line of the application, and at least this long.
FULL_RATIO = 0.8
MIN_FULL_LINE = 30
# Lines longer than this are paragraphs the author typed, not OCR wraps: leave the text as is.
MAX_WRAPPED_LINE = 160

# A line that ends a sentence, a heading or a list item (or a broken word) is kept as it is.
_ENDS_BLOCK = ("।", "॥", ".", "?", "!", ":", ";", "-", "–", "—", "…")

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


def _continues(previous: str, line: str, full_length: float) -> bool:
    """True if `line` is the continuation of the running paragraph that `previous` ends."""
    before, after = previous.strip(), line.strip()
    if not before or not after or len(before) < full_length:
        return False
    if before.endswith(_ENDS_BLOCK):
        return False
    return not (_INDENT.match(line) or _LIST_ITEM.match(line) or _BLOCK_START.match(line))


def reflow_application(text: str) -> str:
    """The application with the line breaks inside running paragraphs replaced by spaces."""
    if not text or "\n" not in text and "\r" not in text:
        return text
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    longest = max((len(line.strip()) for line in lines), default=0)
    if longest < MIN_FULL_LINE or longest > MAX_WRAPPED_LINE:
        return text
    full_length = max(MIN_FULL_LINE, FULL_RATIO * longest)

    result = lines[0]
    for previous, line in zip(lines, lines[1:]):
        if _continues(previous, line, full_length):
            result += ("" if previous[-1:].isspace() else " ") + line
        else:
            result += "\n" + line
    return result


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
