#!/usr/bin/env python3
"""One-off maintenance for the dvigunchik brain.

* removes links, phone numbers, advertisements, code dumps and other junk;
* converts the legacy order-2 table to the new order-3 table;
* deduplicates media rows;
* VACUUMs the database so the file shrinks back to its real size.

Run it while the bot is stopped.  It never prints message contents.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from collections import defaultdict
from pathlib import Path

BOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BOT_DIR))

from src.schema import SCHEMA  # noqa: E402
from src.tokenizer import (  # noqa: E402
    END,
    START,
    is_learnable,
    is_punct,
    is_wordlike,
    token_ok,
)


def token_junk(tok: str) -> bool:
    if tok in (START, END):
        return False
    if not token_ok(tok):
        return True
    if is_punct(tok):
        return False
    if any(c.isalnum() for c in tok):
        return not is_learnable(tok)
    # Emoji-only token: allow it, but reject paths and control characters.
    return any(c in "/\\_={}[]<>|@#$%^&*`~" for c in tok)


def edge_ok(w1: str, w2: str, w3: str, nxt: str) -> bool:
    if any(token_junk(t) for t in (w1, w2, w3, nxt)):
        return False
    content = [t for t in (w1, w2, w3, nxt) if t not in (START, END)]
    if not content:
        return False
    return any(is_wordlike(t) or is_punct(t) for t in content)


def table_columns(cur: sqlite3.Cursor, table: str) -> set[str]:
    cur.execute(f"pragma table_info({table})")
    return {row[1] for row in cur.fetchall()}


def create_schema(cur: sqlite3.Cursor) -> None:
    cur.executescript(SCHEMA)


def migrate_old(cur: sqlite3.Cursor) -> tuple[int, int]:
    cur.execute("alter table markov_edges rename to markov_edges_old")
    create_schema(cur)

    followers: dict[tuple[int, str, str], dict[str, int]] = defaultdict(dict)
    cur.execute("select chat_id, word1, word2, next_word, weight from markov_edges_old")
    old_count = 0
    while True:
        batch = cur.fetchmany(5000)
        if not batch:
            break
        for chat_id, w1, w2, nxt, weight in batch:
            old_count += 1
            if token_junk(w1) or token_junk(w2) or token_junk(nxt):
                continue
            bucket = followers[(int(chat_id), w1, w2)]
            bucket[nxt] = bucket.get(nxt, 0) + int(weight or 1)

    new_edges: dict[tuple[int, str, str, str, str], int] = defaultdict(int)
    for (chat_id, w1, w2), nexts in followers.items():
        for w3, left_weight in nexts.items():
            right = followers.get((chat_id, w2, w3))
            if right:
                for nxt, right_weight in right.items():
                    if edge_ok(w1, w2, w3, nxt):
                        new_edges[(chat_id, w1, w2, w3, nxt)] += min(
                            left_weight, right_weight
                        )
            elif w1 != START and w2 != START:
                # Keep short order-2 edges as sentence starts, or
                # two-word chats lose almost everything.
                if edge_ok(START, w1, w2, w3):
                    new_edges[(chat_id, START, w1, w2, w3)] += min(left_weight, 1)

    insert_edges(cur, new_edges)
    cur.execute("drop table markov_edges_old")
    return old_count, len(new_edges)


def filter_new(cur: sqlite3.Cursor) -> tuple[int, int]:
    cur.execute("select chat_id, w1, w2, w3, next_word, weight from markov_edges")
    new_edges: dict[tuple[int, str, str, str, str], int] = defaultdict(int)
    total = 0
    while True:
        batch = cur.fetchmany(5000)
        if not batch:
            break
        for chat_id, w1, w2, w3, nxt, weight in batch:
            total += 1
            if edge_ok(w1, w2, w3, nxt):
                new_edges[(int(chat_id), w1, w2, w3, nxt)] += max(1, int(weight or 1))
    cur.execute("drop table markov_edges")
    create_schema(cur)
    insert_edges(cur, new_edges)
    return total, len(new_edges)


def insert_edges(
    cur: sqlite3.Cursor, edges: dict[tuple[int, str, str, str, str], int]
) -> None:
    now = int(time.time())
    rows = [
        (chat, w1, w2, w3, nxt, min(weight, 1000), now)
        for (chat, w1, w2, w3, nxt), weight in edges.items()
    ]
    for start in range(0, len(rows), 5000):
        cur.executemany(
            "insert or ignore into markov_edges "
            "(chat_id, w1, w2, w3, next_word, weight, last_used) "
            "values (?, ?, ?, ?, ?, ?, ?)",
            rows[start : start + 5000],
        )


def cleanup_media(cur: sqlite3.Cursor) -> int:
    cur.execute(
        "delete from media where rowid not in "
        "(select min(rowid) from media group by chat_id, kind, file_unique_id)"
    )
    cur.execute("delete from media where file_id is null or file_id = ''")
    return cur.rowcount


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=str(BOT_DIR / "brain_v2.db"))
    parser.add_argument("--no-vacuum", action="store_true")
    args = parser.parse_args()

    db_path = Path(args.db)
    if not db_path.exists():
        print(f"missing database: {db_path}")
        return 1

    size_before = db_path.stat().st_size
    con = sqlite3.connect(str(db_path), timeout=60)
    con.execute("pragma busy_timeout = 60000")
    con.execute("pragma journal_mode = wal")
    cur = con.cursor()

    cols = table_columns(cur, "markov_edges")
    if not cols:
        print("no markov_edges table")
        return 1

    print(f"database: {db_path} ({size_before / 1e6:.1f} MB)")
    if "word1" in cols:
        print("schema: legacy order-2, migrating")
        con.commit()
        cur.execute("pragma wal_checkpoint(truncate)")
        old_count, new_count = migrate_old(cur)
        con.commit()
        print(f"edges: {old_count} old -> {new_count} new order-3")
    else:
        print("schema: order-3, filtering")
        # Read everything before dropping the table.
        old_count, new_count = filter_new(cur)
        con.commit()
        print(f"edges: {old_count} -> {new_count} after filtering")

    removed_media = cleanup_media(cur)
    con.commit()
    if removed_media:
        print(f"media duplicates removed: {removed_media}")

    if not args.no_vacuum:
        print("vacuuming...")
        cur.execute("pragma wal_checkpoint(truncate)")
        con.commit()
        # Keep the file compact after future decay jobs as well.
        cur.execute("pragma auto_vacuum = incremental")
        con.commit()
        cur.execute("vacuum")
        con.commit()

    cur.execute("pragma optimize")
    con.commit()
    cur.execute("pragma wal_checkpoint(truncate)")
    con.commit()

    cur.execute("select count(*) from markov_edges")
    edges = cur.fetchone()[0]
    cur.execute("select count(*) from messages")
    messages = cur.fetchone()[0]
    cur.execute("select count(*) from media")
    media = cur.fetchone()[0]
    con.close()

    size_after = db_path.stat().st_size
    print(
        f"done: edges={edges} messages={messages} media={media} "
        f"size={size_after / 1e6:.1f} MB "
        f"(saved {max(0, size_before - size_after) / 1e6:.1f} MB)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
