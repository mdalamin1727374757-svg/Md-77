"""AI নিজে কাজ বোঝে: Owner-এর সাধারণ কথা থেকে মেনুর কাজ, ক্রেতার সমস্যা অ্যাডমিনকে জানানো, আর /speed।"""
import json
import logging
import re
import time

from aiogram import Bot, F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

import ai_brain
from admins import is_owner
from config import config

router = Router()
PRIORITY = 60  # সব "লেখার অপেক্ষা"-র পরে, AI চ্যাটের আগে
ORDERS = re.compile(r"(দাও|করো|কর|দেখাও|পাঠাও|বানাও|চালু|বন্ধ|মুছো)[\s।!?.]*$")
PROBLEM = re.compile(r"টাকা পাঠিয়ে|ফাইল পাইনি|পাইনি|সমস্যা|রিফান্ড|টাকা ফেরত|refund|not received|problem", re.I)
BLOCKED = {"/clear_all_data", "/restore", "/cloudrestore"}  # ধ্বংসাত্মক কাজ কথায় চলবে না
_plans: dict = {}  # uid -> কমান্ড
_alerted: dict = {}


def tasks() -> list:
    from menu_settings import ACTIONS
    return [a for a in ACTIONS if a[2] in ("cmd", "ask") and a[3] not in BLOCKED]


async def understand(text: str):
    """(কমান্ড-লাইন, কাজের নাম) বা None।"""
    items = tasks()
    listing = "\n".join(f"{i}. {a[1]} | {a[4] if a[2] == 'ask' else 'ইনপুট লাগে না'}" for i, a in enumerate(items))
    system = ("অ্যাডমিনের কথাটি নিচের কোন কাজ, ঠিক করো। শুধু JSON দাও: {\"i\": নম্বর, \"arg\": \"ইনপুট\"}। "
              "কোনো কাজের সাথে না মিললে বা তথ্য কম থাকলে {\"i\": -1}। অনুমান করে আইডি বা দাম বানাবে না।\n" + listing)
    try:
        raw = await ai_brain.generate_text(system, [{"role": "user", "parts": [{"text": text}]}], temperature=0)
        data = json.loads(re.search(r"\{.*\}", raw, re.S).group(0))
        index = int(data["i"])
        if not 0 <= index < len(items):
            return None
        item = items[index]
        arg = str(data.get("arg") or "").strip() if item[2] == "ask" else ""
        if item[2] == "ask" and not arg:
            return None
        return f"{item[3]} {arg}".strip(), item[1]
    except Exception as exc:
        logging.warning("কাজ বোঝা যায়নি: %s", exc)
        return None


def _is_order(message: Message) -> bool:
    text = message.text or ""
    return bool(message.from_user and is_owner(message.from_user.id) and len(text) <= 300
                and not text.startswith("/") and ORDERS.search(text) and ai_brain.ai_available())


@router.message(F.chat.type == "private", F.text, _is_order)
async def natural(message: Message):
    plan = await understand(message.text)
    if not plan:
        raise SkipHandler()  # সাধারণ কথা: AI আগের মতো উত্তর দেবে
    line, label = plan
    _plans[message.from_user.id] = line
    await message.answer(f"🤖 বুঝেছি: {label}\nচালাব: {line}", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ হ্যাঁ", callback_data="sm:yes"),
        InlineKeyboardButton(text="❌ না", callback_data="sm:no")]]))


@router.callback_query(F.data.startswith("sm:"))
async def confirm(query: CallbackQuery, bot: Bot):
    await query.answer()
    line = _plans.pop(query.from_user.id, None)
    if query.data != "sm:yes" or not line or not is_owner(query.from_user.id):
        return await query.message.answer("বাতিল করা হলো।")
    from menu_settings import run_command
    if not await run_command(bot, query.message.chat, query.from_user, line, query.message.message_id):
        await query.message.answer("❌ কাজটি চালানো যায়নি।")


def _needs_admin(message: Message) -> bool:
    user = message.from_user
    return bool(user and not is_owner(user.id) and PROBLEM.search(message.text or "")
                and time.time() - _alerted.get(user.id, 0) > 3600)


@router.message(F.chat.type == "private", F.text, ~F.text.startswith("/"), _needs_admin)
async def escalate(message: Message, bot: Bot):
    user = message.from_user
    _alerted[user.id] = time.time()
    try:
        await bot.send_message(config.admin_id, f"🆘 ক্রেতার সাহায্য দরকার\n{user.full_name} (ID {user.id})\n{message.text[:1000]}")
        await message.answer("আপনার সমস্যাটি অ্যাডমিনকে জানানো হয়েছে।")
    except Exception:
        logging.warning("অ্যাডমিনকে জানানো যায়নি", exc_info=True)
    raise SkipHandler()


@router.message(Command("speed"), F.chat.type == "private")
async def speed(message: Message):
    if not is_owner(message.from_user.id):
        return
    start = time.monotonic()
    await message.answer("⏱ পরীক্ষা চলছে…")
    telegram = time.monotonic() - start
    ai = "AI কী নেই"
    if ai_brain.ai_available():
        start = time.monotonic()
        try:
            await ai_brain.generate_text("শুধু ok লেখো।", [{"role": "user", "parts": [{"text": "ok"}]}])
            ai = f"{time.monotonic() - start:.1f} সেকেন্ড"
        except Exception as exc:
            ai = f"ব্যর্থ ({type(exc).__name__})"
    await message.answer(f"Telegram: {telegram:.1f} সেকেন্ড\nAI: {ai}")
