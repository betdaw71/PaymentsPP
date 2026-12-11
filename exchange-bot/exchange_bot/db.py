from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import aiosqlite

from exchange_bot.models import Order, User

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    tg_id INTEGER PRIMARY KEY,
    chat_id INTEGER NOT NULL,
    username TEXT,
    referrer_id INTEGER,
    bonus_balance TEXT NOT NULL DEFAULT '0',
    balance TEXT NOT NULL DEFAULT '0',
    step TEXT NOT NULL DEFAULT 'idle',
    draft_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    public_no INTEGER NOT NULL UNIQUE,
    user_id INTEGER NOT NULL,
    side TEXT NOT NULL,
    asset TEXT NOT NULL,
    network TEXT NOT NULL,
    crypto_amount TEXT NOT NULL,
    quote_amount TEXT NOT NULL,
    pay_amount TEXT NOT NULL,
    original_pay_amount TEXT NOT NULL,
    rate TEXT NOT NULL,
    wallet TEXT NOT NULL,
    method_code TEXT,
    method_title TEXT,
    method_kind TEXT,
    provider_code TEXT,
    provider_order_id TEXT,
    upstream_method TEXT,
    bank TEXT,
    recipient TEXT,
    card_number TEXT,
    phone TEXT,
    account TEXT,
    qr_url TEXT,
    payment_url TEXT,
    requisite_method_title TEXT,
    bonus_used TEXT NOT NULL DEFAULT '0',
    status TEXT NOT NULL,
    cancel_reason TEXT,
    expires_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    referral_credited INTEGER NOT NULL DEFAULT 0,
    bonus_refunded INTEGER NOT NULL DEFAULT 0,
    txid TEXT,
    raw_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_orders_provider ON orders(provider_code, provider_order_id);
CREATE INDEX IF NOT EXISTS idx_orders_public ON orders(public_no);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

_ORDER_COLUMNS = {
    "status",
    "cancel_reason",
    "pay_amount",
    "original_pay_amount",
    "provider_code",
    "provider_order_id",
    "upstream_method",
    "bank",
    "recipient",
    "card_number",
    "phone",
    "account",
    "qr_url",
    "payment_url",
    "requisite_method_title",
    "expires_at",
    "referral_credited",
    "bonus_refunded",
    "raw_json",
    "method_code",
    "method_title",
    "method_kind",
    "bonus_used",
    "txid",
}

ACTIVE_STATUSES = ("matching", "awaiting_payment", "user_paid")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat()


class Database:
    def __init__(self, path: str) -> None:
        self.path = path
        self._lock = asyncio.Lock()
        self._conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        path = Path(self.path)
        if path.parent and str(path.parent) not in {"", "."}:
            path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.executescript(SCHEMA)
        await self._ensure_txid_column()
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("database is not connected")
        return self._conn

    async def upsert_user(self, tg_id: int, chat_id: int, username: str | None, now: datetime) -> User:
        async with self._lock:
            row = await self._fetchone("SELECT * FROM users WHERE tg_id = ?", (tg_id,))
            if row is None:
                await self.conn.execute(
                    """
                    INSERT INTO users (tg_id, chat_id, username, step, draft_json, bonus_balance, balance, created_at)
                    VALUES (?, ?, ?, 'idle', '{}', '0', '0', ?)
                    """,
                    (tg_id, chat_id, username, iso(now)),
                )
                await self.conn.commit()
            else:
                await self.conn.execute(
                    "UPDATE users SET chat_id = ?, username = COALESCE(?, username) WHERE tg_id = ?",
                    (chat_id, username, tg_id),
                )
                await self.conn.commit()
            stored = await self._fetchone("SELECT * FROM users WHERE tg_id = ?", (tg_id,))
            return _user(stored)

    async def save_user_state(self, tg_id: int, step: str, draft: dict) -> None:
        async with self._lock:
            await self.conn.execute(
                "UPDATE users SET step = ?, draft_json = ? WHERE tg_id = ?",
                (step, json.dumps(draft, ensure_ascii=False), tg_id),
            )
            await self.conn.commit()

    async def set_referrer(self, tg_id: int, referrer_id: int) -> bool:
        async with self._lock:
            cursor = await self.conn.execute(
                """
                UPDATE users
                SET referrer_id = ?
                WHERE tg_id = ? AND referrer_id IS NULL AND tg_id != ?
                  AND EXISTS (SELECT 1 FROM users WHERE tg_id = ?)
                """,
                (referrer_id, tg_id, referrer_id, referrer_id),
            )
            await self.conn.commit()
            return cursor.rowcount == 1

    async def user_exists(self, tg_id: int) -> bool:
        async with self._lock:
            row = await self._fetchone("SELECT 1 FROM users WHERE tg_id = ?", (tg_id,))
            return row is not None

    async def get_user(self, tg_id: int) -> User | None:
        async with self._lock:
            row = await self._fetchone("SELECT * FROM users WHERE tg_id = ?", (tg_id,))
            return _user(row) if row else None

    async def count_referrals(self, tg_id: int) -> int:
        async with self._lock:
            row = await self._fetchone("SELECT COUNT(*) AS n FROM users WHERE referrer_id = ?", (tg_id,))
            return int(row["n"])

    async def add_bonus(self, tg_id: int, delta: Decimal) -> Decimal:
        async with self._lock:
            row = await self._fetchone("SELECT bonus_balance FROM users WHERE tg_id = ?", (tg_id,))
            current = Decimal(row["bonus_balance"])
            updated = current + delta
            if updated < 0:
                updated = Decimal("0")
            await self.conn.execute(
                "UPDATE users SET bonus_balance = ? WHERE tg_id = ?",
                (str(updated), tg_id),
            )
            await self.conn.commit()
            return updated

    async def next_public_no(self) -> int:
        row = await self._fetchone("SELECT value FROM meta WHERE key = 'next_public_no'")
        if row is None:
            number = 100001
            await self.conn.execute(
                "INSERT INTO meta (key, value) VALUES ('next_public_no', ?)",
                (str(number + 1),),
            )
            return number
        number = int(row["value"])
        await self.conn.execute(
            "UPDATE meta SET value = ? WHERE key = 'next_public_no'",
            (str(number + 1),),
        )
        return number

    async def create_order(self, order: dict, now: datetime) -> Order:
        async with self._lock:
            bonus = Decimal(order["bonus_used"])
            if bonus > 0:
                row = await self._fetchone(
                    "SELECT bonus_balance FROM users WHERE tg_id = ?",
                    (order["user_id"],),
                )
                balance = Decimal(row["bonus_balance"])
                if balance < bonus:
                    raise ValueError("bonus balance is insufficient")
                await self.conn.execute(
                    "UPDATE users SET bonus_balance = ? WHERE tg_id = ?",
                    (str(balance - bonus), order["user_id"]),
                )
            public_no = await self.next_public_no()
            cursor = await self.conn.execute(
                """
                INSERT INTO orders (
                    public_no, user_id, side, asset, network, crypto_amount, quote_amount,
                    pay_amount, original_pay_amount, rate, wallet, method_code, method_title,
                    method_kind, provider_code, upstream_method, bank, bonus_used, status,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    public_no,
                    order["user_id"],
                    order["side"],
                    order["asset"],
                    order["network"],
                    order["crypto_amount"],
                    order["quote_amount"],
                    order["pay_amount"],
                    order["original_pay_amount"],
                    order["rate"],
                    order["wallet"],
                    order.get("method_code"),
                    order.get("method_title"),
                    order.get("method_kind"),
                    order.get("provider_code"),
                    order.get("upstream_method"),
                    order.get("bank"),
                    order["bonus_used"],
                    order["status"],
                    iso(now),
                    iso(now),
                ),
            )
            await self.conn.commit()
            stored = await self._fetchone("SELECT * FROM orders WHERE id = ?", (cursor.lastrowid,))
            return _order(stored)

    async def update_order(self, order_id: int, now: datetime, **fields) -> Order:
        unknown = set(fields) - _ORDER_COLUMNS
        if unknown:
            raise ValueError(f"unknown order fields: {sorted(unknown)}")
        async with self._lock:
            fields = dict(fields)
            fields["updated_at"] = iso(now)
            assignments = ", ".join(f"{key} = ?" for key in fields)
            await self.conn.execute(
                f"UPDATE orders SET {assignments} WHERE id = ?",
                (*fields.values(), order_id),
            )
            await self.conn.commit()
            stored = await self._fetchone("SELECT * FROM orders WHERE id = ?", (order_id,))
            return _order(stored)

    async def get_order(self, order_id: int) -> Order | None:
        async with self._lock:
            row = await self._fetchone("SELECT * FROM orders WHERE id = ?", (order_id,))
            return _order(row) if row else None

    async def get_by_public_no(self, public_no: int) -> Order | None:
        async with self._lock:
            row = await self._fetchone("SELECT * FROM orders WHERE public_no = ?", (public_no,))
            return _order(row) if row else None

    async def get_by_merchant_order_id(self, merchant_order_id: str) -> Order | None:
        if not merchant_order_id.startswith("ex-"):
            return None
        try:
            public_no = int(merchant_order_id.removeprefix("ex-"))
        except ValueError:
            return None
        return await self.get_by_public_no(public_no)

    async def get_by_provider_order(self, provider_code: str, provider_order_id: str) -> Order | None:
        async with self._lock:
            row = await self._fetchone(
                "SELECT * FROM orders WHERE provider_code = ? AND provider_order_id = ?",
                (provider_code, provider_order_id),
            )
            return _order(row) if row else None

    async def active_order(self, user_id: int) -> Order | None:
        async with self._lock:
            placeholders = ", ".join("?" for _ in ACTIVE_STATUSES)
            row = await self._fetchone(
                f"""
                SELECT * FROM orders
                WHERE user_id = ? AND status IN ({placeholders})
                ORDER BY id DESC LIMIT 1
                """,
                (user_id, *ACTIVE_STATUSES),
            )
            return _order(row) if row else None

    async def list_orders(self, user_id: int, limit: int = 10) -> list[Order]:
        async with self._lock:
            cursor = await self.conn.execute(
                "SELECT * FROM orders WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            )
            rows = await cursor.fetchall()
            return [_order(row) for row in rows]

    async def _ensure_txid_column(self) -> None:
        cursor = await self.conn.execute("PRAGMA table_info(orders)")
        columns = {row[1] for row in await cursor.fetchall()}
        if "txid" not in columns:
            await self.conn.execute("ALTER TABLE orders ADD COLUMN txid TEXT")

    async def _fetchone(self, query: str, params: tuple = ()):
        cursor = await self.conn.execute(query, params)
        return await cursor.fetchone()


def _user(row: aiosqlite.Row) -> User:
    return User(
        tg_id=row["tg_id"],
        chat_id=row["chat_id"],
        username=row["username"],
        referrer_id=row["referrer_id"],
        bonus_balance=Decimal(row["bonus_balance"]),
        balance=Decimal(row["balance"]),
        step=row["step"],
        draft=json.loads(row["draft_json"] or "{}"),
        created_at=row["created_at"],
    )


def _order(row: aiosqlite.Row) -> Order:
    return Order(
        id=row["id"],
        public_no=row["public_no"],
        user_id=row["user_id"],
        side=row["side"],
        asset=row["asset"],
        network=row["network"],
        crypto_amount=Decimal(row["crypto_amount"]),
        quote_amount=Decimal(row["quote_amount"]),
        pay_amount=Decimal(row["pay_amount"]),
        original_pay_amount=Decimal(row["original_pay_amount"]),
        rate=Decimal(row["rate"]),
        wallet=row["wallet"],
        method_code=row["method_code"],
        method_title=row["method_title"],
        method_kind=row["method_kind"],
        provider_code=row["provider_code"],
        provider_order_id=row["provider_order_id"],
        upstream_method=row["upstream_method"],
        bank=row["bank"],
        recipient=row["recipient"],
        card_number=row["card_number"],
        phone=row["phone"],
        account=row["account"],
        qr_url=row["qr_url"],
        payment_url=row["payment_url"],
        requisite_method_title=row["requisite_method_title"],
        bonus_used=Decimal(row["bonus_used"]),
        status=row["status"],
        cancel_reason=row["cancel_reason"],
        expires_at=row["expires_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        referral_credited=bool(row["referral_credited"]),
        bonus_refunded=bool(row["bonus_refunded"]),
        txid=row["txid"],
        raw=json.loads(row["raw_json"] or "{}"),
    )
