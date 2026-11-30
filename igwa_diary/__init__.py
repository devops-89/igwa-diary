"""
IGWA Case Diary Generation and Metadata Extraction Package.
Author: IGWA Project
"""

import logging
from typing import Optional, List

from igwa_diary.models import FIRMetadata, CaseDiary, CaseDiaryEntry
from igwa_diary.extractor import FIRExtractor
from igwa_diary.generator import CaseDiaryGenerator
from igwa_diary.llm_client import LLMClient
from igwa_diary.formatters.markdown_formatter import format_diary_to_markdown
from igwa_diary.formatters.html_formatter import format_diary_to_html, format_complete_case_diary_to_html
from igwa_diary.formatters.pdf_formatter import format_diary_to_pdf, format_complete_case_diary_to_pdf
from igwa_diary.bns_mapper import get_bns_crosswalk_for_acts, map_ipc_section, map_crpc_section

__version__ = "1.0.0"

logger = logging.getLogger("igwa_diary")
_rule_extractor = FIRExtractor()
_generator = CaseDiaryGenerator()


def extract_metadata(
    fir_text: str,
    api_key: Optional[str] = None,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    force_fallback: bool = False
) -> FIRMetadata:
    """
    Extracts structured metadata from raw FIR text or OCR output.
    Uses LLM as primary engine (if api_key or env vars available),
    with automatic and transparent fallback to rule-based regex parsing.
    """
    if not force_fallback:
        llm = LLMClient(api_key=api_key, provider=provider, model=model)
        if llm.is_available():
            try:
                logger.info(f"Using primary LLM engine ({llm.provider}:{llm.model}) for extraction...")
                return llm.extract_metadata(fir_text)
            except Exception as e:
                logger.warning(f"LLM extraction encountered error ({e}). Engaging rule-based fallback parser.")

    # Fallback / Default engine
    return _rule_extractor.extract(fir_text)


def generate_case_diary(
    source,
    diary_number: str = "01",
    use_bns_modern: bool = True,
    api_key: Optional[str] = None,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    evidence_images: Optional[List[str]] = None
) -> CaseDiary:
    """
    Generates a formatted Case Diary (Schedule 47 Form 120A).
    `source` can be either a raw FIR string OR a pre-extracted FIRMetadata instance.
    `evidence_images`: Optional list of evidence/exhibit image URLs, paths, or base64 strings.
    """
    if isinstance(source, str):
        metadata = extract_metadata(
            source,
            api_key=api_key,
            provider=provider,
            model=model
        )
    elif isinstance(source, FIRMetadata):
        metadata = source
    else:
        raise ValueError("source must be either raw FIR text (str) or FIRMetadata instance.")
    
    if evidence_images:
        metadata.evidence_images = evidence_images

    return _generator.generate(metadata, diary_number=diary_number, use_bns_modern=use_bns_modern)


def get_diary_markdown(diary: CaseDiary, include_checklist: bool = True) -> str:
    """Renders a CaseDiary object to Markdown for chatbot chat bubbles."""
    return format_diary_to_markdown(diary, include_checklist=include_checklist)


def get_diary_html(diary: CaseDiary) -> str:
    """Renders a CaseDiary object to official Bihar Police Form 120A printable HTML."""
    return format_diary_to_html(diary)


def get_diary_pdf(diary: CaseDiary, output_path: Optional[str] = None) -> bytes:
    """Renders a CaseDiary object to official Bihar Police Form 120A PDF document."""
    return format_diary_to_pdf(diary, output_path=output_path)


def get_complete_case_diary_pdf(diaries: List[CaseDiary], output_path: Optional[str] = None) -> bytes:
    """Renders all chronological daily diaries of a case into one official Form 120A PDF."""
    return format_complete_case_diary_to_pdf(diaries, output_path=output_path)

