"""Video projects: folders with a brief, media, a script and the rendered files.

A project is the folder the command line works with (``product.json``, ``script.json``,
``video.mp4`` …), so both can be used on the same one. The demo folder of a lead has the
same shape. Only ``options.json`` is new: the choices the command line takes as options.
"""

from __future__ import annotations

import re
import shutil
import tempfile
import unicodedata
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import BinaryIO
from urllib.parse import urlsplit

from pydantic import BaseModel

from outreel_llm import LLM, ConfigError
from outreel_studio import ffmpeg, webpage
from outreel_studio.briefgen import generate_brief
from outreel_studio.footage import CLIP_SUFFIXES, check_media, is_clip
from outreel_studio.logo import Logo, LogoOptions, check_logo
from outreel_studio.models import Product, Scene, Script
from outreel_studio.music import TRACK_SUFFIXES, check_track
from outreel_studio.platforms import Platform, length_warning, pick_aspect
from outreel_studio.preview import preview
from outreel_studio.render import cover_path, render, srt_path, write_post
from outreel_studio.scriptgen import generate_script
from outreel_studio.settings import StudioSettings
from outreel_studio.tts import synthesize
from outreel_studio.voicecache import VoiceCache

BRIEF = "product.json"
SCRIPT = "script.json"
OPTIONS = "options.json"
VIDEO = "video.mp4"
PREVIEW = "preview.jpg"
TRASH = ".trash"
"""Folder that deleted projects are moved to."""

PHOTO_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".webp"})
"""Photo file types a browser can also show."""

MAX_UPLOAD = 300_000_000
"""Largest uploaded file, in bytes."""

MAX_SCENES = 20
VOICES = {
    "vi-VN-HoaiMyNeural": "Hoài My (Tiếng Việt)",
    "vi-VN-NamMinhNeural": "Nam Minh (Tiếng Việt)",
    "en-US-AvaMultilingualNeural": "Ava (English)",
    "en-US-AndrewMultilingualNeural": "Andrew (English)",
    "en-US-EmmaMultilingualNeural": "Emma (English)",
    "en-US-BrianMultilingualNeural": "Brian (English)",
}
"""Voices offered in the editor; a script may name any other Edge TTS voice."""

RESERVED = frozenset({"new", "trash", "voice-sample", "make-all", "from-link"})
"""Names that are pages under ``/videos`` themselves."""

_KEY = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


class Options(BaseModel):
    """Render choices of a project.

    Attributes:
        platform: Where the video will be posted; picks the aspect ratio.
        music: File name of the background track in the project folder, or empty.
    """

    platform: Platform = Platform.TIKTOK
    music: str = ""


def slugify(text: str) -> str:
    """A folder name for a title: lower-case ASCII words joined by hyphens.

    >>> slugify("Bình giữ nhiệt Đỏ 1L")
    'binh-giu-nhiet-do-1l'
    """
    text = text.replace("đ", "d").replace("Đ", "D")
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return "-".join(re.findall(r"[a-z0-9]+", plain))[:60].strip("-") or "video"


@dataclass(frozen=True)
class Project:
    """One project folder.

    Attributes:
        folder: The folder.
        key: Its name in URLs: the folder's name, or ``lead-<id>`` for a lead's demo.
        lead_id: The lead whose demo it is, if any.
    """

    folder: Path
    key: str
    lead_id: int | None = None

    @property
    def url(self) -> str:
        """The project's page."""
        return f"/videos/{self.key}"

    @property
    def job_key(self) -> str:
        """The key of its background jobs, shared with the lead's own ones."""
        return f"lead:{self.lead_id}" if self.lead_id is not None else f"video:{self.key}"

    @property
    def exists(self) -> bool:
        """Whether the project has a brief."""
        return (self.folder / BRIEF).is_file()

    def product(self) -> Product:
        """Loads the brief."""
        return Product.load(self.folder / BRIEF)

    def script(self) -> Script | None:
        """Loads the script, or returns ``None`` when there is none yet."""
        path = self.folder / SCRIPT
        return Script.load(path) if path.is_file() else None

    def options(self) -> Options:
        """Loads the render choices, or the defaults."""
        path = self.folder / OPTIONS
        if not path.is_file():
            return Options()
        return Options.model_validate_json(path.read_text(encoding="utf-8"))

    def save_options(self, options: Options) -> None:
        """Writes the render choices when they changed."""
        if options != self.options():
            (self.folder / OPTIONS).write_text(options.model_dump_json(indent=2), encoding="utf-8")

    def images(self, product: Product) -> list[Path]:
        """The paths of the brief's photos and clips."""
        return [(self.folder / name).resolve() for name in product.images]

    def logo(self, product: Product) -> Logo | None:
        """The brief's logo, if it names one."""
        return LogoOptions().resolve(product, self.folder)

    def file(self, name: str) -> Path | None:
        """A file directly in the folder that pages may show, or ``None``."""
        path = self.folder / name
        shown = PHOTO_SUFFIXES | CLIP_SUFFIXES | TRACK_SUFFIXES | {".srt", ".txt"}
        if name != path.name or name.startswith(".") or path.suffix.lower() not in shown:
            return None
        return path if path.is_file() and not path.is_symlink() else None

    def version(self, name: str) -> int:
        """Changes whenever a file does; used in URLs so browsers do not show an old one."""
        try:
            return (self.folder / name).stat().st_mtime_ns
        except OSError:
            return 0

    @property
    def to_make(self) -> bool:
        """Whether there is a script whose video is missing or outdated."""
        return bool(self.version(SCRIPT)) and (self.outdated or not self.version(VIDEO))

    @property
    def outdated(self) -> bool:
        """Whether something changed since the video was rendered."""
        made = self.version(VIDEO)
        return bool(made) and any(self.version(n) > made for n in (BRIEF, SCRIPT, OPTIONS))


@dataclass(frozen=True)
class Card:
    """What the list of videos shows of a project.

    Attributes:
        project: The project.
        name: The product's name, or the folder's when the brief cannot be read.
        picture: File name of the cover or first photo, or empty.
        stage: ``"video"``, ``"script"``, ``"brief"`` or ``"broken"``.
        changed: When it last changed.
    """

    project: Project
    name: str
    picture: str
    stage: str
    changed: datetime


@dataclass(frozen=True)
class Trashed:
    """A deleted project.

    Attributes:
        entry: Name of its folder in the trash.
        name: The product's name, or the folder's when the brief cannot be read.
        deleted: When it was deleted.
    """

    entry: str
    name: str
    deleted: datetime


_TRASHED = re.compile(rf"({_KEY.pattern})-(\d{{8}}-\d{{6}}-\d{{6}})")


class Projects:
    """The folder that holds the projects."""

    def __init__(self, root: Path) -> None:
        """Uses ``root``, which is created with the first project."""
        self.root = root

    def get(self, key: str) -> Project | None:
        """Returns a project by its key, or ``None``."""
        if not _KEY.fullmatch(key):
            return None
        project = Project(self.root / key, key)
        return project if project.exists else None

    def cards(self) -> list[Card]:
        """Lists the projects, last changed first."""
        if not self.root.is_dir():
            return []
        found = [self.get(path.name) for path in self.root.iterdir()]
        cards = [_card(project) for project in found if project is not None]
        return sorted(cards, key=lambda card: card.changed, reverse=True)

    def new(self, title: str) -> Project:
        """Makes the empty folder of a new project, named after ``title``."""
        base = slugify(title)
        if base in RESERVED or re.fullmatch(r"lead-\d+", base):  # the latter are leads' demos
            base = f"video-{base}"
        self.root.mkdir(parents=True, exist_ok=True)
        number, key = 1, base
        while True:
            try:
                (self.root / key).mkdir()
            except FileExistsError:
                number += 1
                key = f"{base}-{number}"
            else:
                return Project(self.root / key, key)

    def copy(self, project: Project, title: str) -> Project:
        """Copies a video's details, media, script and look, without what was rendered."""
        product, script, options = project.product(), project.script(), project.options()
        copied = self.new(title)
        for name in {*product.images, product.logo, options.music} - {""}:
            source = project.file(name)
            if source is not None:
                shutil.copy2(source, copied.folder / name)
        product.model_copy(update={"name": title}).save(copied.folder / BRIEF)
        if script is not None:
            script.save(copied.folder / SCRIPT)
        copied.save_options(options)
        return copied

    def discard(self, project: Project) -> None:
        """Moves a project to the trash folder; nothing is erased."""
        trash = self.root / TRASH
        trash.mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        project.folder.rename(trash / f"{project.key}-{stamp}")

    def trashed(self) -> list[Trashed]:
        """Lists the deleted projects, last deleted first."""
        trash = self.root / TRASH
        found = []
        for path in trash.iterdir() if trash.is_dir() else ():
            match = _TRASHED.fullmatch(path.name)
            if match is None:
                continue
            try:
                name = Product.load(path / BRIEF).name
            except (OSError, ValueError):
                name = match[1]
            deleted = datetime.strptime(match[2], "%Y%m%d-%H%M%S-%f")
            found.append(Trashed(path.name, name, deleted))
        return sorted(found, key=lambda item: item.deleted, reverse=True)

    def restore(self, entry: str) -> Project:
        """Takes a deleted project back; it gets a number if its name is in use again.

        Raises:
            ValueError: It is not in the trash.
        """
        match = _TRASHED.fullmatch(entry)
        folder = self.root / TRASH / entry
        if match is None or not folder.is_dir():
            raise ValueError("This video is not in the trash any more.")
        number, key = 1, match[1]
        while (self.root / key).exists():
            number += 1
            key = f"{match[1]}-{number}"
        folder.rename(self.root / key)
        return Project(self.root / key, key)


def _card(project: Project) -> Card:
    """Reads what the list shows of a project; a broken brief does not hide it."""
    made = max(project.version(name) for name in (BRIEF, SCRIPT, VIDEO))
    changed = datetime.fromtimestamp(made / 1e9)
    try:
        product = project.product()
    except (OSError, ValueError):
        return Card(project, project.key, "", "broken", changed)
    photos = [name for name in product.images if not is_clip(Path(name)) and project.file(name)]
    stage, picture = "brief", photos[0] if photos else ""
    if project.version(SCRIPT):
        stage = "script"
    if project.version(VIDEO):
        stage = "video"
        cover = cover_path(project.folder / VIDEO).name
        picture = cover if project.file(cover) else picture
    return Card(project, product.name, picture, stage, changed)


def ai_ready(task: str) -> bool:
    """Whether a model with an API key serves a task."""
    try:
        llm = LLM.load()
    except ConfigError:
        return False
    return any(llm.has_key(model.provider) for model in llm.config.route(task))


def _save(source: BinaryIO, path: Path) -> None:
    """Copies an upload to a new file.

    Raises:
        ValueError: It is larger than `MAX_UPLOAD`.
    """
    left = MAX_UPLOAD
    with path.open("xb") as file:
        while chunk := source.read(1 << 20):
            left -= len(chunk)
            if left < 0:
                raise ValueError(f"The file is larger than {MAX_UPLOAD // 1_000_000} MB.")
            file.write(chunk)


def _free_name(folder: Path, stem: str, suffix: str) -> Path:
    """The first of ``<stem>_1<suffix>``, ``<stem>_2<suffix>`` … that does not exist."""
    number = 1
    while (path := folder / f"{stem}_{number}{suffix}").exists():
        number += 1
    return path


def _checked_upload(
    folder: Path, stem: str, filename: str, source: BinaryIO, allowed: frozenset[str]
) -> Path:
    """Saves an upload under a name of ours and checks that it can be used.

    Raises:
        ValueError: The type is not allowed, or the file is too large or unreadable. Nothing
            is kept.
    """
    suffix = Path(filename).suffix.lower()
    if suffix not in allowed:
        kinds = ", ".join(sorted(kind.lstrip(".") for kind in allowed))
        raise ValueError(f"{Path(filename).name}: use one of these file types: {kinds}.")
    path = _free_name(folder, stem, suffix)
    try:
        _save(source, path)
        if stem == "logo":
            check_logo(path)
        elif allowed is TRACK_SUFFIXES:
            check_track(path)
        else:
            check_media([path])
    except ValueError as exc:
        path.unlink(missing_ok=True)
        raise ValueError(str(exc).replace(str(path), Path(filename).name)) from exc
    return path


def add_media(project: Project, uploads: Sequence[tuple[str, BinaryIO]]) -> list[str]:
    """Adds photos and clips to the brief.

    Args:
        project: The project.
        uploads: File name and content of each.

    Returns:
        One message per file that could not be used; the others are added.
    """
    problems: list[str] = []
    names: list[str] = []
    for filename, source in uploads:
        try:
            allowed = PHOTO_SUFFIXES | CLIP_SUFFIXES
            names.append(_checked_upload(project.folder, "photo", filename, source, allowed).name)
        except ValueError as exc:
            problems.append(str(exc))
    if names:
        product = project.product()
        product.model_copy(update={"images": [*product.images, *names]}).save(
            project.folder / BRIEF
        )
    return problems


def remove_media(project: Project, index: int) -> None:
    """Takes a photo or clip out of the brief; scenes that showed it get the first one.

    The file stays in the folder.

    Raises:
        ValueError: There is no such photo.
    """
    product, script = project.product(), project.script()
    if not 0 <= index < len(product.images):
        raise ValueError("This photo is not in the project any more.")
    images = [name for i, name in enumerate(product.images) if i != index]
    product.model_copy(update={"images": images}).save(project.folder / BRIEF)
    if script is not None:
        for scene in script.scenes:
            if scene.image == index:
                scene.image = 0
            elif scene.image > index:
                scene.image -= 1
        script.save(project.folder / SCRIPT)


def set_logo(project: Project, filename: str, source: BinaryIO) -> None:
    """Stores a brand logo and names it in the brief.

    Raises:
        ValueError: The file cannot be used.
    """
    path = _checked_upload(project.folder, "logo", filename, source, PHOTO_SUFFIXES)
    project.product().model_copy(update={"logo": path.name}).save(project.folder / BRIEF)


def set_music(project: Project, filename: str, source: BinaryIO) -> None:
    """Stores a background track and uses it.

    Raises:
        ValueError: The file cannot be used.
    """
    path = _checked_upload(project.folder, "music", filename, source, TRACK_SUFFIXES)
    project.save_options(project.options().model_copy(update={"music": path.name}))


def link_title(url: str) -> str:
    """A title for a product link: the last part of its path, else its host."""
    parts = urlsplit(url)
    words = [part for part in parts.path.split("/") if part]
    return words[-1].rsplit(".", 1)[0] if words else (parts.hostname or "video")


def product_from_page(page: webpage.Page) -> Product:
    """Builds a brief from a page's structured data, without a model.

    Raises:
        ValueError: The page names no product.
    """
    found = page.products[0] if page.products else None
    name = found.name if found else page.title
    if not name.strip():
        raise ValueError("The page does not name a product. Fill in the details by hand instead.")
    about = (found.description if found else "") or page.description or name
    return Product(name=name, description=about, price=found.price if found else "")


def fill_from_link(project: Project, url: str) -> Product:
    """Reads a product page into a new project: the brief and its photos.

    The model writes the brief when one is set up; otherwise the page's structured data is
    used.

    Raises:
        FetchError, LLMError, ValueError: The page cannot be read, or names no product.
    """
    with webpage.open_client() as client:
        page = webpage.fetch_page(url, client)
        ready = ai_ready("product_brief")
        product = generate_brief(page.text, url) if ready else product_from_page(page)
        found = page.products[0].image_urls if page.products else ()
        urls = list(dict.fromkeys([*found, *page.image_urls]))
        photos = webpage.download_images(urls, project.folder, client)
    product = product.model_copy(update={"images": [photo.name for photo in photos]})
    product.save(project.folder / BRIEF)
    return product


def voice_for(language: str) -> str:
    """The default voice for a brief's language."""
    vietnamese = language.strip().lower() in {"vietnamese", "tiếng việt", "vi"}
    return "vi-VN-HoaiMyNeural" if vietnamese else "en-US-AvaMultilingualNeural"


def voice_sample(voice: str, rate: str) -> bytes:
    """A short sentence in a voice, as a WAV file; spoken once, then taken from the cache.

    Raises:
        RuntimeError: The voice service cannot be reached or does not know the voice.
    """
    language = "vi" if voice.startswith("vi-") else "en"
    with tempfile.TemporaryDirectory(prefix="outreel-voice-") as folder:
        cache = VoiceCache(StudioSettings().resolved_cache_dir())
        track, _, _ = synthesize([_SAMPLES[language]], voice, rate, Path(folder), cache)
        return track.read_bytes()


_SAMPLES = {
    "vi": "Xin chào! Đây là giọng đọc cho video của bạn.",
    "en": "Hello! This is how your video will sound.",
}

_PRICE = {
    **dict.fromkeys(("vietnamese", "tiếng việt", "vi"), "Giá {}."),
    **dict.fromkeys(("english", "en"), "Price: {}."),
}
"""How the starter script says a price, by the brief's language."""


def starter_script(product: Product) -> Script:
    """A plain script made only of the brief's own words, to edit by hand."""
    texts = [(product.description, product.name), *((text, "") for text in product.features[:5])]
    # A price alone is spoken before the picture was seen; "Price: $20." gives it time.
    spoken = _PRICE.get(product.language.strip().lower(), "{}").format(product.price)
    closing = ". ".join(
        part.rstrip(". ") for part in (product.offer, spoken if product.price else "") if part
    )
    if closing:
        texts.append((f"{closing}.", product.price or product.offer))
    count = max(len(product.images), 1)
    return Script(
        title=product.name,
        scenes=[
            Scene(text=text, headline=headline, image=i % count)
            for i, (text, headline) in enumerate(texts)
        ],
        caption=product.name,
        voice=voice_for(product.language),
    )


def write_script(project: Project, *, with_ai: bool, reference: str | None = None) -> None:
    """Writes ``script.json``, with the model or from the brief's own words.

    Raises:
        LLMError, ValueError: The model failed, or the project has no photos.
    """
    product = project.product()
    if not product.images:
        raise ValueError("Add at least one photo first.")
    if with_ai:
        check_media(project.images(product))
        script = generate_script(product, reference=reference)
        script = script.model_copy(update={"voice": voice_for(product.language)})
    else:
        script = starter_script(product)
    script.save(project.folder / SCRIPT)


def _ready(project: Project) -> tuple[Product, Script, list[Path], Logo | None]:
    """Loads and checks everything a render or preview needs.

    Raises:
        ValueError: Something is missing or cannot be used.
    """
    product, script = project.product(), project.script()
    if script is None:
        raise ValueError("Write a script first.")
    images = project.images(product)
    script.check_images(len(images))
    logo = project.logo(product)
    if logo is not None:
        check_logo(logo.path)
    return product, script, images, logo


def make_preview(project: Project) -> None:
    """Writes ``preview.jpg``: every scene in one picture."""
    product, script, images, logo = _ready(project)
    aspect = pick_aspect(None, project.options().platform)
    out = project.folder / PREVIEW
    preview(script, images, out, aspect=aspect, logo=logo, label=product.ai_label)


def make_video(project: Project) -> list[str]:
    """Renders ``video.mp4`` with its subtitles, cover and caption file.

    Returns:
        Warnings about the finished video.
    """
    product, script, images, logo = _ready(project)
    options = project.options()
    out = project.folder / VIDEO
    render(
        script,
        images,
        out,
        music=project.folder / options.music if options.music else None,
        aspect=pick_aspect(None, options.platform),
        logo=logo,
        label=product.ai_label,
    )
    write_post(script, out, product.ai_label)
    info = ffmpeg.video_info(out)
    warning = length_warning(info.seconds, options.platform) if info is not None else None
    return [warning] if warning else []


def bundle(project: Project) -> bytes:
    """The finished video with its cover, subtitles and caption as one ZIP file.

    Raises:
        ValueError: There is no finished video.
    """
    files = outputs(project)
    if not files["video"]:
        raise ValueError("Make the video first.")
    data = BytesIO()
    with zipfile.ZipFile(data, "w") as archive:  # stored: media does not get smaller
        for name in filter(None, files.values()):
            title = name.replace(Path(VIDEO).stem, project.folder.name, 1)
            archive.write(project.folder / name, title)
    return data.getvalue()


def outputs(project: Project) -> dict[str, str]:
    """File names of the ``video``, ``subtitles``, ``cover`` and ``caption``; empty if absent."""
    video = project.folder / VIDEO
    files = {
        "video": video,
        "subtitles": srt_path(video),
        "cover": cover_path(video),
        "caption": video.with_suffix(".txt"),
    }
    return {kind: path.name if path.is_file() else "" for kind, path in files.items()}
