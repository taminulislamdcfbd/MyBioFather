# -*- coding: utf-8 -*-
"""
Single-file Telethon Telegram Userbot (SQLite persistent)
Compatible with Termux & Python 3.x (No BotFather / Bot Token required)
"""

import asyncio
import html
import os
import random
import re
import sqlite3
import sys
from collections import deque
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from telethon import Button, TelegramClient, events
from telethon.errors import (
    FloodWaitError,
    PeerIdInvalidError,
    RPCError,
    UserIsBlockedError,
)

# ==============================================================================
# Configuration (API & Admin Info)
# ==============================================================================
API_ID = 39469049
API_HASH = "60cd83b9c9c9a037970e1b15d169d5a1"
SESSION_NAME = "azad_userbot_session"

ADMIN_USERNAME = "@Azadchand"
ADMIN_USERNAME_CLEAN = ADMIN_USERNAME.lstrip("@").lower()
ADMIN_CHAT_ID = 8908925596

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "userbot_data.db")

# Rate-limit / Anti-spam settings
USER_COOLDOWN_SEC = 1.2
BROADCAST_MIN_DELAY = 1.8
BROADCAST_MAX_DELAY = 2.8

# Runtime globals
ME_ID: Optional[int] = None
ME_IS_BOT: bool = False
BOT_SENT_IDS: deque = deque(maxlen=500)
LAST_USER_HIT: Dict[int, float] = {}

# Default service prices (stored & editable in SQLite)
DEFAULT_PRICES: List[Tuple[str, str, str, float]] = [
    # Biometric operators
    ("bio_robi", "bio", "Biometric (রবি)", 180.0),
    ("bio_airtel", "bio", "Biometric (এয়ার্টেল)", 180.0),
    ("bio_gp", "bio", "Biometric (গ্রামীন)", 150.0),
    ("bio_bl", "bio", "Biometric (বাংলালিংক)", 150.0),
    ("bio_teletalk", "bio", "Biometric (টেলিটক)", 180.0),
    # Location
    ("loc_last", "location", "Last Location", 380.0),
    ("loc_pin", "location", "Pin Point Location", 550.0),
    # Call List / CDR
    ("cdr_3m", "cdr", "Call List 3 Month", 550.0),
    ("cdr_6m", "cdr", "Call List 6 Month", 950.0),
    # Single services
    ("server_copy", "single", "Server Copy", 65.0),
    ("nid_to_all", "single", "Nid To All Number", 90.0),
    ("number_disable", "single", "Number Disabled", 250.0),
    ("imei_to_all", "single", "Imei To All Number", 80.0),
    ("sign_copy", "single", "Sign Copy", 350.0),
]

BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

OPERATOR_LABELS = {
    "bio_robi": "রবি",
    "bio_airtel": "এয়ার্টেল",
    "bio_gp": "গ্রামীন",
    "bio_bl": "বাংলালিংক",
    "bio_teletalk": "টেলিটক",
}

SIGN_COPY_FORMATS = [
    "জন্ম সনদ",
    "ভোটার নাম্বার",
    "সিরিয়াল নাম্বার",
    "এনআইডি নাম্বার",
]

ADMIN_COMMANDS = ("add", "ban", "unban", "priceadd", "broadcast", "orders", "stats")


# ==============================================================================
# Helper Functions
# ==============================================================================
def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def normalize_digits(text: str) -> str:
    return str(text or "").translate(BN_DIGITS)


def strip_prefix(text: str) -> str:
    return re.sub(r"^[./!]+", "", text.strip())


def fmt_price(val: float) -> str:
    v = round(float(val), 2)
    return str(int(v)) if v.is_integer() else f"{v:.2f}"


def esc(text: object) -> str:
    return html.escape(str(text if text is not None else ""))


def is_admin(sender_id: Optional[int], username: Optional[str]) -> bool:
    if sender_id == ADMIN_CHAT_ID:
        return True
    if username and username.lstrip("@").lower() == ADMIN_USERNAME_CLEAN:
        return True
    return False


def normalize_bd_phone(raw: str) -> Optional[str]:
    digits = re.sub(r"\D", "", normalize_digits(raw))
    if digits.startswith("8801") and len(digits) == 13:
        digits = digits[2:]
    elif digits.startswith("008801") and len(digits) == 15:
        digits = digits[4:]
    if len(digits) == 11 and digits.startswith("01"):
        return digits
    return None


def detect_bd_operator(phone: str) -> Optional[str]:
    prefix = phone[:3]
    if prefix in ("017", "013"):
        return "bio_gp"
    if prefix == "018":
        return "bio_robi"
    if prefix == "016":
        return "bio_airtel"
    if prefix in ("019", "014"):
        return "bio_bl"
    if prefix == "015":
        return "bio_teletalk"
    return None


def parse_price_change(token: str) -> Optional[Tuple[str, float]]:
    clean = normalize_digits(token.strip()).replace("৳", "").replace("টাকা", "").strip()
    m = re.fullmatch(r"([+-])?(\d+(?:\.\d+)?)", clean)
    if not m:
        return None
    sign = m.group(1)
    amount = float(m.group(2))
    if sign == "+":
        return ("add", amount)
    if sign == "-":
        return ("sub", amount)
    return ("set", amount)


# ==============================================================================
# SQLite Database Layer
# ==============================================================================
def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=20.0)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT DEFAULT '',
                first_name TEXT DEFAULT '',
                balance REAL NOT NULL DEFAULT 0,
                is_banned INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS prices (
                key TEXT PRIMARY KEY,
                section TEXT NOT NULL,
                label TEXT NOT NULL,
                price REAL NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_code TEXT UNIQUE NOT NULL,
                user_id INTEGER NOT NULL,
                username TEXT DEFAULT '',
                service_key TEXT NOT NULL,
                service_name TEXT NOT NULL,
                details TEXT NOT NULL,
                price REAL NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL
            )
            """
        )
        for key, section, label, price in DEFAULT_PRICES:
            conn.execute(
                """
                INSERT OR IGNORE INTO prices (key, section, label, price)
                VALUES (?, ?, ?, ?)
                """,
                (key, section, label, price),
            )
        conn.commit()


def ensure_user(user_id: int, username: str, first_name: str) -> sqlite3.Row:
    uname = (username or "").lstrip("@").strip()
    fname = (first_name or "User").strip()
    ts = now_str()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        if row is None:
            conn.execute(
                """
                INSERT INTO users (user_id, username, first_name, balance, is_banned, created_at, updated_at)
                VALUES (?, ?, ?, 0, 0, ?, ?)
                """,
                (user_id, uname, fname, ts, ts),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        elif row["username"] != uname or row["first_name"] != fname:
            conn.execute(
                "UPDATE users SET username = ?, first_name = ?, updated_at = ? WHERE user_id = ?",
                (uname, fname, ts, user_id),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return row


def get_prices() -> Dict[str, float]:
    with get_conn() as conn:
        rows = conn.execute("SELECT key, price FROM prices").fetchall()
        return {r["key"]: float(r["price"]) for r in rows}


def adjust_user_balance(
    user_id: int, delta: float, username: str = "", first_name: str = ""
) -> Tuple[float, float]:
    ts = now_str()
    with get_conn() as conn:
        row = conn.execute("SELECT balance FROM users WHERE user_id = ?", (user_id,)).fetchone()
        if row is None:
            old_bal = 0.0
            new_bal = max(0.0, round(old_bal + delta, 2))
            conn.execute(
                """
                INSERT INTO users (user_id, username, first_name, balance, is_banned, created_at, updated_at)
                VALUES (?, ?, ?, ?, 0, ?, ?)
                """,
                (user_id, username.lstrip("@"), first_name or "User", new_bal, ts, ts),
            )
        else:
            old_bal = float(row["balance"])
            new_bal = max(0.0, round(old_bal + delta, 2))
            conn.execute(
                "UPDATE users SET balance = ?, updated_at = ? WHERE user_id = ?",
                (new_bal, ts, user_id),
            )
        conn.commit()
        return old_bal, new_bal


def set_user_ban(user_id: int, banned: bool, username: str = "", first_name: str = "") -> None:
    ts = now_str()
    flag = 1 if banned else 0
    with get_conn() as conn:
        row = conn.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,)).fetchone()
        if row is None:
            conn.execute(
                """
                INSERT INTO users (user_id, username, first_name, balance, is_banned, created_at, updated_at)
                VALUES (?, ?, ?, 0, ?, ?, ?)
                """,
                (user_id, username.lstrip("@"), first_name or "User", flag, ts, ts),
            )
        else:
            conn.execute(
                "UPDATE users SET is_banned = ?, updated_at = ? WHERE user_id = ?",
                (flag, ts, user_id),
            )
        conn.commit()


def create_order_atomic(
    user_id: int,
    username: str,
    service_key: str,
    service_name: str,
    details: str,
    cost: float,
) -> Tuple[bool, str, float, str]:
    conn = sqlite3.connect(DB_PATH, timeout=20.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT balance, is_banned FROM users WHERE user_id = ?", (user_id,)).fetchone()
        if row is None:
            conn.execute("ROLLBACK")
            return False, "", 0.0, "ইউজার পাওয়া যায়নি।"
        if int(row["is_banned"]) == 1:
            conn.execute("ROLLBACK")
            return False, "", float(row["balance"]), "আপনি ব্যানড।"
        bal = float(row["balance"])
        if bal + 1e-9 < cost:
            conn.execute("ROLLBACK")
            return False, "", bal, "INSUFFICIENT"
        new_bal = round(bal - cost, 2)
        order_code = f"ORD-{datetime.now().strftime('%m%d%H%M')}-{random.randint(100, 999)}"
        ts = now_str()
        conn.execute(
            "UPDATE users SET balance = ?, updated_at = ? WHERE user_id = ?",
            (new_bal, ts, user_id),
        )
        conn.execute(
            """
            INSERT INTO orders (order_code, user_id, username, service_key, service_name, details, price, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (order_code, user_id, (username or "").lstrip("@"), service_key, service_name, details, cost, ts),
        )
        conn.execute("COMMIT")
        return True, order_code, new_bal, ""
    except Exception as exc:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        return False, "", 0.0, str(exc)
    finally:
        conn.close()


def apply_price_updates(target_keys: List[str], mode: str, amount: float) -> List[Tuple[str, float, float]]:
    changed: List[Tuple[str, float, float]] = []
    with get_conn() as conn:
        for k in target_keys:
            row = conn.execute("SELECT label, price FROM prices WHERE key = ?", (k,)).fetchone()
            if row is None:
                continue
            old_p = float(row["price"])
            if mode == "add":
                new_p = max(0.0, round(old_p + amount, 2))
            elif mode == "sub":
                new_p = max(0.0, round(old_p - amount, 2))
            else:
                new_p = max(0.0, round(amount, 2))
            conn.execute("UPDATE prices SET price = ? WHERE key = ?", (new_p, k))
            changed.append((row["label"], old_p, new_p))
        conn.commit()
    return changed


def get_broadcast_users() -> List[int]:
    with get_conn() as conn:
        rows = conn.execute("SELECT user_id FROM users WHERE is_banned = 0").fetchall()
        return [int(r["user_id"]) for r in rows]


def get_recent_orders(limit: int = 10) -> List[sqlite3.Row]:
    with get_conn() as conn:
        return conn.execute(
            "SELECT * FROM orders ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()


def find_user_in_db(token: str) -> Optional[sqlite3.Row]:
    t = token.strip()
    with get_conn() as conn:
        if re.fullmatch(r"\d+", normalize_digits(t)):
            uid = int(normalize_digits(t))
            return conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
        uname = t.lstrip("@").lower()
        return conn.execute("SELECT * FROM users WHERE LOWER(username) = ?", (uname,)).fetchone()


async def resolve_target_user(
    client: TelegramClient, token: str
) -> Optional[Tuple[int, str, str]]:
    t = token.strip()
    clean_num = normalize_digits(t)
    row = find_user_in_db(t)
    if row is not None:
        return int(row["user_id"]), row["username"] or "", row["first_name"] or "User"

    if re.fullmatch(r"\d+", clean_num):
        uid = int(clean_num)
        try:
            ent = await client.get_entity(uid)
            return int(ent.id), getattr(ent, "username", "") or "", getattr(ent, "first_name", "") or "User"
        except Exception:
            return uid, "", "User"

    uname = t.lstrip("@")
    if uname:
        try:
            ent = await client.get_entity(uname)
            return int(ent.id), getattr(ent, "username", "") or uname, getattr(ent, "first_name", "") or "User"
        except Exception:
            return None
    return None


# ==============================================================================
# Safe Messaging (With Button Fallback & FloodWait Handling)
# ==============================================================================
def build_quick_buttons() -> List[List[object]]:
    """Bot accounts support reply buttons; regular userbots auto-fallback to text menu."""
    return [
        [Button.text("Service", resize=True), Button.text("Price", resize=True)],
        [Button.text("Balance", resize=True), Button.text("Recharge", resize=True)],
        [Button.text("Bio", resize=True), Button.text("Location", resize=True), Button.text("Cdr", resize=True)],
    ]


async def safe_reply(event, text: str, with_menu_buttons: bool = False) -> None:
    kwargs = {"parse_mode": "html", "link_preview": False}
    if with_menu_buttons and ME_IS_BOT:
        kwargs["buttons"] = build_quick_buttons()
    try:
        sent = await event.reply(text, **kwargs)
        if sent is not None:
            BOT_SENT_IDS.append(sent.id)
    except FloodWaitError as e:
        await asyncio.sleep(e.seconds + 2)
        sent = await event.reply(text, parse_mode="html", link_preview=False)
        if sent is not None:
            BOT_SENT_IDS.append(sent.id)
    except RPCError:
        try:
            sent = await event.reply(text, parse_mode="html", link_preview=False)
            if sent is not None:
                BOT_SENT_IDS.append(sent.id)
        except Exception:
            pass


async def safe_send(client: TelegramClient, target_id: int, text: str) -> Tuple[bool, str]:
    try:
        sent = await client.send_message(target_id, text, parse_mode="html", link_preview=False)
        if sent is not None:
            BOT_SENT_IDS.append(sent.id)
        return True, ""
    except FloodWaitError as e:
        await asyncio.sleep(e.seconds + 2)
        try:
            sent = await client.send_message(target_id, text, parse_mode="html", link_preview=False)
            if sent is not None:
                BOT_SENT_IDS.append(sent.id)
            return True, ""
        except Exception as exc:
            return False, str(exc)
    except (UserIsBlockedError, PeerIdInvalidError) as exc:
        return False, exc.__class__.__name__
    except Exception as exc:
        return False, str(exc)


# ==============================================================================
# Text Formatters (Menus & Sub-menus)
# ==============================================================================
def text_welcome(first_name: str, balance: float, admin: bool) -> str:
    msg = (
        f"আসসালামু আলাইকুম, <b>{esc(first_name)}</b>!\n"
        f"স্বাগতম আমাদের ডিজিটাল সার্ভিস ইউজারবটে।\n\n"
        f"এই বটের মাধ্যমে আপনি সহজেই বিভিন্ন সার্ভিসের দাম দেখতে, "
        f"ব্যালেন্স চেক করতে এবং সরাসরি অর্ডার সাবমিট করতে পারবেন।\n"
        f"আপনার বর্তমান ব্যালেন্স: <b>{fmt_price(balance)} টাকা</b>\n\n"
        f"<b>কুইক মেনু (লিখে পাঠান):</b>\n"
        f"• <code>start</code> — হোম ও বিবরণ\n"
        f"• <code>balance</code> / <code>ব্যালেন্স</code> — ব্যালেন্স দেখুন\n"
        f"• <code>Price</code> / <code>দাম</code> — সব সার্ভিসের দাম\n"
        f"• <code>Service</code> / <code>সার্ভিস</code> — সার্ভিস ও অর্ডার নিয়ম\n"
        f"• <code>Recharge</code> / <code>রিচার্জ</code> — ব্যালেন্স রিচার্জ তথ্য\n\n"
        f"<b>সাব-মেনু দাম দেখতে লিখুন:</b> <code>Bio</code> | <code>Location</code> | <code>Cdr</code>\n"
        f"<i>(ডট/স্ল্যাশ ছাড়া বা সাথে — উভয়ভাবেই কাজ করবে)</i>"
    )
    if admin:
        msg += (
            "\n\n<b>অ্যাডমিন কমান্ড:</b>\n"
            "• <code>add &lt;id/@user&gt; &lt;পরিমাণ&gt;</code>\n"
            "• <code>ban &lt;id/@user&gt;</code> | <code>unban &lt;id/@user&gt;</code>\n"
            "• <code>priceadd &lt;service&gt; [sub] &lt;price/+/-&gt;</code>\n"
            "• <code>broadcast &lt;সবাই/id&gt; &lt;মেসেজ&gt;</code>\n"
            "• <code>orders</code> | <code>stats</code>"
        )
    return msg


def text_bio_prices(p: Dict[str, float]) -> str:
    return (
        "<b>Biometric (Bio) সার্ভিস মূল্য তালিকা:</b>\n\n"
        f"রবি --&gt; {fmt_price(p.get('bio_robi', 0))}\n"
        f"এয়ার্টেল -- {fmt_price(p.get('bio_airtel', 0))}\n"
        f"গ্রামীন --&gt; {fmt_price(p.get('bio_gp', 0))}\n"
        f"বাংলালিংক --&gt; {fmt_price(p.get('bio_bl', 0))}\n"
        f"টেলিটক -- {fmt_price(p.get('bio_teletalk', 0))}\n\n"
        "অর্ডার করতে লিখুন:\n"
        "<code>Bio 017XXXXXXXX</code>"
    )


def text_location_prices(p: Dict[str, float]) -> str:
    return (
        "<b>Location সার্ভিস মূল্য তালিকা:</b>\n\n"
        f"Last Location {fmt_price(p.get('loc_last', 0))}\n"
        f"Pin Point Location {fmt_price(p.get('loc_pin', 0))}\n\n"
        "অর্ডার করতে লিখুন:\n"
        "• <code>llc 017XXXXXXXX</code>\n"
        "• <code>ppl 017XXXXXXXX</code>"
    )


def text_cdr_prices(p: Dict[str, float]) -> str:
    return (
        "<b>Call List / CDR মূল্য তালিকা:</b>\n\n"
        f"Call List 3 Month {fmt_price(p.get('cdr_3m', 0))}\n"
        f"Call List 6 Month {fmt_price(p.get('cdr_6m', 0))}\n\n"
        "অর্ডার করতে লিখুন:\n"
        "• <code>Cdr 017XXXXXXXX &amp; মাস ৩</code>\n"
        "• <code>Cdr 017XXXXXXXX &amp; ৬ মাস</code>"
    )


def text_all_prices(p: Dict[str, float]) -> str:
    return (
        "<b>সকল সার্ভিসের বর্তমান মূল্য তালিকা</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "<b>Biometric:</b>\n"
        f"রবি --&gt; {fmt_price(p.get('bio_robi', 0))}\n"
        f"এয়ার্টেল -- {fmt_price(p.get('bio_airtel', 0))}\n"
        f"গ্রামীন --&gt; {fmt_price(p.get('bio_gp', 0))}\n"
        f"বাংলালিংক --&gt; {fmt_price(p.get('bio_bl', 0))}\n"
        f"টেলিটক -- {fmt_price(p.get('bio_teletalk', 0))}\n\n"
        "<b>Location:</b>\n"
        f"Last Location {fmt_price(p.get('loc_last', 0))}\n"
        f"Pin Point Location {fmt_price(p.get('loc_pin', 0))}\n\n"
        "<b>Call List / CDR:</b>\n"
        f"Call List 3 Month {fmt_price(p.get('cdr_3m', 0))}\n"
        f"Call List 6 Month {fmt_price(p.get('cdr_6m', 0))}\n\n"
        "<b>অন্যান্য সার্ভিস:</b>\n"
        f"Server Copy --&gt; {fmt_price(p.get('server_copy', 0))}\n"
        f"Nid To All Number --&gt; {fmt_price(p.get('nid_to_all', 0))}\n"
        f"Number Disabled --&gt; {fmt_price(p.get('number_disable', 0))}\n"
        f"Imei To All Number --&gt; {fmt_price(p.get('imei_to_all', 0))}\n"
        f"Sign Copy --&gt; {fmt_price(p.get('sign_copy', 0))}\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "অর্ডার ফরম্যাট দেখতে লিখুন: <code>Service</code>"
    )


def text_services_guide() -> str:
    return (
        "<b>সব সার্ভিস ও অর্ডার করার নিয়ম</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "1. <b>Biometric:</b>\n"
        "<code>Bio 017XXXXXXXX</code>\n\n"
        "2. <b>Last Location:</b>\n"
        "<code>llc 017XXXXXXXX</code>\n\n"
        "3. <b>Pin Point Location:</b>\n"
        "<code>ppl 017XXXXXXXX</code>\n\n"
        "4. <b>Server Copy:</b>\n"
        "<code>sv NID-NUMBER &amp; DOB</code>\n\n"
        "5. <b>Call List 3 Month:</b>\n"
        "<code>Cdr 017XXXXXXXX &amp; মাস ৩</code>\n\n"
        "6. <b>Call List 6 Month:</b>\n"
        "<code>Cdr 017XXXXXXXX &amp; ৬ মাস</code>\n\n"
        "7. <b>Nid To All Number:</b>\n"
        "<code>NidToAll NID-NUMBER &amp; DOB</code>\n\n"
        "8. <b>Number Disabled:</b>\n"
        "<code>ND 017XXXXXXXX</code>\n\n"
        "9. <b>Imei To All Number:</b>\n"
        "<code>ITAN IMEI1 IMEI2</code>\n\n"
        "10. <b>Sign Copy:</b>\n"
        "<code>sn DocumentNumber Format</code>\n"
        "<i>Format: জন্ম সনদ, ভোটার নাম্বার, সিরিয়াল নাম্বার, এনআইডি নাম্বার</i>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "সকল দাম দেখতে লিখুন: <code>Price</code>"
    )


# ==============================================================================
# Order Processor
# ==============================================================================
async def place_order(
    event,
    client: TelegramClient,
    user_id: int,
    username: str,
    first_name: str,
    service_key: str,
    service_name: str,
    details: str,
) -> None:
    prices = get_prices()
    cost = float(prices.get(service_key, 0.0))

    ok, order_code, bal_after, err = create_order_atomic(
        user_id=user_id,
        username=username,
        service_key=service_key,
        service_name=service_name,
        details=details,
        cost=cost,
    )

    if not ok:
        if err == "INSUFFICIENT":
            shortage = round(cost - bal_after, 2)
            await safe_reply(
                event,
                f"<b>ব্যালেন্স পর্যাপ্ত নয়!</b>\n\n"
                f"সার্ভিস: <b>{esc(service_name)}</b>\n"
                f"প্রয়োজন: <b>{fmt_price(cost)} টাকা</b>\n"
                f"আপনার ব্যালেন্স: <b>{fmt_price(bal_after)} টাকা</b>\n"
                f"আরও প্রয়োজন: <b>{fmt_price(shortage)} টাকা</b>\n\n"
                f"রিচার্জের জন্য অ্যাডমিনের সাথে যোগাযোগ করুন: {ADMIN_USERNAME}",
            )
            return
        await safe_reply(event, f"অর্ডার প্রসেস করতে সমস্যা হয়েছে: {esc(err)}")
        return

    # Confirm to User
    await safe_reply(
        event,
        f"<b>অর্ডার সফলভাবে গ্রহণ করা হয়েছে!</b>\n\n"
        f"অর্ডার কোড: <code>{esc(order_code)}</code>\n"
        f"সার্ভিস: <b>{esc(service_name)}</b>\n"
        f"তথ্য: <code>{esc(details)}</code>\n"
        f"কাটা হয়েছে: <b>{fmt_price(cost)} টাকা</b>\n"
        f"বর্তমান ব্যালেন্স: <b>{fmt_price(bal_after)} টাকা</b>\n\n"
        f"অ্যাডমিন দ্রুত আপনার অর্ডারটি প্রসেস করবেন।",
    )

    # Notify Admin
    uname_disp = f"@{username}" if username else "N/A"
    admin_msg = (
        f"<b>নতুন অর্ডার এসেছে!</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"অর্ডার কোড: <code>{esc(order_code)}</code>\n"
        f"সার্ভিস: <b>{esc(service_name)}</b>\n"
        f"তথ্য: <code>{esc(details)}</code>\n"
        f"মূল্য: <b>{fmt_price(cost)} টাকা</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"ইউজার: <b>{esc(first_name)}</b> ({esc(uname_disp)})\n"
        f"Chat ID: <code>{user_id}</code>\n"
        f"অবশিষ্ট ব্যালেন্স: <b>{fmt_price(bal_after)} টাকা</b>\n"
        f"সময়: {now_str()}"
    )
    if user_id != ADMIN_CHAT_ID:
        await safe_send(client, ADMIN_CHAT_ID, admin_msg)


# ==============================================================================
# Admin Command: priceadd resolver
# ==============================================================================
PRICE_SECTION_ALIASES: Dict[str, List[str]] = {
    "bio": ["bio_robi", "bio_airtel", "bio_gp", "bio_bl", "bio_teletalk"],
    "biometric": ["bio_robi", "bio_airtel", "bio_gp", "bio_bl", "bio_teletalk"],
    "বায়োমেট্রিক": ["bio_robi", "bio_airtel", "bio_gp", "bio_bl", "bio_teletalk"],
    "location": ["loc_last", "loc_pin"],
    "loc": ["loc_last", "loc_pin"],
    "লোকেশন": ["loc_last", "loc_pin"],
    "cdr": ["cdr_3m", "cdr_6m"],
    "calllist": ["cdr_3m", "cdr_6m"],
    "call": ["cdr_3m", "cdr_6m"],
    "sv": ["server_copy"],
    "server": ["server_copy"],
    "servercopy": ["server_copy"],
    "nidtoall": ["nid_to_all"],
    "nd": ["number_disable"],
    "numberdisable": ["number_disable"],
    "disable": ["number_disable"],
    "itan": ["imei_to_all"],
    "imei": ["imei_to_all"],
    "sn": ["sign_copy"],
    "sign": ["sign_copy"],
    "signcopy": ["sign_copy"],
    "all": [k for k, _, _, _ in DEFAULT_PRICES],
    "সব": [k for k, _, _, _ in DEFAULT_PRICES],
}

PRICE_SUB_ALIASES: Dict[str, Dict[str, str]] = {
    "bio": {
        "robi": "bio_robi",
        "রবি": "bio_robi",
        "airtel": "bio_airtel",
        "এয়ার্টেল": "bio_airtel",
        "এয়ারটেল": "bio_airtel",
        "gp": "bio_gp",
        "grameen": "bio_gp",
        "গ্রামীন": "bio_gp",
        "গ্রামীণ": "bio_gp",
        "bl": "bio_bl",
        "banglalink": "bio_bl",
        "বাংলালিংক": "bio_bl",
        "teletalk": "bio_teletalk",
        "tt": "bio_teletalk",
        "টেলিটক": "bio_teletalk",
    },
    "location": {
        "last": "loc_last",
        "lastlocation": "loc_last",
        "llc": "loc_last",
        "pin": "loc_pin",
        "pinpoint": "loc_pin",
        "pinpointlocation": "loc_pin",
        "ppl": "loc_pin",
    },
    "cdr": {
        "3": "cdr_3m",
        "3m": "cdr_3m",
        "3month": "cdr_3m",
        "৩": "cdr_3m",
        "6": "cdr_6m",
        "6m": "cdr_6m",
        "6month": "cdr_6m",
        "৬": "cdr_6m",
    },
}


def resolve_price_targets(service_tok: str, sub_tok: Optional[str]) -> List[str]:
    s = service_tok.lower().strip()
    if s in ("llc", "lastlocation"):
        return ["loc_last"]
    if s in ("ppl", "pinpoint", "pinpointlocation"):
        return ["loc_pin"]
    if s in PRICE_SECTION_ALIASES:
        base_keys = PRICE_SECTION_ALIASES[s]
        if sub_tok:
            sub_clean = normalize_digits(sub_tok).lower().strip()
            if s in ("bio", "biometric", "বায়োমেট্রিক"):
                found = PRICE_SUB_ALIASES["bio"].get(sub_clean)
                return [found] if found else []
            if s in ("location", "loc", "লোকেশন"):
                found = PRICE_SUB_ALIASES["location"].get(sub_clean)
                return [found] if found else []
            if s in ("cdr", "calllist", "call"):
                found = PRICE_SUB_ALIASES["cdr"].get(sub_clean)
                return [found] if found else []
            return []
        return base_keys
    return []


# ==============================================================================
# Admin Command Handler
# ==============================================================================
async def handle_admin_command(event, client: TelegramClient, cmd_lower: str, body: str) -> bool:
    parts = body.split()
    if not parts:
        return False

    # 1. add <username/id> <amount>
    if cmd_lower == "add":
        if len(parts) < 3:
            await safe_reply(event, "ব্যবহার: <code>add &lt;@username বা chat_id&gt; &lt;পরিমাণ&gt;</code>")
            return True
        target_tok = parts[1]
        amt_str = normalize_digits(parts[2]).replace("৳", "").strip()
        try:
            amount = round(float(amt_str), 2)
        except ValueError:
            await safe_reply(event, "সঠিক পরিমাণ লিখুন। যেমন: <code>add 123456789 500</code>")
            return True
        if amount == 0:
            await safe_reply(event, "পরিমাণ 0 হতে পারবে না।")
            return True
        resolved = await resolve_target_user(client, target_tok)
        if resolved is None:
            await safe_reply(event, f"ইউজার পাওয়া যায়নি: <code>{esc(target_tok)}</code>")
            return True
        uid, uname, fname = resolved
        old_b, new_b = adjust_user_balance(uid, amount, uname, fname)
        uname_disp = f"@{uname}" if uname else str(uid)
        await safe_reply(
            event,
            f"<b>ব্যালেন্স আপডেট সফল!</b>\n"
            f"ইউজার: <b>{esc(fname)}</b> ({esc(uname_disp)})\n"
            f"Chat ID: <code>{uid}</code>\n"
            f"আগের ব্যালেন্স: {fmt_price(old_b)} টাকা\n"
            f"পরিবর্তন: {'+' if amount > 0 else ''}{fmt_price(amount)} টাকা\n"
            f"নতুন ব্যালেন্স: <b>{fmt_price(new_b)} টাকা</b>",
        )
        if amount > 0 and uid != ADMIN_CHAT_ID:
            await safe_send(
                client,
                uid,
                f"আপনার একাউন্টে <b>{fmt_price(amount)} টাকা</b> যোগ করা হয়েছে।\n"
                f"বর্তমান ব্যালেন্স: <b>{fmt_price(new_b)} টাকা</b>",
            )
        return True

    # 2. ban <username/id>
    if cmd_lower == "ban":
        if len(parts) < 2:
            await safe_reply(event, "ব্যবহার: <code>ban &lt;@username বা chat_id&gt;</code>")
            return True
        resolved = await resolve_target_user(client, parts[1])
        if resolved is None:
            await safe_reply(event, f"ইউজার পাওয়া যায়নি: <code>{esc(parts[1])}</code>")
            return True
        uid, uname, fname = resolved
        if is_admin(uid, uname):
            await safe_reply(event, "অ্যাডমিনকে ব্যান করা যাবে না!")
            return True
        set_user_ban(uid, True, uname, fname)
        uname_disp = f"@{uname}" if uname else str(uid)
        await safe_reply(event, f"<b>{esc(fname)}</b> ({esc(uname_disp)} | <code>{uid}</code>) কে ব্যান করা হয়েছে।")
        return True

    # 3. unban <username/id>
    if cmd_lower == "unban":
        if len(parts) < 2:
            await safe_reply(event, "ব্যবহার: <code>unban &lt;@username বা chat_id&gt;</code>")
            return True
        resolved = await resolve_target_user(client, parts[1])
        if resolved is None:
            await safe_reply(event, f"ইউজার পাওয়া যায়নি: <code>{esc(parts[1])}</code>")
            return True
        uid, uname, fname = resolved
        set_user_ban(uid, False, uname, fname)
        uname_disp = f"@{uname}" if uname else str(uid)
        await safe_reply(event, f"<b>{esc(fname)}</b> ({esc(uname_disp)} | <code>{uid}</code>) কে আনব্যান করা হয়েছে।")
        return True

    # 4. priceadd <service> [sub-key] <price/+inc/-dec>
    if cmd_lower == "priceadd":
        if len(parts) < 3:
            await safe_reply(
                event,
                "<b>ব্যবহার:</b>\n"
                "• <code>priceadd bio 180</code> (সব অপারেটর সেট)\n"
                "• <code>priceadd bio robi 200</code> (নির্দিষ্ট অপারেটর)\n"
                "• <code>priceadd bio +20</code> / <code>-10</code>\n"
                "• <code>priceadd location pin point 600</code>\n"
                "• <code>priceadd cdr 3 500</code> | <code>cdr 6 900</code>\n"
                "• <code>priceadd sv 60</code> | <code>nidtoall 90</code> | <code>nd 250</code> | <code>itan 80</code> | <code>sn 350</code>\n"
                "• <code>priceadd all +10</code> (সব সার্ভিস একসাথে)",
            )
            return True
        service_tok = parts[1]
        if len(parts) == 3:
            sub_tok = None
            price_tok = parts[2]
        else:
            sub_tok = "".join(parts[2:-1]).lower()
            price_tok = parts[-1]

        parsed_price = parse_price_change(price_tok)
        if parsed_price is None:
            await safe_reply(event, f"অবৈধ দাম ফরম্যাট: <code>{esc(price_tok)}</code> (যেমন: 150, +20, -10)")
            return True
        mode, amt = parsed_price
        keys = resolve_price_targets(service_tok, sub_tok)
        if not keys:
            await safe_reply(
                event,
                f"সার্ভিস/অপারেটর পাওয়া যায়নি: <code>{esc(service_tok)}</code>"
                + (f" <code>{esc(sub_tok)}</code>" if sub_tok else ""),
            )
            return True
        changes = apply_price_updates(keys, mode, amt)
        lines = [f"• {esc(lbl)}: {fmt_price(old_p)} → <b>{fmt_price(new_p)} টাকা</b>" for lbl, old_p, new_p in changes]
        await safe_reply(event, "<b>দাম আপডেট সম্পন্ন!</b>\n\n" + "\n".join(lines))
        return True

    # 5. broadcast <সবাই/all/user_id/@username> <message>
    if cmd_lower == "broadcast":
        raw_rest = body[len(parts[0]):].strip()
        bc_match = re.match(r"^(\S+)\s+([\s\S]+)$", raw_rest)
        if not bc_match:
            await safe_reply(event, "ব্যবহার: <code>broadcast &lt;সবাই বা user_id/@username&gt; &lt;মেসেজ&gt;</code>")
            return True
        target_tok = bc_match.group(1).strip()
        message_text = bc_match.group(2).strip()
        formatted = f"<b>অ্যাডমিন নোটিশ:</b>\n\n{esc(message_text)}"

        if target_tok.lower() in ("সবাই", "all", "everyone", "সকল"):
            recipients = [uid for uid in get_broadcast_users() if uid != ME_ID]
            if not recipients:
                await safe_reply(event, "ব্রডকাস্ট করার মতো কোনো ইউজার নেই।")
                return True
            await safe_reply(event, f"মোট <b>{len(recipients)} জন</b> ইউজারকে মেসেজ পাঠানো শুরু হয়েছে...")
            ok_count = 0
            fail_count = 0
            for uid in recipients:
                sent_ok, _ = await safe_send(client, uid, formatted)
                if sent_ok:
                    ok_count += 1
                else:
                    fail_count += 1
                await asyncio.sleep(random.uniform(BROADCAST_MIN_DELAY, BROADCAST_MAX_DELAY))
            await safe_reply(
                event,
                f"<b>ব্রডকাস্ট সম্পন্ন!</b>\nসফল: <b>{ok_count}</b> | ব্যর্থ: <b>{fail_count}</b>",
            )
            return True

        resolved = await resolve_target_user(client, target_tok)
        if resolved is None:
            await safe_reply(event, f"ইউজার পাওয়া যায়নি: <code>{esc(target_tok)}</code>")
            return True
        uid, uname, fname = resolved
        sent_ok, err_str = await safe_send(client, uid, formatted)
        if sent_ok:
            await safe_reply(event, f"<b>{esc(fname)}</b> (<code>{uid}</code>)-কে মেসেজ পাঠানো হয়েছে।")
        else:
            await safe_reply(event, f"মেসেজ পাঠানো যায়নি: <code>{esc(err_str)}</code>")
        return True

    # Extra helper: orders
    if cmd_lower == "orders":
        rows = get_recent_orders(10)
        if not rows:
            await safe_reply(event, "এখনো কোনো অর্ডার নেই।")
            return True
        lines = []
        for r in rows:
            lines.append(
                f"• <code>{esc(r['order_code'])}</code> | <b>{esc(r['service_name'])}</b>\n"
                f"  তথ্য: <code>{esc(r['details'])}</code> | {fmt_price(r['price'])}৳ | ID: <code>{r['user_id']}</code>"
            )
        await safe_reply(event, "<b>সর্বশেষ ১০টি অর্ডার:</b>\n\n" + "\n".join(lines))
        return True

    # Extra helper: stats
    if cmd_lower == "stats":
        with get_conn() as conn:
            total_u = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            banned_u = conn.execute("SELECT COUNT(*) FROM users WHERE is_banned = 1").fetchone()[0]
            total_o = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        await safe_reply(
            event,
            f"<b>বট স্ট্যাটাস</b>\n"
            f"মোট ইউজার: <b>{total_u}</b>\n"
            f"ব্যানড ইউজার: <b>{banned_u}</b>\n"
            f"মোট অর্ডার: <b>{total_o}</b>",
        )
        return True

    return False


# ==============================================================================
# Main Event Handler
# ==============================================================================
async def main() -> None:
    global ME_ID, ME_IS_BOT
    init_db()

    client = TelegramClient(SESSION_NAME, API_ID, API_HASH)
    await client.start()

    me = await client.get_me()
    ME_ID = me.id
    ME_IS_BOT = bool(getattr(me, "bot", False))

    print("=========================================")
    print(f"Userbot চালু হয়েছে! Account: {me.first_name} (ID: {me.id})")
    print(f"Admin Chat ID: {ADMIN_CHAT_ID} | Username: {ADMIN_USERNAME}")
    print(f"Database: {DB_PATH}")
    print(f"Button Mode: {'Enabled (Bot)' if ME_IS_BOT else 'Text-Menu Fallback (Userbot)'}")
    print("=========================================")

    @client.on(events.NewMessage())
    async def on_message(event):
        if not event.is_private:
            return
        if event.id in BOT_SENT_IDS:
            return

        raw_text = (event.raw_text or "").strip()
        if not raw_text:
            return

        cleaned = strip_prefix(raw_text)
        if not cleaned:
            return
        parts = cleaned.split()
        cmd = parts[0].lower()
        rest = cleaned[len(parts[0]):].strip()
        full_lower = cleaned.lower().strip()

        # Identify sender safely
        if event.out:
            sender_id = ME_ID
            sender_username = getattr(me, "username", "") or ""
            sender_first_name = getattr(me, "first_name", "") or "Admin"
            if event.chat_id != ME_ID and event.chat_id != ADMIN_CHAT_ID and cmd not in ADMIN_COMMANDS:
                return
        else:
            sender = await event.get_sender()
            if sender is None:
                return
            sender_id = int(sender.id)
            sender_username = getattr(sender, "username", "") or ""
            sender_first_name = getattr(sender, "first_name", "") or "User"

        admin_flag = is_admin(sender_id, sender_username)

        # Auto-register new user with balance 0
        user_row = ensure_user(sender_id, sender_username, sender_first_name)

        # Completely ignore banned non-admin users (zero reply)
        if not admin_flag and int(user_row["is_banned"]) == 1:
            return

        # Anti-spam cooldown for non-admin users
        if not admin_flag:
            now_ts = asyncio.get_running_loop().time()
            last_ts = LAST_USER_HIT.get(sender_id, 0.0)
            if now_ts - last_ts < USER_COOLDOWN_SEC:
                return
            LAST_USER_HIT[sender_id] = now_ts

        # ------------------------------------------------------------------
        # Admin Commands Check
        # ------------------------------------------------------------------
        if cmd in ADMIN_COMMANDS:
            if not admin_flag:
                await safe_reply(event, "এই কমান্ডটি শুধুমাত্র অ্যাডমিনের জন্য।")
                return
            await handle_admin_command(event, client, cmd, cleaned)
            return

        # ------------------------------------------------------------------
        # User Panel Commands (Works with or without . / prefix)
        # ------------------------------------------------------------------
        if cmd in ("start", "menu", "help", "শুরু", "মেনু"):
            await safe_reply(
                event,
                text_welcome(sender_first_name, float(user_row["balance"]), admin_flag),
                with_menu_buttons=True,
            )
            return

        if cmd in ("balance", "bal", "ব্যালেন্স"):
            await safe_reply(
                event,
                f"আপনার বর্তমান ব্যালেন্স: <b>{fmt_price(float(user_row['balance']))} টাকা</b>",
            )
            return

        if cmd in ("price", "prices", "দাম", "প্রাইস"):
            await safe_reply(event, text_all_prices(get_prices()), with_menu_buttons=True)
            return

        if cmd in ("service", "services", "সার্ভিস"):
            await safe_reply(event, text_services_guide(), with_menu_buttons=True)
            return

        if cmd in ("recharge", "রিচার্জ"):
            await safe_reply(
                event,
                f"রিচার্জের জন্য অ্যাডমিনের সাথে যোগাযোগ করুন।\nঅ্যাডমিন: {ADMIN_USERNAME}",
            )
            return

        # ------------------------------------------------------------------
        # Price Sub-menus
        # ------------------------------------------------------------------
        if full_lower in ("bio", "biometric", "বায়োমেট্রিক"):
            await safe_reply(event, text_bio_prices(get_prices()))
            return

        if full_lower in ("location", "লোকেশন"):
            await safe_reply(event, text_location_prices(get_prices()))
            return

        if full_lower in ("call list", "calllist", "cdr", "কল লিস্ট"):
            await safe_reply(event, text_cdr_prices(get_prices()))
            return

        # ------------------------------------------------------------------
        # Order Commands
        # ------------------------------------------------------------------
        # 1. Biometric: Bio <number>
        if cmd == "bio" and rest:
            phone = normalize_bd_phone(rest)
            if not phone:
                await safe_reply(event, "সঠিক ১১ ডিজিটের মোবাইল নাম্বার দিন।\nযেমন: <code>Bio 017XXXXXXXX</code>")
                return
            op_key = detect_bd_operator(phone)
            if not op_key:
                await safe_reply(event, "অপারেটর শনাক্ত করা যায়নি। সঠিক বাংলাদেশি নাম্বার দিন।")
                return
            op_bn = OPERATOR_LABELS[op_key]
            await place_order(
                event, client, sender_id, sender_username, sender_first_name,
                op_key, f"Biometric ({op_bn})", phone,
            )
            return

        # 2. Last Location: llc <number>
        if cmd == "llc":
            if not rest:
                await safe_reply(event, "সঠিক ফরম্যাট: <code>llc 017XXXXXXXX</code>")
                return
            target = normalize_bd_phone(rest) or rest
            await place_order(
                event, client, sender_id, sender_username, sender_first_name,
                "loc_last", "Last Location", target,
            )
            return

        # 3. Pin Point Location: ppl <number>
        if cmd == "ppl":
            if not rest:
                await safe_reply(event, "সঠিক ফরম্যাট: <code>ppl 017XXXXXXXX</code>")
                return
            target = normalize_bd_phone(rest) or rest
            await place_order(
                event, client, sender_id, sender_username, sender_first_name,
                "loc_pin", "Pin Point Location", target,
            )
            return

        # 4. Server Copy: sv <NID-NUMBER & DOB>
        if cmd == "sv":
            if not rest:
                await safe_reply(event, "সঠিক ফরম্যাট: <code>sv NID-NUMBER &amp; DOB</code>")
                return
            await place_order(
                event, client, sender_id, sender_username, sender_first_name,
                "server_copy", "Server Copy", rest,
            )
            return

        # 5 & 6. Call List / CDR: Cdr <number & মাস ৩ / ৬ মাস>
        if cmd == "cdr" and rest:
            norm_rest = normalize_digits(rest).lower()
            has_6 = bool(re.search(r"(?:^|[\s&,-])6(?:\s*(?:m|month|months|মাস))?(?:$|[\s&,-])|6\s*মাস|মাস\s*6", norm_rest))
            has_3 = bool(re.search(r"(?:^|[\s&,-])3(?:\s*(?:m|month|months|মাস))?(?:$|[\s&,-])|3\s*মাস|মাস\s*3", norm_rest))
            if has_6 and not has_3:
                svc_key, svc_name = "cdr_6m", "Call List 6 Month"
            elif has_3 and not has_6:
                svc_key, svc_name = "cdr_3m", "Call List 3 Month"
            else:
                await safe_reply(
                    event,
                    "মাস উল্লেখ করুন:\n"
                    "• <code>Cdr 017XXXXXXXX &amp; মাস ৩</code>\n"
                    "• <code>Cdr 017XXXXXXXX &amp; ৬ মাস</code>",
                )
                return
            await place_order(
                event, client, sender_id, sender_username, sender_first_name,
                svc_key, svc_name, rest,
            )
            return

        # 7. Nid To All Number: NidToAll <NID-NUMBER & DOB>
        if cmd == "nidtoall":
            if not rest:
                await safe_reply(event, "সঠিক ফরম্যাট: <code>NidToAll NID-NUMBER &amp; DOB</code>")
                return
            await place_order(
                event, client, sender_id, sender_username, sender_first_name,
                "nid_to_all", "Nid To All Number", rest,
            )
            return

        # 8. Number Disabled: ND <number>
        if cmd == "nd":
            if not rest:
                await safe_reply(event, "সঠিক ফরম্যাট: <code>ND 017XXXXXXXX</code>")
                return
            target = normalize_bd_phone(rest) or rest
            await place_order(
                event, client, sender_id, sender_username, sender_first_name,
                "number_disable", "Number Disabled", target,
            )
            return

        # 9. Imei To All Number: ITAN <imei1> <imei2>
        if cmd == "itan":
            imeis = [re.sub(r"\D", "", normalize_digits(x)) for x in rest.split()]
            imeis = [x for x in imeis if x]
            if not imeis:
                await safe_reply(event, "সঠিক ফরম্যাট: <code>ITAN IMEI1 IMEI2</code>")
                return
            details = f"IMEI 1: {imeis[0]}" if len(imeis) == 1 else f"IMEI 1: {imeis[0]} | IMEI 2: {imeis[1]}"
            await place_order(
                event, client, sender_id, sender_username, sender_first_name,
                "imei_to_all", "Imei To All Number", details,
            )
            return

        # 10. Sign Copy: sn <Document Number> <Document Format>
        if cmd == "sn":
            sn_parts = rest.split(maxsplit=1)
            if len(sn_parts) < 2:
                await safe_reply(
                    event,
                    "সঠিক ফরম্যাট:\n"
                    "<code>sn &lt;Document Number&gt; &lt;Format&gt;</code>\n"
                    f"Format অপশন: {', '.join(SIGN_COPY_FORMATS)}",
                )
                return
            doc_num, doc_fmt = sn_parts[0].strip(), sn_parts[1].strip()
            await place_order(
                event, client, sender_id, sender_username, sender_first_name,
                "sign_copy", "Sign Copy", f"{doc_num} ({doc_fmt})",
            )
            return

    await client.run_until_disconnected()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nUserbot বন্ধ করা হয়েছে।")
        sys.exit(0)
