"""/poster : কমপক্ষে ২টি ছবি থেকে প্রচার-পোস্টার। ২টি = Before/After, ৩–১০টি = কোলাজ (শুধু অ্যাডমিন)।"""
import asyncio
import io
import time
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import (BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup,
                           Message)
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

import publisher
from admins import is_admin
from db import db

router = Router()
PRIORITY = 3  # সাধারণ ছবি-হ্যান্ডলারের আগে
_wait: dict = {}  # uid -> {"t", "title", "photos": {message_id: bytes}, "task"}
TTL = 600
MAX_PHOTOS = 10
ASK_WAIT = 2
SUBTITLE = "Blur Background  •  Enhance Colors  •  Premium Look"
FOOT = 260  # লেখা থাকে ছবির নিচে, ছবির ওপরে নয়
GOLD, WHITE, DARK = (255, 200, 30), (255, 255, 255), (8, 8, 8)
W, H = 1536, 1024


def _font(size, name="Poppins-Bold.ttf", text=""):
    if not text.isascii():  # বাংলা লেখা
        name = "HindSiliguri-Bold.ttf"
    return ImageFont.truetype(str(Path(__file__).with_name(name)), size)


def _open(raw):
    return ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")


def _place(canvas, raw, box):
    """পুরো ছবি বসায় (কোনো অংশ কাটে না); ফাঁকা জায়গায় একই ছবির ঝাপসা পটভূমি।"""
    x0, y0, x1, y1 = box
    size, img = (x1 - x0, y1 - y0), _open(raw)
    back = ImageOps.fit(img, size).filter(ImageFilter.GaussianBlur(28))
    front = ImageOps.contain(img, size)
    back.paste(front, ((size[0] - front.width) // 2, (size[1] - front.height) // 2))
    canvas.paste(back, (x0, y0))


def _text(draw, xy, text, size, fill=WHITE, anchor="mm", name="Poppins-Bold.ttf"):
    draw.text(xy, text, font=_font(size, name, text), fill=fill, anchor=anchor, stroke_width=2, stroke_fill=DARK)


def _fit(text, size, width, name="Poppins-Bold.ttf"):
    while size > 16 and _font(size, name, text).getlength(text) > width:
        size -= 2
    return size


def _title(draw, x, y, title, top="Cinematic", sub=SUBTITLE):
    if top:
        _text(draw, (x + 30, y), top, _fit(top, 62, 620), WHITE, "lm", "Poppins-BoldItalic.ttf")
    _text(draw, (x + 8, y + 78), title, _fit(title, 74, 650), GOLD, "lm")
    draw.rectangle((x + 8, y + 127, x + 658, y + 131), fill=GOLD)
    if sub:
        _text(draw, (x + 333, y + 162), sub, _fit(sub, 24, 660))


def _features(draw, x, y):
    for i, (kind, label) in enumerate((("sliders", "Lightroom\nPreset"), ("gem", "Premium\nQuality"), ("bolt", "Instant\nDownload"))):
        cx = x + i * 132
        draw.ellipse((cx - 36, y - 36, cx + 36, y + 36), fill=DARK, outline=GOLD, width=3)
        if kind == "gem":
            draw.polygon([(cx - 22, y - 6), (cx - 11, y - 18), (cx + 11, y - 18), (cx + 22, y - 6), (cx, y + 20)], outline=GOLD, width=3)
        elif kind == "bolt":
            draw.polygon([(cx + 6, y - 24), (cx - 14, y + 4), (cx - 1, y + 4), (cx - 7, y + 24), (cx + 15, y - 6), (cx + 2, y - 6)], fill=GOLD)
        else:
            for dy, knob in ((-13, 8), (0, -9), (13, 3)):
                draw.line((cx - 20, y + dy, cx + 20, y + dy), fill=GOLD, width=3)
                draw.ellipse((cx + knob - 5, y + dy - 5, cx + knob + 5, y + dy + 5), fill=GOLD)
        draw.multiline_text((cx, y + 68), label, font=_font(20), fill=WHITE, anchor="mm", align="center", spacing=2)


def _social(draw, cx, y):
    _text(draw, (cx, y - 14), "Telegram • TikTok • Facebook", 19)
    draw.rounded_rectangle((cx - 120, y + 8, cx + 120, y + 56), 24, fill=GOLD)
    draw.text((cx, y + 32), "Max Ideator", font=_font(28), fill=DARK, anchor="mm")


def _brand(canvas, x, y, logo):
    """নিজের লোগো (/setlogo) থাকলে সেটি, না থাকলে লেখা।"""
    if logo:
        img = Image.open(io.BytesIO(logo)).convert("RGBA")
        img.thumbnail((200, 160))
        canvas.paste(img, (x, y), img)
        return
    draw = ImageDraw.Draw(canvas)
    _text(draw, (x + 100, y + 35), "Max Ideator", 34, GOLD)
    _text(draw, (x + 100, y + 72), "Think • Create • Inspire", 17)


def _arrow(draw, x, y, left=False):
    """x দাগের ওপর ডানমুখী তীর: বাঁয়ের আসল ছবি → ডানের এডিট করা ছবি।"""
    d = -1 if left else 1  # সবসময় প্রথম (আসল) ছবি থেকে এডিট করা ছবির দিকে
    points = [(-54, -16), (8, -16), (8, -42), (60, 0), (8, 42), (8, 16), (-54, 16)]
    draw.polygon([(x + d * px, y + py) for px, py in points], fill=GOLD, outline=DARK, width=3)


def first_on_right() -> bool:
    import botset
    return botset.get("poster_first_side") == "right"


def _boxes(count):
    """কোলাজের ডান পাশের ঘর; শেষ সারির ঘর পুরো চওড়া ভাগ করে নেয়।"""
    left = 702
    cols = 1 if count <= 2 else 2 if count <= 6 else 3
    rows = -(-count // cols)
    boxes = []
    for r in range(rows):
        n = min(cols, count - r * cols)
        for c in range(n):
            boxes.append((left + (W - left) * c // n, H * r // rows, left + (W - left) * (c + 1) // n, H * (r + 1) // rows))
    return boxes


def make_poster(photos: list, title: str = "Lightroom Preset", logo: bytes = None, first_right: bool = False,
                top: str = "Cinematic", sub: str = SUBTITLE) -> bytes:
    if not 2 <= len(photos) <= MAX_PHOTOS:
        raise ValueError("২ থেকে ১০টি ছবি লাগবে")
    two = len(photos) == 2
    ph = H
    if two:  # ছবির আকৃতি অনুযায়ী উচ্চতা, যাতে পুরোটা বড় দেখায়
        ratio = max(img.height / img.width for img in map(_open, photos))
        ph = min(1380, max(640, int(766 * ratio)))
    canvas = Image.new("RGB", (W, ph + FOOT), DARK)
    if two:
        left, right = (photos[1], photos[0]) if first_right else (photos[0], photos[1])
        _place(canvas, left, (0, 0, 766, ph))
        _place(canvas, right, (770, 0, W, ph))
        draw = ImageDraw.Draw(canvas)
        draw.rectangle((766, 0, 769, ph), fill=GOLD)
        labels = [("Before", (40, 40, 40), WHITE), ("After", GOLD, DARK)]
        if first_right:
            labels.reverse()
        for x, (text, bg, fg) in zip((38, 800), labels):
            draw.rounded_rectangle((x, 32, x + 160, 90), 29, fill=bg)
            draw.text((x + 80, 61), text, font=_font(32, "Poppins-BoldItalic.ttf"), fill=fg, anchor="mm")
        _arrow(draw, 768, ph // 2, left=first_right)
        title_x, features_x, social_x = 40, 862, 1368
        _brand(canvas, 1310, 16, logo)
    else:
        dx = W - 698 if first_right else 0  # বড় (প্রথম) ছবির প্যানেল কোথায় শুরু
        _place(canvas, photos[0], (dx, 0, dx + 698, ph))
        boxes = _boxes(len(photos) - 1)
        if first_right:
            boxes = [(x0 - 702, y0, x1 - 702, y1) for x0, y0, x1, y1 in boxes]
        for raw, box in zip(photos[1:], boxes):
            _place(canvas, raw, box)
        draw = ImageDraw.Draw(canvas)
        for x0, y0, x1, y1 in boxes:
            draw.rectangle((x0 - 4, y0 - 2, x1 + 3, y1 + 1), outline=GOLD, width=4)
        _arrow(draw, W - 700 if first_right else 700, 420, left=first_right)
        other = 0 if first_right else 698
        title_x, features_x, social_x = dx + 16, other + 170, other + 660
        _brand(canvas, dx + (478 if first_right else 20), 16, logo)
    draw.rectangle((0, ph, W, ph + 3), fill=GOLD)
    _title(draw, title_x, ph + 45, title, top, sub)
    _features(draw, features_x, ph + 105)
    _social(draw, social_x, ph + 115)
    out = io.BytesIO()
    canvas.save(out, "JPEG", quality=92)
    return out.getvalue()


async def _logo(bot: Bot):
    row = db.execute("SELECT value FROM shop_settings WHERE key='logo'").fetchone()
    if not row:
        return None
    try:
        return (await bot.download(row[0])).read()
    except Exception:
        return None


async def _build(message: Message, bot: Bot, uid: int, first_right: bool):
    state = _wait.pop(uid, None)
    if not state:
        return
    photos = [state["photos"][k] for k in sorted(state["photos"])][:MAX_PHOTOS]
    try:
        result = await asyncio.to_thread(make_poster, photos, state["title"], await _logo(bot), first_right,
                                         state.get("top", "Cinematic"), state.get("sub", SUBTITLE))
    except Exception as exc:
        return await message.answer(f"❌ পোস্টার বানানো যায়নি: {exc}")
    sent = await message.answer_photo(BufferedInputFile(result, "poster.jpg"), caption="🤖 AI ক্যাপশন লিখছে...")
    await publisher.stage_poster(bot, uid, message.chat.id, sent.message_id, sent.photo[-1].file_id, state["title"],
                                 state.get("caption", ""))


@router.message(Command("poster"))
async def start(message: Message, command: CommandObject):
    uid = message.from_user.id
    if not is_admin(uid) or message.chat.type != "private":
        return
    name = (command.args or "").strip()[:40]
    if name.lower() == "cancel":
        _wait.pop(uid, None)
        return await message.answer("বাতিল করা হলো।")
    _wait[uid] = {"t": time.time(), "title": name or "Lightroom Preset", "photos": {}, "task": None}
    await message.answer("কমপক্ষে ২টি, সর্বোচ্চ ১০টি ছবি পাঠান।\n২টি = Before/After (আগে Before), ৩–১০টি = কোলাজ (প্রথমটি আসল, বড়; বাকিগুলো এডিট করা, অন্য পাশে)।\n"
                         "২টি হলেই বোতামে জিজ্ঞেস করব আরও দেবেন কি না।\n(বাতিল: /poster cancel)")


@router.message(Command("setlogo"), F.chat.type == "private")
async def setlogo(message: Message):
    if not is_admin(message.from_user.id):
        return
    source = message.reply_to_message
    file_id = None
    if source and source.photo:
        file_id = source.photo[-1].file_id
    elif source and source.document and (source.document.mime_type or "").startswith("image/"):
        file_id = source.document.file_id
    if not file_id:
        return await message.answer("লোগোর PNG ফাইল (File হিসেবে) পাঠিয়ে সেটিতে রিপ্লাই দিয়ে /setlogo লিখুন।")
    db.execute("INSERT OR REPLACE INTO shop_settings VALUES('logo',?)", (file_id,))
    await message.answer("✅ লোগো বসানো হয়েছে।")


def _state(message: Message):
    user = message.from_user
    state = _wait.get(user.id) if user else None
    if state and message.chat.type == "private" and time.time() - state["t"] < TTL:
        return state
    return None


@router.message(F.photo, lambda m: _state(m) is not None)
async def receive(message: Message, bot: Bot):
    uid = message.from_user.id
    data = (await bot.download(message.photo[-1])).read()
    state = _wait.get(uid)
    if not state or len(state["photos"]) >= MAX_PHOTOS:
        return
    state["photos"][message.message_id] = data
    state["t"] = time.time()
    if state["task"]:
        state["task"].cancel()
        state["task"] = None
    count = len(state["photos"])
    if count < 2 and not message.media_group_id:
        await message.answer("১টি পেয়েছি (আসল ছবি)। এবার এডিট করা ছবি পাঠান।")
        return

    async def later():
        await asyncio.sleep(ASK_WAIT)  # একসাথে পাঠানো সব ছবি আসার সময়
        state["task"] = None
        if len(state["photos"]) >= 2:
            await _ask(message, state)
        else:
            await message.answer("আরও অন্তত ১টি ছবি লাগবে।")

    state["task"] = asyncio.create_task(later())


async def _ask(message: Message, state: dict):
    count = len(state["photos"])
    rows = [[InlineKeyboardButton(text="✏️ ছবির লেখা বদলান", callback_data="pst:text")],
            [InlineKeyboardButton(text="⬅️ আসল ছবি বামে, বানাও", callback_data="pst:left")],
            [InlineKeyboardButton(text="➡️ আসল ছবি ডানে, বানাও", callback_data="pst:right")],
            [InlineKeyboardButton(text="❌ বাতিল", callback_data="pst:x")]]
    if count < MAX_PHOTOS:
        rows.insert(0, [InlineKeyboardButton(text="➕ আরও ছবি দেব", callback_data="pst:more")])
    await message.answer(f"{count}টি ছবি পেয়েছি। আরও ছবি আপলোড দেবেন?",
                         reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("pst:"))
async def choose(query: CallbackQuery, bot: Bot):
    await query.answer()
    uid, action = query.from_user.id, query.data[4:]
    state = _wait.get(uid)
    if not state:
        return await query.message.answer("বোতামটি পুরোনো। আবার /poster দিন।")
    if action == "x":
        _wait.pop(uid, None)
        return await query.message.answer("বাতিল করা হলো।")
    if action == "text":
        state.update(step=0, t=time.time())
        return await query.message.answer(ASK_TEXT[0])
    if action == "more":
        state["t"] = time.time()
        return await query.message.answer("আরও ছবি পাঠান।")
    if len(state["photos"]) >= 2:
        await _build(query.message, bot, uid, action == "right")


ASK_TEXT = ("✏️ ১/৩: উপরের ছোট লেখা (এখন: Cinematic)। না বদলালে - লিখুন, বাদ দিতে: নেই",
            "✏️ ২/৩: বড় শিরোনাম (এখন: Lightroom Preset)। না বদলালে - লিখুন",
            "✏️ ৩/৩: নিচের লাইন (Blur Background ...)। না বদলালে - লিখুন, বাদ দিতে: নেই")


def _editing(message: Message) -> bool:
    state = _state(message)
    return bool(state and state.get("step") is not None and message.text and not message.text.startswith("/"))


@router.message(_editing)
async def edit_text(message: Message):
    state = _wait[message.from_user.id]
    step, text = state["step"], message.text.strip()[:70]
    key = ("top", "title", "sub")[step]
    if text == "নেই" and key != "title":
        state[key] = ""
    elif text not in ("-", "নেই"):
        state[key] = text
    state.update(step=step + 1 if step < 2 else None, t=time.time())
    if state["step"] is not None:
        return await message.answer(ASK_TEXT[state["step"]])
    await message.answer("✅ লেখা ঠিক হয়েছে।")
    if len(state["photos"]) >= 2:
        await _ask(message, state)


@router.message(F.text.in_({"তৈরি", "তৈরী", "done"}), lambda m: _state(m) is not None)
async def done(message: Message, bot: Bot):
    if len(_wait[message.from_user.id]["photos"]) < 2:
        return await message.answer("২টির কম ছবিতে পোস্টার হয় না। আরও ছবি পাঠান।")
    await _ask(message, _wait[message.from_user.id])
