# Per-reply prompt-cache diagnostics. Each reply of a chat adds one JSON line to cache_log.jsonl in the chat's own
# folder: the time, the token split the provider reported, and a short hash of each part of the prompt. The message
# text is never written. The hashes let a line say which part of the prompt changed since the reply before it, and at
# which chat position the history first differed, which is where the provider's cached prefix had to stop.
import datetime
import hashlib
import json
import os

FILE_NAME = "cache_log.jsonl"


def digest(text):
    # A short hash of a text. Equal texts give equal digests. The text itself is not kept.
    return hashlib.sha256(str(text or "").encode("utf-8", "replace")).hexdigest()[:12]


def stamp():
    # Local time with its UTC offset, so a line reads against the server's own clock.
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


class CacheProbe:
    # Keeps the last reply's hashes for one chat, so each new reply can be compared with it. It lives as long as the
    # chat's engine. A restart, or a settings change that rebuilds the engine, starts again with "first".
    def __init__(self, state_dir):
        self.path = os.path.join(state_dir, FILE_NAME)
        self.prev_system = None
        self.prev_items = None   # {chat position: digest} of the last reply's prompt, newest message included

    def compare(self, system_text, items):
        # Where this prompt first differs from the last one. items maps a chat position to the text sent for it.
        now_system = digest(system_text)
        now_items = {pos: digest(text) for pos, text in items.items()}
        if self.prev_items is None:
            part, at = "first", None
        elif now_system != self.prev_system:
            part, at = "system", None
        else:
            part, at = "none", None
            # Messages that the window has moved past are not a break. Only positions still in the window are compared.
            low = min(now_items) if now_items else 0
            for pos in sorted(self.prev_items):
                if pos >= low and now_items.get(pos) != self.prev_items[pos]:
                    part, at = "history", pos
                    break
        self.prev_system, self.prev_items = now_system, now_items
        return {"system_hash": now_system, "break": part, "break_at": at}

    def write(self, entry):
        # One line appended. A failure raises to the caller, which reports it in the chat log and carries on.
        line = json.dumps(entry, ensure_ascii=False, default=str)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
