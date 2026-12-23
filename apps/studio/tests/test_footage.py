"""Client footage: checks, the still, and scene clips made with the bundled ffmpeg."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from PIL import Image

from outreel_studio import ffmpeg, visuals
from outreel_studio.footage import check_media, describe_clip, is_clip, tone_map
from outreel_studio.images import ImageCheckError
from outreel_studio.layout import Aspect, layout_for

WriteClip = Callable[..., Path]


def _pixel(path: Path, xy: tuple[int, int]) -> tuple[int, ...]:
    with Image.open(path) as im:
        pixel = im.convert("RGB").getpixel(xy)
    assert isinstance(pixel, tuple)
    return pixel


def _frame(video: Path, number: int, out: Path) -> Path:
    """Saves one frame of a 30 fps video, by number."""
    select = f"select=eq(n\\,{number})"
    ffmpeg.run(["-i", str(video), "-vf", select, "-frames:v", "1", "-update", "1", str(out)])
    return out


def test_is_clip() -> None:
    assert all(is_clip(Path(n)) for n in ("a.mp4", "b.MOV", "c.webm"))
    assert not any(is_clip(Path(n)) for n in ("a.jpg", "mp4", "b.gif", "c.webp"))


@pytest.mark.parametrize("suffix", [".mp4", ".mov", ".webm"])
def test_good_clips_pass(tmp_path: Path, write_clip: WriteClip, suffix: str) -> None:
    assert check_media([write_clip(tmp_path / f"a{suffix}")]) == []


def test_small_clip_is_a_warning(tmp_path: Path, write_clip: WriteClip) -> None:
    clip = write_clip(tmp_path / "small.mp4", size="640x300")
    (warning,) = check_media([clip])
    assert warning.startswith(f"{clip} is only 640x300 px")


def test_photo_and_clip_problems_are_reported_together(
    tmp_path: Path, write_clip: WriteClip, write_tone: Callable[[Path], Path]
) -> None:
    good = write_clip(tmp_path / "good.mp4")
    text = tmp_path / "text.mp4"
    text.write_bytes(b"not a video")
    sound = write_tone(tmp_path / "sound.mov")
    cut = tmp_path / "cut.mp4"
    cut.write_bytes(good.read_bytes()[:400])
    photo = tmp_path / "photo.jpg"
    photo.write_bytes(b"not a photo")
    gone = tmp_path / "gone.webm"
    with pytest.raises(ImageCheckError) as info:
        check_media([text, good, photo, sound, cut, gone, tmp_path])
    problems = info.value.problems
    assert problems[0] == f"{text}: not a video ffmpeg can read"
    assert problems[1].startswith(f"{photo}: not an image Pillow can read")
    assert problems[2:] == [
        f"{sound}: not a video ffmpeg can read",
        f"{cut}: not a video ffmpeg can read",
        f"{gone}: file does not exist",
        f"{tmp_path}: not a file",
    ]


def test_describe_clip(tmp_path: Path, write_clip: WriteClip) -> None:
    clip = write_clip(tmp_path / "a.mp4")  # 1 s
    assert describe_clip(clip, 3.0) == "clip, 1.0 s, looped"
    assert describe_clip(clip, 0.5) == "clip, 1.0 s, trimmed"
    assert describe_clip(tmp_path / "gone.mp4", 1.0) == "clip"


@pytest.mark.parametrize("suffix", [".mp4", ".webm"])
def test_describe_clip_ignores_longer_sound(
    tmp_path: Path, write_clip: WriteClip, suffix: str
) -> None:
    """1 s of picture with 4 s of sound loops in a 3.6 s scene, as `make_footage_clip` does."""
    clip = write_clip(tmp_path / f"a{suffix}")
    long = tmp_path / f"long{suffix}"
    sound = ["-f", "lavfi", "-i", "sine=duration=4"]
    ffmpeg.run(["-i", str(clip), *sound, "-map", "0:v", "-map", "1:a", "-c:v", "copy", str(long)])
    info = ffmpeg.video_info(long)
    assert info is not None
    assert info.seconds == pytest.approx(4, abs=0.1)
    assert describe_clip(long, 3.6) == "clip, 1.0 s, looped"


def test_still_is_upright(tmp_path: Path, write_clip: WriteClip) -> None:
    """A phone clip stored sideways with a rotation tag gives a portrait still."""
    clip = write_clip(tmp_path / "a.mp4", size="640x400")
    turned = tmp_path / "turned.mp4"
    ffmpeg.run(["-display_rotation", "90", "-i", str(clip), "-c", "copy", str(turned)])
    visuals.extract_still(turned, tmp_path / "still.png")
    with Image.open(tmp_path / "still.png") as still:
        assert still.size == (400, 640)


@pytest.mark.parametrize("aspect", list(Aspect))
@pytest.mark.parametrize("suffix", [".mp4", ".webm"])
def test_footage_loops_inside_the_product_box(
    tmp_path: Path, write_clip: WriteClip, aspect: Aspect, suffix: str
) -> None:
    """The clip is red for 0.5 s, then blue; in a 2.4 s scene it plays from the start again."""
    layout = layout_for(aspect)
    clip = write_clip(tmp_path / f"a{suffix}")
    still, frame, out = tmp_path / "s.png", tmp_path / "f.jpg", tmp_path / "o.mp4"
    visuals.extract_still(clip, still)
    box = visuals.compose_frame(still, frame, layout)
    visuals.make_footage_clip(clip, frame, box, 2.4, out)

    info = ffmpeg.video_info(out)
    assert info is not None
    assert info.size == layout.size
    assert info.seconds == pytest.approx(2.4, abs=0.04)
    center = (layout.width // 2, layout.product_center_y)
    for number, channel in ((7, 0), (22, 2), (37, 0), (52, 2), (67, 0)):
        picture = _frame(out, number, tmp_path / f"{number}.png")
        pixel = _pixel(picture, center)
        assert pixel[channel] > 200, number
        assert pixel[2 - channel] < 50, number
        # The footage fills its box to the edges; the dimmed backdrop is outside it.
        assert _pixel(picture, (box.x + 4, box.y + 4))[channel] > 200, number
        assert max(_pixel(picture, (center[0], box.y - 12))) < 160, number


def test_footage_keeps_the_colours_and_format_of_photo_scenes(tmp_path: Path) -> None:
    """A BT.709 clip gives the same colour and stream format as a photo of that colour."""
    photo = tmp_path / "p.png"
    Image.new("RGB", (640, 480), (200, 60, 40)).save(photo)
    clip = tmp_path / "c.mp4"
    vf = "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setparams=colorspace=bt709"
    loop = ["-loop", "1", "-i", str(photo), "-t", "0.5"]
    ffmpeg.run([*loop, "-vf", vf, "-colorspace", "bt709", str(clip)])

    frame, still = tmp_path / "f.jpg", tmp_path / "s.png"
    visuals.compose_frame(photo, frame)
    visuals.make_clip(frame, 0.2, tmp_path / "photo.mp4", zoom_in=True)
    visuals.extract_still(clip, still)
    box = visuals.compose_frame(still, frame)
    visuals.make_footage_clip(clip, frame, box, 0.2, tmp_path / "footage.mp4")

    streams, pixels = [], []
    for name in ("photo", "footage"):
        with pytest.raises(RuntimeError) as info:
            ffmpeg.run(["-loglevel", "info", "-i", str(tmp_path / f"{name}.mp4")])
        (line,) = [x for x in str(info.value).splitlines() if "Video:" in x]
        streams.append(line.split("SAR")[0])
        shot = _frame(tmp_path / f"{name}.mp4", 2, tmp_path / f"{name}.png")
        pixels.append(_pixel(shot, (box.x + box.width // 2, box.y + box.height // 2)))
    assert streams[0] == streams[1]
    # Rounding differs per CPU (4 on arm64, 5 on x86-64); a wrong matrix or range gives 12+.
    assert all(abs(a - b) <= 8 for a, b in zip(*pixels, strict=True)), pixels


RED, GREY = (200, 60, 40), (119, 119, 119)
"""The left and right half of `write_hdr_clip`'s picture."""

needs_tone_mapping = pytest.mark.skipif(
    not ffmpeg.has_filters("zscale", "tonemap"), reason="this ffmpeg cannot tone-map"
)


@needs_tone_mapping
@pytest.mark.parametrize(
    ("transfer", "tagged", "size"),
    [
        ("arib-std-b67", True, (640, 480)),
        ("smpte2084", True, (640, 480)),
        ("arib-std-b67", False, (640, 480)),
        ("arib-std-b67", True, (1080, 1920)),  # held upright: its box is 921 pixels high
        ("smpte2084", True, (1080, 1920)),
        ("arib-std-b67", True, (1206, 2622)),  # a phone's screen: its still is 883 pixels wide
    ],
)
def test_hdr_footage_keeps_its_colours(
    tmp_path: Path, write_hdr_clip: WriteClip, transfer: str, tagged: bool, size: tuple[int, int]
) -> None:
    """HLG and PQ clips look like the SDR picture they were made from, still and moving."""
    clip = write_hdr_clip(tmp_path / "hdr.mp4", transfer, tagged, size)
    colours = ffmpeg.video_colours(clip)
    assert colours is not None
    assert colours[2] == transfer
    assert (colours[1] == "bt2020") is tagged

    def worst(tone: str) -> int:
        """The largest channel error of either patch, in the still and in the scene clip."""
        still, frame, out = tmp_path / "s.png", tmp_path / "f.jpg", tmp_path / "o.mp4"
        visuals.extract_still(clip, still, tone)
        box = visuals.compose_frame(still, frame)
        visuals.make_footage_clip(clip, frame, box, 0.2, out, tone)
        shot = _frame(out, 2, tmp_path / "shot.png")
        middle = box.y + box.height // 2
        with Image.open(still) as im:
            width, height = im.size
        spots = [(still, (width * n // 4, height // 2)) for n in (1, 3)]
        spots += [(shot, (box.x + box.width * n // 4, middle)) for n in (1, 3)]
        return max(
            abs(a - b)
            for (path, at), wanted in zip(spots, (RED, GREY, RED, GREY), strict=True)
            for a, b in zip(_pixel(path, at), wanted, strict=True)
        )

    # 12 when converted; 56 (HLG) to 81 (PQ) when not.
    assert worst(tone_map(clip)) < 25
    assert worst("") > 40


def test_sdr_footage_is_not_converted(tmp_path: Path, write_clip: WriteClip) -> None:
    assert tone_map(write_clip(tmp_path / "a.mp4")) == ""
    assert tone_map(tmp_path / "gone.mp4") == ""


def test_hdr_footage_without_the_filters_is_a_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(ffmpeg, "video_colours", lambda path: ("bt2020nc", "bt2020", "smpte2084"))
    monkeypatch.setattr(ffmpeg, "has_filters", lambda *names: False)
    assert tone_map(Path("phone.mov")) == ""
    assert "phone.mov is HDR" in caplog.text


def test_has_filters() -> None:
    assert ffmpeg.has_filters("scale", "overlay")
    assert not ffmpeg.has_filters("scale", "no-such-filter")
