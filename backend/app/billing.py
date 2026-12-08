"""SQLite-backed credit accounts, server-priced packs, and atomic idempotent order fulfillment.

All credit grants, deductions, and refunds run inside explicit `BEGIN IMMEDIATE`
SQLite transactions guarded by `UNIQUE(reason, ref_id)` ledger constraints so the
same Alipay order can never grant credits twice even under concurrent notify + poll.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .alipay import SHANGHAI_TZ

MAX_ORDER_AMOUNT_FEN = 5000  # Single transaction <= ¥50.00 (PAYATHON rule)
COOKIE_NAME = "aipitu_uid"
COOKIE_MAX_AGE = 180 * 24 * 3600  # 180 days
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # omits 0/O/1/I


@dataclass(frozen=True)
class CreditPack:
    id: str
    name: str
    subtitle: str
    credits: int
    amount_fen: int
    badge: str = ""

    @property
    def amount_yuan(self) -> str:
        return f"{self.amount_fen / 100:.2f}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "subtitle": self.subtitle,
            "credits": self.credits,
            "amount_fen": self.amount_fen,
            "amount_yuan": self.amount_yuan,
            "unit_yuan": f"{(self.amount_fen / self.credits) / 100:.2f}",
            "badge": self.badge,
        }


# Server-side hardcoded price table (every pack strictly <= ¥50.00).
CREDIT_PACKS: tuple[CreditPack, ...] = (
    CreditPack("pack_1", "单次体验", "随拍随改 · 首次尝鲜", 1, 99, badge="体验"),
    CreditPack("pack_6", "轻享 6 次", "日常人像换背景与换装", 6, 490),
    CreditPack("pack_15", "常用 15 次", "多版本精修 · 约 ¥0.66/次", 15, 990, badge="推荐"),
    CreditPack("pack_50", "创作 50 次", "批量出片 · 约 ¥0.60/次", 50, 2990),
)
PACK_BY_ID: dict[str, CreditPack] = {p.id: p for p in CREDIT_PACKS}

for _p in CREDIT_PACKS:
    assert 0 < _p.amount_fen <= MAX_ORDER_AMOUNT_FEN, f"Pack {_p.id} exceeds ¥50 limit"


def _make_recovery_code() -> str:
    part1 = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(4))
    part2 = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(4))
    return f"AP-{part1}-{part2}"


def normalize_recovery_code(raw: str) -> str:
    chars = "".join(ch for ch in raw.upper().strip() if ch.isalnum())
    if chars.startswith("AP") and len(chars) == 10:
        return f"AP-{chars[2:6]}-{chars[6:10]}"
    if len(chars) == 8:
        return f"AP-{chars[:4]}-{chars[4:]}"
    return raw.upper().strip()


class SessionSigner:
    """HMAC-SHA256 signer for anonymous `aipitu_uid` HttpOnly cookies."""

    def __init__(self, secret: str, fallback_file: Path) -> None:
        raw = secret.strip()
        if not raw:
            fallback_file.parent.mkdir(parents=True, exist_ok=True)
            if fallback_file.is_file():
                raw = fallback_file.read_text(encoding="utf-8").strip()
            if not raw:
                raw = secrets.token_hex(32)
                fallback_file.write_text(raw + "\n", encoding="utf-8")
                try:
                    os.chmod(fallback_file, 0o600)
                except OSError:
                    pass
        self._key = raw.encode("utf-8")

    def sign(self, account_id: str) -> str:
        sig = hmac.new(self._key, account_id.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
        return f"{account_id}.{sig}"

    def verify(self, cookie_value: str | None) -> str | None:
        if not cookie_value or "." not in cookie_value:
            return None
        account_id, sig = cookie_value.rsplit(".", 1)
        if not account_id.startswith("u_") or len(account_id) < 10 or len(sig) != 32:
            return None
        expected = hmac.new(self._key, account_id.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
        if not hmac.compare_digest(sig, expected):
            return None
        return account_id


@dataclass(frozen=True)
class Account:
    id: str
    recovery_code: str
    credits: int
    total_purchased: int
    total_used: int
    created_at: int
    updated_at: int


@dataclass(frozen=True)
class Order:
    out_trade_no: str
    account_id: str
    pack_id: str
    subject: str
    credits: int
    amount_fen: int
    amount_yuan: str
    status: str  # pending | paid | closed | failed
    trade_no: str | None
    buyer_logon_id: str | None
    paid_source: str | None
    granted: bool
    created_at: int
    paid_at: int | None
    updated_at: int

    def public(self, *, include_private: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "out_trade_no": self.out_trade_no,
            "pack_id": self.pack_id,
            "subject": self.subject,
            "credits": self.credits,
            "amount_fen": self.amount_fen,
            "amount_yuan": self.amount_yuan,
            "status": self.status,
            "granted": self.granted,
            "paid_source": self.paid_source,
            "created_at": self.created_at,
            "paid_at": self.paid_at,
        }
        if include_private:
            data["trade_no"] = self.trade_no
        return data


@dataclass(frozen=True)
class FulfillResult:
    ok: bool
    reason: str  # 'granted' | 'already_paid' | 'not_found' | 'amount_mismatch'
    newly_granted: bool = False
    order: Order | None = None
    credits: int | None = None


class BillingStore:
    """Durable SQLite ledger with WAL mode and serialized `BEGIN IMMEDIATE` writes."""

    def __init__(self, db_path: Path, *, free_credits: int = 0) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.free_credits = max(0, int(free_credits))
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.db_path),
            isolation_level=None,  # explicit BEGIN IMMEDIATE / COMMIT / ROLLBACK
            timeout=5.0,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=FULL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS accounts (
                    id TEXT PRIMARY KEY,
                    recovery_code TEXT UNIQUE NOT NULL,
                    credits INTEGER NOT NULL DEFAULT 0 CHECK (credits >= 0),
                    total_purchased INTEGER NOT NULL DEFAULT 0,
                    total_used INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS orders (
                    out_trade_no TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL REFERENCES accounts(id),
                    pack_id TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    credits INTEGER NOT NULL CHECK (credits > 0),
                    amount_fen INTEGER NOT NULL CHECK (amount_fen > 0 AND amount_fen <= 5000),
                    amount_yuan TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('pending', 'paid', 'closed', 'failed')),
                    trade_no TEXT,
                    buyer_logon_id TEXT,
                    paid_source TEXT,
                    granted INTEGER NOT NULL DEFAULT 0 CHECK (granted IN (0, 1)),
                    raw_payload TEXT,
                    created_at INTEGER NOT NULL,
                    paid_at INTEGER,
                    updated_at INTEGER NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_orders_account_created
                    ON orders(account_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS credit_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id TEXT NOT NULL REFERENCES accounts(id),
                    delta INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    ref_id TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    UNIQUE(reason, ref_id)
                );

                CREATE INDEX IF NOT EXISTS idx_ledger_account
                    ON credit_ledger(account_id, id DESC);
                """
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row_to_account(row: sqlite3.Row) -> Account:
        return Account(
            id=row["id"],
            recovery_code=row["recovery_code"],
            credits=int(row["credits"]),
            total_purchased=int(row["total_purchased"]),
            total_used=int(row["total_used"]),
            created_at=int(row["created_at"]),
            updated_at=int(row["updated_at"]),
        )

    @staticmethod
    def _row_to_order(row: sqlite3.Row) -> Order:
        return Order(
            out_trade_no=row["out_trade_no"],
            account_id=row["account_id"],
            pack_id=row["pack_id"],
            subject=row["subject"],
            credits=int(row["credits"]),
            amount_fen=int(row["amount_fen"]),
            amount_yuan=row["amount_yuan"],
            status=row["status"],
            trade_no=row["trade_no"],
            buyer_logon_id=row["buyer_logon_id"],
            paid_source=row["paid_source"],
            granted=bool(row["granted"]),
            created_at=int(row["created_at"]),
            paid_at=int(row["paid_at"]) if row["paid_at"] is not None else None,
            updated_at=int(row["updated_at"]),
        )

    def get_account(self, account_id: str) -> Account | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
            return self._row_to_account(row) if row else None

    def get_or_create_account(self, account_id: str | None = None) -> tuple[Account, bool]:
        """Fetch an existing account or create a brand-new durable anonymous account."""
        with self._lock:
            if account_id:
                existing = self._conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
                if existing:
                    return self._row_to_account(existing), False

            now = int(time.time())
            new_id = f"u_{secrets.token_hex(12)}"
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                for _ in range(8):
                    code = _make_recovery_code()
                    try:
                        self._conn.execute(
                            """
                            INSERT INTO accounts
                                (id, recovery_code, credits, total_purchased, total_used, created_at, updated_at)
                            VALUES (?, ?, ?, 0, 0, ?, ?)
                            """,
                            (new_id, code, self.free_credits, now, now),
                        )
                        if self.free_credits > 0:
                            self._conn.execute(
                                """
                                INSERT INTO credit_ledger (account_id, delta, reason, ref_id, created_at)
                                VALUES (?, ?, 'free_grant', ?, ?)
                                """,
                                (new_id, self.free_credits, new_id, now),
                            )
                        break
                    except sqlite3.IntegrityError:
                        continue
                else:
                    raise RuntimeError("无法生成唯一的找回码")
                row = self._conn.execute("SELECT * FROM accounts WHERE id = ?", (new_id,)).fetchone()
                self._conn.execute("COMMIT")
                assert row is not None
                return self._row_to_account(row), True
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def find_account_by_recovery_code(self, code: str) -> Account | None:
        normalized = normalize_recovery_code(code)
        if len(normalized) < 10:
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM accounts WHERE recovery_code = ?", (normalized,)).fetchone()
            return self._row_to_account(row) if row else None

    def create_order(self, account_id: str, pack_id: str) -> Order:
        """Create a pending server-priced order for `pack_id`."""
        pack = PACK_BY_ID.get(pack_id)
        if pack is None:
            raise KeyError(pack_id)
        now = int(time.time())
        stamp = datetime.now(SHANGHAI_TZ).strftime("%Y%m%d%H%M%S")
        out_trade_no = f"AP{stamp}{secrets.token_hex(4).upper()}"
        subject = f"AI P图 Atelier - {pack.name}"
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    """
                    INSERT INTO orders
                        (out_trade_no, account_id, pack_id, subject, credits, amount_fen, amount_yuan,
                         status, granted, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?, ?)
                    """,
                    (
                        out_trade_no,
                        account_id,
                        pack.id,
                        subject,
                        pack.credits,
                        pack.amount_fen,
                        pack.amount_yuan,
                        now,
                        now,
                    ),
                )
                row = self._conn.execute("SELECT * FROM orders WHERE out_trade_no = ?", (out_trade_no,)).fetchone()
                self._conn.execute("COMMIT")
                assert row is not None
                return self._row_to_order(row)
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def get_order(self, out_trade_no: str) -> Order | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM orders WHERE out_trade_no = ?", (out_trade_no,)).fetchone()
            return self._row_to_order(row) if row else None

    def list_orders(self, account_id: str, *, limit: int = 12) -> list[Order]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM orders WHERE account_id = ? ORDER BY created_at DESC LIMIT ?",
                (account_id, max(1, min(50, limit))),
            ).fetchall()
            return [self._row_to_order(r) for r in rows]

    def fulfill_paid_order(
        self,
        out_trade_no: str,
        *,
        trade_no: str,
        amount_fen: int,
        source: str,
        buyer_logon_id: str = "",
        raw_payload: str = "",
    ) -> FulfillResult:
        """Atomically verify amount, mark order paid, write ledger, and grant credits exactly once."""
        now = int(time.time())
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute("SELECT * FROM orders WHERE out_trade_no = ?", (out_trade_no,)).fetchone()
                if row is None:
                    self._conn.execute("ROLLBACK")
                    return FulfillResult(ok=False, reason="not_found")

                order = self._row_to_order(row)
                if order.amount_fen != amount_fen:
                    self._conn.execute("ROLLBACK")
                    return FulfillResult(ok=False, reason="amount_mismatch", order=order)

                if order.granted:
                    # Idempotent duplicate notification or concurrent poll: never grant again.
                    if trade_no and not order.trade_no:
                        self._conn.execute(
                            "UPDATE orders SET trade_no = ?, updated_at = ? WHERE out_trade_no = ?",
                            (trade_no, now, out_trade_no),
                        )
                    acc = self._conn.execute("SELECT credits FROM accounts WHERE id = ?", (order.account_id,)).fetchone()
                    fresh = self._conn.execute("SELECT * FROM orders WHERE out_trade_no = ?", (out_trade_no,)).fetchone()
                    self._conn.execute("COMMIT")
                    return FulfillResult(
                        ok=True,
                        reason="already_paid",
                        newly_granted=False,
                        order=self._row_to_order(fresh) if fresh else order,
                        credits=int(acc["credits"]) if acc else None,
                    )

                cur = self._conn.execute(
                    """
                    UPDATE orders
                    SET status = 'paid',
                        granted = 1,
                        trade_no = ?,
                        buyer_logon_id = COALESCE(NULLIF(?, ''), buyer_logon_id),
                        paid_source = ?,
                        raw_payload = ?,
                        paid_at = COALESCE(paid_at, ?),
                        updated_at = ?
                    WHERE out_trade_no = ? AND granted = 0
                    """,
                    (trade_no, buyer_logon_id, source, raw_payload[:8000], now, now, out_trade_no),
                )
                if cur.rowcount != 1:
                    self._conn.execute("ROLLBACK")
                    return FulfillResult(ok=False, reason="already_paid", order=order)

                # UNIQUE(reason, ref_id) provides a second hard DB-level idempotency barrier.
                self._conn.execute(
                    """
                    INSERT INTO credit_ledger (account_id, delta, reason, ref_id, created_at)
                    VALUES (?, ?, 'alipay_purchase', ?, ?)
                    """,
                    (order.account_id, order.credits, out_trade_no, now),
                )
                self._conn.execute(
                    """
                    UPDATE accounts
                    SET credits = credits + ?,
                        total_purchased = total_purchased + ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (order.credits, order.credits, now, order.account_id),
                )
                acc = self._conn.execute("SELECT credits FROM accounts WHERE id = ?", (order.account_id,)).fetchone()
                fresh = self._conn.execute("SELECT * FROM orders WHERE out_trade_no = ?", (out_trade_no,)).fetchone()
                self._conn.execute("COMMIT")
                assert fresh is not None and acc is not None
                return FulfillResult(
                    ok=True,
                    reason="granted",
                    newly_granted=True,
                    order=self._row_to_order(fresh),
                    credits=int(acc["credits"]),
                )
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def mark_order_closed(self, out_trade_no: str, *, raw_payload: str = "") -> bool:
        """Mark an unpaid order closed. Never downgrades an already-paid/granted order."""
        now = int(time.time())
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                cur = self._conn.execute(
                    """
                    UPDATE orders
                    SET status = 'closed',
                        raw_payload = COALESCE(NULLIF(?, ''), raw_payload),
                        updated_at = ?
                    WHERE out_trade_no = ? AND status = 'pending' AND granted = 0
                    """,
                    (raw_payload[:8000], now, out_trade_no),
                )
                self._conn.execute("COMMIT")
                return cur.rowcount == 1
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def consume_credit(self, account_id: str, job_id: str, amount: int = 1) -> tuple[bool, int]:
        """Atomically deduct `amount` credits for `job_id`. Returns `(success, remaining_credits)`."""
        now = int(time.time())
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute("SELECT credits FROM accounts WHERE id = ?", (account_id,)).fetchone()
                if row is None:
                    self._conn.execute("ROLLBACK")
                    return False, 0
                bal = int(row["credits"])
                if bal < amount:
                    self._conn.execute("ROLLBACK")
                    return False, bal
                self._conn.execute(
                    """
                    INSERT INTO credit_ledger (account_id, delta, reason, ref_id, created_at)
                    VALUES (?, ?, 'ai_edit', ?, ?)
                    """,
                    (account_id, -amount, job_id, now),
                )
                self._conn.execute(
                    """
                    UPDATE accounts
                    SET credits = credits - ?,
                        total_used = total_used + ?,
                        updated_at = ?
                    WHERE id = ? AND credits >= ?
                    """,
                    (amount, amount, now, account_id, amount),
                )
                fresh = self._conn.execute("SELECT credits FROM accounts WHERE id = ?", (account_id,)).fetchone()
                self._conn.execute("COMMIT")
                return True, int(fresh["credits"]) if fresh else 0
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def refund_credit(self, account_id: str, job_id: str, amount: int = 1) -> bool:
        """Idempotently refund `amount` credits when a charged AI edit job fails."""
        now = int(time.time())
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                charged = self._conn.execute(
                    "SELECT id FROM credit_ledger WHERE account_id = ? AND reason = 'ai_edit' AND ref_id = ?",
                    (account_id, job_id),
                ).fetchone()
                if charged is None:
                    self._conn.execute("ROLLBACK")
                    return False
                try:
                    self._conn.execute(
                        """
                        INSERT INTO credit_ledger (account_id, delta, reason, ref_id, created_at)
                        VALUES (?, ?, 'ai_edit_refund', ?, ?)
                        """,
                        (account_id, amount, job_id, now),
                    )
                except sqlite3.IntegrityError:
                    self._conn.execute("ROLLBACK")
                    return False
                self._conn.execute(
                    """
                    UPDATE accounts
                    SET credits = credits + ?,
                        total_used = MAX(0, total_used - ?),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (amount, amount, now, account_id),
                )
                self._conn.execute("COMMIT")
                return True
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def ledger_entries(self, account_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, delta, reason, ref_id, created_at FROM credit_ledger WHERE account_id = ? ORDER BY id ASC",
                (account_id,),
            ).fetchall()
            return [dict(r) for r in rows]
