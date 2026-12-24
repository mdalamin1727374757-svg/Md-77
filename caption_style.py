"""ক্যাপশনের সাজ: **মোটা লাইন** আর "> " লাইনকে Telegram-এর bold ও quote বক্স বানায় (পাঠানোর মুহূর্তে)।"""
import random
import re
from difflib import SequenceMatcher

from aiogram.types import MessageEntity

STYLE_PROMPT = """
উত্তরের গঠন হুবহু এমন হবে (মাঝে ফাঁকা লাইন, প্রতিটি কোট-লাইনের শুরুতে "> "):
**🔥 Premium Lightroom Preset Pack 🍃**

> যারা এই প্রিমিয়াম Preset ফাইলটি নিতে আগ্রহী, তারা দ্রুত ইনবক্স করুন।

> 💎 এটি একটি Paid Preset Pack।
> 🛒 কিনতে আগ্রহীরা মেসেজ দিন।

**📩 আগ্রহীরা ইনবক্স করুন**
ছবি ও প্রিসেটের ধরনের সাথে মানানসই ইমোজি ব্যবহার করবে, শিরোনাম ও প্রথম কোটের ভাষা বিষয় অনুযায়ী বদলাতে পারো।
ফ্রি, বিনামূল্যে বা free শব্দ কোথাও লিখবে না। প্রতিবার ভিন্ন ইমোজি ও ভিন্ন বাক্য ব্যবহার করবে।"""


def _units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def render(text: str):
    """(পরিষ্কার লেখা, entities); এই সাজের লেখা না হলে None।"""
    if not text or not re.search(r"(?m)^> ", text) or "**" not in text:
        return None
    lines, entities, offset, quote = [], [], 0, None

    def close():
        nonlocal quote
        if quote is not None:
            entities.append(MessageEntity(type="blockquote", offset=quote, length=offset - 1 - quote))
            quote = None

    for raw in text.split("\n"):
        if raw.startswith("> "):
            line = raw[2:]
            if quote is None:
                quote = offset
        else:
            close()
            line = raw
        bold = re.fullmatch(r"\*\*(.+)\*\*", line)
        if bold:
            line = bold.group(1)
            entities.append(MessageEntity(type="bold", offset=offset, length=_units(line)))
        lines.append(line)
        offset += _units(line) + 1
    close()
    return "\n".join(lines), entities


def _apply(item, text_field: str, entity_field: str):
    done = render(getattr(item, text_field, None))
    if not done or getattr(item, entity_field, None):
        return item
    return item.model_copy(update={text_field: done[0], entity_field: done[1], "parse_mode": None})


async def style_middleware(make_request, bot, method):
    fields = type(method).model_fields
    if "media" in fields and isinstance(getattr(method, "media", None), list):
        method = method.model_copy(update={"media": [_apply(m, "caption", "caption_entities") for m in method.media]})
    elif "caption" in fields:
        method = _apply(method, "caption", "caption_entities")
    elif "text" in fields and "entities" in fields:
        method = _apply(method, "text", "entities")
    return await make_request(bot, method)


_ANGLES = ("সিনেমাটিক মুড", "ন্যাচারাল স্কিন টোন", "রঙের গভীরতা", "গোল্ডেন আওয়ারের আমেজ", "পোর্ট্রেট ছবি",
           "সোশ্যাল মিডিয়ার ফিড", "এক ট্যাপে এডিট", "ব্যাকগ্রাউন্ডের আবহ", "ট্রাভেল ও আউটডোর ছবি", "উৎসবের ছবি")
_recent: list = []  # শেষ কয়েকটি ক্যাপশন, যাতে পুনরাবৃত্তি না হয়
_turn = 0


def fresh_request() -> str:
    """প্রতিবার ভিন্ন বিষয়, আর আগের ক্যাপশনগুলো এড়ানোর অনুরোধ।"""
    global _turn
    angle = _ANGLES[_turn % len(_ANGLES)]
    _turn += 1
    ask = (f"\nএবারের বিষয়: {angle}। শিরোনাম, ইমোজি ও কোটের বাক্য নতুনভাবে লেখো; গঠন আর অর্থ একই থাকবে "
           "(উপরের নমুনার বাক্য হুবহু কপি করবে না)।")
    if _recent:
        ask += "\nএই আগের ক্যাপশনগুলোর মতো লিখবে না:\n" + "\n---\n".join(_recent)
    return ask


def remember(text: str):
    _recent.append(text[:300])
    del _recent[:-5]


_TITLES = ("🔥 Premium Lightroom Preset Pack 🍃", "✨ Cinematic Lightroom Preset ✨", "🌿 Natural Tone Preset Collection 🌿",
           "📸 Pro Photo Editing Preset 📸", "🌅 Golden Mood Preset Pack 🌅", "🎬 Movie Look Lightroom Preset 🎬")
_INTROS = ("এক ট্যাপে ছবিতে প্রিমিয়াম লুক পেতে ইনবক্স করুন।", "সাধারণ ছবিকে সিনেমার মতো সাজাতে আজই ইনবক্স করুন।",
           "পছন্দের রঙ আর আবহ চাইলে ইনবক্সে জানান।", "যারা এই Preset ফাইলটি নিতে আগ্রহী, তারা দ্রুত ইনবক্স করুন।",
           "আপনার ফিডকে আরও আকর্ষণীয় করতে ইনবক্স করুন।", "কম সময়ে সুন্দর এডিট চাইলে যোগাযোগ করুন।")
_PAID = ("> 💎 এটি একটি Paid Preset Pack।\n> 🛒 কিনতে আগ্রহীরা মেসেজ দিন।",
         "> 💰 প্রিমিয়াম Paid কালেকশন।\n> 🤝 দাম জানতে ইনবক্স করুন।",
         "> 🏷️ এটি একটি পেইড প্রিসেট।\n> ⚡ অর্ডার কনফার্ম হলেই ফাইল পাবেন।",
         "> 🔐 এক্সক্লুসিভ Paid ফাইল।\n> 📥 সংগ্রহ করতে যোগাযোগ করুন।",
         "> 👑 প্রিমিয়াম মানের পেইড প্যাক।\n> 💬 বিস্তারিত জানতে নক দিন।")
_CTA = ("**📩 আগ্রহীরা ইনবক্স করুন**", "**💌 নিতে চাইলে মেসেজ দিন**", "**📲 অর্ডার করতে ইনবক্সে আসুন**",
        "**🛒 সংগ্রহ করতে যোগাযোগ করুন**")
_count = random.randrange(1000)


def _plain(text: str) -> str:
    return "".join(ch for ch in text if ch.isalnum())


_FREE = re.compile(r"ফ্রি|বিনামূল্যে|\bfree\b", re.I)


def no_free(text: str) -> str:
    """ফ্রি-র কথা থাকা লাইন বাদ; ফাঁকা হয়ে যাওয়া অংশও বাদ।"""
    blocks = []
    for block in text.split("\n\n"):
        lines = [line for line in block.split("\n") if not _FREE.search(line)]
        if any(line.strip("> *") for line in lines):
            blocks.append("\n".join(lines))
    return no_free("\n\n".join(blocks))


def vary(text: str) -> str:
    """আগের মতো হলে নতুন করে সাজায়; Paid-নোট ও শেষ লাইন প্রতিবার ঘুরিয়ে বসায়।"""
    global _count
    _count += 1
    blocks = [b.strip() for b in text.split("\n\n") if b.strip()]
    head = _plain("".join(blocks[:2]))
    if any(SequenceMatcher(None, head, _plain("".join(old.split("\n\n")[:2]))).ratio() > 0.75 for old in _recent):
        blocks[:2] = [f"**{_TITLES[_count % len(_TITLES)]}**", "> " + _INTROS[_count % len(_INTROS)]]
    for i, block in enumerate(blocks[2:], 2):
        if block.startswith(">") and re.search("Paid|পেইড|💎", block):
            blocks[i] = _PAID[_count % len(_PAID)]
    if len(blocks) > 2 and blocks[-1].startswith("**"):
        blocks[-1] = _CTA[_count % len(_CTA)]
    return "\n\n".join(blocks)
