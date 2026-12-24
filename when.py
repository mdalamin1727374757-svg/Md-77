"""ধাপে ধাপে সময় নেওয়া: সাল → মাস → তারিখ → সময় (/schedule, /target_schedule, /post later)।"""
from calendar import monthrange
from datetime import datetime

from aiogram import F, Router
from aiogram.types import Message

from config import config

router = Router()
PRIORITY = 3
_pending: dict = {}  # uid -> {"done": কাজ, "parts": [সাল, মাস, তারিখ]}
_MONTHS = ("জানুয়ারি", "ফেব্রুয়ারি", "মার্চ", "এপ্রিল", "মে", "জুন",
           "জুলাই", "আগস্ট", "সেপ্টেম্বর", "অক্টোবর", "নভেম্বর", "ডিসেম্বর")


ASK = (
    "📅 কোন সালে পোস্ট হবে? (যেমন {year})",
    "📅 কোন মাসে? (1 থেকে 12, বা মাসের নাম)",
    "📅 কত তারিখে? (যেমন 25)",
    "⏰ কয়টায়? ২৪ ঘণ্টার হিসাবে লিখুন (যেমন 21:30)",
)


async def start(message, done, uid: int = None):
    """done("YYYY-MM-DD HH:MM") — চারটি উত্তর পাওয়া হলে চলবে।"""
    _pending[uid or message.from_user.id] = {"done": done, "parts": []}
    await message.answer(ASK[0].format(year=datetime.now(config.tz).year) + '\nবাদ দিতে "বাতিল" লিখুন।')


def _check(parts, text):
    """উত্তরটি ঠিক হলে সংখ্যা/সময় ফেরত দেয়, না হলে ValueError।"""
    today = datetime.now(config.tz).date()
    step = len(parts)
    if step == 0:
        year = int(text)
        if not today.year <= year <= today.year + 5:
            raise ValueError
        return year
    if step == 1:
        month = _MONTHS.index(text) + 1 if text in _MONTHS else int(text)
        if not 1 <= month <= 12 or (parts[0], month) < (today.year, today.month):
            raise ValueError
        return month
    if step == 2:
        day = int(text)
        if today.replace(year=parts[0], month=parts[1], day=day) < today:
            raise ValueError
        return day
    hour, minute = (int(x) for x in text.replace(".", ":").split(":"))
    when = datetime(*parts, hour, minute, tzinfo=config.tz)
    if when <= datetime.now(config.tz):
        raise ValueError
    return f"{when:%Y-%m-%d %H:%M}"


def _typing(message: Message) -> bool:
    user = message.from_user
    return bool(user and user.id in _pending and message.chat.type == "private"
                and message.text and not message.text.startswith("/"))


@router.message(_typing)
async def typed(message: Message):
    uid, text = message.from_user.id, message.text.strip()
    state = _pending[uid]
    if text == "বাতিল":
        _pending.pop(uid)
        return await message.answer("বাতিল করা হলো।")
    try:
        value = _check(state["parts"], text)
    except ValueError:
        return await message.answer("❌ ঠিক হয়নি বা সময়টা পেরিয়ে গেছে।\n"
                                    + ASK[len(state["parts"])].format(year=datetime.now(config.tz).year))
    if len(state["parts"]) == 3:
        _pending.pop(uid)
        return await state["done"](value)
    state["parts"].append(value)
    await message.answer(ASK[len(state["parts"])])


# ---------- গ্রুপ/চ্যানেল যোগ: আগে লিংক, তারপর আইডি ----------
_link: dict = {}  # uid -> {"link": লিংক বা None (এখনো চাওয়া হয়নি)}
ASK_LINK = '🔗 ধাপ ১/২: গ্রুপ/চ্যানেলের লিংক বা @নাম পাঠান। লিংক না থাকলে লিখুন: নেই (থামাতে: বাতিল)'
ASK_ID = '🆔 ধাপ ২/২: এবার Chat ID পাঠান (-100…)। পাবলিক লিংক দিলে আইডি না জানলে লিখুন: নেই'


async def start_chat_add(message, link: str = None):
    _pending.pop(message.from_user.id, None)
    _link[message.from_user.id] = {"link": link}
    await message.answer(ASK_LINK if link is None else ASK_ID)


def _linking(message: Message) -> bool:
    user = message.from_user
    return bool(user and user.id in _link and message.chat.type == "private"
                and message.text and not message.text.startswith("/"))


@router.message(_linking)
async def chat_step(message: Message, bot):
    from target_manager import add_link_and_id
    uid, text = message.from_user.id, message.text.strip()
    if text == "বাতিল":
        _link.pop(uid, None)
        return await message.answer("বাতিল করা হলো।")
    state = _link[uid]
    if state["link"] is None:
        if text != "নেই" and "t.me/" not in text and not text.startswith("@"):
            return await message.answer("❌ এটি লিংক নয়।\n" + ASK_LINK)
        state["link"] = "" if text == "নেই" else text
        from target_manager import id_from_link
        return await message.answer(await id_from_link(bot, state["link"]) + ASK_ID)
    chat_id = "" if text == "নেই" else text.replace(" ", "")
    if chat_id and not (chat_id.startswith("-100") and chat_id[4:].isdigit()):
        return await message.answer("❌ আইডি -100 দিয়ে শুরু হয়।\n" + ASK_ID)
    ok, result = await add_link_and_id(bot, state["link"], chat_id)
    if ok:
        _link.pop(uid, None)
    else:
        result += "\n\nআবার আইডি পাঠান, অথবা লিখুন: বাতিল"
    await message.answer(result)


# ---------- ওয়েলকাম মেসেজ লেখা ----------
_welcome: set = set()


async def start_welcome(message, guide: str):
    _pending.pop(message.from_user.id, None)
    _welcome.add(message.from_user.id)
    await message.answer(guide, parse_mode="HTML")


def _writing(message: Message) -> bool:
    user = message.from_user
    return bool(user and user.id in _welcome and message.chat.type == "private"
                and (message.text or message.caption) and not (message.text or "").startswith("/"))


@router.message(_writing)
async def welcome_text(message: Message, bot):
    _welcome.discard(message.from_user.id)
    if message.text == "বাতিল":
        return await message.answer("বাতিল করা হলো।")
    from welcome import save_welcome
    await save_welcome(message, bot)
