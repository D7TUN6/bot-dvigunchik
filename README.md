# dvigunchik-bot

A Markov chain Telegram bot (Python) that learns from chat history and replies
in the style of the people it learns from.

## How it works

- The bot reads every message in a chat, tokenizes the text (words,
  punctuation, emoji runs) and stores trigrams `(word1, word2 -> next_word)`
  with accumulated weights in SQLite (`markov_edges`).
- It replies when replied to, when mentioned with `@username`, or with a 5%
  probability (see `src/triggers.py`).
- When generating, it picks a starting bigram from the message seed (or a
  random one), then walks the chain picking the next token weighted by
  frequency. Reply length is random, from 7 to 17 tokens.
- A daily `decay` job removes edges with weight 1 that have not been used for
  more than 30 days.

Storage: a single table `markov_edges(chat_id, word1, word2, next_word,
weight, last_used)`. Data is split by `chat_id`, so the bot learns
independently in each chat.

## Install and run

```bash
pip install -r requirements.txt
BOT_TOKEN="<token>" python3 main.py
```

### Migrate from a legacy JSON brain to SQLite

```bash
DB_PATH=./brain_v2.db MIGRATE_JSON=./brain_v2.json MIGRATE_CHAT_ID=-100123 python3 main.py
```

## Configuration (environment variables)

- `BOT_TOKEN` (required): bot token from @BotFather
- `BOT_API_URL` (optional): custom Bot API server, e.g. `http://localhost:8081`
- `DB_PATH` (optional): SQLite database path, defaults to `brain_v2.db`
- `MIGRATE_JSON` (optional): JSON brain path for a one-time migration
- `MIGRATE_CHAT_ID` (optional): `chat_id` to import the JSON into, defaults to 0

## Project layout

```
main.py              bot entry point
src/
  __init__.py
  db.py              DB schema and JSON migration
  markov.py          learning, generation, decay
  tokenizer.py       text tokenization
  triggers.py        decide whether to reply
requirements.txt     Python dependencies
clearjson.py         convert a Telegram export to brain.json
update_brain.py      merge Telegram exports into brain_v2.json
deploy_update.sh     incremental production brain deploy (systemd)
```

Training data (`brain_v2.db`, `brain*.json`, `newdata/`, Telegram exports) is
excluded from the repository via `.gitignore` and must never be pushed to
GitHub.

## License

MIT