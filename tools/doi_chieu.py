"""Đối chiếu một giao dịch trên máy chủ khi chưa có tệp báo có."""
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from may_chu.chuyen_khoan import apply_credit, original_qr
from payos_core import Config, OrderStore, send_download_email
from server import validate_server_config


def review(cfg: Config, store: OrderStore) -> None:
    print("Chỉ dùng lịch sử nhận tiền trong ứng dụng chính thức của bạn. Không dựa vào ảnh khách gửi.")
    memo = input("Nội dung chuyển tiền (JIYU và 15 chữ số) > ").strip().upper()
    if not re.fullmatch(r"JIYU[1-9][0-9]{14}", memo):
        raise ValueError("Nội dung không hợp lệ.")
    code = int(memo[4:])
    order = store.get_order(code)
    if not order or order["payment_method"] not in ("klb", "tcb", "momo_wallet"):
        raise ValueError("Không tìm thấy đơn chuyển tiền trực tiếp.")
    method = order["payment_method"]
    recipient = cfg.recipient(method)
    if not recipient or recipient["account"] != order["recipient_account"]:
        raise ValueError("Tài khoản nhận đã thay đổi.")
    print(f"{recipient['provider']} · {recipient['account']} · {recipient['holder']}")
    if method == "momo_wallet" and cfg.local_qr:
        _, suffix = original_qr(cfg.local_qr[method], recipient["bin"], recipient["account"])
        print("Tài khoản nhận qua QR có đuôi", suffix)
    print(f"{order['product_name']} · {order['amount']:,} đ · {order['email']}")
    if order["status"] == "PENDING":
        amount = input("Số tiền đã ghi có (VND, chỉ nhập chữ số) > ").strip()
        transaction = input("Mã giao dịch trên ứng dụng nhận tiền > ").strip()
        if input(f"Đã nhận đúng tiền, tài khoản và mã {memo}? Gõ XAC NHAN để giao hàng > ").strip() != "XAC NHAN":
            print("Đã dừng. Đơn vẫn đang chờ.")
            return
        order, changed = apply_credit(cfg, store, {
            "method": method, "account": recipient["account"], "amount": amount, "currency": "VND",
            "direction": "CREDIT", "status": "BOOKED", "transaction_id": transaction,
            "memo": memo, "booked_at": datetime.now().astimezone().isoformat(),
        })
        if not changed:
            print("Đơn đã được ghi nhận trước đó.")
            return
        print("Đã ghi nhận thanh toán. Khách có thể kiểm tra đơn trên web.")
    elif order["status"] == "PAID" and not order["email_sent"]:
        if input("Đơn đã thanh toán. Gõ GUI để thử gửi lại email > ").strip() != "GUI":
            return
    else:
        print("Trạng thái đơn", order["status"], "· Không thay đổi.")
        return
    try:
        if send_download_email(cfg, order, cfg.app_base_url):
            store.mark_email_sent(code)
            print("Đã gửi email.")
        else:
            print("Chưa cấu hình gửi email.")
    except Exception as exc:
        print(f"Đơn đã thanh toán, chưa gửi được email ({type(exc).__name__}). Mở lại mã đơn để thử gửi lại.")


if __name__ == "__main__":
    try:
        config = Config.from_env(ROOT)
        validate_server_config(config)
        if not config.db_path.is_file():
            sys.exit("Chưa có cơ sở dữ liệu đơn hàng. Kiểm tra DB_PATH.")
        review(config, OrderStore(config.db_path))
    except (ValueError, EOFError, KeyboardInterrupt) as exc:
        sys.exit(f"Dừng đối chiếu. {exc}")
