"""Bộ lắp ghép giao diện Jiyu: gom CSS xanh ngọc, khung dùng chung, JS và dữ liệu thành HTML hoàn chỉnh."""

from __future__ import annotations

import base64
import hashlib
import html
import json
import mimetypes
from pathlib import Path
from typing import Any

# Đường dẫn thư mục giao_dien
UI_DIR = Path(__file__).resolve().parent

# Cấu hình thanh điều hướng & nút gọi hành động riêng cho từng trang
NAV_CONFIG: dict[str, dict[str, str]] = {
    "trang_chu": {
        "nav": (
            '<a href="#tong-quan" aria-current="true">Tổng quan</a>\n'
            '        <a href="#cach-mua">Hướng dẫn</a>\n'
            '        <a href="#ho-tro">Hỗ trợ</a>\n'
            '        <a href="/tai-khoan-ai.html">Tài khoản AI Pro</a>'
        ),
        "auth_current": "",
        "footer_top": "#tong-quan",
    },
    "tai_khoan_ai": {
        "nav": (
            '<a href="/">Mod AOT 3</a>\n'
            '        <a href="/tai-khoan-ai.html" aria-current="page">Tài khoản AI Pro</a>\n'
            '        <a href="/#ho-tro">Hỗ trợ</a>'
        ),
        "auth_current": "",
        "footer_top": "#noi-dung",
    },
    "dang_nhap": {
        "nav": (
            '<a href="/">Mod AOT 3</a>\n'
            '        <a href="/tai-khoan-ai.html">Tài khoản AI Pro</a>\n'
            '        <a href="/#ho-tro">Hỗ trợ</a>'
        ),
        "auth_current": ' aria-current="page"',
        "footer_top": "#noi-dung",
    },
}


def _split_page_sections(raw_html: str) -> tuple[str, str, str]:
    """Tách tệp HTML trang con thành 3 phần: HEAD, BODY và JS dựa trên thẻ chú thích."""
    _, rest = raw_html.split("<!-- HEAD -->", 1)
    head_part, rest = rest.split("<!-- BODY -->", 1)
    body_part, js_part = rest.split("<!-- JS -->", 1)
    return head_part.strip(), body_part.strip(), js_part.strip()


def _inline_image_uri(base_dir: Path, raw_path: str) -> str:
    """Chuyển đường dẫn ảnh cục bộ (.svg/.webp/.png) sang chuỗi data:URI để HTML chạy độc lập."""
    if not raw_path or raw_path.startswith(("data:", "http://", "https://")):
        return raw_path
    for root in (base_dir, base_dir / "HTML", UI_DIR):
        candidate = (root / raw_path.lstrip("/")).resolve()
        if candidate.is_file():
            mime, _ = mimetypes.guess_type(str(candidate))
            mime = mime or ("image/svg+xml" if candidate.suffix.lower() == ".svg" else "image/webp")
            b64 = base64.b64encode(candidate.read_bytes()).decode("ascii")
            return f"data:{mime};base64,{b64}"
    return raw_path


def load_catalog_products(base_dir: Path) -> list[dict[str, Any]]:
    """Đọc danh sách sản phẩm Tài khoản AI từ products.json và nhúng sẵn ảnh."""
    products_path = base_dir / "products.json"
    if not products_path.is_file():
        return []
    raw_items = json.loads(products_path.read_text(encoding="utf-8"))
    if not isinstance(raw_items, list):
        raise ValueError("products.json must contain a JSON array")
    out: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title", "")).strip()
        price = str(item.get("price", "")).strip()
        if not title or not price:
            continue
        raw_amount = item.get("amount")
        amount = raw_amount if isinstance(raw_amount, int) and raw_amount > 0 else int("".join(ch for ch in price if ch.isdigit()) or 0)
        tags = item.get("tags")
        cat = str(item.get("category", "ai")).strip() or "ai"
        sections = item.get("sections")
        out.append({
            "id": str(item.get("id", "")).strip(),
            "title": title,
            "pricePrefix": str(item.get("pricePrefix", "Từ")).strip(),
            "price": price,
            "amount": amount,
            "image": _inline_image_uri(base_dir, str(item.get("image", "")).strip()),
            "note": str(item.get("note", "")).strip(),
            "orderMessage": str(item.get("orderMessage", "")).strip(),
            "category": cat,
            "sections": [str(s).strip() for s in sections if str(s).strip()] if isinstance(sections, list) else (["new", "hot"] if cat == "mod" else ["ai"]),
            "tags": [str(t).strip() for t in tags if str(t).strip()] if isinstance(tags, list) else ["Chính chủ", "Bảo hành"],
            "story": str(item.get("story", "")).strip(),
            "gameplay": str(item.get("gameplay", "")).strip(),
            "overview": str(item.get("overview", "")).strip(),
            "requirements": str(item.get("requirements", "")).strip(),
            "models": item.get("models") if isinstance(item.get("models"), list) else [],
            "quota": str(item.get("quota", "")).strip(),
            "delivery": str(item.get("delivery", "")).strip(),
            "benefits": item.get("benefits") if isinstance(item.get("benefits"), list) else [],
        })
    return out


def _build_seo_tags(page_key: str, app_base_url: str, product_price: int) -> str:
    """Tạo thẻ canonical, OpenGraph và JSON-LD cho Google hiểu rõ từng trang."""
    origin = app_base_url.rstrip("/") or "https://jiyuu.io.vn"
    og_img = f"{origin}/og-cover.webp"

    if page_key == "trang_chu":
        canonical = f"{origin}/"
        title = "Mod Việt Hóa Attack on Titan 3 (PC) — Jiyu"
        desc = (
            "Bản Mod Việt Hóa Attack on Titan 3 hoàn chỉnh cho PC bởi Jiyu. "
            "Nhận liên kết tải sau khi thanh toán được xác nhận."
        )
        ld_product = {
            "@context": "https://schema.org",
            "@type": "Product",
            "name": "Mod Việt Hóa Attack on Titan 3 (PC)",
            "description": desc,
            "image": og_img,
            "brand": {"@type": "Brand", "name": "Jiyu"},
            "offers": {
                "@type": "Offer",
                "url": canonical,
                "priceCurrency": "VND",
                "price": str(product_price),
                "availability": "https://schema.org/InStock",
            },
        }
        ld_faq = {
            "@context": "https://schema.org",
            "@type": "FAQPage",
            "mainEntity": [
                {
                    "@type": "Question",
                    "name": "Bản Mod Việt Hóa Attack on Titan 3 gồm những gì?",
                    "acceptedAnswer": {
                        "@type": "Answer",
                        "text": "Dịch đầy đủ cốt truyện chính, phụ đề cắt cảnh, menu cài đặt, mô tả kỹ năng, vật phẩm và giao diện chiến đấu.",
                    },
                },
                {
                    "@type": "Question",
                    "name": "Thanh toán xong bao lâu thì nhận được link tải?",
                    "acceptedAnswer": {
                        "@type": "Answer",
                        "text": "Link tải mở sau khi thanh toán được xác nhận. Với MoMo cá nhân hoặc chuyển khoản trực tiếp, Jiyu cần kiểm tra tiền vào tài khoản trước.",
                    },
                },
                {
                    "@type": "Question",
                    "name": "Nếu cài đặt gặp lỗi thì sao?",
                    "acceptedAnswer": {
                        "@type": "Answer",
                        "text": "Bạn chỉ cần nhắn cho Jiyu qua Facebook hoặc Zalo kèm mã đơn hàng để được hỗ trợ kiểm tra từ xa miễn phí.",
                    },
                },
            ],
        }
        json_lds = [ld_product, ld_faq]
    elif page_key == "tai_khoan_ai":
        canonical = f"{origin}/tai-khoan-ai.html"
        title = "Tài khoản AI Pro bản quyền giá tốt — Jiyu"
        desc = "Nâng cấp ChatGPT Business, Cursor, Claude, Gemini chính chủ tại Jiyu."
        json_lds = [{
            "@context": "https://schema.org",
            "@type": "CollectionPage",
            "name": title,
            "url": canonical,
            "description": desc,
        }]
    else:
        canonical = f"{origin}/dang-nhap.html"
        title = "Đăng nhập & Tài khoản Jiyu — Jiyu"
        desc = "Đăng nhập hoặc tạo tài khoản Jiyu để lưu giỏ hàng và xem lại lịch sử đơn hàng."
        json_lds = [{
            "@context": "https://schema.org",
            "@type": "WebPage",
            "name": title,
            "url": canonical,
            "description": desc,
        }]

    tags = [
        f'<link rel="canonical" href="{html.escape(canonical, quote=True)}">',
        '<meta property="og:type" content="website">',
        f'<meta property="og:url" content="{html.escape(canonical, quote=True)}">',
        f'<meta property="og:title" content="{html.escape(title, quote=True)}">',
        f'<meta property="og:description" content="{html.escape(desc, quote=True)}">',
        f'<meta property="og:image" content="{html.escape(og_img, quote=True)}">',
        '<meta name="twitter:card" content="summary_large_image">',
    ]
    for ld in json_lds:
        tags.append(
            '<script type="application/ld+json">'
            + json.dumps(ld, ensure_ascii=False)
            + "</script>"
        )
    return "\n  ".join(tags)


def render_page_bytes(
    base_dir: Path,
    page_key: str,
    app_base_url: str = "https://jiyuu.io.vn",
    product_price: int = 25000,
) -> bytes:
    """Lắp ghép hoàn chỉnh trang web HTML từ các tệp nguồn trong thư mục giao_dien/."""
    ui_dir = (base_dir / "giao_dien") if (base_dir / "giao_dien").is_dir() else UI_DIR
    nav = NAV_CONFIG[page_key]

    # Đọc khung vỏ, CSS tone xanh ngọc, phông chữ, JS dùng chung và phần nội dung riêng từng trang
    shell = (ui_dir / "khung_trang.html").read_text(encoding="utf-8")
    css_fonts = (ui_dir / "phong_chu_va_hoa_tiet.css").read_text(encoding="utf-8")
    css_theme = (ui_dir / "tone_xanh_ngoc.css").read_text(encoding="utf-8")
    common_js = (ui_dir / "dung_chung.js").read_text(encoding="utf-8")
    checkout_html = (ui_dir / "khung_thanh_toan.html").read_text(encoding="utf-8")
    detail_html = (ui_dir / "khung_chi_tiet.html").read_text(encoding="utf-8")
    page_raw = (ui_dir / f"{page_key}.html").read_text(encoding="utf-8")
    head_meta, page_body, page_js = _split_page_sections(page_raw)

    # Nhúng khối thanh toán & chi tiết sản phẩm dùng chung
    page_body = page_body.replace("{{CHECKOUT_VIEW}}", checkout_html).replace("{{DETAIL_VIEW}}", detail_html)

    # Định dạng giá tiền Mod (vd: 25.000đ)
    price_text = f"{product_price:,}".replace(",", ".") + "đ"
    extra_data = ""

    if page_key == "trang_chu":
        gallery = json.loads((ui_dir / "anh_thu_vien.json").read_text(encoding="utf-8"))
        mod_cover = gallery[0]["src"] if gallery else ""
        store_products: list[dict[str, Any]] = [
            {
                "id": "aot3-mod",
                "title": "Mod Việt Hóa Attack on Titan 3 (PC)",
                "pricePrefix": "",
                "price": price_text,
                "amount": product_price,
                "image": mod_cover,
                "note": "Việt hóa 100% cốt truyện, menu, kỹ năng · Bản đóng dấu riêng",
                "orderMessage": f"Chào Jiyu, mình muốn mua Mod Việt Hóa Attack on Titan 3 ({price_text}).",
                "category": "mod",
                "sections": ["new"],
                "tags": ["Việt Hóa", "PC / Steam"],
                "overview": "Bản Mod Việt Hóa Attack on Titan 3 (A.O.T. 3) trên PC do Jiyu trực tiếp biên dịch, căn chỉnh phông chữ tiếng Việt sắc nét không lỗi dấu. Dịch trọn vẹn 100% cốt truyện chính, phụ đề cắt cảnh, hội thoại nhân vật, bảng kỹ năng, trang bị và giao diện chiến đấu.",
                "story": "Trò chơi tái hiện hành trình sinh tồn kịch tính của Eren Yeager, Mikasa Ackerman, Armin Arlert và Đội Trinh Sát bảo vệ nhân loại sau các bức tường Maria, Rose và Sina. Bạn sẽ đi qua các chiến dịch lớn từ ngày thành Shiganshina thất thủ, cuộc phản công giành lại quận Trost cho đến những bí mật chấn động về nguồn gốc Titan.",
                "gameplay": "Lối chơi hành động chặt chém tốc độ cao đặc trưng với Bộ cơ động 3D (ODM Gear): phóng móc kéo bay lượn giữa mái nhà và rừng cây khổng lồ, căn góc lao vào chém gáy hoặc chặt chi Titan để làm suy yếu. Hỗ trợ chế độ cốt truyện (Story Mode), chế độ tự do/nhân vật phụ (Another Mode), nâng cấp kiếm, bình khí và phối hợp kỹ năng đồng đội.",
                "requirements": "Yêu cầu máy tính Windows đã cài sẵn game gốc Attack on Titan 3 (bản Steam hoặc bản Offline tương thích). Sau khi thanh toán, bạn tải ngay tệp .zip đóng dấu bản quyền riêng kèm hướng dẫn chép file chi tiết (hỗ trợ cài đặt từ xa qua Zalo/TeamViewer nếu gặp lỗi).",
                "benefits": [],
            },
            *load_catalog_products(base_dir),
        ]
        page_body = page_body.replace("{{GALLERY_IMG_0}}", mod_cover).replace("{{PRICE_TEXT}}", price_text)
        page_js = (
            page_js.replace("{{GALLERY_JSON}}", json.dumps(gallery, ensure_ascii=False))
            .replace("{{PRODUCT_PRICE}}", str(product_price))
        )
        extra_data = (
            '<script id="products-data" type="application/json">'
            + json.dumps(store_products, ensure_ascii=False).replace("</", "<\\/")
            + "</script>"
        )
    elif page_key == "tai_khoan_ai":
        products = load_catalog_products(base_dir)
        extra_data = (
            '<script id="products-data" type="application/json">'
            + json.dumps(products, ensure_ascii=False).replace("</", "<\\/")
            + "</script>"
        )

    # Ghép tất cả vào khung vỏ và chèn thẻ SEO
    assembled = (
        shell.replace("{{HEAD_META}}", head_meta)
        .replace("<!-- SEO_DYNAMIC_TAGS -->", _build_seo_tags(page_key, app_base_url, product_price))
        .replace("{{STYLES}}", f"{css_fonts}\n\n{css_theme}")
        .replace("{{NAV_LINKS}}", nav["nav"])
        .replace("{{AUTH_CURRENT}}", nav["auth_current"])
        .replace("{{PAGE_BODY}}", page_body)
        .replace("{{FOOTER_TOP}}", nav["footer_top"])
        .replace("{{EXTRA_DATA}}", extra_data)
        .replace("{{COMMON_JS}}", common_js)
        .replace("{{PAGE_JS}}", page_js)
    )
    script = assembled.rsplit("<script>", 1)[1].split("</script>", 1)[0]
    digest = base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode("ascii")
    return assembled.replace("{{SCRIPT_HASH}}", digest, 1).encode("utf-8")
