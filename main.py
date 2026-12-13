import asyncio
import logging
import logging.handlers
import os
import random
import signal
import sys
import time
from pathlib import Path

import aiosqlite
from telegram import BotCommand, Update
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

BOT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BOT_DIR.parent))

from botcommon import FORCE_REPLY, stats_message  # noqa: E402
from src.brain import Brain  # noqa: E402
from src.db import init_schema, migrate_json_to_sqlite  # noqa: E402
from src.triggers import mentioned_text, should_reply  # noqa: E402

DECAY_INTERVAL = 86400

log = logging.getLogger("dvigunchik")

BAD_ENTITY_TYPES = {
    "url",
    "text_link",
    "email",
    "phone_number",
    "pre",
    "code",
    "bot_command",
    "cashtag",
}


def setup_logging() -> None:
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers.clear()

    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(fmt)
    root.addHandler(stream)

    try:
        filehandler = logging.handlers.RotatingFileHandler(
            os.environ.get("LOG_FILE") or BOT_DIR / "bot.log",
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        filehandler.setFormatter(fmt)
        root.addHandler(filehandler)
    except OSError as exc:  # pragma: no cover - only if the dir is read-only
        log.warning("cannot open bot.log: %s", exc)

    logging.getLogger("httpx").setLevel(logging.WARNING)


def _bad_entities(msg) -> bool:
    entities = list(getattr(msg, "entities", None) or [])
    entities += list(getattr(msg, "caption_entities", None) or [])
    for entity in entities:
        if getattr(entity, "type", "") in BAD_ENTITY_TYPES:
            return True
    return False


def _is_channel_post(msg) -> bool:
    if getattr(msg, "is_automatic_forward", False):
        return True
    chat = getattr(msg, "sender_chat", None)
    if chat is not None and getattr(chat, "type", "") == "channel":
        return True
    origin = getattr(msg, "forward_origin", None)
    if origin is not None and getattr(origin, "type", "") == "channel":
        return True
    fwd = getattr(msg, "forward_from_chat", None)
    if fwd is not None and getattr(fwd, "type", "") == "channel":
        return True
    return False


async def handle_force(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if msg is None:
        return
    await msg.reply_text(FORCE_REPLY)


async def handle_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if msg is None:
        return
    await msg.reply_text(stats_message("markov-bot"))
    brain: Brain = context.bot_data["brain"]
    try:
        stats = await brain.stats(msg.chat.id)
    except Exception as exc:  # pragma: no cover - diagnostics only
        log.warning("stats failed: %s", exc)
        return
    await msg.reply_text(
        "brain: {edges} edges, {messages} messages, "
        "media: {media}, cache: {cached_contexts} contexts".format(**stats)
    )


async def handle_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if msg is None:
        return
    await msg.reply_text("мяу. пиши в чат, я учусь и иногда отвечаю.")


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if msg is None:
        return

    bot_id: int = context.bot_data["bot_id"]
    bot_username: str = context.bot_data["bot_username"]
    brain: Brain = context.bot_data["brain"]
    chat_id = msg.chat.id

    if msg.from_user and msg.from_user.is_bot and msg.from_user.id != bot_id:
        # Do not feed other bots and do not start bot-to-bot loops.
        return
    if msg.from_user and msg.from_user.id == bot_id:
        return

    text = msg.text or msg.caption or ""
    has_media = bool(
        getattr(msg, "sticker", None)
        or getattr(msg, "animation", None)
        or (
            getattr(msg, "document", None) is not None
            and (msg.document.mime_type or "") == "image/gif"
        )
    )

    # Collect stickers and GIFs.  This happens even for messages that are not
    # otherwise interesting: the next reply may use one of them.
    try:
        sticker = getattr(msg, "sticker", None)
        animation = getattr(msg, "animation", None)
        document = getattr(msg, "document", None)
        if sticker is not None:
            await brain.add_media(
                chat_id,
                "sticker",
                sticker.file_id,
                sticker.file_unique_id,
                emoji=sticker.emoji,
                set_name=sticker.set_name,
                is_animated=sticker.is_animated,
                is_video=sticker.is_video,
            )
        elif animation is not None:
            await brain.add_media(
                chat_id,
                "animation",
                animation.file_id,
                animation.file_unique_id,
            )
        elif document is not None and (document.mime_type or "") == "image/gif":
            await brain.add_media(
                chat_id,
                "animation",
                document.file_id,
                document.file_unique_id,
            )
    except Exception as exc:
        log.error("media save failed: %s", exc)

    # Learning.  Never learn commands, channel reposts, advertisements,
    # messages with links/phones/e-mails or forwarded channel content.
    if (
        text
        and not text.startswith("/")
        and not _bad_entities(msg)
        and not _is_channel_post(msg)
        and not getattr(msg, "via_bot", None)
    ):
        try:
            learned = await brain.learn(chat_id, text)
            if learned:
                log.debug("learned %d edges from chat %s", learned, chat_id)
        except Exception as exc:
            log.error("learn failed: %s", exc)

    if not text and not has_media:
        # Service messages, joins, plain photos without a caption, etc.
        return

    now = time.monotonic()
    last_replies: dict[int, float] = context.bot_data.setdefault("last_reply", {})
    reply, reason = should_reply(
        update,
        bot_id,
        bot_username,
        now=now,
        last_reply=last_replies.get(chat_id, 0.0),
    )
    if not reply:
        return

    seed = None
    if reason == "direct":
        if bot_username and f"@{bot_username.lower()}" in text.lower():
            seed = mentioned_text(update, bot_username)
        elif msg.reply_to_message is not None:
            replied = msg.reply_to_message
            seed = replied.text or replied.caption or ""
    elif reason == "media":
        sticker = getattr(msg, "sticker", None)
        seed = sticker.emoji if sticker is not None else (text or None)
    else:
        seed = text[-300:] if text else None

    # Sometimes answer with a sticker or GIF instead of text.
    media_probability = {"direct": 0.08, "media": 0.58, "random": 0.20}.get(reason, 0.0)
    media = None
    if random.random() < media_probability:
        try:
            media = await brain.pick_media(chat_id)
        except Exception as exc:
            log.error("pick media failed: %s", exc)

    if media is not None:
        try:
            if media.kind == "sticker":
                await msg.reply_sticker(media.file_id)
            else:
                caption = None
                if random.random() < 0.40:
                    caption = await brain.generate(chat_id, seed)
                    if caption is not None:
                        caption = caption[:900]
                await msg.reply_animation(media.file_id, caption=caption)
            last_replies[chat_id] = now
            return
        except TelegramError as exc:
            log.warning("media reply failed (%s %s): %s", media.kind, media.file_unique_id, exc)
            try:
                await brain.drop_media(media.kind, media.file_unique_id)
            except Exception:
                pass
        except Exception as exc:
            log.error("media reply crashed: %s", exc)

    try:
        reply_text = await brain.generate(chat_id, seed)
    except Exception as exc:
        log.error("generate failed: %s", exc)
        reply_text = None

    if reply_text:
        try:
            await msg.reply_text(reply_text, disable_web_page_preview=True)
            last_replies[chat_id] = now
        except TelegramError as exc:
            log.warning("text reply failed: %s", exc)


async def decay_loop(app: Application):
    db: aiosqlite.Connection = app.bot_data["db"]
    brain: Brain = app.bot_data["brain"]
    while True:
        await asyncio.sleep(DECAY_INTERVAL)
        try:
            removed = await brain.decay()
            await db.execute("pragma incremental_vacuum")
            await db.execute("pragma wal_checkpoint(truncate)")
            await db.execute("pragma optimize")
            await db.commit()
            log.info("decay removed %d edges", removed)
        except Exception as exc:
            log.error("decay failed: %s", exc)


async def post_init(app: Application):
    bot = app.bot
    me = await bot.get_me()
    app.bot_data["bot_id"] = me.id
    app.bot_data["bot_username"] = me.username or ""
    app.bot_data["last_reply"] = {}
    log.info("bot: @%s (id %d)", me.username, me.id)

    await bot.set_my_commands(
        [
            BotCommand("start", "start"),
            BotCommand("help", "help"),
            BotCommand("force", "все боты пишут мяу"),
            BotCommand("stats", "статистика бота"),
        ]
    )


async def post_shutdown(app: Application):
    db: aiosqlite.Connection = app.bot_data.get("db")
    if db is not None:
        try:
            await db.execute("pragma optimize")
            await db.commit()
        except Exception:
            pass
        await db.close()


def main():
    setup_logging()

    db_path = os.environ.get("DB_PATH", "brain_v2.db")
    migrate_json = os.environ.get("MIGRATE_JSON")
    migrate_chat_id = int(os.environ.get("MIGRATE_CHAT_ID", "0"))
    bot_api_url = os.environ.get("BOT_API_URL", "")

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    raw_db = aiosqlite.connect(db_path)
    # Daemon thread, or a startup timeout hangs Py_Finalize and
    # systemd never sees the unit fail.
    raw_db.daemon = True
    db = loop.run_until_complete(raw_db)

    try:
        loop.run_until_complete(init_schema(db))

        if migrate_json:
            n = loop.run_until_complete(
                migrate_json_to_sqlite(db, migrate_json, migrate_chat_id)
            )
            log.info("migration complete: %d edges", n)

        brain = Brain(db)

        builder = Application.builder()
        if bot_api_url:
            log.info("using local bot api server: %s", bot_api_url)
            builder = builder.base_url(bot_api_url + "/bot")

        app = (
            builder.token(os.environ["BOT_TOKEN"])
            .post_init(post_init)
            .post_shutdown(post_shutdown)
            .build()
        )

        app.bot_data["db"] = db
        app.bot_data["brain"] = brain

        app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, handle_message))
        app.add_handler(CommandHandler("start", handle_start))
        app.add_handler(CommandHandler("help", handle_start))
        app.add_handler(CommandHandler("force", handle_force))
        app.add_handler(CommandHandler("stats", handle_stats))

        # initialize()/shutdown() skip post_init/post_shutdown in PTB,
        # so call it here: it fills bot_id and bot_username.
        loop.run_until_complete(app.initialize())
        loop.run_until_complete(post_init(app))
        loop.run_until_complete(app.start())
        loop.run_until_complete(app.updater.start_polling(drop_pending_updates=True))

        stop_event = asyncio.Event()

        def _signal_handler(sig):
            log.info("received %s", sig.name)
            stop_event.set()

        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, _signal_handler, sig)

        decay_task = asyncio.ensure_future(decay_loop(app))
        try:
            loop.run_until_complete(stop_event.wait())
        finally:
            decay_task.cancel()
            try:
                loop.run_until_complete(decay_task)
            except asyncio.CancelledError:
                pass

        loop.run_until_complete(app.updater.stop())
        loop.run_until_complete(app.stop())
        loop.run_until_complete(app.shutdown())
        loop.run_until_complete(post_shutdown(app))
        log.info("shutdown complete")
    finally:
        try:
            loop.run_until_complete(db.close())
        except Exception as exc:
            log.error("db close failed: %s", exc)


if __name__ == "__main__":
    main()
