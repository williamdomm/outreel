"""Studio settings: platform font folders, overrides and the subtitle font lookup."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest
from PIL import ImageFont

from outreel_studio.ffmpeg import filter_value
from outreel_studio.settings import (
    DEFAULT_FONT,
    StudioSettings,
    check_font,
    default_fonts_dir,
    find_font,
)
from outreel_studio.subtitles import HEADER, header, write_ass
from outreel_studio.tts import SceneAudio, Word
from outreel_studio.typeface import Typeface


@pytest.mark.parametrize(
    ("platform", "expected"),
    [
        ("darwin", Path("/System/Library/Fonts/Supplemental")),
        ("linux", Path("/usr/share/fonts")),
        ("linux2", Path("/usr/share/fonts")),
        ("win32", Path("C:/Windows/Fonts")),
        ("freebsd14", Path("/usr/share/fonts")),
    ],
)
def test_default_fonts_dir(platform: str, expected: Path) -> None:
    assert default_fonts_dir(platform) == expected


def test_default_fonts_dir_uses_running_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    assert default_fonts_dir() == Path("C:/Windows/Fonts")


def test_settings_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    s = StudioSettings()
    assert s.fonts_dir is None
    assert s.subtitle_font == DEFAULT_FONT == "Arial Black"
    assert s.resolved_fonts_dir() == Path("/System/Library/Fonts/Supplemental")


def test_settings_from_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("OUTREEL_FONTS_DIR", str(tmp_path))
    monkeypatch.setenv("OUTREEL_SUBTITLE_FONT", "DejaVu Sans")
    s = StudioSettings()
    assert s.resolved_fonts_dir() == tmp_path
    assert s.subtitle_font == "DejaVu Sans"


def test_settings_from_dotenv() -> None:
    Path(".env").write_text("OUTREEL_FONTS_DIR=fonts\nOUTREEL_SUBTITLE_FONT=Anton\n")
    s = StudioSettings()
    assert s.fonts_dir == Path("fonts")
    assert s.subtitle_font == "Anton"


def _aileron(path: Path) -> Path:
    """Writes Pillow's bundled default font (family "Aileron") to ``path``."""
    font = ImageFont.load_default()
    assert isinstance(font, ImageFont.FreeTypeFont)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(font.font_bytes)
    return path


def test_find_font_by_file_name(tmp_path: Path) -> None:
    font = tmp_path / "Arial_Black.TTF"
    font.write_bytes(b"not parsed")
    (tmp_path / "notes.txt").write_text("Arial Black")
    assert find_font(tmp_path, "Arial Black") == font
    assert find_font(tmp_path, "arial-black") == font


def test_find_font_by_family_name_in_subfolder(tmp_path: Path) -> None:
    (tmp_path / "broken.ttf").write_bytes(b"not a font")
    font = _aileron(tmp_path / "truetype" / "aileron-reg.ttf")
    assert find_font(tmp_path, "Aileron") == font
    assert find_font(tmp_path, "Arial Black") is None


def test_find_font_missing_folder(tmp_path: Path) -> None:
    assert find_font(tmp_path / "nope", "Aileron") is None


def test_check_font_warns_when_missing(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="outreel_studio.settings"):
        assert check_font(tmp_path, "Arial Black") is None
    assert "Subtitle font 'Arial Black' not found" in caplog.text
    assert "OUTREEL_FONTS_DIR" in caplog.text


def test_check_font_found_is_quiet(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    font = _aileron(tmp_path / "a.ttf")
    with caplog.at_level(logging.WARNING, logger="outreel_studio.settings"):
        assert check_font(tmp_path, "Aileron") == font
    assert not caplog.records


def test_font_found_by_family_and_style(aileron: Path) -> None:
    font = aileron / "aileron.ttf"
    renamed = font.rename(aileron / "a1.ttf")
    assert find_font(aileron, "Aileron") == renamed
    assert find_font(aileron, "Aileron Regular") == renamed
    assert find_font(aileron, "Aileron Bold") is None


def test_header_font() -> None:
    assert header(DEFAULT_FONT) == HEADER
    custom = header("DejaVu Sans, Bold")
    assert "Style: Sub,DejaVu Sans Bold,86," in custom
    assert "Style: Head,DejaVu Sans Bold,96," in custom


def test_write_ass_font(tmp_path: Path) -> None:
    out = tmp_path / "subs.ass"
    write_ass([Word("hi", 0.0, 0.5)], [SceneAudio(0.0, 1.0)], [""], out, typeface=Typeface("Anton"))
    assert out.read_text(encoding="utf-8").startswith(header("Anton"))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("/usr/share/fonts", "/usr/share/fonts"),
        ("C:/Windows/Fonts", r"C\\:/Windows/Fonts"),
        ("/a b/[x],y;z", r"/a b/\[x\]\,y\;z"),
        ("/it's", r"/it\\\'s"),
        ("C:\\Fonts", r"C\\:\\\\Fonts"),
    ],
)
def test_filter_value(raw: str, expected: str) -> None:
    assert filter_value(raw) == expected
