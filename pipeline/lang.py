"""Output language of the current production (env HM_LANG: "en" default, "hi" for the Hindi channel)."""
from __future__ import annotations

import os

NAMES = {"en": "English", "hi": "Hindi"}


def current() -> str:
    return os.environ.get("HM_LANG", "en").lower()


def is_english() -> bool:
    return current() == "en"


def caption_font() -> str:
    return "Noto Sans Devanagari Black" if current() == "hi" else "Inter Black"
