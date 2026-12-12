"""Language detection for imported subtitle text."""

from __future__ import annotations

import re


def detect_text_language(text: str) -> str:
    sample = re.sub(r"⟪ASS_\d+⟫", "", text).strip()
    if not sample:
        raise ValueError("Cannot detect the language of an empty subtitle")

    from lingua import LanguageDetectorBuilder

    detector = LanguageDetectorBuilder.from_all_languages().build()
    language = detector.detect_language_of(sample)
    if language is None:
        raise ValueError(
            "Subtitle language could not be detected; pass --source-language"
        )
    iso = language.iso_code_639_1
    if iso is None:
        return language.name.casefold()
    return iso.name.casefold()
