# The index file behind a per-account list (novels, private groups, personas): {"items": [...]} in the account's folder.
# The stores keep their own checks for what one item must look like; this holds the parts they all repeat.
import json
import os
import secrets


# The raw items of an index. A missing or damaged file means no items, not a broken page.
def read_items(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    items = data.get("items") if isinstance(data, dict) else None
    return items if isinstance(items, list) else []


# Writes the index through a temporary file, so a crash never leaves half of it.
def write_items(path, items):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"items": items}, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# A name on one line, with its spaces collapsed, cut to limit characters.
def clean_name(name, limit):
    return " ".join(str(name or "").split())[:limit]


# A new ID, prefix and eight hex digits, that taken(id) does not already name.
def new_id(prefix, taken=None):
    item_id = prefix + secrets.token_hex(4)
    while taken is not None and taken(item_id):
        item_id = prefix + secrets.token_hex(4)
    return item_id
