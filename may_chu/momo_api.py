"""Thanh toán ví MoMo qua API captureWallet và thông báo IPN có chữ ký."""

from __future__ import annotations

import hmac
import json
import re
import urllib.parse
import urllib.request
from typing import Any

from may_chu.bao_mat import hmac_hex
from may_chu.cau_hinh import Config

CREATE_KEYS = (
    "amount", "extraData", "ipnUrl", "orderId", "orderInfo", "partnerCode",
    "redirectUrl", "requestId", "requestType",
)
IPN_KEYS = (
    "amount", "extraData", "message", "orderId", "orderInfo", "orderType",
    "partnerCode", "payType", "requestId", "responseTime", "resultCode", "transId",
)


class MoMoClient:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.origin = "https://payment.momo.vn" if cfg.momo_env == "production" else "https://test-payment.momo.vn"

    def _signature(self, data: dict[str, Any], fields: tuple[str, ...]) -> str:
        if any(type(data.get(k)) not in (int, str) for k in fields):
            raise ValueError("Dữ liệu MoMo không hợp lệ.")
        raw = "&".join([f"accessKey={self.cfg.momo_access_key}", *(f"{k}={data[k]}" for k in fields)])
        return hmac_hex(self.cfg.momo_secret_key, raw)

    def create_payment_link(self, code: int, amount: int, request_id: str) -> str:
        if not self.cfg.momo_configured or not 1_000 <= amount <= 50_000_000:
            raise ValueError("Không thể thanh toán đơn này bằng MoMo.")
        payload = {
            "partnerCode": self.cfg.momo_partner_code,
            "requestId": request_id,
            "amount": amount,
            "orderId": f"JIYU{code}",
            "orderInfo": f"Jiyu {code}",
            "redirectUrl": f"{self.cfg.app_base_url}/",
            "ipnUrl": f"{self.cfg.app_base_url}/api/momo-ipn",
            "requestType": "captureWallet",
            "extraData": "",
            "autoCapture": True,
            "lang": "vi",
        }
        payload["signature"] = self._signature(payload, CREATE_KEYS)
        req = urllib.request.Request(
            self.origin + "/v2/gateway/api/create", data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json; charset=UTF-8", "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=35) as resp:
            result = json.load(resp)
        if (result.get("resultCode") != 0
                or any(result.get(k) != payload[k] for k in ("partnerCode", "orderId", "requestId", "amount"))):
            raise ValueError("MoMo không xác nhận yêu cầu tạo đơn.")
        url = result.get("payUrl") or ""
        parsed = urllib.parse.urlsplit(url)
        if (f"{parsed.scheme}://{parsed.netloc}" != self.origin
                or not parsed.path.startswith("/v2/gateway/")):
            raise ValueError("Đường dẫn MoMo không hợp lệ.")
        return url

    def verify_ipn(self, data: dict[str, Any]) -> int:
        """Xác minh trước khi tra cứu đơn. Chỉ dùng dữ liệu gửi đến API, không dùng URL trình duyệt."""
        sig = data.get("signature")
        if (not self.cfg.momo_configured or not isinstance(sig, str) or not sig.isascii()
                or not hmac.compare_digest(self._signature(data, IPN_KEYS), sig.lower())):
            raise ValueError("Chữ ký MoMo không hợp lệ.")
        match = re.fullmatch(r"JIYU([1-9][0-9]{14})", str(data["orderId"]))
        if (not match or data["partnerCode"] != self.cfg.momo_partner_code
                or data["orderInfo"] != f"Jiyu {match[1]}" or data["extraData"] != ""
                or any(type(data[k]) is not int for k in ("amount", "resultCode", "transId", "responseTime"))
                or (data["resultCode"] == 0 and data["transId"] <= 0)):
            raise ValueError("Thông báo MoMo không khớp.")
        return int(match[1])
