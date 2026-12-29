"""Project folders."""

from __future__ import annotations

from pathlib import Path

import pytest

from outreel_studio.models import Product
from outreel_web.projects import Projects, starter_script


def test_same_name_gets_its_own_folder(tmp_path: Path) -> None:
    store = Projects(tmp_path)
    keys = [store.new("Bình Đẹp!").key, store.new("binh dep").key, store.new("漢字").key]
    assert keys[0] == "binh-dep"
    assert len(set(keys)) == 3


@pytest.mark.parametrize("title", ["New", "Trash", "Lead 7"])
def test_a_title_cannot_hide_behind_another_page(tmp_path: Path, title: str) -> None:
    assert Projects(tmp_path).new(title).key.startswith("video-")


@pytest.mark.parametrize(
    ("language", "offer", "price", "spoken"),
    [
        ("Vietnamese", "", "399.000đ", "Giá 399.000đ."),
        ("English", "Free shipping.", "$20", "Free shipping. Price: $20."),
        ("English", "Free shipping", "", "Free shipping."),
        ("French", "", "20 €", "20 €."),
    ],
)
def test_starter_script_says_the_price_in_a_sentence(
    language: str, offer: str, price: str, spoken: str
) -> None:
    product = Product(name="a", description="b", language=language, offer=offer, price=price)
    last = starter_script(product).scenes[-1]
    assert (last.text, last.headline) == (spoken, price or offer)
