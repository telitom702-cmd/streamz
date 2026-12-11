"""Referral system handlers: admin menu, user MyRefer, verify button.
Core logic lives in referral_core.py."""
from pyrogram import Client, filters, ContinuePropagation, StopPropagation
from pyrogram.errors import MessageNotModified
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton

import referral_core as rc
from info import ADMINS

PAGE = 10
_pending = {}  # admin_id -> action name waiting for text input

PROMPTS = {
    "add": "ইউজার আইডি পাঠান (অথবা তার মেসেজে রিপ্লাই দিয়ে পাঠান)।",
    "rm": "যে ইউজারকে ডিলিট করবেন তার আইডি পাঠান (অথবা তার মেসেজে রিপ্লাই দিয়ে পাঠান)।",
    "uset": "ইউজার আইডি, দিন ও সীমা পাঠান, যেমন: 123456789 7 0\nসীমা 0 মানে কোনো সীমা নেই।",
    "dset": "ডিফল্ট দিন ও সীমা পাঠান, যেমন: 7 0",
    "gadd": "গ্রুপের আইডি পাঠান (যেমন -1001234567890)। বটকে ঐ গ্রুপে অ্যাডমিন হতে হবে।",
}


def admin_menu_markup():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ ইউজার যোগ", callback_data="rfl_add"),
         InlineKeyboardButton("🗑 ইউজার ডিলিট", callback_data="rfl_rm")],
        [InlineKeyboardButton("📋 তালিকা", callback_data="rfl_list_0")],
        [InlineKeyboardButton("⚙️ ইউজার সেটিং", callback_data="rfl_uset"),
         InlineKeyboardButton("🌐 ডিফল্ট সেটিং", callback_data="rfl_dset")],
        [InlineKeyboardButton("➕ গ্রুপ যোগ", callback_data="rfl_gadd"),
         InlineKeyboardButton("➖ গ্রুপ বাদ", callback_data="rfl_grm")],
        [InlineKeyboardButton("Close", callback_data="rfl_close")],
    ])


def group_remove_markup(groups):
    rows = [[InlineKeyboardButton(f"➖ {g.get('title') or g['id']}"[:60],
                                  callback_data=f"rfl_gdel_{g['id']}")]
            for g in groups]
    rows.append([InlineKeyboardButton("🔙 মেনু", callback_data="rfl_menu")])
    return InlineKeyboardMarkup(rows)


async def fetch_name(client, uid):
    try:
        u = await client.get_users(uid)
        return u.first_name or ""
    except Exception:
        return ""


async def build_list(client, page):
    total = await rc.listed_count()
    docs = await rc.list_page(page, PAGE)
    if not docs:
        text = "রেফার তালিকায় কোনো ইউজার নেই।"
    else:
        lines = []
        for d in docs:
            uid = d["_id"]
            name = d.get("name") or ""
            if not name:
                name = await fetch_name(client, uid)
                if name:
                    await rc.listed_col.update_one({"_id": uid}, {"$set": {"name": name}})
            head = f"• {name or '—'} | {uid}"

            # নিয়ম নেই: শুধু নাম ও আইডি
            if d.get("days") is None:
                lines.append(head)
                continue

            # নিয়ম আছে: বিস্তারিত
            refs_n = await rc.referral_count(uid)
            left = rc.format_left(await rc.get_expiry(uid))
            days, cap = await rc.user_settings(uid)
            lines.append(
                f"{head}\n"
                f"  রেফার: {refs_n} | বাকি: {left}\n"
                f"  প্রতি রেফারে: {days} দিন, সীমা: {cap}"
            )
        text = "📋 রেফার তালিকা\n\n" + "\n".join(lines)

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️", callback_data=f"rfl_list_{page - 1}"))
    if (page + 1) * PAGE < total:
        nav.append(InlineKeyboardButton("➡️", callback_data=f"rfl_list_{page + 1}"))
    rows = [nav] if nav else []
    rows.append([InlineKeyboardButton("🔙 মেনু", callback_data="rfl_menu")])
    return text, InlineKeyboardMarkup(rows)


@Client.on_message(filters.command("referral") & filters.user(ADMINS), group=-1)
async def referral_menu(client, message):
    rc.ensure_loop(client)
    _pending.pop(message.from_user.id, None)
    await message.reply("🔗 রেফার সিস্টেম মেনু", reply_markup=admin_menu_markup())


@Client.on_callback_query(
    filters.user(ADMINS)
    & filters.regex(r"^rfl_(menu|add|rm|list_\d+|uset|dset|gadd|grm|gdel_-?\d+|close)$"),
    group=-1,
)
async def referral_cb(client, query):
    action = query.data[4:]
    uid = query.from_user.id

    if action == "close":
        _pending.pop(uid, None)
        await query.message.delete()
        return await query.answer()

    if action == "menu":
        _pending.pop(uid, None)
        try:
            await query.message.edit_text("🔗 রেফার সিস্টেম মেনু", reply_markup=admin_menu_markup())
        except MessageNotModified:
            pass
        return await query.answer()

    if action.startswith("list_"):
        text, markup = await build_list(client, int(action.split("_")[1]))
        try:
            await query.message.edit_text(text, reply_markup=markup)
        except MessageNotModified:
            pass
        return await query.answer()

    if action == "grm":
        _pending.pop(uid, None)
        cfg = await rc.get_config()
        if not cfg["groups"]:
            text, markup = "কোনো রেফার গ্রুপ নেই।", admin_menu_markup()
        else:
            text, markup = "বাদ দিতে গ্রুপের নামে চাপুন:", group_remove_markup(cfg["groups"])
        try:
            await query.message.edit_text(text, reply_markup=markup)
        except MessageNotModified:
            pass
        return await query.answer()

    if action.startswith("gdel_"):
        _pending.pop(uid, None)
        removed = await rc.remove_group(int(action[5:]))
        cfg = await rc.get_config()
        status = "✅ গ্রুপ বাদ (ডিলিট) হয়েছে।" if removed else "❌ গ্রুপটি আর তালিকায় নেই।"
        if cfg["groups"]:
            text = f"{status}\n\nবাদ দিতে গ্রুপের নামে চাপুন:"
            markup = group_remove_markup(cfg["groups"])
        else:
            text = f"{status}\n\nএখন কোনো রেফার গ্রুপ নেই।"
            markup = admin_menu_markup()
        try:
            await query.message.edit_text(text, reply_markup=markup)
        except MessageNotModified:
            pass
        return await query.answer()

    _pending[uid] = action
    await query.message.reply(PROMPTS[action])
    await query.answer()


@Client.on_message(filters.private & filters.user(ADMINS) & filters.text, group=-1)
async def referral_input(client, message):
    uid = message.from_user.id
    action = _pending.get(uid)
    if not action or message.text.startswith("/"):
        _pending.pop(uid, None)
        raise ContinuePropagation
    _pending.pop(uid, None)
    try:
        reply = await _apply(client, action, message)
    except ValueError as e:
        reply = f"❌ {e}"
    except Exception:
        reply = "❌ ইনপুট ঠিক নেই, আবার চেষ্টা করুন।"
    await message.reply(reply, reply_markup=admin_menu_markup())
    raise StopPropagation


async def _apply(client, action, message):
    text = message.text.strip()

    if action in ("add", "rm"):
        target = message.reply_to_message.from_user if message.reply_to_message else None
        if target and not target.is_bot:
            tid, name = target.id, target.first_name or ""
        else:
            tid, name = int(text), ""

        if action == "add":
            if not name:
                name = await fetch_name(client, tid)
            await rc.list_user(tid, name)
            await rc.notify(client, tid,
                "কাংখিত ফাইল পেতে রেফার করুন এবং প্রিমিয়াম হয়ে যান। আপনার রেফার লিংকের জন্য /myrefer দিন।")
            return f"✅ ইউজার {tid} যোগ হয়েছে।"

        # rm = ডিলিট: ইউজার তালিকা থেকে পুরোপুরি সরবে
        if await rc.unlist_user(tid):
            return f"✅ ইউজার {tid} ডিলিট হয়েছে এবং তালিকা থেকে সরানো হয়েছে।"
        return "❌ এই ইউজার তালিকায় ছিল না।"

    if action == "uset":
        tid, days, cap = (int(x) for x in text.split())
        await rc.set_user_settings(tid, days, cap)
        return f"✅ ইউজার {tid}: প্রতি রেফারে {days} দিন, সীমা {cap}।"

    if action == "dset":
        days, cap = (int(x) for x in text.split())
        await rc.set_config(days=days, cap=cap)
        return f"✅ ডিফল্ট সেটিং: প্রতি রেফারে {days} দিন, সীমা {cap}।"

    if action == "gadd":
        title = await rc.add_group(client, int(text))
        return f"✅ গ্রুপ যোগ হয়েছে: {title}"

    return "❌ অজানা কাজ।"


@Client.on_message(filters.command("myrefer") & filters.private, group=-1)
async def myrefer(client, message):
    rc.ensure_loop(client)
    uid = message.from_user.id
    if not await rc.get_listed(uid):
        return await message.reply("আপনি রেফার তালিকায় নেই।")
    link = f"https://t.me/{client.me.username}?start=rfl_{uid}"
    total = await rc.referral_count(uid)
    left = rc.format_left(await rc.get_expiry(uid))
    await message.reply(
        f"🔗 আপনার রেফার লিংক:\n{link}\n\nমোট রেফার: {total}\nবাকি মেয়াদ: {left}",
        disable_web_page_preview=True,
    )


@Client.on_callback_query(filters.regex(r"^rfl_verify$"), group=-1)
async def referral_verify(client, query):
    text, markup = await rc.verify_pending(client, query.from_user.id, query.from_user.first_name or "")
    await query.answer()
    await query.message.reply(text, reply_markup=markup)


# তালিকাভুক্ত ইউজার বটে যেকোনো মেসেজ দিলে নাম আপডেট হবে
@Client.on_message(filters.private & filters.incoming, group=-2)
async def refresh_listed_name(client, message):
    if not message.from_user or not message.from_user.first_name:
        return
    await rc.listed_col.update_one(
        {"_id": message.from_user.id, "name": {"$ne": message.from_user.first_name}},
        {"$set": {"name": message.from_user.first_name}},
    )
