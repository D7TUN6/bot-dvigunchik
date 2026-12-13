import json
import re
import os
import sys
from collections import defaultdict

def extract_text(text_field):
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

def clean_text(text, regex):
    text = re.sub(r"http\S+|@\S+", "", text)
    return regex.findall(text.lower())

def process_file(file_path, brain, regex):
    print(f"processing: {file_path}")
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        print(f"error reading {file_path}: {e}")
        return 0

    messages = data.get("messages", [])
    if not messages:
        # ветка на случай структуры экспорта супергруппы
        messages = data.get("chats", {}).get("list", [{}])[0].get("messages", [])

    if not messages:
        print(f"warning: no messages found in {file_path}")
        return 0

    parsed_count = 0
    for msg in messages:
        if msg.get("type") != "message":
            continue

        raw_text = msg.get("text")
        if not raw_text:
            continue

        text = extract_text(raw_text)
        words = clean_text(text, regex)

        # для второго порядка нужно минимум 3 слова во фразе
        if len(words) < 3:
            continue

        for i in range(len(words) - 2):
            key = f"{words[i]} {words[i+1]}"
            next_word = words[i+2]
            
            if next_word not in brain[key]:
                brain[key].append(next_word)
                
        parsed_count += 1

    print(f"successfully parsed {parsed_count} messages from {file_path}")
    return parsed_count

def main():
    exports_dir = "exports"
    output_file = "brain_v2.json"
    word_regex = re.compile(r"[а-яа-ёa-z0-9\-]+")

    if os.path.exists(output_file):
        print(f"loading existing {output_file} to merge new data...")
        try:
            with open(output_file, "r", encoding="utf-8") as f:
                raw_brain = json.load(f)
                brain = defaultdict(list, raw_brain)
        except Exception as e:
            print(f"failed to load existing db: {e}. starting fresh.")
            brain = defaultdict(list)
    else:
        brain = defaultdict(list)

    if not os.path.exists(exports_dir):
        print(f"error: directory '{exports_dir}' not found. create it and put your json exports there.")
        sys.exit(1)

    files = [os.path.join(exports_dir, f) for f in os.listdir(exports_dir) if f.endswith(".json")]
    
    if not files:
        print(f"no .json files found in '{exports_dir}' directory.")
        sys.exit(0)

    total_messages = 0
    for file_path in files:
        total_messages += process_file(file_path, brain, word_regex)

    print(f"total parsed messages across all sources: {total_messages}")
    print(f"total unique states in database: {len(brain)}")

    print(f"saving database to {output_file}...")
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(brain, f, ensure_ascii=False, indent=2)
    print("merge and conversion complete.")

if __name__ == "__main__":
    main()
