"""Tests for Alipay Web Payment (alipay.trade.page.pay), notify verification, trade.query reconcile, and idempotency."""

from __future__ import annotations

import base64
import concurrent.futures
import io
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlencode

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from PIL import Image

from app.alipay import (
    PROD_GATEWAY,
    SANDBOX_GATEWAY,
    canonical_sign_string,
    extract_response_json_slice,
    load_private_key,
    parse_yuan_to_fen,
    sign_rsa2,
    verify_rsa2,
)
from app.billing import CREDIT_PACKS, MAX_ORDER_AMOUNT_FEN
from app.engines.base import EditEngine, EngineError
from app.main import create_test_app

APP_ID = "2026000012345678"
SELLER_ID = "2088102199998888"
SAMPLE_TRADE_NO = "2026120822001412345678901234"  # 28 digits starting with YYYYMMDD


def _gen_rsa_pair():
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub = priv.public_key()
    pkcs8_pem = priv.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")
    pkcs1_pem = priv.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    ).decode("ascii")
    pkcs8_b64 = base64.b64encode(
        priv.private_bytes(
            serialization.Encoding.DER,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    ).decode("ascii")
    pkcs1_b64 = base64.b64encode(
        priv.private_bytes(
            serialization.Encoding.DER,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    ).decode("ascii")
    pub_pem = pub.public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    pub_b64 = base64.b64encode(
        pub.public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    ).decode("ascii")
    return {
        "priv": priv,
        "pub": pub,
        "pkcs8_pem": pkcs8_pem,
        "pkcs1_pem": pkcs1_pem,
        "pkcs8_b64": pkcs8_b64,
        "pkcs1_b64": pkcs1_b64,
        "pub_pem": pub_pem,
        "pub_b64": pub_b64,
    }


@pytest.fixture(scope="module")
def keys():
    return {"app": _gen_rsa_pair(), "alipay": _gen_rsa_pair(), "attacker": _gen_rsa_pair()}


class _FakeAlipayState:
    def __init__(self, app_pub, alipay_priv, attacker_priv):
        self.app_pub = app_pub
        self.alipay_priv = alipay_priv
        self.attacker_priv = attacker_priv
        self.mode = "paid"  # paid | pending | not_exist | closed | wrong_amount | bad_sig
        self.trade_no = SAMPLE_TRADE_NO
        self.amount = "0.99"
        self.received: list[dict[str, str]] = []


@pytest.fixture()
def fake_alipay(keys):
    state = _FakeAlipayState(keys["app"]["pub"], keys["alipay"]["priv"], keys["attacker"]["priv"])

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            params = dict(parse_qsl(raw, keep_blank_values=True))
            state.received.append(params)

            # Verify request signature signed by our app's RSA2 private key.
            payload = canonical_sign_string(params, exclude=("sign",))
            sig_ok = verify_rsa2(payload, params.get("sign", ""), state.app_pub)
            if not sig_ok:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"bad app signature")
                return

            biz = json.loads(params.get("biz_content", "{}"))
            out_trade_no = biz.get("out_trade_no", "")

            if state.mode == "not_exist":
                resp_obj = {
                    "code": "40004",
                    "msg": "Business Failed",
                    "sub_code": "ACQ.TRADE_NOT_EXIST",
                    "sub_msg": "交易不存在",
                }
            elif state.mode == "pending":
                resp_obj = {
                    "code": "10000",
                    "msg": "Success",
                    "out_trade_no": out_trade_no,
                    "trade_no": state.trade_no,
                    "trade_status": "WAIT_BUYER_PAY",
                    "total_amount": state.amount,
                }
            elif state.mode == "closed":
                resp_obj = {
                    "code": "10000",
                    "msg": "Success",
                    "out_trade_no": out_trade_no,
                    "trade_no": state.trade_no,
                    "trade_status": "TRADE_CLOSED",
                    "total_amount": state.amount,
                }
            elif state.mode == "wrong_amount":
                resp_obj = {
                    "code": "10000",
                    "msg": "Success",
                    "out_trade_no": out_trade_no,
                    "trade_no": state.trade_no,
                    "trade_status": "TRADE_SUCCESS",
                    "total_amount": "0.01",
                }
            else:
                resp_obj = {
                    "code": "10000",
                    "msg": "Success",
                    "buyer_logon_id": "138****8888",
                    "out_trade_no": out_trade_no,
                    "trade_no": state.trade_no,
                    "trade_status": "TRADE_SUCCESS",
                    "total_amount": state.amount,
                }

            resp_json = json.dumps(resp_obj, ensure_ascii=False, separators=(",", ":"))
            signer_key = state.attacker_priv if state.mode == "bad_sig" else state.alipay_priv
            resp_sign = sign_rsa2(resp_json, signer_key)
            body = f'{{"alipay_trade_query_response":{resp_json},"sign":"{resp_sign}"}}'.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json;charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield state, f"http://127.0.0.1:{port}/gateway.do"
    finally:
        server.shutdown()
        server.server_close()


def _make_jpeg_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (200, 180, 160)).save(buf, format="JPEG")
    return buf.getvalue()


def _sign_notify(params: dict[str, str], priv_key) -> dict[str, str]:
    signed = dict(params)
    signed["sign_type"] = "RSA2"
    payload = canonical_sign_string(signed, exclude=("sign", "sign_type"))
    signed["sign"] = sign_rsa2(payload, priv_key)
    return signed


def _billing_app(tmp_path, keys, **overrides):
    defaults = dict(
        engine="mock",
        mock_seconds=0.05,
        frontend_dist=tmp_path,
        billing_enabled=True,
        billing_db_path=tmp_path / "billing.db",
        free_credits=0,
        session_secret="test-secret-0123456789abcdef",
        app_base_url="https://aipitu.9-205-31-168.sslip.io",
        alipay_app_id=APP_ID,
        alipay_private_key=keys["app"]["pkcs8_b64"],
        alipay_key_type="PKCS8",
        alipay_public_key=keys["alipay"]["pub_b64"],
        alipay_gateway="",
        alipay_sandbox=False,
        alipay_seller_id="",
    )
    defaults.update(overrides)
    return create_test_app(**defaults)


# ------------------------------------------------------------------ crypto & pricing
def test_price_table_and_yuan_parser():
    assert len(CREDIT_PACKS) == 4
    for p in CREDIT_PACKS:
        assert 0 < p.amount_fen <= MAX_ORDER_AMOUNT_FEN
        assert parse_yuan_to_fen(p.amount_yuan) == p.amount_fen
    assert parse_yuan_to_fen("0.99") == 99
    assert parse_yuan_to_fen("29.90") == 2990
    assert parse_yuan_to_fen("0") is None
    assert parse_yuan_to_fen("-1.00") is None
    assert parse_yuan_to_fen("1.999") is None
    assert parse_yuan_to_fen("abc") is None


def test_private_key_formats_pkcs8_and_pkcs1(keys):
    app = keys["app"]
    for raw, kt in [
        (app["pkcs8_b64"], "PKCS8"),
        (app["pkcs8_pem"], "PKCS8"),
        (app["pkcs8_pem"].replace("\n", "\\n"), "PKCS8"),
        (app["pkcs1_b64"], "PKCS1"),
        (app["pkcs1_pem"], "PKCS1"),
        # Auto-fallback even if ALIPAY_KEY_TYPE header hint doesn't match raw base64
        (app["pkcs1_b64"], "PKCS8"),
        (app["pkcs8_b64"], "PKCS1"),
    ]:
        loaded = load_private_key(raw, kt)
        sig = sign_rsa2("hello=world&zh=中文", loaded)
        assert verify_rsa2("hello=world&zh=中文", sig, app["pub"])


def test_extract_response_json_slice_handles_nested_braces_and_escapes():
    inner = r'{"code":"10000","msg":"ok \" {not brace}","nested":{"a":1}}'
    raw = f'{{"alipay_trade_query_response": {inner}, "sign":"abc=="}}'
    assert extract_response_json_slice(raw, "alipay_trade_query_response") == inner


# ------------------------------------------------------------------ order creation & POST form
def test_create_order_uses_server_pricing_and_signed_post_form(tmp_path, keys):
    app = _billing_app(tmp_path, keys)
    with TestClient(app, base_url="https://aipitu.9-205-31-168.sslip.io") as client:
        me = client.get("/api/billing/me").json()
        assert me["enabled"] is True
        assert me["alipay_ready"] is True
        assert me["sandbox"] is False
        assert me["credits"] == 0
        assert me["recovery_code"].startswith("AP-")

        # Attempt to tamper with price in request body — server ignores extra fields.
        resp = client.post(
            "/api/pay/orders",
            json={"pack_id": "pack_15", "amount_yuan": "0.01", "credits": 9999},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        order = data["order"]
        form = data["form"]

        assert order["pack_id"] == "pack_15"
        assert order["amount_yuan"] == "9.90"
        assert order["amount_fen"] == 990
        assert order["credits"] == 15
        assert order["status"] == "pending"
        assert order["granted"] is False

        assert form["method"] == "POST"
        assert form["action"] == f"{PROD_GATEWAY}?charset=utf-8"
        fields = form["fields"]
        assert fields["app_id"] == APP_ID
        assert fields["method"] == "alipay.trade.page.pay"
        assert fields["sign_type"] == "RSA2"
        assert fields["notify_url"] == "https://aipitu.9-205-31-168.sslip.io/api/pay/alipay/notify"
        assert fields["return_url"] == "https://aipitu.9-205-31-168.sslip.io/?pay_return=1"

        biz = json.loads(fields["biz_content"])
        assert biz["out_trade_no"] == order["out_trade_no"]
        assert biz["product_code"] == "FAST_INSTANT_TRADE_PAY"
        assert biz["total_amount"] == "9.90"

        # Verify request RSA2 signature with our app public key.
        assert verify_rsa2(canonical_sign_string(fields, exclude=("sign",)), fields["sign"], keys["app"]["pub"])

        # Auto-submit HTML form endpoint is POST and scoped to owner cookie.
        html_resp = client.get(f"/api/pay/orders/{order['out_trade_no']}/form")
        assert html_resp.status_code == 200
        assert 'method="POST"' in html_resp.text
        assert PROD_GATEWAY in html_resp.text

        # Unknown pack rejected.
        assert client.post("/api/pay/orders", json={"pack_id": "pack_999"}).status_code == 400

    # Another browser (even after restart) without cookie cannot open owner's auto-submit form.
    app2 = _billing_app(tmp_path, keys)
    with TestClient(app2, base_url="https://aipitu.9-205-31-168.sslip.io") as other:
        assert other.get(f"/api/pay/orders/{order['out_trade_no']}/form").status_code == 404


def test_sandbox_flag_switches_gateway(tmp_path, keys):
    app = _billing_app(tmp_path, keys, alipay_sandbox=True, app_base_url="http://127.0.0.1:8765")
    with TestClient(app) as client:
        data = client.post("/api/pay/orders", json={"pack_id": "pack_1"}).json()
        assert data["sandbox"] is True
        assert data["form"]["action"] == f"{SANDBOX_GATEWAY}?charset=utf-8"


# ------------------------------------------------------------------ async notify_url verification & idempotency
def test_notify_forged_and_mismatched_return_fail(tmp_path, keys):
    app = _billing_app(tmp_path, keys, alipay_seller_id=SELLER_ID)
    with TestClient(app, base_url="https://aipitu.9-205-31-168.sslip.io") as client:
        order = client.post("/api/pay/orders", json={"pack_id": "pack_1"}).json()["order"]
        base_notify = {
            "app_id": APP_ID,
            "seller_id": SELLER_ID,
            "out_trade_no": order["out_trade_no"],
            "trade_no": SAMPLE_TRADE_NO,
            "trade_status": "TRADE_SUCCESS",
            "total_amount": "0.99",
            "charset": "utf-8",
            "buyer_logon_id": "138****0000",
        }

        # 1) Empty body
        assert client.post("/api/pay/alipay/notify", content=b"").text == "fail"
        # 2) Signed with attacker key
        bad_sig = _sign_notify(base_notify, keys["attacker"]["priv"])
        assert client.post("/api/pay/alipay/notify", data=bad_sig).text == "fail"
        # 3) Tampered amount after genuine signature
        tampered = _sign_notify(base_notify, keys["alipay"]["priv"])
        tampered["total_amount"] = "99.00"
        assert client.post("/api/pay/alipay/notify", data=tampered).text == "fail"
        # 4) Valid signature, wrong sign_type
        bad_type = dict(_sign_notify(base_notify, keys["alipay"]["priv"]), sign_type="RSA")
        assert client.post("/api/pay/alipay/notify", data=bad_type).text == "fail"
        # 5) Valid signature, wrong app_id
        wrong_app = _sign_notify({**base_notify, "app_id": "9999999999999999"}, keys["alipay"]["priv"])
        assert client.post("/api/pay/alipay/notify", data=wrong_app).text == "fail"
        # 6) Valid signature, wrong seller_id
        wrong_seller = _sign_notify({**base_notify, "seller_id": "2088000000000000"}, keys["alipay"]["priv"])
        assert client.post("/api/pay/alipay/notify", data=wrong_seller).text == "fail"
        # 7) Valid signature, unknown order
        unknown = _sign_notify({**base_notify, "out_trade_no": "AP_DOES_NOT_EXIST"}, keys["alipay"]["priv"])
        assert client.post("/api/pay/alipay/notify", data=unknown).text == "fail"
        # 8) Valid signature, underpaid amount (0.01 instead of 0.99)
        underpaid = _sign_notify({**base_notify, "total_amount": "0.01"}, keys["alipay"]["priv"])
        assert client.post("/api/pay/alipay/notify", data=underpaid).text == "fail"
        # 9) WAIT_BUYER_PAY returns success without granting credits
        wait = _sign_notify({**base_notify, "trade_status": "WAIT_BUYER_PAY"}, keys["alipay"]["priv"])
        assert client.post("/api/pay/alipay/notify", data=wait).text == "success"

        # Balance MUST still be 0!
        assert client.get("/api/billing/me").json()["credits"] == 0


def test_notify_valid_grants_once_and_is_idempotent(tmp_path, keys):
    app = _billing_app(tmp_path, keys)
    with TestClient(app, base_url="https://aipitu.9-205-31-168.sslip.io") as client:
        order = client.post("/api/pay/orders", json={"pack_id": "pack_6"}).json()["order"]
        payload = _sign_notify(
            {
                "app_id": APP_ID,
                "out_trade_no": order["out_trade_no"],
                "trade_no": SAMPLE_TRADE_NO,
                "trade_status": "TRADE_SUCCESS",
                "total_amount": "4.90",
                "subject": order["subject"],
                "charset": "utf-8",
            },
            keys["alipay"]["priv"],
        )

        # Deliver identical notify 3 times + TRADE_FINISHED + late TRADE_CLOSED.
        assert client.post("/api/pay/alipay/notify", data=payload).text == "success"
        assert client.post("/api/pay/alipay/notify", data=payload).text == "success"
        assert client.post("/api/pay/alipay/notify", data=payload).text == "success"

        finished = _sign_notify({**payload, "trade_status": "TRADE_FINISHED"}, keys["alipay"]["priv"])
        assert client.post("/api/pay/alipay/notify", data=finished).text == "success"

        closed = _sign_notify({**payload, "trade_status": "TRADE_CLOSED"}, keys["alipay"]["priv"])
        assert client.post("/api/pay/alipay/notify", data=closed).text == "success"

        me = client.get("/api/billing/me").json()
        assert me["credits"] == 6
        assert me["total_purchased"] == 6
        saved = me["orders"][0]
        assert saved["status"] == "paid"
        assert saved["granted"] is True
        assert saved["trade_no"] == SAMPLE_TRADE_NO
        assert saved["paid_source"] == "notify"

        # Exactly 1 ledger row for this order.
        store = app.state.billing
        stored_order = store.get_order(order["out_trade_no"])
        entries = store.ledger_entries(stored_order.account_id)
        assert len(entries) == 1
        assert entries[0]["delta"] == 6
        assert entries[0]["reason"] == "alipay_purchase"

        # Paid order can no longer serve auto-submit checkout form.
        assert client.get(f"/api/pay/orders/{order['out_trade_no']}/form").status_code == 409


def test_notify_gbk_charset_and_trade_closed(tmp_path, keys):
    app = _billing_app(tmp_path, keys)
    with TestClient(app, base_url="https://aipitu.9-205-31-168.sslip.io") as client:
        o1 = client.post("/api/pay/orders", json={"pack_id": "pack_1"}).json()["order"]
        gbk_params = _sign_notify(
            {
                "app_id": APP_ID,
                "out_trade_no": o1["out_trade_no"],
                "trade_no": SAMPLE_TRADE_NO,
                "trade_status": "TRADE_SUCCESS",
                "total_amount": "0.99",
                "subject": "AI P图 Atelier - 单次体验",
                "charset": "GBK",
            },
            keys["alipay"]["priv"],
        )
        raw_gbk = urlencode(gbk_params, encoding="gb18030").encode("ascii")
        r = client.post(
            "/api/pay/alipay/notify",
            content=raw_gbk,
            headers={"Content-Type": "application/x-www-form-urlencoded;charset=GBK"},
        )
        assert r.text == "success"
        assert client.get("/api/billing/me").json()["credits"] == 1

        o2 = client.post("/api/pay/orders", json={"pack_id": "pack_1"}).json()["order"]
        closed = _sign_notify(
            {
                "app_id": APP_ID,
                "out_trade_no": o2["out_trade_no"],
                "trade_status": "TRADE_CLOSED",
                "total_amount": "0.99",
                "charset": "utf-8",
            },
            keys["alipay"]["priv"],
        )
        assert client.post("/api/pay/alipay/notify", data=closed).text == "success"
        st = client.get(f"/api/pay/orders/{o2['out_trade_no']}?sync=false").json()["order"]
        assert st["status"] == "closed"
        assert client.get("/api/billing/me").json()["credits"] == 1


# ------------------------------------------------------------------ active trade.query reconcile
def test_trade_query_reconciles_and_is_idempotent_with_notify(tmp_path, keys, fake_alipay):
    state, gateway_url = fake_alipay
    app = _billing_app(tmp_path, keys, alipay_gateway=gateway_url)
    with TestClient(app, base_url="https://aipitu.9-205-31-168.sslip.io") as client:
        order = client.post("/api/pay/orders", json={"pack_id": "pack_1"}).json()["order"]

        # Not created at Alipay yet -> stays pending
        state.mode = "not_exist"
        r0 = client.get(f"/api/pay/orders/{order['out_trade_no']}").json()
        assert r0["order"]["status"] == "pending"
        assert r0["account_credits"] == 0

        # Forged response signature -> rejected, stays pending
        state.mode = "bad_sig"
        r1 = client.get(f"/api/pay/orders/{order['out_trade_no']}").json()
        assert r1["order"]["status"] == "pending"
        assert r1["query_state"] == "error"
        assert r1["account_credits"] == 0

        # Amount mismatch in query -> rejected, stays pending
        state.mode = "wrong_amount"
        r2 = client.get(f"/api/pay/orders/{order['out_trade_no']}").json()
        assert r2["order"]["status"] == "pending"
        assert r2["account_credits"] == 0

        # Real TRADE_SUCCESS from trade.query -> fulfills & grants 1 credit
        state.mode = "paid"
        state.amount = "0.99"
        r3 = client.get(f"/api/pay/orders/{order['out_trade_no']}").json()
        assert r3["owned"] is True
        assert r3["order"]["status"] == "paid"
        assert r3["order"]["trade_no"] == SAMPLE_TRADE_NO
        assert r3["order"]["paid_source"] == "query"
        assert r3["account_credits"] == 1

        # Late async notify for the same order -> returns success, MUST NOT double-grant!
        notify = _sign_notify(
            {
                "app_id": APP_ID,
                "out_trade_no": order["out_trade_no"],
                "trade_no": SAMPLE_TRADE_NO,
                "trade_status": "TRADE_SUCCESS",
                "total_amount": "0.99",
                "charset": "utf-8",
            },
            keys["alipay"]["priv"],
        )
        assert client.post("/api/pay/alipay/notify", data=notify).text == "success"
        assert client.get("/api/billing/me").json()["credits"] == 1

    # Unrelated browser checking order status does NOT see private trade_no or balance.
    app2 = _billing_app(tmp_path, keys, alipay_gateway=gateway_url)
    with TestClient(app2, base_url="https://aipitu.9-205-31-168.sslip.io") as stranger:
        rs = stranger.get(f"/api/pay/orders/{order['out_trade_no']}").json()
        assert rs["owned"] is False
        assert rs["account_credits"] is None
        assert "trade_no" not in rs["order"]


def test_concurrent_fulfill_grants_exactly_once(tmp_path, keys):
    app = _billing_app(tmp_path, keys)
    with TestClient(app, base_url="https://aipitu.9-205-31-168.sslip.io") as client:
        order = client.post("/api/pay/orders", json={"pack_id": "pack_50"}).json()["order"]
        store = app.state.billing

        def _hit(i: int):
            return store.fulfill_paid_order(
                order["out_trade_no"],
                trade_no=SAMPLE_TRADE_NO,
                amount_fen=2990,
                source="notify" if i % 2 == 0 else "query",
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(_hit, range(12)))

        assert all(r.ok for r in results)
        assert sum(1 for r in results if r.newly_granted) == 1
        assert client.get("/api/billing/me").json()["credits"] == 50


# ------------------------------------------------------------------ edit gating, auto-refund & restore
def test_edit_requires_credit_and_deducts_once(tmp_path, keys):
    app = _billing_app(tmp_path, keys)
    jpeg = _make_jpeg_bytes()
    with TestClient(app, base_url="https://aipitu.9-205-31-168.sslip.io") as client:
        # 0 credits -> 402 Payment Required
        r0 = client.post("/api/edit", files={"image": ("p.jpg", jpeg, "image/jpeg")}, data={"prompt": "换海边背景"})
        assert r0.status_code == 402

        # Empty prompt still returns 400 (validation before charge)
        r_bad = client.post("/api/edit", files={"image": ("p.jpg", jpeg, "image/jpeg")}, data={"prompt": "   "})
        assert r_bad.status_code == 400

        # Buy 1 credit via verified notify
        order = client.post("/api/pay/orders", json={"pack_id": "pack_1"}).json()["order"]
        notify = _sign_notify(
            {
                "app_id": APP_ID,
                "out_trade_no": order["out_trade_no"],
                "trade_no": SAMPLE_TRADE_NO,
                "trade_status": "TRADE_SUCCESS",
                "total_amount": "0.99",
                "charset": "utf-8",
            },
            keys["alipay"]["priv"],
        )
        assert client.post("/api/pay/alipay/notify", data=notify).text == "success"

        # 1st edit succeeds & consumes 1 credit
        r1 = client.post("/api/edit", files={"image": ("p.jpg", jpeg, "image/jpeg")}, data={"prompt": "换海边背景"})
        assert r1.status_code == 200, r1.text
        body = r1.json()
        assert body["remaining_credits"] == 0

        # Wait for job done
        for _ in range(40):
            st = client.get(f"/api/jobs/{body['job_id']}").json()
            if st["status"] in ("done", "error"):
                break
            time.sleep(0.05)
        assert st["status"] == "done"

        # 2nd edit hits 402
        r2 = client.post("/api/edit", files={"image": ("p.jpg", jpeg, "image/jpeg")}, data={"prompt": "再改一次"})
        assert r2.status_code == 402


class _FailingEngine(EditEngine):
    name = "mock"
    supports_seed = False

    async def health(self) -> dict:
        return {"ready": True, "detail": "always fails"}

    async def edit(self, image, prompt, seed, progress):
        raise EngineError("模拟云端上游超时")


def test_failed_edit_auto_refunds_credit_idempotently(tmp_path, keys):
    app = _billing_app(tmp_path, keys, free_credits=1)
    app.state.engines["mock"] = _FailingEngine()
    app.state.jobs.engines["mock"] = app.state.engines["mock"]
    jpeg = _make_jpeg_bytes()

    with TestClient(app, base_url="https://aipitu.9-205-31-168.sslip.io") as client:
        assert client.get("/api/billing/me").json()["credits"] == 1
        r = client.post("/api/edit", files={"image": ("p.jpg", jpeg, "image/jpeg")}, data={"prompt": "换背景"})
        assert r.status_code == 200
        job_id = r.json()["job_id"]
        assert r.json()["remaining_credits"] == 0

        for _ in range(40):
            st = client.get(f"/api/jobs/{job_id}").json()
            if st["status"] == "error":
                break
            time.sleep(0.05)
        assert st["status"] == "error"
        assert st.get("refunded") is True

        # Balance automatically restored to 1
        me = client.get("/api/billing/me").json()
        assert me["credits"] == 1
        assert me["total_used"] == 0

        # Calling refund_credit a second time for the same job_id is a no-op.
        job = app.state.jobs.get(job_id)
        assert app.state.billing.refund_credit(job.account_id, job_id, 1) is False
        assert client.get("/api/billing/me").json()["credits"] == 1


def test_recovery_code_restore_and_cookie_tampering(tmp_path, keys):
    app = _billing_app(tmp_path, keys)
    with TestClient(app, base_url="https://aipitu.9-205-31-168.sslip.io") as c1:
        me1 = c1.get("/api/billing/me").json()
        code = me1["recovery_code"]
        order = c1.post("/api/pay/orders", json={"pack_id": "pack_6"}).json()["order"]
        notify = _sign_notify(
            {
                "app_id": APP_ID,
                "out_trade_no": order["out_trade_no"],
                "trade_no": SAMPLE_TRADE_NO,
                "trade_status": "TRADE_SUCCESS",
                "total_amount": "4.90",
                "charset": "utf-8",
            },
            keys["alipay"]["priv"],
        )
        assert c1.post("/api/pay/alipay/notify", data=notify).text == "success"

    # Fresh browser after server restart restores using lowercase un-hyphenated recovery code.
    app2 = _billing_app(tmp_path, keys)
    with TestClient(app2, base_url="https://aipitu.9-205-31-168.sslip.io") as c2:
        assert c2.post("/api/billing/restore", json={"recovery_code": "AP-NOPE-0000"}).status_code == 404
        res = c2.post("/api/billing/restore", json={"recovery_code": code.replace("-", "").lower()})
        assert res.status_code == 200
        assert res.json()["credits"] == 6
        assert c2.get("/api/billing/me").json()["credits"] == 6

        # Tampered cookie gets ignored and creates a fresh 0-credit account.
        c2.cookies.set("aipitu_uid", "u_deadbeefdeadbeefdeadbeef.00000000000000000000000000000000")
        assert c2.get("/api/billing/me").json()["credits"] == 0
