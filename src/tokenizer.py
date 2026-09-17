import re

CLEANUP_RE = re.compile(r'https?://\S+|www\.\S+|@\w+')
PUNCT_RE = re.compile(r'[.,!?…]+|\n')

def is_emoji(c):
    u = ord(c)
    return (
        (0x1F300 <= u <= 0x1FAFF) or
        (0x2600 <= u <= 0x27BF) or
        (0x1F000 <= u <= 0x1F2FF) or
        (0xFE00 <= u <= 0xFE0F) or
        u == 0x2764
    )

def tokenize(text):
    lower = text.lower()
    cleaned = CLEANUP_RE.sub(' ', lower)

    tokens = []
    buf = []
    emoji_run = []

    def push_word():
        nonlocal buf
        if buf:
            tokens.append(''.join(buf))
            buf = []

    def push_emoji():
        nonlocal emoji_run
        if emoji_run:
            tokens.append(''.join(emoji_run))
            emoji_run = []

    for c in cleaned:
        if c == '\n':
            push_word()
            push_emoji()
            tokens.append('\n')
        elif is_emoji(c):
            push_word()
            emoji_run.append(c)
        elif c.isspace():
            push_word()
            push_emoji()
        elif PUNCT_RE.match(c):
            push_word()
            push_emoji()
            tokens.append(c)
        else:
            push_emoji()
            buf.append(c)

    push_word()
    push_emoji()

    return tokens
