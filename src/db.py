import json
import logging
from collections import defaultdict

import aiosqlite

log = logging.getLogger(__name__)

SCHEMA = """
create table if not exists markov_edges (
    chat_id integer,
    word1 text not null,
    word2 text not null,
    next_word text not null,
    weight integer default 1,
    last_used timestamp default current_timestamp,
    primary key (chat_id, word1, word2, next_word)
);
create index if not exists idx_markov_search on markov_edges(chat_id, word1, word2);
create index if not exists idx_markov_decay on markov_edges(weight, last_used);
"""


async def init_schema(db: aiosqlite.Connection):
    await db.executescript(SCHEMA)
    await db.commit()


def _split_bigram(key: str):
    if '\x1f' in key:
        pos = key.index('\x1f')
        return key[:pos], key[pos + 1:]
    parts = key.split(' ', 1)
    if len(parts) == 2:
        return parts[0], parts[1]
    return None


async def migrate_json_to_sqlite(db: aiosqlite.Connection, json_path: str, chat_id: int) -> int:
    with open(json_path, 'r', encoding='utf-8') as f:
        brain = json.load(f)

    await db.execute("pragma synchronous = off")
    await db.execute("pragma journal_mode = wal")
    await db.execute("drop table if exists markov_import")
    await db.execute(
        "create table markov_import (word1 text not null, word2 text not null, next_word text not null, weight integer)"
    )
    await db.commit()

    BATCH = 5000
    rows = []

    for bigram, nexts in brain.items():
        pair = _split_bigram(bigram)
        if pair is None:
            continue
        w1, w2 = pair
        counts = defaultdict(int)
        for nw in nexts:
            counts[nw] += 1
        for next_word, weight in counts.items():
            rows.append((w1, w2, next_word, weight))
            if len(rows) >= BATCH:
                await _flush_batch(db, rows)
                rows.clear()

    if rows:
        await _flush_batch(db, rows)
        rows.clear()

    cursor = await db.execute(
        "insert into markov_edges (chat_id, word1, word2, next_word, weight, last_used) "
        "select ?, word1, word2, next_word, sum(weight), current_timestamp "
        "from markov_import group by word1, word2, next_word",
        (chat_id,),
    )
    inserted = cursor.rowcount

    await db.execute("drop table markov_import")
    await db.execute("pragma journal_mode = wal")
    await db.commit()

    log.info("migrated %d edges into chat_id %d from %s", inserted, chat_id, json_path)
    return inserted


async def _flush_batch(db: aiosqlite.Connection, rows):
    if not rows:
        return
    q = "insert into markov_import (word1, word2, next_word, weight) values " + ",".join(
        "(?,?,?,?)" for _ in rows
    )
    flat = []
    for w1, w2, nw, wt in rows:
        flat.extend([w1, w2, nw, wt])
    await db.execute(q, flat)
    await db.commit()
