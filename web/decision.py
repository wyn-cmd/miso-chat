# The decision model: an admin-chosen model that makes the multiple-choice calls for chats. It picks the emotion of each
# reply (one-to-one chats, group members and novel lines), and how far the affection, trust and mood affinity should
# move in a one-to-one chat. It writes no reply.
#
# When the admin has set no decision model, nothing here runs and the chat's own model and the keyword rules work as
# before. When the decision model fails, STATE marks it down for RETRY_SECONDS: chats go back to the emotion instruction
# and the keyword rules, and the model is tried again after that.
#
# This module holds the pure parts: the answer options, the value each choice stands for, the prompts, the parsers,
# and the health state. The calls are made by rp_core.
import datetime
import json
import re
import threading
import time

from web import expressions

EMOTIONS = expressions.EMOTIONS
STEPS = ("drop", "none", "small", "medium", "large")
# What each step means in score points. Affection and trust keep the scale of the keyword events; the largest step is
# the largest single change a keyword event can make. Mood affinity has its own, smaller scale.
AFFECTION_VALUES = {"drop": -4.0, "none": 0.0, "small": 1.5, "medium": 3.0, "large": 6.0}
TRUST_VALUES = {"drop": -3.0, "none": 0.0, "small": 1.0, "medium": 2.0, "large": 3.0}
AFFINITY_VALUES = {"drop": -1.0, "none": 0.0, "small": 0.8, "medium": 1.5, "large": 2.5}

# How much of the chat each decision reads. The emotion of a reply needs the reply and the message before it; the
# relationship and mood steps need only the latest exchange, so they read four messages.
EMOTION_MESSAGES = 4
RELATIONSHIP_MESSAGES = 4
DECISION_CLIP = 400  # each history message is cut to this many characters in a decision
CLIP_CHARS = DECISION_CLIP
CARD_CLIP = 1500     # the card, cut to this many characters, when no profile summary is saved for the character
PALACE_ENTRY_CLIP = 200  # each matched Mind Palace entry, cut to this many characters in a decision only
PALACE_CLIP = 800        # all matched entries together, in a decision only (the chat prompt keeps its own budget)
RETRY_SECONDS = 300  # after a failed decision the model is left alone this long before it is tried again

SYSTEM = (
    "You are a decision helper for a roleplay chat. You do not write a reply and you do not speak as a character. "
    "You read the context and make the choices you are asked for. Answer with a single JSON object and nothing "
    "else, for example {\"emotion\": \"happy\"}."
)

# Quoted speech in a novel's prose: straight or curly quotes, kept to one line.
QUOTE = re.compile(r"[“\"]([^“”\"\n]{1,600})[”\"]")


class Health:
    # Whether the admin's decision model is working, for this server process. A failed call marks it down. While it
    # is down the chats use the keyword rules and their own emotion instruction; it is tried again after RETRY_SECONDS.
    def __init__(self):
        self._lock = threading.Lock()
        self._down_since = None
        self._retry_at = 0.0
        self._error = ""

    def is_down(self, now=None):
        now = time.time() if now is None else now
        with self._lock:
            return self._down_since is not None and now < self._retry_at

    def failed(self, error, now=None):
        now = time.time() if now is None else now
        with self._lock:
            if self._down_since is None:
                self._down_since = now
            self._retry_at = now + RETRY_SECONDS   # a failed retry waits another full interval
            self._error = str(error)[:300]

    def worked(self):
        with self._lock:
            self._down_since = None
            self._retry_at = 0.0
            self._error = ""

    def status(self, now=None):
        now = time.time() if now is None else now
        with self._lock:
            since = self._down_since
            error = self._error
            down = self._down_since is not None and now < self._retry_at
        return {"down": down,
                "since": datetime.datetime.fromtimestamp(since).isoformat(timespec="seconds") if since else None,
                "retry_in": max(0, int(self._retry_at - now)) if since else 0,
                "last_error": error}


STATE = Health()


def _object(text):
    # The first JSON object in an answer (the outermost braces), or None.
    if not text:
        return None
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def parse_emotion(text):
    # One of the seven emotions, or None when the answer does not name one.
    data = _object(text)
    if not data:
        return None
    value = str(data.get("emotion") or "").strip().lower()
    return value if value in EMOTIONS else None


def parse_relationship(text):
    # {"affection": points, "trust": points}, both from the steps. None unless both are valid.
    data = _object(text)
    if not data:
        return None
    aff = str(data.get("affection") or "").strip().lower()
    tru = str(data.get("trust") or "").strip().lower()
    if aff not in AFFECTION_VALUES or tru not in TRUST_VALUES:
        return None
    return {"affection": AFFECTION_VALUES[aff], "trust": TRUST_VALUES[tru]}


def parse_affinity(text):
    # The mood affinity gain in points, or None.
    data = _object(text)
    if not data:
        return None
    return AFFINITY_VALUES.get(str(data.get("affinity") or "").strip().lower())


def clip(text, limit=CLIP_CHARS):
    text = str(text or "").strip()
    return text if len(text) <= limit else text[:limit].rstrip() + "..."


def history_lines(entries, count):
    # The last `count` chat messages as "Speaker: text" lines. Entries are the chat's own records.
    lines = []
    for e in entries[-count:]:
        who = "User" if e.get("role") == "user" or e.get("speaker") == "user" else (e.get("speaker") or "Character")
        if e.get("text"):
            lines.append(f"{who}: {clip(e['text'], DECISION_CLIP)}")
    return "\n".join(lines)


def birthday_text(birthday, today_is_birthday, mention):
    # The birthday part of the context. birthday is the card's birthday dict (or None).
    if not birthday:
        return "--- Birthday ---\nThis character's card gives no birthday."
    return ("--- Birthday ---\nThe character's birthday is " + birthday["text"] + " (star sign " + birthday["sign"] + "). "
            "Today is the character's birthday: " + ("yes" if today_is_birthday else "no") + ". "
            "The user's latest message mentions the birthday: " + ("yes" if mention else "no") + ".")


def palace_excerpt(text):
    # The matched Mind Palace entries as a decision reads them: each entry cut short, and as many whole entries as fit in
    # PALACE_CLIP. Only the decision uses this; the chat prompt is built from the full entries as before.
    out, total = [], 0
    for block in (b.strip() for b in str(text or "").split("\n\n")):
        if not block:
            continue
        piece = clip(block, PALACE_ENTRY_CLIP)
        if total + len(piece) > PALACE_CLIP:
            break
        out.append(piece)
        total += len(piece) + 2
    return "\n\n".join(out)


def context_block(card, palace, tensions, relationship, mood, birthday_part):
    # The material every decision reads, ordered from the most stable part to the least. DeepSeek reuses a prompt from
    # its start, so a value that changes each turn must not sit before a part that stays the same. The card and the
    # tension snapshot change rarely (the card when edited, the tensions at a save); the palace matches, the notes and
    # the birthday change every turn, so they follow them. The history and the question come after all of it.
    parts = ["--- Character card ---\n" + str(card)[:CARD_CLIP].rstrip() if card else ""]
    if tensions:
        parts.append("--- Open story tensions (as at the last save) ---\n" + tensions)
    if palace:
        parts.append("--- Mind Palace entries that match this message ---\n" + palace_excerpt(palace))
    if relationship:
        parts.append("--- Relationship as it stands ---\n" + relationship)
    if mood:
        parts.append("--- Mood as it stands ---\n" + mood)
    if birthday_part:
        parts.append(birthday_part)
    return "\n\n".join(p for p in parts if p)


def emotion_prompt(context, history, speaker):
    # The emotion of the most recent reply, which is the last line of the history.
    return (f"{context}\n\n--- Recent messages (the last one is {speaker}'s most recent reply) ---\n{history}\n\n"
            "Pick the emotion for the most recent reply, which is the last message above. It must be the emotion "
            "that reply shows. Choose exactly one of: " + ", ".join(EMOTIONS) + ". "
            "Answer as {\"emotion\": \"<one of those>\"}.")


BIRTHDAY_RULE = ("On the character's birthday, anything kind or thoughtful the user did for the character counts for a "
                 "large gain, even when the user never said it was the birthday. A mention of the birthday counts for a "
                 "large gain on any day.")


def relationship_prompt(context, history):
    return (f"{context}\n\n--- Recent messages ---\n{history}\n\n"
            "Decide how much the latest exchange should move the character's affection and trust toward the user. "
            "Count what the user did and how the character answered. Affection and trust are separate judgements: a "
            "moment can warm affection while trust stays put, and the other way round. Set each on its own evidence. "
            + BIRTHDAY_RULE + " "
            "Choose one step for each: " + ", ".join(STEPS) + ", where drop means lower and none means no change. "
            "Answer as {\"affection\": \"<step>\", \"trust\": \"<step>\"}.")


def affinity_prompt(context, history):
    return (f"{context}\n\n--- Recent messages ---\n{history}\n\n"
            "Decide how much the latest exchange should move the character's mood affinity, its warmth toward the user "
            "for the mood. " + BIRTHDAY_RULE + " Choose one step: " + ", ".join(STEPS) + ", where drop means cooler and "
            "none means no change. Answer as {\"affinity\": \"<step>\"}.")


# For group chats, how much the latest replies should move each member's regard for another member. The steps are the same
# words the other decisions use, though a step here is worth less because a pair moves on every turn.
BOND_VALUES = {"drop": -3.0, "none": 0.0, "small": 1.0, "medium": 2.0, "large": 3.0}
BOND_TRUST_VALUES = {"drop": -2.0, "none": 0.0, "small": 0.6, "medium": 1.2, "large": 2.0}
BOND_MESSAGES = 6


def bond_history(entries, count, labels):
    # The last messages as speaker and text lines, with each member under the name shown for it.
    lines = []
    for e in entries[-count:]:
        who = ("User" if e.get("role") == "user" or e.get("speaker") == "user"
               else labels.get(e.get("speaker"), e.get("speaker") or "Member"))
        if e.get("text"):
            lines.append(f"{who}: {clip(e['text'], DECISION_CLIP)}")
    return "\n".join(lines)


def bonds_prompt(members, history):
    # members is a list of (name shown, one-line description). Each pair is judged on its own side, so two members can
    # move apart, so one may warm to the other while the other stays cool.
    cast = "\n".join(f"- {name}: {line}" if line else f"- {name}" for name, line in members)
    return (f"--- Members of the group ---\n{cast}\n\n--- Recent messages ---\n{history}\n\n"
            "Decide whether the latest replies moved how one member regards another member. Count only what members "
            "said or did to each other, not what they said to the user. Read tone, sarcasm, teasing and subtext, not only "
            "the words. Warmth is liking and ease with the other; trust is belief that the other is honest and reliable. "
            "They are separate judgements. List only pairs that moved, each from the member whose regard changed to the "
            "member it is about. Choose one step for each: " + ", ".join(STEPS) + ", where drop means lower and none means "
            "no change. Answer as {\"pairs\": [{\"from\": \"<name>\", \"to\": \"<name>\", \"warmth\": \"<step>\", "
            "\"trust\": \"<step>\"}]}, or {\"pairs\": []} when nothing moved.")


def parse_bonds(text, labels):
    # [{"a", "b", "warmth", "trust"}] with folders for the names, or None when the answer has no pairs list. Pairs that
    # name an unknown member, or the same member twice, are skipped.
    data = _object(text)
    if not data or not isinstance(data.get("pairs"), list):
        return None
    by_name = {label.lower(): folder for folder, label in labels.items()}
    found = []
    for item in data["pairs"]:
        if not isinstance(item, dict):
            continue
        a = by_name.get(str(item.get("from") or "").strip().lower())
        b = by_name.get(str(item.get("to") or "").strip().lower())
        warmth = str(item.get("warmth") or "none").strip().lower()
        trust = str(item.get("trust") or "none").strip().lower()
        if not a or not b or a == b or warmth not in BOND_VALUES or trust not in BOND_TRUST_VALUES:
            continue
        found.append({"a": a, "b": b, "warmth": BOND_VALUES[warmth], "trust": BOND_TRUST_VALUES[trust]})
    return found


def quote_spans(text):
    # (start, end, quoted text) for each quotation in a novel's prose.
    return [(m.start(), m.end(), m.group(1)) for m in QUOTE.finditer(text or "")]


def novel_prompt(context, spans, text, names):
    # One numbered question per quotation, with the words just before it, so the model can tell who speaks.
    lines = []
    for i, (start, end, quoted) in enumerate(spans, 1):
        before = text[max(0, start - 160):start].replace("\n", " ")
        lines.append(f"{i}. ...{before}[[{quoted}]]")
    return (f"{context}\n\n--- Quoted lines in the latest reply (the quote is inside [[ ]]) ---\n" + "\n".join(lines) + "\n\n"
            "For each numbered line, name who says it and the emotion of that line. The speaker must be one of: "
            + ", ".join(names) + ", or none when it is not a spoken line of one of them. Emotion must be one of: "
            + ", ".join(EMOTIONS) + ". Answer as {\"lines\": [{\"n\": 1, \"speaker\": \"<name or none>\", "
            "\"emotion\": \"<emotion>\"}]} with one entry per numbered line.")


def parse_novel(text, count, names):
    # A list of (speaker, emotion) for each quote, None where the answer gave nothing usable. The list is always
    # `count` long. None when the answer is not the expected object at all.
    data = _object(text)
    if not data or not isinstance(data.get("lines"), list):
        return None
    by_name = {n.lower(): n for n in names}
    out = [(None, None)] * count
    for item in data["lines"]:
        if not isinstance(item, dict):
            continue
        try:
            n = int(item.get("n"))
        except (TypeError, ValueError):
            continue
        if not 1 <= n <= count:
            continue
        speaker = by_name.get(str(item.get("speaker") or "").strip().lower())
        emotion = str(item.get("emotion") or "").strip().lower()
        out[n - 1] = (speaker, emotion if emotion in EMOTIONS else None)
    return out
