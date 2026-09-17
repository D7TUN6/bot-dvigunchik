import json
import logging
import random
from dataclasses import dataclass

import aiosqlite

from .tokenizer import tokenize

log = logging.getLogger(__name__)


@dataclass
class Edge:
    next_word: str
    weight: int


async def learn(db: aiosqlite.Connection, chat_id: int, text: str):
    tokens = tokenize(text)
    if len(tokens) < 2:
        return

    async with db.execute("select 1"):
        pass

    for w in range(len(tokens) - 2):
        await db.execute(
            "insert into markov_edges (chat_id, word1, word2, next_word, weight) "
            "values (?, ?, ?, ?, 1) "
            "on conflict (chat_id, word1, word2, next_word) "
            "do update set weight = weight + 1, last_used = current_timestamp",
            (chat_id, tokens[w], tokens[w + 1], tokens[w + 2]),
        )
    await db.commit()


async def pick_next(db: aiosqlite.Connection, chat_id: int, w1: str, w2: str):
    cursor = await db.execute(
        "select next_word, weight from markov_edges "
        "where chat_id = ? and word1 = ? and word2 = ?",
        (chat_id, w1, w2),
    )
    edges = [Edge(next_word=row[0], weight=row[1]) for row in await cursor.fetchall()]

    if not edges:
        return None

    weights = [e.weight for e in edges]
    return random.choices(edges, weights=weights, k=1)[0].next_word


async def random_bigram(db: aiosqlite.Connection, chat_id: int):
    cursor = await db.execute(
        "select word1, word2 from markov_edges "
        "where chat_id = ? order by random() limit 1",
        (chat_id,),
    )
    row = await cursor.fetchone()
    if row:
        return (row[0], row[1])
    return None


async def match_bigram(db: aiosqlite.Connection, chat_id: int, bigrams):
    if not bigrams:
        return None

    pairs_json = json.dumps(bigrams)
    cursor = await db.execute(
        "select word1, word2 from markov_edges "
        "where chat_id = ? and (word1, word2) in ("
        "  select json_extract(value, '$[0]'), json_extract(value, '$[1]')"
        "  from json_each(?)"
        ") order by random() limit 1",
        (chat_id, pairs_json),
    )
    row = await cursor.fetchone()
    if row:
        return (row[0], row[1])
    return None


async def generate(db: aiosqlite.Connection, chat_id: int, seed_text=None, min_len=7, max_len=17):
    cursor = await db.execute(
        "select count(*) from markov_edges where chat_id = ?",
        (chat_id,),
    )
    count = (await cursor.fetchone())[0]
    if count == 0:
        return None

    start = None
    if seed_text is not None:
        toks = tokenize(seed_text)
        if len(toks) >= 2:
            pairs = [(toks[i], toks[i + 1]) for i in range(len(toks) - 1)]
            start = await match_bigram(db, chat_id, pairs)

    if start is None:
        start = await random_bigram(db, chat_id)

    if start is None:
        return None

    w1, w2 = start
    if not w1:
        return None

    chain = [w1, w2]
    desired = min_len + random.randint(0, max_len - min_len)
    guard = 0

    while len(chain) < desired and guard < desired + 50:
        guard += 1
        nxt = await pick_next(db, chat_id, w1, w2)
        if nxt is not None:
            chain.append(nxt)
            w1 = w2
            w2 = nxt
        else:
            fallback = await random_bigram(db, chat_id)
            if fallback is not None:
                w1, w2 = fallback
                chain.append(w1)
                chain.append(w2)
            else:
                break

    if len(chain) < 3:
        return None
    return " ".join(chain)


async def decay(db: aiosqlite.Connection) -> int:
    cursor = await db.execute(
        "delete from markov_edges "
        "where weight = 1 and last_used < datetime('now', '-30 days')"
    )
    await db.commit()
    return cursor.rowcount
