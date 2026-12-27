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
    "gadd": "গ্রুপের আইডি পাঠান (যেমন -1001234567890)। বটকে ঐ গ্রুপে অ্যাডমিন হতে হবে।",
}


def admin_menu_markup():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⚙️ ইউজার সেটিং", callback_data="rfl_uset")],
        [InlineKeyboardButton("📋 তালিকা", callback_data="rfl_list_0")],
        [InlineKeyboardButton("➕ গ্রুপ যোগ", callback_data="rfl_gadd"),
         InlineKeyboardButton("➖ গ্রুপ বাদ", callback_data="rfl_grm")],
        [InlineKeyboardButton("Close", callback_data="rfl_close")],
    ])


def settings_text(on):
    state = ("✅ সাধারণ টগল অন: সব ইউজার ফাইল পাবে। ব্যক্তিগত অফ ইউজারের জন্য রেফার লাগবে।"
             if on else "⛔ সাধারণ টগল অফ: রেফার লাগবে। শুধু ব্যক্তিগত অন ইউজার ফাইল পাবে।")
    return f"⚙️ ইউজার সেটিং\n\n{state}"


def settings_markup(on):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔘 সাধারণ টগল: অন" if on else "🔘 সাধারণ টগল: অফ", callback_data="rfl_toggle")],
        [InlineKeyboardButton("🔙 মেনু", callback_data="rfl_menu")],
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
    total = await rc.users_total()
    docs = await rc.users_page(page, PAGE)
    if not docs:
        text = "তালিকায় কোনো ইউজার নেই।"
    else:
        lines = []
        for d in docs:
            uid = d["id"]
            name = d.get("name") or await fetch_name(client, uid)
            status = "রেফার আছে" if await rc.has_access(uid) else "রেফার নেই"
            left = rc.format_left(await rc.get_expiry(uid))
            lines.append(f"• {name or '—'} | {uid}\n  স্ট্যাটাস: {status} | বাকি: {left}")
        text = "📋 ইউজার তালিকা\n\n" + "\n".join(lines)

    labels = {None: "সেট নেই", "on": "অন", "off": "অফ"}
    rows = []
    for d in docs:
        uid = d["id"]
        name = (d.get("name") or str(uid))[:20]
        mode = await rc.get_personal(uid)
        rows.append([InlineKeyboardButton(f"{name} · {labels[mode]}",
                                          callback_data=f"rfl_pers_{page}_{uid}")])

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ পিছন", callback_data=f"rfl_list_{page - 1}"))
    if (page + 1) * PAGE < total:
        nav.append(InlineKeyboardButton("➡️ নেক্সট", callback_data=f"rfl_list_{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton("🔙 মেনু", callback_data="rfl_menu")])
    return text, InlineKeyboardMarkup(rows)


@Client.on_message(filters.command("referral") & filters.user(ADMINS), group=-1)
async def referral_menu(client, message):
    rc.ensure_loop(client)
    _pending.pop(message.from_user.id, None)
    await message.reply("🔗 রেফার সিস্টেম মেনু", reply_markup=admin_menu_markup())


@Client.on_callback_query(
    filters.user(ADMINS)
    & filters.regex(r"^rfl_(menu|list_\d+|uset|toggle|pers_\d+_-?\d+|gadd|grm|gdel_-?\d+|close)$"),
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

    if action.startswith("pers_"):
        _, page, target = action.split("_")
        await rc.cycle_personal(int(target))
        text, markup = await build_list(client, int(page))
        try:
            await query.message.edit_text(text, reply_markup=markup)
        except MessageNotModified:
            pass
        return await query.answer()

    if action in ("uset", "toggle"):
        if action == "toggle":
            await rc.toggle_enabled()
        on = await rc.is_enabled()
        try:
            await query.message.edit_text(settings_text(on), reply_markup=settings_markup(on))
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

    if action == "gadd":
        title = await rc.add_group(client, int(text))
        return f"✅ গ্রুপ যোগ হয়েছে: {title}"

    return "❌ অজানা কাজ।"


@Client.on_message(filters.command("myrefer") & filters.private, group=-1)
async def myrefer(client, message):
    rc.ensure_loop(client)
    uid = message.from_user.id
    link = f"https://t.me/{client.me.username}?start=rfl_{uid}"
    await message.reply(f"🔗 আপনার রেফার লিংক:\n{link}", disable_web_page_preview=True)


@Client.on_callback_query(filters.regex(r"^rfl_verify$"), group=-1)
async def referral_verify(client, query):
    text, markup = await rc.verify_pending(client, query.from_user.id, query.from_user.first_name or "")
    await query.answer()
    await query.message.reply(text, reply_markup=markup)
