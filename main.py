import asyncio
import logging
import os
import signal

import aiosqlite
from telegram import BotCommand, Update
from telegram.ext import (
    Application,
    ContextTypes,
    MessageHandler,
    filters,
)

from src.db import init_schema, migrate_json_to_sqlite
from src.markov import decay, generate, learn
from src.triggers import should_reply

GEN_MIN = 7
GEN_MAX = 17
DECAY_INTERVAL = 86400

log = logging.getLogger("dvigunchik")


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if msg is None:
        return

    text = msg.text or msg.caption
    if not text or not text.strip():
        return

    db: aiosqlite.Connection = context.bot_data["db"]
    bot_id = context.bot_data["bot_id"]
    bot_username = context.bot_data["bot_username"]
    chat_id = msg.chat.id

    try:
        await learn(db, chat_id, text)
    except Exception as e:
        log.error("learn failed: %s", e)

    if not should_reply(update, bot_id, bot_username):
        return

    mention = f"@{bot_username}"
    seed = None
    if mention in text:
        seed = text.replace(mention, "")
    elif msg.reply_to_message and msg.reply_to_message.from_user and msg.reply_to_message.from_user.id == bot_id:
        seed = msg.reply_to_message.text or msg.reply_to_message.caption

    try:
        reply = await generate(db, chat_id, seed, GEN_MIN, GEN_MAX)
    except Exception as e:
        log.error("generate failed: %s", e)
        reply = None

    if reply:
        await msg.reply_text(reply)


async def decay_loop(app: Application):
    db: aiosqlite.Connection = app.bot_data["db"]
    while True:
        await asyncio.sleep(DECAY_INTERVAL)
        try:
            n = await decay(db)
            log.info("decay removed %d edges", n)
        except Exception as e:
            log.error("decay failed: %s", e)


async def post_init(app: Application):
    bot = app.bot
    me = await bot.get_me()
    app.bot_data["bot_id"] = me.id
    app.bot_data["bot_username"] = me.username or ""
    log.info("bot: @%s (id %d)", me.username, me.id)

    await bot.set_my_commands([
        BotCommand("start", "start"),
        BotCommand("help", "help"),
    ])


async def post_shutdown(app: Application):
    db: aiosqlite.Connection = app.bot_data.get("db")
    if db:
        await db.close()


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    db_path = os.environ.get("DB_PATH", "brain_v2.db")
    migrate_json = os.environ.get("MIGRATE_JSON")
    migrate_chat_id = int(os.environ.get("MIGRATE_CHAT_ID", "0"))
    bot_api_url = os.environ.get("BOT_API_URL", "")

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    db = loop.run_until_complete(aiosqlite.connect(db_path))
    loop.run_until_complete(db.execute("pragma journal_mode = wal"))
    loop.run_until_complete(db.execute("pragma synchronous = normal"))
    loop.run_until_complete(init_schema(db))

    if migrate_json:
        n = loop.run_until_complete(migrate_json_to_sqlite(db, migrate_json, migrate_chat_id))
        log.info("migration complete: %d edges", n)

    builder = Application.builder()
    if bot_api_url:
        log.info("using local bot api server: %s", bot_api_url)
        builder = builder.base_url(bot_api_url + "/bot")

    app = (
        builder
        .token(os.environ["BOT_TOKEN"])
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    app.bot_data["db"] = db

    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, handle_message))

    loop.run_until_complete(app.initialize())
    loop.run_until_complete(app.start())
    loop.run_until_complete(app.updater.start_polling(drop_pending_updates=True))

    stop_event = asyncio.Event()

    def _signal_handler(sig):
        log.info("received %s", sig.name)
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, _signal_handler, sig)

    loop.run_until_complete(asyncio.gather(
        decay_loop(app),
        stop_event.wait(),
    ))

    loop.run_until_complete(app.updater.stop())
    loop.run_until_complete(app.stop())
    loop.run_until_complete(app.shutdown())
    loop.run_until_complete(db.close())
    log.info("shutdown complete")


if __name__ == "__main__":
    main()
