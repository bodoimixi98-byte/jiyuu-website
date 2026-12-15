"""Core utilities for Jiyu payOS checkout, webhook verification, and watermarked mod delivery."""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import smtplib
import sqlite3
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path
from typing import Any

PAYOS_API_BASE = "https://api-merchant.payos.vn/v2/payment-requests"
EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")
TICKET_RE = re.compile(r"^(\d{1,15})\.([0-9a-f]{64})$")
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
SESSION_RE = re.compile(r"^(\d{1,10})\.(\d{1,12})\.([0-9a-f]{64})$")

# Fingerprints only. Never accept keys previously published in the example file.
RETIRED_KEY_DIGESTS = frozenset({
    "b963de9f290f0f610042d28c3b337f1cdef958b6ed9d1ba3702ac4c240ce0441",
    "eb84aea8a842fb6f76fbda610bd2a58387c75cd7d537d4b55aa7d4963efadb0a",
})

# Zero-width characters used for invisible steganography watermark
ZW_ZERO = "\u200b"
ZW_ONE = "\u200c"
ZW_DELIM = "\u200d"


def load_dotenv(env_path: Path) -> None:
    """Load simple KEY=VALUE pairs from a .env file into os.environ if not already set."""
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class Config:
    base_dir: Path
    port: int
    app_base_url: str
    app_secret: str
    watermark_secret: str
    payos_client_id: str
    payos_api_key: str
    payos_checksum_key: str
    payos_mock: bool
    product_name: str
    product_price: int
    mod_file_path: Path
    mod_download_filename: str
    download_ttl_hours: int
    download_max_uses: int
    db_path: Path
    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_pass: str
    smtp_from: str

    @property
    def payos_configured(self) -> bool:
        if self.payos_mock:
            return True
        placeholders = {"", "your_payos_client_id", "your_payos_api_key", "your_payos_checksum_key"}
        return (
            self.payos_client_id not in placeholders
            and self.payos_api_key not in placeholders
            and self.payos_checksum_key not in placeholders
            and all(
                hashlib.sha256(value.encode("utf-8")).hexdigest() not in RETIRED_KEY_DIGESTS
                for value in (self.payos_api_key, self.payos_checksum_key)
            )
        )

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host and self.smtp_user and self.smtp_pass)

    @classmethod
    def from_env(cls, base_dir: Path | None = None) -> "Config":
        root = (base_dir or Path(__file__).resolve().parent).resolve()
        load_dotenv(root / ".env")

        def resolve_rel(raw: str, default: str) -> Path:
            p = Path(raw or default)
            return p if p.is_absolute() else (root / p).resolve()

        port = int(os.environ.get("PORT", "8000"))
        app_base_url = os.environ.get("APP_BASE_URL", f"http://localhost:{port}").rstrip("/")
        app_secret = os.environ.get("APP_SECRET") or "dev-insecure-app-secret-change-me"
        watermark_secret = os.environ.get("WATERMARK_SECRET") or app_secret

        return cls(
            base_dir=root,
            port=port,
            app_base_url=app_base_url,
            app_secret=app_secret,
            watermark_secret=watermark_secret,
            payos_client_id=os.environ.get("PAYOS_CLIENT_ID", "").strip(),
            payos_api_key=os.environ.get("PAYOS_API_KEY", "").strip(),
            payos_checksum_key=os.environ.get("PAYOS_CHECKSUM_KEY", "").strip(),
            payos_mock=os.environ.get("PAYOS_MOCK", "0").strip() in ("1", "true", "TRUE", "yes"),
            product_name=os.environ.get("PRODUCT_NAME", "Attack on Titan 3 Việt hóa (PC)").strip(),
            product_price=int(os.environ.get("PRODUCT_PRICE", "25000")),
            mod_file_path=resolve_rel(os.environ.get("MOD_FILE_PATH", ""), "storage/AOT3-VietHoa-Jiyu.zip"),
            mod_download_filename=os.environ.get("MOD_DOWNLOAD_FILENAME", "AOT3-VietHoa-Jiyu.zip").strip(),
            download_ttl_hours=int(os.environ.get("DOWNLOAD_TTL_HOURS", "24")),
            download_max_uses=int(os.environ.get("DOWNLOAD_MAX_USES", "3")),
            db_path=resolve_rel(os.environ.get("DB_PATH", ""), "data/orders.db"),
            smtp_host=os.environ.get("SMTP_HOST", "").strip(),
            smtp_port=int(os.environ.get("SMTP_PORT", "587")),
            smtp_user=os.environ.get("SMTP_USER", "").strip(),
            smtp_pass=os.environ.get("SMTP_PASS", "").strip(),
            smtp_from=os.environ.get("SMTP_FROM", "Jiyu <no-reply@example.com>").strip(),
        )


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


def hash_password(password: str) -> str:
    if not isinstance(password, str) or len(password) < 6 or len(password) > 128:
        raise ValueError("Mật khẩu phải từ 6 đến 128 ký tự.")
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
    return f"pbkdf2_sha256$200000${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    if not password or not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iters = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected_dk = bytes.fromhex(parts[3])
    except ValueError:
        return False
    if iters < 100_000:
        return False
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters)
    return hmac.compare_digest(dk, expected_dk)


def sign_session_token(user_id: int, expires_at: int, app_secret: str) -> str:
    mac = _hmac_hex(app_secret, f"session:{user_id}:{expires_at}")
    return f"{user_id}.{expires_at}.{mac}"


def verify_session_token(token: str, app_secret: str) -> int | None:
    match = SESSION_RE.match((token or "").strip())
    if not match:
        return None
    user_id = int(match.group(1))
    expires_at = int(match.group(2))
    provided_mac = match.group(3)
    if expires_at <= int(time.time()):
        return None
    expected_mac = _hmac_hex(app_secret, f"session:{user_id}:{expires_at}")
    if not hmac.compare_digest(expected_mac, provided_mac):
        return None
    return user_id


def _hmac_hex(secret_key: str, message: str) -> str:
    return hmac.new(secret_key.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()


def sort_obj_data_by_key(obj: dict[str, Any]) -> dict[str, Any]:
    return {k: obj[k] for k in sorted(obj.keys())}


def convert_obj_to_query_str(obj: dict[str, Any]) -> str:
    ordered = sort_obj_data_by_key(obj)
    parts: list[str] = []
    for key, value in ordered.items():
        if isinstance(value, list):
            normalized = [sort_obj_data_by_key(item) if isinstance(item, dict) else item for item in value]
            val_str = json.dumps(normalized, separators=(",", ":"), ensure_ascii=False)
        elif isinstance(value, dict):
            val_str = json.dumps(sort_obj_data_by_key(value), separators=(",", ":"), ensure_ascii=False)
        elif value is None or value in ("null", "undefined"):
            val_str = ""
        elif isinstance(value, bool):
            val_str = "true" if value else "false"
        else:
            val_str = str(value)
        parts.append(f"{key}={val_str}")
    return "&".join(parts)


def sign_payos_payment_request(
    amount: int,
    cancel_url: str,
    description: str,
    order_code: int,
    return_url: str,
    checksum_key: str,
) -> str:
    """Create payOS v2 payment-requests signature."""
    payload = {
        "amount": amount,
        "cancelUrl": cancel_url,
        "description": description,
        "orderCode": order_code,
        "returnUrl": return_url,
    }
    return _hmac_hex(checksum_key, convert_obj_to_query_str(payload))


def verify_payos_webhook(body: dict[str, Any], checksum_key: str) -> dict[str, Any]:
    """Verify payOS webhook payload signature and return the verified data dict."""
    provided_sig = body.get("signature")
    data = body.get("data")
    if not isinstance(provided_sig, str) or not isinstance(data, dict):
        raise ValueError("Thiếu trường data hoặc signature trong webhook payOS.")
    expected_sig = _hmac_hex(checksum_key, convert_obj_to_query_str(data))
    if not hmac.compare_digest(expected_sig.lower(), provided_sig.strip().lower()):
        raise ValueError("Chữ ký webhook payOS không hợp lệ.")
    return data


def sign_download_ticket(order_code: int, watermark_id: str, app_secret: str) -> str:
    """Generate ticket matching frontend regex /^\\d{1,15}\\.[0-9a-f]{64}$/."""
    mac = _hmac_hex(app_secret, f"ticket:{order_code}:{watermark_id}")
    return f"{order_code}.{mac}"


def parse_and_verify_ticket(ticket: str, store: "OrderStore", app_secret: str) -> dict[str, Any]:
    match = TICKET_RE.match(ticket.strip())
    if not match:
        raise ValueError("Link tải không đúng định dạng.")
    order_code = int(match.group(1))
    order = store.get_order(order_code)
    if not order or order["status"] != "PAID" or not order["watermark_id"]:
        raise ValueError("Đơn hàng chưa được xác nhận thanh toán hoặc không tồn tại.")
    expected = sign_download_ticket(order_code, order["watermark_id"], app_secret)
    if not hmac.compare_digest(expected, ticket.strip()):
        raise ValueError("Mã xác thực link tải không hợp lệ.")
    return order


def make_watermark_id(order_code: int, email: str, created_at: int, watermark_secret: str) -> str:
    digest = _hmac_hex(watermark_secret, f"wm:{order_code}:{email.lower()}:{created_at}")
    return f"JY-{digest[:12].upper()}"


def encode_zero_width(text: str) -> str:
    bits = "".join(f"{byte:08b}" for byte in text.encode("utf-8"))
    encoded = "".join(ZW_ONE if b == "1" else ZW_ZERO for b in bits)
    return f"{ZW_DELIM}{encoded}{ZW_DELIM}"


def decode_zero_width(content: str) -> list[str]:
    results: list[str] = []
    pattern = re.compile(rf"{re.escape(ZW_DELIM)}([{re.escape(ZW_ZERO)}{re.escape(ZW_ONE)}]+){re.escape(ZW_DELIM)}")
    for match in pattern.finditer(content):
        zw_bits = match.group(1)
        if len(zw_bits) % 8 != 0:
            continue
        bit_str = zw_bits.replace(ZW_ZERO, "0").replace(ZW_ONE, "1")
        raw = bytes(int(bit_str[i : i + 8], 2) for i in range(0, len(bit_str), 8))
        try:
            results.append(raw.decode("utf-8"))
        except UnicodeDecodeError:
            continue
    return results


def build_watermarked_zip(
    source_path: Path,
    order_code: int,
    watermark_id: str,
    product_name: str,
    watermark_secret: str,
) -> bytes:
    """Create a per-order watermarked copy of a ZIP mod package without altering game binaries."""
    if not source_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy file mod gốc tại: {source_path}")

    sig = _hmac_hex(watermark_secret, f"zip:{order_code}:{watermark_id}")[:24]
    zw_tag = encode_zero_width(f"{watermark_id}:{sig[:8]}")
    license_payload = json.dumps(
        {
            "product": product_name,
            "watermarkId": watermark_id,
            "orderRef": order_code,
            "signature": sig,
            "notice": "Bản quyền cá nhân - không chia sẻ hoặc phát tán lại.",
        },
        ensure_ascii=False,
        indent=2,
    ).encode("utf-8")

    guide_text = (
        f"{product_name}\n"
        f"Mã định danh đơn hàng: {watermark_id}\n"
        "Lưu ý: File mod này được cấp riêng cho đơn hàng cá nhân thông qua payOS.\n"
        "Vui lòng không đăng tải công khai hoặc chia sẻ lại file để tránh bị thu hồi quyền hỗ trợ & cập nhật.\n"
        f"{zw_tag}\n"
    ).encode("utf-8")

    out_buf = io.BytesIO()
    with zipfile.ZipFile(source_path, "r") as src_zip, zipfile.ZipFile(
        out_buf, "w", compression=zipfile.ZIP_DEFLATED
    ) as dst_zip:
        for info in src_zip.infolist():
            if info.filename in (".jiyu_license", "JIYU_BAN_QUYEN.txt"):
                continue
            data = src_zip.read(info.filename)
            dst_zip.writestr(info, data)
        dst_zip.writestr(".jiyu_license", license_payload)
        dst_zip.writestr("JIYU_BAN_QUYEN.txt", guide_text)
        dst_zip.comment = f"JIYU-WM|{watermark_id}|{sig}".encode("ascii")

    return out_buf.getvalue()


def extract_watermarks_from_zip(zip_path: Path) -> dict[str, Any]:
    """Inspect a leaked ZIP file for embedded Jiyu watermarks."""
    findings: dict[str, Any] = {
        "comment_watermark": None,
        "license_file": None,
        "stego_watermarks": [],
    }
    with zipfile.ZipFile(zip_path, "r") as zf:
        if zf.comment:
            comment_str = zf.comment.decode("utf-8", errors="replace")
            if comment_str.startswith("JIYU-WM|"):
                findings["comment_watermark"] = comment_str
        for name in zf.namelist():
            if name == ".jiyu_license":
                raw_lic = zf.read(name).decode("utf-8", errors="replace")
                try:
                    findings["license_file"] = json.loads(raw_lic)
                except json.JSONDecodeError:
                    findings["license_file"] = raw_lic
            if name.lower().endswith(".txt"):
                text = zf.read(name).decode("utf-8", errors="ignore")
                for item in decode_zero_width(text):
                    findings["stego_watermarks"].append({"file": name, "payload": item})
    return findings


class OrderStore:
    """Thread-safe SQLite store for payOS orders and download audit logs."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextlib.contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS orders (
                    order_code INTEGER PRIMARY KEY,
                    user_id INTEGER,
                    email TEXT NOT NULL,
                    amount INTEGER NOT NULL,
                    product_id TEXT NOT NULL DEFAULT 'aot3-mod',
                    product_name TEXT NOT NULL DEFAULT '',
                    items_json TEXT NOT NULL DEFAULT '[]',
                    from_cart INTEGER NOT NULL DEFAULT 0,
                    contact_info TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    payment_link_id TEXT,
                    checkout_url TEXT,
                    ticket_token TEXT,
                    watermark_id TEXT,
                    download_count INTEGER NOT NULL DEFAULT 0,
                    browser_lock_hash TEXT,
                    created_at INTEGER NOT NULL,
                    paid_at INTEGER,
                    expires_at INTEGER,
                    email_sent INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_orders_watermark ON orders(watermark_id);
                CREATE TABLE IF NOT EXISTS download_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    order_code INTEGER NOT NULL,
                    ip TEXT,
                    user_agent TEXT,
                    downloaded_at INTEGER NOT NULL,
                    FOREIGN KEY(order_code) REFERENCES orders(order_code)
                );
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    password_hash TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS cart_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    product_id TEXT NOT NULL,
                    quantity INTEGER NOT NULL DEFAULT 1,
                    updated_at INTEGER NOT NULL,
                    UNIQUE(user_id, product_id),
                    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                );
                """
            )
            existing_cols = {
                row["name"] for row in conn.execute("PRAGMA table_info(orders)").fetchall()
            }
            for col_name, col_def in (
                ("user_id", "INTEGER"),
                ("product_id", "TEXT NOT NULL DEFAULT 'aot3-mod'"),
                ("product_name", "TEXT NOT NULL DEFAULT ''"),
                ("items_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("from_cart", "INTEGER NOT NULL DEFAULT 0"),
                ("contact_info", "TEXT NOT NULL DEFAULT ''"),
            ):
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE orders ADD COLUMN {col_name} {col_def}")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id, created_at DESC)")

    def allocate_order_code(self) -> int:
        with self._connect() as conn:
            for _ in range(10):
                candidate = 100_000_000_000_000 + secrets.randbelow(900_000_000_000_000)
                row = conn.execute("SELECT 1 FROM orders WHERE order_code = ?", (candidate,)).fetchone()
                if not row:
                    return candidate
        raise RuntimeError("Không thể tạo mã đơn hàng duy nhất.")

    def create_order(
        self,
        order_code: int,
        email: str,
        amount: int,
        product_id: str = "aot3-mod",
        product_name: str = "",
        contact_info: str = "",
        user_id: int | None = None,
        items_json: str = "[]",
        from_cart: bool = False,
    ) -> None:
        now = int(time.time())
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO orders (
                    order_code, user_id, email, amount, product_id, product_name,
                    items_json, from_cart, contact_info, status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?)
                """,
                (
                    order_code,
                    user_id,
                    email,
                    amount,
                    product_id,
                    product_name,
                    items_json,
                    1 if from_cart else 0,
                    contact_info,
                    now,
                ),
            )

    def attach_payment_link(self, order_code: int, payment_link_id: str, checkout_url: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE orders SET payment_link_id = ?, checkout_url = ? WHERE order_code = ?",
                (payment_link_id, checkout_url, order_code),
            )

    def get_order(self, order_code: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM orders WHERE order_code = ?", (order_code,)).fetchone()
            return dict(row) if row else None

    def create_user(self, username: str, email: str, password_hash: str) -> dict[str, Any]:
        now = int(time.time())
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT username, email FROM users WHERE username = ? COLLATE NOCASE OR email = ? COLLATE NOCASE",
                (username, email),
            ).fetchone()
            if existing:
                if str(existing["email"]).lower() == email.lower():
                    raise ValueError("Email này đã được đăng ký.")
                raise ValueError("Tên tài khoản này đã được sử dụng.")
            cur = conn.execute(
                "INSERT INTO users (username, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                (username, email, password_hash, now),
            )
            user_id = int(cur.lastrowid)
        return {"id": user_id, "username": username, "email": email, "created_at": now}

    def find_user_by_identifier(self, identifier: str) -> dict[str, Any] | None:
        cleaned = identifier.strip()
        if not cleaned:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE username = ? COLLATE NOCASE OR email = ? COLLATE NOCASE",
                (cleaned, cleaned),
            ).fetchone()
            return dict(row) if row else None

    def get_user_by_id(self, user_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, username, email, created_at FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            return dict(row) if row else None

    def get_cart(self, user_id: int) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT product_id, quantity, updated_at FROM cart_items WHERE user_id = ? ORDER BY id ASC",
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def set_cart_item(self, user_id: int, product_id: str, quantity: int) -> None:
        now = int(time.time())
        with self._connect() as conn:
            if quantity <= 0:
                conn.execute(
                    "DELETE FROM cart_items WHERE user_id = ? AND product_id = ?",
                    (user_id, product_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO cart_items (user_id, product_id, quantity, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(user_id, product_id) DO UPDATE SET
                        quantity = excluded.quantity,
                        updated_at = excluded.updated_at
                    """,
                    (user_id, product_id, quantity, now),
                )

    def add_cart_item(self, user_id: int, product_id: str, delta: int = 1, max_qty: int = 20) -> None:
        now = int(time.time())
        with self._connect() as conn:
            row = conn.execute(
                "SELECT quantity FROM cart_items WHERE user_id = ? AND product_id = ?",
                (user_id, product_id),
            ).fetchone()
            current = int(row["quantity"]) if row else 0
            new_qty = max(0, min(max_qty, current + delta))
            if new_qty <= 0:
                conn.execute(
                    "DELETE FROM cart_items WHERE user_id = ? AND product_id = ?",
                    (user_id, product_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO cart_items (user_id, product_id, quantity, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(user_id, product_id) DO UPDATE SET
                        quantity = excluded.quantity,
                        updated_at = excluded.updated_at
                    """,
                    (user_id, product_id, new_qty, now),
                )

    def clear_cart(self, user_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user_id,))

    def get_orders_for_user(self, user_id: int, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM orders WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def find_by_watermark(self, watermark_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM orders WHERE watermark_id = ?", (watermark_id,)).fetchone()
            return dict(row) if row else None

    def get_download_logs(self, order_code: int) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT ip, user_agent, downloaded_at FROM download_logs WHERE order_code = ? ORDER BY id DESC",
                (order_code,),
            ).fetchall()
            return [dict(r) for r in rows]

    def mark_paid(self, order_code: int, cfg: Config) -> tuple[dict[str, Any], bool]:
        """Mark order PAID idempotently. Returns (order_dict, newly_paid)."""
        now = int(time.time())
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM orders WHERE order_code = ?", (order_code,)).fetchone()
            if not row:
                raise KeyError(f"Không tìm thấy đơn hàng {order_code}")
            order = dict(row)
            if order["status"] == "PAID" and order["ticket_token"]:
                return order, False

            wm_id = make_watermark_id(order_code, order["email"], order["created_at"], cfg.watermark_secret)
            ticket = sign_download_ticket(order_code, wm_id, cfg.app_secret)
            expires_at = now + cfg.download_ttl_hours * 3600
            conn.execute(
                """
                UPDATE orders
                SET status = 'PAID', watermark_id = ?, ticket_token = ?, paid_at = ?, expires_at = ?
                WHERE order_code = ?
                """,
                (wm_id, ticket, now, expires_at, order_code),
            )
            if order.get("from_cart") and order.get("user_id"):
                try:
                    purchased = json.loads(order.get("items_json") or "[]")
                    purchased_ids = [str(it.get("productId", "")) for it in purchased if isinstance(it, dict)]
                except (TypeError, ValueError):
                    purchased_ids = []
                if purchased_ids:
                    placeholders = ",".join("?" for _ in purchased_ids)
                    conn.execute(
                        f"DELETE FROM cart_items WHERE user_id = ? AND product_id IN ({placeholders})",
                        (int(order["user_id"]), *purchased_ids),
                    )
                else:
                    conn.execute("DELETE FROM cart_items WHERE user_id = ?", (int(order["user_id"]),))
            updated = conn.execute("SELECT * FROM orders WHERE order_code = ?", (order_code,)).fetchone()
            return dict(updated), True

    def mark_cancelled(self, order_code: int) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE orders SET status = 'CANCELLED' WHERE order_code = ? AND status = 'PENDING'",
                (order_code,),
            )

    def mark_email_sent(self, order_code: int) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE orders SET email_sent = 1 WHERE order_code = ?", (order_code,))

    def authorize_and_consume_download(
        self,
        order_code: int,
        browser_cookie_token: str | None,
        max_uses: int,
        ip: str,
        user_agent: str,
    ) -> tuple[dict[str, Any], str | None]:
        """Validate expiry, browser lock, and usage count atomically. Returns (order, new_cookie_to_set)."""
        now = int(time.time())
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM orders WHERE order_code = ?", (order_code,)).fetchone()
            if not row:
                raise PermissionError("Đơn hàng không tồn tại.")
            order = dict(row)
            if order["status"] != "PAID":
                raise PermissionError("Đơn hàng chưa được thanh toán.")
            if order["expires_at"] and now > int(order["expires_at"]):
                raise PermissionError("Link tải đã hết hạn (quá 24 giờ). Vui lòng liên hệ Jiyu để được hỗ trợ.")
            if int(order["download_count"]) >= max_uses:
                raise PermissionError(f"Đơn hàng đã đạt giới hạn tối đa {max_uses} lượt tải.")

            new_cookie: str | None = None
            existing_hash = order["browser_lock_hash"]
            if not existing_hash:
                new_cookie = secrets.token_hex(24)
                cookie_hash = hashlib.sha256(new_cookie.encode("ascii")).hexdigest()
            else:
                if not browser_cookie_token:
                    raise PermissionError(
                        "Link tải này đã được khóa cho trình duyệt tải lần đầu nhằm chống chia sẻ công khai."
                    )
                provided_hash = hashlib.sha256(browser_cookie_token.encode("ascii")).hexdigest()
                if not hmac.compare_digest(existing_hash, provided_hash):
                    raise PermissionError(
                        "Trình duyệt này không khớp với trình duyệt tải lần đầu của đơn hàng."
                    )
                cookie_hash = existing_hash

            conn.execute(
                "UPDATE orders SET download_count = download_count + 1, browser_lock_hash = ? WHERE order_code = ?",
                (cookie_hash, order_code),
            )
            conn.execute(
                "INSERT INTO download_logs (order_code, ip, user_agent, downloaded_at) VALUES (?, ?, ?, ?)",
                (order_code, ip[:64], user_agent[:255], now),
            )
            updated = conn.execute("SELECT * FROM orders WHERE order_code = ?", (order_code,)).fetchone()
            return dict(updated), new_cookie


class PayOSClient:
    """Thin client for payOS v2 REST API using Python standard library."""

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
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(err_body)
                msg = parsed.get("desc") or parsed.get("message") or err_body
            except Exception:
                msg = err_body or str(exc)
            raise RuntimeError(f"payOS lỗi ({exc.code}): {msg}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Không thể kết nối tới cổng thanh toán payOS: {exc.reason}") from exc

    def create_payment_link(
        self,
        order_code: int,
        email: str,
        base_url: str,
        amount: int | None = None,
        product_name: str | None = None,
        items: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        clean_base = base_url.rstrip("/")
        return_url = f"{clean_base}/?don=xong&orderCode={order_code}"
        cancel_url = f"{clean_base}/?don=huy&orderCode={order_code}"
        order_amount = int(amount) if amount is not None else self.cfg.product_price
        item_name = (product_name or self.cfg.product_name).strip()
        # Keep bank transfer description <= 25 chars for Napas/VietQR compatibility
        short_code = str(order_code)[-6:]
        description = f"JIYU AOT3 {short_code}" if (product_name is None and not items) else f"JIYU {short_code}"

        if self.cfg.payos_mock:
            return {
                "paymentLinkId": f"mock_{order_code}",
                "checkoutUrl": f"{clean_base}/mock-payos?orderCode={order_code}",
            }

        if not self.cfg.payos_configured:
            raise RuntimeError(
                "Máy chủ chưa cấu hình khóa payOS (PAYOS_CLIENT_ID, PAYOS_API_KEY, PAYOS_CHECKSUM_KEY)."
            )

        signature = sign_payos_payment_request(
            amount=order_amount,
            cancel_url=cancel_url,
            description=description,
            order_code=order_code,
            return_url=return_url,
            checksum_key=self.cfg.payos_checksum_key,
        )
        payos_items = items or [
            {
                "name": item_name[:80],
                "quantity": 1,
                "price": order_amount,
            }
        ]
        payload = {
            "orderCode": order_code,
            "amount": order_amount,
            "description": description,
            "buyerEmail": email,
            "items": payos_items,
            "cancelUrl": cancel_url,
            "returnUrl": return_url,
            "expiredAt": int(time.time()) + 15 * 60,
            "signature": signature,
        }
        result = self._request("POST", PAYOS_API_BASE, payload)
        if result.get("code") != "00" or not isinstance(result.get("data"), dict):
            raise RuntimeError(f"payOS từ chối tạo đơn: {result.get('desc') or 'Lỗi không xác định'}")
        return result["data"]

    def get_payment_info(self, order_code: int) -> dict[str, Any]:
        if self.cfg.payos_mock:
            return {"orderCode": order_code, "status": "PENDING", "amountPaid": 0}
        if not self.cfg.payos_configured:
            raise RuntimeError("Chưa cấu hình payOS.")
        result = self._request("GET", f"{PAYOS_API_BASE}/{order_code}")
        if result.get("code") != "00" or not isinstance(result.get("data"), dict):
            raise RuntimeError(f"Không tra cứu được đơn hàng từ payOS: {result.get('desc')}")
        return result["data"]


def send_download_email(cfg: Config, order: dict[str, Any], base_url: str) -> bool:
    """Send download link or order confirmation email if SMTP is configured. Returns True if sent."""
    if not cfg.smtp_configured:
        return False
    product_id = str(order.get("product_id") or "aot3-mod")
    item_name = str(order.get("product_name") or cfg.product_name)
    msg = EmailMessage()
    msg["From"] = cfg.smtp_from
    msg["To"] = order["email"]
    if product_id == "aot3-mod":
        download_page_url = f"{base_url.rstrip('/')}/#nhan={order['ticket_token']}"
        msg["Subject"] = f"[{item_name}] Link tải mod của bạn (Đơn #{order['order_code']})"
        msg.set_content(
            f"Cảm ơn bạn đã ủng hộ Jiyu!\n\n"
            f"Đơn hàng: #{order['order_code']}\n"
            f"Mã định danh cá nhân: {order['watermark_id']}\n"
            f"Link tải mod: {download_page_url}\n\n"
            f"Lưu ý bảo mật:\n"
            f"- Hãy mở link trên đúng trình duyệt bạn muốn dùng để tải.\n"
            f"- Link có hiệu lực trong {cfg.download_ttl_hours} giờ và tối đa {cfg.download_max_uses} lượt tải trên cùng trình duyệt.\n"
            f"- File được gắn mã định danh đơn hàng cá nhân, vui lòng không chia sẻ lại.\n"
        )
    else:
        amount_str = f"{int(order['amount']):,}".replace(",", ".")
        msg["Subject"] = f"[{item_name}] Xác nhận đơn hàng #{order['order_code']}"
        msg.set_content(
            f"Cảm ơn bạn đã đặt mua tại Jiyu!\n\n"
            f"Sản phẩm: {item_name}\n"
            f"Mã đơn hàng: #{order['order_code']}\n"
            f"Số tiền đã thanh toán: {amount_str}₫\n\n"
            f"Jiyu đã ghi nhận thanh toán qua payOS và sẽ gửi thông tin tài khoản/kích hoạt qua email này hoặc Zalo/Facebook của bạn trong thời gian sớm nhất.\n"
            f"Nếu cần nhận gấp, bạn có thể nhắn mã đơn #{order['order_code']} qua Zalo 0777 921 538.\n"
        )
    with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=15) as server:
        server.starttls()
        server.login(cfg.smtp_user, cfg.smtp_pass)
        server.send_message(msg)
    return True
