"""Alipay Web Payment (alipay.trade.page.pay) & order query (alipay.trade.query) RSA2 client.

Implements official Alipay OpenAPI public-key mode without external Node runtimes:
- RSA2 (SHA256withRSA), supporting both PKCS8 (official Alipay Key Tool default) and PKCS1.
- POST form generation for `alipay.trade.page.pay` (`FAST_INSTANT_TRADE_PAY`).
- Async notification signature verification (`notify_url`, excluding `sign` and `sign_type`).
- Active `alipay.trade.query` reconciliation with raw JSON slice signature verification.
- Asia/Shanghai (UTC+8) timestamps so European/UTC servers avoid clock-skew rejection.
"""

from __future__ import annotations

import base64
import html
import json
import textwrap
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlencode

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

PROD_GATEWAY = "https://openapi.alipay.com/gateway.do"
SANDBOX_GATEWAY = "https://openapi-sandbox.dl.alipaydev.com/gateway.do"
PRODUCT_CODE = "FAST_INSTANT_TRADE_PAY"
SHANGHAI_TZ = timezone(timedelta(hours=8))


class AlipayError(RuntimeError):
    """Raised when Alipay configuration or gateway communication fails."""


def shanghai_timestamp(now: datetime | None = None) -> str:
    """Return `YYYY-MM-DD HH:MM:SS` in Beijing time (UTC+8), as required by Alipay."""
    dt = (now or datetime.now(SHANGHAI_TZ)).astimezone(SHANGHAI_TZ)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def parse_yuan_to_fen(value: Any) -> int | None:
    """Parse a yuan amount string like '0.99' or '29.90' into exact integer fen.

    Returns None when the input is malformed, negative, zero, or has >2 decimal places.
    """
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        dec = Decimal(text)
    except InvalidOperation:
        return None
    if not dec.is_finite() or dec <= 0:
        return None
    scaled = dec * 100
    if scaled != scaled.to_integral_value():
        return None
    return int(scaled)


def load_key_text(inline: str, file_path: str) -> str:
    """Read key text from an inline env var or from a PEM/base64 file path."""
    if inline and inline.strip():
        return inline.strip()
    if file_path and file_path.strip():
        p = Path(file_path.strip()).expanduser()
        if p.is_file():
            return p.read_text(encoding="utf-8").strip()
    return ""


def _wrap_pem(body: str, label: str) -> bytes:
    cleaned = "".join(body.split())
    lines = "\n".join(textwrap.wrap(cleaned, 64))
    return f"-----BEGIN {label}-----\n{lines}\n-----END {label}-----\n".encode("ascii")


def load_private_key(raw: str, key_type: str = "PKCS8") -> rsa.RSAPrivateKey:
    """Load an RSA private key in PEM or bare base64 form (PKCS8 default, PKCS1 supported)."""
    text = raw.strip().replace("\\n", "\n")
    if not text:
        raise AlipayError("ALIPAY_PRIVATE_KEY 未配置")

    candidates: list[bytes] = []
    if "-----BEGIN " in text:
        candidates.append(text.encode("ascii"))
    else:
        preferred = "RSA PRIVATE KEY" if key_type.strip().upper() == "PKCS1" else "PRIVATE KEY"
        fallback = "PRIVATE KEY" if preferred == "RSA PRIVATE KEY" else "RSA PRIVATE KEY"
        candidates.append(_wrap_pem(text, preferred))
        candidates.append(_wrap_pem(text, fallback))

    last_err: Exception | None = None
    for pem in candidates:
        try:
            key = serialization.load_pem_private_key(pem, password=None)
            if not isinstance(key, rsa.RSAPrivateKey):
                raise AlipayError("ALIPAY_PRIVATE_KEY 不是 RSA 私钥")
            return key
        except Exception as exc:
            last_err = exc
    raise AlipayError(f"无法解析 ALIPAY_PRIVATE_KEY（支持 PKCS8/PKCS1）：{type(last_err).__name__}")


def load_public_key(raw: str) -> rsa.RSAPublicKey:
    """Load an Alipay RSA public key in PEM or bare base64 form."""
    text = raw.strip().replace("\\n", "\n")
    if not text:
        raise AlipayError("ALIPAY_PUBLIC_KEY 未配置")

    candidates: list[bytes] = []
    if "-----BEGIN " in text:
        candidates.append(text.encode("ascii"))
    else:
        candidates.append(_wrap_pem(text, "PUBLIC KEY"))
        candidates.append(_wrap_pem(text, "RSA PUBLIC KEY"))

    last_err: Exception | None = None
    for pem in candidates:
        try:
            key = serialization.load_pem_public_key(pem)
            if not isinstance(key, rsa.RSAPublicKey):
                raise AlipayError("ALIPAY_PUBLIC_KEY 不是 RSA 公钥")
            return key
        except Exception as exc:
            last_err = exc
    raise AlipayError(f"无法解析 ALIPAY_PUBLIC_KEY：{type(last_err).__name__}")


def canonical_sign_string(params: Mapping[str, Any], *, exclude: tuple[str, ...] = ("sign",)) -> str:
    """Build Alipay's sorted `k=v&...` signing payload, omitting empty values and excluded keys."""
    pairs: list[tuple[str, str]] = []
    for k, v in params.items():
        if k in exclude or v is None:
            continue
        s = v if isinstance(v, str) else str(v)
        if s == "":
            continue
        pairs.append((k, s))
    pairs.sort(key=lambda item: item[0])
    return "&".join(f"{k}={v}" for k, v in pairs)


def sign_rsa2(content: str, private_key: rsa.RSAPrivateKey) -> str:
    """Sign UTF-8 text with RSA2 (RSASSA-PKCS1-v1_5 + SHA-256) and return base64."""
    sig = private_key.sign(content.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
    return base64.b64encode(sig).decode("ascii")


def verify_rsa2(content: str, sign_b64: str, public_key: rsa.RSAPublicKey) -> bool:
    """Verify an Alipay RSA2 base64 signature against UTF-8 text."""
    if not sign_b64 or not sign_b64.strip():
        return False
    try:
        # Some form decoders turn '+' in base64 into ' ' if unescaped by misbehaving proxies; reject invalid len/chars.
        raw_sig = base64.b64decode(sign_b64.strip().encode("ascii"), validate=True)
        public_key.verify(raw_sig, content.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


def extract_response_json_slice(raw_text: str, response_key: str) -> str | None:
    """Extract the verbatim JSON object string for `"<response_key>":{...}`.

    Alipay computes its response `sign` over the exact serialized JSON substring of
    `alipay_trade_query_response` (before re-serializing keys or unicode escapes).
    """
    marker = f'"{response_key}"'
    pos = raw_text.find(marker)
    if pos < 0:
        return None
    colon = raw_text.find(":", pos + len(marker))
    if colon < 0:
        return None
    start = colon + 1
    n = len(raw_text)
    while start < n and raw_text[start] in " \t\r\n":
        start += 1
    if start >= n or raw_text[start] != "{":
        return None

    depth = 0
    in_string = False
    escaped = False
    for i in range(start, n):
        ch = raw_text[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        else:
            if ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return raw_text[start : i + 1]
    return None


@dataclass(frozen=True)
class PagePayForm:
    action: str
    method: str
    fields: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return {"action": self.action, "method": self.method, "fields": dict(self.fields)}


def render_auto_submit_html(form: PagePayForm) -> str:
    """Render an XSS-safe auto-submitting HTML POST form for Alipay checkout."""
    inputs = "\n".join(
        f'    <input type="hidden" name="{html.escape(k, quote=True)}" value="{html.escape(v, quote=True)}" />'
        for k, v in form.fields.items()
    )
    action = html.escape(form.action, quote=True)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>正在前往支付宝收银台…</title>
  <style>
    body {{
      margin: 0; min-height: 100vh; display: grid; place-items: center;
      background: #f5efe6; color: #2b241e;
      font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif;
    }}
    .box {{ text-align: center; padding: 32px; max-width: 360px; }}
    button {{
      margin-top: 16px; padding: 10px 20px; border: 0; border-radius: 6px;
      background: #af5835; color: #faf6f0; font-size: 14px; cursor: pointer;
    }}
  </style>
</head>
<body>
  <div class="box">
    <p>正在安全跳转至支付宝收银台，请稍候…</p>
    <form id="alipay_submit" name="alipay_submit" action="{action}" method="POST">
{inputs}
      <noscript><button type="submit">前往支付宝付款</button></noscript>
    </form>
  </div>
  <script>document.getElementById('alipay_submit').submit();</script>
</body>
</html>
"""


@dataclass(frozen=True)
class TradeQueryResult:
    ok: bool
    state: str  # 'paid' | 'pending' | 'closed' | 'error'
    trade_status: str = ""
    trade_no: str = ""
    out_trade_no: str = ""
    total_amount_fen: int | None = None
    buyer_logon_id: str = ""
    detail: str = ""
    raw_json: str = ""


class AlipayClient:
    """Configured Alipay OpenAPI client for page pay, notify verification, and trade query."""

    def __init__(
        self,
        *,
        app_id: str,
        private_key_pem: str,
        alipay_public_key_pem: str,
        key_type: str = "PKCS8",
        gateway: str = "",
        sandbox: bool = False,
        seller_id: str = "",
        timeout: float = 15.0,
    ) -> None:
        self.app_id = app_id.strip()
        self.key_type = (key_type or "PKCS8").strip().upper()
        self.seller_id = seller_id.strip()
        self.timeout = timeout
        if gateway and gateway.strip():
            self.gateway = gateway.strip().rstrip("/")
        else:
            self.gateway = SANDBOX_GATEWAY if sandbox else PROD_GATEWAY
        self.sandbox = sandbox or ("alipaydev.com" in self.gateway)

        self._private_key: rsa.RSAPrivateKey | None = None
        self._public_key: rsa.RSAPublicKey | None = None
        self._config_error: str = ""

        missing: list[str] = []
        if not self.app_id:
            missing.append("ALIPAY_APP_ID")
        if not private_key_pem.strip():
            missing.append("ALIPAY_PRIVATE_KEY")
        if not alipay_public_key_pem.strip():
            missing.append("ALIPAY_PUBLIC_KEY")
        if missing:
            self._config_error = f"缺少支付宝配置：{', '.join(missing)}"
        else:
            try:
                self._private_key = load_private_key(private_key_pem, self.key_type)
                self._public_key = load_public_key(alipay_public_key_pem)
            except AlipayError as exc:
                self._config_error = str(exc)

        self._http: httpx.AsyncClient | None = None

    async def startup(self) -> None:
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=self.timeout)

    async def shutdown(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    @property
    def ready(self) -> bool:
        return self._private_key is not None and self._public_key is not None and not self._config_error

    @property
    def detail(self) -> str:
        if self.ready:
            return "支付宝沙箱已就绪" if self.sandbox else "支付宝收款已就绪"
        return self._config_error

    @property
    def gateway_action(self) -> str:
        sep = "&" if "?" in self.gateway else "?"
        return f"{self.gateway}{sep}charset=utf-8"

    def build_page_pay(
        self,
        *,
        out_trade_no: str,
        total_amount_yuan: str,
        subject: str,
        notify_url: str,
        return_url: str,
        now: datetime | None = None,
    ) -> PagePayForm:
        """Build signed POST form fields for `alipay.trade.page.pay`."""
        if not self.ready or self._private_key is None:
            raise AlipayError(self._config_error or "支付宝未就绪")
        biz = {
            "out_trade_no": out_trade_no,
            "product_code": PRODUCT_CODE,
            "total_amount": total_amount_yuan,
            "subject": subject,
            "timeout_express": "15m",
        }
        params: dict[str, str] = {
            "app_id": self.app_id,
            "method": "alipay.trade.page.pay",
            "format": "JSON",
            "charset": "utf-8",
            "sign_type": "RSA2",
            "timestamp": shanghai_timestamp(now),
            "version": "1.0",
            "biz_content": json.dumps(biz, ensure_ascii=False, separators=(",", ":")),
        }
        if notify_url:
            params["notify_url"] = notify_url
        if return_url:
            params["return_url"] = return_url
        params["sign"] = sign_rsa2(canonical_sign_string(params, exclude=("sign",)), self._private_key)
        return PagePayForm(action=self.gateway_action, method="POST", fields=params)

    def verify_notify(self, params: Mapping[str, str]) -> bool:
        """Verify an Alipay async `notify_url` form payload using `ALIPAY_PUBLIC_KEY`."""
        if not self.ready or self._public_key is None:
            return False
        sign_type = (params.get("sign_type") or "").strip().upper()
        sign = params.get("sign") or ""
        if sign_type != "RSA2" or not sign:
            return False
        # Per Alipay async notification spec, BOTH `sign` and `sign_type` are excluded.
        payload = canonical_sign_string(params, exclude=("sign", "sign_type"))
        if not payload:
            return False
        return verify_rsa2(payload, sign, self._public_key)

    async def query_trade(self, out_trade_no: str, *, now: datetime | None = None) -> TradeQueryResult:
        """Call `alipay.trade.query`, verify Alipay's response signature, and return status."""
        if not self.ready or self._private_key is None or self._public_key is None:
            return TradeQueryResult(ok=False, state="error", detail=self._config_error or "支付宝未就绪")

        biz = {"out_trade_no": out_trade_no}
        params: dict[str, str] = {
            "app_id": self.app_id,
            "method": "alipay.trade.query",
            "format": "JSON",
            "charset": "utf-8",
            "sign_type": "RSA2",
            "timestamp": shanghai_timestamp(now),
            "version": "1.0",
            "biz_content": json.dumps(biz, ensure_ascii=False, separators=(",", ":")),
        }
        params["sign"] = sign_rsa2(canonical_sign_string(params, exclude=("sign",)), self._private_key)

        body = urlencode(params, encoding="utf-8")
        headers = {"Content-Type": "application/x-www-form-urlencoded;charset=utf-8"}

        client = self._http
        owns_client = client is None
        if client is None:
            client = httpx.AsyncClient(timeout=self.timeout)
        try:
            resp = await client.post(self.gateway_action, content=body.encode("utf-8"), headers=headers)
            resp.raise_for_status()
            raw_text = resp.text
        except httpx.HTTPError as exc:
            return TradeQueryResult(ok=False, state="error", detail=f"查单网络错误：{exc}")
        finally:
            if owns_client:
                await client.aclose()

        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError:
            return TradeQueryResult(ok=False, state="error", detail="支付宝查单返回非 JSON 响应")

        resp_key = "alipay_trade_query_response"
        node = parsed.get(resp_key)
        sign = parsed.get("sign")
        if not isinstance(node, dict) or not isinstance(sign, str) or not sign:
            return TradeQueryResult(ok=False, state="error", detail="支付宝查单响应缺少签名或主体")

        # Verify Alipay's response signature over the verbatim JSON substring.
        raw_slice = extract_response_json_slice(raw_text, resp_key)
        if not raw_slice:
            return TradeQueryResult(ok=False, state="error", detail="无法提取查单签名原文")
        verified = verify_rsa2(raw_slice, sign, self._public_key)
        if not verified and "\\/" in raw_slice:
            # Alipay occasionally escapes forward slashes inside URLs before signing unescaped or vice versa.
            verified = verify_rsa2(raw_slice.replace("\\/", "/"), sign, self._public_key)
        if not verified:
            return TradeQueryResult(ok=False, state="error", detail="支付宝查单响应验签失败")

        code = str(node.get("code") or "")
        sub_code = str(node.get("sub_code") or "")
        if code == "40004" and sub_code == "ACQ.TRADE_NOT_EXIST":
            # User opened checkout page but hasn't scanned/created the trade on Alipay yet.
            return TradeQueryResult(
                ok=True,
                state="pending",
                trade_status="WAIT_BUYER_PAY",
                out_trade_no=out_trade_no,
                detail="等待买家在支付宝确认付款",
                raw_json=raw_slice,
            )
        if code != "10000":
            msg = node.get("sub_msg") or node.get("msg") or f"code={code}"
            return TradeQueryResult(ok=False, state="error", detail=f"支付宝查单返回：{msg}", raw_json=raw_slice)

        trade_status = str(node.get("trade_status") or "").upper()
        trade_no = str(node.get("trade_no") or "").strip()
        resp_out_trade_no = str(node.get("out_trade_no") or "").strip()
        amount_fen = parse_yuan_to_fen(node.get("total_amount"))
        buyer = str(node.get("buyer_logon_id") or "").strip()

        if resp_out_trade_no != out_trade_no:
            return TradeQueryResult(ok=False, state="error", detail="查单返回的订单号不匹配", raw_json=raw_slice)

        if trade_status in ("TRADE_SUCCESS", "TRADE_FINISHED"):
            if not trade_no or amount_fen is None:
                return TradeQueryResult(ok=False, state="error", detail="查单缺少交易号或金额", raw_json=raw_slice)
            return TradeQueryResult(
                ok=True,
                state="paid",
                trade_status=trade_status,
                trade_no=trade_no,
                out_trade_no=resp_out_trade_no,
                total_amount_fen=amount_fen,
                buyer_logon_id=buyer,
                raw_json=raw_slice,
            )
        if trade_status == "TRADE_CLOSED":
            return TradeQueryResult(
                ok=True,
                state="closed",
                trade_status=trade_status,
                trade_no=trade_no,
                out_trade_no=resp_out_trade_no,
                total_amount_fen=amount_fen,
                raw_json=raw_slice,
            )
        return TradeQueryResult(
            ok=True,
            state="pending",
            trade_status=trade_status or "WAIT_BUYER_PAY",
            trade_no=trade_no,
            out_trade_no=resp_out_trade_no,
            total_amount_fen=amount_fen,
            buyer_logon_id=buyer,
            detail="等待付款完成",
            raw_json=raw_slice,
        )
