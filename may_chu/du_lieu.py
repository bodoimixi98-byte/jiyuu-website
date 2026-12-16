"""CƠ SỞ DỮ LIỆU SQLITE: Lưu tài khoản, giỏ hàng, đơn hàng payOS và nhật ký tải file."""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Any

from may_chu.bao_mat import make_watermark_id, sign_download_ticket
from may_chu.cau_hinh import Config


class OrderStore:
    """Quản lý toàn bộ dữ liệu trong tệp SQLite (tự động tạo bảng & nâng cấp cột)."""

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
                    order_code INTEGER PRIMARY KEY, user_id INTEGER, email TEXT NOT NULL,
                    amount INTEGER NOT NULL, product_id TEXT NOT NULL DEFAULT 'aot3-mod',
                    product_name TEXT NOT NULL DEFAULT '', items_json TEXT NOT NULL DEFAULT '[]',
                    from_cart INTEGER NOT NULL DEFAULT 0, contact_info TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'PENDING', payment_link_id TEXT, checkout_url TEXT,
                    ticket_token TEXT, watermark_id TEXT, download_count INTEGER NOT NULL DEFAULT 0,
                    browser_lock_hash TEXT, created_at INTEGER NOT NULL, paid_at INTEGER,
                    expires_at INTEGER, email_sent INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_orders_watermark ON orders(watermark_id);
                CREATE TABLE IF NOT EXISTS download_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, order_code INTEGER NOT NULL,
                    ip TEXT, user_agent TEXT, downloaded_at INTEGER NOT NULL,
                    FOREIGN KEY(order_code) REFERENCES orders(order_code)
                );
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    email TEXT NOT NULL UNIQUE COLLATE NOCASE, password_hash TEXT NOT NULL, created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS cart_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
                    product_id TEXT NOT NULL, quantity INTEGER NOT NULL DEFAULT 1, updated_at INTEGER NOT NULL,
                    UNIQUE(user_id, product_id), FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                );
                """
            )
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(orders)").fetchall()}
            for name, col_def in (
                ("user_id", "INTEGER"), ("product_id", "TEXT NOT NULL DEFAULT 'aot3-mod'"),
                ("product_name", "TEXT NOT NULL DEFAULT ''"), ("items_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("from_cart", "INTEGER NOT NULL DEFAULT 0"), ("contact_info", "TEXT NOT NULL DEFAULT ''"),
                ("payment_method", "TEXT NOT NULL DEFAULT 'payos'"),
                ("transfer_id", "TEXT"), ("recipient_account", "TEXT"),
            ):
                if name not in cols:
                    conn.execute(f"ALTER TABLE orders ADD COLUMN {name} {col_def}")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id, created_at DESC)")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_transfer ON orders(payment_method, transfer_id)")

    # --- 1. Quản lý Tài khoản (users) ---
    def create_user(self, username: str, email: str, password_hash: str) -> dict[str, Any]:
        now = int(time.time())
        with self._connect() as conn:
            dup = conn.execute(
                "SELECT email FROM users WHERE username = ? COLLATE NOCASE OR email = ? COLLATE NOCASE",
                (username, email),
            ).fetchone()
            if dup:
                msg = "Email này đã được đăng ký." if str(dup["email"]).lower() == email.lower() else "Tên tài khoản này đã được sử dụng."
                raise ValueError(msg)
            uid = int(conn.execute(
                "INSERT INTO users (username, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                (username, email, password_hash, now),
            ).lastrowid)
        return {"id": uid, "username": username, "email": email, "created_at": now}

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
            row = conn.execute("SELECT id, username, email, created_at FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    # --- 2. Quản lý Giỏ hàng đã lưu theo tài khoản (cart_items) ---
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
                conn.execute("DELETE FROM cart_items WHERE user_id = ? AND product_id = ?", (user_id, product_id))
            else:
                conn.execute(
                    """
                    INSERT INTO cart_items (user_id, product_id, quantity, updated_at) VALUES (?, ?, ?, ?)
                    ON CONFLICT(user_id, product_id) DO UPDATE SET quantity=excluded.quantity, updated_at=excluded.updated_at
                    """,
                    (user_id, product_id, quantity, now),
                )

    def add_cart_item(self, user_id: int, product_id: str, delta: int = 1, max_qty: int = 20) -> None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT quantity FROM cart_items WHERE user_id = ? AND product_id = ?", (user_id, product_id)
            ).fetchone()
            new_qty = max(0, min(max_qty, (int(row["quantity"]) if row else 0) + delta))
            if new_qty <= 0:
                conn.execute("DELETE FROM cart_items WHERE user_id = ? AND product_id = ?", (user_id, product_id))
            else:
                conn.execute(
                    """
                    INSERT INTO cart_items (user_id, product_id, quantity, updated_at) VALUES (?, ?, ?, ?)
                    ON CONFLICT(user_id, product_id) DO UPDATE SET quantity=excluded.quantity, updated_at=excluded.updated_at
                    """,
                    (user_id, product_id, new_qty, int(time.time())),
                )

    def clear_cart(self, user_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user_id,))

    # --- 3. Quản lý Đơn hàng payOS & Lịch sử giao dịch (orders) ---
    def allocate_order_code(self) -> int:
        with self._connect() as conn:
            for _ in range(10):
                code = 100_000_000_000_000 + secrets.randbelow(900_000_000_000_000)
                if not conn.execute("SELECT 1 FROM orders WHERE order_code = ?", (code,)).fetchone():
                    return code
        raise RuntimeError("Không thể tạo mã đơn hàng duy nhất.")

    def create_order(
        self, order_code: int, email: str, amount: int, product_id: str = "aot3-mod",
        product_name: str = "", contact_info: str = "", user_id: int | None = None,
        items_json: str = "[]", from_cart: bool = False, payment_method: str = "payos",
        payment_link_id: str | None = None, recipient_account: str | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO orders (
                    order_code, user_id, email, amount, product_id, product_name,
                    items_json, from_cart, contact_info, status, created_at, payment_method, payment_link_id, recipient_account
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, ?, ?, ?)
                """,
                (order_code, user_id, email, amount, product_id, product_name, items_json, int(from_cart),
                 contact_info, int(time.time()), payment_method, payment_link_id, recipient_account),
            )

    def attach_payment_link(self, order_code: int, payment_link_id: str, checkout_url: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE orders SET payment_link_id=?, checkout_url=? WHERE order_code=?", (payment_link_id, checkout_url, order_code))

    def get_order(self, order_code: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM orders WHERE order_code = ?", (order_code,)).fetchone()
            return dict(row) if row else None

    def get_orders_for_user(self, user_id: int, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM orders WHERE user_id = ? ORDER BY created_at DESC LIMIT ?", (user_id, limit)
            ).fetchall()
            return [dict(r) for r in rows]

    def find_by_watermark(self, watermark_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM orders WHERE watermark_id = ?", (watermark_id,)).fetchone()
            return dict(row) if row else None

    def get_download_logs(self, order_code: int) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT ip, user_agent, downloaded_at FROM download_logs WHERE order_code = ? ORDER BY id DESC", (order_code,)
            ).fetchall()
            return [dict(r) for r in rows]

    def mark_paid(
        self, order_code: int, cfg: Config, *, method: str = "payos",
        transfer_id: str | None = None, credited_account: str | None = None,
        received_amount: int | None = None, booked_at: int | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Đánh dấu đơn đã thanh toán, sinh vé tải + watermark và tự xóa món đã mua khỏi giỏ hàng."""
        now = int(time.time())
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM orders WHERE order_code = ?", (order_code,)).fetchone()
            if not row:
                raise KeyError(f"Không tìm thấy đơn hàng {order_code}")
            order = dict(row)
            if method != order["payment_method"]:
                raise ValueError("Kênh thanh toán không khớp với đơn hàng.")
            if method in ("klb", "tcb", "momo_wallet"):
                if (not transfer_id or not credited_account or credited_account != order["recipient_account"]
                        or received_amount != order["amount"] or booked_at is None
                        or not order["created_at"] <= booked_at <= now):
                    raise ValueError("Giao dịch không khớp với đơn hàng.")
                if order["transfer_id"] and order["transfer_id"] != transfer_id:
                    raise ValueError("Đơn đã thanh toán bằng một giao dịch khác.")
            elif method == "momo":
                if not transfer_id:
                    raise ValueError("Thiếu mã giao dịch MoMo.")
                if order["transfer_id"] and order["transfer_id"] != transfer_id:
                    raise ValueError("Mã giao dịch không khớp.")
            elif method != "payos":
                raise ValueError("Kênh thanh toán không hợp lệ.")
            if order["status"] != "PENDING":
                return order, False
            if transfer_id and conn.execute(
                "SELECT 1 FROM orders WHERE payment_method=? AND transfer_id=?", (method, transfer_id)
            ).fetchone():
                raise ValueError("Mã giao dịch đã được dùng cho một đơn khác.")
            wm_id = make_watermark_id(order_code, order["email"], order["created_at"], cfg.watermark_secret)
            ticket = sign_download_ticket(order_code, wm_id, cfg.app_secret)
            conn.execute(
                """UPDATE orders SET status='PAID', watermark_id=?, ticket_token=?, paid_at=?,
                   expires_at=?, transfer_id=? WHERE order_code=?""",
                (wm_id, ticket, now, now + cfg.download_ttl_hours * 3600, transfer_id, order_code),
            )
            if order.get("from_cart") and order.get("user_id"):
                try:
                    pids = [str(it.get("productId", "")) for it in json.loads(order.get("items_json") or "[]") if isinstance(it, dict)]
                except (TypeError, ValueError):
                    pids = []
                if pids:
                    conn.execute(
                        f"DELETE FROM cart_items WHERE user_id = ? AND product_id IN ({','.join('?' for _ in pids)})",
                        (int(order["user_id"]), *pids),
                    )
                else:
                    conn.execute("DELETE FROM cart_items WHERE user_id = ?", (int(order["user_id"]),))
            return dict(conn.execute("SELECT * FROM orders WHERE order_code = ?", (order_code,)).fetchone()), True

    def mark_cancelled(self, order_code: int) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE orders SET status='CANCELLED' WHERE order_code=? AND status='PENDING'", (order_code,))

    def mark_email_sent(self, order_code: int) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE orders SET email_sent=1 WHERE order_code=?", (order_code,))

    def authorize_and_consume_download(
        self, order_code: int, browser_cookie_token: str | None, max_uses: int, ip: str, user_agent: str
    ) -> tuple[dict[str, Any], str | None]:
        """Kiểm tra hạn 24h, khóa trình duyệt đầu tiên, giới hạn lượt tải và ghi log tải file."""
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
                    raise PermissionError("Link tải này đã được khóa cho trình duyệt tải lần đầu nhằm chống chia sẻ công khai.")
                if not hmac.compare_digest(existing_hash, hashlib.sha256(browser_cookie_token.encode("ascii")).hexdigest()):
                    raise PermissionError("Trình duyệt này không khớp với trình duyệt tải lần đầu của đơn hàng.")
                cookie_hash = existing_hash

            conn.execute("UPDATE orders SET download_count=download_count+1, browser_lock_hash=? WHERE order_code=?", (cookie_hash, order_code))
            conn.execute("INSERT INTO download_logs (order_code, ip, user_agent, downloaded_at) VALUES (?, ?, ?, ?)", (order_code, ip[:64], user_agent[:255], now))
            return dict(conn.execute("SELECT * FROM orders WHERE order_code = ?", (order_code,)).fetchone()), new_cookie
