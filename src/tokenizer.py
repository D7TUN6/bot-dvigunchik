"""Text normalisation and tokenisation for the Markov brain.

The tokenizer is intentionally conservative.  Everything that looks like a
link, a phone number, an e-mail address or an advertisement is rejected *before*
it reaches the database, so the bot does not learn spam and does not fill the
brain with code dumps and file paths.
"""

from __future__ import annotations

import re

from .emoticons import (
    emoticon_spans,
    is_emoticon,
    mask_emoticons,
    remove_emoticons,
    unmask_emoticons,
)

START = "<s>"
END = "</s>"
BOUNDARIES = {START, END}


_URL_RE = re.compile(
    r"(?i)\b(?:https?://|www\.|t\.me/|telegram\.me/|telegram\.dog/|"
    r"vk\.com/|vk\.ru/|discord\.gg/|wa\.me/|clck\.ru/|goo\.gl/|bit\.ly/|"
    r"youtu\.be/|youtube\.com/|instagram\.com/|facebook\.com/|"
    r"tiktok\.com/|twitch\.tv/|boosty\.to/|patreon\.com/)\S*"
)
_INVITE_RE = re.compile(r"(?i)(?:t\.me/\+|joinchat/|invite/)\S*")
_MENTION_RE = re.compile(r"@[A-Za-z0-9_]{2,}")
_EMAIL_RE = re.compile(r"(?i)[\w.+-]+@[\w-]+\.[a-z]{2,}")
# 10+ digits with optional separators.  This catches phone numbers and long
# numeric identifiers without touching normal numbers.
_PHONE_RE = re.compile(r"(?<![\w/])\+?\d(?:[\d\s()\-]{7,}\d)(?![\w/])")
_LONG_DIGITS_RE = re.compile(r"\d{10,}")

_AD_RE = re.compile(
    r"(?i)(?:"
    r"подпиш|подписыва|подписывайтесь|"
    r"реклам|промокод|промо-|распродаж|скидк|дешев|акци[яи]|"
    r"казино|букмекер|беттинг|1xbet|mostbet|ставки на спорт|"
    r"крипт|биткоин|bitcoin|инвестиц|инвестор|пассивн(?:ый|ого) доход|"
    r"заработ|заработок|подработ|наставник|ментор|"
    r"перейди по ссылке|переходи по ссылке|жми на ссылку|"
    r"розыгрыш|бесплатный курс|бесплатн(?:ый|ое) обучен|"
    r"пиши в лс|пишите в лс|в личку|whatsapp|вотсап|"
    r"переход|перейд|ссылк|в наш|"
    r"наш канал|телеграм[- ]канал|тг[- ]канал|"
    r"18\+|порно|знакомств|секс[- ]знакомств|"
    r"заработок в интернете|удалённ(?:ая|ую) работ|удаленн(?:ая|ую) работ|"
    r"только сегодня|успей|последний шанс"
    r")"
)

_CODEISH_RE = re.compile(
    r"(?m)(?:^|\s)(?:def |class |import |from \w+ import|print\(|#include|"
    r"SELECT |INSERT |UPDATE |DELETE |CREATE |function |console\.log|"
    r"</?[a-z]+>|\{\s*[\"']|[;{}]\s*$)"
)
_SPECIAL_CHARS = set("/\\_={}[]<>|@#$%^&*`~\"«»„“”()")

_AD_TOKEN_RE = re.compile(
    r"(?i)^(?:"
    r"перейд\w*|переход\w*|ссылк\w*|подпишись|подписыва\w*|подписка|"
    r"реклам\w*|промокод\w*|скидк\w*|казино|букмекер\w*|беттинг\w*|"
    r"ставк\w*|крипт\w*|биткоин|инвест\w*|заработ\w*|подработ\w*|"
    r"наставник\w*|ментор\w*|личк\w*|впн|vpn|прокси|proxy|"
    r"розыгрыш\w*|промо\w*|hysteria\w*|vless|vmess|shadowsocks|"
    r"wireguard|clash|outline"
    r")$"
)

_WORD_RE = re.compile(r"[0-9A-Za-zА-Яа-яЁё]+(?:[-'’][0-9A-Za-zА-Яа-яЁё]+)*")
_PUNCT = set(".,!?;:—–…")
# Characters that can appear inside a token but are not letters/digits.
_INWORD_EXTRA = set("-'’")


def _is_emoji_char(c: str) -> bool:
    u = ord(c)
    return (
        0x1F000 <= u <= 0x1FAFF
        or 0x2600 <= u <= 0x27BF
        or 0x2B00 <= u <= 0x2BFF
        or 0x1F1E6 <= u <= 0x1F1FF  # regional indicators
        or 0xFE00 <= u <= 0xFE0F  # variation selectors
        or u in (0x200D, 0x20E3, 0x2764, 0x2665, 0x2666, 0x2660, 0x2663)
    )


def _strip_junk(text: str) -> str:
    text = _URL_RE.sub(" ", text)
    text = _INVITE_RE.sub(" ", text)
    text = _EMAIL_RE.sub(" ", text)
    text = _MENTION_RE.sub(" ", text)
    text = _PHONE_RE.sub(" ", text)
    return text


def is_learnable(text: str) -> bool:
    """Return True only for messages that are worth learning from."""
    if not text:
        return False
    t = text.strip()
    if not t or len(t) > 700:
        return False
    if "\x00" in t:
        return False
    if _URL_RE.search(t) or _INVITE_RE.search(t) or _EMAIL_RE.search(t):
        return False
    if _PHONE_RE.search(t) or _LONG_DIGITS_RE.search(t):
        return False

    # Heuristics run with emoticons removed: a smiley-only message
    # teaches no words and must not be learned.
    clean = remove_emoticons(t)
    if not clean.strip():
        return False
    if _AD_RE.search(clean):
        return False
    if _CODEISH_RE.search(clean):
        return False

    special = sum(1 for c in clean if c in _SPECIAL_CHARS)
    if special > 3:
        return False

    words = _WORD_RE.findall(clean)
    if not words:
        return False
    if any(len(w) > 30 for w in words):
        return False
    if sum(len(w) for w in words) / len(words) > 22:
        return False

    visible = [c for c in clean if not c.isspace()]
    if not visible:
        return False
    digits = sum(1 for c in visible if c.isdigit())
    if digits > len(visible) * 0.45:
        return False
    return True


def token_ok(tok: str) -> bool:
    """Whether a single token is safe to keep in an existing brain."""
    if not tok or tok in BOUNDARIES:
        return tok in BOUNDARIES
    if is_emoticon(tok):
        # Emoticons are punctuation-heavy and some kaomoji contain spaces.
        return True
    if len(tok) > 30:
        return False
    if any(c.isspace() or ord(c) < 32 for c in tok):
        return False
    if any(c in _SPECIAL_CHARS for c in tok):
        return False
    if tok in ("<", ">", "/", "\\"):
        return False
    # Long numeric blobs are phone numbers / ids, not language.
    if len(tok) > 6 and tok.isdigit():
        return False
    if "http" in tok.lower() or tok.startswith(("www.", "t.me")):
        return False
    if _AD_TOKEN_RE.match(tok):
        return False
    if (
        not any(c.isalnum() for c in tok)
        and not _is_emoji_char(tok[0])
        and not is_punct(tok)
    ):
        return False
    return True


def _push(tokens: list[str], buf: list[str]) -> None:
    if buf:
        tokens.append("".join(buf))
        buf.clear()


def _push_emoji(tokens: list[str], buf: list[str]) -> None:
    if buf:
        tokens.append("".join(buf))
        buf.clear()


def tokenize(text: str, *, with_boundaries: bool = True) -> list[str]:
    """Split text into word, punctuation and emoji tokens.

    Newlines and sentence punctuation close a sentence.  With
    ``with_boundaries=True`` (the default) the result looks like::

        <s> привет , как дела ? </s> <s> нормально </s>

    The chain therefore learns where sentences begin and end, and generation
    can stop at a real boundary instead of cutting a word in half.
    """
    if not text:
        return []
    # Mask emoticons before lowercasing so ``:D`` keeps its case;
    # strip junk first so ``http://`` is not read as a smiley.
    text, emoticons = mask_emoticons(_strip_junk(text))
    text = text.lower()
    raw: list[str] = []
    buf: list[str] = []
    emoji_buf: list[str] = []
    punct_buf: list[str] = []

    def flush_punct() -> None:
        if punct_buf:
            raw.append("".join(punct_buf))
            punct_buf.clear()

    def push_word() -> None:
        _push(raw, buf)

    def push_emoji() -> None:
        _push_emoji(raw, emoji_buf)

    for c in text:
        if c == "\n":
            flush_punct()
            push_word()
            push_emoji()
            raw.append("\n")
        elif _is_emoji_char(c):
            flush_punct()
            push_word()
            emoji_buf.append(c)
        elif c.isspace():
            flush_punct()
            push_word()
            push_emoji()
        elif c in _PUNCT:
            push_word()
            push_emoji()
            punct_buf.append(c)
        elif c.isalnum() or c in _INWORD_EXTRA:
            flush_punct()
            push_emoji()
            buf.append(c)
        else:
            # Separators: slash, braces, quotes, brackets, etc.
            flush_punct()
            push_word()
            push_emoji()

    flush_punct()
    push_word()
    push_emoji()

    raw = unmask_emoticons(raw, emoticons)

    # Group into sentences.  A sentence ends on newline or on . ! ? … .
    sentences: list[list[str]] = []
    current: list[str] = []

    def finish() -> None:
        nonlocal current
        if current and any(t not in BOUNDARIES for t in current):
            sentences.append(current)
        current = []

    for tok in raw:
        if tok == "\n":
            finish()
            continue
        current.append(tok)
        if is_punct(tok) and any(c in ".!?…" for c in tok):
            finish()
    finish()

    if not with_boundaries:
        return [t for s in sentences for t in s]

    out: list[str] = []
    for sentence in sentences:
        while sentence and not is_wordlike(sentence[0]) and not is_punct(sentence[0]):
            sentence.pop(0)
        if not sentence:
            continue
        out.append(START)
        out.extend(sentence)
        out.append(END)
    return out


def normalize_for_hash(text: str) -> str:
    """A stable representation used for message-level deduplication."""
    if not text:
        return ""
    text = _strip_junk(text).lower()
    return re.sub(r"\s+", " ", text).strip()


def is_punct(tok: str) -> bool:
    return bool(tok) and all(c in _PUNCT for c in tok)


def is_wordlike(tok: str) -> bool:
    if not tok or tok in BOUNDARIES or is_punct(tok):
        return False
    return (
        any(c.isalnum() for c in tok)
        or _is_emoji_char(tok[0])
        or is_emoticon(tok)
    )


def is_emoji_token(tok: str) -> bool:
    """True for a token starting with a unicode emoji (ASCII smileys excluded)."""
    return bool(tok) and not is_emoticon(tok) and _is_emoji_char(tok[0])


def detokenize(tokens: list[str]) -> str:
    """Turn a token list back into readable Telegram text."""
    no_space_before = set(".,!?;:…)]}»\"”")
    no_space_after = set("([{\"«„")
    out: list[str] = []
    for tok in tokens:
        if not tok or tok in BOUNDARIES:
            continue
        if not out:
            out.append(tok)
        elif is_emoticon(tok):
            # A smiley is always a separate word and is never split apart.
            out.append(" " + tok)
        else:
            prev = out[-1]
            if tok[0] in no_space_before:
                out[-1] = prev + tok
            elif prev and prev[-1] in no_space_after:
                out[-1] = prev + tok
            else:
                out.append(" " + tok)
    text = "".join(out).strip()

    # Capitalise the first letter and the first letter of every next sentence,
    # but never touch letters inside an emoticon (``:p`` must stay ``:p``).
    protected: set[int] = set()
    for start, end in emoticon_spans(text):
        protected.update(range(start, end))

    chars = list(text)
    should_upper = True
    for i, c in enumerate(chars):
        if i in protected:
            continue
        if c.isalpha():
            if should_upper:
                chars[i] = c.upper()
            should_upper = False
        elif c in ".!?…":
            should_upper = True
    return "".join(chars).strip()
