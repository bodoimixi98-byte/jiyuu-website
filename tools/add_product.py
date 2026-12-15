"""Interactive helper to append a new product to products.json and rebuild dist/."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tools.build_site import build_site


def slugify(text: str) -> str:
    """Create a URL-safe product ID from a title."""
    cleaned = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return cleaned or "san-pham"


def prompt_text(label: str, default: str = "", required: bool = False) -> str:
    """Prompt the user on stdin with an optional default value."""
    suffix = f" [{default}]" if default else ""
    while True:
        value = input(f"{label}{suffix}: ").strip()
        if not value and default:
            return default
        if value or not required:
            return value
        print("Giá trị này không được để trống.")


def main() -> None:
    catalog_path = ROOT / "products.json"
    items = json.loads(catalog_path.read_text(encoding="utf-8")) if catalog_path.is_file() else []
    if not isinstance(items, list):
        raise ValueError("products.json phải là một danh sách JSON [...]")

    print("=== Thêm sản phẩm mới vào mục Tài khoản AI Pro ===")
    title = prompt_text("Tên sản phẩm (ví dụ: Claude Pro 🔥 - Dùng riêng)", required=True)
    price = prompt_text("Giá hiển thị (ví dụ: 250.000 ₫)", required=True)
    price_prefix = prompt_text("Chữ trước giá (để trống nếu không cần)", default="")
    image = prompt_text(
        "Đường dẫn ảnh trong IMAGE/ hoặc link https://...",
        default="IMAGE/chatgpt-business.svg",
    )
    note = prompt_text(
        "Mô tả ngắn khi bấm xem sản phẩm",
        default="Hỗ trợ kích hoạt nhanh, bảo hành đầy đủ qua Facebook/Zalo.",
    )
    price_display = f"{price_prefix} {price}".strip() if price_prefix else price
    default_msg = f"Chào Jiyu, mình muốn đặt mua: {title} ({price_display})."
    order_msg = prompt_text("Lời nhắn đặt mua mặc định", default=default_msg)

    base_id = slugify(title)
    existing_ids = {str(item.get("id", "")) for item in items if isinstance(item, dict)}
    product_id = base_id
    counter = 2
    while product_id in existing_ids:
        product_id = f"{base_id}-{counter}"
        counter += 1

    items.append(
        {
            "id": product_id,
            "title": title,
            "pricePrefix": price_prefix,
            "price": price,
            "image": image,
            "note": note,
            "orderMessage": order_msg,
        }
    )
    catalog_path.write_text(json.dumps(items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    build_site(ROOT / "dist")
    print(f"Đã thêm '{title}' vào products.json và cập nhật dist/tai-khoan-ai.html.")


if __name__ == "__main__":
    main()
