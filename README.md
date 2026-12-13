# dvigunchik-bot (markov-bot)

A Markov-chain Telegram bot that learns from chat history and answers with
phrases from the same chat. It also collects stickers and GIFs and can send
them back.

## How it works

- Every text message (and media caption) is normalised and learned in
  real time. Links, phone numbers, e-mail addresses, advertisements, channel
  reposts and code dumps are rejected before they reach the database.
- The chain is third order: `(w1, w2, w3) -> next_word`. Sentence boundaries
  are stored as `<s>` / `</s>`, so generation can start and stop at real
  sentence edges.
- Reply length is random: most replies are short, occasionally a longer
  message is generated. The target length is soft — the bot always finishes
  the current sentence. It never cuts a word or an unfinished sentence.
- The bot speaks with ASCII emoticons and kaomoji (`:)`, `:(`, `:P`, `:D`,
  `:|`, `:/`, `:O`, `>:)`, `>:3`, `;3`, `UwU`, `OwO`, …). They are learned and
  generated like words, and about a third of text replies end with one.
  Unicode emoji learned from the chat are kept as well; if a reply already
  ends with emoji or a smiley, no second face is appended.
- A reply can be text, a sticker or a GIF. Stickers and animations seen in
  any chat are stored in the `media` table and picked randomly later.
- The bot replies when mentioned, when replied to, when a sticker/GIF is sent
  (with a higher chance), or randomly with a small probability. Random replies
  have a per-chat cooldown.
- A daily decay job removes rarely used edges and old deduplicated messages.

## Storage

SQLite, WAL mode. Tables:

- `markov_edges(chat_id, w1, w2, w3, next_word, weight, last_used)`
- `messages(chat_id, text_hash, text, first_seen, last_seen, seen_count)` —
  message-level deduplication; a message repeated within 6 hours is not
  learned again.
- `media(chat_id, kind, file_id, file_unique_id, set_name, emoji, ...)` —
  stickers and GIFs, deduplicated by `file_unique_id`.

Data is split by `chat_id`, so the bot learns independently in each chat.

## Install and run

```bash
pip install -r requirements.txt
BOT_TOKEN="<token>" python3 main.py
```

### Configuration (environment variables)

- `BOT_TOKEN` (required): bot token from @BotFather
- `BOT_API_URL` (optional): custom Bot API server, e.g. `http://localhost:8082`
- `DB_PATH` (optional): SQLite database path, defaults to `brain_v2.db`
- `MIGRATE_JSON` (optional): legacy JSON brain for a one-time import
- `MIGRATE_CHAT_ID` (optional): `chat_id` for the import, defaults to 0

## Maintenance

Stop the bot and run the cleanup script to remove junk, convert the legacy
order-2 table and shrink the SQLite file:

```bash
python3 tools/cleanup_db.py --db brain_v2.db
```

The script never prints message contents. It creates a fresh schema, filters
every stored token, deduplicates media and runs `VACUUM`.

## Project layout

```text
main.py                 bot entry point
src/
  __init__.py
  brain.py              learning, generation, media selection
  db.py                 schema, legacy migration
  schema.py             shared SQLite schema
  tokenizer.py          normalisation, junk filtering, tokenisation
  emoticons.py          ASCII smileys and masking
  triggers.py           reply decision
tools/cleanup_db.py     offline cleanup and VACUUM
requirements.txt        Python dependencies
```

Training data (`brain_v2.db`, `brain*.json`, `newdata/`, Telegram exports) is
excluded from the repository via `.gitignore` and must never be pushed to
GitHub.

## License

MIT


## Container

The repo ships a distroless `Containerfile`:

```sh
podman build -t docker.io/d7tun6/bot-dvigunchik:latest .
podman run --rm --userns=keep-id -v ./userdata:/data docker.io/d7tun6/bot-dvigunchik:latest
```

Code in the image is read-only at runtime; state lives in the `/data` mount.
Mount userdata at /data for brain_v2.db and bot.log.
