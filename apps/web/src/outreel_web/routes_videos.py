"""Video projects: list, create, edit, preview, render and download."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, Response

from outreel_studio.footage import is_clip
from outreel_studio.layout import LogoCorner
from outreel_studio.models import Product, Scene, Script, check_ai_label
from outreel_studio.plan import WORDS_PER_SECOND
from outreel_studio.platforms import PRESETS, Platform
from outreel_studio.tts import GAP_SECONDS

from . import outreach, projects
from .jobs import BusyError, Job
from .projects import BRIEF, MAX_SCENES, PREVIEW, SCRIPT, VOICES, Project
from .web import ProjectPath, Services, Shared, T, go, page

router = APIRouter(prefix="/videos")

SPEEDS = ("-15%", "-10%", "-5%", "+0%", "+5%", "+8%", "+10%", "+15%", "+20%", "+30%")
"""Speaking rates offered in the editor."""


VOICE = r"^[A-Za-z0-9-]{3,80}$"
RATE = r"^[+-]\d{1,2}%$"


def _files(uploads: list[UploadFile] | None) -> list[UploadFile]:
    """The files that were really chosen; an empty field sends one without a name."""
    return [upload for upload in uploads or [] if upload.filename]


def _lines(text: str) -> list[str]:
    """The non-blank lines of a text field."""
    return [line.strip() for line in text.splitlines() if line.strip()]


def _editable(project: Project, shared: Shared) -> None:
    """Refuses changes while a job reads or writes the project.

    Raises:
        BusyError: A job is running.
    """
    if shared.jobs.busy(project.job_key):
        raise BusyError("Something is still running here. Wait until it is finished.")


@router.get("")
def list_videos(request: Request, shared: Shared) -> Response:
    """All video projects."""
    cards = shared.projects.cards()
    busy = {card.project.key for card in cards if shared.jobs.busy(card.project.job_key)}
    jobs = {card.project.key: shared.jobs.latest(card.project.job_key) for card in cards}
    return page(
        request,
        "videos.html",
        cards=cards,
        busy=busy,
        failed={key for key, job in jobs.items() if job is not None and job.error},
        to_make=sum(card.project.to_make and card.project.key not in busy for card in cards),
        trashed=len(shared.projects.trashed()),
    )


def _start(shared: Services, project: Project) -> None:
    """Queues the rendering of a video that is not a lead's demo."""
    shared.jobs.start(
        project.job_key,
        "Making the video",
        f"{project.url}#result",
        lambda job: job.notes.extend(projects.make_video(project)),
    )


@router.post("/make-all")
def make_all(shared: Shared, t: T) -> Response:
    """Makes every video that has a script and is missing or outdated."""
    started = 0
    for card in shared.projects.cards():
        if card.project.to_make and not shared.jobs.busy(card.project.job_key):
            _start(shared, card.project)
            started += 1
    if not started:
        raise ValueError("Every video with a script is already made.")
    return go("/videos", t("Making {n} videos, two at a time.", n=started))


@router.get("/trash")
def list_trash(request: Request, shared: Shared) -> Response:
    """The deleted videos."""
    return page(request, "trash.html", items=shared.projects.trashed())


@router.post("/trash/restore")
def restore(shared: Shared, t: T, entry: Annotated[str, Form()]) -> Response:
    """Takes a deleted video back."""
    return go(shared.projects.restore(entry).url, t("The video is back."))


@router.get("/new")
def new_video(request: Request, shared: Shared) -> Response:
    """The two ways to start a video."""
    return page(
        request, "video_new.html", job=shared.jobs.latest("new"), has_ai=_ai("product_brief")
    )


def _ai(task: str) -> bool:
    return projects.ai_ready(task)


@router.get("/voice-sample")
def hear_voice(
    voice: Annotated[str, Query(pattern=VOICE)], rate: Annotated[str, Query(pattern=RATE)]
) -> Response:
    """A sentence in the chosen voice and speed."""
    try:
        sound = projects.voice_sample(voice, rate)
    except RuntimeError as exc:
        return PlainTextResponse(str(exc), 502)
    return Response(sound, media_type="audio/wav", headers={"Cache-Control": "private"})


@router.post("/from-link")
def create_from_link(shared: Shared, url: Annotated[str, Form()]) -> Response:
    """Starts a video from a public product page."""
    link = url.strip()
    if "://" not in link:
        link = f"https://{link}"

    def work(job: Job) -> None:
        project = shared.projects.new(projects.link_title(link))
        try:
            projects.fill_from_link(project, link)
        except Exception:
            shared.projects.discard(project)
            raise
        job.back = project.url

    shared.jobs.start("new", "Reading the product page", "/videos/new", work)
    return go("/videos/new")


@router.post("")
def create_by_hand(
    shared: Shared,
    t: T,
    name: Annotated[str, Form(max_length=200)],
    description: Annotated[str, Form(max_length=5000)],
    language: Annotated[str, Form()] = "Vietnamese",
    price: Annotated[str, Form(max_length=100)] = "",
    photos: Annotated[list[UploadFile] | None, File()] = None,
) -> Response:
    """Starts a video from typed-in details and uploaded photos."""
    if not name.strip() or not description.strip():
        raise ValueError("Give the product a name and a description.")
    project = shared.projects.new(name)
    Product(
        name=name.strip(), description=description.strip(), language=language, price=price.strip()
    ).save(project.folder / BRIEF)
    problems = projects.add_media(project, [(f.filename or "", f.file) for f in _files(photos)])
    return go(project.url, "\n".join(problems) or t("Video created."), error=bool(problems))


@router.get("/{key}")
def show_video(request: Request, project: ProjectPath, shared: Shared) -> Response:
    """The workspace of one video."""
    try:
        product, script, options = project.product(), project.script(), project.options()
    except (OSError, ValueError) as exc:
        return page(request, "error.html", 422, detail=str(exc))
    media = [(name, is_clip(Path(name)), project.version(name)) for name in product.images]
    outputs = projects.outputs(project)
    caption = (project.folder / outputs["caption"]) if outputs["caption"] else None
    voices = dict(VOICES)
    if script is not None:
        voices.setdefault(script.voice, script.voice)
    speeds = list(SPEEDS)
    if script is not None and script.rate not in speeds:
        speeds.append(script.rate)
    return page(
        request,
        "video.html",
        project=project,
        product=product,
        script=script,
        options=options,
        media=media,
        outputs=outputs,
        caption=caption.read_text(encoding="utf-8") if caption else "",
        preview=PREVIEW if project.version(PREVIEW) >= project.version(SCRIPT) > 0 else "",
        platforms={p.value: PRESETS[p] for p in Platform},
        corners=[corner.value for corner in LogoCorner],
        voices=voices,
        speeds=speeds,
        words_per_second=WORDS_PER_SECOND,
        gap_seconds=GAP_SECONDS,
        max_scenes=MAX_SCENES,
        has_ai=_ai("video_script"),
        job=shared.jobs.latest(project.job_key),
    )


@router.get("/{key}/files/{name}")
def show_file(project: ProjectPath, name: str, download: bool = False) -> Response:
    """A photo, clip or finished file of the project."""
    path = project.file(name)
    if path is None:
        raise HTTPException(404)
    title = f"{project.folder.name}{path.suffix}" if download else None
    return FileResponse(path, filename=title, headers={"Cache-Control": "private, no-cache"})


@router.get("/{key}/all.zip")
def download_all(project: ProjectPath) -> Response:
    """The finished video and everything to post with it."""
    name = f"{project.folder.name}.zip"
    headers = {
        "Content-Disposition": f'attachment; filename="{name}"',
        "Cache-Control": "no-store",
    }
    return Response(projects.bundle(project), media_type="application/zip", headers=headers)


@router.post("/{key}/product")
def save_product(
    project: ProjectPath,
    shared: Shared,
    t: T,
    name: Annotated[str, Form(max_length=200)],
    description: Annotated[str, Form(max_length=5000)],
    features: Annotated[str, Form(max_length=5000)] = "",
    price: Annotated[str, Form(max_length=100)] = "",
    offer: Annotated[str, Form(max_length=300)] = "",
    audience: Annotated[str, Form(max_length=300)] = "",
    language: Annotated[str, Form(max_length=50)] = "English",
    target_seconds: Annotated[int, Form(ge=10, le=90)] = 30,
) -> Response:
    """Saves the product details."""
    _editable(project, shared)
    if not name.strip() or not description.strip():
        raise ValueError("Give the product a name and a description.")
    changes = {
        "name": name.strip(),
        "description": description.strip().replace("\r\n", "\n"),
        "features": _lines(features),
        "price": price.strip(),
        "offer": offer.strip(),
        "audience": audience.strip(),
        "language": language.strip() or "English",
        "target_seconds": target_seconds,
    }
    project.product().model_copy(update=changes).save(project.folder / BRIEF)
    return go(f"{project.url}#product", t("Product details saved."))


@router.post("/{key}/photos")
def upload_photos(
    project: ProjectPath,
    shared: Shared,
    t: T,
    photos: Annotated[list[UploadFile] | None, File()] = None,
) -> Response:
    """Adds photos and clips."""
    _editable(project, shared)
    chosen = _files(photos)
    if not chosen:
        raise ValueError("Choose at least one photo or clip.")
    problems = projects.add_media(project, [(f.filename or "", f.file) for f in chosen])
    return go(
        f"{project.url}#photos", "\n".join(problems) or t("Photos added."), error=bool(problems)
    )


@router.post("/{key}/photos/{index}/remove")
def remove_photo(project: ProjectPath, shared: Shared, index: int) -> Response:
    """Takes a photo out of the video."""
    _editable(project, shared)
    projects.remove_media(project, index)
    return go(f"{project.url}#photos")


@router.post("/{key}/script/new")
def new_script(
    project: ProjectPath, shared: Shared, with_ai: Annotated[bool, Form()] = False
) -> Response:
    """Writes a first script, or a new one in place of the current one."""
    if not with_ai:
        _editable(project, shared)
        projects.write_script(project, with_ai=False)
        return go(f"{project.url}#script")
    lead = project.lead_id
    reference = outreach.lead_reference(lead) if lead is not None else None
    shared.jobs.start(
        project.job_key,
        "Writing the script",
        f"{project.url}#script",
        lambda job: projects.write_script(project, with_ai=True, reference=reference),
    )
    return go(project.url)


@router.post("/{key}/script")
def save_script(
    project: ProjectPath,
    shared: Shared,
    t: T,
    text: Annotated[list[str], Form()],
    headline: Annotated[list[str], Form()],
    image: Annotated[list[int], Form()],
    voice: Annotated[str, Form(pattern=VOICE)],
    rate: Annotated[str, Form(pattern=RATE)],
    caption: Annotated[str, Form(max_length=5000)] = "",
    hashtags: Annotated[str, Form(max_length=1000)] = "",
    platform: Annotated[Platform, Form()] = Platform.TIKTOK,
    ai_label: Annotated[str, Form()] = "",
    logo_corner: Annotated[LogoCorner, Form()] = LogoCorner.TOP_RIGHT,
    logo: Annotated[UploadFile | None, File()] = None,
    music: Annotated[UploadFile | None, File()] = None,
    remove_logo: Annotated[bool, Form()] = False,
    remove_music: Annotated[bool, Form()] = False,
    then: Annotated[str, Form()] = "save",
) -> Response:
    """Saves the script and the look, then previews or renders if asked to."""
    _editable(project, shared)
    if not len(text) == len(headline) == len(image) <= MAX_SCENES:
        raise ValueError("The scenes were not sent completely. Reload the page and try again.")
    if not all(words.strip() for words in text):
        raise ValueError("Every scene needs a text for the voice.")
    old = project.script()
    script = Script(
        title=old.title if old is not None else project.product().name,
        scenes=[
            Scene(text=" ".join(words.split()), headline=" ".join(big.split()), image=number)
            for words, big, number in zip(text, headline, image, strict=True)
        ],
        caption=caption.strip().replace("\r\n", "\n"),
        hashtags=hashtags.replace("#", " ").replace(",", " ").split(),
        voice=voice,
        rate=rate,
    )
    if script != old:
        script.save(project.folder / SCRIPT)
    product = project.product()
    look = {"ai_label": check_ai_label(ai_label), "logo_corner": logo_corner}
    if remove_logo:
        look["logo"] = ""
    changed = product.model_copy(update=look)
    if changed != product:
        changed.save(project.folder / BRIEF)
    options = project.options().model_copy(update={"platform": platform})
    if remove_music:
        options.music = ""
    project.save_options(options)
    if logo is not None and logo.filename:
        projects.set_logo(project, logo.filename, logo.file)
    if music is not None and music.filename:
        projects.set_music(project, music.filename, music.file)
    if then not in {"preview", "render"}:
        return go(f"{project.url}#script", t("Saved."))
    script.check_images(len(product.images))
    work: Callable[[Job], object]
    if then == "preview":
        title = "Making the preview"
        work = lambda job: projects.make_preview(project)  # noqa: E731
    elif project.lead_id is not None:
        title = "Making the video"
        work = lambda job: outreach.render_lead_demo(project)  # noqa: E731
    else:
        _start(shared, project)
        return go(f"{project.url}#result")
    shared.jobs.start(project.job_key, title, f"{project.url}#result", work)
    return go(f"{project.url}#result")


@router.post("/{key}/copy")
def copy(project: ProjectPath, shared: Shared, t: T) -> Response:
    """Copies a video, to try another script or look."""
    _editable(project, shared)
    if project.lead_id is not None:
        raise ValueError("A lead's demo stays with the lead.")
    title = t("{name} (copy)", name=project.product().name)
    return go(shared.projects.copy(project, title).url, t("This is the copy."))


@router.post("/{key}/discard")
def discard(project: ProjectPath, shared: Shared, t: T) -> Response:
    """Moves a video to the trash folder."""
    _editable(project, shared)
    if project.lead_id is not None:
        raise ValueError("A lead's demo stays with the lead.")
    shared.projects.discard(project)
    return go(
        "/videos",
        t("Moved to the trash. You can take it back from there."),
    )
