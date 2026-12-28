"""Choosing a language, and translations that fit their texts."""

from __future__ import annotations

import re

from outreel_web.i18n import catalogue, pick_language


def test_pick_language() -> None:
    assert pick_language("en", "vi") == "en"
    assert pick_language("xx", "fr-FR,vi-VN;q=0.8,en;q=0.5") == "vi"
    assert pick_language(None, None) == "en"


def test_translations_keep_the_placeholders() -> None:
    for text, translated in catalogue("vi").items():
        fields = set(re.findall(r"\{(\w+)\}", text))
        assert fields == set(re.findall(r"\{(\w+)\}", translated)), text
