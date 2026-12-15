"""Jiyu storefront + payOS payment & watermarked mod delivery server."""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import ipaddress
import json
import mimetypes
import re
import threading
import time
import urllib.parse
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from payos_core import (
    Config,
    OrderStore,
    PayOSClient,
    build_watermarked_zip,
    hash_password,
    parse_and_verify_ticket,
    send_download_email,
    sign_session_token,
    validate_email,
    validate_username,
    verify_password,
    verify_payos_webhook,
    verify_session_token,
)


def _render_error_html(title: str, message: str) -> bytes:
    safe_title = html.escape(title)
    safe_msg = html.escape(message)
    page = f"""<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{safe_title} — Jiyu</title>
  <style>
    body {{ margin:0; min-height:100dvh; display:grid; place-items:center; background:#080f12; color:#f6faf9; font:16px/1.6 Inter,Arial,sans-serif; padding:24px; }}
    .card {{ max-width:460px; width:100%; background:#111f22; border:1px solid #95e0d736; border-radius:18px; padding:28px; box-shadow:0 24px 60px #0008; }}
    h1 {{ margin:0 0 12px; font-size:1.4rem; color:#46edc5; }}
    p {{ margin:0 0 22px; color:#d3dddd; }}
    a {{ display:inline-block; background:#46edc5; color:#03251e; font-weight:700; text-decoration:none; padding:12px 20px; border-radius:10px; }}
    a:hover {{ background:#83ffdc; }}
  </style>
</head>
<body>
  <main class="card">
    <h1>{safe_title}</h1>
    <p>{safe_msg}</p>
    <a href="/">Quay lại trang chủ Jiyu</a>
  </main>
</body>
</html>"""
    return page.encode("utf-8")


def _render_mock_payos_html(order: dict[str, Any], product_name: str) -> bytes:
    order_code = order["order_code"]
    amount = f"{int(order['amount']):,}".replace(",", ".")
    safe_email = html.escape(order["email"])
    safe_name = html.escape(product_name)
    page = f"""<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Giả lập cổng thanh toán payOS — Đơn #{order_code}</title>
  <style>
    body {{ margin:0; min-height:100dvh; display:grid; place-items:center; background:#080f12; color:#f6faf9; font:16px/1.6 Inter,Arial,sans-serif; padding:24px; }}
    .card {{ max-width:440px; width:100%; background:#111f22; border:1px solid #95e0d736; border-radius:18px; padding:28px; }}
    .badge {{ display:inline-block; font-size:.8rem; font-weight:700; padding:4px 10px; border-radius:99px; background:#0e2e2c; color:#46edc5; margin-bottom:12px; }}
    h1 {{ margin:0 0 8px; font-size:1.35rem; }}
    .meta {{ background:#080f12aa; border:1px solid #ffffff20; border-radius:12px; padding:14px; margin:16px 0 20px; font-size:.94rem; }}
    .meta div {{ display:flex; justify-content:space-between; gap:12px; padding:4px 0; }}
    .actions {{ display:grid; gap:10px; }}
    button, a {{ text-align:center; border:0; cursor:pointer; font:inherit; font-weight:700; padding:13px 18px; border-radius:10px; text-decoration:none; }}
    .ok {{ background:#46edc5; color:#03251e; }}
    .cancel {{ background:#1a2b2f; color:#f6faf9; border:1px solid #ffffff30; }}
  </style>
</head>
<body>
  <main class="card">
    <span class="badge">PAYOS SANDBOX / MOCK LOCAL</span>
    <h1>Xác nhận thanh toán thử nghiệm</h1>
    <p style="color:#acbbbe;margin:0">Chế độ PAYOS_MOCK=1 đang bật để test luồng thanh toán và tải file có watermark.</p>
    <div class="meta">
      <div><span>Sản phẩm</span><strong>{safe_name}</strong></div>
      <div><span>Mã đơn</span><strong>#{order_code}</strong></div>
      <div><span>Email</span><strong>{safe_email}</strong></div>
      <div><span>Số tiền</span><strong style="color:#46edc5">{amount}₫</strong></div>
    </div>
    <div class="actions">
      <form method="post" action="/mock-payos/confirm">
        <input type="hidden" name="orderCode" value="{order_code}">
        <button class="ok" type="submit" style="width:100%">Giả lập đã chuyển khoản thành công</button>
      </form>
      <a class="cancel" href="/?don=huy&orderCode={order_code}">Hủy giao dịch</a>
    </div>
  </main>
</body>
</html>"""
    return page.encode("utf-8")


_IMAGE_MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".gif": "image/gif",
}


def _inline_product_image(root_dir: Path, raw_image: str) -> str:
    """Convert a local IMAGE/ path into an inline data URI so dist/ stays self-contained."""
    value = raw_image.strip()
    if not value or value.startswith(("data:", "https://", "http://")):
        return value
    image_dir = (root_dir / "IMAGE").resolve()
    candidate = (root_dir / value).resolve()
    if not candidate.is_relative_to(image_dir) or not candidate.is_file():
        return value
    mime = _IMAGE_MIME_TYPES.get(candidate.suffix.lower())
    if not mime:
        return value
    encoded = base64.b64encode(candidate.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _parse_vnd_amount(item: dict[str, Any]) -> int:
    raw_amount = item.get("amount")
    if isinstance(raw_amount, int) and raw_amount > 0:
        return raw_amount
    digits = re.sub(r"[^\d]", "", str(item.get("price", "")))
    return int(digits) if digits else 0


def load_catalog_products(root_dir: Path) -> list[dict[str, Any]]:
    """Load product catalog from products.json and inline local images."""
    catalog_path = root_dir / "products.json"
    if not catalog_path.is_file():
        return []
    raw_items = json.loads(catalog_path.read_text(encoding="utf-8"))
    if not isinstance(raw_items, list):
        raise ValueError("products.json must contain a JSON array")
    products: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title", "")).strip()
        price = str(item.get("price", "")).strip()
        if not title or not price:
            continue
        products.append(
            {
                "id": str(item.get("id", "")).strip(),
                "title": title,
                "pricePrefix": str(item.get("pricePrefix", "Từ")).strip(),
                "price": price,
                "amount": _parse_vnd_amount(item),
                "image": _inline_product_image(root_dir, str(item.get("image", ""))),
                "note": str(item.get("note", "")).strip(),
                "orderMessage": str(item.get("orderMessage", "")).strip(),
            }
        )
    return products


def _inject_products_json(rendered_html: str, root_dir: Path) -> str:
    """Inject products.json (with inlined local images) into #products-data if present."""
    products = load_catalog_products(root_dir)
    if not products:
        return rendered_html
    safe_json = json.dumps(products, ensure_ascii=False).replace("</", "<\\/")
    start_tag = '<script id="products-data" type="application/json">'
    end_tag = "</script>"
    start_idx = rendered_html.find(start_tag)
    if start_idx == -1:
        return rendered_html
    content_start = start_idx + len(start_tag)
    end_idx = rendered_html.find(end_tag, content_start)
    if end_idx == -1:
        return rendered_html
    return rendered_html[:content_start] + safe_json + rendered_html[end_idx:]


def render_ai_page(html_path: Path, app_base_url: str) -> bytes:
    """Render the dedicated Tài khoản AI Pro catalog & checkout page."""
    raw_html = html_path.read_text(encoding="utf-8")
    root_dir = html_path.resolve().parent.parent
    base_url = app_base_url.rstrip("/")
    page_url = f"{base_url}/tai-khoan-ai.html"
    og_image_url = f"{base_url}/og-cover.webp"
    seo_block = (
        f'<link rel="canonical" href="{html.escape(page_url)}">\n'
        f'  <meta property="og:url" content="{html.escape(page_url)}">\n'
        f'  <meta property="og:image" content="{html.escape(og_image_url)}">\n'
        f'  <meta name="twitter:image" content="{html.escape(og_image_url)}">'
    )
    rendered = raw_html.replace("<!-- SEO_DYNAMIC_TAGS -->", seo_block, 1)
    return _inject_products_json(rendered, root_dir).encode("utf-8")


def render_storefront(html_path: Path, app_base_url: str, product_price: int) -> bytes:
    raw_html = html_path.read_text(encoding="utf-8")
    root_dir = html_path.resolve().parent.parent
    base_url = app_base_url.rstrip("/")
    page_url = f"{base_url}/"
    og_image_url = f"{base_url}/og-cover.webp"
    ld_product = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": "Mod Việt Hóa Attack on Titan 3 (PC)",
        "description": "Bản Mod Việt Hóa Attack on Titan 3 cho PC (Windows) thực hiện bởi Jiyu.",
        "image": [og_image_url],
        "brand": {"@type": "Brand", "name": "Jiyu"},
        "offers": {
            "@type": "Offer",
            "url": page_url,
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
                "name": "Mod Việt Hóa Attack on Titan 3 dùng cho máy nào?",
                "acceptedAnswer": {
                    "@type": "Answer",
                    "text": "Bản mod tương thích với game Attack on Titan 3 trên PC (Windows). Bạn cần cài sẵn game gốc trước khi chép file mod Việt hóa.",
                },
            },
            {
                "@type": "Question",
                "name": "Thanh toán qua payOS xong bao lâu thì nhận được file?",
                "acceptedAnswer": {
                    "@type": "Answer",
                    "text": "Hệ thống xác nhận giao dịch chuyển khoản VietQR tự động trong vài giây và mở nút tải mod trực tiếp ngay trên trình duyệt của bạn.",
                },
            },
            {
                "@type": "Question",
                "name": "Cần hỗ trợ cài đặt mod Việt hóa thì liên hệ ở đâu?",
                "acceptedAnswer": {
                    "@type": "Answer",
                    "text": "Bạn có thể nhắn trực tiếp cho Jiyu qua Facebook hoặc Zalo 0777 921 538 kèm mã đơn hàng payOS để được hỗ trợ.",
                },
            },
        ],
    }
    seo_block = (
        f'<link rel="canonical" href="{html.escape(page_url)}">\n'
        f'  <meta property="og:url" content="{html.escape(page_url)}">\n'
        f'  <meta property="og:image" content="{html.escape(og_image_url)}">\n'
        f'  <meta name="twitter:image" content="{html.escape(og_image_url)}">\n'
        f'  <script type="application/ld+json">{json.dumps(ld_product, ensure_ascii=False)}</script>\n'
        f'  <script type="application/ld+json">{json.dumps(ld_faq, ensure_ascii=False)}</script>'
    )
    rendered = raw_html.replace("<!-- SEO_DYNAMIC_TAGS -->", seo_block, 1)
    return _inject_products_json(rendered, root_dir).encode("utf-8")


def render_login_page(html_path: Path, app_base_url: str) -> bytes:
    """Render the dedicated Đăng nhập / Đăng ký page."""
    raw_html = html_path.read_text(encoding="utf-8")
    base_url = app_base_url.rstrip("/")
    page_url = f"{base_url}/dang-nhap.html"
    og_image_url = f"{base_url}/og-cover.webp"
    seo_block = (
        f'<link rel="canonical" href="{html.escape(page_url)}">\n'
        f'  <meta property="og:url" content="{html.escape(page_url)}">\n'
        f'  <meta property="og:image" content="{html.escape(og_image_url)}">\n'
        f'  <meta name="twitter:image" content="{html.escape(og_image_url)}">'
    )
    return raw_html.replace("<!-- SEO_DYNAMIC_TAGS -->", seo_block, 1).encode("utf-8")


class JiyuApp:
    """Shared application state for HTTP request handlers."""

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.store = OrderStore(cfg.db_path)
        self.payos = PayOSClient(cfg)
        self.html_path = cfg.base_dir / "HTML" / "Jiyu.html"
        self.ai_html_path = cfg.base_dir / "HTML" / "tai-khoan-ai.html"
        self.login_html_path = cfg.base_dir / "HTML" / "dang-nhap.html"
        self.og_image_path = cfg.base_dir / "IMAGE" / "levi.webp"

    def render_index_html(self) -> bytes:
        return render_storefront(self.html_path, self.cfg.app_base_url, self.cfg.product_price)

    def render_ai_page_html(self) -> bytes:
        return render_ai_page(self.ai_html_path, self.cfg.app_base_url)

    def render_login_page_html(self) -> bytes:
        return render_login_page(self.login_html_path, self.cfg.app_base_url)

    def checkout_cookie(self, order_code: int) -> str:
        return hmac.new(
            self.cfg.app_secret.encode(), f"checkout:{order_code}".encode(), hashlib.sha256
        ).hexdigest()

    def resolve_product(self, product_id: str) -> dict[str, Any] | None:
        pid = (product_id or "").strip()
        if pid == "aot3-mod":
            return {
                "id": "aot3-mod",
                "title": self.cfg.product_name,
                "amount": int(self.cfg.product_price),
                "image": "/og-cover.webp",
                "maxQty": 1,
                "requiresModFile": True,
            }
        matched = next(
            (item for item in load_catalog_products(self.cfg.base_dir) if item.get("id") == pid),
            None,
        )
        if not matched or int(matched.get("amount") or 0) <= 0:
            return None
        return {
            "id": str(matched["id"]),
            "title": str(matched["title"]),
            "amount": int(matched["amount"]),
            "image": str(matched.get("image") or ""),
            "maxQty": 20,
            "requiresModFile": False,
        }

    def get_enriched_cart(self, user_id: int) -> dict[str, Any]:
        raw_items = self.store.get_cart(user_id)
        items: list[dict[str, Any]] = []
        total_qty = 0
        total_amount = 0
        for row in raw_items:
            prod = self.resolve_product(str(row["product_id"]))
            if not prod:
                continue
            qty = max(1, min(int(prod["maxQty"]), int(row["quantity"])))
            subtotal = int(prod["amount"]) * qty
            total_qty += qty
            total_amount += subtotal
            items.append(
                {
                    "productId": prod["id"],
                    "title": prod["title"],
                    "unitAmount": int(prod["amount"]),
                    "quantity": qty,
                    "maxQty": int(prod["maxQty"]),
                    "subtotal": subtotal,
                    "image": prod["image"],
                }
            )
        return {"items": items, "totalQuantity": total_qty, "totalAmount": total_amount}

    def parse_order_items(self, order: dict[str, Any]) -> list[dict[str, Any]]:
        try:
            parsed = json.loads(order.get("items_json") or "[]")
            if isinstance(parsed, list) and parsed:
                return [item for item in parsed if isinstance(item, dict)]
        except (TypeError, ValueError):
            pass
        pid = str(order.get("product_id") or "aot3-mod")
        title = str(order.get("product_name") or self.cfg.product_name)
        amt = int(order.get("amount") or 0)
        return [{"productId": pid, "title": title, "quantity": 1, "unitAmount": amt, "subtotal": amt}]

    def order_has_mod(self, order: dict[str, Any]) -> bool:
        if str(order.get("product_id") or "") == "aot3-mod":
            return True
        return any(str(it.get("productId") or "") == "aot3-mod" for it in self.parse_order_items(order))

    def serialize_order(self, order: dict[str, Any]) -> dict[str, Any]:
        is_paid = order["status"] == "PAID"
        has_mod = self.order_has_mod(order)
        items = self.parse_order_items(order)
        remaining = max(0, self.cfg.download_max_uses - int(order["download_count"])) if has_mod else 0
        return {
            "orderCode": int(order["order_code"]),
            "status": order["status"],
            "productId": str(order.get("product_id") or "aot3-mod"),
            "productName": str(order.get("product_name") or self.cfg.product_name),
            "items": items,
            "amount": int(order["amount"]),
            "createdAt": int(order["created_at"]),
            "paidAt": order.get("paid_at"),
            "expiresAt": order.get("expires_at"),
            "ticket": order["ticket_token"] if (is_paid and has_mod) else None,
            "watermarkId": order["watermark_id"] if (is_paid and has_mod) else None,
            "remainingDownloads": remaining,
            "maxDownloads": self.cfg.download_max_uses if has_mod else 0,
            "emailSent": bool(order["email_sent"]),
            "checkoutUrl": order.get("checkout_url") if order["status"] == "PENDING" else None,
        }

    def send_email_async(self, order: dict[str, Any]) -> None:
        if not self.cfg.smtp_configured or order.get("email_sent"):
            return

        def _worker() -> None:
            try:
                if send_download_email(self.cfg, order, self.cfg.app_base_url):
                    self.store.mark_email_sent(int(order["order_code"]))
            except Exception as exc:
                print(f"[SMTP] Gửi email thất bại cho đơn #{order['order_code']}: {exc}")

        threading.Thread(target=_worker, daemon=True).start()


def make_handler(app: JiyuApp) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "JiyuPayOS/1.0"
        timeout = 30

        def log_message(self, format: str, *args: Any) -> None:
            # Keep order codes and user-provided query strings out of local logs.
            if getattr(self, "path", None):
                print(f"[{self.log_date_time_string()}] {self.command} {self.path.split('?')[0]!r}")

        def _send_bytes(
            self,
            status: int,
            body: bytes,
            content_type: str,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if not extra_headers or "Cache-Control" not in extra_headers:
                self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _send_json(self, status: int, data: dict[str, Any], headers: dict[str, str] | None = None) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, body, "application/json; charset=utf-8", headers)

        def _read_body(self, max_bytes: int = 1024 * 1024) -> bytes:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return b""
            if length > max_bytes:
                raise ValueError("Dữ liệu gửi lên quá lớn.")
            return self.rfile.read(length)

        def _read_json(self) -> dict[str, Any]:
            raw = self._read_body()
            if not raw:
                return {}
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Payload JSON không hợp lệ.")
            return data

        def _client_ip(self) -> str:
            if self.client_address[0] == "127.0.0.1":
                try:
                    return str(ipaddress.ip_address(self.headers.get("CF-Connecting-IP", "")))
                except ValueError:
                    pass
            return self.client_address[0]

        def _get_cookie(self, name: str) -> str | None:
            raw_cookie = self.headers.get("Cookie", "")
            if not raw_cookie:
                return None
            jar = cookies.SimpleCookie()
            jar.load(raw_cookie)
            morsel = jar.get(name)
            return morsel.value if morsel else None

        def _current_user(self) -> dict[str, Any] | None:
            token = self._get_cookie("jiyu_session")
            if not token:
                return None
            user_id = verify_session_token(token, app.cfg.app_secret)
            if user_id is None:
                return None
            return app.store.get_user_by_id(user_id)

        def _session_cookie_header(self, user_id: int, remember: bool) -> dict[str, str]:
            ttl = 30 * 24 * 3600 if remember else 24 * 3600
            expires_at = int(time.time()) + ttl
            token = sign_session_token(user_id, expires_at, app.cfg.app_secret)
            secure = "; Secure" if app.cfg.app_base_url.startswith("https://") else ""
            return {
                "Set-Cookie": (
                    f"jiyu_session={token}; Path=/api/; Max-Age={ttl}; "
                    f"HttpOnly; SameSite=Lax{secure}"
                )
            }

        def _clear_session_cookie_header(self) -> dict[str, str]:
            secure = "; Secure" if app.cfg.app_base_url.startswith("https://") else ""
            return {"Set-Cookie": f"jiyu_session=; Path=/api/; Max-Age=0; HttpOnly; SameSite=Lax{secure}"}

        def do_HEAD(self) -> None:
            self.do_GET()

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path in ("/", "/index.html", "/Jiyu.html"):
                if not app.html_path.is_file():
                    self._send_bytes(404, b"Missing HTML/Jiyu.html", "text/plain; charset=utf-8")
                    return
                self._send_bytes(200, app.render_index_html(), "text/html; charset=utf-8")
                return

            if path in ("/tai-khoan-ai", "/tai-khoan-ai/", "/tai-khoan-ai.html"):
                if not app.ai_html_path.is_file():
                    self._send_bytes(404, b"Missing HTML/tai-khoan-ai.html", "text/plain; charset=utf-8")
                    return
                self._send_bytes(200, app.render_ai_page_html(), "text/html; charset=utf-8")
                return

            if path in ("/dang-nhap", "/dang-nhap/", "/dang-nhap.html"):
                if not app.login_html_path.is_file():
                    self._send_bytes(404, b"Missing HTML/dang-nhap.html", "text/plain; charset=utf-8")
                    return
                self._send_bytes(200, app.render_login_page_html(), "text/html; charset=utf-8")
                return

            if path == "/robots.txt":
                base_url = app.cfg.app_base_url.rstrip("/")
                robots = (
                    "User-agent: *\n"
                    "Allow: /\n"
                    "Disallow: /api/\n"
                    "Disallow: /mock-payos\n\n"
                    f"Sitemap: {base_url}/sitemap.xml\n"
                ).encode("utf-8")
                self._send_bytes(200, robots, "text/plain; charset=utf-8")
                return

            if path == "/sitemap.xml":
                base_url = html.escape(app.cfg.app_base_url.rstrip("/"))
                sitemap = (
                    '<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                    "  <url>\n"
                    f"    <loc>{base_url}/</loc>\n"
                    "    <changefreq>weekly</changefreq>\n"
                    "    <priority>1.0</priority>\n"
                    "  </url>\n"
                    "  <url>\n"
                    f"    <loc>{base_url}/tai-khoan-ai.html</loc>\n"
                    "    <changefreq>weekly</changefreq>\n"
                    "    <priority>0.9</priority>\n"
                    "  </url>\n"
                    "  <url>\n"
                    f"    <loc>{base_url}/dang-nhap.html</loc>\n"
                    "    <changefreq>monthly</changefreq>\n"
                    "    <priority>0.6</priority>\n"
                    "  </url>\n"
                    "</urlset>\n"
                ).encode("utf-8")
                self._send_bytes(200, sitemap, "application/xml; charset=utf-8")
                return

            if path == "/og-cover.webp":
                if not app.og_image_path.is_file():
                    self._send_bytes(404, b"Not found", "text/plain; charset=utf-8")
                    return
                self._send_bytes(
                    200,
                    app.og_image_path.read_bytes(),
                    "image/webp",
                    extra_headers={"Cache-Control": "public, max-age=86400"},
                )
                return

            if path == "/api/auth/me":
                user = self._current_user()
                self._send_json(200, {"authenticated": user is not None, "user": user})
                return

            if path == "/api/account/cart":
                user = self._current_user()
                if not user:
                    self._send_json(401, {"error": "Bạn cần đăng nhập để xem giỏ hàng đã lưu."})
                    return
                cart_data = app.get_enriched_cart(int(user["id"]))
                self._send_json(200, {"ok": True, **cart_data})
                return

            if path == "/api/account/orders":
                user = self._current_user()
                if not user:
                    self._send_json(401, {"error": "Bạn cần đăng nhập để xem lịch sử giao dịch."})
                    return
                orders = app.store.get_orders_for_user(int(user["id"]))
                serialized: list[dict[str, Any]] = []
                refreshed_count = 0
                for order in orders:
                    if order["status"] == "PENDING" and not app.cfg.payos_mock and refreshed_count < 5:
                        refreshed_count += 1
                        try:
                            info = app.payos.get_payment_info(int(order["order_code"]))
                            payos_status = str(info.get("status", "")).upper()
                            amount_paid = int(info.get("amountPaid") or 0)
                            if payos_status == "PAID" and amount_paid >= int(order["amount"]):
                                order, newly_paid = app.store.mark_paid(int(order["order_code"]), app.cfg)
                                if newly_paid:
                                    app.send_email_async(order)
                            elif payos_status in ("CANCELLED", "EXPIRED"):
                                app.store.mark_cancelled(int(order["order_code"]))
                                order = app.store.get_order(int(order["order_code"])) or order
                        except Exception as exc:
                            print(f"[payOS] Lỗi đồng bộ đơn #{order['order_code']}: {exc}")
                    serialized.append(app.serialize_order(order))
                self._send_json(200, {"ok": True, "orders": serialized})
                return

            if path == "/api/health":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "payosConfigured": app.cfg.payos_configured,
                        "payosMock": app.cfg.payos_mock,
                        "modFileReady": app.cfg.mod_file_path.is_file(),
                        "smtpConfigured": app.cfg.smtp_configured,
                        "downloadTtlHours": app.cfg.download_ttl_hours,
                        "downloadMaxUses": app.cfg.download_max_uses,
                    },
                )
                return

            if path == "/api/order-status":
                qs = urllib.parse.parse_qs(parsed.query)
                raw_code = (qs.get("orderCode") or [""])[0].strip()
                if not (raw_code.isascii() and raw_code.isdigit() and len(raw_code) <= 15):
                    self._send_json(400, {"error": "Mã đơn hàng không hợp lệ."})
                    return
                order_code = int(raw_code)
                order = app.store.get_order(order_code)
                current_user = self._current_user()
                owns_order = bool(
                    current_user and order and order.get("user_id") and int(order["user_id"]) == int(current_user["id"])
                )
                if not app.cfg.payos_mock and not owns_order:
                    proof = self._get_cookie(f"jiyu_order_{order_code}") or ""
                    if not hmac.compare_digest(proof.encode(), app.checkout_cookie(order_code).encode()):
                        self._send_json(403, {"error": "Hãy mở lại đơn trên trình duyệt đã đặt mua."})
                        return
                if not order:
                    self._send_json(404, {"error": "Không tìm thấy đơn hàng."})
                    return

                if order["status"] == "PENDING" and not app.cfg.payos_mock:
                    try:
                        info = app.payos.get_payment_info(order_code)
                        payos_status = str(info.get("status", "")).upper()
                        amount_paid = int(info.get("amountPaid") or 0)
                        if payos_status == "PAID" and amount_paid >= int(order["amount"]):
                            order, newly_paid = app.store.mark_paid(order_code, app.cfg)
                            if newly_paid:
                                app.send_email_async(order)
                        elif payos_status in ("CANCELLED", "EXPIRED"):
                            app.store.mark_cancelled(order_code)
                            order = app.store.get_order(order_code) or order
                    except Exception as exc:
                        print(f"[payOS] Lỗi kiểm tra đơn #{order_code}: {exc}")

                self._send_json(200, app.serialize_order(order))
                return

            if path == "/mock-payos" and app.cfg.payos_mock:
                qs = urllib.parse.parse_qs(parsed.query)
                raw_code = (qs.get("orderCode") or [""])[0].strip()
                if not raw_code.isdigit():
                    self._send_bytes(400, _render_error_html("Lỗi đơn hàng", "Mã đơn không hợp lệ."), "text/html; charset=utf-8")
                    return
                order = app.store.get_order(int(raw_code))
                if not order:
                    self._send_bytes(404, _render_error_html("Không tìm thấy đơn", "Đơn hàng không tồn tại."), "text/html; charset=utf-8")
                    return
                product_label = str(order.get("product_name") or app.cfg.product_name)
                self._send_bytes(200, _render_mock_payos_html(order, product_label), "text/html; charset=utf-8")
                return

            self._send_json(404, {"error": "Không tìm thấy đường dẫn."})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path == "/api/auth/register":
                try:
                    body = self._read_json()
                    username = validate_username(str(body.get("username", "")))
                    email = validate_email(str(body.get("email", "")))
                    password_hash = hash_password(str(body.get("password", "")))
                    remember = bool(body.get("remember", True))
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                try:
                    user = app.store.create_user(username, email, password_hash)
                except ValueError as exc:
                    self._send_json(409, {"error": str(exc)})
                    return
                self._send_json(200, {"ok": True, "user": user}, self._session_cookie_header(int(user["id"]), remember))
                return

            if path == "/api/auth/login":
                try:
                    body = self._read_json()
                    identifier = str(body.get("identifier", "")).strip()
                    password = str(body.get("password", ""))
                    remember = bool(body.get("remember", False))
                    if not identifier or not password:
                        raise ValueError("Vui lòng nhập tên tài khoản/email và mật khẩu.")
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                record = app.store.find_user_by_identifier(identifier)
                if not record or not verify_password(password, str(record["password_hash"])):
                    self._send_json(401, {"error": "Tên tài khoản, email hoặc mật khẩu không đúng."})
                    return
                user = {
                    "id": record["id"],
                    "username": record["username"],
                    "email": record["email"],
                    "created_at": record["created_at"],
                }
                self._send_json(200, {"ok": True, "user": user}, self._session_cookie_header(int(user["id"]), remember))
                return

            if path == "/api/auth/logout":
                self._send_json(200, {"ok": True}, self._clear_session_cookie_header())
                return

            if path == "/api/account/cart/update":
                user = self._current_user()
                if not user:
                    self._send_json(401, {"error": "Bạn cần đăng nhập để lưu giỏ hàng."})
                    return
                try:
                    body = self._read_json()
                    action = str(body.get("action") or "add").strip()
                    uid = int(user["id"])
                    if action == "clear":
                        app.store.clear_cart(uid)
                    elif action == "merge":
                        incoming = body.get("items")
                        if not isinstance(incoming, list):
                            raise ValueError("Danh sách sản phẩm giỏ hàng không hợp lệ.")
                        for entry in incoming[:20]:
                            if not isinstance(entry, dict):
                                continue
                            pid = str(entry.get("productId") or "").strip()
                            prod = app.resolve_product(pid)
                            if not prod:
                                continue
                            try:
                                qty = int(entry.get("quantity") or 1)
                            except (TypeError, ValueError):
                                qty = 1
                            if qty > 0:
                                app.store.add_cart_item(uid, pid, delta=qty, max_qty=int(prod["maxQty"]))
                    elif action in ("add", "set", "remove"):
                        pid = str(body.get("productId") or "").strip()
                        prod = app.resolve_product(pid)
                        if not prod:
                            raise ValueError("Sản phẩm không tồn tại.")
                        if action == "remove":
                            app.store.set_cart_item(uid, pid, 0)
                        elif action == "add":
                            try:
                                qty = int(body.get("quantity") or 1)
                            except (TypeError, ValueError):
                                qty = 1
                            if qty <= 0:
                                raise ValueError("Số lượng không hợp lệ.")
                            app.store.add_cart_item(uid, pid, delta=qty, max_qty=int(prod["maxQty"]))
                        else:
                            try:
                                qty = int(body.get("quantity"))
                            except (TypeError, ValueError):
                                raise ValueError("Số lượng không hợp lệ.")
                            app.store.set_cart_item(uid, pid, min(int(prod["maxQty"]), max(0, qty)))
                    else:
                        raise ValueError("Thao tác giỏ hàng không hợp lệ.")
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                cart_data = app.get_enriched_cart(int(user["id"]))
                self._send_json(200, {"ok": True, **cart_data})
                return

            if path in ("/api/checkout", "/api/payos-webhook") and not app.cfg.payos_configured:
                self._send_json(503, {"error": "Thanh toán tự động đang tạm dừng. Vui lòng liên hệ Jiyu."})
                return

            if path == "/api/checkout":
                current_user = self._current_user()
                try:
                    body = self._read_json()
                    email = validate_email(str(body.get("email", "")))
                    raw_items = body.get("items")
                    from_cart = bool(body.get("fromCart"))
                    contact_name = str(body.get("contactName") or "").strip()[:100]
                    phone = str(body.get("phone") or "").strip()[:30]
                    contact_info = " | ".join(part for part in (contact_name, phone) if part)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"error": str(exc)})
                    return

                order_items: list[dict[str, Any]] = []
                if isinstance(raw_items, list) and len(raw_items) > 0:
                    seen_ids: set[str] = set()
                    for entry in raw_items[:20]:
                        if not isinstance(entry, dict):
                            continue
                        pid = str(entry.get("productId") or "").strip()
                        if not pid or pid in seen_ids:
                            continue
                        prod = app.resolve_product(pid)
                        if not prod:
                            self._send_json(400, {"error": "Có sản phẩm không hợp lệ trong giỏ hàng."})
                            return
                        if prod["requiresModFile"] and not app.cfg.mod_file_path.is_file():
                            self._send_json(503, {"error": "File chưa sẵn sàng. Vui lòng liên hệ Jiyu."})
                            return
                        try:
                            qty = int(entry.get("quantity") or 1)
                        except (TypeError, ValueError):
                            qty = 1
                        qty = max(1, min(int(prod["maxQty"]), qty))
                        seen_ids.add(pid)
                        unit_amt = int(prod["amount"])
                        order_items.append(
                            {
                                "productId": prod["id"],
                                "title": prod["title"],
                                "quantity": qty,
                                "unitAmount": unit_amt,
                                "subtotal": unit_amt * qty,
                            }
                        )
                    if not order_items:
                        self._send_json(400, {"error": "Giỏ hàng trống."})
                        return
                    amount = sum(int(it["subtotal"]) for it in order_items)
                    has_mod = any(it["productId"] == "aot3-mod" for it in order_items)
                    product_id = "aot3-mod" if has_mod else order_items[0]["productId"]
                    product_name = (
                        order_items[0]["title"]
                        if len(order_items) == 1
                        else f"{order_items[0]['title']} (+{len(order_items) - 1} sản phẩm)"
                    )
                else:
                    product_id = str(body.get("productId") or "aot3-mod").strip() or "aot3-mod"
                    prod = app.resolve_product(product_id)
                    if not prod:
                        self._send_json(400, {"error": "Sản phẩm không hợp lệ hoặc chưa hỗ trợ thanh toán."})
                        return
                    if prod["requiresModFile"] and not app.cfg.mod_file_path.is_file():
                        self._send_json(503, {"error": "File chưa sẵn sàng. Vui lòng liên hệ Jiyu."})
                        return
                    amount = int(prod["amount"])
                    product_name = str(prod["title"])
                    order_items = [
                        {
                            "productId": product_id,
                            "title": product_name,
                            "quantity": 1,
                            "unitAmount": amount,
                            "subtotal": amount,
                        }
                    ]

                try:
                    order_code = app.store.allocate_order_code()
                    app.store.create_order(
                        order_code,
                        email,
                        amount,
                        product_id=product_id,
                        product_name=product_name,
                        contact_info=contact_info,
                        user_id=int(current_user["id"]) if current_user else None,
                        items_json=json.dumps(order_items, ensure_ascii=False),
                        from_cart=from_cart,
                    )
                    payos_items = [
                        {
                            "name": str(it["title"])[:80],
                            "quantity": int(it["quantity"]),
                            "price": int(it["unitAmount"]),
                        }
                        for it in order_items
                    ]
                    if len(order_items) == 1 and order_items[0]["productId"] == "aot3-mod" and order_items[0]["quantity"] == 1:
                        link_data = app.payos.create_payment_link(order_code, email, app.cfg.app_base_url)
                    else:
                        link_data = app.payos.create_payment_link(
                            order_code,
                            email,
                            app.cfg.app_base_url,
                            amount=amount,
                            product_name=product_name,
                            items=payos_items,
                        )
                    checkout_url = str(link_data.get("checkoutUrl", ""))
                    payment_link_id = str(link_data.get("paymentLinkId", ""))
                    if not checkout_url:
                        raise RuntimeError("payOS không trả về liên kết thanh toán.")
                    app.store.attach_payment_link(order_code, payment_link_id, checkout_url)
                    secure = "; Secure" if app.cfg.app_base_url.startswith("https://") else ""
                    self._send_json(
                        200,
                        {
                            "orderCode": order_code,
                            "checkoutUrl": checkout_url,
                        },
                        {"Set-Cookie": (
                            f"jiyu_order_{order_code}={app.checkout_cookie(order_code)}; "
                            f"Path=/api/order-status; Max-Age={app.cfg.download_ttl_hours * 3600}; "
                            f"HttpOnly; SameSite=Lax{secure}"
                        )},
                    )
                except Exception as exc:
                    print(f"[payOS] Checkout failed: {type(exc).__name__}: {exc}")
                    self._send_json(502, {"error": "Không thể tạo đơn. Vui lòng liên hệ Jiyu."})
                return

            if path == "/api/payos-webhook":
                try:
                    body = self._read_json()
                except Exception:
                    self._send_json(400, {"error": "JSON không hợp lệ."})
                    return

                try:
                    if not app.cfg.payos_mock:
                        data = verify_payos_webhook(body, app.cfg.payos_checksum_key)
                    else:
                        data = body.get("data") if isinstance(body.get("data"), dict) else {}
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return

                raw_code = data.get("orderCode")
                if not (str(raw_code).isascii() and str(raw_code).isdigit() and len(str(raw_code)) <= 15):
                    self._send_json(400, {"error": "Mã đơn hàng không hợp lệ."})
                    return
                order_code = int(raw_code)
                order = app.store.get_order(order_code)

                # payOS sends a test ping with orderCode=123 when registering webhook URL
                if not order and order_code == 123:
                    self._send_json(200, {"success": True, "message": "Webhook verified"})
                    return
                if not order:
                    self._send_json(200, {"success": True, "ignored": "Order not found"})
                    return

                paid_ok = (body.get("success") is True and body.get("code") == "00"
                           and data.get("code") == "00"
                           and data.get("paymentLinkId") == order["payment_link_id"]
                           and bool(order["payment_link_id"]))
                try:
                    paid_amount = int(data.get("amount") or 0)
                except (TypeError, ValueError):
                    self._send_json(400, {"error": "Số tiền không hợp lệ."})
                    return
                if paid_ok and paid_amount >= int(order["amount"]):
                    updated, newly_paid = app.store.mark_paid(order_code, app.cfg)
                    if newly_paid:
                        app.send_email_async(updated)

                self._send_json(200, {"success": True})
                return

            if path == "/api/download":
                try:
                    raw = self._read_body()
                    content_type = self.headers.get("Content-Type", "")
                    if "application/json" in content_type:
                        payload = json.loads(raw.decode("utf-8"))
                        ticket = str(payload.get("ticket", ""))
                    else:
                        form = urllib.parse.parse_qs(raw.decode("utf-8"))
                        ticket = (form.get("ticket") or [""])[0]

                    order = parse_and_verify_ticket(ticket, app.store, app.cfg.app_secret)
                    if not app.cfg.mod_file_path.is_file():
                        raise FileNotFoundError(
                            "File mod chưa được tải lên máy chủ. Vui lòng liên hệ Jiyu qua Zalo 0777 921 538."
                        )

                    order_code = int(order["order_code"])
                    cookie_name = f"jiyu_dl_{order_code}"
                    cookie_val = self._get_cookie(cookie_name)
                    updated_order, new_cookie = app.store.authorize_and_consume_download(
                        order_code=order_code,
                        browser_cookie_token=cookie_val,
                        max_uses=app.cfg.download_max_uses,
                        ip=self._client_ip(),
                        user_agent=self.headers.get("User-Agent", ""),
                    )

                    if app.cfg.mod_file_path.suffix.lower() == ".zip":
                        file_bytes = build_watermarked_zip(
                            source_path=app.cfg.mod_file_path,
                            order_code=order_code,
                            watermark_id=str(updated_order["watermark_id"]),
                            product_name=app.cfg.product_name,
                            watermark_secret=app.cfg.watermark_secret,
                        )
                        mime_type = "application/zip"
                    else:
                        file_bytes = app.cfg.mod_file_path.read_bytes()
                        mime_type = mimetypes.guess_type(app.cfg.mod_download_filename)[0] or "application/octet-stream"

                    headers: dict[str, str] = {
                        "Content-Disposition": f'attachment; filename="{app.cfg.mod_download_filename}"',
                    }
                    if new_cookie:
                        ttl_sec = app.cfg.download_ttl_hours * 3600
                        secure_flag = "; Secure" if app.cfg.app_base_url.startswith("https://") else ""
                        headers["Set-Cookie"] = (
                            f"{cookie_name}={new_cookie}; Path=/; Max-Age={ttl_sec}; HttpOnly; SameSite=Lax{secure_flag}"
                        )
                    self._send_bytes(200, file_bytes, mime_type, extra_headers=headers)
                except PermissionError as exc:
                    self._send_bytes(403, _render_error_html("Không thể tải file", str(exc)), "text/html; charset=utf-8")
                except FileNotFoundError as exc:
                    self._send_bytes(503, _render_error_html("Tạm thời chưa sẵn sàng", str(exc)), "text/html; charset=utf-8")
                except Exception as exc:
                    self._send_bytes(400, _render_error_html("Link tải không hợp lệ", str(exc)), "text/html; charset=utf-8")
                return

            if path == "/mock-payos/confirm" and app.cfg.payos_mock:
                raw = self._read_body()
                form = urllib.parse.parse_qs(raw.decode("utf-8"))
                raw_code = (form.get("orderCode") or [""])[0].strip()
                if not raw_code.isdigit():
                    self._send_bytes(400, _render_error_html("Lỗi", "Mã đơn không hợp lệ."), "text/html; charset=utf-8")
                    return
                order_code = int(raw_code)
                order, newly_paid = app.store.mark_paid(order_code, app.cfg)
                if newly_paid:
                    app.send_email_async(order)
                self.send_response(303)
                self.send_header("Location", f"/?don=xong&orderCode={order_code}")
                self.end_headers()
                return

            self._send_json(404, {"error": "Không tìm thấy đường dẫn."})

    return Handler


def validate_server_config(cfg: Config) -> None:
    if cfg.app_base_url.startswith("https://"):
        if cfg.payos_mock:
            raise ValueError("Không chạy PAYOS_MOCK với URL công khai.")
        for key in (cfg.app_secret, cfg.watermark_secret):
            if len(key) < 24 or key.startswith(("change-me", "dev-insecure")):
                raise ValueError("Hãy đặt APP_SECRET và WATERMARK_SECRET riêng trong .env.")


def run_server(cfg: Config | None = None) -> None:
    resolved_cfg = cfg or Config.from_env()
    validate_server_config(resolved_cfg)
    app = JiyuApp(resolved_cfg)
    httpd = ThreadingHTTPServer(("127.0.0.1", resolved_cfg.port), make_handler(app))
    mode = "MOCK (PAYOS_MOCK=1)" if resolved_cfg.payos_mock else ("payOS LIVE" if resolved_cfg.payos_configured else "CHƯA CẤU HÌNH KEY PAYOS")
    print(f"Jiyu server đang chạy tại {resolved_cfg.app_base_url} (port {resolved_cfg.port}) | Chế độ: {mode}")
    print(f"File mod gốc: {resolved_cfg.mod_file_path} ({'sẵn sàng' if resolved_cfg.mod_file_path.is_file() else 'chưa có file'})")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nĐã dừng server.")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    run_server()
