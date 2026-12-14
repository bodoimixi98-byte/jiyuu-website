"""Automated end-to-end tests for payOS signatures, webhook, browser lock, and ZIP watermarking."""

from __future__ import annotations

import hashlib
import hmac
import http.cookiejar
import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from payos_core import (
    Config,
    convert_obj_to_query_str,
    extract_watermarks_from_zip,
    sign_payos_payment_request,
    verify_payos_webhook,
)
from server import JiyuApp, make_handler


class PayOSTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.mod_zip = self.tmp_path / "source_mod.zip"
        with zipfile.ZipFile(self.mod_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("AOT3_VietHoa/patch.bin", b"\x00\x01\x02JIYU_MOD_DATA\xff")

        self.checksum_key = "test_checksum_key_123456"
        self.cfg = Config(
            base_dir=ROOT,
            port=0,
            app_base_url="http://localhost:0",
            app_secret="test_app_secret_abc",
            watermark_secret="test_wm_secret_xyz",
            payos_client_id="client_123",
            payos_api_key="api_123",
            payos_checksum_key=self.checksum_key,
            payos_mock=True,
            product_name="Attack on Titan 3 Việt hóa (PC)",
            product_price=25000,
            mod_file_path=self.mod_zip,
            mod_download_filename="AOT3-VietHoa-Jiyu.zip",
            download_ttl_hours=24,
            download_max_uses=3,
            db_path=self.tmp_path / "orders.db",
            smtp_host="",
            smtp_port=587,
            smtp_user="",
            smtp_pass="",
            smtp_from="Jiyu <no-reply@example.com>",
        )
        self.app = JiyuApp(self.cfg)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.app))
        self.port = self.httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()

    def test_payos_signatures_and_webhook_verification(self) -> None:
        sig = sign_payos_payment_request(
            amount=25000,
            cancel_url="https://jiyu.vn/?don=huy",
            description="JIYU AOT3 123456",
            order_code=123456,
            return_url="https://jiyu.vn/?don=xong",
            checksum_key=self.checksum_key,
        )
        expected_str = (
            "amount=25000&cancelUrl=https://jiyu.vn/?don=huy&description=JIYU AOT3 123456"
            "&orderCode=123456&returnUrl=https://jiyu.vn/?don=xong"
        )
        expected_sig = hmac.new(
            self.checksum_key.encode("utf-8"), expected_str.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        self.assertEqual(sig, expected_sig)

        webhook_data = {
            "orderCode": 999888,
            "amount": 25000,
            "description": "JIYU AOT3 999888",
            "virtualAccountName": None,
            "currency": "VND",
        }
        webhook_sig = hmac.new(
            self.checksum_key.encode("utf-8"),
            convert_obj_to_query_str(webhook_data).encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        verified = verify_payos_webhook({"data": webhook_data, "signature": webhook_sig}, self.checksum_key)
        self.assertEqual(verified["orderCode"], 999888)

        with self.assertRaises(ValueError):
            verify_payos_webhook({"data": webhook_data, "signature": "0" * 64}, self.checksum_key)

    def test_end_to_end_checkout_browser_lock_and_watermark(self) -> None:
        # 1. Invalid email rejected
        req_bad = urllib.request.Request(
            f"{self.base_url}/api/checkout",
            data=json.dumps({"email": "not-an-email"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req_bad)
        self.assertEqual(ctx.exception.code, 400)
        ctx.exception.close()

        # 2. Valid checkout creates order
        req_ok = urllib.request.Request(
            f"{self.base_url}/api/checkout",
            data=json.dumps({"email": "buyer@example.com"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_ok) as resp:
            checkout = json.loads(resp.read().decode("utf-8"))
        order_code = checkout["orderCode"]
        self.assertIn("/mock-payos?orderCode=", checkout["checkoutUrl"])

        # 3. Confirm via mock-payos endpoint
        confirm_body = urllib.parse.urlencode({"orderCode": str(order_code)}).encode("utf-8")
        req_confirm = urllib.request.Request(
            f"{self.base_url}/mock-payos/confirm",
            data=confirm_body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urllib.request.urlopen(req_confirm) as resp:
            self.assertEqual(resp.status, 200)

        # 4. Query order status
        with urllib.request.urlopen(f"{self.base_url}/api/order-status?orderCode={order_code}") as resp:
            status_data = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(status_data["status"], "PAID")
        self.assertRegex(status_data["ticket"], r"^\d{1,15}\.[0-9a-f]{64}$")
        self.assertEqual(status_data["remainingDownloads"], 3)
        ticket = status_data["ticket"]
        wm_id = status_data["watermarkId"]

        # 5. First browser downloads (gets browser-lock cookie)
        cj = http.cookiejar.CookieJar()
        opener_owner = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
        dl_body = urllib.parse.urlencode({"ticket": ticket}).encode("utf-8")
        with opener_owner.open(
            urllib.request.Request(f"{self.base_url}/api/download", data=dl_body, method="POST")
        ) as dl_resp:
            self.assertEqual(dl_resp.status, 200)
            zip_bytes = dl_resp.read()

        # Verify watermark + untouched binary mod file
        leaked_zip_path = self.tmp_path / "downloaded.zip"
        leaked_zip_path.write_bytes(zip_bytes)
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            self.assertEqual(zf.read("AOT3_VietHoa/patch.bin"), b"\x00\x01\x02JIYU_MOD_DATA\xff")
            self.assertIn(".jiyu_license", zf.namelist())
            self.assertIn("JIYU_BAN_QUYEN.txt", zf.namelist())

        findings = extract_watermarks_from_zip(leaked_zip_path)
        self.assertTrue(str(findings["comment_watermark"]).startswith(f"JIYU-WM|{wm_id}|"))
        self.assertEqual(findings["license_file"]["watermarkId"], wm_id)
        self.assertEqual(findings["license_file"]["orderRef"], order_code)
        self.assertTrue(any(item["payload"].startswith(f"{wm_id}:") for item in findings["stego_watermarks"]))

        matched_order = self.app.store.find_by_watermark(wm_id)
        self.assertIsNotNone(matched_order)
        self.assertEqual(matched_order["email"], "buyer@example.com")

        # 6. Second browser WITHOUT cookie is blocked (403)
        with self.assertRaises(urllib.error.HTTPError) as ctx_friend:
            urllib.request.urlopen(
                urllib.request.Request(f"{self.base_url}/api/download", data=dl_body, method="POST")
            )
        self.assertEqual(ctx_friend.exception.code, 403)
        ctx_friend.exception.close()

        # 7. Owner browser can download 2nd and 3rd times, 4th is blocked
        for _ in range(2):
            with opener_owner.open(
                urllib.request.Request(f"{self.base_url}/api/download", data=dl_body, method="POST")
            ) as r:
                self.assertEqual(r.status, 200)
                r.read()

        with self.assertRaises(urllib.error.HTTPError) as ctx_limit:
            opener_owner.open(
                urllib.request.Request(f"{self.base_url}/api/download", data=dl_body, method="POST")
            )
        self.assertEqual(ctx_limit.exception.code, 403)
        ctx_limit.exception.close()

    def test_seo_endpoints_and_metadata(self) -> None:
        with urllib.request.urlopen(f"{self.base_url}/") as resp:
            self.assertEqual(resp.status, 200)
            html_body = resp.read().decode("utf-8")
        self.assertIn("<title>Mod Việt Hóa Attack on Titan 3 (PC) — Jiyu</title>", html_body)
        self.assertIn('rel="canonical"', html_body)
        self.assertIn('"@type": "Product"', html_body)
        self.assertIn('"@type": "FAQPage"', html_body)
        self.assertNotIn("<!-- SEO_DYNAMIC_TAGS -->", html_body)

        with urllib.request.urlopen(f"{self.base_url}/robots.txt") as resp:
            self.assertEqual(resp.status, 200)
            robots_txt = resp.read().decode("utf-8")
        self.assertIn("Disallow: /api/", robots_txt)
        self.assertIn("Sitemap:", robots_txt)

        with urllib.request.urlopen(f"{self.base_url}/sitemap.xml") as resp:
            self.assertEqual(resp.status, 200)
            sitemap_xml = resp.read().decode("utf-8")
        self.assertIn("<urlset", sitemap_xml)
        self.assertIn("<loc>", sitemap_xml)

        with urllib.request.urlopen(f"{self.base_url}/og-cover.webp") as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.headers.get("Content-Type"), "image/webp")
            self.assertGreater(len(resp.read()), 1000)

    def test_webhook_ping_and_live_signature_check(self) -> None:
        # Turn off mock to verify real HMAC webhook enforcement
        live_cfg = Config(**{**self.cfg.__dict__, "payos_mock": False})
        live_app = JiyuApp(live_cfg)
        live_httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(live_app))
        live_port = live_httpd.server_address[1]
        live_thread = threading.Thread(target=live_httpd.serve_forever, daemon=True)
        live_thread.start()
        try:
            # Test payOS webhook ping (orderCode=123)
            ping_data = {"orderCode": 123, "amount": 3000, "description": "VQRIO123"}
            ping_sig = hmac.new(
                self.checksum_key.encode("utf-8"),
                convert_obj_to_query_str(ping_data).encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()
            req_ping = urllib.request.Request(
                f"http://127.0.0.1:{live_port}/api/payos-webhook",
                data=json.dumps({"code": "00", "desc": "success", "success": True, "data": ping_data, "signature": ping_sig}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_ping) as resp:
                self.assertEqual(resp.status, 200)
                self.assertTrue(json.loads(resp.read().decode("utf-8"))["success"])

            # Invalid signature rejected
            req_bad = urllib.request.Request(
                f"http://127.0.0.1:{live_port}/api/payos-webhook",
                data=json.dumps({"code": "00", "success": True, "data": ping_data, "signature": "bad"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx_bad:
                urllib.request.urlopen(req_bad)
            self.assertEqual(ctx_bad.exception.code, 400)
            ctx_bad.exception.close()
        finally:
            live_httpd.shutdown()
            live_httpd.server_close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
