"""স্বাগত বার্তা ও ক্যাপচা।"""
import asyncio
import html
import logging
import time

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, JOIN_TRANSITION, ChatMemberUpdatedFilter, Command
from aiogram.types import (CallbackQuery, ChatJoinRequest, ChatMemberUpdated, ChatPermissions,
                           InlineKeyboardButton, InlineKeyboardMarkup, Message)

import botset
from admins import is_admin
from admin import admin_log
from db import db

import when as when_picker

router = Router()
RULES = "📜 নিয়ম:\n১. ভদ্র থাকুন\n২. স্প্যাম করবেন না\n৩. অনুমতি ছাড়া লিংক দেবেন না"


PLACEHOLDERS = (("{name}", "পুরো নাম"), ("{first}", "প্রথম নাম"), ("{username}", "@ইউজারনেম"),
                ("{mention}", "মেনশন (ট্যাপ করলে প্রোফাইল)"), ("{id}", "ইউজার আইডি"), ("{group}", "গ্রুপের নাম"))


def _saved(key: str) -> str:
    row = db.execute("SELECT value FROM shop_settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else ""


def welcome_for(user, chat_title: str = "") -> str:
    """সাজানো ওয়েলকাম (HTML)। নিজে সেট না করলে সেটিংসের সাধারণ লেখা।"""
    name = user.full_name
    values = {"{name}": name, "{first}": getattr(user, "first_name", None) or name,
              "{username}": f"@{user.username}" if getattr(user, "username", None) else name,
              "{id}": str(user.id), "{group}": chat_title or ""}
    text = _saved("welcome_html") or html.escape(botset.get("welcome_text"))
    for key, value in values.items():
        text = text.replace(key, html.escape(value))
    return text.replace("{mention}", f'<a href="tg://user?id={user.id}">{html.escape(name)}</a>')


async def send_welcome(bot: Bot, chat_id: int, user, title: str = "", extra: str = "", markup=None):
    text = welcome_for(user, title) + (f"\n\n{html.escape(extra)}" if extra else "")
    photo = _saved("welcome_photo")
    if photo and len(text) <= 1000:
        return await bot.send_photo(chat_id, photo, caption=text, parse_mode="HTML", reply_markup=markup)
    return await bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=markup)


@router.message(Command("setwelcome"), F.chat.type == "private")
async def setwelcome(message: Message):
    if not is_admin(message.from_user.id):
        return
    codes = "\n".join(f"<code>{key}</code> · {label}" for key, label in PLACEHOLDERS)
    await when_picker.start_welcome(message, "👋 ওয়েলকাম মেসেজ সাজিয়ে পাঠান (ছবিসহ দিলে ছবিও যাবে)।\n"
                                    f"নিচের যেকোনোটি ট্যাপ করলে কপি হবে:\n\n{codes}\n\nথামাতে: বাতিল")


async def save_welcome(message: Message, bot: Bot):
    photo = message.photo[-1].file_id if message.photo else ""
    for key, value in (("welcome_html", message.html_text), ("welcome_photo", photo)):
        db.execute("INSERT OR REPLACE INTO shop_settings VALUES(?,?)", (key, value))
    await message.answer("✅ সেভ হয়েছে। নিচে যেমন দেখাবে:")
    await send_welcome(bot, message.chat.id, message.from_user, "আপনার গ্রুপ")


@router.message(Command("showwelcome"), F.chat.type == "private")
async def showwelcome(message: Message, bot: Bot):
    if is_admin(message.from_user.id):
        await send_welcome(bot, message.chat.id, message.from_user, "আপনার গ্রুপ")


async def _private_welcome(bot: Bot, chat_id: int, user, title: str = ""):
    try:
        await send_welcome(bot, chat_id, user, title)
    except TelegramAPIError:  # সদস্য বট চালু না করলে Telegram ইনবক্সে পাঠাতে দেয় না
        logging.info("ইনবক্সে ওয়েলকাম পাঠানো যায়নি")


@router.chat_join_request()
async def join_request(request: ChatJoinRequest, bot: Bot):
    if botset.get_bool("welcome_on"):
        await _private_welcome(bot, request.user_chat_id, request.from_user, request.chat.title)
    if botset.get_bool("join_auto_approve"):
        try:
            await request.approve()
        except TelegramAPIError as e:
            await admin_log(bot, f"⚠️ জয়েন রিকোয়েস্ট অনুমোদন হয়নি: {e}")


@router.chat_member(ChatMemberUpdatedFilter(JOIN_TRANSITION))
async def join(event: ChatMemberUpdated, bot: Bot):
    member, chat = event.new_chat_member, event.chat.id
    user = member.user
    # restricted মানে আগে থেকেই মিউট; ক্যাপচা দিয়ে সেটা খোলা যাবে না
    if user.is_bot or member.status == "restricted":
        return
    welcome = botset.get_bool("welcome_on")
    if event.chat.type == "channel":  # চ্যানেলে সবার সামনে পোস্ট নয়, সদস্যের ইনবক্সে
        if welcome:
            await _private_welcome(bot, user.id, user, event.chat.title)
        return
    if event.chat.type != "supergroup" or not botset.get_bool("captcha_on"):
        if welcome:
            try:
                await send_welcome(bot, event.chat.id, user, event.chat.title)
            except TelegramAPIError as e:
                logging.warning("ওয়েলকাম পাঠানো যায়নি: %s", e)
        return
    try:
        await bot.restrict_chat_member(chat, user.id, ChatPermissions(can_send_messages=False))
    except TelegramAPIError as e:
        await admin_log(bot, f"⚠️ ক্যাপচা চালু করা যায়নি (বটকে 'সদস্য সীমিত করা' অনুমতি দিন): {e}")
        return
    button = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text="✅ আমি মানুষ", callback_data=f"captcha:{user.id}")]])
    msg = await event.answer(
        f"{welcome_for(user.full_name) if welcome else '👋 ' + user.full_name}\n\n{RULES}\n\n২ মিনিটের মধ্যে বোতাম চাপুন।",
        reply_markup=button)
    db.execute("INSERT OR REPLACE INTO pending VALUES(?,?,?,?)",
               (chat, user.id, msg.message_id, time.time() + 120))


@router.callback_query(F.data.startswith("captcha:"))
async def verify(query: CallbackQuery, bot: Bot):
    if query.data != f"captcha:{query.from_user.id}":
        return await query.answer("এই বোতাম আপনার জন্য নয়।", show_alert=True)
    chat = query.message.chat.id
    full = await bot.get_chat(chat)  # গ্রুপের ডিফল্ট অনুমতি ফিরিয়ে দিই
    try:
        await bot.restrict_chat_member(chat, query.from_user.id, full.permissions)
    except TelegramAPIError as e:
        await admin_log(bot, f"⚠️ ক্যাপচা যাচাইয়ের পর মিউট খোলা যায়নি: {e}")
        return await query.answer("কিছু একটা সমস্যা হয়েছে, অ্যাডমিনকে জানান।", show_alert=True)
    db.execute("DELETE FROM pending WHERE chat_id=? AND user_id=?", (chat, query.from_user.id))
    await query.answer("যাচাই সম্পন্ন!")
    await query.message.edit_reply_markup(reply_markup=None)


@router.message(Command("rules"))
async def rules(message: Message):
    await message.answer(RULES)


async def background(bot: Bot):
    while True:  # সময় পার হলে কিক (আবার যোগ দিতে পারবে)
        rows = db.execute("SELECT chat_id,user_id,msg_id FROM pending WHERE deadline<?",
                          (time.time(),)).fetchall()
        for chat, user, msg in rows:
            db.execute("DELETE FROM pending WHERE chat_id=? AND user_id=?", (chat, user))
            try:
                await bot.ban_chat_member(chat, user)
                await bot.unban_chat_member(chat, user)
                await bot.delete_message(chat, msg)
            except TelegramAPIError as e:
                logging.warning("ক্যাপচা কিক ব্যর্থ: %s", e)
        await asyncio.sleep(15)
