"""Inspect a leaked mod ZIP file and trace it back to the buyer order in SQLite."""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from payos_core import Config, OrderStore, extract_watermarks_from_zip


def _fmt_ts(ts: int | None) -> str:
    if not ts:
        return "-"
    return dt.datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M:%S")


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("Cách dùng: python tools/trace_leak.py <duong-dan-file-nghi-leak.zip>")
        return 1

    target = Path(argv[1]).resolve()
    if not target.is_file():
        print(f"Không tìm thấy file: {target}")
        return 1

    cfg = Config.from_env(ROOT)
    store = OrderStore(cfg.db_path)

    findings = extract_watermarks_from_zip(target)
    print("=== KẾT QUẢ QUÉT WATERMARK ===")
    print(json.dumps(findings, ensure_ascii=False, indent=2))

    candidate_wm_ids: set[str] = set()
    comment = findings.get("comment_watermark")
    if isinstance(comment, str) and comment.startswith("JIYU-WM|"):
        parts = comment.split("|")
        if len(parts) >= 2:
            candidate_wm_ids.add(parts[1])

    lic = findings.get("license_file")
    if isinstance(lic, dict) and lic.get("watermarkId"):
        candidate_wm_ids.add(str(lic["watermarkId"]))

    for stego in findings.get("stego_watermarks", []):
        payload = str(stego.get("payload", ""))
        if ":" in payload:
            candidate_wm_ids.add(payload.split(":", 1)[0])

    if not candidate_wm_ids:
        print("\nKhông tìm thấy watermark Jiyu trong file này (có thể file đã bị giải nén & nén lại bỏ comment/txt).")
        return 0

    print("\n=== ĐỐI SOÁT TRONG DATABASE ===")
    for wm_id in sorted(candidate_wm_ids):
        order = store.find_by_watermark(wm_id)
        if not order:
            print(f"- Watermark {wm_id}: Không khớp đơn hàng nào trong {cfg.db_path}")
            continue
        print(f"- Watermark: {wm_id}")
        print(f"  Mã đơn payOS : #{order['order_code']}")
        print(f"  Email khách  : {order['email']}")
        print(f"  Số tiền      : {order['amount']}₫")
        print(f"  Thanh toán   : {_fmt_ts(order['paid_at'])}")
        print(f"  Số lượt tải  : {order['download_count']}")
        logs = store.get_download_logs(int(order["order_code"]))
        if logs:
            print("  Lịch sử tải  :")
            for entry in logs:
                print(f"    * {_fmt_ts(entry['downloaded_at'])} | IP: {entry['ip']} | UA: {entry['user_agent']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
