"""ডাটা বদলালে ২ মিনিটের মধ্যে ব্যাকআপ পিন করে, যাতে নতুন ডিপ্লয়ে হারানোর ঝুঁকি কমে।"""
import asyncio
import hashlib
import logging
import os
import sqlite3

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import Message

from admins import is_owner
import botset
from autorestore import INTERNAL_KEYS
from config import config
from db import db, get_setting

router = Router()
_state = {"hash": None, "msg": None}


def fingerprint() -> str:
    copy = sqlite3.connect(":memory:")
    try:
        db.backup(copy)
        digest = hashlib.sha256()
        for line in copy.iterdump():
            if not any(f"'{key}'" in line for key in INTERNAL_KEYS):
                digest.update(line.encode())
        return digest.hexdigest()
    finally:
        copy.close()


@router.message(Command("datacheck"), F.chat.type == "private")
async def datacheck(message: Message, bot: Bot):
    """ডাটা সেভ হচ্ছে কি না এক নজরে।"""
    if not is_owner(message.from_user.id):
        return
    try:
        pinned = (await bot.get_chat(config.admin_id)).pinned_message
    except Exception:
        pinned = None
    if pinned and pinned.document:
        when = pinned.date.astimezone(config.tz).strftime("%d-%m %H:%M")
        text = f"✅ পিন করা ব্যাকআপ আছে: {when}\nনতুন ডিপ্লয়ে এটিই ফেরত আসবে।"
    else:
        text = "❌ পিন করা ব্যাকআপ নেই। /backup দিন, আর বটের চ্যাটে অন্য কিছু পিন করবেন না।"
    if os.getenv("RESTORE_FAILED"):
        text += "\n⚠️ শেষবার চালুর সময় ডাটা ফেরত আনা যায়নি।"
    if get_setting("backup_on", "1") != "1":
        text += "\n⚠️ অটো-ব্যাকআপ বন্ধ আছে।"
    await message.answer(text)


async def tick(bot: Bot):
    current = fingerprint()
    if _state["hash"] is None:  # চালুর সময়ের অবস্থা; বদল হলে তবেই পাঠাব
        _state["hash"] = current
        return
    if current == _state["hash"] or get_setting("backup_on", "1") != "1":
        return
    from shop_extra import send_backup
    message_id = await send_backup(bot, quiet=True)
    _state["hash"] = current
    old, _state["msg"] = _state["msg"], message_id
    if old:  # চ্যাট যেন ব্যাকআপে ভরে না যায়
        try:
            await bot.delete_message(config.admin_id, old)
        except Exception:
            logging.info("পুরোনো দ্রুত-ব্যাকআপ মোছা যায়নি")


async def background(bot: Bot):
    while True:
        try:
            await tick(bot)
        except Exception as error:
            logging.warning("দ্রুত ব্যাকআপ হয়নি: %s", error)
        await asyncio.sleep(botset.get_int("backup_quick_seconds"))  # মেনু থেকে ঠিক করা সময়
