"""Referral system core: storage, access checks, counting and cancellation.

Lives outside plugins/ on purpose: plugin modules are re-executed by the
loader in bot.py, so shared helpers placed there would register handlers twice.
"""
import asyncio
import datetime
import logging
from urllib.parse import quote_plus

from motor.motor_asyncio import AsyncIOMotorClient
from pyrogram import enums
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton

from info import OTHER_DB_URI, ADMINS
from database.users_chats_db import db as users_db

logger = logging.getLogger(__name__)

_db = AsyncIOMotorClient(OTHER_DB_URI)["referral_system"]
config_col = _db["config"]
listed_col = _db["listed_users"]
access_col = _db["access"]
refs_col = _db["referrals"]

REFERRAL_DAYS = 30
DEFAULT_DAYS = REFERRAL_DAYS
CHECK_AFTER_SECONDS = 3600   # cancellation is checked 1 hour after a referral counts
CHECK_EVERY_SECONDS = 300    # background loop interval

MEMBER_STATUSES = (
    enums.ChatMemberStatus.MEMBER,
    enums.ChatMemberStatus.ADMINISTRATOR,
    enums.ChatMemberStatus.OWNER,
)
_loop_task = None


def utcnow():
    return datetime.datetime.utcnow()


def ensure_loop(client):
    """Start the cancellation loop once, the first time a handler runs."""
    global _loop_task
    if _loop_task is None or _loop_task.done():
        _loop_task = asyncio.get_running_loop().create_task(_cancel_loop(client))


async def notify(client, uid, text):
    try:
        await client.send_message(uid, text)
    except Exception:
        pass  # user never started the bot or blocked it


# ---------- config & groups ----------

async def get_config():
    doc = await config_col.find_one({"_id": "global"}) or {}
    return {
        "days": doc.get("days", DEFAULT_DAYS),
        "cap": doc.get("cap", 0),
        "groups": doc.get("groups", []),
        "enabled": doc.get("enabled", False),
    }


async def set_config(**fields):
    await config_col.update_one({"_id": "global"}, {"$set": fields}, upsert=True)


async def add_group(client, chat_id):
    try:
        me = await client.get_chat_member(chat_id, client.me.id)
    except Exception:
        raise ValueError("বট ঐ গ্রুপের সদস্য নয়। আগে বটকে গ্রুপে অ্যাডমিন করুন।")
    if me.status not in (enums.ChatMemberStatus.ADMINISTRATOR, enums.ChatMemberStatus.OWNER):
        raise ValueError("বটকে ঐ গ্রুপে অ্যাডমিন করুন।")
    chat = await client.get_chat(chat_id)
    if chat.username:
        link = f"https://t.me/{chat.username}"
    else:
        link = await client.export_chat_invite_link(chat_id)
    cfg = await get_config()
    groups = [g for g in cfg["groups"] if g["id"] != chat_id]
    groups.append({"id": chat_id, "title": chat.title, "link": link})
    await set_config(groups=groups)
    return chat.title


async def remove_group(chat_id):
    cfg = await get_config()
    groups = [g for g in cfg["groups"] if g["id"] != chat_id]
    await set_config(groups=groups)
    return len(groups) != len(cfg["groups"])


async def missing_groups(client, uid):
    cfg = await get_config()
    missing = []
    for g in cfg["groups"]:
        try:
            m = await client.get_chat_member(g["id"], uid)
            if m.status not in MEMBER_STATUSES:
                missing.append(g)
        except Exception:
            missing.append(g)
    return missing


def missing_text(missing):
    names = "\n".join(f"• {g['title']}" for g in missing)
    text = f"রেফার গণ্য হতে নিচের গ্রুপগুলোতে যোগ দিন:\n{names}\n\nযোগ দেওয়ার পর নিচের বাটনে চাপুন।"
    rows = [[InlineKeyboardButton(g["title"][:40], url=g["link"])] for g in missing if g.get("link")]
    rows.append([InlineKeyboardButton("✅ যাচাই করুন", callback_data="rfl_verify")])
    return text, InlineKeyboardMarkup(rows)


# ---------- listed users & settings ----------

async def get_listed(uid):
    return await listed_col.find_one({"_id": uid})


async def list_user(uid, name=""):
    setter = {"name": name} if name else {}
    update = {"$setOnInsert": {"days": None, "cap": None}}
    if setter:
        update["$set"] = setter
    await listed_col.update_one({"_id": uid}, update, upsert=True)


async def unlist_user(uid):
    res = await listed_col.delete_one({"_id": uid})
    return res.deleted_count > 0


async def is_enabled():
    return (await get_config())["enabled"]


async def toggle_enabled():
    new = not await is_enabled()
    await set_config(enabled=new)
    return new


async def get_personal(uid):
    """তালিকায় ব্যক্তিগত সেটিং: 'on', 'off' অথবা None (সেট নেই)।"""
    doc = await listed_col.find_one({"_id": uid})
    return doc.get("mode") if doc else None


async def cycle_personal(uid):
    """সেট নেই -> অন -> অফ -> সেট নেই। নতুন অবস্থা ফেরত দেয়।"""
    nxt = {None: "on", "on": "off", "off": None}[await get_personal(uid)]
    if nxt is None:
        await listed_col.update_one({"_id": uid}, {"$unset": {"mode": ""}}, upsert=True)
    else:
        await listed_col.update_one({"_id": uid}, {"$set": {"mode": nxt}}, upsert=True)
    return nxt


async def user_settings(uid):
    return REFERRAL_DAYS, 0


async def users_total():
    return await users_db.total_users_count()


async def users_page(page, size):
    cur = users_db.col.find({}, {"id": 1, "name": 1}).sort("id", 1).skip(page * size).limit(size)
    return await cur.to_list(length=size)


async def referral_count(uid):
    return await refs_col.count_documents({"referrer": uid, "status": {"$in": ["counted", "final"]}})


# ---------- access / expiry ----------

async def get_expiry(uid):
    doc = await access_col.find_one({"_id": uid})
    return doc.get("expiry") if doc else None


async def has_access(uid):
    exp = await get_expiry(uid)
    return bool(exp and exp > utcnow())


async def add_time(uid, days):
    exp = await get_expiry(uid)
    base = exp if exp and exp > utcnow() else utcnow()
    new = base + datetime.timedelta(days=days)
    await access_col.update_one({"_id": uid}, {"$set": {"expiry": new}}, upsert=True)


async def remove_time(uid, days):
    exp = await get_expiry(uid)
    if not exp or not days:
        return
    new = max(exp - datetime.timedelta(days=days), utcnow())
    await access_col.update_one({"_id": uid}, {"$set": {"expiry": new}}, upsert=True)


def format_left(exp):
    if not exp:
        return "নেই"
    secs = int((exp - utcnow()).total_seconds())
    if secs <= 0:
        return "নেই"
    days, rem = divmod(secs, 86400)
    return f"{days} দিন {rem // 3600} ঘণ্টা"


# ---------- file-request gate ----------

async def referral_gate(client, uid):
    """Return (allowed, text, markup).

    ব্যক্তিগত অন -> সবসময় ফাইল।
    ব্যক্তিগত অফ -> রেফার লাগবে।
    সেট নেই -> সাধারণ টগল অন হলে ফাইল, অফ হলে রেফার লাগবে।
    """
    ensure_loop(client)
    if uid in ADMINS:
        return True, None, None
    mode = await get_personal(uid)
    if mode == "on":
        return True, None, None
    if mode is None and await is_enabled():
        return True, None, None
    if await has_access(uid):
        return True, None, None
    link = f"https://t.me/{client.me.username}?start=rfl_{uid}"
    text = (
        "আপনার প্রিমিয়াম নেই। ফাইল পেতে একজন বন্ধুকে রেফার করুন।\n"
        f"আপনার রেফার লিংক: {link}\n"
        f"একজন যুক্ত হলে আপনি {REFERRAL_DAYS} দিনের প্রিমিয়াম পাবেন।"
    )
    markup = InlineKeyboardMarkup([[
        InlineKeyboardButton("📤 শেয়ার করুন", url=f"https://t.me/share/url?url={quote_plus(link)}")
    ]])
    return False, text, markup


# ---------- referral flow ----------

async def count_referral(client, referrer_id, new_uid, new_name):
    days, cap = await user_settings(referrer_id)
    done = await referral_count(referrer_id)
    give = days if (cap == 0 or done < cap) else 0
    await refs_col.update_one(
        {"_id": new_uid},
        {"$set": {"referrer": referrer_id, "name": new_name, "status": "counted",
                  "counted_at": utcnow(), "days": give}},
        upsert=True,
    )
    if give:
        await add_time(referrer_id, give)
    if give:
        ref_text = f"👤 {new_name} আপনার রেফার লিংকে যুক্ত হয়েছে।\nমেয়াদ যোগ হয়েছে: {give} দিন"
    else:
        ref_text = f"👤 {new_name} আপনার রেফার লিংকে যুক্ত হয়েছে।"
    await notify(client, referrer_id, ref_text)


async def process_referral_start(client, message, referrer_id, was_new):
    """Handle /start rfl_<referrer_id>. Always replies, so the caller should return."""
    ensure_loop(client)
    uid = message.from_user.id
    name = message.from_user.first_name or ""

    ref = await refs_col.find_one({"_id": uid})
    if ref and ref.get("status") == "pending":
        text, markup = await verify_pending(client, uid, name)
        return await message.reply(text, reply_markup=markup)

    if not referrer_id or referrer_id == uid or not was_new:
        return await message.reply("এই রেফার লিংক দিয়ে নতুন রেফার গণ্য হবে না।")
    if ref:
        return await message.reply("আপনি আগেই এই রেফার সিস্টেমে যুক্ত আছেন।")

    missing = await missing_groups(client, uid)
    if missing:
        await refs_col.insert_one({"_id": uid, "referrer": referrer_id, "name": name, "status": "pending"})
        text, markup = missing_text(missing)
        return await message.reply(text, reply_markup=markup)

    await count_referral(client, referrer_id, uid, name)
    await message.reply("✅ আপনার রেফার গণ্য হয়েছে।")


async def verify_pending(client, uid, name):
    ref = await refs_col.find_one({"_id": uid})
    if not ref or ref.get("status") != "pending":
        return "এখন যাচাই করার মতো কোনো রেফার নেই।", None
    missing = await missing_groups(client, uid)
    if missing:
        return missing_text(missing)
    await count_referral(client, ref["referrer"], uid, name or ref.get("name", ""))
    return "✅ আপনার রেফার গণ্য হয়েছে।", None


# ---------- 1-hour cancellation check ----------

async def _cancel_loop(client):
    while True:
        try:
            await _check_due(client)
        except Exception as e:
            logger.exception("referral check failed: %s", e)
        await asyncio.sleep(CHECK_EVERY_SECONDS)


async def _check_due(client):
    cutoff = utcnow() - datetime.timedelta(seconds=CHECK_AFTER_SECONDS)
    async for ref in refs_col.find({"status": "counted", "counted_at": {"$lte": cutoff}}):
        uid = ref["_id"]
        referrer = ref["referrer"]
        name = ref.get("name", "ইউজার")
        days = ref.get("days", 0)
        if await missing_groups(client, uid):
            await remove_time(referrer, days)
            await refs_col.update_one({"_id": uid}, {"$set": {"status": "cancelled"}})
            await notify(client, referrer,
                         f"⚠️ {name} তালিকাভুক্ত গ্রুপ ছেড়েছেন, তাই রেফার বাতিল হয়েছে। {days} দিন মেয়াদ থেকে কাটা হয়েছে।")
            await notify(client, uid,
                         "⚠️ তালিকাভুক্ত গ্রুপ ছাড়ায় রেফার বাতিল হয়েছে। সব গ্রুপে আবার যোগ দিন।")
        else:
            await refs_col.update_one({"_id": uid}, {"$set": {"status": "final"}})
