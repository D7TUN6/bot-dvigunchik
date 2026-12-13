"""ASCII emoticons, kaomoji and the masking helpers around them.

The list is deliberately curated: the classic smileys everybody recognises,
the common sad / angry / neutral faces, a handful of word-like emoticons
(``UwU``, ``OwO``) and a few popular kaomoji.  Every entry is a compact token
so it survives tokenisation and can be stored in the Markov chain like a word.

Masking exists because the tokeniser lowercases text and splits punctuation:
without it ``:D`` would become ``:`` + ``d`` and ``UwU`` would lose its case.
Instead the emoticon is swapped for a word-like sentinel (``zzemo0zz``) before
lowercasing, and restored afterwards.
"""

from __future__ import annotations

import random
import re

_RAW_EMOTICONS = (
    # classic smiles
    ":)",
    ":-)",
    ":]",
    ":-]",
    "=)",
    ":>",
    ":->",
    "(:",
    "(-:",
    ":D",
    ":-D",
    "=D",
    "xD",
    "XD",
    "Dx",
    "DX",
    "8)",
    "8-)",
    "B)",
    "B-)",
    ":^)",
    ":^D",
    ":}",
    # wink / tongue / kiss
    ";)",
    ";-)",
    ";]",
    ";D",
    ";P",
    ";p",
    ";3",
    ":P",
    ":-P",
    ":p",
    ":-p",
    ":b",
    ":-b",
    ":*",
    ":-*",
    ":_*",
    # surprise
    ":O",
    ":-O",
    ":o",
    ":-o",
    ":0",
    "8O",
    "8o",
    "=O",
    "=o",
    # neutral / confused / skeptical
    ":|",
    ":-|",
    ":/",
    ":-/",
    ":\\",
    ":-\\",
    ":S",
    ":-S",
    ":s",
    ":?",
    ":-?",
    ":L",
    ":l",
    ":c",
    ":C",
    ":E",
    ":e",
    ":&",
    ":x",
    ":X",
    ":!",
    ":@",
    ":#",
    ":$",
    ":^",
    "-_-",
    "-__-",
    "-.-",
    "-.-'",
    "-_-'",
    "._.",
    "._.;",
    "._.\\",
    "o_O",
    "O_o",
    "O_O",
    "o_o",
    "0_0",
    "0_o",
    "o_0",
    "@_@",
    "@.@",
    "¬_¬",
    "~_~",
    "+_+",
    "=_=",
    "=3",
    # sad / crying / angry
    ":(",
    ":-(",
    ":[",
    ":-[",
    ":{",
    ":-{",
    ":'(",
    ':"(',
    ":'-(",
    ":,(",
    "T_T",
    "TT_TT",
    "T^T",
    "T.T",
    ";-;",
    ";_;",
    "QAQ",
    "QwQ",
    "qwq",
    "Q_Q",
    "D:",
    "D-:",
    "D8",
    "D;",
    "D=",
    ">:(",
    ">:C",
    ">:@",
    ">:[",
    ">:{",
    ">;(",
    ">_<",
    ">.<",
    ">:O",
    ">:o",
    ">:/",
    ">:\\",
    ">:)",
    ">;)",
    ":<",
    ":-<",
    ":((",
    # cute / hearts
    ":3",
    ">:3",
    ">;3",
    ";3",
    "x3",
    "X3",
    "^_^",
    "^-^",
    "^^",
    "^.^",
    "^ω^",
    "^~^",
    "^o^",
    "^O^",
    "^_~",
    "^3^",
    ">_>",
    "<_<",
    "v_v",
    "V_V",
    "*_*",
    "*.*",
    "*_*;",
    "x_x",
    "X_X",
    "#_#",
    "%_%",
    "$_$",
    "<3",
    "<33",
    "</3",
    "=^_^=",
    "=^.^=",
    "=^..^=",
    "(=^_^=)",
    "(=^.^=)",
    # word-like
    "UwU",
    "OwO",
    "uwu",
    "owo",
    "UvU",
    "OvO",
    "U-U",
    "O-O",
    "uwu;",
    "owo;",
    # russian keyboard smileys
    ":З",
    ":з",
    ":Р",
    ":р",
    ":О",
    ":о",
    ":С",
    ":с",
    ":Х",
    ":х",
    # a few popular kaomoji
    "ಠ_ಠ",
    "ಥ_ಥ",
    "(╯°□°)╯︵ ┻━┻",
    "┬─┬ノ( º _ ºノ)",
    "( ͡° ͜ʖ ͡°)",
    "¯\\_(ツ)_/¯",
    "(づ｡◕‿‿◕｡)づ",
    "ʕ•ᴥ•ʔ",
    "(◕‿◕)",
    "(•_•)",
    "( •_•)>⌐■-■",
    "(⌐■_■)",
)

# Deduplicate while preserving order.
EMOTICONS: tuple[str, ...] = tuple(dict.fromkeys(e for e in _RAW_EMOTICONS if e.strip()))
EMOTICON_SET = frozenset(EMOTICONS)

# Faces that read naturally at the end of a sentence.  ``random_emoticon``
# favours these so the bot does not end every reply with a table-flip kaomoji.
_POPULAR = tuple(
    e
    for e in (
        ":)",
        ":)",
        ":(",
        ":(",
        ":D",
        ":P",
        ":p",
        ";)",
        ":|",
        ":/",
        ":O",
        ">_<",
        ">:(",
        ">:)",
        ":3",
        ">:3",
        ";3",
        "^_^",
        "^^",
        "UwU",
        "OwO",
        "uwu",
        "owo",
        "-_-",
        ":(",
    )
    if e in EMOTICON_SET
)

# Longest first so kaomoji win over their fragments; lookarounds
# keep matches out of words like ``xDebug``.
EMOTICON_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    + "|".join(re.escape(e) for e in sorted(EMOTICONS, key=len, reverse=True))
    + r")(?![A-Za-z0-9])"
)

_MASK_TOKEN_RE = re.compile(r"^zzemo(\d+)zz$")


def is_emoticon(tok: str) -> bool:
    return tok in EMOTICON_SET


def mask_emoticons(text: str) -> tuple[str, list[str]]:
    """Replace emoticons with word-like sentinels and return the originals."""
    found: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        found.append(match.group(0))
        return f" zzemo{len(found) - 1}zz "

    return EMOTICON_RE.sub(_replace, text), found


def unmask_emoticons(tokens: list[str], originals: list[str]) -> list[str]:
    if not originals:
        return tokens
    out: list[str] = []
    for tok in tokens:
        match = _MASK_TOKEN_RE.match(tok)
        if match:
            index = int(match.group(1))
            if 0 <= index < len(originals):
                out.append(originals[index])
                continue
        out.append(tok)
    return out


def remove_emoticons(text: str) -> str:
    """Drop emoticons entirely, for spam/word statistics."""
    return EMOTICON_RE.sub(" ", text)


def emoticon_spans(text: str) -> list[tuple[int, int]]:
    """Character ranges occupied by emoticons in ``text``."""
    return [match.span() for match in EMOTICON_RE.finditer(text)]


def random_emoticon() -> str:
    if _POPULAR and random.random() < 0.75:
        return random.choice(_POPULAR)
    return random.choice(EMOTICONS)
