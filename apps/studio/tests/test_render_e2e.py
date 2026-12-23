"""End-to-end render of a 2-scene video with the real bundled ffmpeg and a stubbed TTS.

The test runs once per aspect ratio (9:16, 1:1, 16:9) and checks each output size.

Edge TTS is replaced by a fake that writes a short sine-tone MP3 with ffmpeg and returns
made-up word timings, so the test needs no network. The subtitle font is looked up in an
empty folder, so libass substitutes whatever font the machine has: the test checks the
container, codecs, size and length of the output, never how the text looks.
"""

from __future__ import annotations

import re
import wave
from array import array
from collections.abc import Callable
from pathlib import Path

import pytest
from PIL import Image

from outreel_studio import ffmpeg, loudness, tts
from outreel_studio.layout import Aspect, LogoCorner, layout_for
from outreel_studio.logo import Logo
from outreel_studio.models import Scene, Script
from outreel_studio.music import fingerprint as music_fingerprint
from outreel_studio.render import render, video_comment
from outreel_studio.settings import StudioSettings

pytestmark = pytest.mark.render

WORD_SECONDS = 0.3
"""Length of each fake spoken word."""


async def fake_speak(text: str, voice: str, rate: str, mp3: Path) -> list[tuple[str, float, float]]:
    """Stands in for `tts._speak`: a 440 Hz tone as long as the words, plus their timings."""
    words = text.split()
    ffmpeg.run(
        [
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={len(words) * WORD_SECONDS:.2f}",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "64k",
            str(mp3),
        ]
    )
    return [(w, i * WORD_SECONDS, (i + 1) * WORD_SECONDS) for i, w in enumerate(words)]


def probe(video: Path) -> str:
    """Returns ffmpeg's description of a media file (``ffmpeg -i`` stderr).

    imageio-ffmpeg bundles no ffprobe; ``ffmpeg -i`` with no output prints the same stream
    summary and exits with status 1, so the error is expected and its message is the result.
    """
    with pytest.raises(RuntimeError) as info:
        ffmpeg.run(["-loglevel", "info", "-i", str(video)])
    return str(info.value)


def duration(info: str) -> float:
    """Reads the ``Duration: HH:MM:SS.ss`` line of `probe` output in seconds."""
    match = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", info)
    assert match is not None, info
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


_CUE = re.compile(
    r"(\d+)\n(\d{2,}):(\d{2}):(\d{2}),(\d{3}) --> (\d{2,}):(\d{2}):(\d{2}),(\d{3})\n(.+)"
)


def check_srt(srt: Path, script: Script, length: float) -> None:
    """Parses every cue of a rendered ``.srt`` and checks numbering, times and words."""
    blocks = srt.read_text(encoding="utf-8").strip("\n").split("\n\n")
    spoken: list[str] = []
    previous_end = 0.0
    for number, block in enumerate(blocks, start=1):
        match = _CUE.fullmatch(block)
        assert match is not None, block
        assert int(match.group(1)) == number
        h1, m1, s1, ms1, h2, m2, s2, ms2 = (int(g) for g in match.groups()[1:9])
        start = h1 * 3600 + m1 * 60 + s1 + ms1 / 1000
        end = h2 * 3600 + m2 * 60 + s2 + ms2 / 1000
        assert previous_end <= start <= end <= length + 0.25
        previous_end = end
        spoken += match.group(10).split()
    assert spoken == [w for s in script.scenes for w in s.text.split()]


@pytest.fixture
def images(tmp_path: Path) -> list[Path]:
    """Two plain product photos, large enough to pass the image check."""
    paths = []
    for i, color in enumerate(["#d0402b", "#2b6fd0"]):
        path = tmp_path / f"img_{i}.png"
        Image.new("RGB", (600, 600), color).save(path)
        paths.append(path)
    return paths


@pytest.mark.parametrize("aspect", list(Aspect))
def test_render_two_scenes_end_to_end(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, images: list[Path], aspect: Aspect
) -> None:
    monkeypatch.setattr(tts, "_speak", fake_speak)
    script = Script(
        title="Bottle",
        scenes=[
            Scene(text="Cold all day", image=0, headline="Ice"),
            Scene(text="Hot all night long", image=1),
        ],
    )
    empty_fonts = tmp_path / "fonts"
    empty_fonts.mkdir()
    out = tmp_path / "video.mp4"

    result = render(
        script,
        images,
        out,
        settings=StudioSettings(fonts_dir=empty_fonts),
        aspect=aspect,
    )

    assert result == out
    assert out.stat().st_size > 0
    assert not (tmp_path / "video_work").exists()
    assert not (tmp_path / "video.part.mp4").exists()
    assert ffmpeg.video_size(out) == layout_for(aspect).size
    header = ffmpeg.video_info(out)
    assert header is not None
    info = probe(out)
    assert header.seconds == pytest.approx(duration(info), abs=0.02)
    width, height = layout_for(aspect).size
    video = re.search(r"Video: (\w+).*?, (\d+)x(\d+)", info)
    assert video is not None, info
    assert video.group(1) == "h264"
    assert (int(video.group(2)), int(video.group(3))) == (width, height)
    assert re.search(r"Audio: aac", info), info
    # Each scene is its words plus the gap after it.
    words = sum(len(s.text.split()) for s in script.scenes)
    expected = words * WORD_SECONDS + len(script.scenes) * tts.GAP_SECONDS
    assert duration(info) == pytest.approx(expected, abs=0.25)
    check_srt(tmp_path / "video.srt", script, duration(info))
    with Image.open(tmp_path / "video.cover.jpg") as cover:
        assert cover.format == "JPEG"
        assert cover.size == (width, height)
        layout = layout_for(aspect)
        center = (width // 2, layout.product_center_y)
        for channel, value in zip("RGB", (0xD0, 0x40, 0x2B), strict=True):
            level = cover.getchannel(channel).getpixel(center)
            assert isinstance(level, int)
            assert abs(level - value) < 8


def test_failed_render_keeps_the_previous_video(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, images: list[Path]
) -> None:
    """The final encode writes to a .part file; a failure leaves video.mp4 as it was."""
    monkeypatch.setattr(tts, "_speak", fake_speak)
    real_run = ffmpeg.run

    def fail_final(args: list[str], cwd: Path | None = None) -> None:
        if "+faststart" not in args:
            real_run(args, cwd)
            return
        Path(args[-1]).write_bytes(b"half a video")  # interrupted mid-encode
        raise RuntimeError("ffmpeg failed (255):\nInterrupted")

    monkeypatch.setattr(ffmpeg, "run", fail_final)
    empty_fonts = tmp_path / "fonts"
    empty_fonts.mkdir()
    out = tmp_path / "video.mp4"
    out.write_bytes(b"previous video")
    script = Script(title="Bottle", scenes=[Scene(text="Cold all day", image=0)])

    with pytest.raises(RuntimeError, match="Interrupted"):
        render(script, images, out, settings=StudioSettings(fonts_dir=empty_fonts))

    assert out.read_bytes() == b"previous video"
    assert not (tmp_path / "video.part.mp4").exists()
    assert not (tmp_path / "video.srt").exists()
    assert not (tmp_path / "video.part.srt").exists()


def test_video_size_of_unreadable_files(tmp_path: Path) -> None:
    empty = tmp_path / "empty.mp4"
    empty.write_bytes(b"")
    assert ffmpeg.video_size(empty) is None
    assert ffmpeg.video_size(tmp_path / "missing.mp4") is None


def test_render_with_a_logo(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    images: list[Path],
    write_tone: Callable[[Path], Path],
) -> None:
    """The logo is in its corner of the cover and of the last video frame."""
    monkeypatch.setattr(tts, "_speak", fake_speak)
    fonts = tmp_path / "fonts"
    fonts.mkdir()
    path = tmp_path / "brand.png"
    Image.new("RGBA", (300, 80), (0, 0, 255, 255)).save(path)
    logo = Logo(path, LogoCorner.BOTTOM_LEFT, opacity=1.0)
    out = tmp_path / "video.mp4"
    script = Script(
        title="Bottle", scenes=[Scene(text="Cold", image=0), Scene(text="Hot", image=1)]
    )

    settings = StudioSettings(fonts_dir=fonts)
    render(script, images, out, settings=settings, logo=logo)

    assert ffmpeg.video_comment(out) == logo.fingerprint()
    last = tmp_path / "last.png"
    ffmpeg.run(["-sseof", "-0.2", "-i", str(out), "-frames:v", "1", str(last)])
    layout = layout_for(Aspect.PORTRAIT)
    point = (layout.margin_h + 20, (layout.logo_bottom.top + layout.logo_bottom.bottom) // 2)
    for picture in (tmp_path / "video.cover.jpg", last):
        with Image.open(picture) as im:
            pixel = im.convert("RGB").getpixel(point)
        assert isinstance(pixel, tuple)
        assert pixel[2] > 230
        assert max(pixel[:2]) < 30

    track = write_tone(tmp_path / "track.wav")
    render(script, images, out, settings=settings, logo=logo, music=track)
    both = f"{logo.fingerprint()} {music_fingerprint(track)}"
    assert ffmpeg.video_comment(out) == video_comment(logo, track) == both

    render(script, images, out, settings=settings)
    assert ffmpeg.video_comment(out) is None


def test_render_with_client_footage(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    images: list[Path],
    write_clip: Callable[..., Path],
) -> None:
    """A 1 s clip is looped in one scene, cut off in another and never heard."""
    monkeypatch.setattr(tts, "_speak", fake_speak)
    fonts = tmp_path / "fonts"
    fonts.mkdir()
    clip = write_clip(tmp_path / "use.mp4")  # red, then blue from 0.5 s
    script = Script(
        title="Bottle",
        scenes=[
            Scene(text="Cold drinks all day long", image=1, headline="Ice"),  # 1.75 s
            Scene(text="Easy", image=0),  # 0.55 s
            Scene(text="Go", image=1),  # 0.55 s
        ],
    )
    out = tmp_path / "video.mp4"

    render(script, [images[1], clip], out, settings=StudioSettings(fonts_dir=fonts))

    layout = layout_for(Aspect.PORTRAIT)
    center = (layout.width // 2, layout.product_center_y)
    assert ffmpeg.video_size(out) == layout.size
    assert duration(probe(out)) == pytest.approx(2.85, abs=0.1)
    photo = (0x2B, 0x6F, 0xD0)
    red, blue = (254, 0, 0), (0, 0, 254)
    shots = ((0.25, red), (0.75, blue), (1.25, red), (1.6, blue), (2.0, photo), (2.5, red))
    for at, wanted in shots:
        shot = tmp_path / "shot.png"
        ffmpeg.run(["-ss", str(at), "-i", str(out), "-frames:v", "1", "-update", "1", str(shot)])
        with Image.open(shot) as im:
            pixel = im.convert("RGB").getpixel(center)
        assert isinstance(pixel, tuple)
        assert all(abs(a - b) < 16 for a, b in zip(pixel, wanted, strict=True)), (at, pixel)
    with Image.open(tmp_path / "video.cover.jpg") as cover:
        assert cover.size == layout.size
    # The voice is a 440 Hz tone and the clip's sound a 3 kHz one: nothing is left above 2 kHz.
    sound = tmp_path / "high.wav"
    ffmpeg.run(["-i", str(out), "-af", "highpass=2000", "-c:a", "pcm_s16le", str(sound)])
    with wave.open(str(sound)) as wav:
        samples = array("h", wav.readframes(wav.getnframes()))
    assert max(map(abs, samples)) < 1000


def test_render_refuses_to_replace_a_source(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, images: list[Path]
) -> None:
    """Checked in `render` itself, so every caller is covered, also through a link."""

    def unreachable(*_args: object, **_kw: object) -> None:
        raise AssertionError("no work may start")

    monkeypatch.setattr(tts, "synthesize", unreachable)
    script = Script(title="Bottle", scenes=[Scene(text="Cold", image=0)])
    link = tmp_path / "link.mp4"
    link.symlink_to(images[0])
    before = images[0].read_bytes()
    for out in (images[0], link):
        with pytest.raises(ValueError, match="would overwrite its own source"):
            render(script, images, out)
    with pytest.raises(ValueError, match="would overwrite its own source"):
        render(script, images, images[1], music=images[1])
    assert images[0].read_bytes() == before


@pytest.mark.parametrize(("volume", "with_music"), [(-20, False), (12, True)])
def test_videos_are_equally_loud_and_stay_in_sync(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    images: list[Path],
    volume: int,
    with_music: bool,
) -> None:
    """A quiet voice and a loud one with music end at the same loudness, on time.

    Without the correction the voices would be 32 dB apart.
    """

    async def speak(text: str, voice: str, rate: str, mp3: Path) -> list[tuple[str, float, float]]:
        words = await fake_speak(text, voice, rate, mp3)
        plain = mp3.with_suffix(".plain.mp3")
        mp3.rename(plain)
        ffmpeg.run(["-i", str(plain), "-af", f"volume={volume}dB", "-b:a", "64k", str(mp3)])
        return words

    monkeypatch.setattr(tts, "_speak", speak)
    fonts = tmp_path / "fonts"
    fonts.mkdir()
    music = None
    if with_music:
        music = tmp_path / "music.wav"
        ffmpeg.run(["-f", "lavfi", "-i", "sine=frequency=200:duration=1", "-ac", "2", str(music)])
    script = Script(
        title="Bottle",
        scenes=[Scene(text="Cold all day", image=0), Scene(text="Hot all night", image=1)],
    )
    out = tmp_path / "video.mp4"
    render(script, images, out, music=music, settings=StudioSettings(fonts_dir=fonts))

    level, peak = loudness.measure(out)
    assert level == pytest.approx(loudness.TARGET_LUFS, abs=1)
    assert peak < loudness.TRUE_PEAK_DB + 0.7

    # Each scene is 0.9 s of tone and 0.25 s of pause: the second one starts at 1.15 s.
    sound = tmp_path / "sound.wav"
    args = ["-i", str(out), "-af", "highpass=350", "-ac", "1", "-ar", "8000"]
    ffmpeg.run([*args, "-c:a", "pcm_s16le", str(sound)])
    with wave.open(str(sound)) as wav:
        samples = array("h", wav.readframes(wav.getnframes()))
    blocks = [max(map(abs, samples[i : i + 80])) for i in range(0, len(samples) - 80, 80)]
    limit = max(blocks) / 2
    loud = [n / 100 for n, value in enumerate(blocks) if value > limit]
    second = [at for at in loud if at > 1.0]
    assert loud[0] < 0.06
    assert max(at for at in loud if at < 1.0) == pytest.approx(0.9, abs=0.06)
    assert second[0] == pytest.approx(1.15, abs=0.06)
    assert duration(probe(out)) == pytest.approx(2.3, abs=0.1)


@pytest.mark.skipif(
    not ffmpeg.has_filters("zscale", "tonemap"), reason="this ffmpeg cannot tone-map"
)
@pytest.mark.parametrize("size", [(640, 480), (1080, 1920)])
def test_render_converts_hdr_footage(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    write_hdr_clip: Callable[..., Path],
    size: tuple[int, int],
) -> None:
    """The scene and the cover show the clip's colours; unconverted red is 56 off."""
    monkeypatch.setattr(tts, "_speak", fake_speak)
    fonts = tmp_path / "fonts"
    fonts.mkdir()
    clip = write_hdr_clip(tmp_path / "phone.mov", size=size)
    script = Script(title="Bottle", scenes=[Scene(text="Cold drinks", image=0)])
    out = tmp_path / "video.mp4"
    render(script, [clip], out, settings=StudioSettings(fonts_dir=fonts))
    shot = tmp_path / "shot.png"
    ffmpeg.run(["-ss", "0.3", "-i", str(out), "-frames:v", "1", "-update", "1", str(shot)])
    layout = layout_for(Aspect.PORTRAIT)
    left = (layout.width * 3 // 8, layout.product_center_y)  # on an upright clip too
    for picture in (shot, tmp_path / "video.cover.jpg"):
        with Image.open(picture) as im:
            pixel = im.convert("RGB").getpixel(left)
        assert isinstance(pixel, tuple)
        assert all(abs(a - b) < 25 for a, b in zip(pixel, (200, 60, 40), strict=True)), pixel


def test_render_with_an_ai_label(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, images: list[Path], aileron: Path
) -> None:
    """The label is on the cover and from the first frame to the last."""
    monkeypatch.setattr(tts, "_speak", fake_speak)
    out = tmp_path / "video.mp4"
    script = Script(
        title="Bottle", scenes=[Scene(text="Cold", image=0), Scene(text="Hot", image=1)]
    )
    render(script, images, out, label="AI-generated")
    assert ffmpeg.video_comment(out) == video_comment(label="AI-generated")
    first, last = tmp_path / "first.png", tmp_path / "last.png"
    ffmpeg.run(["-i", str(out), "-frames:v", "1", "-update", "1", str(first)])
    ffmpeg.run(["-sseof", "-0.1", "-i", str(out), "-update", "1", str(last)])
    layout = layout_for(Aspect.PORTRAIT)
    strip = (0, layout.logo_bottom.top, layout.width // 2, layout.logo_bottom.bottom)
    for picture in (first, last, tmp_path / "video.cover.jpg"):
        with Image.open(picture) as im:
            brightest = im.convert("L").crop(strip).getextrema()[1]
        assert isinstance(brightest, (int, float))
        assert brightest > 200, picture  # white text; the backdrop is below 80

    render(script, images, out)
    ffmpeg.run(["-i", str(out), "-frames:v", "1", "-update", "1", str(first)])
    with Image.open(first) as im:
        brightest = im.convert("L").crop(strip).getextrema()[1]
    assert isinstance(brightest, (int, float))
    assert brightest < 120
