"""``outreel-studio batch`` and job discovery, with the renderer replaced by a fake."""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from typer.testing import CliRunner

from outreel_studio import batch, cli, ffmpeg
from outreel_studio.layout import Aspect, LogoCorner, layout_for
from outreel_studio.logo import Logo
from outreel_studio.models import Script
from outreel_studio.platforms import PRESETS, Platform
from outreel_studio.render import video_comment

DEMO = Path(__file__).resolve().parents[1] / "examples" / "demo"
IMAGES = ["a.jpg", "b.jpg", "c.jpg", "d.jpg"]

runner = CliRunner()


@pytest.fixture(autouse=True)
def setup(monkeypatch: pytest.MonkeyPatch) -> None:
    """No log setup by the CLI and a wide console, so table cells are not wrapped."""
    monkeypatch.setattr(cli, "configure_logging", lambda level, log_format: None)
    monkeypatch.setenv("COLUMNS", "250")


@pytest.fixture(autouse=True)
def sizes(monkeypatch: pytest.MonkeyPatch) -> dict[Path, tuple[int, int] | None]:
    """Frame sizes of the fake videos: 9:16 for any existing file unless a test sets one."""
    table: dict[Path, tuple[int, int] | None] = {}

    def video_size(path: Path) -> tuple[int, int] | None:
        if path in table:
            return table[path]
        return layout_for(Aspect.PORTRAIT).size if path.exists() else None

    monkeypatch.setattr(ffmpeg, "video_size", video_size)
    return table


def _product(folder: Path, scripts: tuple[str, ...] = ("script.json",)) -> Path:
    """A brief with four images and the given scripts (copies of the demo script)."""
    folder.mkdir(parents=True)
    for name in IMAGES:
        Image.new("RGB", (400, 400), (30, 120, 200)).save(folder / name, format="JPEG")
    brief = folder / "product.json"
    brief.write_text(
        json.dumps({"name": "Bottle", "description": "Cold.", "images": IMAGES}), encoding="utf-8"
    )
    demo = Script.load(DEMO / "script.json")
    for name in scripts:
        demo.save(folder / name)
    return brief


def _age(path: Path, seconds: float) -> None:
    """Moves a file's modification time ``seconds`` into the past."""
    stamp = path.stat().st_mtime - seconds
    os.utime(path, (stamp, stamp))


@pytest.fixture
def renders(
    monkeypatch: pytest.MonkeyPatch, sizes: dict[Path, tuple[int, int] | None]
) -> list[dict[str, Any]]:
    """Replaces the renderer with one that writes an empty video; calls are recorded."""
    calls: list[dict[str, Any]] = []
    lock = threading.Lock()

    def fake_render(
        script: Script,
        images: list[Path],
        out: Path,
        music: Path | None,
        keep_work: bool,
        aspect: Aspect,
        use_cache: bool,
        logo: Logo | None,
        label: str,
    ) -> Path:
        script.check_images(len(images))
        out.write_bytes(b"")
        out.with_suffix(".srt").write_text("", encoding="utf-8")
        out.with_suffix(".cover.jpg").write_bytes(b"")
        with lock:
            sizes[out] = layout_for(aspect).size
            calls.append(
                {
                    "out": out,
                    "aspect": aspect,
                    "cache": use_cache,
                    "music": music,
                    "logo": logo,
                    "label": label,
                }
            )
        return out

    monkeypatch.setattr(cli, "render", fake_render)
    return calls


def test_find_jobs(tmp_path: Path) -> None:
    one = _product(tmp_path / "one", ("script.json", "script.v2.json", "script.v10.json"))
    two = _product(tmp_path / "nested" / "two", ("script.v1.json",))
    _product(tmp_path / "three", ())
    (one.parent / "script.vx.json").write_text("{}", encoding="utf-8")

    jobs = batch.find_jobs(tmp_path)

    assert [(j.script.name, j.out.name) for j in jobs] == [
        ("script.v1.json", "video.v1.mp4"),
        ("script.json", "video.mp4"),
        ("script.v2.json", "video.v2.mp4"),
        ("script.v10.json", "video.v10.mp4"),
    ]
    assert jobs[0].brief == two
    assert all(j.brief == one and j.out.parent == one.parent for j in jobs[1:])


def test_find_jobs_logs_briefs_without_scripts(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _product(tmp_path / "three", ())
    assert batch.find_jobs(tmp_path) == []
    assert "No script.json" in caplog.text


def test_find_jobs_leaves_out_variants_with_the_same_video(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    brief = _product(tmp_path / "p", ("script.json", "script.v1.json", "script.v01.json"))

    found = batch.scan(tmp_path)
    jobs = batch.find_jobs(tmp_path)

    assert [j.script.name for j in jobs] == ["script.json"]
    assert len({j.out for j in jobs}) == len(jobs)
    assert found.jobs == tuple(jobs)
    assert {(c.job.script.name, c.reason) for c in found.clashes} == {
        ("script.v1.json", "same output as script.v01.json"),
        ("script.v01.json", "same output as script.v1.json"),
    }
    assert all(c.job.out == brief.parent / "video.v1.mp4" for c in found.clashes)
    assert [j.script.name for j in found.order] == [
        "script.json",
        "script.v01.json",
        "script.v1.json",
    ]
    assert "script.v1.json" in caplog.text
    assert "script.v01.json" in caplog.text
    assert any(r.levelname == "ERROR" for r in caplog.records)


def test_find_jobs_without_clashes(tmp_path: Path) -> None:
    _product(tmp_path / "p", ("script.json", "script.v1.json", "script.v2.json"))
    found = batch.scan(tmp_path)
    assert found.clashes == ()
    assert found.order == found.jobs
    assert len(found.jobs) == 3


def test_up_to_date_compares_with_every_input(tmp_path: Path) -> None:
    brief = _product(tmp_path / "p")
    job = batch.find_jobs(tmp_path)[0]
    assert not batch.is_up_to_date(job)

    job.out.write_bytes(b"")
    job.out.with_suffix(".srt").write_text("", encoding="utf-8")
    job.out.with_suffix(".cover.jpg").write_bytes(b"")
    for path in [brief, job.script, *(brief.parent / n for n in IMAGES)]:
        _age(path, 60)
    assert batch.is_up_to_date(job)

    (brief.parent / "c.jpg").touch()
    assert not batch.is_up_to_date(job)


def test_up_to_date_with_missing_image_or_bad_brief(tmp_path: Path) -> None:
    brief = _product(tmp_path / "p")
    job = batch.find_jobs(tmp_path)[0]
    job.out.write_bytes(b"")
    job.out.with_suffix(".srt").write_text("", encoding="utf-8")
    job.out.with_suffix(".cover.jpg").write_bytes(b"")
    for path in [brief, job.script, *(brief.parent / n for n in IMAGES)]:
        _age(path, 60)
    (brief.parent / "a.jpg").unlink()
    assert not batch.is_up_to_date(job)

    brief.write_text("not json", encoding="utf-8")
    _age(brief, 60)
    assert batch.is_up_to_date(job)  # only brief and script are known; the run reports it


def test_batch_renders_every_script(tmp_path: Path, renders: list[dict[str, Any]]) -> None:
    one = _product(tmp_path / "one", ("script.json", "script.v1.json"))
    two = _product(tmp_path / "two")

    result = runner.invoke(cli.app, ["batch", str(tmp_path)])

    assert result.exit_code == 0, result.output
    outs = sorted(c["out"] for c in renders)
    assert outs == sorted(
        [one.parent / "video.mp4", one.parent / "video.v1.mp4", two.parent / "video.mp4"]
    )
    assert all(
        c["aspect"] is Aspect.PORTRAIT and c["cache"] and c["music"] is None for c in renders
    )
    caption = (one.parent / "video.v1.txt").read_text(encoding="utf-8")
    assert caption.startswith(Script.load(DEMO / "script.json").caption)
    assert f"Video: {one.parent / 'video.v1.mp4'}" in result.stdout
    assert "Rendered 3, skipped 0, failed 0." in result.stdout


def test_batch_skips_up_to_date_videos(tmp_path: Path, renders: list[dict[str, Any]]) -> None:
    brief = _product(tmp_path / "p", ("script.json", "script.v1.json"))
    assert runner.invoke(cli.app, ["batch", str(tmp_path)]).exit_code == 0
    for path in [brief, *brief.parent.glob("script*.json"), *(brief.parent / n for n in IMAGES)]:
        _age(path, 60)
    renders.clear()

    (brief.parent / "script.v1.json").touch()  # edited after its video was made
    result = runner.invoke(cli.app, ["batch", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert [c["out"].name for c in renders] == ["video.v1.mp4"]
    assert "up to date" in result.stdout
    assert "Rendered 1, skipped 1, failed 0." in result.stdout


def test_up_to_date_needs_a_readable_video_of_the_aspect(
    tmp_path: Path, sizes: dict[Path, tuple[int, int] | None]
) -> None:
    brief = _product(tmp_path / "p")
    job = batch.find_jobs(tmp_path)[0]
    job.out.write_bytes(b"")
    job.out.with_suffix(".srt").write_text("", encoding="utf-8")
    job.out.with_suffix(".cover.jpg").write_bytes(b"")
    for path in [brief, job.script, *(brief.parent / n for n in IMAGES)]:
        _age(path, 60)
    assert batch.is_up_to_date(job, Aspect.PORTRAIT)
    assert not batch.is_up_to_date(job, Aspect.LANDSCAPE)
    sizes[job.out] = None  # a partial or corrupt file
    assert not batch.is_up_to_date(job, Aspect.PORTRAIT)


def test_up_to_date_needs_the_srt_next_to_the_video(tmp_path: Path) -> None:
    brief = _product(tmp_path / "p")
    job = batch.find_jobs(tmp_path)[0]
    job.out.write_bytes(b"")
    for path in [brief, job.script, *(brief.parent / n for n in IMAGES)]:
        _age(path, 60)
    assert not batch.is_up_to_date(job)  # a video made before subtitles were written
    job.out.with_suffix(".srt").write_text("", encoding="utf-8")
    job.out.with_suffix(".cover.jpg").write_bytes(b"")
    assert batch.is_up_to_date(job)


def test_up_to_date_needs_the_cover_next_to_the_video(tmp_path: Path) -> None:
    brief = _product(tmp_path / "p")
    job = batch.find_jobs(tmp_path)[0]
    job.out.write_bytes(b"")
    job.out.with_suffix(".srt").write_text("", encoding="utf-8")
    for path in [brief, job.script, *(brief.parent / n for n in IMAGES)]:
        _age(path, 60)
    assert not batch.is_up_to_date(job)  # a video made before covers were written
    job.out.with_suffix(".cover.jpg").write_bytes(b"")
    assert batch.is_up_to_date(job)


def test_batch_renders_again_for_another_aspect(
    tmp_path: Path, renders: list[dict[str, Any]]
) -> None:
    brief = _product(tmp_path / "p")
    assert runner.invoke(cli.app, ["batch", str(tmp_path)]).exit_code == 0
    for path in [brief, brief.parent / "script.json", *(brief.parent / n for n in IMAGES)]:
        _age(path, 60)
    renders.clear()

    assert runner.invoke(cli.app, ["batch", str(tmp_path)]).exit_code == 0
    assert renders == []
    result = runner.invoke(cli.app, ["batch", str(tmp_path), "--aspect", "16:9"])
    assert result.exit_code == 0, result.output
    assert [c["aspect"] for c in renders] == [Aspect.LANDSCAPE]


def test_batch_force_renders_up_to_date_videos(
    tmp_path: Path, renders: list[dict[str, Any]]
) -> None:
    brief = _product(tmp_path / "p")
    (brief.parent / "video.mp4").write_bytes(b"")
    (brief.parent / "video.srt").write_text("", encoding="utf-8")
    (brief.parent / "video.cover.jpg").write_bytes(b"")
    for path in [brief, brief.parent / "script.json", *(brief.parent / n for n in IMAGES)]:
        _age(path, 60)

    assert runner.invoke(cli.app, ["batch", str(tmp_path)]).exit_code == 0
    assert renders == []
    result = runner.invoke(cli.app, ["batch", str(tmp_path), "--force"])
    assert result.exit_code == 0, result.output
    assert len(renders) == 1


def test_batch_continues_past_failures(tmp_path: Path, renders: list[dict[str, Any]]) -> None:
    good = _product(tmp_path / "good")
    missing = _product(tmp_path / "missing")
    (missing.parent / "b.jpg").unlink()
    bad = _product(tmp_path / "bad")
    (bad.parent / "script.json").write_text(json.dumps({"title": "x"}), encoding="utf-8")

    result = runner.invoke(cli.app, ["batch", str(tmp_path)])

    assert result.exit_code == 1
    assert [c["out"] for c in renders] == [good.parent / "video.mp4"]
    assert "Product images cannot be used:" in result.stdout
    assert "b.jpg" in result.stdout
    assert "invalid Script: scenes: Field required" in result.stdout
    assert "Rendered 1, skipped 0, failed 2." in result.stdout
    assert not (missing.parent / "video.mp4").exists()


def test_batch_reports_a_brief_that_is_not_utf8(
    tmp_path: Path, renders: list[dict[str, Any]]
) -> None:
    good = _product(tmp_path / "good")
    bad = _product(tmp_path / "bad")
    bad.write_bytes(
        json.dumps(
            {"name": "Café", "description": "x", "images": IMAGES}, ensure_ascii=False
        ).encode("cp1252")
    )

    result = runner.invoke(cli.app, ["batch", str(tmp_path)])

    assert result.exit_code == 1
    assert not isinstance(result.exception, UnicodeDecodeError)
    assert [c["out"] for c in renders] == [good.parent / "video.mp4"]
    assert f"{bad} is not UTF-8 text" in result.stdout
    assert "Rendered 1, skipped 0, failed 1." in result.stdout


def test_up_to_date_with_a_brief_that_is_not_utf8(tmp_path: Path) -> None:
    brief = _product(tmp_path / "p")
    brief.write_bytes('{"name": "Café"}'.encode("cp1252"))
    job = batch.find_jobs(tmp_path)[0]
    assert batch.inputs(job) == [job.brief, job.script]
    assert not batch.is_up_to_date(job)


def test_batch_reports_variants_with_the_same_video(
    tmp_path: Path, renders: list[dict[str, Any]]
) -> None:
    clash = _product(tmp_path / "clash", ("script.json", "script.v1.json", "script.v01.json"))
    good = _product(tmp_path / "good", ("script.v1.json",))

    result = runner.invoke(cli.app, ["batch", str(tmp_path)])

    assert result.exit_code == 1
    assert sorted(c["out"] for c in renders) == sorted(
        [clash.parent / "video.mp4", good.parent / "video.v1.mp4"]
    )
    assert "same output as script.v01.json" in result.stdout
    assert "same output as script.v1.json" in result.stdout
    assert "Rendered 2, skipped 0, failed 2." in result.stdout
    assert not (clash.parent / "video.v1.mp4").exists()


def test_batch_reports_render_errors(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _product(tmp_path / "p")

    def broken(*args: Any, **kwargs: Any) -> Path:
        raise RuntimeError("ffmpeg failed:\nUnknown encoder")

    monkeypatch.setattr(cli, "render", broken)
    result = runner.invoke(cli.app, ["batch", str(tmp_path)])

    assert result.exit_code == 1
    assert "ffmpeg failed: Unknown encoder" in result.stdout
    assert "failed 1." in result.stdout


def test_batch_summary_shows_paths_and_reasons_literally(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _product(tmp_path / "[old]")

    def broken(*args: Any, **kwargs: Any) -> Path:
        raise RuntimeError("bad [red]tag")

    monkeypatch.setattr(cli, "render", broken)
    result = runner.invoke(cli.app, ["batch", str(tmp_path)])

    assert result.exit_code == 1
    assert "[old]/script.json" in result.stdout
    assert "[old]/video.mp4" in result.stdout
    assert "bad [red]tag" in result.stdout


def test_batch_jobs_render_at_the_same_time(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _product(tmp_path / "p", ("script.v1.json", "script.v2.json"))
    both_started = threading.Barrier(2, timeout=10)

    def waiting_render(script: Script, images: list[Path], out: Path, **kwargs: Any) -> Path:
        both_started.wait()  # breaks (and fails the job) unless both run at once
        out.write_bytes(b"")
        return out

    monkeypatch.setattr(cli, "render", waiting_render)
    result = runner.invoke(cli.app, ["batch", str(tmp_path), "--jobs", "2"])

    assert result.exit_code == 0, result.output
    assert "Rendered 2, skipped 0, failed 0." in result.stdout


def test_batch_options_reach_the_renderer(tmp_path: Path, renders: list[dict[str, Any]]) -> None:
    _product(tmp_path / "p")
    result = runner.invoke(cli.app, ["batch", str(tmp_path), "--aspect", "1:1", "--no-cache"])
    assert result.exit_code == 0, result.output
    assert renders[0]["aspect"] is Aspect.SQUARE
    assert renders[0]["cache"] is False


def test_batch_without_scripts(tmp_path: Path, renders: list[dict[str, Any]]) -> None:
    _product(tmp_path / "p", ())
    result = runner.invoke(cli.app, ["batch", str(tmp_path)])
    assert result.exit_code == 1
    assert "No product.json with a script.json" in result.stderr


@pytest.mark.parametrize("args", [["missing-folder"], [".", "--jobs", "0"]])
def test_batch_usage_errors(args: list[str], renders: list[dict[str, Any]]) -> None:
    result = runner.invoke(cli.app, ["batch", *args])
    assert result.exit_code == 2
    assert renders == []


def test_batch_renders_again_when_the_logo_changes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, renders: list[dict[str, Any]]
) -> None:
    """A finished video is kept only while its stored logo fingerprint is the wanted one."""
    comments: dict[Path, str | None] = {}
    monkeypatch.setattr(ffmpeg, "video_comment", comments.get)
    brief = _product(tmp_path / "p")
    logo = tmp_path / "brand.png"
    Image.new("RGBA", (300, 80), (0, 0, 255, 128)).save(logo)

    def run(*args: str) -> list[Logo | None]:
        renders.clear()
        result = runner.invoke(cli.app, ["batch", str(tmp_path), *args])
        assert result.exit_code == 0, result.output
        for call in renders:
            comments[call["out"]] = call["logo"].fingerprint() if call["logo"] else None
        for path in [brief, logo, brief.parent / "script.json"]:
            _age(path, 60)
        for name in IMAGES:
            _age(brief.parent / name, 60)
        return [c["logo"] for c in renders]

    assert run() == [None]
    assert run() == []
    assert run("--logo", str(logo)) == [Logo(logo.resolve())]
    assert run("--logo", str(logo)) == []
    corner = run("--logo", str(logo), "--logo-corner", "bottom-left")
    assert corner == [Logo(logo.resolve(), LogoCorner.BOTTOM_LEFT)]
    assert run() == [None]

    data = json.loads(brief.read_text(encoding="utf-8")) | {"logo": str(logo)}
    brief.write_text(json.dumps(data), encoding="utf-8")
    _age(brief, 60)
    assert run("--no-logo") == []  # the video without a logo is what is wanted
    assert run() == [Logo(logo.resolve())]
    assert run("--no-logo") == [None]


def test_batch_logo_errors(tmp_path: Path, renders: list[dict[str, Any]]) -> None:
    brief = _product(tmp_path / "p")
    result = runner.invoke(cli.app, ["batch", str(tmp_path), "--logo", str(tmp_path / "no.png")])
    assert result.exit_code == 1
    assert "Logo cannot be used:" in result.stderr
    assert "Rendered" not in result.stdout

    data = json.loads(brief.read_text(encoding="utf-8")) | {"logo": "missing.png"}
    brief.write_text(json.dumps(data), encoding="utf-8")
    result = runner.invoke(cli.app, ["batch", str(tmp_path)])
    assert result.exit_code == 1
    assert "Logo cannot be used:" in result.stdout
    assert renders == []


def test_batch_platform_picks_the_aspect_and_warns(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
    renders: list[dict[str, Any]],
) -> None:
    brief = _product(tmp_path / "p")
    info = ffmpeg.VideoInfo((1080, 1080), PRESETS[Platform.FEED].max_seconds + 5)
    monkeypatch.setattr(ffmpeg, "video_info", lambda path: info)

    result = runner.invoke(cli.app, ["batch", str(tmp_path), "--platform", "feed"])
    assert result.exit_code == 0, result.output
    assert [c["aspect"] for c in renders] == [Aspect.SQUARE]
    assert "limit set for feed" in caplog.text

    for path in [brief, brief.parent / "script.json", *(brief.parent / n for n in IMAGES)]:
        _age(path, 60)
    renders.clear()
    caplog.clear()
    result = runner.invoke(cli.app, ["batch", str(tmp_path), "--platform", "feed"])
    assert result.exit_code == 0, result.output
    assert renders == []
    assert "limit set for feed" in caplog.text  # skipped videos are checked too


def test_batch_with_client_footage(
    tmp_path: Path, renders: list[dict[str, Any]], write_clip: Callable[..., Path]
) -> None:
    """A clip is checked like a photo, and editing it renders the video again."""
    brief = _product(tmp_path / "p")
    clip = write_clip(brief.parent / "use.mp4")
    images = [*IMAGES[:3], clip.name]
    brief.write_text(
        json.dumps({"name": "Bottle", "description": "Cold.", "images": images}), encoding="utf-8"
    )
    for path in brief.parent.iterdir():
        _age(path, 60)
    command = ["batch", str(tmp_path)]
    assert "Rendered 1, skipped 0" in runner.invoke(cli.app, command).stdout
    assert "Rendered 0, skipped 1" in runner.invoke(cli.app, command).stdout
    clip.write_bytes(b"not a video")
    _age(brief.parent / "video.mp4", 30)
    result = runner.invoke(cli.app, command)
    assert result.exit_code == 1
    assert "use.mp4: not a video ffmpeg can read" in result.stdout
    assert len(renders) == 1


@pytest.mark.parametrize("force", [[], ["--force"]])
def test_batch_keeps_a_clip_named_like_the_output(
    tmp_path: Path,
    renders: list[dict[str, Any]],
    write_clip: Callable[..., Path],
    force: list[str],
) -> None:
    """The clip is not taken for a finished video, and other jobs still run."""
    brief = _product(tmp_path / "p", ("script.json", "script.v1.json"))
    clip = write_clip(brief.parent / "video.mp4")
    before = clip.read_bytes()
    images = [*IMAGES[:3], clip.name]
    brief.write_text(
        json.dumps({"name": "Bottle", "description": "Cold.", "images": images}), encoding="utf-8"
    )
    result = runner.invoke(cli.app, ["batch", str(tmp_path), *force])
    assert result.exit_code == 1
    assert "would overwrite its own source" in result.stdout
    assert "Rendered 1, skipped 0, failed 1." in result.stdout
    assert [call["out"].name for call in renders] == ["video.v1.mp4"]
    assert clip.read_bytes() == before


def test_batch_renders_again_when_the_music_changes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    renders: list[dict[str, Any]],
    write_tone: Callable[[Path], Path],
) -> None:
    """The stored track fingerprint decides; a video from 0.5.0 has none and is kept."""
    comments: dict[Path, str | None] = {}
    monkeypatch.setattr(ffmpeg, "video_comment", comments.get)
    brief = _product(tmp_path / "p")
    folder = tmp_path / "music"
    folder.mkdir()
    one, two = write_tone(folder / "one.wav"), write_tone(tmp_path / "two.mp3")

    def run(*args: str) -> list[Path | None]:
        renders.clear()
        for path in brief.parent.glob("*.js*"):
            _age(path, 60)
        for name in IMAGES:
            _age(brief.parent / name, 60)
        result = runner.invoke(cli.app, ["batch", str(tmp_path), *args])
        assert result.exit_code == 0, result.output
        for call in renders:
            comments[call["out"]] = video_comment(call["logo"], call["music"])
        return [c["music"] for c in renders]

    assert run() == [None]
    assert comments == {brief.parent / "video.mp4": None}  # as 0.5.0 wrote it
    assert run() == []
    assert run("--music", str(folder)) == [one]
    assert run("--music", str(folder)) == []
    assert run("--music", str(one)) == []  # the same track by its own name
    assert run("--music", str(two)) == [two]
    assert run() == [None]


def test_batch_music_errors(
    tmp_path: Path, renders: list[dict[str, Any]], write_tone: Callable[[Path], Path]
) -> None:
    _product(tmp_path / "p")
    folder = tmp_path / "music"
    folder.mkdir()
    for music, message in ((folder, "has no tracks"), (tmp_path / "no.mp3", "does not exist")):
        result = runner.invoke(cli.app, ["batch", str(tmp_path), "--music", str(music)])
        assert result.exit_code == 1
        assert message in result.stderr
        assert "Rendered" not in result.stdout
    (folder / "bad.mp3").write_bytes(b"not music")
    result = runner.invoke(cli.app, ["batch", str(tmp_path), "--music", str(folder)])
    assert result.exit_code == 1
    assert "has no audio ffmpeg can read" in result.stdout  # a failed job, not a stop
    assert "failed 1." in result.stdout
    assert renders == []


def test_batch_renders_again_when_the_ai_label_changes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, renders: list[dict[str, Any]]
) -> None:
    comments: dict[Path, str | None] = {}
    monkeypatch.setattr(ffmpeg, "video_comment", comments.get)
    brief = _product(tmp_path / "p")
    data = json.loads(brief.read_text(encoding="utf-8"))

    def run(*args: str) -> list[str]:
        renders.clear()
        for path in [brief, brief.parent / "script.json", *(brief.parent / n for n in IMAGES)]:
            _age(path, 60)
        result = runner.invoke(cli.app, ["batch", str(tmp_path), *args])
        assert result.exit_code == 0, result.output
        for call in renders:
            comments[call["out"]] = video_comment(call["logo"], call["music"], call["label"])
        return [c["label"] for c in renders]

    assert run() == [""]
    assert comments == {brief.parent / "video.mp4": None}  # as 0.5.0 wrote it
    assert run() == []
    assert run("--ai-label", "AI-generated") == ["AI-generated"]
    assert "AI-generated" in (brief.parent / "video.txt").read_text(encoding="utf-8")
    brief.write_text(json.dumps(data | {"ai_label": "AI-generated"}), encoding="utf-8")
    assert run() == []  # the same label from the brief
    assert run("--ai-label", "AI voice") == ["AI voice"]
    assert run("--ai-label", "") == [""]
