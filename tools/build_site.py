"""Build a public directory without loading .env or opening the order database."""

import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from server import render_ai_page, render_login_page, render_storefront


def _inject_revision(page: bytes, revision: str) -> bytes:
    if not revision:
        return page
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("Expected a Git commit SHA")
    # Allow CI to check the exact HTML served after deployment, even with a warm cache.
    marker = f'<meta name="jiyuu-revision" content="{revision}">'.encode("ascii")
    updated = page.replace(b"</head>", marker + b"\n</head>", 1)
    if marker not in updated:
        raise ValueError("Missing </head> in the HTML page")
    return updated


def build_site(out: Path, revision: str = "") -> None:
    home = _inject_revision(
        render_storefront(ROOT / "HTML/Jiyu.html", "https://jiyuu.io.vn", 25000),
        revision,
    )
    ai_page = _inject_revision(
        render_ai_page(ROOT / "HTML/tai-khoan-ai.html", "https://jiyuu.io.vn"),
        revision,
    )
    login_page = _inject_revision(
        render_login_page(ROOT / "HTML/dang-nhap.html", "https://jiyuu.io.vn"),
        revision,
    )
    content = {
        "index.html": home,
        "tai-khoan-ai.html": ai_page,
        "dang-nhap.html": login_page,
        "og-cover.webp": (ROOT / "IMAGE/levi.webp").read_bytes(),
        "robots.txt": b"User-agent: *\nAllow: /\nDisallow: /api/\nSitemap: https://jiyuu.io.vn/sitemap.xml\n",
        "sitemap.xml": (
            b'<?xml version="1.0" encoding="UTF-8"?>\n'
            b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            b'<url><loc>https://jiyuu.io.vn/</loc></url>'
            b'<url><loc>https://jiyuu.io.vn/tai-khoan-ai.html</loc></url>'
            b'<url><loc>https://jiyuu.io.vn/dang-nhap.html</loc></url>'
            b'</urlset>\n'
        ),
    }
    out.mkdir(exist_ok=True)
    if out.is_symlink() or out.resolve() != out.absolute() or any(
        p.name not in content or p.is_symlink() or not p.is_file() for p in out.iterdir()
    ):
        raise RuntimeError("Unexpected files or links in dist. Review the output directory before deploying.")
    for name, data in content.items():
        (out / name).write_bytes(data)


if __name__ == "__main__":
    build_site(ROOT / "dist", os.environ.get("GITHUB_SHA", ""))
