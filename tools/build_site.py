"""Build a public directory without loading .env or opening the order database."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from server import render_storefront


def build_site(out: Path) -> None:
    content = {
        "index.html": render_storefront(ROOT / "HTML/Jiyu.html", "https://jiyuu.io.vn", 25000),
        "og-cover.webp": (ROOT / "IMAGE/levi.webp").read_bytes(),
        "robots.txt": b"User-agent: *\nAllow: /\nDisallow: /api/\nSitemap: https://jiyuu.io.vn/sitemap.xml\n",
        "sitemap.xml": (
            b'<?xml version="1.0" encoding="UTF-8"?>\n'
            b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            b'<url><loc>https://jiyuu.io.vn/</loc></url></urlset>\n'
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
    build_site(ROOT / "dist")
