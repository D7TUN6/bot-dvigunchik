"""SQLite storage for the dvigunchik Markov brain.

Tables
------
``markov_edges``
    Third-order chain: context ``(w1, w2, w3)`` -> ``next_word`` with a weight.
    ``<s>`` / ``</s>`` tokens mark sentence starts and ends.

``messages``
    One row per distinct normalised message per chat.  This is the
    deduplication layer: a message that was seen recently is not learned again.

``media``
    Stickers and GIF animations seen in the chat.  The bot can send any of
    them back later; ``file_unique_id`` deduplicates the same item across
    repeated messages.

All tables are intentionally compact.  The brain lives in the ``bots`` microVM
and the database is on a shared SSD, so every column and index matters.
"""

from __future__ import annotations

import logging
from collections import defaultdict

import aiosqlite

from .schema import SCHEMA
from .tokenizer import END, START, token_ok

log = logging.getLogger(__name__)

OLD_SCHEMA_MARKER = "word1"


async def configure(db: aiosqlite.Connection) -> None:
    await db.execute("pragma journal_mode = wal")
    await db.execute("pragma synchronous = normal")
    await db.execute("pragma busy_timeout = 5000")
    await db.execute("pragma temp_store = memory")
    await db.execute("pragma cache_size = -20000")
    await db.execute("pragma mmap_size = 134217728")
    await db.execute("pragma auto_vacuum = incremental")
    await db.commit()


async def _table_columns(db: aiosqlite.Connection, table: str) -> set[str]:
    cursor = await db.execute(f"pragma table_info({table})")
    rows = await cursor.fetchall()
    return {row[1] for row in rows}


async def init_schema(db: aiosqlite.Connection) -> None:
    await configure(db)
    cols = await _table_columns(db, "markov_edges")
    if cols and OLD_SCHEMA_MARKER in cols:
        log.info("old order-2 schema detected, migrating to order-3")
        await _migrate_order2(db)

    await db.executescript(SCHEMA)
    await db.commit()
    log.info("database schema ready")


def _edge_ok(chat_id, w1, w2, w3, nxt) -> bool:
    if not all(token_ok(t) for t in (w1, w2, w3, nxt)):
        return False
    content = [t for t in (w1, w2, w3, nxt) if t not in (START, END)]
    return any(any(c.isalnum() for c in t) or not t.isascii() for t in content)


async def _migrate_order2(db: aiosqlite.Connection) -> None:
    """Expand legacy ``(w1, w2) -> next`` rows into third-order edges.

    The old database has no source messages, so an order-3 edge is
    reconstructed only when two adjacent order-2 edges overlap:

        (a, b) -> c  and  (b, c) -> d   ==>   (a, b, c) -> d
    """
    await db.execute("alter table markov_edges rename to markov_edges_old")
    await db.commit()
    await db.executescript(SCHEMA)

    followers: dict[tuple[int, str, str], dict[str, int]] = defaultdict(dict)
    cursor = await db.execute(
        "select chat_id, word1, word2, next_word, weight from markov_edges_old"
    )
    async for chat_id, w1, w2, nxt, weight in cursor:
        if not _edge_ok(chat_id, w1, w2, START, nxt):
            continue
        bucket = followers[(chat_id, w1, w2)]
        bucket[nxt] = bucket.get(nxt, 0) + int(weight or 1)

    new_edges: dict[tuple[int, str, str, str, str], int] = defaultdict(int)
    for (chat_id, w1, w2), nexts in followers.items():
        for w3, left_weight in nexts.items():
            right = followers.get((chat_id, w2, w3))
            if not right:
                continue
            for nxt, right_weight in right.items():
                if not _edge_ok(chat_id, w1, w2, w3, nxt):
                    continue
                new_edges[(chat_id, w1, w2, w3, nxt)] += min(left_weight, right_weight)

    rows = [
        (chat_id, w1, w2, w3, nxt, min(weight, 1000))
        for (chat_id, w1, w2, w3, nxt), weight in new_edges.items()
    ]
    batch = 5000
    for start in range(0, len(rows), batch):
        await db.executemany(
            "insert or ignore into markov_edges "
            "(chat_id, w1, w2, w3, next_word, weight, last_used) "
            "values (?, ?, ?, ?, ?, ?, unixepoch())",
            rows[start : start + batch],
        )
    await db.execute("drop table markov_edges_old")
    await db.commit()
    log.info("migrated %d order-2 edges into %d order-3 edges", len(followers), len(rows))


async def open_db(path: str) -> aiosqlite.Connection:
    db = await aiosqlite.connect(path)
    db.daemon = True
    await init_schema(db)
    return db


async def migrate_json_to_sqlite(
    db: aiosqlite.Connection, json_path: str, chat_id: int
) -> int:
    """Import a legacy JSON brain.

    JSON brains are order-2 as well, so they are first written to a temporary
    table and then expanded with the same overlap rule as :func:`_migrate_order2`.
    """
    import json

    with open(json_path, "r", encoding="utf-8") as fh:
        brain = json.load(fh)

    rows = []
    for key, nexts in brain.items():
        if "\x1f" in key:
            pos = key.index("\x1f")
            w1, w2 = key[:pos], key[pos + 1 :]
        else:
            parts = key.split(" ", 1)
            if len(parts) != 2:
                continue
            w1, w2 = parts
        counts: dict[str, int] = defaultdict(int)
        for nxt in nexts:
            counts[nxt] += 1
        for nxt, weight in counts.items():
            if token_ok(w1) and token_ok(w2) and token_ok(nxt):
                rows.append((chat_id, w1, w2, nxt, min(weight, 1000)))

    await db.execute("drop table if exists markov_import")
    await db.execute(
        "create table markov_import (chat_id integer, w1 text, w2 text, "
        "w3 text, next_word text, weight integer)"
    )
    await db.executemany(
        "insert into markov_import (chat_id, w1, w2, next_word, weight) "
        "values (?, ?, ?, ?, ?)",
        rows,
    )
    # Convert import table to order-3 by self-join.
    await db.execute(
        "insert or ignore into markov_edges "
        "(chat_id, w1, w2, w3, next_word, weight) "
        "select a.chat_id, a.w1, a.w2, a.next_word, b.next_word, "
        "min(a.weight, b.weight) "
        "from markov_import a join markov_import b "
        "on a.chat_id = b.chat_id and a.w2 = b.w1 and a.next_word = b.w2"
    )
    await db.execute("drop table markov_import")
    await db.commit()
    cursor = await db.execute("select count(*) from markov_edges where chat_id = ?", (chat_id,))
    return (await cursor.fetchone())[0]
