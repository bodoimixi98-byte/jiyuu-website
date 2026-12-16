"""BẢO MẬT & WATERMARK: Kiểm tra dữ liệu, băm mật khẩu, ký vé tải và đóng dấu file .zip."""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import re
import secrets
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

# Biểu thức kiểm tra định dạng hợp lệ cho email, vé tải, tên tài khoản, cookie phiên
EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")
TICKET_RE = re.compile(r"^(\d{1,15})\.([0-9a-f]{64})$")
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
SESSION_RE = re.compile(r"^(\d{1,10})\.(\d{1,12})\.([0-9a-f]{64})$")

# Ký tự tàng hình dùng để nhúng watermark ẩn vào file hướng dẫn trong gói .zip
ZW_ZERO, ZW_ONE, ZW_DELIM = "\u200b", "\u200c", "\u200d"


def hmac_hex(secret_key: str, message: str) -> str:
    """Tạo chữ ký HMAC-SHA256 dạng chuỗi hex."""
    return hmac.new(secret_key.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()


# --- 1. Kiểm tra dữ liệu người dùng nhập ---
def validate_email(email: str) -> str:
    cleaned = email.strip()
    if not cleaned or len(cleaned) > 254 or not EMAIL_RE.match(cleaned):
        raise ValueError("Email không hợp lệ. Vui lòng kiểm tra lại.")
    return cleaned


def validate_username(username: str) -> str:
    cleaned = username.strip()
    if not USERNAME_RE.match(cleaned):
        raise ValueError("Tên tài khoản phải từ 3–32 ký tự (chữ, số, '.', '_', '-').")
    return cleaned


# --- 2. Mật khẩu & phiên đăng nhập (Session cookie) ---
class RequestLimits:
    """Giới hạn ngắn hạn trong một tiến trình, không lưu địa chỉ đăng nhập ra tệp."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts: dict[tuple[str, str], int] = {}
        self._window = -1

    def allow(self, action: str, identity: str, limit: int) -> bool:
        with self._lock:
            window = int(time.monotonic() // 60)
            if window != self._window:
                self._window = window
                self._counts.clear()
            key = (action, identity)
            count = self._counts.get(key, 0)
            if count >= limit or (not count and len(self._counts) >= 20000):
                return False
            self._counts[key] = count + 1
            return True


def hash_password(password: str) -> str:
    """Tài khoản cũ vẫn đăng nhập bằng số vòng ghi trong chuỗi băm."""
    if not isinstance(password, str) or not (15 <= len(password) <= 128):
        raise ValueError("Mật khẩu phải từ 15 đến 128 ký tự.")
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 600_000)
    return f"pbkdf2_sha256$600000${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Đối chiếu mật khẩu người dùng nhập với chuỗi băm lưu trong database."""
    parts = (stored_hash or "").split("$")
    if not password or len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iters = int(parts[1])
        salt, expected = bytes.fromhex(parts[2]), bytes.fromhex(parts[3])
    except ValueError:
        return False
    if iters < 100_000:
        return False
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters)
    return hmac.compare_digest(dk, expected)


def sign_session_token(user_id: int, expires_at: int, app_secret: str) -> str:
    """Ký token phiên đăng nhập cho cookie HttpOnly."""
    return f"{user_id}.{expires_at}.{hmac_hex(app_secret, f'session:{user_id}:{expires_at}')}"


def verify_session_token(token: str, app_secret: str) -> int | None:
    """Xác thực cookie phiên đăng nhập; trả về user_id nếu còn hạn và hợp lệ."""
    m = SESSION_RE.match((token or "").strip())
    if not m or int(m.group(2)) <= int(time.time()):
        return None
    uid, exp = int(m.group(1)), int(m.group(2))
    expected = hmac_hex(app_secret, f"session:{uid}:{exp}")
    return uid if hmac.compare_digest(expected, m.group(3)) else None


# --- 3. Vé tải & đóng dấu bản quyền 3 lớp (Forensic Watermark) ---
def sign_download_ticket(order_code: int, watermark_id: str, app_secret: str) -> str:
    """Tạo vé tải có chữ ký HMAC khớp định dạng <orderCode>.<hmac>."""
    return f"{order_code}.{hmac_hex(app_secret, f'ticket:{order_code}:{watermark_id}')}"


def parse_and_verify_ticket(ticket: str, store: Any, app_secret: str) -> dict[str, Any]:
    """Kiểm tra vé tải có hợp lệ và thuộc đơn hàng đã thanh toán hay không."""
    m = TICKET_RE.match(ticket.strip())
    if not m:
        raise ValueError("Link tải không đúng định dạng.")
    order_code = int(m.group(1))
    order = store.get_order(order_code)
    if not order or order["status"] != "PAID" or not order["watermark_id"]:
        raise ValueError("Đơn hàng chưa được xác nhận thanh toán hoặc không tồn tại.")
    expected = sign_download_ticket(order_code, order["watermark_id"], app_secret)
    if not hmac.compare_digest(expected, ticket.strip()):
        raise ValueError("Mã xác thực link tải không hợp lệ.")
    return order


def make_watermark_id(order_code: int, email: str, created_at: int, watermark_secret: str) -> str:
    """Sinh mã định danh riêng (JY-...) cho từng đơn hàng."""
    return f"JY-{hmac_hex(watermark_secret, f'wm:{order_code}:{email.lower()}:{created_at}')[:12].upper()}"


def encode_zero_width(text: str) -> str:
    """Mã hóa chuỗi thành dãy ký tự zero-width vô hình."""
    bits = "".join(f"{b:08b}" for b in text.encode("utf-8"))
    return f"{ZW_DELIM}{''.join(ZW_ONE if x == '1' else ZW_ZERO for x in bits)}{ZW_DELIM}"


def decode_zero_width(content: str) -> list[str]:
    """Giải mã các chuỗi zero-width ẩn tìm thấy trong văn bản."""
    results: list[str] = []
    pat = re.compile(rf"{re.escape(ZW_DELIM)}([{re.escape(ZW_ZERO)}{re.escape(ZW_ONE)}]+){re.escape(ZW_DELIM)}")
    for m in pat.finditer(content):
        zw = m.group(1)
        if len(zw) % 8:
            continue
        bits = zw.replace(ZW_ZERO, "0").replace(ZW_ONE, "1")
        try:
            results.append(bytes(int(bits[i : i + 8], 2) for i in range(0, len(bits), 8)).decode("utf-8"))
        except UnicodeDecodeError:
            continue
    return results


def build_watermarked_zip(
    source_path: Path, order_code: int, watermark_id: str, product_name: str, watermark_secret: str
) -> bytes:
    """Đóng gói bản sao .zip gắn 3 lớp dấu vết (comment, .jiyu_license, zero-width txt) mà không đụng file game."""
    if not source_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy file mod gốc tại: {source_path}")
    sig = hmac_hex(watermark_secret, f"zip:{order_code}:{watermark_id}")[:24]
    lic = json.dumps({
        "product": product_name, "watermarkId": watermark_id, "orderRef": order_code,
        "signature": sig, "notice": "Bản quyền cá nhân - không chia sẻ hoặc phát tán lại.",
    }, ensure_ascii=False, indent=2).encode("utf-8")
    guide = (
        f"{product_name}\nMã định danh đơn hàng: {watermark_id}\n"
        "Lưu ý: File mod này được cấp riêng cho đơn hàng cá nhân tại Jiyu.\n"
        "Vui lòng không đăng tải công khai hoặc chia sẻ lại file để tránh bị thu hồi quyền hỗ trợ & cập nhật.\n"
        f"{encode_zero_width(f'{watermark_id}:{sig[:8]}')}\n"
    ).encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(source_path, "r") as src, zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            if info.filename not in (".jiyu_license", "JIYU_BAN_QUYEN.txt"):
                dst.writestr(info, src.read(info.filename))
        dst.writestr(".jiyu_license", lic)
        dst.writestr("JIYU_BAN_QUYEN.txt", guide)
        dst.comment = f"JIYU-WM|{watermark_id}|{sig}".encode("ascii")
    return buf.getvalue()


def extract_watermarks_from_zip(zip_path: Path) -> dict[str, Any]:
    """Đọc ngược dấu vết bản quyền từ một file .zip bị nghi phát tán."""
    findings: dict[str, Any] = {"comment_watermark": None, "license_file": None, "stego_watermarks": []}
    with zipfile.ZipFile(zip_path, "r") as zf:
        comment = zf.comment.decode("utf-8", errors="replace") if zf.comment else ""
        if comment.startswith("JIYU-WM|"):
            findings["comment_watermark"] = comment
        for name in zf.namelist():
            if name == ".jiyu_license":
                raw = zf.read(name).decode("utf-8", errors="replace")
                try:
                    findings["license_file"] = json.loads(raw)
                except json.JSONDecodeError:
                    findings["license_file"] = raw
            elif name.lower().endswith(".txt"):
                for item in decode_zero_width(zf.read(name).decode("utf-8", errors="ignore")):
                    findings["stego_watermarks"].append({"file": name, "payload": item})
    return findings
