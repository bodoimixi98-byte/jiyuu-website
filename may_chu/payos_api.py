"""CỔNG PAYOS & EMAIL: Ký chữ ký payOS v2, tạo link QR, xác thực webhook và gửi email."""

from __future__ import annotations

import hmac
import html
import json
import smtplib
import ssl
import sys
import time
import urllib.error
import urllib.request
from email.message import EmailMessage
from typing import Any

from may_chu.bao_mat import hmac_hex
from may_chu.cau_hinh import Config

PAYOS_API_BASE = "https://api-merchant.payos.vn/v2/payment-requests"


def sort_obj_data_by_key(obj: dict[str, Any]) -> dict[str, Any]:
    """Sắp xếp khóa object theo thứ tự bảng chữ cái chuẩn payOS."""
    return {k: obj[k] for k in sorted(obj.keys())}


def convert_obj_to_query_str(obj: dict[str, Any]) -> str:
    """Chuyển object thành chuỗi key=value&... để tạo chữ ký HMAC-SHA256."""
    parts: list[str] = []
    for k, v in sort_obj_data_by_key(obj).items():
        if isinstance(v, list):
            val = json.dumps([sort_obj_data_by_key(i) if isinstance(i, dict) else i for i in v], separators=(",", ":"), ensure_ascii=False)
        elif isinstance(v, dict):
            val = json.dumps(sort_obj_data_by_key(v), separators=(",", ":"), ensure_ascii=False)
        elif v is None or v in ("null", "undefined"):
            val = ""
        elif isinstance(v, bool):
            val = "true" if v else "false"
        else:
            val = str(v)
        parts.append(f"{k}={val}")
    return "&".join(parts)


def sign_payos_payment_request(
    amount: int, cancel_url: str, description: str, order_code: int, return_url: str, checksum_key: str
) -> str:
    """Tạo chữ ký bảo mật khi gửi yêu cầu tạo đơn lên payOS."""
    return hmac_hex(checksum_key, convert_obj_to_query_str({
        "amount": amount, "cancelUrl": cancel_url, "description": description,
        "orderCode": order_code, "returnUrl": return_url,
    }))


def verify_payos_webhook(body: dict[str, Any], checksum_key: str) -> dict[str, Any]:
    """Xác thực chữ ký webhook do máy chủ payOS gọi về sau khi khách chuyển khoản."""
    sig, data = body.get("signature"), body.get("data")
    if not isinstance(sig, str) or not sig.isascii() or not isinstance(data, dict):
        raise ValueError("Thiếu trường data hoặc signature trong webhook payOS.")
    if not hmac.compare_digest(hmac_hex(checksum_key, convert_obj_to_query_str(data)).lower(), sig.strip().lower()):
        raise ValueError("Chữ ký webhook payOS không hợp lệ.")
    return data


class PayOSClient:
    """Giao tiếp REST API v2 với payOS."""

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg

    def _request(self, method: str, url: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        headers = {
            "x-client-id": self.cfg.payos_client_id,
            "x-api-key": self.cfg.payos_api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "JiyuStore/1.0 (payOS-v2)",
        }
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        urlopen = getattr(sys.modules.get("payos_core"), "urllib", urllib).request.urlopen
        try:
            with urlopen(req, timeout=15) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            err = exc.read().decode("utf-8", errors="replace")
            try:
                msg = json.loads(err).get("desc") or json.loads(err).get("message") or err
            except Exception:
                msg = err or str(exc)
            raise RuntimeError(f"payOS lỗi ({exc.code}): {msg}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Không thể kết nối tới cổng thanh toán payOS: {exc.reason}") from exc

    def create_payment_link(
        self, order_code: int, email: str, base_url: str,
        amount: int | None = None, product_name: str | None = None, items: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Tạo link trang thanh toán QR trên payOS (hoặc link giả lập khi PAYOS_MOCK=1)."""
        clean_base = base_url.rstrip("/")
        return_url, cancel_url = f"{clean_base}/?don=xong&orderCode={order_code}", f"{clean_base}/?don=huy&orderCode={order_code}"
        order_amount = int(amount) if amount is not None else self.cfg.product_price
        item_name = (product_name or self.cfg.product_name).strip()
        short_code = str(order_code)[-6:]
        description = f"JIYU AOT3 {short_code}" if (product_name is None and not items) else f"JIYU {short_code}"

        if self.cfg.payos_mock:
            return {"paymentLinkId": f"mock_{order_code}", "checkoutUrl": f"{clean_base}/mock-payos?orderCode={order_code}"}
        if not self.cfg.payos_configured:
            raise RuntimeError("Máy chủ chưa cấu hình khóa payOS (PAYOS_CLIENT_ID, PAYOS_API_KEY, PAYOS_CHECKSUM_KEY).")

        payload = {
            "orderCode": order_code,
            "amount": order_amount,
            "description": description,
            "buyerEmail": email,
            "items": items or [{"name": item_name[:80], "quantity": 1, "price": order_amount}],
            "cancelUrl": cancel_url,
            "returnUrl": return_url,
            "expiredAt": int(time.time()) + 15 * 60,
            "signature": sign_payos_payment_request(order_amount, cancel_url, description, order_code, return_url, self.cfg.payos_checksum_key),
        }
        res = self._request("POST", PAYOS_API_BASE, payload)
        if res.get("code") != "00" or not isinstance(res.get("data"), dict):
            raise RuntimeError(f"payOS từ chối tạo đơn: {res.get('desc') or 'Lỗi không xác định'}")
        return res["data"]

    def get_payment_info(self, order_code: int) -> dict[str, Any]:
        """Tra cứu trực tiếp trạng thái thanh toán của đơn hàng trên payOS."""
        if self.cfg.payos_mock:
            return {"orderCode": order_code, "status": "PENDING", "amountPaid": 0}
        if not self.cfg.payos_configured:
            raise RuntimeError("Chưa cấu hình payOS.")
        res = self._request("GET", f"{PAYOS_API_BASE}/{order_code}")
        if res.get("code") != "00" or not isinstance(res.get("data"), dict):
            raise RuntimeError(f"Không tra cứu được đơn hàng từ payOS: {res.get('desc')}")
        return res["data"]


def _extract_order_items(order: dict[str, Any]) -> list[dict[str, Any]]:
    """Tách danh sách sản phẩm từ items_json để hiển thị rõ trong email."""
    try:
        parsed = json.loads(order.get("items_json") or "[]")
        if isinstance(parsed, list):
            return [it for it in parsed if isinstance(it, dict)]
    except (TypeError, ValueError):
        pass
    return []


def _build_email_html(
    *,
    order_code: Any,
    item_name: str,
    amount_text: str,
    items: list[dict[str, Any]],
    has_mod: bool,
    ticket_url: str,
    watermark_id: str,
    ttl_hours: int,
    max_uses: int,
    extra_note: str,
) -> str:
    """Tạo giao diện email HTML tone xanh ngọc tương thích Gmail/Outlook."""
    safe_name = html.escape(item_name)
    safe_amt = html.escape(amount_text)
    safe_wm = html.escape(watermark_id)
    safe_url = html.escape(ticket_url, quote=True)

    # Dựng các dòng chi tiết sản phẩm trong bảng (nếu có items_json)
    rows_html = ""
    source_items = items or [{"title": item_name, "quantity": 1, "subtotal": amount_text.replace(".", "")}]
    for it in source_items:
        title = html.escape(str(it.get("title") or item_name))
        qty = int(it.get("quantity") or 1)
        sub_raw = str(it.get("subtotal") or "0")
        sub_val = int(sub_raw) if sub_raw.isdigit() else 0
        sub_txt = f"{sub_val:,}".replace(",", ".") + "₫" if sub_val else f"{safe_amt}₫"
        rows_html += (
            f'<tr><td style="padding:8px 0;border-bottom:1px solid #1d3c3e;color:#d6ebe8;font-size:14px;">'
            f'{title} <span style="color:#89aba9;">× {qty}</span></td>'
            f'<td align="right" style="padding:8px 0;border-bottom:1px solid #1d3c3e;color:#f4fbf9;font-weight:700;font-size:14px;white-space:nowrap;">'
            f'{sub_txt}</td></tr>'
        )

    # Khối nút tải Mod Việt Hóa (hoặc ghi chú chờ kích hoạt với Tài khoản AI)
    if has_mod and ticket_url:
        action_block = f"""
        <div style="margin:18px 0 8px;padding:12px 14px;background:#0a1e20;border:1px dashed #46edc555;border-radius:10px;">
          <div style="font-size:12px;color:#9eb7b6;">Mã định danh bản quyền (Watermark)</div>
          <div style="margin-top:4px;font-size:16px;font-weight:700;color:#46edc5;letter-spacing:.5px;">{safe_wm}</div>
        </div>
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin:18px 0 12px;">
          <tr><td align="center">
            <a href="{safe_url}" target="_blank" style="display:inline-block;width:100%;box-sizing:border-box;background:#46edc5;color:#03251e;text-decoration:none;font-weight:700;font-size:15px;padding:14px 20px;border-radius:10px;text-align:center;">
              Tải xuống Mod Việt Hóa (.zip)
            </a>
          </td></tr>
        </table>
        <p style="margin:0 0 8px;font-size:12.5px;line-height:1.55;color:#9eb7b6;">
          Lưu ý: Mở link trên đúng trình duyệt bạn muốn dùng để tải (hạn <strong style="color:#f4fbf9;">{ttl_hours} giờ</strong>, tối đa <strong style="color:#f4fbf9;">{max_uses} lượt</strong>).<br>
          Nếu nút không bấm được, hãy mở trực tiếp: <a href="{safe_url}" style="color:#83ffdc;word-break:break-all;">{safe_url}</a>
        </p>"""
        if extra_note:
            action_block += f'<p style="margin:10px 0 0;font-size:13px;color:#83ffdc;">{html.escape(extra_note.strip())}</p>'
    else:
        action_block = """
        <div style="margin:16px 0 4px;padding:14px;background:#0a1e20;border:1px solid #46edc540;border-radius:10px;font-size:13.5px;line-height:1.6;color:#d6ebe8;">
          Jiyu đã nhận được tiền và sẽ gửi thông tin kích hoạt tới email này trong thời gian sớm nhất.
        </div>"""

    return f"""<!doctype html>
<html lang="vi">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:24px 12px;background:#080f12;font-family:Inter,Arial,sans-serif;color:#f4fbf9;">
  <table role="presentation" align="center" width="100%" cellspacing="0" cellpadding="0" style="max-width:540px;margin:0 auto;background:#102225;border:1px solid #46edc544;border-radius:18px;overflow:hidden;">
    <tr>
      <td style="padding:22px 26px;background:linear-gradient(135deg,#162b2b,#0f1e21);border-bottom:1px solid #244749;">
        <div style="font-size:20px;font-weight:800;letter-spacing:-0.5px;color:#ffffff;">JIYU STORE</div>
        <div style="margin-top:10px;display:inline-block;padding:4px 10px;border-radius:99px;background:#0d3a33;border:1px solid #46edc566;color:#46edc5;font-size:12px;font-weight:700;">
          THANH TOÁN THÀNH CÔNG
        </div>
        <h1 style="margin:12px 0 4px;font-size:20px;line-height:1.35;color:#f4fbf9;">Cảm ơn bạn đã đặt mua tại Jiyu!</h1>
        <p style="margin:0;font-size:14px;color:#9eb7b6;">Mã đơn hàng <strong style="color:#f4fbf9;">#{html.escape(str(order_code))}</strong> · {safe_name}</p>
      </td>
    </tr>
    <tr>
      <td style="padding:22px 26px;">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#071013;border:1px solid #25484a;border-radius:12px;padding:12px 16px;">
          {rows_html}
          <tr>
            <td style="padding:12px 0 4px;color:#f4fbf9;font-weight:700;font-size:15px;">Tổng thanh toán</td>
            <td align="right" style="padding:12px 0 4px;color:#46edc5;font-weight:800;font-size:18px;">{safe_amt}₫</td>
          </tr>
        </table>
        {action_block}
      </td>
    </tr>
    <tr>
      <td style="padding:16px 26px;background:#091518;border-top:1px solid #1c3a3c;font-size:12.5px;color:#9eb7b6;line-height:1.6;">
        Cần hỗ trợ cài đặt hoặc kiểm tra đơn hàng? Nhắn Jiyu qua
        <a href="https://zalo.me/0777921538" style="color:#46edc5;font-weight:700;text-decoration:none;">Zalo 0777 921 538</a> hoặc
        <a href="https://www.facebook.com/anhmio988/directory_contact_info" style="color:#46edc5;font-weight:700;text-decoration:none;">Facebook Jiyu</a>.<br>
        <span style="color:#6d8c8b;">Copyright © Jiyuu. All Rights Reserved.</span>
      </td>
    </tr>
  </table>
</body>
</html>"""


def send_download_email(cfg: Config, order: dict[str, Any], base_url: str) -> bool:
    """Gửi email giao diện xanh ngọc (HTML + bản dự phòng text) qua SMTP sau khi thanh toán."""
    if not cfg.smtp_configured:
        return False

    product_id = str(order.get("product_id") or "aot3-mod")
    item_name = str(order.get("product_name") or cfg.product_name)
    items = _extract_order_items(order)
    has_mod = product_id == "aot3-mod" or any(str(it.get("productId") or "") == "aot3-mod" for it in items)
    ticket = str(order.get("ticket_token") or "").strip()
    watermark_id = str(order.get("watermark_id") or "")
    amt = f"{int(order.get('amount') or 0):,}".replace(",", ".")
    ticket_url = f"{base_url.rstrip('/')}/#nhan={ticket}" if (has_mod and ticket) else ""
    extra_note = (
        "Các sản phẩm Tài khoản AI trong đơn sẽ được Jiyu liên hệ kích hoạt sớm nhất qua email/Zalo 0777 921 538.\n"
        if len(items) > 1 or product_id == "cart" else ""
    )

    # Tạo danh sách chi tiết từng sản phẩm cho bản văn bản dự phòng
    items_block = ""
    if items:
        lines = [
            f"- {it.get('title', 'Sản phẩm')} × {it.get('quantity', 1)}: "
            f"{int(it.get('subtotal') or 0):,}".replace(",", ".") + "₫"
            for it in items
        ]
        items_block = "Chi tiết sản phẩm:\n" + "\n".join(lines) + "\n\n"

    msg = EmailMessage()
    msg["From"], msg["To"] = cfg.smtp_from, order["email"]

    if ticket_url:
        msg["Subject"] = f"[{item_name}] Link tải mod của bạn (Đơn #{order['order_code']})"
        msg.set_content(
            f"Cảm ơn bạn đã ủng hộ Jiyu!\n\n"
            f"Đơn hàng: #{order['order_code']}\nTổng thanh toán: {amt}₫\n\n"
            f"{items_block}"
            f"Mã định danh cá nhân (Watermark): {watermark_id}\n"
            f"Link tải mod: {ticket_url}\n\n"
            f"{extra_note}"
            f"Lưu ý: Mở link trên đúng trình duyệt muốn dùng để tải (hạn {cfg.download_ttl_hours} giờ, tối đa {cfg.download_max_uses} lượt)."
        )
    else:
        msg["Subject"] = f"[{item_name}] Xác nhận đơn hàng #{order['order_code']}"
        msg.set_content(
            f"Cảm ơn bạn đã đặt mua tại Jiyu!\n\n"
            f"Đơn hàng: #{order['order_code']}\nSản phẩm: {item_name}\nTổng thanh toán: {amt}₫\n\n"
            f"{items_block}"
            f"Jiyu đã nhận được tiền và sẽ gửi thông tin kích hoạt sớm nhất. Cần hỗ trợ nhắn Zalo 0777 921 538."
        )

    # Đính kèm phiên bản HTML tone xanh ngọc làm giao diện hiển thị chính
    msg.add_alternative(
        _build_email_html(
            order_code=order["order_code"],
            item_name=item_name,
            amount_text=amt,
            items=items,
            has_mod=has_mod,
            ticket_url=ticket_url,
            watermark_id=watermark_id,
            ttl_hours=cfg.download_ttl_hours,
            max_uses=cfg.download_max_uses,
            extra_note=extra_note,
        ),
        subtype="html",
    )

    # Hỗ trợ cả cổng 465 (SSL) và cổng 587 (STARTTLS)
    context = ssl.create_default_context()
    if int(cfg.smtp_port) == 465:
        with smtplib.SMTP_SSL(cfg.smtp_host, cfg.smtp_port, timeout=15, context=context) as s:
            s.login(cfg.smtp_user, cfg.smtp_pass)
            s.send_message(msg)
    else:
        with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=15) as s:
            s.starttls(context=context)
            s.login(cfg.smtp_user, cfg.smtp_pass)
            s.send_message(msg)
    return True
