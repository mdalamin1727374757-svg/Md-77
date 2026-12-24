"""V12 বাড়তি ফিচার: লাইব্রেরি, ট্র্যাকিং, PDF রসিদ, ড্যাশবোর্ড, মার্কেটিং। তালিকা: /more"""
import asyncio
import io
import logging
import re
import time
from datetime import datetime, timedelta

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message
from PIL import Image, ImageDraw, ImageFont

from admins import ADMIN_IDS, is_admin, is_owner
from config import config
from db import db, get_setting

router = Router()
PRIORITY = 40
PRIVATE = F.chat.type == "private"
for sql in (
        "CREATE TABLE IF NOT EXISTS x_review_photos(product_id INT, user_id INT, file_id TEXT, PRIMARY KEY(product_id,user_id))",
        "CREATE TABLE IF NOT EXISTS x_sources(user_id INT PRIMARY KEY, source TEXT)",
        "CREATE TABLE IF NOT EXISTS x_reminded(order_id INT PRIMARY KEY)",
        "CREATE TABLE IF NOT EXISTS x_flash(product_id INT PRIMARY KEY, old_price REAL, sale_price REAL, ends REAL)",
        "CREATE TABLE IF NOT EXISTS x_birthday(user_id INT PRIMARY KEY, day TEXT, greeted INT DEFAULT 0)"):
    db.execute(sql)

USER_HELP = """✨ বাড়তি সুবিধা
/library · আমার কেনা প্রিসেট
/track · অর্ডারের অবস্থা
/invoicepdf ORDER_CODE · PDF রসিদ
/find নাম বা ক্যাটাগরি [সর্বোচ্চ দাম] · প্রিসেট খোঁজা
/gallery · Before/After গ্যালারি
/guide · কেনা ও ইনস্টলের গাইড
/leaderboard · রেফারেল তালিকা
/birthday 25/12 · জন্মদিনের শুভেচ্ছা (/birthday off)
ছবির ক্যাপশনে /review_photo PRODUCT_ID · ছবিসহ রিভিউ
/reviewphotos PRODUCT_ID · ক্রেতাদের ছবি"""
ADMIN_HELP = """
\n👑 Owner
/dashboard · ইউজার, বিক্রি, গ্রাফ, Pending
/besttime · বেশি অর্ডার আসার সময়
/postlink নাম · পোস্টের ট্র্যাকিং লিংক
/offer ক্যাটাগরি | লেখা · ওই ক্রেতাদের অফার
/vipoffer লেখা · VIP অফার
/flash PRODUCT_ID দাম ঘণ্টা · Flash Sale
/announce PRODUCT_ID · চ্যানেলে নতুন প্রিসেট ঘোষণা
লেখায় রিপ্লাই দিয়ে /setguide · গাইড বসানো
ছবিতে রিপ্লাই দিয়ে /wm · ওয়াটারমার্ক
/proofread লেখা · AI বানান যাচাই"""
OWNER = lambda m: bool(m.from_user) and is_owner(m.from_user.id)


@router.message(Command("more"), PRIVATE)
async def more(message: Message):
    await message.answer(USER_HELP + (ADMIN_HELP if is_owner(message.from_user.id) else ""))


def _bought(uid):
    return db.execute("""SELECT o.order_code,p.id,p.name FROM shop_orders o JOIN shop_products p ON p.id=o.product_id
        WHERE o.user_id=? AND (o.payment_status='Approved' OR (p.is_free=1 AND o.status='Completed'))
        ORDER BY o.id DESC""", (uid,)).fetchall()


@router.message(Command("library"), PRIVATE)
async def library(message: Message):
    rows = _bought(message.from_user.id)
    await message.answer("📚 আপনার লাইব্রেরি\n" + "\n".join(f"{n}\n/download {c}" for c, _, n in rows[:30])
                         if rows else "এখনো কোনো প্রিসেট নেই।")


def _stage(status, pay):
    if status == "Cancelled":
        return "❌ বাতিল"
    if status == "Completed":
        return "✅ ডেলিভারি হয়েছে"
    if pay == "Approved":
        return "📦 অনুমোদিত, ডেলিভারি চলছে"
    if pay == "Rejected":
        return "⚠️ পেমেন্ট বাতিল হয়েছে"
    return "⏳ পেমেন্ট যাচাইয়ের অপেক্ষায়"


@router.message(Command("track"), PRIVATE)
async def track(message: Message):
    rows = db.execute("SELECT order_code,status,payment_status FROM shop_orders WHERE user_id=? ORDER BY id DESC LIMIT 10",
                      (message.from_user.id,)).fetchall()
    await message.answer("\n".join(f"{c}: {_stage(s, p)}" for c, s, p in rows) or "কোনো অর্ডার নেই।")


def invoice_pdf(lines) -> bytes:
    page = Image.new("RGB", (1240, 1754), "white")
    draw = ImageDraw.Draw(page)
    draw.text((100, 100), "MAX IDEATOR - Order Receipt", font=ImageFont.load_default(56), fill="black")
    for i, line in enumerate(lines):
        draw.text((100, 250 + i * 70), line, font=ImageFont.load_default(34), fill="black")
    out = io.BytesIO()
    page.save(out, "PDF", resolution=150)
    return out.getvalue()


@router.message(Command("invoicepdf"), PRIVATE)
async def invoicepdf(message: Message, command: CommandObject):
    code = (command.args or "").strip().upper()
    row = db.execute("""SELECT p.id,p.name,o.amount,o.status,o.payment_status,o.created FROM shop_orders o
        JOIN shop_products p ON p.id=o.product_id WHERE o.order_code=? AND o.user_id=?""",
                     (code, message.from_user.id)).fetchone()
    if not row:
        return await message.answer("ব্যবহার: /invoicepdf ORDER_CODE (নিজের অর্ডার)")
    pid, name, amount, status, pay, created = row
    data = invoice_pdf([f"Order: {code}", f"Product: {name if name.isascii() else f'Preset #{pid}'}",
                        f"Amount: BDT {amount:g}", f"Payment: {pay}", f"Status: {status}",
                        f"Date: {datetime.fromtimestamp(created, config.tz):%Y-%m-%d %H:%M}",
                        "Not proof of payment unless Payment is Approved."])
    await message.answer_document(BufferedInputFile(data, f"{code}.pdf"))


def search(term: str, max_price=None):
    like = f"%{term}%"
    return db.execute("""SELECT id,name,price,is_free FROM shop_products WHERE active=1
        AND (name LIKE ? OR category LIKE ? OR description LIKE ?) AND (? IS NULL OR is_free=1 OR price<=?)
        ORDER BY created DESC LIMIT 10""", (like, like, like, max_price, max_price)).fetchall()


@router.message(Command("find"), PRIVATE)
async def find(message: Message, command: CommandObject):
    words = (command.args or "").split()
    limit = float(words.pop()) if words and words[-1].isdecimal() else None
    rows = search(" ".join(words), limit)
    if not rows:
        return await message.answer("কিছু পাওয়া যায়নি।")
    await message.answer("🔎 ফলাফল:", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text=f"{n[:35]} · {'Free' if f else f'{p:g}৳'}", callback_data=f"shop:product:{i}")] for i, n, p, f in rows]))


@router.message(Command("gallery"), PRIVATE)
async def gallery(message: Message):
    rows = db.execute("""SELECT id,name,preview_file_id,preview_type FROM shop_products
        WHERE active=1 AND preview_file_id IS NOT NULL ORDER BY created DESC LIMIT 6""").fetchall()
    if not rows:
        return await message.answer("গ্যালারিতে এখনো ছবি নেই।")
    for pid, name, fid, kind in rows:
        send = message.answer_video if kind == "video" else message.answer_photo
        await send(fid, caption=name, reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="দেখুন / কিনুন", callback_data=f"shop:product:{pid}")]]))


@router.message(Command("guide"), PRIVATE)
async def guide(message: Message):
    await message.answer((db.execute("SELECT value FROM shop_settings WHERE key='guide'").fetchone() or (None,))[0] or
                         "১. প্রিসেট বেছে অর্ডার করুন\n২. টাকা পাঠিয়ে Transaction ID দিন\n৩. অনুমোদনের পর ফাইল পাবেন\n"
                         "৪. ZIP খুলে প্রিসেট ফাইল Lightroom-এ Import করুন")


@router.message(Command("setguide"), PRIVATE, OWNER)
async def setguide(message: Message):
    source = message.reply_to_message
    if not source or not source.text:
        return await message.answer("গাইডের লেখায় রিপ্লাই দিয়ে /setguide লিখুন।")
    db.execute("INSERT OR REPLACE INTO shop_settings VALUES('guide',?)", (source.text[:4000],))
    await message.answer("✅ গাইড বসানো হয়েছে।")


@router.message(Command("leaderboard"), PRIVATE)
async def leaderboard(message: Message):
    rows = db.execute("""SELECT COALESCE(p.full_name,'User'),COUNT(*) c FROM shop_referrals r
        LEFT JOIN shop_profiles p ON p.user_id=r.referrer_id WHERE r.rewarded=1
        GROUP BY r.referrer_id ORDER BY c DESC LIMIT 10""").fetchall()
    await message.answer("🏆 সেরা রেফারার\n" + "\n".join(f"{i}. {n}: {c}" for i, (n, c) in enumerate(rows, 1))
                         if rows else "এখনো কোনো সফল রেফারেল নেই।")


@router.message(Command("birthday"), PRIVATE)
async def birthday(message: Message, command: CommandObject):
    arg, uid = (command.args or "").strip().lower(), message.from_user.id
    if arg == "off":
        db.execute("DELETE FROM x_birthday WHERE user_id=?", (uid,))
        return await message.answer("মুছে ফেলা হয়েছে।")
    try:
        day = datetime.strptime(arg + "/2000", "%d/%m/%Y")
    except ValueError:
        return await message.answer("ব্যবহার: /birthday 25/12 · বন্ধ: /birthday off")
    db.execute("INSERT OR REPLACE INTO x_birthday(user_id,day) VALUES(?,?)", (uid, f"{day:%m-%d}"))
    await message.answer("✅ সেভ হয়েছে।")


@router.message(F.photo, F.caption.startswith("/review_photo"), PRIVATE)
async def review_photo(message: Message):
    parts, uid = message.caption.split(), message.from_user.id
    if len(parts) < 2 or not parts[1].isdigit() or int(parts[1]) not in {p for _, p, _ in _bought(uid)}:
        return await message.answer("শুধু কেনা প্রিসেটে: /review_photo PRODUCT_ID")
    db.execute("INSERT OR REPLACE INTO x_review_photos VALUES(?,?,?)", (int(parts[1]), uid, message.photo[-1].file_id))
    await message.answer(f"✅ ছবি জমা হয়েছে। রেটিং দিতে: /review {parts[1]} 5 আপনার মতামত")


@router.message(Command("reviewphotos"), PRIVATE)
async def reviewphotos(message: Message, command: CommandObject):
    arg = (command.args or "").strip()
    rows = db.execute("SELECT file_id FROM x_review_photos WHERE product_id=? LIMIT 5",
                      (arg if arg.isdigit() else -1,)).fetchall()
    for (fid,) in rows:
        await message.answer_photo(fid)
    if not rows:
        await message.answer("কোনো ছবি নেই।")


def sales(days: int) -> list:
    """শেষ days দিনের প্রতিদিনের অনুমোদিত বিক্রি।"""
    today = datetime.now(config.tz).date()
    totals = {today - timedelta(days=i): 0.0 for i in range(days - 1, -1, -1)}
    for created, amount in db.execute("SELECT created,amount FROM shop_orders WHERE payment_status='Approved'").fetchall():
        day = datetime.fromtimestamp(created, config.tz).date()
        if day in totals:
            totals[day] += amount
    return list(totals.items())


def chart(data) -> bytes:
    img = Image.new("RGB", (1200, 600), "white")
    draw = ImageDraw.Draw(img)
    top, step = max([v for _, v in data] + [1]), 1140 / len(data)
    for i, (day, value) in enumerate(data):
        x = 30 + i * step
        draw.rectangle((x + 2, 540 - 460 * value / top, x + step - 2, 540), fill=(240, 180, 20))
        if i % 5 == 0:
            draw.text((x, 550), f"{day:%d/%m}", font=ImageFont.load_default(18), fill="black")
    draw.text((30, 20), f"Approved sales, {len(data)} days (max day {top:g})", font=ImageFont.load_default(28), fill="black")
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


@router.message(Command("dashboard"), PRIVATE, OWNER)
async def dashboard(message: Message):
    now = time.time()
    one = lambda q, *a: db.execute(q, a).fetchone()[0]
    data = sales(30)
    top = db.execute("""SELECT p.name,COUNT(*) c FROM shop_orders o JOIN shop_products p ON p.id=o.product_id
        WHERE o.payment_status='Approved' GROUP BY p.id ORDER BY c DESC LIMIT 3""").fetchall()
    pending = db.execute("""SELECT order_code,amount FROM shop_orders WHERE status='Pending' AND payment_status='Pending'
        ORDER BY id DESC LIMIT 10""").fetchall()
    sources = db.execute("""SELECT s.source,COUNT(DISTINCT s.user_id),COUNT(DISTINCT o.user_id) FROM x_sources s
        LEFT JOIN shop_orders o ON o.user_id=s.user_id AND o.payment_status='Approved' GROUP BY s.source""").fetchall()
    text = (f"📊 ইউজার: {one('SELECT COUNT(*) FROM shop_profiles')} · ৭ দিনে নতুন: "
            f"{one('SELECT COUNT(*) FROM shop_profiles WHERE joined>?', now - 7 * 86400)} · ৩০ দিনে অর্ডার করেছে: "
            f"{one('SELECT COUNT(DISTINCT user_id) FROM shop_orders WHERE created>?', now - 30 * 86400)}\n"
            f"💰 আজ: {data[-1][1]:g} · ৭ দিন: {sum(v for _, v in data[-7:]):g} · ৩০ দিন: {sum(v for _, v in data):g}\n"
            "🔥 সেরা: " + (", ".join(f"{n} ({c})" for n, c in top) or "—") +
            "\n⏳ Pending: " + (", ".join(f"{c} ({a:g})" for c, a in pending) or "—") +
            "".join(f"\n🔗 {s}: {u} জন, ক্রেতা {b}" for s, u, b in sources))
    await message.answer(text[:4000])
    await message.answer_photo(BufferedInputFile(chart(data), "sales.png"))


@router.message(Command("besttime"), PRIVATE, OWNER)
async def besttime(message: Message):
    hours = {}
    for (created,) in db.execute("SELECT created FROM shop_orders").fetchall():
        hour = datetime.fromtimestamp(created, config.tz).hour
        hours[hour] = hours.get(hour, 0) + 1
    best = sorted(hours.items(), key=lambda x: -x[1])[:3]
    await message.answer("⏰ বেশি অর্ডার আসে:\n" + "\n".join(f"{h:02d}:00 · {n}টি" for h, n in best)
                         if best else "এখনো যথেষ্ট তথ্য নেই।")


def record_source(uid: int, payload: str):
    """/start src_নাম — প্রথম যে পোস্টের লিংক থেকে এসেছে সেটি রাখে।"""
    if payload.startswith("src_"):
        db.execute("INSERT OR IGNORE INTO x_sources VALUES(?,?)", (uid, payload[4:44]))


@router.message(Command("postlink"), PRIVATE, OWNER)
async def postlink(message: Message, command: CommandObject, bot: Bot):
    name = (command.args or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,30}", name):
        return await message.answer("ইংরেজি অক্ষরে নাম দিন: /postlink eid_offer")
    await message.answer(f"https://t.me/{(await bot.get_me()).username}?start=src_{name}")


async def _send_many(bot, users, text):
    sent = 0
    for uid in users:
        try:
            await bot.send_message(uid, text + "\n\nঅফার বন্ধ করতে: /promotions off")
            sent += 1
        except TelegramAPIError:
            pass
        await asyncio.sleep(0.08)
    return sent


@router.message(Command("offer"), PRIVATE, OWNER)
async def offer(message: Message, command: CommandObject, bot: Bot):
    category, _, text = (command.args or "").partition("|")
    if not category.strip() or not text.strip():
        return await message.answer("ব্যবহার: /offer ক্যাটাগরি | লেখা")
    users = [r[0] for r in db.execute("""SELECT DISTINCT o.user_id FROM shop_orders o JOIN shop_products p ON p.id=o.product_id
        JOIN shop_profiles u ON u.user_id=o.user_id WHERE u.promo_enabled=1 AND o.payment_status='Approved'
        AND p.category=?""", (category.strip(),)).fetchall()]
    await message.answer(f"✅ {await _send_many(bot, users, text.strip())} জনকে পাঠানো হয়েছে।")


@router.message(Command("vipoffer"), PRIVATE, OWNER)
async def vipoffer(message: Message, command: CommandObject, bot: Bot):
    if not command.args:
        return await message.answer("ব্যবহার: /vipoffer লেখা")
    users = [r[0] for r in db.execute(
        "SELECT user_id FROM shop_profiles WHERE promo_enabled=1 AND vip_level!='Regular'").fetchall()]
    await message.answer(f"✅ {await _send_many(bot, users, command.args)} জন VIP-কে পাঠানো হয়েছে।")


@router.message(Command("flash"), PRIVATE, OWNER)
async def flash(message: Message, command: CommandObject):
    try:
        pid, price, hours = (command.args or "").split()
        pid, price, hours = int(pid), float(price), float(hours)
        row = db.execute("SELECT price FROM shop_products WHERE id=? AND active=1 AND is_free=0", (pid,)).fetchone()
        busy = db.execute("SELECT 1 FROM x_flash WHERE product_id=?", (pid,)).fetchone()
        if not row or busy or not 0 < price < row[0] or not 0 < hours <= 720:
            raise ValueError
    except ValueError:
        return await message.answer("ব্যবহার: /flash PRODUCT_ID কম_দাম ঘণ্টা (একই পণ্যে একটি সেল)")
    db.execute("INSERT INTO x_flash VALUES(?,?,?,?)", (pid, row[0], price, time.time() + hours * 3600))
    db.execute("UPDATE shop_products SET price=? WHERE id=?", (price, pid))
    await message.answer(f"⚡ সেল চালু: {row[0]:g} → {price:g}, {hours:g} ঘণ্টা।")


@router.message(Command("announce"), PRIVATE, OWNER)
async def announce(message: Message, command: CommandObject, bot: Bot):
    arg = (command.args or "").strip()
    row = db.execute("SELECT name,description,preview_file_id,preview_type FROM shop_products WHERE id=? AND active=1",
                     (arg if arg.isdigit() else -1,)).fetchone()
    if not row or not config.channel_id:
        return await message.answer("ব্যবহার: /announce PRODUCT_ID (চ্যানেল ID সেট থাকতে হবে)")
    name, description, fid, kind = row
    keys = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text="🛒 কিনুন", url=f"https://t.me/{(await bot.get_me()).username}?start=src_new{arg}")]])
    text = f"🆕 নতুন প্রিসেট: {name}\n\n{description}"[:1024]
    if fid:
        send = bot.send_video if kind == "video" else bot.send_photo
        await send(config.channel_id, fid, caption=text, reply_markup=keys)
    else:
        await bot.send_message(config.channel_id, text, reply_markup=keys)
    await message.answer("✅ ঘোষণা গেছে।")


def watermark(raw: bytes, text="MAX IDEATOR") -> bytes:
    base = Image.open(io.BytesIO(raw)).convert("RGBA")
    layer = Image.new("RGBA", base.size)
    draw = ImageDraw.Draw(layer)
    font = ImageFont.load_default(max(18, base.width // 14))
    for y in range(base.height // 8, base.height, max(40, base.height // 4)):
        draw.text((base.width // 2, y), text, font=font, fill=(255, 255, 255, 90), anchor="mm")
    out = io.BytesIO()
    Image.alpha_composite(base, layer).convert("RGB").save(out, "JPEG", quality=90)
    return out.getvalue()


@router.message(Command("wm"), PRIVATE, OWNER)
async def wm(message: Message, bot: Bot):
    source = message.reply_to_message
    if not source or not source.photo:
        return await message.answer("ছবিতে রিপ্লাই দিয়ে /wm লিখুন।")
    raw = (await bot.download(source.photo[-1])).read()
    await message.answer_photo(BufferedInputFile(await asyncio.to_thread(watermark, raw), "wm.jpg"))


@router.message(Command("proofread"), PRIVATE, OWNER)
async def proofread(message: Message, command: CommandObject):
    if not command.args:
        return await message.answer("ব্যবহার: /proofread লেখা")
    from ai_brain import generate_text
    try:
        result = await generate_text("লেখার বানান ও ভাষার ভুল ঠিক করে শুধু ঠিক করা লেখাটি দাও; নতুন তথ্য যোগ করবে না।",
                                     [{"role": "user", "parts": [{"text": command.args}]}], temperature=0)
    except Exception:
        result = ""
    await message.answer(result or "❌ AI এখন সাড়া দিচ্ছে না।")


async def tick(bot: Bot):
    now = time.time()
    for pid, old, sale, _ in db.execute("SELECT * FROM x_flash WHERE ends<=?", (now,)).fetchall():
        db.execute("UPDATE shop_products SET price=? WHERE id=? AND price=?", (old, pid, sale))
        db.execute("DELETE FROM x_flash WHERE product_id=?", (pid,))
    if get_setting("emergency_stop", "0") == "1":
        return
    for oid, uid, code in db.execute("""SELECT id,user_id,order_code FROM shop_orders o
            WHERE status='Pending' AND payment_status='Pending' AND created BETWEEN ? AND ?
            AND NOT EXISTS(SELECT 1 FROM shop_payments p WHERE p.order_id=o.id)
            AND NOT EXISTS(SELECT 1 FROM x_reminded r WHERE r.order_id=o.id)""",
                                     (now - 48 * 3600, now - 3 * 3600)).fetchall():
        db.execute("INSERT OR IGNORE INTO x_reminded VALUES(?)", (oid,))
        try:
            await bot.send_message(uid, f"🛒 আপনার অর্ডার {code} অসম্পূর্ণ আছে। দেখতে /track")
        except TelegramAPIError:
            pass
    today = datetime.now(config.tz)
    for uid, in db.execute("SELECT user_id FROM x_birthday WHERE day=? AND greeted!=?",
                           (f"{today:%m-%d}", today.year)).fetchall():
        db.execute("UPDATE x_birthday SET greeted=? WHERE user_id=?", (today.year, uid))
        try:
            await bot.send_message(uid, "🎂 শুভ জন্মদিন! MAX IDEATOR-এর পক্ষ থেকে শুভেচ্ছা।")
        except TelegramAPIError:
            pass


async def background(bot: Bot):
    while True:
        await tick(bot)
        await asyncio.sleep(60)
