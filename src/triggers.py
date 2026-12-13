"""When should the bot speak?"""

from __future__ import annotations

import random
import re

REPLY_CHANCE = 0.055
MEDIA_REPLY_CHANCE = 0.30
RANDOM_COOLDOWN = 75.0


def _text_of(msg) -> str:
    return msg.text or msg.caption or ""


def is_media(msg) -> bool:
    return bool(getattr(msg, "sticker", None) or getattr(msg, "animation", None))


def should_reply(
    update,
    bot_id: int,
    bot_username: str,
    *,
    now: float,
    last_reply: float = 0.0,
) -> tuple[bool, str]:
    """Return ``(reply, reason)``.

    ``reason`` is one of ``direct``, ``media``, ``random`` or ``none``.
    """
    msg = update.effective_message
    if msg is None:
        return False, "none"

    replied = getattr(msg, "reply_to_message", None)
    if replied and getattr(replied, "from_user", None):
        if replied.from_user.id == bot_id:
            return True, "direct"

    text = _text_of(msg)
    mention = f"@{bot_username}".lower()
    if mention and mention in text.lower():
        return True, "direct"

    # A sticker or a GIF is a social invitation; answer it more eagerly, but
    # still not every time.
    if is_media(msg):
        if random.random() < MEDIA_REPLY_CHANCE:
            return True, "media"
        return False, "none"

    if now - last_reply < RANDOM_COOLDOWN:
        return False, "none"
    if random.random() < REPLY_CHANCE:
        return True, "random"
    return False, "none"


def mentioned_text(update, bot_username: str) -> str:
    msg = update.effective_message
    text = _text_of(msg)
    if not text:
        return ""
    return re.sub(rf"@{re.escape(bot_username)}", " ", text, flags=re.IGNORECASE).strip()
