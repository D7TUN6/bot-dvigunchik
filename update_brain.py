#!/usr/bin/env python3
"""
incremental 2nd-order markov chain merger.
loads existing brain_v2.json, merges new telegram exports, saves atomically.
"""

import json
import os
import re
import sys
import hashlib
from collections import defaultdict

WORD_RE = re.compile(r"[а-яёa-z0-9\-]+")
PROCESSED_FILE = "processed_files.json"


def extract_text(text_field):
    """extract plain text from telegram export text field (string or list of entities)."""
    if isinstance(text_field, str):
        return text_field
    if isinstance(text_field, list):
        parts = []
        for part in text_field:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and "text" in part:
                parts.append(part["text"])
        return "".join(parts)
    return ""


def tokenize(text):
    """lowercase, strip urls/mentions, extract word tokens."""
    text = re.sub(r"https?://\S+|@\S+", "", text)
    return WORD_RE.findall(text.lower())


def file_hash(path):
    """sha256 hash of file contents for dedup tracking."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_processed(path):
    """load processed files registry."""
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def save_processed(path, data):
    """save processed files registry."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def load_brain(path):
    """load existing brain database."""
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return defaultdict(list, json.load(f))
        except (json.JSONDecodeError, OSError) as e:
            print(f"warning: failed to load {path}: {e}, starting fresh")
    return defaultdict(list)


def save_brain(brain, path):
    """save brain database atomically."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dict(brain), f, ensure_ascii=False)
    os.replace(tmp, path)


def process_file(file_path):
    """parse one telegram export json, return list of (key, next_word) tuples."""
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        print(f"error reading {file_path}: {e}")
        return []

    messages = data.get("messages", [])
    if not messages:
        messages = data.get("chats", {}).get("list", [{}])[0].get("messages", [])

    transitions = []
    for msg in messages:
        if msg.get("type") != "message":
            continue
        raw_text = msg.get("text")
        if not raw_text:
            continue
        text = extract_text(raw_text)
        words = tokenize(text)
        if len(words) < 3:
            continue
        for i in range(len(words) - 2):
            key = f"{words[i]} {words[i+1]}"
            next_word = words[i+2]
            transitions.append((key, next_word))
    return transitions


def merge_transitions(brain, transitions):
    """merge transitions into brain with deduplication. returns count of new entries."""
    new_count = 0
    for key, next_word in transitions:
        followers = brain[key]
        if next_word not in followers:
            followers.append(next_word)
            new_count += 1
    return new_count


def main():
    brain_path = "brain_v2.json"
    exports_dir = "new_exports"

    if not os.path.isdir(exports_dir):
        print(f"error: {exports_dir}/ not found")
        sys.exit(1)

    json_files = sorted(
        os.path.join(exports_dir, f)
        for f in os.listdir(exports_dir)
        if f.endswith(".json")
    )

    if not json_files:
        print(f"no .json files in {exports_dir}/")
        sys.exit(0)

    processed = load_processed(PROCESSED_FILE)
    brain = load_brain(brain_path)
    initial_keys = len(brain)

    total_new = 0
    files_processed = 0

    for fp in json_files:
        fhash = file_hash(fp)
        fname = os.path.basename(fp)

        if fhash in processed or fname in processed:
            print(f"skip (already processed): {fname}")
            continue

        print(f"processing: {fname}")
        transitions = process_file(fp)
        if not transitions:
            print(f"  no transitions found in {fname}")
            processed[fhash] = fname
            continue

        new_count = merge_transitions(brain, transitions)
        total_new += new_count
        files_processed += 1
        processed[fhash] = fname
        print(f"  +{new_count} new transitions from {len(transitions)} total")

    if files_processed == 0:
        print("no new files to process")
        sys.exit(0)

    save_brain(brain, brain_path)
    save_processed(PROCESSED_FILE, processed)

    final_keys = len(brain)
    print(f"\nsummary:")
    print(f"  files processed: {files_processed}")
    print(f"  new transitions: {total_new}")
    print(f"  brain keys: {initial_keys} -> {final_keys}")
    print(f"  saved to: {brain_path}")


if __name__ == "__main__":
    main()
