"""
HTML Formatter for Case Diary.
Renders official Schedule 47 Form 120A layout using Jinja2 templates.
"""

import os
from typing import List
from jinja2 import Environment, FileSystemLoader
from igwa_diary.models import CaseDiary

TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates")
jinja_env = Environment(loader=FileSystemLoader(TEMPLATE_DIR), autoescape=True)


def format_diary_to_html(diary: CaseDiary) -> str:
    """Renders a single Case Diary into standalone print-ready HTML matching Form 120A."""
    template = jinja_env.get_template("form_120a.html")
    return template.render(diary=diary, diaries=[diary])


def format_complete_case_diary_to_html(diaries: List[CaseDiary]) -> str:
    """Renders all chronological daily diaries of a case into one print-ready HTML document."""
    template = jinja_env.get_template("form_120a.html")
    return template.render(diary=diaries[0] if diaries else None, diaries=diaries)
