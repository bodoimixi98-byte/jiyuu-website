"""Thử bằng dữ liệu giả, không kết nối với cổng thật hoặc SMTP."""
import csv
import hashlib
import hmac
import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from may_chu.chuyen_khoan import COLUMNS, apply_credit, reconcile_file, segno, vietqr_payload
from may_chu.momo_api import MoMoClient
from server import Config, JiyuApp, make_handler, validate_server_config
from tools.doi_chieu import review


class LocalPayments(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        demo = self.root / "demo.txt"
        demo.write_text("test", encoding="utf-8")
        self.cfg = replace(
            Config.from_env(self.root), base_dir=Path(__file__).resolve().parent.parent,
            app_base_url="http://localhost:0", db_path=self.root / "test.db", smtp_host="",
            mod_file_path=demo, product_price=25000, payos_mock=False, payment_mode="local",
            receiver_name="DEMO", klb_account="0000123456", tcb_account="0000876543",
            momo_phone="0900000000", momo_env="off",
        )
        self.app = JiyuApp(self.cfg)
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.app))
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = "http://127.0.0.1:" + str(server.server_port)
        threading.Thread(target=server.serve_forever, args=(.03,), daemon=True).start()
        self.client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())

    def api(self, path, payload=None, status=200, headers=None):
        req = urllib.request.Request(self.base + path, headers=headers or {})
        if payload is not None:
            req.data = json.dumps(payload).encode()
            req.add_header("Content-Type", "application/json")
        try:
            res = self.client.open(req, timeout=5)
        except urllib.error.HTTPError as exc:
            res = exc
        with res:
            self.assertEqual(status, res.status)
            return json.loads(res.read() or b"{}")

    def checkout(self, method="klb", **kw):
        body = {"email": "demo@example.com", "paymentMethod": method, "amount": 1, "status": "PAID", **kw}
        return self.api("/api/checkout", body)["orderCode"]

    def credit(self, code, method="klb", tx="TEST-000001"):
        return dict(method=method, account=self.cfg.recipient(method)["account"], transaction_id=tx,
                    amount="25000", currency="VND", direction="CREDIT", status="BOOKED",
                    memo=f"JIYU{code}", booked_at=datetime.now(timezone.utc).isoformat())

    def test_local_channels_and_private_order(self):
        health = self.api("/api/health")
        self.assertEqual(health["paymentMethods"], ["klb", "tcb", "momo_wallet"])
        self.assertFalse(health["payosConfigured"])
        self.assertNotIn(self.cfg.klb_account, str(health))
        with patch.object(self.app.payos, "create_payment_link") as create, \
             patch.object(self.app.payos, "get_payment_info") as poll:
            for method in health["paymentMethods"]:
                code = self.checkout(method)
                path = f"/api/order-status?orderCode={code}"
                order = self.api(path)
                self.assertIsNone(order["ticket"])
                self.assertEqual(order["amount"], 25000)
                self.assertEqual(order["status"], "PENDING")
                transfer = order["transfer"]
                self.assertEqual(transfer["memo"], f"JIYU{code}")
                self.assertEqual(transfer["account"], self.cfg.recipient(method)["account"])
                if method == "momo_wallet":
                    self.assertNotIn("qr", transfer)
                elif segno:
                    self.assertTrue(transfer["qr"].startswith("data:image/png;base64,"))
                with self.assertRaises(urllib.error.HTTPError) as exc:
                    urllib.request.urlopen(self.base + path)
                self.assertEqual(exc.exception.code, 403)
                exc.exception.close()
                apply_credit(self.cfg, self.app.store, self.credit(code, method))
                self.assertTrue(self.api(path)["ticket"])
            create.assert_not_called()
            poll.assert_not_called()
        self.api("/api/checkout", {"paymentMethod": "payos"}, 503)
        self.api("/api/momo-ipn", {}, 503)
        self.api("/api/payos-webhook", {}, 503)
        self.api("/api/checkout", {"paymentMethod": "fake"}, 400)

    def test_static_qr_source_and_recipient(self):
        import binascii
        from may_chu.chuyen_khoan import original_qr

        def static_code(bank, account):
            dynamic = vietqr_payload(bank, account, 25000, "JIYU123456789012345")
            raw = dynamic.replace("010212", "010211", 1).replace("540525000", "")
            raw = raw.split("62230819JIYU")[0] + "6304"
            return raw + f"{binascii.crc_hqx(raw.encode('ascii'), 0xffff):04X}"

        codes = {"klb": static_code("970452", self.cfg.klb_account),
                 "tcb": static_code("970407", self.cfg.tcb_account),
                 "momo_wallet": static_code("971025", "DEMO00001111")}
        with self.assertRaises(ValueError):
            original_qr(codes["klb"], "970407", self.cfg.tcb_account)
        with self.assertRaises(ValueError):
            original_qr(codes["klb"], "970452", "12345678")
        with self.assertRaises(ValueError):
            original_qr(codes["klb"][:-1] + "Z", "970452", self.cfg.klb_account)
        cfg = replace(self.cfg, local_qr=codes)
        if not segno:
            with self.assertRaises(ValueError):
                validate_server_config(cfg)
            return
        validate_server_config(cfg)
        self.app.cfg = cfg
        for method in cfg.payment_methods:
            code = self.checkout(method)
            transfer = self.api(f"/api/order-status?orderCode={code}")["transfer"]
            self.assertTrue(transfer["staticQr"])
            self.assertTrue(transfer["qr"].startswith("data:image/png;base64,"))
            self.assertEqual(transfer["account"], cfg.recipient(method)["account"])
            self.assertEqual(transfer["memo"], f"JIYU{code}")
            if method == "momo_wallet":
                self.assertEqual(transfer["qrSuffix"], "1111")

    def test_vietqr(self):
        qr = vietqr_payload("970452", "0000123456", 25000, "JIYU123456789012345")
        self.assertEqual(qr, "00020101021238540010A00000072701240006970452011000001234560208QRIBFTTA"
                             "53037045405250005802VN62230819JIYU123456789012345630400FA")

    def test_require_exact_credit_and_deduplicate(self):
        code = self.checkout()
        row = self.credit(code)
        for key, bad in (("account", "123456"), ("amount", "24999"), ("amount", "25001"),
                         ("status", "PENDING"), ("direction", "DEBIT"), ("currency", "USD"),
                         ("memo", row["memo"] + "1"), ("memo", row["memo"] + " " + row["memo"]),
                         ("booked_at", "2000-01-01T00:00:00+07:00"), ("booked_at", "2099-01-01T00:00:00+07:00")):
            with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                apply_credit(self.cfg, self.app.store, {**row, key: bad})
        self.assertEqual(self.app.store.get_order(code)["status"], "PENDING")
        with self.assertRaises(ValueError):
            self.app.store.mark_paid(code, self.cfg)
        with ThreadPoolExecutor(max_workers=4) as executor:
            changes = list(executor.map(lambda _: apply_credit(self.cfg, self.app.store, row)[1], range(4)))
        self.assertEqual(sum(changes), 1)
        with self.assertRaises(ValueError):
            apply_credit(self.cfg, self.app.store, self.credit(self.checkout()))

    def test_file_and_cart(self):
        self.api("/api/auth/register", {"username": "demo", "email": "demo@example.com", "password": "example-demo-user"})
        self.api("/api/account/cart/update", {"productId": "aot3-mod"})
        code = self.checkout(fromCart=True, items=[{"productId": "aot3-mod"}])
        row = self.credit(code)
        path = self.root / "credit.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows([{**row, "amount": "-100"}, row, row])
        sent = []
        self.assertEqual(reconcile_file(path, self.cfg, self.app.store, sent.append), (1, 1))
        self.assertEqual(reconcile_file(path, self.cfg, self.app.store, sent.append), (0, 1))
        self.assertEqual(len(sent), 1)
        self.assertFalse(self.api("/api/account/cart")["items"])
        self.assertTrue(self.api("/api/account/orders")["orders"][0]["ticket"])

    def test_cross_site_and_login_limit(self):
        self.api("/api/checkout", {}, 403, {"Origin": "https://example.org"})
        self.api("/api/auth/register", {"username": "demo", "email": "demo@example.com", "password": "short"}, 400)
        for i in range(11):
            self.api("/api/auth/login", {"identifier": "demo", "password": "wrong"}, 401 if i < 10 else 429)

    def test_operator_review_needs_confirmation_and_exact_amount(self):
        code = self.checkout("momo_wallet")
        memo = f"JIYU{code}"
        with patch("builtins.input", side_effect=[memo, "25000", "ID-9999", ""]):
            review(self.cfg, self.app.store)
        with patch("builtins.input", side_effect=[memo, "24000", "ID-9999", "XAC NHAN"]), self.assertRaises(ValueError):
            review(self.cfg, self.app.store)
        self.assertEqual(self.app.store.get_order(code)["status"], "PENDING")
        with patch("builtins.input", side_effect=[memo, "25000", "ID-9999", "XAC NHAN"]):
            review(self.cfg, self.app.store)
        self.assertEqual(self.app.store.get_order(code)["status"], "PAID")

    def test_momo_business_signed_ipn_only(self):
        cfg = replace(self.cfg, momo_env="test", momo_partner_code="DEMO_TEST", momo_access_key="access",
                      momo_secret_key="demo-secret")
        with self.assertRaises(ValueError):
            validate_server_config(replace(cfg, app_base_url="https://jiyuu.io.vn"))
        self.app.cfg = cfg
        self.app.momo = MoMoClient(cfg)
        def fake(req, timeout):
            payload = json.loads(req.data)
            self.assertEqual(req.full_url, "https://test-payment.momo.vn/v2/gateway/api/create")
            self.assertGreaterEqual(timeout, 30)
            source = ("accessKey=access&amount=25000&extraData=&ipnUrl=http://localhost:0/api/momo-ipn"
                      f"&orderId={payload['orderId']}&orderInfo={payload['orderInfo']}&partnerCode=DEMO_TEST"
                      f"&redirectUrl=http://localhost:0/&requestId={payload['requestId']}&requestType=captureWallet")
            self.assertEqual(payload["signature"], hmac.new(b"demo-secret", source.encode(), hashlib.sha256).hexdigest())
            return io.BytesIO(json.dumps({**payload, "resultCode": 0,
                                "payUrl": "https://test-payment.momo.vn/v2/gateway/pay?t=demo"}).encode())
        with patch("may_chu.momo_api.urllib.request.urlopen", side_effect=fake):
            code = self.checkout("momo")
        req_id = self.app.store.get_order(code)["payment_link_id"]
        data = dict(amount=25000, extraData="", message="Success", orderId=f"JIYU{code}", orderInfo=f"Jiyu {code}",
                    orderType="momo_wallet", partnerCode="DEMO_TEST", payType="qr", requestId=req_id,
                    responseTime=1800000000000, resultCode=0, transId=900123)
        def notify(payload, status):
            source = "accessKey=access&" + "&".join(f"{k}={payload[k]}" for k in sorted(payload))
            signature = hmac.new(b"demo-secret", source.encode(), hashlib.sha256).hexdigest()
            self.api("/api/momo-ipn", {**payload, "signature": signature}, status)
        self.api("/api/momo-ipn", {**data, "signature": "0" * 64}, 400)
        for key, bad in (("amount", 24999), ("partnerCode", "OTHER"), ("requestId", "wrong")):
            notify({**data, key: bad}, 400)
        notify({**data, "resultCode": 1000}, 204)
        self.assertEqual(self.app.store.get_order(code)["status"], "PENDING")
        with patch.object(self.app, "send_email_async") as send:
            notify(data, 204)
            notify(data, 204)
            send.assert_called_once()
        self.assertEqual(self.app.store.get_order(code)["status"], "PAID")
