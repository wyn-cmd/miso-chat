# Debug export: one zip of what this account's chats hold now, for working out why a chat is slow, costs more than it
# should, or behaves oddly. It reads files and rows and writes nothing. It leaves out secrets, sessions, login and audit
# data, other accounts, and pictures. The app keeps no console log, so the export cannot include one.
import datetime
import io
import json
import os
import platform
import sys
import zipfile

from web import branches, novels, palace, tensions, eventgraph, memory_policy, story_bible, offscreen, transfer

FORMAT = "miso-debug"
VERSION = 1
ROOT_SKIP = ("claude-workdir",)
# The files one chat keeps in its state folder: the main chat, and each branch folder the same way.
STATE_FILES = ("memory.json", "memory.md", "pinned.md", "summary.json", "episodes.json", "dream.json",
               "group_config.json", palace.FILE, tensions.FILE, eventgraph.FILE, memory_policy.FILE,
               story_bible.FILE, offscreen.FILE)
# The switches that decide which features run. Other settings, including any secret, are not read.
SWITCHES = ("memory_enabled", "palace_enabled", "episodes_enabled", "dreams_enabled", "dreams_in_novels",
            "mood_enabled", "attitude_enabled", "event_memory_enabled", "memory_policy_enabled",
            "offscreen_enabled", "minigames_enabled")
# Preference keys that could hold a credential are left out, whatever they are named.
SECRET_WORDS = ("key", "token", "secret", "password")

README = """Miso Chat debug export

What is in this zip
- manifest.json: when it was made, the app version, and anything that could not be read.
- settings.json: the feature switches that were on or off on the server.
- account/: this account's tier, preferences, relationship values, schedules and usage counts.
- chats/<chat>/<main or branch id>/: each chat's files as the app stores them. memory.json is the
  message history. The other files are the memory bank, pinned facts, summary, episodes, dreams,
  mind palace, tensions, event graph, memory policy, story bible, off-screen record and group setup.
- characters/<chat>/: the character card files for each chat that has state here.
- summary.json: one line per chat with its message count and last activity.

What is not in it
- No keys, passwords, login sessions, two-factor settings, IP addresses or audit log.
- No pictures, and no other account's data.

Before you share this file, read it. It holds your chat text and character cards.
"""


def _kind(folder, state_root):
    # Novels have their own prefix. A group keeps a group_config.json in its folder, and a character has neither.
    if novels.is_novel(folder):
        return "novel"
    return "group" if os.path.isfile(os.path.join(state_root, "group_config.json")) else "character"


def _json_list(path):
    # The rows of a JSON list file, or None when the file is missing or not a list.
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, list) else None


def _text(obj):
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


def build(data_dir, char_root, store, user, app_version):
    # The debug zip for one account, as bytes. Anything that cannot be read is listed in the manifest's problems.
    uid = user["id"]
    user_root = os.path.join(data_dir, "users", str(uid))
    problems = []
    chats = []
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        folders = sorted(os.listdir(user_root)) if os.path.isdir(user_root) else []
        for folder in folders:
            state_root = os.path.join(user_root, folder)
            if folder in ROOT_SKIP or not os.path.isdir(state_root):
                continue
            listing = branches.listing(state_root)
            roots = [("main", state_root)] + [(b["id"], os.path.join(state_root, branches.DIR, b["id"]))
                                              for b in listing["items"]]
            for label, d in roots:
                if not os.path.isdir(d):
                    continue
                for name in STATE_FILES + (branches.FILE,):
                    path = os.path.join(d, name)
                    if os.path.isfile(path):
                        try:
                            z.write(path, f"chats/{folder}/{label}/{name}")
                        except OSError as err:
                            problems.append(f"{folder}/{label}/{name}: {err.__class__.__name__}")
            # Character cards: the files that define the character, never the pictures.
            char_dir = os.path.join(char_root, folder)
            if os.path.isfile(os.path.join(char_dir, "character.md")):
                for name in transfer.CARD_FILES:
                    if name.startswith("icon.") or name.startswith("background"):
                        continue
                    path = os.path.join(char_dir, name)
                    if os.path.isfile(path):
                        try:
                            z.write(path, f"characters/{folder}/{name}")
                        except OSError as err:
                            problems.append(f"characters/{folder}/{name}: {err.__class__.__name__}")
            messages = _json_list(os.path.join(state_root, "memory.json")) or []
            last = messages[-1].get("ts") if messages and isinstance(messages[-1], dict) else None
            chats.append({"folder": folder, "kind": _kind(folder, state_root), "messages": len(messages),
                          "last_activity": last, "branches": len(listing["items"])})

        try:
            rows = store.debug_rows(uid)
        except Exception as err:   # a database problem leaves the rest of the export in place
            rows = {}
            problems.append(f"account rows: {err.__class__.__name__}")
        rows["prefs"] = [p for p in rows.get("prefs", [])
                         if not any(word in str(p.get("key", "")).lower() for word in SECRET_WORDS)]
        z.writestr("account/relationships.json", _text({k: rows.get(k, []) for k in
                                                        ("moods", "attitudes", "dreams", "directors")}))
        z.writestr("account/usage.json", _text({k: rows.get(k, []) for k in ("usage_daily", "usage_models")}))
        z.writestr("account/preferences.json", _text(rows.get("prefs", [])))
        z.writestr("account/profile.json", _text({"id": uid, "tier": user.get("tier"),
                                                  "is_admin": bool(user.get("is_admin"))}))

        switches = {}
        for key in SWITCHES:
            try:
                switches[key] = store.get_setting(key)
            except Exception as err:
                switches[key] = None
                problems.append(f"setting {key}: {err.__class__.__name__}")
        z.writestr("settings.json", _text(switches))
        z.writestr("summary.json", _text({"chats": chats}))
        z.writestr("README.txt", README)
        manifest = {"format": FORMAT, "version": VERSION, "app_version": app_version,
                    "exported": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                    "platform": sys.platform, "python": platform.python_version(),
                    "chats": len(chats), "problems": problems}
        z.writestr("manifest.json", _text(manifest))
    return buf.getvalue()
