import random

REPLY_CHANCE = 0.05


def should_reply(update, bot_id, bot_username):
    msg = update.effective_message
    if msg is None:
        return False

    if msg.reply_to_message and msg.reply_to_message.from_user and msg.reply_to_message.from_user.id == bot_id:
        return True

    text = msg.text or msg.caption or ""
    mention = f"@{bot_username}"
    if mention in text:
        return True

    return random.random() < REPLY_CHANCE
