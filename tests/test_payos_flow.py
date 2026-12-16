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
from dataclasses import replace
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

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
from server import JiyuApp, make_handler, validate_server_config
from tools.build_site import build_site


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

        for ai_route in ("/tai-khoan-ai", "/tai-khoan-ai.html"):
            with urllib.request.urlopen(f"{self.base_url}{ai_route}") as resp:
                self.assertEqual(resp.status, 200)
                ai_body = resp.read().decode("utf-8")
            self.assertIn("Tài khoản AI Pro", ai_body)
            self.assertIn("ChatGPT Business", ai_body)

        for login_route in ("/dang-nhap", "/dang-nhap.html"):
            with urllib.request.urlopen(f"{self.base_url}{login_route}") as resp:
                self.assertEqual(resp.status, 200)
                login_body = resp.read().decode("utf-8")
            self.assertIn("Đăng nhập", login_body)
            self.assertIn("Tài khoản Jiyu", login_body)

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

    def test_public_build_and_mock_guard(self) -> None:
        with self.assertRaises(ValueError):
            validate_server_config(replace(self.cfg, app_base_url="https://jiyuu.io.vn"))
        out = self.tmp_path / "dist"
        build_site(out)
        self.assertEqual({p.name for p in out.iterdir()},
                         {"index.html", "tai-khoan-ai.html", "dang-nhap.html", "og-cover.webp", "sitemap.xml", "robots.txt"})
        home = (out / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="https://jiyuu.io.vn/"', home)
        self.assertIn("fetch('/api/health'", home)
        self.assertIn('href="/tai-khoan-ai.html">Tài khoản AI Pro</a>', home)
        self.assertIn('id="nav-cart-link"', home)
        self.assertIn('id="nav-cart-badge"', home)
        self.assertIn('href="/dang-nhap.html" id="nav-auth-link" class="btn primary small"', home)
        self.assertIn('<span id="nav-auth-label">Đăng nhập</span>', home)
        self.assertIn("Copyright © Jiyuu. All Rights Reserved. Powered by [Jiyuu]", home)
        self.assertIn('id="checkout-view"', home)
        self.assertNotIn('id="ai-catalog-grid"', home)
        self.assertNotIn("jiyuu-revision", home)

        ai_page = (out / "tai-khoan-ai.html").read_text(encoding="utf-8")
        self.assertIn("ChatGPT Business", ai_page)
        self.assertIn("250.000", ai_page)
        self.assertIn("data:image/svg+xml;base64,", ai_page)
        self.assertIn('id="nav-cart-link"', ai_page)
        self.assertIn('id="nav-cart-badge"', ai_page)
        self.assertIn('href="/dang-nhap.html" id="nav-auth-link" class="btn primary small"', ai_page)
        self.assertIn('<span id="nav-auth-label">Đăng nhập</span>', ai_page)
        self.assertIn('id="checkout-view"', ai_page)
        self.assertIn("Copyright © Jiyuu. All Rights Reserved. Powered by [Jiyuu]", ai_page)
        self.assertNotIn("jiyuu-revision", ai_page)

        login_page = (out / "dang-nhap.html").read_text(encoding="utf-8")
        self.assertIn("Tài khoản Jiyu", login_page)
        self.assertIn("Đăng nhập", login_page)
        self.assertIn("Copyright © Jiyuu. All Rights Reserved. Powered by [Jiyuu]", login_page)
        self.assertNotIn("jiyuu-revision", login_page)
        revision = "a" * 40
        build_site(out, revision)
        self.assertIn(f'<meta name="jiyuu-revision" content="{revision}">',
                      (out / "index.html").read_text(encoding="utf-8"))
        with self.assertRaises(ValueError):
            build_site(out, '"><script>')
        (out / ".env").write_text("test")
        with self.assertRaises(RuntimeError):
            build_site(out)

    def test_retired_credentials_disable_checkout_and_webhooks(self) -> None:
        self.app.cfg = replace(self.cfg, payos_mock=False)
        retired = hashlib.sha256(self.cfg.payos_api_key.encode()).hexdigest()
        with patch("payos_core.RETIRED_KEY_DIGESTS", {retired}):
            with urllib.request.urlopen(self.base_url + "/api/health") as res:
                self.assertFalse(json.load(res)["payosConfigured"])
            for route in ("/api/checkout", "/api/payos-webhook"):
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(self.base_url + route, data=b"{}")
                self.assertEqual(error.exception.code, 503)
                error.exception.close()

    def test_signed_webhook_and_order_cookie(self) -> None:
        self.app.cfg = replace(self.cfg, payos_mock=False)
        client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
        link = {"checkoutUrl": "https://pay.payos.vn/test", "paymentLinkId": "link1"}
        with patch.object(self.app.payos, "create_payment_link", return_value=link):
            with client.open(self.base_url + "/api/checkout", data=b'{"email":"buyer@example.com"}') as res:
                order = json.load(res)["orderCode"]
        url = self.base_url + f"/api/order-status?orderCode={order}"
        for link_id, status in [("wrong", "PENDING"), ("link1", "PAID")]:
            data = {"orderCode": order, "amount": 25000, "code": "00", "paymentLinkId": link_id}
            sig = hmac.new(self.checksum_key.encode(), convert_obj_to_query_str(data).encode(),
                           hashlib.sha256).hexdigest()
            body = {"success": True, "code": "00", "data": data, "signature": sig}
            with client.open(self.base_url + "/api/payos-webhook", data=json.dumps(body).encode()) as res:
                self.assertEqual(res.status, 200)
            self.assertEqual(self.app.store.get_order(order)["status"], status)
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(url)
        self.assertEqual(error.exception.code, 403)
        error.exception.close()
        with client.open(url) as res:
            self.assertTrue(json.load(res)["ticket"])

    def test_catalog_product_payos_checkout(self) -> None:
        self.app.cfg = replace(self.cfg, payos_mock=False)
        client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
        link = {"checkoutUrl": "https://pay.payos.vn/test-ai", "paymentLinkId": "link_ai"}
        payload = json.dumps({
            "email": "ai@example.com",
            "productId": "chatgpt-business",
            "contactName": "Nguyen Van A",
            "phone": "0988000111",
        }).encode("utf-8")
        with patch.object(self.app.payos, "create_payment_link", return_value=link) as mock_create:
            with client.open(self.base_url + "/api/checkout", data=payload) as res:
                order = json.load(res)["orderCode"]
        mock_create.assert_called_once()
        self.assertEqual(mock_create.call_args.kwargs["amount"], 250000)
        stored = self.app.store.get_order(order)
        self.assertEqual(stored["amount"], 250000)
        self.assertEqual(stored["product_id"], "chatgpt-business")
        self.assertEqual(stored["contact_info"], "Nguyen Van A | 0988000111")

        data = {"orderCode": order, "amount": 250000, "code": "00", "paymentLinkId": "link_ai"}
        sig = hmac.new(self.checksum_key.encode(), convert_obj_to_query_str(data).encode(),
                       hashlib.sha256).hexdigest()
        body = {"success": True, "code": "00", "data": data, "signature": sig}
        with client.open(self.base_url + "/api/payos-webhook", data=json.dumps(body).encode()) as res:
            self.assertEqual(res.status, 200)
        with client.open(self.base_url + f"/api/order-status?orderCode={order}") as res:
            status_payload = json.load(res)
            self.assertEqual(status_payload["status"], "PAID")
            self.assertEqual(status_payload["productId"], "chatgpt-business")
            self.assertEqual(status_payload["amount"], 250000)
            self.assertIsNone(status_payload["ticket"])

    def test_auth_register_login_session_and_logout(self):
        import http.cookiejar
        import urllib.error

        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

        def call_json(path, payload=None):
            data = json.dumps(payload).encode("utf-8") if payload is not None else None
            headers = {"Content-Type": "application/json"} if data is not None else {}
            req = urllib.request.Request(self.base_url + path, data=data, headers=headers)
            with opener.open(req) as resp:
                return resp.status, json.load(resp)

        status, reg = call_json(
            "/api/auth/register",
            {
                "username": "jiyu_tester",
                "email": "tester@example.com",
                "password": "secret-pass-123",
                "remember": True,
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(reg["ok"])
        self.assertEqual(reg["user"]["username"], "jiyu_tester")

        status, me = call_json("/api/auth/me")
        self.assertEqual(status, 200)
        self.assertTrue(me["authenticated"])
        self.assertEqual(me["user"]["email"], "tester@example.com")

        status, out = call_json("/api/auth/logout", {})
        self.assertEqual(status, 200)
        self.assertTrue(out["ok"])

        status, me_after = call_json("/api/auth/me")
        self.assertEqual(status, 200)
        self.assertFalse(me_after["authenticated"])
        self.assertIsNone(me_after["user"])

        with self.assertRaises(urllib.error.HTTPError) as wrong_pw:
            call_json(
                "/api/auth/login",
                {"identifier": "tester@example.com", "password": "wrong-password"},
            )
        self.assertEqual(wrong_pw.exception.code, 401)

        status, login_email = call_json(
            "/api/auth/login",
            {"identifier": "tester@example.com", "password": "secret-pass-123"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(login_email["user"]["username"], "jiyu_tester")

        call_json("/api/auth/logout", {})
        status, login_user = call_json(
            "/api/auth/login",
            {"identifier": "jiyu_tester", "password": "secret-pass-123", "remember": False},
        )
        self.assertEqual(status, 200)
        self.assertEqual(login_user["user"]["email"], "tester@example.com")

    def test_account_saved_cart_and_order_history(self) -> None:
        # 1. Unauthenticated requests rejected with 401
        for path, method in (
            ("/api/account/cart", "GET"),
            ("/api/account/orders", "GET"),
            ("/api/account/cart/update", "POST"),
        ):
            data = b'{"action":"clear"}' if method == "POST" else None
            headers = {"Content-Type": "application/json"} if data else {}
            req = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
            with self.assertRaises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(req)
            self.assertEqual(err.exception.code, 401)
            err.exception.close()

        # 2. Register user A and save items to cart
        jar_a = http.cookiejar.CookieJar()
        opener_a = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar_a))

        def call_a(path: str, payload: dict | None = None) -> tuple[int, dict]:
            data = json.dumps(payload).encode("utf-8") if payload is not None else None
            headers = {"Content-Type": "application/json"} if data is not None else {}
            req = urllib.request.Request(self.base_url + path, data=data, headers=headers)
            with opener_a.open(req) as resp:
                return resp.status, json.load(resp)

        call_a(
            "/api/auth/register",
            {"username": "cart_buyer", "email": "cart@example.com", "password": "cart-password-123"},
        )
        _, cart1 = call_a(
            "/api/account/cart/update",
            {
                "action": "merge",
                "items": [
                    {"productId": "aot3-mod", "quantity": 3},
                    {"productId": "chatgpt-business", "quantity": 2},
                ],
            },
        )
        self.assertEqual(cart1["totalQuantity"], 3)  # aot3-mod clamped to 1 + 2 chatgpt-business
        self.assertEqual(cart1["totalAmount"], 525000)

        # 3. Logout and log back in: cart persists in account
        call_a("/api/auth/logout", {})
        call_a(
            "/api/auth/login",
            {"identifier": "cart_buyer", "password": "cart-password-123"},
        )
        _, persisted = call_a("/api/account/cart")
        self.assertEqual(persisted["totalAmount"], 525000)
        self.assertEqual(len(persisted["items"]), 2)

        # 4. Checkout from cart -> creates multi-item order linked to user
        _, checkout = call_a(
            "/api/checkout",
            {
                "email": "cart@example.com",
                "fromCart": True,
                "items": [
                    {"productId": "aot3-mod", "quantity": 1},
                    {"productId": "chatgpt-business", "quantity": 2},
                ],
                "contactName": "Khach VIP",
            },
        )
        order_code = checkout["orderCode"]

        # Confirm mock payment -> cart is cleared and order appears in history with ticket
        confirm_body = urllib.parse.urlencode({"orderCode": str(order_code)}).encode("utf-8")
        with opener_a.open(
            urllib.request.Request(
                f"{self.base_url}/mock-payos/confirm",
                data=confirm_body,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                method="POST",
            )
        ) as resp:
            self.assertEqual(resp.status, 200)

        _, cart_after = call_a("/api/account/cart")
        self.assertEqual(cart_after["items"], [])

        _, history = call_a("/api/account/orders")
        self.assertEqual(len(history["orders"]), 1)
        order_rec = history["orders"][0]
        self.assertEqual(order_rec["orderCode"], order_code)
        self.assertEqual(order_rec["status"], "PAID")
        self.assertEqual(order_rec["amount"], 525000)
        self.assertEqual(len(order_rec["items"]), 2)
        self.assertIsNotNone(order_rec["ticket"])
        self.assertTrue(str(order_rec["watermarkId"]).startswith("JY-"))

        # 5. Another user B cannot see user A's orders or cart
        jar_b = http.cookiejar.CookieJar()
        opener_b = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar_b))
        opener_b.open(
            urllib.request.Request(
                self.base_url + "/api/auth/register",
                data=json.dumps(
                    {"username": "other_user", "email": "other@example.com", "password": "cart-password-123"}
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
        ).close()
        with opener_b.open(self.base_url + "/api/account/orders") as resp_b:
            self.assertEqual(json.load(resp_b)["orders"], [])

    def test_payos_client_sends_explicit_user_agent(self) -> None:
        captured_headers: dict[str, str] = {}

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b'{"code":"00","data":{"checkoutUrl":"https://pay.payos.vn/web/ok","paymentLinkId":"ok"}}'

        def fake_urlopen(req, timeout=15):
            captured_headers.update({k.lower(): v for k, v in req.header_items()})
            return FakeResp()

        with patch("payos_core.urllib.request.urlopen", side_effect=fake_urlopen):
            res = self.app.payos._request("GET", "https://api-merchant.payos.vn/v2/payment-requests/1")
        self.assertEqual(res["code"], "00")
        self.assertIn("user-agent", captured_headers)
        self.assertNotIn("Python-urllib", captured_headers["user-agent"])

    def test_send_download_email_supports_cart_with_mod_and_ai_items(self) -> None:
        from dataclasses import replace
        from may_chu.payos_api import send_download_email

        sent_messages = []

        class FakeSMTP:
            def __init__(self, host, port, timeout=15):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def starttls(self, *, context):
                self.verified_tls = context.check_hostname

            def login(self, user, pw):
                if not self.verified_tls:
                    raise AssertionError("SMTP must validate the server certificate")

            def send_message(self, msg):
                sent_messages.append(msg)

        smtp_cfg = replace(
            self.cfg,
            smtp_host="smtp.gmail.com",
            smtp_port=587,
            smtp_user="shop@gmail.com",
            smtp_pass="app-password",
            smtp_from="Jiyu <shop@gmail.com>",
        )
        cart_order = {
            "order_code": 987654,
            "email": "khach@example.com",
            "product_id": "cart",
            "product_name": "Giỏ hàng Jiyu (2 sản phẩm)",
            "amount": 275000,
            "watermark_id": "JY-CART99",
            "ticket_token": "tok_cart_abc",
            "items_json": json.dumps([
                {"productId": "aot3-mod", "title": "Mod AOT 3", "quantity": 1, "subtotal": 25000},
                {"productId": "chatgpt-business", "title": "ChatGPT Business", "quantity": 1, "subtotal": 250000},
            ]),
        }
        ai_order = {
            "order_code": 987655,
            "email": "khach@example.com",
            "product_id": "chatgpt-business",
            "product_name": "ChatGPT Business",
            "amount": 250000,
        }
        with patch("may_chu.payos_api.smtplib.SMTP", FakeSMTP):
            self.assertTrue(send_download_email(smtp_cfg, cart_order, "https://jiyuu.io.vn"))
            self.assertTrue(send_download_email(smtp_cfg, ai_order, "https://jiyuu.io.vn"))

        self.assertEqual(len(sent_messages), 2)
        cart_body = sent_messages[0].get_body(preferencelist=("plain",)).get_content()
        cart_html = sent_messages[0].get_body(preferencelist=("html",)).get_content()
        self.assertIn("https://jiyuu.io.vn/#nhan=tok_cart_abc", cart_body)
        self.assertIn("JY-CART99", cart_body)
        self.assertIn("ChatGPT Business", cart_body)
        self.assertIn("#46edc5", cart_html)
        self.assertIn('href="https://jiyuu.io.vn/#nhan=tok_cart_abc"', cart_html)
        self.assertIn("Tải xuống Mod Việt Hóa (.zip)", cart_html)

        ai_body = sent_messages[1].get_body(preferencelist=("plain",)).get_content()
        ai_html = sent_messages[1].get_body(preferencelist=("html",)).get_content()
        self.assertNotIn("/#nhan=", ai_body)
        self.assertIn("250.000₫", ai_body)
        self.assertIn("#46edc5", ai_html)
        self.assertIn("ChatGPT Business", ai_html)


if __name__ == "__main__":
    unittest.main(verbosity=2)
