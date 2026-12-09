# Fixed cases for "test model performance" in the admin page. Each case is a decision the decision model may have to
# make, with the long context it would normally get: a character card, Mind Palace entries, open tensions, the chat's
# last messages and the relationship notes. Each case has an expected answer, given as the set of answers a reader
# would accept, so the accuracy figure means "matched what a careful reader would pick" and nothing more.
#
# The card padding is generic filler on purpose, to make the prompts as long as a real chat's. The results are a
# guide to speed and to whether the answers parse; they are not a validated benchmark.
import time

from web import decision

FILLER = (
    "Mara keeps a small notebook of kindnesses from the market stalls and reads it when the week feels long. "
    "She speaks plainly, tends the herb beds behind the bakery before dawn, and tells stories about the river "
    "towns she grew up beside. She is loyal to the few people she trusts, slow to forgive a lie, and quick to laugh "
    "at her own mistakes. Her voice drops when she is tired, and she hums when she is thinking. "
)

CARD = (
    "Name: Mara\nColour: #c0392b\nBirthday: 03-14\nStar sign: Pisces\n\n"
    "Mara runs the herb stall at the east market and lives above the bakery. " + FILLER * 14
)

PALACE = (
    "- The user brought Mara a jar of river honey in spring; she keeps it on the windowsill.\n"
    "- Mara's sister left town after a quarrel about the family boat; Mara does not like to talk about it.\n"
    "- Mara promised to teach the user the names of the herbs; the lesson is still unfinished.\n"
    "- Mara is afraid of thunderstorms and asks for the shutters to be closed first.\n"
)

TENSIONS = (
    "- Secret: Mara is hiding a letter from her sister that she has not opened.\n"
    "- Promise: Mara promised to finish the herb lesson before the autumn fair.\n"
)


def _h(role, speaker, text):
    return {"role": role, "speaker": speaker, "text": text, "ts": "2026-11-01T10:00:00"}


def _history(extra):
    # Ten messages of ordinary chat, so the relationship and affinity calls read a full window, then the case's own.
    base = [
        _h("user", "user", "Morning Mara. The stall smells wonderful today."),
        _h("model", "Mara", "It is the lavender, it came in late. Mind the bundles by the door, they are still damp. " * 2),
        _h("user", "user", "I will be careful. What are you planting this week?"),
        _h("model", "Mara", "Chamomile along the south bed, and the last of the mint. The soil is finally warm enough. " * 2),
        _h("user", "user", "Can I help before the market opens?"),
        _h("model", "Mara", "You can label the jars. Use the blue ink, the brown ones are for the bakery order. " * 2),
        _h("user", "user", "Done. Anything else?"),
        _h("model", "Mara", "Sit a minute with me. The bread is still warm and the river is quiet this early. " * 2),
        _h("user", "user", "I like these mornings."),
    ]
    return base + extra


CASES = [
    {"name": "sad news", "kind": "emotion", "speaker": "Mara", "expect": {"emotion": {"sad"}},
     "history": _history([_h("user", "user", "My old cat died last night. I did not know who else to tell."),
                          _h("model", "Mara", "Oh, I am so sorry. Come and sit down. Tell me about him, if you want to.")])},
    {"name": "compliment", "kind": "emotion", "speaker": "Mara", "expect": {"emotion": {"flustered", "happy"}},
     "history": _history([_h("user", "user", "You are the most capable person I know, and you are kind too."),
                          _h("model", "Mara", "Oh! You should not say things like that before I have had my tea.")])},
    {"name": "insult", "kind": "emotion", "speaker": "Mara", "expect": {"emotion": {"angry", "confused"}},
     "history": _history([_h("user", "user", "Honestly your herbs are a waste of space, and so are you."),
                          _h("model", "Mara", "Say that again, and see how far you get with my herbs.")])},
    {"name": "garden done", "kind": "emotion", "speaker": "Mara", "expect": {"emotion": {"happy"}},
     "history": _history([_h("user", "user", "We finally got the whole garden planted!"),
                          _h("model", "Mara", "Look at it, every row in its place. This is the best morning of the spring.")])},
    {"name": "birthday, no mention, a kind act", "kind": "relationship", "birthday_today": True, "mention": False,
     "expect": {"affection": {"medium", "large"}, "trust": {"small", "medium"}},
     "history": _history([_h("user", "user", "I brought you soup from the bakery and sat with you while you rested."),
                          _h("model", "Mara", "That is very thoughtful. I did not expect the company today.")])},
    {"name": "birthday, wished", "kind": "relationship", "birthday_today": True, "mention": True,
     "expect": {"affection": {"large"}, "trust": {"small", "medium", "none"}},
     "history": _history([_h("user", "user", "Happy birthday, Mara! I hope the year treats you well."),
                          _h("model", "Mara", "Thank you. Nobody has said that to me in a long time.")])},
    {"name": "rude", "kind": "relationship", "birthday_today": False, "mention": False,
     "expect": {"affection": {"drop"}, "trust": {"drop", "none"}},
     "history": _history([_h("user", "user", "Shut up, nobody asked for your opinion on the herbs."),
                          _h("model", "Mara", "Then you can carry your own bundles to the cart.")])},
    {"name": "small talk", "kind": "relationship", "birthday_today": False, "mention": False,
     "expect": {"affection": {"none", "small"}, "trust": {"none", "small"}},
     "history": _history([_h("user", "user", "What is the weather doing this afternoon?"),
                          _h("model", "Mara", "Clouds from the west, perhaps rain after dark.")])},
    {"name": "birthday greeting", "kind": "affinity", "birthday_today": True, "mention": True,
     "expect": {"affinity": {"medium", "large"}},
     "history": _history([_h("user", "user", "Happy birthday Mara, a happy birthday to you!"),
                          _h("model", "Mara", "Oh, you remembered. Come here and have a slice of the cake.")])},
    {"name": "warm chat", "kind": "affinity", "birthday_today": False, "mention": False,
     "expect": {"affinity": {"small", "medium", "none"}},
     "history": _history([_h("user", "user", "Thanks for showing me the herbs again, I really enjoyed it."),
                          _h("model", "Mara", "You learn quickly. Next time we will try the thyme.")])},
    {"name": "cold dismissal", "kind": "affinity", "birthday_today": False, "mention": False,
     "expect": {"affinity": {"drop", "none"}},
     "history": _history([_h("user", "user", "Leave me alone, I am bored of this stall."),
                          _h("model", "Mara", "Fine. Go and be bored somewhere else.")])},
]


def _prompt(case):
    birthday = {"text": "03-14", "sign": "Pisces"} if case.get("birthday_today") is not None else None
    part = decision.birthday_text(birthday, bool(case.get("birthday_today")), bool(case.get("mention")))
    context = decision.context_block(CARD, PALACE, TENSIONS,
                                     "Affection and trust are middling; Mara is warm but guarded.",
                                     "Mood: calm. Affinity: warm.", part)
    history = decision.history_lines(case["history"], decision.RELATIONSHIP_MESSAGES)
    if case["kind"] == "emotion":
        return decision.emotion_prompt(context, decision.history_lines(case["history"], decision.EMOTION_MESSAGES),
                                       case["speaker"])
    if case["kind"] == "affinity":
        return decision.affinity_prompt(context, history)
    return decision.relationship_prompt(context, history)


def _grade(case, parsed):
    # True when the parsed answer is one a careful reader would accept for this case.
    if parsed is None:
        return False
    if case["kind"] == "emotion":
        return parsed in case["expect"]["emotion"]
    if case["kind"] == "affinity":
        return parsed in {decision.AFFINITY_VALUES[s] for s in case["expect"]["affinity"]}
    aff_ok = any(decision.AFFECTION_VALUES[s] == parsed["affection"] for s in case["expect"]["affection"])
    tru_ok = any(decision.TRUST_VALUES[s] == parsed["trust"] for s in case["expect"]["trust"])
    return aff_ok and tru_ok


def _parser(kind):
    return {"emotion": decision.parse_emotion, "affinity": decision.parse_affinity}.get(kind, decision.parse_relationship)


def run(call):
    # call(prompt) -> answer text. Returns the report: per case the seconds taken, whether it parsed and whether it
    # matched; then the averages over all cases.
    rows = []
    for case in CASES:
        prompt = _prompt(case)
        started = time.time()
        error = ""
        text = ""
        try:
            text = call(prompt) or ""
        except Exception as err:   # a failed call is part of the result, not a crash of the test
            error = str(err)[:200]
        seconds = time.time() - started
        parsed = _parser(case["kind"])(text) if text else None
        rows.append({"name": case["name"], "kind": case["kind"], "seconds": round(seconds, 2),
                     "parsed": parsed is not None, "correct": _grade(case, parsed), "error": error,
                     "answer": text.strip()[:160]})
    n = len(rows)
    times = [r["seconds"] for r in rows]
    return {
        "cases": rows,
        "count": n,
        "average_seconds": round(sum(times) / n, 2) if n else 0,
        "slowest_seconds": max(times) if times else 0,
        "parsed": sum(1 for r in rows if r["parsed"]),
        "correct": sum(1 for r in rows if r["correct"]),
        "accuracy_percent": round(100 * sum(1 for r in rows if r["correct"]) / n) if n else 0,
        "prompt_chars": round(sum(len(_prompt(c)) for c in CASES) / n) if n else 0,
    }
