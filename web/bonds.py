# Bonds between the members of a group chat. Each ordered pair (a, b) holds how a regards b, with warmth from -100 to 100 and
# trust from 0 to 100, with a short note a dream may write. The pair is directed, so a's bond with b and b's bond with a
# move apart. Like attitude.py this is pure logic with no model call, so a turn moves a pair by keywords found in the
# sentence of a member's reply that names the other member, and a dream may adjust pairs from what it read.

import re

START_WARMTH = 8.0
START_TRUST = 15.0
WARMTH_LIMITS = (-100.0, 100.0)
TRUST_LIMITS = (0.0, 100.0)
MAX_TURN = 3.0          # most one pair's warmth or trust may move in one turn
MAX_DREAM = 10.0        # most a dream may move one value
ADDRESS_GAIN = 0.4      # warmth gained by speaking to a member by name in a plain way
TRUST_GAIN = 0.2        # trust gained with each warm sentence
HEARD_SHARE = 0.5       # the member spoken to feels this share of what the speaker said
NOTE_MAX = 140
DREAM_LINES = 8         # most RELATION lines one dream may apply
SHOWN = 3               # most pairs one member's prompt carries

WARM = re.compile(r"\b(thanks|thank you|glad|love[sd]?|friends?|proud|appreciate[sd]?|grateful|good job|well done|"
                  r"missed you|care about|worried about|protect\w*|hugs?|hugged|grins?|smiles? at|laughs? with|welcome|"
                  r"good to see|forgive\w*|sorry|apologi[sz]\w*|admire[sd]?|impressive|brilliant|kindly|gentle|nudges?|"
                  r"pats?|squeezes?|holds? (?:his|her|their) hand|stays? close|there for you|reassur\w*|comfort\w*|"
                  r"wink\w*|beams?)\b", re.I)
COLD = re.compile(r"\b(hate[sd]?|idiot|stupid|dumb|shut up|liar|annoying|get lost|pathetic|useless|fool(?:ish)?|"
                  r"disgusting|sneers?|glares?|glowers?|scoffs?|snaps? at|snarls?|despise[sd]?|loathe[sd]?|traitor|"
                  r"coward|worthless|spare me|don'?t care|none of your business|back off|keep away|"
                  r"turns? (?:his|her|their|its) back|rolls? (?:his|her|their|its) eyes|cold shoulder|ignores?|"
                  r"waves? (?:you|him|her|them) off|mocks?|sneering|contempt\w*|pitiful|incompetent)\b", re.I)
TRUSTING = re.compile(r"\b(trust you|trust (?:him|her|them)|count on|rely on|have my back|believe you|vouch for|"
                      r"covered|safe with you|your word|leave it to you|depend on)\b", re.I)
DISTRUST = re.compile(r"\b(lied|lying|betray\w*|cheat\w*|deceiv\w*|backstab\w*|sneaky|don'?t trust|can'?t trust|"
                      r"hiding something|double.?cross\w*|snitch\w*|sold us out|go behind|not buying)\b", re.I)
# A word that strengthens the feeling in its sentence. A playful tease ("you idiot, I love you") is read as warm.
STRONG = re.compile(r"\b(so|really|very|truly|deeply|utterly|absolutely|completely|always|never again)\b", re.I)
PLAYFUL = re.compile(r"(?:\bhaha\b|\bhehe\b|\blol\b|\bjust kidding\b|\bteas\w*|\bplayful\w*|\bjok\w*|;\)|:\))", re.I)
SECOND_PERSON = re.compile(r"\b(you|your|yours|yourself)\b", re.I)
NEGATIONS = {"not", "never", "no", "dont", "didnt", "doesnt", "wont", "cant", "cannot", "hardly", "without"}


def fresh():
    return {"warmth": START_WARMTH, "trust": START_TRUST, "note": "", "exchanges": 0}


def load(row):
    if not row:
        return fresh()
    return {"warmth": float(row["warmth"]), "trust": float(row["trust"]), "note": str(row.get("note") or ""),
            "exchanges": int(row.get("exchanges") or 0)}


def _clamp(value, limits):
    return max(limits[0], min(limits[1], value))


def warmth_label(value):
    if value <= -50:
        return "hostile"
    if value <= -15:
        return "cold"
    if value < 15:
        return "neutral"
    if value < 45:
        return "friendly"
    if value < 75:
        return "close"
    return "devoted"


def trust_label(value):
    if value < 20:
        return "distrusts them"
    if value < 50:
        return "unsure of them"
    if value < 75:
        return "trusts them"
    return "relies on them"


def _negated(text, start):
    # A negation in the three words before a match turns it off ("I don't hate you").
    words = re.findall(r"[a-z']+", text[:start].lower())[-3:]
    return any(w.replace("'", "") in NEGATIONS for w in words)


def _hit(pattern, text):
    return any(not _negated(text, m.start()) for m in pattern.finditer(text))


def _name_regex(label):
    return re.compile(r"(?<!\w)" + re.escape(label.lower()) + r"(?!\w)")


def _aliases(labels):
    # Every way a member may be named in a reply, using the shown name and its first word when that is long enough and no other
    # member shares it.
    firsts = {}
    for folder, label in labels.items():
        first = label.split()[0] if label.split() else label
        firsts.setdefault(first.lower(), []).append(folder)
    out = {}
    for folder, label in labels.items():
        names = [label]
        first = label.split()[0] if label.split() else ""
        if first and first != label and len(first) >= 3 and len(firsts[first.lower()]) == 1:
            names.append(first)
        out[folder] = [_name_regex(n) for n in names]
    return out


def sentiment(sentence, named=True):
    # (warmth change, trust change) for one sentence aimed at another member. A sentence that names the member gains a
    # little warmth for being addressed at all, while one that only says "you" to the previous speaker moves only on feeling.
    warmth, trust = (ADDRESS_GAIN if named else 0.0), 0.0
    warm, cold = _hit(WARM, sentence), _hit(COLD, sentence)
    boost = 1.5 if STRONG.search(sentence) else 1.0
    if warm:
        warmth += 1.0 * boost
        trust += TRUST_GAIN
    if cold:
        # Teasing between friends reads cold by its words and warm by its tone, because a joke softens the sting.
        warmth = -1.0 * boost * (0.4 if PLAYFUL.search(sentence) else 1.0)
    if _hit(TRUSTING, sentence):
        trust += 0.8 * boost
    if _hit(DISTRUST, sentence):
        trust -= 1.2 * boost
        warmth -= 0.4
    return warmth, trust


def apply_turn(rels, replies, labels):
    # rels maps (a, b) to a pair state and is changed in place, and a missing pair starts fresh. replies is a list of
    # (speaker folder, text) for this turn and labels maps a folder to the name shown. Returns the pairs that moved.
    aliases = _aliases(labels)
    moved = {}
    previous = None   # who spoke just before this reply, the one a nameless "you" is taken to mean
    for speaker, text in replies:
        if speaker not in labels:
            continue
        sentences = re.split(r"(?<=[.!?\n])\s+", str(text or ""))
        named = {s: [o for o, patterns in aliases.items() if o != speaker and any(p.search(s.lower()) for p in patterns)]
                 for s in sentences}
        anyone = any(named.values())
        carry = None   # the member named in an earlier sentence of this reply, whom a later "you" still means
        for sentence in sentences:
            targets = [(o, True) for o in named[sentence]]
            if targets:
                carry = targets[0][0]
            elif SECOND_PERSON.search(sentence):
                if carry:
                    targets = [(carry, False)]
                elif not anyone and previous and previous != speaker:
                    targets = [(previous, False)]
            for other, was_named in targets:
                dw, dt = sentiment(sentence, was_named)
                if not (dw or dt):
                    continue
                _move(rels, moved, (speaker, other), dw, dt)
                _move(rels, moved, (other, speaker), dw * HEARD_SHARE, dt * HEARD_SHARE)
        previous = speaker
    return set(moved)


def _move(rels, moved, pair, dw, dt):
    # Moves one pair, keeping the turn's total change to the pair within MAX_TURN either way.
    state = rels.setdefault(pair, fresh())
    gone = moved.setdefault(pair, [0.0, 0.0])
    gw = max(-MAX_TURN - gone[0], min(MAX_TURN - gone[0], dw))
    gt = max(-MAX_TURN - gone[1], min(MAX_TURN - gone[1], dt))
    gone[0] += gw
    gone[1] += gt
    state["warmth"] = _clamp(state["warmth"] + gw, WARMTH_LIMITS)
    state["trust"] = _clamp(state["trust"] + gt, TRUST_LIMITS)
    state["exchanges"] += 1


def interacting(replies, labels):
    # Whether the turn holds any exchange between members, when two members spoke or a reply names another member. A turn
    # without one has nothing for the decision model to judge.
    if len({s for s, _ in replies if s in labels}) >= 2:
        return True
    aliases = _aliases(labels)
    return any(o != speaker and any(p.search(str(text or "").lower()) for p in patterns)
               for speaker, text in replies for o, patterns in aliases.items())


def apply_decided(rels, items):
    # Applies the decision model's pairs for a turn, each exactly as judged and kept within MAX_TURN. Returns the pairs moved.
    moved = {}
    for item in items:
        if item["warmth"] or item["trust"]:
            _move(rels, moved, (item["a"], item["b"]), item["warmth"], item["trust"])
    return set(moved)


def _default(state):
    return (abs(state["warmth"] - START_WARMTH) < 6 and abs(state["trust"] - START_TRUST) < 10 and not state["note"])


def describe(member, rels, labels, recent):
    # The bonds one member carries into its reply, giving its side of each pair with the members who spoke most recently, newest
    # first, at most SHOWN of them, and none that is still at the starting values. Bands and notes only, never numbers.
    lines = []
    seen = set()
    for other in recent:
        if other == member or other in seen or other not in labels:
            continue
        seen.add(other)
        state = rels.get((member, other))
        if state is None or _default(state):
            continue
        line = f"- {labels[other]}: {warmth_label(state['warmth'])}, {trust_label(state['trust'])}"
        if state["note"]:
            line += f". {state['note']}"
        lines.append(line)
        if len(lines) >= SHOWN:
            break
    if not lines:
        return ""
    return ("[How you regard the others in this group, from your side. Let it colour how you speak to each of them, in "
            "your own voice.]\n" + "\n".join(lines))


RELATION_NOTE = (
    "RELATION: member | other member | warmth change | trust change | one short note\n"
    "Write a RELATION line only when the chat shows that the first member's feeling for the second really moved, at "
    "most eight lines. Each change is a whole number from -10 to 10. Use the member names as shown, and no | inside "
    "the note. The note is optional and says why in a few words."
)


def parse_relations(text, labels):
    # RELATION lines from a dream reply, as dicts with the two folders, the changes and the note. Unknown names are skipped.
    by_name = {label.lower(): folder for folder, label in labels.items()}
    by_name.update({folder.lower(): folder for folder in labels})
    found = []
    for raw in (text or "").splitlines():
        match = re.match(r"^RELATION\s*:\s*(.*)$", raw.strip(), re.I)
        if not match:
            continue
        parts = [p.strip() for p in match.group(1).split("|")]
        if len(parts) < 4:
            continue
        a, b = by_name.get(parts[0].lower()), by_name.get(parts[1].lower())
        if not a or not b or a == b:
            continue
        try:
            dw, dt = float(parts[2]), float(parts[3])
        except ValueError:
            continue
        found.append({"a": a, "b": b, "warmth": max(-MAX_DREAM, min(MAX_DREAM, dw)),
                      "trust": max(-MAX_DREAM, min(MAX_DREAM, dt)),
                      "note": (parts[4] if len(parts) > 4 else "")[:NOTE_MAX]})
        if len(found) >= DREAM_LINES:
            break
    return found


def apply_dream(rels, items):
    # Applies parsed RELATION lines. Returns the pairs that changed.
    moved = set()
    for item in items:
        pair = (item["a"], item["b"])
        state = rels.setdefault(pair, fresh())
        state["warmth"] = _clamp(state["warmth"] + item["warmth"], WARMTH_LIMITS)
        state["trust"] = _clamp(state["trust"] + item["trust"], TRUST_LIMITS)
        if item["note"]:
            state["note"] = item["note"]
        moved.add(pair)
    return moved
