"""Command line: `outreel-studio script | render | make`."""

from __future__ import annotations

import argparse
from pathlib import Path

from dotenv import load_dotenv

from .models import Product, Script


def _images(product: Product, brief: Path) -> list[Path]:
    paths = [(brief.parent / p).resolve() for p in product.images]
    missing = [str(p) for p in paths if not p.exists()]
    if missing:
        raise SystemExit("Missing product images:\n  " + "\n  ".join(missing))
    return paths


def _write_post(script: Script, video: Path) -> None:
    tags = " ".join("#" + t.lstrip("#").replace(" ", "") for t in script.hashtags)
    post = video.with_suffix(".txt")
    post.write_text(f"{script.caption}\n\n{tags}\n", encoding="utf-8")
    print(f"Caption: {post}")


def main() -> None:
    load_dotenv()
    p = argparse.ArgumentParser(prog="outreel-studio", description="Product brief + photos -> 9:16 promo video.")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("script", help="Write a script with the LLM set for video_script in config/llm.toml (review/edit it before rendering).")
    s.add_argument("brief", type=Path, help="product.json")
    s.add_argument("-o", "--out", type=Path, help="script.json (default: next to the brief)")

    r = sub.add_parser("render", help="Render a video from a brief and a (reviewed) script.")
    r.add_argument("brief", type=Path)
    r.add_argument("script", type=Path)
    r.add_argument("-o", "--out", type=Path, help="video.mp4 (default: next to the brief)")
    r.add_argument("--music", type=Path, help="background music you have the rights to")
    r.add_argument("--keep-work", action="store_true", help="keep intermediate files")

    m = sub.add_parser("make", help="script + render in one go (no review step).")
    m.add_argument("brief", type=Path)
    m.add_argument("-o", "--out", type=Path)
    m.add_argument("--music", type=Path)

    a = p.parse_args()
    product = Product.load(a.brief)
    images = _images(product, a.brief)
    default_video = a.brief.with_name("video.mp4")

    if a.cmd in ("script", "make"):
        from outreel_llm import NoProviderAvailable

        from .scriptgen import generate_script

        try:
            script = generate_script(product)
        except NoProviderAvailable as e:
            raise SystemExit(str(e)) from e
        script_path = (getattr(a, "out", None) if a.cmd == "script" else None) or a.brief.with_name("script.json")
        script.save(script_path)
        print(f"Script: {script_path}")
        if a.cmd == "script":
            return
    else:
        script = Script.load(a.script)

    from .render import render

    out = a.out or default_video
    render(script, images, out, music=a.music, keep_work=getattr(a, "keep_work", False))
    print(f"Video: {out}")
    _write_post(script, out)


if __name__ == "__main__":
    main()
