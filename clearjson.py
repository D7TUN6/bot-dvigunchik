import json
import re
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
    # убираем ссылки, упоминания и оставляем только валидные токены
    text = re.sub(r"http\S+|@\S+", "", text)
    return regex.findall(text.lower())

def main():
    input_file = "result.json"
    output_file = "brain.json"
    
    print(f"reading {input_file}...")
    try:
        with open(input_file, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        print(f"error: {input_file} not found")
        sys.exit(1)
        
    messages = data.get("messages", [])
    if not messages:
        # если экспорт из группы/канала, структура может быть вложенной
        messages = data.get("chats", {}).get("list", [{}])[0].get("messages", [])
        
    if not messages:
        print("error: no messages found in json")
        sys.exit(1)

    word_regex = re.compile(r"[а-яа-ёa-z0-9\-]+")
    brain = defaultdict(list)
    total_parsed = 0

    print("parsing messages...")
    for msg in messages:
        if msg.get("type") != "message":
            continue
            
        raw_text = msg.get("text")
        if not raw_text:
            continue
            
        text = extract_text(raw_text)
        words = clean_text(text, word_regex)
        
        if len(words) < 2:
            continue
            
        for i in range(len(words) - 1):
            current = words[i]
            next_word = words[i+1]
            # дедупликация связей на этапе импорта для экономии озу
            if next_word not in brain[current]:
                brain[current].append(next_word)
                
        total_parsed += 1

    print(f"parsed {total_parsed} text messages. unique words in db: {len(brain)}")
    
    print(f"saving to {output_file}...")
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(brain, f, ensure_ascii=False, indent=2)
    print("done.")

if __name__ == "__main__":
    main()
