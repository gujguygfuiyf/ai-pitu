"""AI P图 backend: one-sentence image editing jobs + Alipay Web Payment billing.

Run:  uvicorn app.main:app --host 127.0.0.1 --port 8765   (from the backend folder)
"""

from __future__ import annotations

import io
import json
import logging
import random
import uuid
from contextlib import asynccontextmanager
from dataclasses import replace
from urllib.parse import parse_qsl

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel

from .alipay import (
    AlipayClient,
    AlipayError,
    load_key_text,
    parse_yuan_to_fen,
    render_auto_submit_html,
)
from .billing import (
    COOKIE_MAX_AGE,
    COOKIE_NAME,
    CREDIT_PACKS,
    Account,
    BillingStore,
    SessionSigner,
)
from .config import Settings, load_settings
from .engines import create_engines, engine_info, engine_models
from .jobs import Job, JobManager
from .suggest import Suggester, with_identity_guard, with_references

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("aipitu")

MAX_PROMPT_CHARS = 500
Image.MAX_IMAGE_PIXELS = 80_000_000  # refuse decompression bombs


class CreateOrderBody(BaseModel):
    pack_id: str


class RestoreAccountBody(BaseModel):
    recovery_code: str


def decode_image(data: bytes, max_side: int) -> Image.Image:
    try:
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img)
        img = img.convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise HTTPException(status_code=400, detail="无法读取这张图片，请换 JPG 或 PNG") from exc
    if max(img.size) > max_side:
        img.thumbnail((max_side, max_side), Image.LANCZOS)
    return img


def _is_https_request(request: Request, app_base_url: str) -> bool:
    if app_base_url.lower().startswith("https://"):
        return True
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return proto == "https" or request.url.scheme == "https"


def _resolve_base_url(request: Request, configured: str) -> str:
    if configured:
        return configured.rstrip("/")
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip() or request.url.scheme
    host = request.headers.get("x-forwarded-host", "").split(",")[0].strip() or request.headers.get("host")
    if host:
        return f"{proto}://{host}".rstrip("/")
    return str(request.base_url).rstrip("/")


def _parse_alipay_form_body(raw_body: bytes) -> dict[str, str]:
    """Decode an Alipay `application/x-www-form-urlencoded` body respecting its `charset` field."""
    probe = dict(parse_qsl(raw_body.decode("latin-1"), keep_blank_values=True))
    charset = (probe.get("charset") or "utf-8").strip().lower()
    encoding = "gb18030" if charset in ("gbk", "gb2312", "gb18030") else "utf-8"
    try:
        pairs = parse_qsl(raw_body.decode("ascii", errors="strict"), keep_blank_values=True, encoding=encoding)
    except UnicodeDecodeError:
        pairs = parse_qsl(raw_body.decode(encoding, errors="replace"), keep_blank_values=True, encoding=encoding)
    result: dict[str, str] = {}
    for k, v in pairs:
        result[k] = v
    return result


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    default_engine_id, engines = create_engines(settings)
    primary = engines[default_engine_id]
    suggester = Suggester(settings.gemini_api_key, settings.gemini_suggest_model, settings.gemini_base_url)

    store: BillingStore | None = None
    signer: SessionSigner | None = None
    alipay = AlipayClient(
        app_id=settings.alipay_app_id,
        private_key_pem=load_key_text(settings.alipay_private_key, settings.alipay_private_key_file),
        alipay_public_key_pem=load_key_text(settings.alipay_public_key, settings.alipay_public_key_file),
        key_type=settings.alipay_key_type,
        gateway=settings.alipay_gateway,
        sandbox=settings.alipay_sandbox,
        seller_id=settings.alipay_seller_id,
        timeout=settings.alipay_timeout,
    )
    if settings.billing_enabled or alipay.ready:
        store = BillingStore(settings.billing_db_path, free_credits=settings.free_credits)
        signer = SessionSigner(settings.session_secret, settings.billing_db_path.parent / ".session_secret")

    def _refund_on_error(job: Job) -> bool:
        if store is None or not job.account_id:
            return False
        refunded = store.refund_credit(job.account_id, job.id, 1)
        if refunded:
            log.info("refunded 1 credit to %s for failed job %s", job.account_id, job.id)
        return refunded

    jobs = JobManager(engines, default_engine=default_engine_id, on_error=_refund_on_error)

    def _set_account_cookie(response: Response, request: Request, account_id: str) -> None:
        assert signer is not None
        response.set_cookie(
            key=COOKIE_NAME,
            value=signer.sign(account_id),
            max_age=COOKIE_MAX_AGE,
            httponly=True,
            samesite="lax",
            secure=_is_https_request(request, settings.app_base_url),
            path="/",
        )

    def _current_account(request: Request, response: Response) -> Account:
        assert store is not None and signer is not None
        existing_id = signer.verify(request.cookies.get(COOKIE_NAME))
        account, created = store.get_or_create_account(existing_id)
        if created or existing_id != account.id:
            _set_account_cookie(response, request, account.id)
        return account

    def _peek_account_id(request: Request) -> str | None:
        if signer is None:
            return None
        return signer.verify(request.cookies.get(COOKIE_NAME))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        for eng in engines.values():
            await eng.startup()
        await suggester.startup()
        await alipay.startup()
        await jobs.start()
        log.info(
            "engines=%s default=%s billing=%s alipay_ready=%s sandbox=%s port=%s",
            list(engines.keys()),
            default_engine_id,
            settings.billing_enabled,
            alipay.ready,
            alipay.sandbox,
            settings.port,
        )
        yield
        await jobs.stop()
        await alipay.shutdown()
        await suggester.shutdown()
        for eng in engines.values():
            await eng.shutdown()
        if store is not None:
            store.close()

    app = FastAPI(title="AI P图 Atelier API", lifespan=lifespan)
    app.state.settings = settings
    app.state.jobs = jobs
    app.state.engines = engines
    app.state.billing = store
    app.state.alipay = alipay

    wildcard_cors = list(settings.cors_origins) == ["*"]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_credentials=not wildcard_cors,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    async def health():
        entries = []
        primary_health = None
        for eng_id, eng in engines.items():
            info = await eng.health()
            default_model, models = engine_models(eng)
            entry = {
                "id": eng_id,
                "name": eng.name,
                "model": default_model,
                "models": models,
                **engine_info(eng),
                **info,
            }
            entries.append(entry)
            if eng_id == default_engine_id:
                primary_health = info
        assert primary_health is not None
        return {
            "ok": True,
            "engine": primary.name,
            "default_engine": default_engine_id,
            "pending": jobs.pending(),
            "engines": entries,
            "billing": {
                "enabled": settings.billing_enabled,
                "alipay_ready": alipay.ready,
                "sandbox": alipay.sandbox,
                "detail": alipay.detail,
            },
            **engine_info(primary),
            **primary_health,
        }

    # ------------------------------------------------------------ billing & Alipay
    @app.get("/api/billing/me")
    async def billing_me(request: Request, response: Response):
        packs = [p.to_dict() for p in CREDIT_PACKS]
        if not settings.billing_enabled or store is None:
            return {
                "enabled": False,
                "alipay_ready": alipay.ready,
                "alipay_detail": alipay.detail,
                "sandbox": alipay.sandbox,
                "credits": 0,
                "total_purchased": 0,
                "total_used": 0,
                "recovery_code": "",
                "free_credits": settings.free_credits,
                "packs": packs,
                "orders": [],
            }
        account = _current_account(request, response)
        orders = [o.public(include_private=True) for o in store.list_orders(account.id, limit=12)]
        return {
            "enabled": True,
            "alipay_ready": alipay.ready,
            "alipay_detail": alipay.detail,
            "sandbox": alipay.sandbox,
            "credits": account.credits,
            "total_purchased": account.total_purchased,
            "total_used": account.total_used,
            "recovery_code": account.recovery_code,
            "free_credits": settings.free_credits,
            "packs": packs,
            "orders": orders,
        }

    @app.post("/api/billing/restore")
    async def billing_restore(body: RestoreAccountBody, request: Request, response: Response):
        if not settings.billing_enabled or store is None:
            raise HTTPException(status_code=400, detail="当前未启用计费功能")
        account = store.find_account_by_recovery_code(body.recovery_code)
        if account is None:
            raise HTTPException(status_code=404, detail="未找到该找回码对应的额度记录，请检查拼写")
        _set_account_cookie(response, request, account.id)
        orders = [o.public(include_private=True) for o in store.list_orders(account.id, limit=12)]
        return {
            "ok": True,
            "credits": account.credits,
            "total_purchased": account.total_purchased,
            "total_used": account.total_used,
            "recovery_code": account.recovery_code,
            "orders": orders,
        }

    @app.post("/api/pay/orders")
    async def create_order(body: CreateOrderBody, request: Request, response: Response):
        if not settings.billing_enabled or store is None:
            raise HTTPException(status_code=400, detail="当前未启用在线收款")
        if not alipay.ready:
            raise HTTPException(status_code=503, detail=alipay.detail or "支付宝收款尚未配置完成")
        account = _current_account(request, response)
        try:
            order = store.create_order(account.id, body.pack_id.strip())
        except KeyError as exc:
            raise HTTPException(status_code=400, detail="无效的套餐编号") from exc

        base_url = _resolve_base_url(request, settings.app_base_url)
        notify_url = settings.alipay_notify_url or f"{base_url}/api/pay/alipay/notify"
        return_url = settings.alipay_return_url or f"{base_url}/?pay_return=1"
        try:
            form = alipay.build_page_pay(
                out_trade_no=order.out_trade_no,
                total_amount_yuan=order.amount_yuan,
                subject=order.subject,
                notify_url=notify_url,
                return_url=return_url,
            )
        except AlipayError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

        return {
            "order": order.public(include_private=True),
            "form": form.to_dict(),
            "form_url": f"/api/pay/orders/{order.out_trade_no}/form",
            "sandbox": alipay.sandbox,
        }

    @app.get("/api/pay/orders/{out_trade_no}/form")
    async def order_auto_submit_form(out_trade_no: str, request: Request):
        if not settings.billing_enabled or store is None:
            raise HTTPException(status_code=400, detail="当前未启用在线收款")
        if not alipay.ready:
            raise HTTPException(status_code=503, detail=alipay.detail or "支付宝收款尚未配置完成")
        account_id = _peek_account_id(request)
        order = store.get_order(out_trade_no.strip())
        if order is None or order.account_id != account_id:
            raise HTTPException(status_code=404, detail="订单不存在")
        if order.status != "pending":
            raise HTTPException(status_code=409, detail="该订单已支付或已关闭")

        base_url = _resolve_base_url(request, settings.app_base_url)
        notify_url = settings.alipay_notify_url or f"{base_url}/api/pay/alipay/notify"
        return_url = settings.alipay_return_url or f"{base_url}/?pay_return=1"
        form = alipay.build_page_pay(
            out_trade_no=order.out_trade_no,
            total_amount_yuan=order.amount_yuan,
            subject=order.subject,
            notify_url=notify_url,
            return_url=return_url,
        )
        return HTMLResponse(
            content=render_auto_submit_html(form),
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/pay/orders/{out_trade_no}")
    async def get_order_status(out_trade_no: str, request: Request, sync: bool = True):
        if not settings.billing_enabled or store is None:
            raise HTTPException(status_code=400, detail="当前未启用在线收款")
        order = store.get_order(out_trade_no.strip())
        if order is None:
            raise HTTPException(status_code=404, detail="订单不存在")

        query_state = order.status
        query_detail = ""
        if sync and order.status == "pending" and not order.granted and alipay.ready:
            res = await alipay.query_trade(order.out_trade_no)
            query_state = res.state
            query_detail = res.detail
            if res.ok and res.state == "paid" and res.total_amount_fen is not None:
                fulfill = store.fulfill_paid_order(
                    order.out_trade_no,
                    trade_no=res.trade_no,
                    amount_fen=res.total_amount_fen,
                    source="query",
                    buyer_logon_id=res.buyer_logon_id,
                    raw_payload=res.raw_json,
                )
                if fulfill.ok and fulfill.order is not None:
                    order = fulfill.order
                    if fulfill.newly_granted:
                        log.info(
                            "order %s reconciled via trade.query trade_no=%s +%d credits",
                            order.out_trade_no,
                            order.trade_no,
                            order.credits,
                        )
                elif fulfill.reason == "amount_mismatch":
                    log.warning(
                        "order %s query amount mismatch: expected=%d got=%d",
                        order.out_trade_no,
                        order.amount_fen,
                        res.total_amount_fen,
                    )
                    query_state = "error"
                    query_detail = "订单金额校验不一致，请联系管理员核对"
            elif res.ok and res.state == "closed":
                store.mark_order_closed(order.out_trade_no, raw_payload=res.raw_json)
                order = store.get_order(order.out_trade_no) or order

        caller_id = _peek_account_id(request)
        owned = caller_id == order.account_id
        account = store.get_account(order.account_id) if owned else None
        return {
            "order": order.public(include_private=owned),
            "owned": owned,
            "account_credits": account.credits if account is not None else None,
            "query_state": query_state,
            "query_detail": query_detail,
        }

    @app.post("/api/pay/alipay/notify")
    async def alipay_notify(request: Request):
        """Alipay async payment webhook. Always returns literal 'success' or 'fail'."""
        if store is None or not alipay.ready:
            return PlainTextResponse("fail")

        raw_body = await request.body()
        if not raw_body:
            return PlainTextResponse("fail")

        params = _parse_alipay_form_body(raw_body)
        if not alipay.verify_notify(params):
            log.warning("alipay notify rejected: invalid signature out_trade_no=%s", params.get("out_trade_no", ""))
            return PlainTextResponse("fail")

        if (params.get("app_id") or "").strip() != alipay.app_id:
            log.warning("alipay notify rejected: app_id mismatch got=%s", params.get("app_id", ""))
            return PlainTextResponse("fail")

        if alipay.seller_id and (params.get("seller_id") or "").strip() != alipay.seller_id:
            log.warning("alipay notify rejected: seller_id mismatch")
            return PlainTextResponse("fail")

        out_trade_no = (params.get("out_trade_no") or "").strip()
        if not out_trade_no:
            return PlainTextResponse("fail")
        order = store.get_order(out_trade_no)
        if order is None:
            log.warning("alipay notify rejected: unknown out_trade_no=%s", out_trade_no)
            return PlainTextResponse("fail")

        amount_fen = parse_yuan_to_fen(params.get("total_amount"))
        if amount_fen is None or amount_fen != order.amount_fen:
            log.warning(
                "alipay notify rejected: amount mismatch out_trade_no=%s expected=%d got=%s",
                out_trade_no,
                order.amount_fen,
                params.get("total_amount"),
            )
            return PlainTextResponse("fail")

        trade_status = (params.get("trade_status") or "").strip().upper()
        trade_no = (params.get("trade_no") or "").strip()
        buyer_logon_id = (params.get("buyer_logon_id") or "").strip()
        safe_payload = json.dumps(
            {k: v for k, v in params.items() if k != "sign"},
            ensure_ascii=False,
        )

        if trade_status in ("TRADE_SUCCESS", "TRADE_FINISHED"):
            if not trade_no:
                return PlainTextResponse("fail")
            res = store.fulfill_paid_order(
                out_trade_no,
                trade_no=trade_no,
                amount_fen=amount_fen,
                source="notify",
                buyer_logon_id=buyer_logon_id,
                raw_payload=safe_payload,
            )
            if not res.ok:
                return PlainTextResponse("fail")
            if res.newly_granted:
                log.info(
                    "order %s fulfilled via notify trade_no=%s +%d credits",
                    out_trade_no,
                    trade_no,
                    order.credits,
                )
            return PlainTextResponse("success")

        if trade_status == "TRADE_CLOSED":
            store.mark_order_closed(out_trade_no, raw_payload=safe_payload)
            return PlainTextResponse("success")

        if trade_status == "WAIT_BUYER_PAY":
            return PlainTextResponse("success")

        log.warning("alipay notify rejected: unexpected trade_status=%s out_trade_no=%s", trade_status, out_trade_no)
        return PlainTextResponse("fail")

    # ------------------------------------------------------------ image editing
    @app.post("/api/edit")
    async def submit_edit(
        request: Request,
        response: Response,
        image: UploadFile = File(...),
        prompt: str = Form(...),
        seed: int | None = Form(None),
        engine: str | None = Form(None),
        model: str | None = Form(None),
        has_face: bool = Form(False),
        refs: list[UploadFile] = File(default=[]),
        base_label: str = Form(""),
        ref_labels: str = Form(""),
    ):
        prompt = prompt.strip()
        if not prompt:
            raise HTTPException(status_code=400, detail="请输入修改指令")
        if len(prompt) > MAX_PROMPT_CHARS:
            raise HTTPException(status_code=400, detail=f"指令太长（最多 {MAX_PROMPT_CHARS} 字）")
        chosen_engine = (engine or default_engine_id).strip().lower()
        if chosen_engine not in engines:
            raise HTTPException(status_code=400, detail=f"未知的改图模型引擎：{chosen_engine}")
        data = await image.read(settings.max_upload_mb * 1024 * 1024 + 1)
        if len(data) > settings.max_upload_mb * 1024 * 1024:
            raise HTTPException(status_code=413, detail=f"图片超过 {settings.max_upload_mb} MB")
        img = decode_image(data, settings.max_side)
        max_refs = engine_info(engines[chosen_engine])["max_refs"]
        if len(refs) > max_refs:
            detail = f"这个引擎最多能带 {max_refs} 张参考图" if max_refs else "这个引擎不支持参考图，只能基于一张照片改"
            raise HTTPException(status_code=400, detail=detail)
        ref_images = []
        for ref in refs:
            ref_data = await ref.read(settings.max_upload_mb * 1024 * 1024 + 1)
            if len(ref_data) > settings.max_upload_mb * 1024 * 1024:
                raise HTTPException(status_code=413, detail=f"参考图超过 {settings.max_upload_mb} MB")
            ref_images.append(decode_image(ref_data, settings.max_side))
        labels = [s.strip()[:8] for s in ref_labels.split(",") if s.strip()]
        labels = (labels + [str(i) for i in range(len(labels) + 2, len(ref_images) + 2)])[: len(ref_images)]
        if seed is None or seed < 0:
            seed = random.randint(0, 2**31 - 1)
        full_prompt = with_identity_guard(with_references(prompt, base_label.strip()[:8], labels), has_face)

        job_id = uuid.uuid4().hex
        account_id = ""
        charged = False
        remaining: int | None = None
        if settings.billing_enabled and store is not None:
            account = _current_account(request, response)
            account_id = account.id
            ok, remaining = store.consume_credit(account_id, job_id, 1)
            if not ok:
                raise HTTPException(
                    status_code=402,
                    detail="AI 改图次数不足，请先通过支付宝购买次数包（单次 ¥0.99 起）",
                )
            charged = True

        try:
            job = jobs.submit(
                img,
                full_prompt,
                seed,
                engine=chosen_engine,
                model=model,
                refs=ref_images,
                job_id=job_id,
                account_id=account_id,
                charged=charged,
            )
        except Exception:
            if charged and store is not None and account_id:
                store.refund_credit(account_id, job_id, 1)
            raise

        payload = jobs.public(job)
        if remaining is not None:
            payload["remaining_credits"] = remaining
        return payload

    @app.post("/api/suggest")
    async def suggest(image: UploadFile = File(...)):
        data = await image.read(settings.max_upload_mb * 1024 * 1024 + 1)
        if len(data) > settings.max_upload_mb * 1024 * 1024:
            raise HTTPException(status_code=413, detail=f"图片超过 {settings.max_upload_mb} MB")
        return await suggester.suggest(decode_image(data, 1024))

    @app.get("/api/jobs/{job_id}")
    async def job_status(job_id: str):
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="任务不存在（后端可能重启过）")
        return jobs.public(job)

    @app.get("/api/jobs/{job_id}/result")
    async def job_result(job_id: str):
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        if job.status != "done" or job.result_png is None:
            raise HTTPException(status_code=409, detail="结果还没生成")
        return Response(content=job.result_png, media_type="image/png", headers={"Cache-Control": "no-store"})

    # Serve the built frontend (npm run build) from the same port when it exists.
    if settings.frontend_dist.is_dir() and (settings.frontend_dist / "index.html").is_file():
        app.mount("/", StaticFiles(directory=settings.frontend_dist, html=True), name="frontend")

    return app


def create_test_app(**overrides) -> FastAPI:
    overrides.setdefault("extra_engines", ())
    overrides.setdefault("billing_enabled", False)
    return create_app(replace(load_settings(), **overrides))


app = create_app()
