#!/usr/bin/env python3
"""Inspect latest orders on the server and cross-verify via live `alipay.trade.query`.

Never prints any private keys or secrets. Run from the repo root on Azure:
  backend/.venv/bin/python deploy/check-order.py [OUT_TRADE_NO]
"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.alipay import AlipayClient, load_key_text  # noqa: E402
from app.billing import BillingStore  # noqa: E402
from app.config import load_settings  # noqa: E402


async def main() -> None:
    settings = load_settings()
    target = sys.argv[1].strip() if len(sys.argv) > 1 else ""
    db = settings.billing_db_path
    if not db.is_file():
        print(f"Database not found: {db}")
        sys.exit(1)

    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    if target:
        rows = conn.execute("SELECT * FROM orders WHERE out_trade_no = ?", (target,)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM orders ORDER BY created_at DESC LIMIT 5").fetchall()
    conn.close()

    if not rows:
        print("No matching orders found.")
        return

    print(f"DB: {db} | gateway={'SANDBOX' if settings.alipay_sandbox else 'PRODUCTION'}")
    print("-" * 72)
    for r in rows:
        print(
            f"out_trade_no : {r['out_trade_no']}\n"
            f"  pack/amount: {r['pack_id']} ({r['credits']} 次)  ¥{r['amount_yuan']}\n"
            f"  status     : {r['status']}  granted={bool(r['granted'])}  source={r['paid_source']}\n"
            f"  trade_no   : {r['trade_no'] or '(none)'}"
        )
        store = BillingStore(db)
        acc = store.get_account(r["account_id"])
        store.close()
        if acc:
            print(
                f"  account    : credits={acc.credits} purchased={acc.total_purchased} used={acc.total_used}"
            )
    print("-" * 72)

    check_no = target or rows[0]["out_trade_no"]
    client = AlipayClient(
        app_id=settings.alipay_app_id,
        private_key_pem=load_key_text(settings.alipay_private_key, settings.alipay_private_key_file),
        alipay_public_key_pem=load_key_text(settings.alipay_public_key, settings.alipay_public_key_file),
        key_type=settings.alipay_key_type,
        gateway=settings.alipay_gateway,
        sandbox=settings.alipay_sandbox,
        seller_id=settings.alipay_seller_id,
    )
    if not client.ready:
        print(f"Alipay client not ready: {client.detail}")
        return

    await client.startup()
    try:
        res = await client.query_trade(check_no)
    finally:
        await client.shutdown()

    print(f"Live alipay.trade.query({check_no}):")
    print(f"  ok={res.ok} state={res.state} trade_status={res.trade_status}")
    print(f"  total_amount_fen={res.total_amount_fen} detail={res.detail}")
    print(f"  trade_no (支付宝交易号): {res.trade_no or '(none)'}")
    if res.trade_no:
        print(f"  trade_no length: {len(res.trade_no)} 位")


if __name__ == "__main__":
    asyncio.run(main())
