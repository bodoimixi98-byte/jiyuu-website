"""VietQR và đối chiếu báo có tại máy. Không có API công khai để nộp sao kê."""

from __future__ import annotations

import binascii
import csv
import io
import re
import sqlite3
import threading
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from may_chu.cau_hinh import Config
from may_chu.du_lieu import OrderStore

try:
    import segno
except ImportError:
    segno = None  # Máy build HTML không cần thư viện QR.


def vietqr_payload(bank_bin: str, account: str, amount: int, memo: str) -> str:
    """VietQR chuyển khoản đến số tài khoản, số tiền VND và nội dung theo đơn."""
    def field(tag: str, value: str) -> str:
        if not value.isascii() or not 1 <= len(value) <= 99:
            raise ValueError("Trường VietQR không hợp lệ.")
        return f"{tag}{len(value):02}{value}"

    beneficiary = field("00", bank_bin) + field("01", account)
    merchant = field("00", "A000000727") + field("01", beneficiary) + field("02", "QRIBFTTA")
    raw = ("000201010212" + field("38", merchant) + "5303704" + field("54", str(amount))
           + "5802VN" + field("62", field("08", memo)) + "6304")
    return raw + f"{binascii.crc_hqx(raw.encode('ascii'), 0xffff):04X}"


def _fields(raw: str) -> dict[str, str]:
    fields = {}
    while raw:
        if len(raw) < 4 or not raw[:4].isdigit():
            raise ValueError("Sai định dạng VietQR.")
        tag, length = raw[:2], int(raw[2:4])
        if tag in fields or length + 4 > len(raw):
            raise ValueError("Trường VietQR không hợp lệ.")
        fields[tag] = raw[4:4+length]
        raw = raw[4+length:]
    return fields


@lru_cache(maxsize=8)
def original_qr(raw: str, bank_bin: str, account: str) -> tuple[str, str]:
    """Mã hóa nguyên văn dữ liệu QR gốc, không thêm tiền hoặc nội dung vào QR tĩnh."""
    crc = f"{binascii.crc_hqx(raw[:-4].encode('ascii'), 0xffff):04X}"
    fields = _fields(raw)
    merchant = _fields(fields.get("38", ""))
    recipient = _fields(merchant.get("01", ""))
    dest = recipient.get("01", "")
    if (not raw.endswith("6304" + crc) or fields.get("01") != "11" or fields.get("53") != "704"
            or fields.get("58") != "VN" or "54" in fields or "08" in _fields(fields.get("62", ""))
            or merchant.get("00") != "A000000727"
            or merchant.get("02") != "QRIBFTTA" or recipient.get("00") != (bank_bin or "971025")
            or not dest or (bank_bin and dest != account)):
        raise ValueError("Mã VietQR không khớp kênh nhận tiền.")
    if not segno:
        raise ValueError("Cần cài requirements.txt để hiển thị QR gốc.")
    image = segno.make_qr(raw, error="m").png_data_uri(scale=8, border=4)
    return image, dest[-4:]


def transfer_details(cfg: Config, order: dict[str, Any]) -> dict[str, Any] | None:
    recipient = cfg.recipient(order["payment_method"])
    if (not recipient or order["status"] != "PENDING"
            or order["recipient_account"] != recipient["account"]):
        return None
    memo = f"JIYU{order['order_code']}"
    details = {**recipient, "memo": memo}
    if cfg.local_qr:
        raw = cfg.local_qr[order["payment_method"]]
        details["qr"], details["qrSuffix"] = original_qr(raw, recipient["bin"], recipient["account"])
        details["staticQr"] = True
    elif recipient["bin"] and segno:
        raw = vietqr_payload(recipient["bin"], recipient["account"], order["amount"], memo)
        details["qr"] = segno.make_qr(raw, error="m").png_data_uri(scale=6, border=4)
    return details


COLUMNS = ("method", "account", "transaction_id", "amount", "currency", "direction",
           "status", "memo", "booked_at")


def apply_credit(cfg: Config, store: OrderStore, row: dict[str, str]) -> tuple[dict[str, Any], bool]:
    """Chỉ dùng bản ghi đã ghi có từ nguồn tin cậy do chủ máy cung cấp."""
    method = row["method"]
    recipient = cfg.recipient(method)
    if not recipient or recipient["account"] != row["account"]:
        raise ValueError("Sai tài khoản nhận.")
    if (row["currency"], row["direction"], row["status"]) != ("VND", "CREDIT", "BOOKED"):
        raise ValueError("Chưa xác nhận ghi có VND.")
    if not re.fullmatch(r"[1-9][0-9]{0,12}", row["amount"]):
        raise ValueError("Số tiền phải là số nguyên dương.")
    transaction = row["transaction_id"].strip().upper()
    if not re.fullmatch(r"[A-Z0-9._/-]{4,100}", transaction):
        raise ValueError("Thiếu mã giao dịch hợp lệ.")
    # Không suy đoán khi có nhiều mã đơn hoặc nội dung bị cắt.
    codes = re.findall(r"(?<![A-Z0-9])JIYU([1-9][0-9]{14})(?![A-Z0-9])", row["memo"].upper())
    if len(codes) != 1 or row["memo"].upper().count("JIYU") != 1:
        raise ValueError("Không có đúng một mã đơn.")
    date = datetime.fromisoformat(row["booked_at"])
    if date.tzinfo is None:
        raise ValueError("Thời gian cần có múi giờ.")
    return store.mark_paid(
        int(codes[0]), cfg, method=method, transfer_id=transaction,
        credited_account=row["account"], received_amount=int(row["amount"]), booked_at=int(date.timestamp()),
    )


def reconcile_file(path: Path, cfg: Config, store: OrderStore,
                   on_paid: Callable[[dict[str, Any]], None]) -> tuple[int, int]:
    """Đọc hết tệp trước khi xử lý. Không ghi nội dung, số tài khoản hoặc email ra log."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 5_000_000:
        raise ValueError("Tệp không hợp lệ hoặc quá lớn.")
    reader = csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig")), strict=True)
    if reader.fieldnames != list(COLUMNS):
        raise ValueError("Sai cột báo có.")
    rows = list(reader)
    paid = rejected = 0
    for line, row in enumerate(rows, 2):
        try:
            if None in row or None in row.values():
                raise ValueError("Sai số cột.")
            order, changed = apply_credit(cfg, store, row)
        except (ValueError, KeyError, OverflowError, OSError):
            rejected += 1
            print(f"[Đối chiếu] Kiểm tra lại dòng {line}.")
            continue
        if changed:
            paid += 1
            on_paid(order)
    return paid, rejected


def watch_credits(cfg: Config, store: OrderStore, on_paid: Callable[[dict[str, Any]], None],
                  stop: threading.Event) -> None:
    """Chờ kích thước và thời gian sửa ổn định qua hai lần đọc. CSDL chống ghi nhận lặp."""
    previous, processed = {}, {}
    while not stop.is_set():
        current = {}
        try:
            for path in cfg.credit_dir.glob("*.csv"):
                stat = path.stat()
                current[path] = stamp = (stat.st_size, stat.st_mtime_ns)
                if stamp != previous.get(path) or stamp == processed.get(path):
                    continue
                try:
                    paid, rejected = reconcile_file(path, cfg, store, on_paid)
                    print(f"[Đối chiếu] {path.name!r} · {paid} đơn mới · {rejected} dòng cần kiểm tra.")
                except (ValueError, csv.Error):
                    print(f"[Đối chiếu] Sai định dạng tệp {path.name!r}.")
                processed[path] = stamp
        except (OSError, sqlite3.Error) as exc:
            print(f"[Đối chiếu] Chưa đọc được dữ liệu ({type(exc).__name__}).")
        previous = current
        stop.wait(5)
