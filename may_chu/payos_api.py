"""CỔNG PAYOS & EMAIL: Ký chữ ký payOS v2, tạo link QR, xác thực webhook và gửi email."""

from __future__ import annotations

import hmac
import json
import smtplib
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
    if not isinstance(sig, str) or not isinstance(data, dict):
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


def send_download_email(cfg: Config, order: dict[str, Any], base_url: str) -> bool:
    """Gửi email link tải mod hoặc xác nhận đơn hàng qua SMTP (nếu có cấu hình)."""
    if not cfg.smtp_configured:
        return False
    product_id = str(order.get("product_id") or "aot3-mod")
    item_name = str(order.get("product_name") or cfg.product_name)
    msg = EmailMessage()
    msg["From"], msg["To"] = cfg.smtp_from, order["email"]
    if product_id == "aot3-mod":
        msg["Subject"] = f"[{item_name}] Link tải mod của bạn (Đơn #{order['order_code']})"
        msg.set_content(
            f"Cảm ơn bạn đã ủng hộ Jiyu!\n\nĐơn hàng: #{order['order_code']}\n"
            f"Mã định danh cá nhân: {order['watermark_id']}\n"
            f"Link tải mod: {base_url.rstrip('/')}/#nhan={order['ticket_token']}\n\n"
            f"Lưu ý: Mở link trên đúng trình duyệt muốn dùng để tải (hạn {cfg.download_ttl_hours} giờ, tối đa {cfg.download_max_uses} lượt)."
        )
    else:
        amt = f"{int(order['amount']):,}".replace(",", ".")
        msg["Subject"] = f"[{item_name}] Xác nhận đơn hàng #{order['order_code']}"
        msg.set_content(
            f"Cảm ơn bạn đã đặt mua tại Jiyu!\n\nSản phẩm: {item_name}\n"
            f"Mã đơn hàng: #{order['order_code']}\nSố tiền: {amt}₫\n\n"
            f"Jiyu đã ghi nhận thanh toán payOS và sẽ gửi thông tin sớm nhất. Cần hỗ trợ nhắn Zalo 0777 921 538."
        )
    with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=15) as s:
        s.starttls()
        s.login(cfg.smtp_user, cfg.smtp_pass)
        s.send_message(msg)
    return True
