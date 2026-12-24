"""অ্যাডমিনের Settings মেনু থেকে Telegram group/channel পরিচালনা।"""
import asyncio, re, time, logging
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import ChatMemberUpdated, Message
from aiogram.exceptions import TelegramAPIError
from admins import ADMIN_IDS
from config import config
from db import db, get_setting

import when as when_picker

router = Router()
ADMIN = lambda m: bool(m.from_user and m.from_user.id in ADMIN_IDS)
PRIVATE = lambda m: m.chat.type == "private"


def _parse_public_target(raw: str):
    raw = (raw or '').strip()
    m = re.fullmatch(r'(?:https?://)?t\.me/c/(\d{5,})(?:/\d+)*/?', raw)
    if m: return int('-100' + m.group(1))
    if re.search(r't\.me/(\+|joinchat/)', raw):
        raise ValueError('প্রাইভেট ইনভাইট লিংক থেকে চ্যাট চেনা যায় না। ওই চ্যানেলের একটি পোস্ট এখানে Forward করে, সেটিতে রিপ্লাই দিয়ে /target_add লিখুন, অথবা -100… ID দিন।')
    m = re.fullmatch(r'(?:https?://)?(?:www\.)?t\.me/([A-Za-z0-9_]{5,})/?', raw)
    if m: return '@' + m.group(1)
    if re.fullmatch(r'@[A-Za-z0-9_]{5,}', raw): return raw
    if re.fullmatch(r'-100\d{5,}', raw): return int(raw)
    raise ValueError('সঠিক পাবলিক t.me লিংক, @username অথবা -100… Chat ID দিন।')


async def _add_one(bot, raw) -> str:
    """একটি গ্রুপ/চ্যানেল যোগ করে; ফলাফলের এক লাইন ফেরত দেয়।"""
    try:
        chat = await bot.get_chat(_parse_public_target(str(raw)))
        if chat.type not in ('group', 'supergroup', 'channel'):
            return f'❌ {raw}: এটি গ্রুপ বা চ্যানেল নয়।'
        member = await bot.get_chat_member(chat.id, bot.id)
        if member.status not in ('administrator', 'creator'):
            return f'❌ {raw}: আগে বটকে অ্যাডমিন করুন।'
        if chat.type == 'channel' and getattr(member, 'can_post_messages', True) is False:
            return f'❌ {raw}: বটের "Post Messages" অনুমতি চালু করুন।'
        invite = chat.invite_link or (f'https://t.me/{chat.username}' if chat.username else '')
        db.execute('''INSERT INTO managed_chats(chat_id,title,username,chat_type,invite_link,added_at)
            VALUES(?,?,?,?,?,?) ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title,
            username=excluded.username,chat_type=excluded.chat_type,invite_link=excluded.invite_link''',
            (chat.id, chat.title or str(chat.id), chat.username or '', chat.type, invite, time.time()))
        return f'✅ যুক্ত হয়েছে: {chat.title} ({chat.type})\nChat ID: {chat.id}'
    except ValueError as e:
        return f'❌ {raw}: {e}'
    except TelegramAPIError:
        return f'❌ {raw}: খুঁজে পাওয়া যায়নি, বা বট সেখানে অ্যাডমিন নয়।'
    except Exception:
        logging.exception('target_add failed')
        return f'❌ {raw}: যোগ করা যায়নি।'


@router.my_chat_member()
async def bot_status_changed(event: ChatMemberUpdated, bot):
    """বটকে কোথাও অ্যাডমিন করলে: বট-অ্যাডমিন করলে নিজে যোগ হয়, অন্য কেউ করলে Owner-কে শুধু জানায়।"""
    chat, status = event.chat, event.new_chat_member.status
    if chat.type not in ('group', 'supergroup', 'channel') or status != 'administrator' \
            or event.old_chat_member.status == 'administrator':
        return
    by = event.from_user.id
    if by in ADMIN_IDS:
        text, to = await _add_one(bot, chat.id), by
    else:  # অচেনা কারও চ্যানেলে যেন আপনার পোস্ট নিজে নিজে না যায়
        text, to = (f'ℹ️ বটকে অ্যাডমিন করা হয়েছে: {chat.title}\nযোগ করতে চাইলে: /target_add {chat.id}', config.admin_id)
    try:
        await bot.send_message(to, text)
    except TelegramAPIError:
        logging.warning('চ্যাট যোগের খবর পাঠানো যায়নি: %s', chat.id)


async def id_from_link(bot, link: str) -> str:
    """পাবলিক লিংকের Chat ID জানায়; বের করা না গেলে কারণ।"""
    if not link:
        return ''
    try:
        chat = await bot.get_chat(_parse_public_target(link))
        return f'✅ {chat.title}\nChat ID: <এটি কপি করুন> {chat.id}\n\n'.replace('<এটি কপি করুন> ', '')
    except (ValueError, TelegramAPIError):
        return 'ℹ️ এই লিংক থেকে আইডি বের করা যায়নি (প্রাইভেট লিংক, বা বট অ্যাডমিন নয়)।\n\n'


async def add_link_and_id(bot, link: str, chat_id: str):
    """(সফল কি না, বার্তা)। আইডি দিলে সেটিই ধরা হয়; প্রাইভেট ইনভাইট লিংক সাথে সেভ হয়।"""
    if not chat_id and not link:
        return False, '❌ লিংক বা আইডি অন্তত একটি লাগবে।'
    invite = bool(re.search(r't\.me/(\+|joinchat/)', link))
    if chat_id and link and not invite:
        try:
            if (await bot.get_chat(_parse_public_target(link))).id != int(chat_id):
                return False, '❌ লিংক আর আইডি দুটি আলাদা চ্যাটের।'
        except (ValueError, TelegramAPIError):
            return False, '❌ লিংকটি যাচাই করা যায়নি।'
    result = await _add_one(bot, chat_id or link)
    ok = result.startswith('✅')
    if ok and invite:
        db.execute('UPDATE managed_chats SET invite_link=? WHERE chat_id=?', (link, int(chat_id)))
    return ok, result


@router.message(Command("target_add"), ADMIN, PRIVATE)
async def target_add(message: Message, bot):
    items = [x for x in re.split(r'[\s,]+', (message.text or '').partition(' ')[2]) if x]
    origin = getattr(getattr(message, 'reply_to_message', None), 'forward_origin', None)
    if not items and getattr(origin, 'chat', None):
        items = [origin.chat.id]
    if not items:
        return await when_picker.start_chat_add(message)
    if len(items) == 1 and ('t.me/' in str(items[0]) or str(items[0]).startswith('@')) and 't.me/c/' not in str(items[0]):
        await message.answer((await id_from_link(bot, str(items[0]))).strip() or '🔗 লিংক পেয়েছি।')
        return await when_picker.start_chat_add(message, str(items[0]))
    lines = [await _add_one(bot, raw) for raw in items[:20]]
    await message.answer('\n\n'.join(lines)[:4000])


def with_managed(targets: list, choice: str) -> list:
    """মূল গন্তব্যের সাথে যুক্ত করা সব চালু গ্রুপ/চ্যানেল (একই চ্যাট দুইবার নয়)।"""
    if get_setting('post_all_targets', '1') != '1':
        return list(targets)
    kinds = ([] if choice not in ('group', 'both') else ['group', 'supergroup']) + \
            ([] if choice not in ('channel', 'both') else ['channel'])
    seen = {str(t).lower() for t in targets}
    out = list(targets)
    for cid, user, typ in db.execute('SELECT chat_id,username,chat_type FROM managed_chats WHERE enabled=1 ORDER BY added_at').fetchall():
        if typ in kinds and str(cid) not in seen and f'@{user}'.lower() not in seen:
            out.append(cid)
    return out


@router.message(Command("target_list", "group_list"), ADMIN, PRIVATE)
async def target_list(message: Message):
    rows = db.execute('SELECT chat_id,title,chat_type,username,promo_on,reply_on,reaction_on,moderation_on,enabled,post_types FROM managed_chats ORDER BY added_at DESC').fetchall()
    if (message.text or '').startswith('/group_list'):
        rows = [r for r in rows if r[2] in ('group', 'supergroup')]
    if not rows: return await message.answer('এখনো কোনো গ্রুপ/চ্যানেল যোগ করা হয়নি। Settings → গ্রুপ ও চ্যানেল ম্যানেজার → যোগ করুন।')
    out = ['📋 যুক্ত গ্রুপ ও চ্যানেল:']
    for cid,title,typ,user,promo,reply,react,mod,enabled,post_types in rows:
        out.append(f'\n• {title} ({typ}) {"✅ চালু" if enabled else "⛔ বন্ধ"}\n  ID: {cid} {("@"+user) if user else ""}\n  Promo:{"ON" if promo else "OFF"} Reply:{"ON" if reply else "OFF"} Reaction:{"ON" if react else "OFF"} Moderation:{"ON" if mod else "OFF"}\n  পোস্টের ধরন: {post_types}')
    await message.answer('\n'.join(out)[:4000])


@router.message(Command("target_toggle"), ADMIN, PRIVATE)
async def target_toggle(message: Message):
    parts = (message.text or '').split()
    if len(parts) != 4 or not parts[1].lstrip('-').isdigit() or parts[2] not in ('promo','reply','reaction','moderation') or parts[3].lower() not in ('on','off'):
        return await message.answer('ব্যবহার: /target_toggle CHAT_ID promo|reply|reaction|moderation on|off')
    col = {'promo':'promo_on','reply':'reply_on','reaction':'reaction_on','moderation':'moderation_on'}[parts[2]]
    cur = db.execute(f'UPDATE managed_chats SET {col}=? WHERE chat_id=?', (int(parts[3].lower()=='on'), int(parts[1])))
    await message.answer('✅ সেটিং আপডেট হয়েছে।' if cur.rowcount else '❌ এই Chat ID তালিকায় নেই।')


@router.message(Command("target_remove"), ADMIN, PRIVATE)
async def target_remove(message: Message):
    raw = (message.text or '').partition(' ')[2].strip()
    if not raw.lstrip('-').isdigit(): return await message.answer('ব্যবহার: /target_remove CHAT_ID')
    cur = db.execute('DELETE FROM managed_chats WHERE chat_id=?', (int(raw),))
    await message.answer('✅ তালিকা থেকে সরানো হয়েছে।' if cur.rowcount else '❌ এই Chat ID তালিকায় নেই।')

# Extended per-target lifecycle, posting policy, activity and persistent schedules.
from datetime import datetime


def _activity(chat_id: int, action: str, status: str, details: str = ''):
    db.execute('INSERT INTO target_activity(chat_id,action,status,details,created) VALUES(?,?,?,?,?)',
               (int(chat_id), action, status, details[:500], time.time()))


@router.message(Command("target_enable"), ADMIN, PRIVATE)
async def target_enable(message: Message):
    raw = (message.text or '').partition(' ')[2].strip()
    if not raw.lstrip('-').isdigit(): return await message.answer('ব্যবহার: /target_enable CHAT_ID')
    cid = int(raw); cur = db.execute('UPDATE managed_chats SET enabled=1 WHERE chat_id=?', (cid,))
    if cur.rowcount: _activity(cid, 'enable', 'ok'); return await message.answer('✅ চ্যাট চালু করা হয়েছে।')
    await message.answer('❌ Chat ID তালিকায় নেই।')


@router.message(Command("target_disable"), ADMIN, PRIVATE)
async def target_disable(message: Message):
    raw = (message.text or '').partition(' ')[2].strip()
    if not raw.lstrip('-').isdigit(): return await message.answer('ব্যবহার: /target_disable CHAT_ID')
    cid = int(raw); cur = db.execute('UPDATE managed_chats SET enabled=0 WHERE chat_id=?', (cid,))
    if cur.rowcount: _activity(cid, 'disable', 'ok'); return await message.answer('⛔ চ্যাট বন্ধ করা হয়েছে; শিডিউলও পাঠানো হবে না।')
    await message.answer('❌ Chat ID তালিকায় নেই।')


@router.message(Command("target_edit"), ADMIN, PRIVATE)
async def target_edit(message: Message, bot):
    raw = (message.text or '').partition(' ')[2].strip().split(maxsplit=1)
    if len(raw) != 2 or not raw[0].lstrip('-').isdigit():
        return await message.answer('ব্যবহার: /target_edit CHAT_ID নতুন_শিরোনাম')
    cid, title = int(raw[0]), raw[1][:200]
    cur = db.execute('UPDATE managed_chats SET title=? WHERE chat_id=?', (title, cid))
    if cur.rowcount: _activity(cid, 'edit_title', 'ok', title); return await message.answer('✅ নাম আপডেট হয়েছে।')
    await message.answer('❌ Chat ID তালিকায় নেই।')


@router.message(Command("target_types"), ADMIN, PRIVATE)
async def target_types(message: Message):
    parts = (message.text or '').partition(' ')[2].split(maxsplit=1)
    if len(parts) != 2 or not parts[0].lstrip('-').isdigit():
        return await message.answer('ব্যবহার: /target_types CHAT_ID text,photo,video,document')
    allowed = {'text','photo','video','document','audio','animation'}
    types = [x.strip().lower() for x in parts[1].split(',') if x.strip()]
    if not types or set(types)-allowed:
        return await message.answer('সমর্থিত ধরন: '+', '.join(sorted(allowed)))
    cid=int(parts[0]); cur=db.execute('UPDATE managed_chats SET post_types=? WHERE chat_id=?', (','.join(sorted(set(types))),cid))
    if cur.rowcount: _activity(cid,'post_types','ok',','.join(types)); return await message.answer('✅ পোস্টের ধরন সংরক্ষিত হয়েছে।')
    await message.answer('❌ Chat ID তালিকায় নেই।')


@router.message(Command("target_activity"), ADMIN, PRIVATE)
async def target_activity(message: Message):
    raw=(message.text or '').partition(' ')[2].strip()
    if not raw.lstrip('-').isdigit(): return await message.answer('ব্যবহার: /target_activity CHAT_ID')
    rows=db.execute('SELECT action,status,details,created FROM target_activity WHERE chat_id=? ORDER BY id DESC LIMIT 20',(int(raw),)).fetchall()
    if not rows: return await message.answer('এখনো কোনো Activity Log নেই।')
    lines=['📊 Target Activity']
    for action,status,details,created in rows:
        lines.append(f"{datetime.fromtimestamp(created).strftime('%Y-%m-%d %H:%M')} · {action} · {status} · {details}")
    await message.answer('\n'.join(lines)[:3900])


def _route(cid, body):
    """Test Mode চালু থাকলে আসল Group/Channel-এ না গিয়ে শুধু Owner-এর কাছে যায়।"""
    if get_setting('test_mode','0')=='1':
        from config import config as _cfg
        return _cfg.admin_id, ('🧪 [TEST → %s]\n' % cid + body)[:4096]
    return cid, body[:4096]


def _allowed_types(cid: int) -> set:
    row = db.execute('SELECT post_types FROM managed_chats WHERE chat_id=?', (int(cid),)).fetchone()
    raw = (row[0] if row else '') or 'text,photo,video,document'
    return {x.strip() for x in raw.split(',') if x.strip()}


def _media_of(message: Message):
    """(ধরন, file_id) — শুধু ছবি/ভিডিও/ডকুমেন্ট/অডিও/অ্যানিমেশন; টেক্সট হলে ('text', None)।"""
    if message.photo: return 'photo', message.photo[-1].file_id
    if message.video: return 'video', message.video.file_id
    if message.animation: return 'animation', message.animation.file_id
    if message.audio: return 'audio', message.audio.file_id
    if message.document: return 'document', message.document.file_id
    return 'text', None


async def _send_kind(bot, cid, kind: str, file_id, body: str):
    """একটি টার্গেটে নির্দিষ্ট ধরনের পোস্ট পাঠায় (Test Mode চালু থাকলে শুধু Owner-এর কাছে)।"""
    target, text = _route(cid, body or '')
    if kind == 'text':
        return await bot.send_message(target, text)
    caption = text[:1024] or None
    send = {'photo': bot.send_photo, 'video': bot.send_video, 'animation': bot.send_animation,
            'audio': bot.send_audio, 'document': bot.send_document}[kind]
    return await send(target, file_id, caption=caption)


async def _broadcast(message: Message, bot, kind: str, file_id, body: str):
    rows = db.execute('SELECT chat_id,title FROM managed_chats WHERE enabled=1 ORDER BY added_at').fetchall()
    ok = failed = skipped = 0
    failed_ids = []
    for cid, title in rows:
        if kind not in _allowed_types(cid):  # /target_types-এর নিয়ম এখন সত্যিই কার্যকর
            skipped += 1; _activity(cid, 'broadcast', 'skipped', f'{kind} অনুমোদিত নয়'); continue
        try:
            await _send_kind(bot, cid, kind, file_id, body); ok += 1; _activity(cid, 'broadcast', 'sent', f'{kind}: {body[:100]}')
        except Exception as exc:
            failed += 1; failed_ids.append(cid); _activity(cid, 'broadcast', 'failed', str(exc)[:300]); logging.warning('Broadcast failed %s: %s', cid, exc)
    try:  # V20.3: ব্যর্থ চ্যাটগুলোতে /target_retry দিয়ে আবার পাঠানোর জন্য সংরক্ষণ
        from target_extras import save_failed
        save_failed(kind, file_id, body, failed_ids)
    except Exception:
        logging.exception('save_failed')
    await message.answer(f'📣 Broadcast শেষ ({kind})। সফল: {ok} · ব্যর্থ: {failed} · ধরন-নিয়মে বাদ: {skipped} · মোট সক্রিয়: {len(rows)}'
                         + (' \nব্যর্থগুলো আবার পাঠাতে: /target_retry' if failed_ids else ''))


@router.message(Command("target_broadcast"), ADMIN, PRIVATE)
async def target_broadcast(message: Message, bot):
    body = (message.text or '').partition(' ')[2].strip()
    if not body: return await message.answer('ব্যবহার: /target_broadcast আপনার পোস্টের লেখা\n(ছবি/ভিডিও/ফাইল পাঠাতে সেটি পাঠিয়ে ক্যাপশনে /target_broadcast লিখুন)')
    await _broadcast(message, bot, 'text', None, body)


@router.message(F.caption.startswith("/target_broadcast"), ADMIN, PRIVATE)
async def target_broadcast_media(message: Message, bot):
    kind, file_id = _media_of(message)
    if not file_id: return await message.answer('এই ধরনের ফাইল Broadcast করা যায় না।')
    await _broadcast(message, bot, kind, file_id, (message.caption or '').partition(' ')[2].strip())


def _next_monthly(send_at: float) -> float:
    import calendar
    dt = datetime.fromtimestamp(send_at, config.tz)
    year, month = dt.year + (dt.month // 12), dt.month % 12 + 1
    return dt.replace(year=year, month=month, day=min(dt.day, calendar.monthrange(year, month)[1])).timestamp()


@router.message(Command("target_schedule"), ADMIN, PRIVATE)
async def target_schedule(message: Message):
    # /target_schedule CHAT_ID YYYY-MM-DD HH:MM once|daily|weekly|monthly | text  (সময় বটের TIMEZONE অনুযায়ী)
    head, bar, body = (message.text or '').partition('|')
    words = head.split()
    if len(words) == 3 and words[1].lstrip('-').isdigit():  # তারিখ দেননি: CHAT_ID আর ধরন আছে
        return await when_picker.start(message, lambda value: target_schedule(message.model_copy(
            update={'text': f"{words[0]} {words[1]} {value} {words[2]} |{body}"}).as_(message.bot)))
    try:
        head, body = (message.text or '').partition('|')[::2]
        parts = head.strip().split(maxsplit=5)[1:] if head.strip().startswith('/') else head.strip().split(maxsplit=4)
        if len(parts) != 4 or not parts[0].lstrip('-').isdigit(): raise ValueError
        cid = int(parts[0])
        when = datetime.strptime(parts[1] + ' ' + parts[2], '%Y-%m-%d %H:%M').replace(tzinfo=config.tz).timestamp()
        repeat = parts[3].lower(); body = body.strip()
        if repeat not in {'once', 'daily', 'weekly', 'monthly'} or not body or when <= time.time(): raise ValueError
    except Exception:
        return await message.answer('ব্যবহার: /target_schedule CHAT_ID YYYY-MM-DD HH:MM once|daily|weekly|monthly | পোস্টের লেখা\n(সময় ভবিষ্যতের হতে হবে)')
    row = db.execute('SELECT title FROM managed_chats WHERE chat_id=? AND enabled=1', (cid,)).fetchone()
    if not row:
        return await message.answer('❌ চ্যাটটি নেই অথবা Disabled।')
    if 'text' not in _allowed_types(cid):
        return await message.answer('❌ এই চ্যাটে টেক্সট পোস্ট অনুমোদিত নয় (/target_types দেখুন)।')
    cur = db.execute('INSERT INTO target_schedules(chat_id,send_at,repeat_type,text,created_by,created) VALUES(?,?,?,?,?,?)',
                     (cid, when, repeat, body[:4096], message.from_user.id, time.time()))
    _activity(cid, 'schedule_create', 'ok', f'#{cur.lastrowid} {repeat}')
    shown = datetime.fromtimestamp(when, config.tz).strftime('%Y-%m-%d %H:%M')
    await message.answer(f'✅ শিডিউল তৈরি হয়েছে।\nID: {cur.lastrowid}\nচ্যাট: {row[0]} ({cid})\nসময়: {shown} ({config.tz.key}) · {repeat}\n'
                         f'লেখা: {body[:200]}\n\nভুল হলে মুছুন: /target_schedule_delete {cur.lastrowid} · বন্ধ: /target_schedule_toggle {cur.lastrowid} off')


@router.message(F.caption.startswith("/target_schedule"), ADMIN, PRIVATE)
async def target_schedule_media(message: Message):
    """ছবি/ভিডিও/ফাইল পাঠিয়ে ক্যাপশনে: /target_schedule CHAT_ID YYYY-MM-DD HH:MM once|daily|weekly|monthly | ক্যাপশন"""
    kind, file_id = _media_of(message)
    if not file_id: return await message.answer('এই ধরনের ফাইল শিডিউল করা যায় না।')
    head, bar, body = (message.caption or '').partition('|')
    words = head.split()
    if len(words) == 3 and words[1].lstrip('-').isdigit():  # তারিখ দেননি: CHAT_ID আর ধরন আছে
        return await when_picker.start(message, lambda value: target_schedule_media(message.model_copy(
            update={'caption': f"{words[0]} {words[1]} {value} {words[2]} |{body}"}).as_(message.bot)))
    try:
        head, body = (message.caption or '').partition('|')[::2]
        parts = head.strip().split()[1:]
        if len(parts) != 4 or not parts[0].lstrip('-').isdigit(): raise ValueError
        cid = int(parts[0])
        when = datetime.strptime(parts[1] + ' ' + parts[2], '%Y-%m-%d %H:%M').replace(tzinfo=config.tz).timestamp()
        repeat = parts[3].lower(); body = body.strip()
        if repeat not in {'once', 'daily', 'weekly', 'monthly'} or when <= time.time(): raise ValueError
    except Exception:
        return await message.answer('ব্যবহার: ফাইল পাঠিয়ে ক্যাপশনে লিখুন\n/target_schedule CHAT_ID YYYY-MM-DD HH:MM once|daily|weekly|monthly | ক্যাপশন (ঐচ্ছিক)')
    row = db.execute('SELECT title FROM managed_chats WHERE chat_id=? AND enabled=1', (cid,)).fetchone()
    if not row: return await message.answer('❌ চ্যাটটি নেই অথবা Disabled।')
    if kind not in _allowed_types(cid):
        return await message.answer(f'❌ এই চ্যাটে {kind} পোস্ট অনুমোদিত নয় (/target_types দেখুন)।')
    cur = db.execute('INSERT INTO target_schedules(chat_id,send_at,repeat_type,text,created_by,created,media_kind,media_file_id) VALUES(?,?,?,?,?,?,?,?)',
                     (cid, when, repeat, body[:1024], message.from_user.id, time.time(), kind, file_id))
    _activity(cid, 'schedule_create', 'ok', f'#{cur.lastrowid} {repeat} {kind}')
    shown = datetime.fromtimestamp(when, config.tz).strftime('%Y-%m-%d %H:%M')
    await message.answer(f'✅ মিডিয়া শিডিউল তৈরি হয়েছে।\nID: {cur.lastrowid}\nধরন: {kind}\nচ্যাট: {row[0]} ({cid})\nসময়: {shown} ({config.tz.key}) · {repeat}\n'
                         f'ক্যাপশন: {body[:200] or "—"}\n\nমুছুন: /target_schedule_delete {cur.lastrowid} · বন্ধ: /target_schedule_toggle {cur.lastrowid} off')


@router.message(Command("target_schedule_delete"), ADMIN, PRIVATE)
async def target_schedule_delete(message: Message):
    raw = (message.text or '').partition(' ')[2].strip()
    if not raw.isdigit(): return await message.answer('ব্যবহার: /target_schedule_delete SCHEDULE_ID')
    row = db.execute('SELECT chat_id FROM target_schedules WHERE id=?', (int(raw),)).fetchone()
    if not row: return await message.answer('❌ ID পাওয়া যায়নি।')
    db.execute('DELETE FROM target_schedules WHERE id=?', (int(raw),))
    _activity(row[0], 'schedule_delete', 'ok', f'#{raw}')
    await message.answer('🗑 Schedule মুছে ফেলা হয়েছে।')


@router.message(Command("target_schedules"), ADMIN, PRIVATE)
async def target_schedules(message: Message):
    rows=db.execute('SELECT id,chat_id,send_at,repeat_type,enabled,text,media_kind FROM target_schedules ORDER BY send_at LIMIT 30').fetchall()
    if not rows: return await message.answer('কোনো Target Schedule নেই।')
    await message.answer('\n'.join(f"#{i} · {cid} · {datetime.fromtimestamp(t, config.tz).strftime('%Y-%m-%d %H:%M')} · {r} · {'ON' if en else 'OFF'} · {('['+mk+'] ') if mk else ''}{txt[:45]}" for i,cid,t,r,en,txt,mk in rows)[:3900])


@router.message(Command("target_schedule_toggle"), ADMIN, PRIVATE)
async def target_schedule_toggle(message: Message):
    parts=(message.text or '').split()
    if len(parts)!=3 or not parts[1].isdigit() or parts[2].lower() not in {'on','off'}:
        return await message.answer('ব্যবহার: /target_schedule_toggle ID on|off')
    cur=db.execute('UPDATE target_schedules SET enabled=? WHERE id=?',(int(parts[2].lower()=='on'),int(parts[1])))
    await message.answer('✅ Schedule আপডেট হয়েছে।' if cur.rowcount else '❌ ID পাওয়া যায়নি।')


async def background(bot):
    """Persistent per-target schedules; retries transient failures and respects global emergency stop."""
    while True:
        if get_setting('emergency_stop','0')!='1':
            now=time.time()
            due=db.execute('''SELECT s.id,s.chat_id,s.send_at,s.repeat_type,s.text,c.enabled,s.media_kind,s.media_file_id
                FROM target_schedules s JOIN managed_chats c ON c.chat_id=s.chat_id
                WHERE s.enabled=1 AND s.send_at<=? ORDER BY s.send_at LIMIT 50''',(now,)).fetchall()
            for sid,cid,send_at,repeat,body,enabled,mkind,mfile in due:
                if not enabled: continue
                kind = mkind or 'text'
                if kind not in _allowed_types(cid):  # পরে ধরন বন্ধ করা হলে পাঠায় না, শিডিউল বন্ধ করে রাখে
                    db.execute('UPDATE target_schedules SET enabled=0 WHERE id=?', (sid,))
                    _activity(cid, 'scheduled_post', 'blocked', f'schedule #{sid}: {kind} অনুমোদিত নয়')
                    continue
                try:
                    await _send_kind(bot, cid, kind, mfile or None, body)
                    _activity(cid,'scheduled_post','sent',f'schedule #{sid}')
                    if repeat=='once': db.execute('DELETE FROM target_schedules WHERE id=?',(sid,))
                    else:
                        step = {'daily': 86400, 'weekly': 604800}.get(repeat)
                        nxt = send_at + step if step else _next_monthly(send_at)
                        while nxt<=now: nxt = nxt + step if step else _next_monthly(nxt)
                        db.execute('UPDATE target_schedules SET send_at=?,attempts=0 WHERE id=?',(nxt,sid))
                except Exception as exc:
                    db.execute('UPDATE target_schedules SET attempts=attempts+1,send_at=? WHERE id=?',(now+min(3600,60*(2**min(5,db.execute('SELECT attempts FROM target_schedules WHERE id=?',(sid,)).fetchone()[0]))),sid))
                    _activity(cid,'scheduled_post','failed',str(exc)[:300])
                    logging.exception('Target schedule #%s failed',sid)
        await asyncio.sleep(10)
