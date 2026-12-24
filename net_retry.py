"""api.telegram.org-এ সংযোগই না হলে (অনুরোধ যায়নি) আবার চেষ্টা; তাই পোস্ট দুবার যায় না।"""
import asyncio

from aiogram.exceptions import TelegramNetworkError


async def retry_connect(make_request, bot, method):
    for attempt in range(3):
        try:
            return await make_request(bot, method)
        except TelegramNetworkError as exc:
            if attempt == 2 or "Cannot connect to host" not in str(exc):
                raise
            await asyncio.sleep(2 * (attempt + 1))
