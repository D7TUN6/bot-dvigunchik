"""Learning, generation and media selection for dvigunchik.

A third-order Markov chain is kept both in SQLite (source of truth) and in a
per-chat in-memory cache.  Messages are learned in real time, sentence
boundaries are stored as ``<s>`` / ``</s>`` tokens, and generation stops at a
sentence boundary instead of cutting a word in half.
"""

from __future__ import annotations

import hashlib
import logging
import random
import time
from dataclasses import dataclass

import aiosqlite

from .emoticons import is_emoticon, random_emoticon
from .tokenizer import (
    BOUNDARIES,
    END,
    START,
    detokenize,
    is_emoji_token,
    is_learnable,
    is_punct,
    is_wordlike,
    normalize_for_hash,
    tokenize,
)

log = logging.getLogger(__name__)

# How long an identical message is ignored for learning.  A repeated message
# inside this window is almost always spam, a quote or a duplicate update.
DEDUP_TTL = 6 * 3600
MAX_WEIGHT = 1000
HARD_TOKENS = 140
MAX_CHARS = 3600
# How often a generated reply ends with an ASCII emoticon.
EMOTICON_CHANCE = 0.34


@dataclass(frozen=True)
class Media:
    kind: str
    file_id: str
    file_unique_id: str
    emoji: str | None = None
    set_name: str | None = None


class ChatChain:
    """In-memory view of one chat's third-order chain."""

    __slots__ = ("edges", "bigram", "unigram", "starts", "by_tail2", "by_tail1")

    def __init__(self) -> None:
        # (w1, w2, w3) -> {next_word: weight}
        self.edges: dict[tuple[str, str, str], dict[str, int]] = {}
        # (w2, w3) -> {next: weight}       order-2 backoff
        self.bigram: dict[tuple[str, str], dict[str, int]] = {}
        # w3 -> {next: weight}             order-1 backoff
        self.unigram: dict[str, dict[str, int]] = {}
        # full contexts that start a sentence -> weight
        self.starts: dict[tuple[str, str, str], int] = {}
        # reverse lookups for matching the tail of the user's message
        self.by_tail2: dict[tuple[str, str], set[tuple[str, str, str]]] = {}
        self.by_tail1: dict[str, set[tuple[str, str, str]]] = {}

    def add(self, w1: str, w2: str, w3: str, nxt: str, weight: int) -> None:
        weight = max(1, int(weight))
        ctx = (w1, w2, w3)
        bucket = self.edges.setdefault(ctx, {})
        bucket[nxt] = bucket.get(nxt, 0) + weight
        bigram = self.bigram.setdefault((w2, w3), {})
        bigram[nxt] = bigram.get(nxt, 0) + weight
        unigram = self.unigram.setdefault(w3, {})
        unigram[nxt] = unigram.get(nxt, 0) + weight
        if w1 == START:
            self.starts[ctx] = self.starts.get(ctx, 0) + weight
        self.by_tail2.setdefault((w2, w3), set()).add(ctx)
        self.by_tail1.setdefault(w3, set()).add(ctx)

    def is_empty(self) -> bool:
        return not self.edges

    def contexts(self) -> list[tuple[str, str, str]]:
        return list(self.edges)


class Brain:
    def __init__(self, db: aiosqlite.Connection) -> None:
        self.db = db
        self._chains: dict[int, ChatChain] = {}

    async def chain(self, chat_id: int) -> ChatChain:
        cached = self._chains.get(chat_id)
        if cached is not None:
            return cached

        chain = ChatChain()
        cursor = await self.db.execute(
            "select w1, w2, w3, next_word, weight from markov_edges where chat_id = ?",
            (chat_id,),
        )
        rows = await cursor.fetchall()
        for w1, w2, w3, nxt, weight in rows:
            chain.add(w1, w2, w3, nxt, weight)
        self._chains[chat_id] = chain
        log.info("loaded chain for chat %s: %d contexts", chat_id, len(chain.edges))
        return chain

    def clear_cache(self) -> None:
        self._chains.clear()

    async def learn(self, chat_id: int, text: str) -> int:
        if not is_learnable(text):
            return 0

        normalised = normalize_for_hash(text)
        if len(normalised) < 2:
            return 0
        digest = hashlib.blake2b(normalised.encode("utf-8"), digest_size=16).digest()
        now = int(time.time())

        cursor = await self.db.execute(
            "insert into messages (chat_id, text_hash, text, first_seen, last_seen, seen_count) "
            "values (?, ?, ?, ?, ?, 1) "
            "on conflict (chat_id, text_hash) do update set "
            "seen_count = seen_count + 1, last_seen = excluded.last_seen "
            "where excluded.last_seen - messages.last_seen >= ?",
            (chat_id, digest, text[:2000], now, now, DEDUP_TTL),
        )
        if cursor.rowcount == 0:
            # Seen recently: update nothing, learn nothing.  This is the
            # save-level deduplication.
            await self.db.commit()
            return 0

        tokens = tokenize(text)
        if len(tokens) < 4:
            await self.db.commit()
            return 0

        rows = []
        for i in range(len(tokens) - 3):
            w1, w2, w3, nxt = tokens[i : i + 4]
            rows.append((chat_id, w1, w2, w3, nxt, now))

        if not rows:
            await self.db.commit()
            return 0

        await self.db.executemany(
            "insert into markov_edges (chat_id, w1, w2, w3, next_word, weight, last_used) "
            "values (?, ?, ?, ?, ?, 1, ?) "
            "on conflict (chat_id, w1, w2, w3, next_word) do update set "
            "weight = min(weight + 1, ?), last_used = excluded.last_used",
            [row + (MAX_WEIGHT,) for row in rows],
        )
        await self.db.commit()

        chain = self._chains.get(chat_id)
        if chain is not None:
            for _, w1, w2, w3, nxt, _ in rows:
                chain.add(w1, w2, w3, nxt, 1)
        return len(rows)

    async def generate(self, chat_id: int, seed_text: str | None = None) -> str | None:
        chain = await self.chain(chat_id)
        if chain.is_empty():
            return None

        # Two attempts make it possible to avoid a reply that is literally the
        # user's own message, without ever returning a truncated result.
        for _ in range(2):
            tokens = self._walk(chain, seed_text)
            text = detokenize(tokens)
            if not text:
                continue
            if seed_text and text.lower() == normalize_for_hash(seed_text):
                continue
            return text[:MAX_CHARS]
        return None

    def _walk(self, chain: ChatChain, seed_text: str | None) -> list[str]:
        # Sometimes ignore the seed completely: a random local phrase from the
        # chat is the classic "sglypa" move and keeps replies surprising.
        if seed_text and random.random() < 0.30:
            seed_text = None

        for _ in range(4):
            out = self._walk_once(chain, seed_text)
            if _visible_count(out) >= 1:
                return out
            seed_text = None
        return []

    def _walk_once(self, chain: ChatChain, seed_text: str | None) -> list[str]:
        target = _random_target()
        seed = _seed_context(chain, seed_text)

        if seed is None:
            ctx = _random_start(chain)
            prefix: list[str] = []
        else:
            ctx, prefill = seed
            # Echoing the whole user phrase back is boring; at most one word
            # of the context is reused.
            prefix = list(ctx)[-1:] if prefill else []

        out: list[str] = [t for t in prefix if t not in BOUNDARIES]
        step = 0
        while step < HARD_TOKENS:
            step += 1
            dist = _lookup(chain, ctx)
            if not dist:
                break

            nxt = _weighted_choice(dist)
            if nxt == END:
                visible = _visible_count(out)
                # Short messages stay short.  Long ones are allowed to spill
                # into another sentence, but only at a real sentence boundary.
                if visible >= target or random.random() < 0.35:
                    break
                ctx = (ctx[1], ctx[2], nxt)
                continue
            if nxt == START:
                ctx = (ctx[1], ctx[2], nxt)
                continue

            # Do not let the chain get stuck on "а а а а а" or on the same
            # two-word phrase repeated forever.
            if len(out) >= 3 and out[-1] == out[-2] == out[-3] == nxt:
                break
            if len(out) >= 2 and out[-1] == out[-2] == nxt:
                break

            out.append(nxt)
            ctx = (ctx[1], ctx[2], nxt)

            # "потом домой потом домой потом домой" is not funny.
            if len(out) >= 4 and out[-4:-2] == out[-2:]:
                del out[-2:]
                break

            if _ends_sentence(out) and _visible_count(out) >= target:
                break
            if len(" ".join(out)) >= MAX_CHARS:
                break

        out = _clean_tokens(out)
        out = _trim_to_complete(out, MAX_CHARS)
        if prefix and _visible_count(out) <= 1:
            # "Дела?" is not a reply.
            return []
        return out

    async def add_media(
        self,
        chat_id: int,
        kind: str,
        file_id: str,
        file_unique_id: str,
        *,
        emoji: str | None = None,
        set_name: str | None = None,
        is_animated: bool = False,
        is_video: bool = False,
    ) -> bool:
        if kind not in ("sticker", "animation") or not file_id or not file_unique_id:
            return False
        now = int(time.time())
        cursor = await self.db.execute(
            "insert into media (chat_id, kind, file_id, file_unique_id, set_name, "
            "emoji, is_animated, is_video, added_at, last_used, used_count) "
            "values (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0) "
            "on conflict (chat_id, kind, file_unique_id) do update set "
            "file_id = excluded.file_id",
            (
                chat_id,
                kind,
                file_id,
                file_unique_id,
                set_name,
                emoji,
                int(bool(is_animated)),
                int(bool(is_video)),
                now,
            ),
        )
        await self.db.commit()
        return cursor.rowcount > 0

    async def pick_media(self, chat_id: int, kinds: tuple[str, ...] = ("sticker", "animation")) -> Media | None:
        placeholders = ",".join("?" for _ in kinds)
        params = (chat_id, *kinds)
        cursor = await self.db.execute(
            f"select kind, file_id, file_unique_id, emoji, set_name from media "
            f"where chat_id = ? and kind in ({placeholders}) "
            f"order by used_count asc, random() limit 1",
            params,
        )
        row = await cursor.fetchone()
        if row is None:
            # Fall back to media learned in other chats: any sticker pack the
            # bot has ever seen is fair game.
            cursor = await self.db.execute(
                f"select kind, file_id, file_unique_id, emoji, set_name from media "
                f"where kind in ({placeholders}) "
                f"order by used_count asc, random() limit 1",
                kinds,
            )
            row = await cursor.fetchone()
        if row is None:
            return None

        kind, file_id, unique_id, emoji, set_name = row
        await self.db.execute(
            "update media set used_count = used_count + 1, last_used = ? "
            "where kind = ? and file_unique_id = ?",
            (int(time.time()), kind, unique_id),
        )
        await self.db.commit()
        return Media(kind, file_id, unique_id, emoji, set_name)

    async def drop_media(self, kind: str, file_unique_id: str) -> None:
        await self.db.execute(
            "delete from media where kind = ? and file_unique_id = ?",
            (kind, file_unique_id),
        )
        await self.db.commit()

    async def media_count(self, chat_id: int | None = None) -> int:
        if chat_id is None:
            cursor = await self.db.execute("select count(*) from media")
        else:
            cursor = await self.db.execute(
                "select count(*) from media where chat_id = ?", (chat_id,)
            )
        return (await cursor.fetchone())[0]

    async def decay(self, days: int = 30) -> int:
        cutoff = int(time.time()) - days * 86400
        cursor = await self.db.execute(
            "delete from markov_edges where weight = 1 and last_used < ?", (cutoff,)
        )
        removed = cursor.rowcount
        await self.db.execute(
            "delete from messages where seen_count = 1 and last_seen < ?",
            (int(time.time()) - 180 * 86400,),
        )
        await self.db.commit()
        self.clear_cache()
        return removed

    async def stats(self, chat_id: int) -> dict:
        cursor = await self.db.execute(
            "select count(*), coalesce(sum(weight), 0) from markov_edges where chat_id = ?",
            (chat_id,),
        )
        edges, weight = await cursor.fetchone()
        cursor = await self.db.execute(
            "select count(*) from messages where chat_id = ?", (chat_id,)
        )
        messages = (await cursor.fetchone())[0]
        cursor = await self.db.execute(
            "select kind, count(*) from media where chat_id = ? group by kind",
            (chat_id,),
        )
        media = dict(await cursor.fetchall())
        chain = self._chains.get(chat_id)
        return {
            "edges": edges,
            "weight": weight,
            "messages": messages,
            "media": media,
            "cached_contexts": len(chain.edges) if chain else 0,
        }




def _random_target() -> int:
    """Random soft target length in visible tokens.

    Most replies are short, occasionally the bot produces a longer wall of
    text.  The target is soft: generation always finishes the current
    sentence, so a long reply is never cut in the middle of a word.
    """
    r = random.random()
    if r < 0.40:
        return random.randint(2, 6)
    if r < 0.75:
        return random.randint(6, 14)
    if r < 0.94:
        return random.randint(14, 28)
    return random.randint(28, 55)


def _lookup(chain: ChatChain, ctx: tuple[str, str, str]) -> dict[str, int] | None:
    dist = chain.edges.get(ctx)
    if dist:
        return dist
    dist = chain.bigram.get((ctx[1], ctx[2]))
    if dist:
        return dist
    return chain.unigram.get(ctx[2])


def _weighted_choice(dist: dict[str, int]) -> str:
    items = list(dist.items())
    # Flatten the distribution a little: without it the most frequent phrase
    # in the chat wins almost every time.
    weights = [max(1, int(w)) ** 0.75 * random.uniform(0.6, 1.4) for _, w in items]
    return random.choices([k for k, _ in items], weights=weights, k=1)[0]


def _random_start(chain: ChatChain) -> tuple[str, str, str]:
    if chain.starts:
        contexts = list(chain.starts)
        return random.choices(contexts, weights=[chain.starts[c] for c in contexts], k=1)[0]
    return random.choice(chain.contexts())


def _seed_context(
    chain: ChatChain, seed_text: str | None
) -> tuple[tuple[str, str, str], bool] | None:
    if not seed_text:
        return None
    tokens = tokenize(seed_text, with_boundaries=False)
    tokens = [t for t in tokens if t]
    if not tokens:
        return None

    # Exact last three tokens, e.g. "я пошёл в" -> continue the phrase.
    if len(tokens) >= 3:
        ctx = tuple(tokens[-3:])
        if ctx in chain.edges:
            return ctx, random.random() < 0.45

    if len(tokens) >= 2:
        ctxs = chain.by_tail2.get((tokens[-2], tokens[-1]))
        if ctxs:
            return random.choice(tuple(ctxs)), random.random() < 0.35

    # A single meaningful word still gives a local, topic-related reply.
    for tok in reversed(tokens):
        if is_wordlike(tok):
            ctxs = chain.by_tail1.get(tok)
            if ctxs:
                return random.choice(tuple(ctxs)), False
            break

    # Any earlier 3-gram from the message, without echoing it back.
    for i in range(len(tokens) - 3, -1, -1):
        ctx = tuple(tokens[i : i + 3])
        if ctx in chain.edges:
            return ctx, False
    return None


def _visible_count(tokens: list[str]) -> int:
    return sum(1 for t in tokens if t not in BOUNDARIES and is_wordlike(t))


def _is_face(tok: str) -> bool:
    """ASCII smiley or unicode emoji — both already give the reply a face."""
    return is_emoticon(tok) or is_emoji_token(tok)


def _ends_sentence(tokens: list[str]) -> bool:
    for t in reversed(tokens):
        if t in BOUNDARIES:
            continue
        return is_punct(t) and any(c in ".!?…" for c in t)
    return False


def _clean_tokens(tokens: list[str]) -> list[str]:
    out = [t for t in tokens if t not in BOUNDARIES]

    # A reply should not start with a comma or a closing bracket.
    while out and not is_wordlike(out[0]):
        out.pop(0)
    if not out:
        return []

    line = " ".join(out)
    if len(line) > MAX_CHARS:
        out = _trim_to_complete(out, MAX_CHARS)
        if not out:
            return []

    # If the chain already ended on a face (ASCII or unicode), leave it alone:
    # "привет :)?" and "😢 :)" read like bugs, not jokes.
    if _is_face(out[-1]):
        return out
    if is_punct(out[-1]) and len(out) > 1 and _is_face(out[-2]):
        return out

    # Occasionally give the reply a face.  Usually it is added after the full
    # stop, sometimes it replaces it: "ну да :)".
    if random.random() < EMOTICON_CHANCE:
        if is_punct(out[-1]) and random.random() < 0.45:
            out[-1] = random_emoticon()
        else:
            out.append(random_emoticon())
        return out

    if not is_punct(out[-1]):
        r = random.random()
        if r < 0.45:
            out.append(random.choice((".", "!", "?", "…")))
        elif r < 0.52:
            out.append(")")
        elif r < 0.58:
            out.append("))")
    return out


def _trim_to_complete(tokens: list[str], max_chars: int) -> list[str]:
    """Cut only at a sentence boundary, never inside a word."""
    if not tokens:
        return tokens
    length = 0
    last_sentence_end = -1
    last_word = -1
    for i, tok in enumerate(tokens):
        length += len(tok) + 1
        if is_wordlike(tok):
            last_word = i
        if is_punct(tok) and any(c in ".!?…" for c in tok):
            last_sentence_end = i
        if length > max_chars:
            break
    if length <= max_chars:
        return tokens

    if last_sentence_end >= 0 and last_sentence_end > 0:
        return tokens[: last_sentence_end + 1]
    if last_word >= 0:
        cut = tokens[: last_word + 1]
        if not is_punct(cut[-1]):
            cut.append(random.choice((".", "!", "…")))
        return cut
    return []
