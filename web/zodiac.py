# Birthdays and star signs for characters. A character's card carries a "Birthday:" line (MM-DD, or YYYY-MM-DD when
# the year is known) and, derived from it, a "Star sign:" line. The sign meanings are one constant text, sent in the
# shared part of every solo system prompt, so the prompt cache is the same for characters with and without a birthday.
# Pure logic: no model calls, and no clock. "Is it the birthday today?" is answered by the browser, not here.

import datetime
import os
import re

# The Western (tropical) signs. Each row ends on the given month and day; the rows run from January, so a date falls
# in the first row whose end it does not pass. Capricorn wraps the year end and is the fallback after December 21.
SIGN_ENDS = [
    (1, 19, "Capricorn"), (2, 18, "Aquarius"), (3, 20, "Pisces"), (4, 19, "Aries"),
    (5, 20, "Taurus"), (6, 20, "Gemini"), (7, 22, "Cancer"), (8, 22, "Leo"),
    (9, 22, "Virgo"), (10, 22, "Libra"), (11, 21, "Scorpio"), (12, 21, "Sagittarius"),
]
SIGNS = ("Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo", "Libra", "Scorpio", "Sagittarius",
         "Capricorn", "Aquarius", "Pisces")

# One short line per sign: what it is known for and what it stands for. Kept brief, since it goes in every prompt.
SIGN_NOTES = {
    "Aries": "the ram; bold, direct and quick to act. Stands for courage and new beginnings.",
    "Taurus": "the bull; steady, patient and loyal, with a love of comfort. Stands for stability and things that last.",
    "Gemini": "the twins; curious, quick and sociable, and easily restless. Stands for talk, change and two sides of one thing.",
    "Cancer": "the crab; tender, protective and moody, and devoted to home and family. Stands for shelter and deep feeling.",
    "Leo": "the lion; warm, proud and generous, and fond of the stage. Stands for heart, pride and being seen.",
    "Virgo": "the maiden; careful, practical and observant, and hard on herself. Stands for craft, service and order.",
    "Libra": "the scales; charming, fair-minded and keen on harmony, sometimes slow to choose. Stands for balance and partnership.",
    "Scorpio": "the scorpion; intense, private and passionate, and slow to trust. Stands for depth, change and loyalty.",
    "Sagittarius": "the archer; optimistic, free and blunt, always looking further off. Stands for travel, honesty and freedom.",
    "Capricorn": "the sea-goat; disciplined, ambitious and reserved, and dependable over time. Stands for duty, patience and climbing.",
    "Aquarius": "the water-bearer; independent, inventive and detached, with a wide view of others. Stands for originality and the common good.",
    "Pisces": "the fish; dreamy, compassionate and intuitive, and drawn to the sea. Stands for imagination, empathy and endings.",
}

# The shared instruction. A character's own sign is in its card; this only says what the signs mean.
ZODIAC_GUIDE = (
    "\n\n--- Star signs ---\n"
    "A character may have a star sign, shown on its card as \"Star sign:\" (the card also gives the birthday). "
    "Let the sign colour the character's temperament and small habits, lightly, and never state it as a fact "
    "about the user. The twelve signs and what they symbolise:\n"
    + "\n".join(f"- {name}: {SIGN_NOTES[name]}" for name in SIGNS)
)

# Phrases that mention a birthday in the user's words. They count for attitude and mood only when the character's card
# has a birthday, so "happy birthday" to a character without one changes nothing.
BIRTHDAY_MENTION = [r"\bhappy birthday\b", r"\bbelated birthday\b", r"\byour birthday\b", r"\bmany happy returns\b"]

BIRTHDAY_LINE = re.compile(r"^\s*[-*]?\s*birthday\s*:\s*(.+)$", re.I | re.M)
STAR_LINE = re.compile(r"^\s*[-*]?\s*star sign\s*:", re.I)
BIRTHDAY_ANY = re.compile(r"^\s*[-*]?\s*birthday\s*:", re.I)
DATE_FORM = re.compile(r"^(?:(\d{4})-)?(\d{1,2})-(\d{1,2})$")


class BirthdayError(ValueError):
    pass


def sign_for(month, day):
    # The star sign for a month and day. Dates after the last row (December 22 onward) are Capricorn.
    for end_month, end_day, name in SIGN_ENDS:
        if (month, day) <= (end_month, end_day):
            return name
    return "Capricorn"


def parse_birthday(text):
    # Reads "MM-DD" or "YYYY-MM-DD" (ISO, so there is no day-month doubt). Returns (year or None, month, day).
    # The year is checked only as a number; February 29 is allowed, since a year may not be known.
    raw = str(text or "").strip()
    m = DATE_FORM.match(raw)
    if not m:
        raise BirthdayError("Birthday must look like 03-14 or 1990-03-14.")
    year = int(m.group(1)) if m.group(1) else None
    month, day = int(m.group(2)), int(m.group(3))
    try:
        datetime.date(year or 2000, month, day)
    except ValueError:
        raise BirthdayError("That is not a real date.") from None
    if year is not None and not 1900 <= year <= datetime.date.today().year:
        raise BirthdayError("Birth year must be between 1900 and this year.")
    return year, month, day


def canonical(year, month, day):
    # The form written to the card: MM-DD, or YYYY-MM-DD when the year is known.
    if year:
        return f"{year:04d}-{month:02d}-{day:02d}"
    return f"{month:02d}-{day:02d}"


def card_birthday(card_text):
    # The birthday on a card as a dict {year, month, day, sign, text}, or None when the card has no birthday line.
    # A line that does not parse counts as no birthday, so a typo never gives a character a false celebration.
    m = BIRTHDAY_LINE.search(card_text or "")
    if not m:
        return None
    try:
        year, month, day = parse_birthday(m.group(1).split("/")[0])
    except BirthdayError:
        return None
    return {"year": year, "month": month, "day": day, "sign": sign_for(month, day), "text": canonical(year, month, day)}


def folder_birthday(char_dir):
    # The birthday for a character folder, read from its character.md. None when there is none or the file is missing.
    try:
        with open(os.path.join(char_dir, "character.md"), encoding="utf-8", errors="replace") as f:
            return card_birthday(f.read())
    except OSError:
        return None


def set_lines(card, birthday_text):
    # Writes the Birthday and Star sign lines into a card. birthday_text is the canonical form, or "" to remove both.
    # The lines go at the top when the card has none, as the Colour line does. Any other line is left as it was.
    lines = card.replace("\r\n", "\n").split("\n")
    out, placed = [], False
    for line in lines:
        if BIRTHDAY_ANY.match(line) or STAR_LINE.match(line):
            if birthday_text and not placed:
                out.append("Birthday: " + birthday_text)
                out.append("Star sign: " + sign_for(*_month_day(birthday_text)))
                placed = True
            continue
        out.append(line)
    if birthday_text and not placed:
        out = ["Birthday: " + birthday_text, "Star sign: " + sign_for(*_month_day(birthday_text))] + out
    return "\n".join(out)


def sync_star_sign(card):
    # Keeps the Star sign line matching the Birthday line already in the card. A birthday line that does not parse
    # is left exactly as it is, so the card is not changed behind the author's back.
    m = BIRTHDAY_LINE.search(card or "")
    if not m:
        return card
    try:
        _year, month, day = parse_birthday(m.group(1).split("/")[0])
    except BirthdayError:
        return card
    sign = "Star sign: " + sign_for(month, day)
    lines = card.replace("\r\n", "\n").split("\n")
    for i, line in enumerate(lines):
        if STAR_LINE.match(line):
            lines[i] = sign
            return "\n".join(lines)
    # No star sign line yet: put it straight after the birthday line.
    lines = card.replace("\r\n", "\n").split("\n")
    for i, line in enumerate(lines):
        if BIRTHDAY_ANY.match(line):
            lines.insert(i + 1, sign)
            break
    return "\n".join(lines)


def _month_day(text):
    _year, month, day = parse_birthday(text)
    return month, day
