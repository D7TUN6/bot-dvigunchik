"""Shared SQLite schema.  Kept dependency-free so maintenance scripts can
import it without aiosqlite."""

SCHEMA = """
create table if not exists messages (
    chat_id integer not null,
    text_hash blob not null,
    text text not null,
    first_seen integer not null default (unixepoch()),
    last_seen integer not null default (unixepoch()),
    seen_count integer not null default 1,
    primary key (chat_id, text_hash)
) without rowid;

create table if not exists markov_edges (
    chat_id integer not null,
    w1 text not null,
    w2 text not null,
    w3 text not null,
    next_word text not null,
    weight integer not null default 1,
    last_used integer not null default (unixepoch()),
    primary key (chat_id, w1, w2, w3, next_word)
) without rowid;

create index if not exists idx_markov_ctx on markov_edges(chat_id, w1, w2, w3);
create index if not exists idx_markov_tail on markov_edges(chat_id, w2, w3);
create index if not exists idx_markov_decay on markov_edges(chat_id, last_used)
    where weight = 1;

create table if not exists media (
    id integer primary key,
    chat_id integer not null,
    kind text not null,
    file_id text not null,
    file_unique_id text not null,
    set_name text,
    emoji text,
    is_animated integer not null default 0,
    is_video integer not null default 0,
    added_at integer not null default (unixepoch()),
    last_used integer not null default 0,
    used_count integer not null default 0,
    unique (chat_id, kind, file_unique_id)
);

create index if not exists idx_media_random on media(chat_id, kind, used_count);
create index if not exists idx_media_global on media(kind, used_count);

create table if not exists meta (
    key text primary key,
    value text not null
);
"""
