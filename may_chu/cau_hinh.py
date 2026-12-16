"""CẤU HÌNH HỆ THỐNG: Đọc file .env và kiểm tra khóa payOS."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

# Dấu vân tay SHA-256 của các khóa mẫu từng lộ để từ chối sử dụng nhầm khi chạy thật
RETIRED_KEY_DIGESTS = frozenset({
    "b963de9f290f0f610042d28c3b337f1cdef958b6ed9d1ba3702ac4c240ce0441",
    "eb84aea8a842fb6f76fbda610bd2a58387c75cd7d537d4b55aa7d4963efadb0a",
})
_PLACEHOLDERS = {"", "your_payos_client_id", "your_payos_api_key", "your_payos_checksum_key"}


def load_dotenv(env_path: Path) -> None:
    """Đọc các cặp KHÓA=GIÁ_TRỊ từ tệp .env (dòng sau trong .env ghi đè dòng trước, giữ nguyên biến shell có sẵn)."""
    if not env_path.is_file():
        return
    # Ghi nhớ biến đã có sẵn từ môi trường ngoài trước khi nạp .env
    preset = set(os.environ.keys())
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = (p.strip() for p in line.split("=", 1))
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key and key not in preset:
            os.environ[key] = val


@dataclass(frozen=True)
class Config:
    """Chứa toàn bộ thông số cấu hình khi máy chủ khởi động."""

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
    payment_mode: str = "payos"
    receiver_name: str = ""
    klb_account: str = ""
    tcb_account: str = ""
    momo_phone: str = ""
    local_qr: dict[str, str] = field(default_factory=dict, repr=False)
    momo_env: str = "off"
    momo_partner_code: str = ""
    momo_access_key: str = ""
    momo_secret_key: str = ""

    @property
    def momo_configured(self) -> bool:
        return self.momo_env in ("test", "production") and all(
            value and not value.lower().startswith(("your_", "change-me"))
            for value in (self.momo_partner_code, self.momo_access_key, self.momo_secret_key)
        )

    @property
    def payment_methods(self) -> list[str]:
        if self.payment_mode == "local":
            methods = [key for key in ("klb", "tcb") if self.recipient(key)]
            if self.momo_configured:
                methods.append("momo")
            elif self.momo_env == "off" and self.recipient("momo_wallet"):
                methods.append("momo_wallet")
            return methods
        return ["payos"] if self.payment_mode == "payos" and self.payos_configured else []

    @property
    def credit_dir(self) -> Path:
        return self.db_path.parent / "giao-dich"

    def recipient(self, method: str) -> dict[str, str] | None:
        """Chỉ cung cấp thông tin tài khoản nhận tiền sau khi khách đặt đơn."""
        if self.payment_mode != "local" or not self.receiver_name:
            return None
        channels = {
            "klb": ("KienlongBank", self.klb_account, "970452"),
            "tcb": ("Techcombank", self.tcb_account, "970407"),
            "momo_wallet": ("MoMo", self.momo_phone, ""),
        }
        if method not in channels:
            return None
        provider, account, bank_bin = channels[method]
        if not re.fullmatch(r"[0-9]{4,25}" if bank_bin else r"0[35789][0-9]{8}", account):
            return None
        return {"provider": provider, "account": account, "holder": self.receiver_name, "bin": bank_bin}

    @property
    def payos_configured(self) -> bool:
        """Kiểm tra khóa payOS đã được điền hợp lệ hay chưa."""
        if self.payment_mode != "payos":
            return False
        if self.payos_mock:
            return True
        core_mod = sys.modules.get("payos_core")
        retired = getattr(core_mod, "RETIRED_KEY_DIGESTS", RETIRED_KEY_DIGESTS)
        return (
            self.payos_client_id not in _PLACEHOLDERS
            and self.payos_api_key not in _PLACEHOLDERS
            and self.payos_checksum_key not in _PLACEHOLDERS
            and all(
                hashlib.sha256(v.encode("utf-8")).hexdigest() not in retired
                for v in (self.payos_api_key, self.payos_checksum_key)
            )
        )

    @property
    def smtp_configured(self) -> bool:
        """Kiểm tra đã cấu hình SMTP để gửi email tự động hay chưa."""
        return bool(self.smtp_host and self.smtp_user and self.smtp_pass)

    @classmethod
    def from_env(cls, base_dir: Path | None = None) -> "Config":
        """Nạp cấu hình từ .env và biến môi trường hệ thống."""
        root = (base_dir or Path(__file__).resolve().parent.parent).resolve()
        load_dotenv(root / ".env")
        rel = lambda raw, default: (p if (p := Path(raw or default)).is_absolute() else (root / p).resolve())
        port = int(os.environ.get("PORT", "8000"))
        app_secret = os.environ.get("APP_SECRET") or "dev-insecure-app-secret-change-me"
        qr_digest = os.environ.get("LOCAL_QR_SHA256", "").strip()
        qr_data = {}
        if qr_digest and os.environ.get("PAYMENT_MODE", "").strip().lower() == "local":
            raw = (root / ".local/qr-jiyu.json").read_bytes()
            if hashlib.sha256(raw).hexdigest() != qr_digest:
                raise ValueError("Tệp mã QR đã thay đổi. Hãy kiểm tra lại trước khi nhận tiền.")
            qr_data = json.loads(raw)
            if not isinstance(qr_data, dict) or not qr_data or not all(
                isinstance(item, str) and item for item in qr_data.values()
            ):
                raise ValueError("Thiếu dữ liệu VietQR trong tệp cấu hình.")
        return cls(
            base_dir=root,
            port=port,
            app_base_url=os.environ.get("APP_BASE_URL", f"http://localhost:{port}").rstrip("/"),
            app_secret=app_secret,
            watermark_secret=os.environ.get("WATERMARK_SECRET") or app_secret,
            payos_client_id=os.environ.get("PAYOS_CLIENT_ID", "").strip(),
            payos_api_key=os.environ.get("PAYOS_API_KEY", "").strip(),
            payos_checksum_key=os.environ.get("PAYOS_CHECKSUM_KEY", "").strip(),
            payos_mock=os.environ.get("PAYOS_MOCK", "0").strip().lower() in ("1", "true", "yes"),
            product_name=os.environ.get("PRODUCT_NAME", "Attack on Titan 3 Việt hóa (PC)").strip(),
            product_price=int(os.environ.get("PRODUCT_PRICE", "25000")),
            mod_file_path=rel(os.environ.get("MOD_FILE_PATH", ""), "storage/AOT3-VietHoa-Jiyu.zip"),
            mod_download_filename=os.environ.get("MOD_DOWNLOAD_FILENAME", "AOT3-VietHoa-Jiyu.zip").strip(),
            download_ttl_hours=int(os.environ.get("DOWNLOAD_TTL_HOURS", "24")),
            download_max_uses=int(os.environ.get("DOWNLOAD_MAX_USES", "3")),
            db_path=rel(os.environ.get("DB_PATH", ""), "data/orders.db"),
            smtp_host=os.environ.get("SMTP_HOST", "").strip(),
            smtp_port=int(os.environ.get("SMTP_PORT", "587")),
            smtp_user=os.environ.get("SMTP_USER", "").strip(),
            smtp_pass=os.environ.get("SMTP_PASS", "").strip(),
            smtp_from=os.environ.get("SMTP_FROM", "Jiyu <no-reply@example.com>").strip(),
            payment_mode=os.environ.get("PAYMENT_MODE", "payos").strip().lower(),
            receiver_name=os.environ.get("RECEIVER_NAME", "").strip(),
            klb_account=os.environ.get("KLB_ACCOUNT", "").strip(),
            tcb_account=os.environ.get("TCB_ACCOUNT", "").strip(),
            momo_phone=os.environ.get("MOMO_PHONE", "").strip(),
            local_qr=qr_data,
            momo_env=os.environ.get("MOMO_ENV", "off").strip().lower(),
            momo_partner_code=os.environ.get("MOMO_PARTNER_CODE", "").strip(),
            momo_access_key=os.environ.get("MOMO_ACCESS_KEY", "").strip(),
            momo_secret_key=os.environ.get("MOMO_SECRET_KEY", "").strip(),
        )
