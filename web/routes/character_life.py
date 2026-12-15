# Check-ins, dreams, off-screen scenes, attitude and state.
import os
import pytz
import time
from charname import display_for
from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from web import attitude, bonds, branches, checkins, memgraph, mood, relationship

from web.app import (
    _attitude_view,
    _csrf,
    _dream_view,
    _group_key,
    _load_bonds,
    _label,
    _mood_view,
    _offscreen_fire,
    _offscreen_view,
    _read_body,
    _resolve_profile,
    _slot,
    require,
)


def build(ctx):
    router = APIRouter()
    st = ctx.st

    # Scheduled check-ins. Characters only: a group chat has no single character to send one.
    def _solo_for_checkin(user, character):
        name, is_group = _resolve_profile(st, character, user)
        if is_group:
            raise HTTPException(400, "Scheduled check-ins are for characters, not group chats.")
        return name

    @router.get("/api/checkins")
    def checkin_get(request: Request, character: str):
        user = require(request)
        name = _solo_for_checkin(user, character)
        row = st.store.checkin_get(user["id"], name)
        return checkins.view(row, unread=(row or {}).get("unread", 0))

    @router.post("/api/checkins")
    async def checkin_set(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name = _solo_for_checkin(user, str(body.get("character", "")))
        mode = body.get("mode")
        if mode not in ("at", "random"):
            raise HTTPException(400, "Mode must be at or random.")
        times = {k: checkins.parse_hhmm(body.get(k)) for k in ("at", "start", "end")}
        tz = str(body.get("tz") or "")
        if tz and tz not in pytz.all_timezones_set:
            raise HTTPException(400, "Unknown time zone.")
        if mode == "at" and times["at"] is None:
            raise HTTPException(400, "Give the time as HH:MM.")
        if mode == "random" and (times["start"] is None or times["end"] is None or times["start"] > times["end"]):
            raise HTTPException(400, "Give a random range as two HH:MM times, the start not after the end.")
        try:
            every_days = int(body.get("every_days", 1))
        except (TypeError, ValueError):
            raise HTTPException(400, "The check-in interval must be a whole number of days.")
        if not 1 <= every_days <= 30:
            raise HTTPException(400, "The check-in interval must be between 1 and 30 days.")
        checkins.save_settings(st.store, user["id"], name, body.get("enabled"), mode,
                               times["at"] or 0, times["start"] or 0, times["end"] or 0, tz, every_days)
        row = st.store.checkin_get(user["id"], name)
        return checkins.view(row, unread=row["unread"])

    # Autonomous dreaming settings for one character: on or off, the quiet hours, and the time zone they are in.
    @router.get("/api/dreams")
    def dream_get(request: Request, character: str):
        user = require(request)
        name, _is_group = _resolve_profile(st, character, user)
        row = st.store.dream_get(user["id"], name) or {}
        return _dream_view(st, user["id"], name, row)

    @router.get("/api/dreams/graph")
    def dream_graph(request: Request, character: str):
        # The character's memory graph for the dream page: its memory bank facts, automatic palace entries, events and
        # the links the dreams wrote between them. Read only; no model call.
        user = require(request)
        name, _is_group = _resolve_profile(st, character, user)
        folder = os.path.join(st.data_dir, "users", str(user["id"]), name)
        return memgraph.read(branches.active_dir(folder), folder)

    @router.post("/api/dreams")
    async def dream_set(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, _is_group = _resolve_profile(st, str(body.get("character", "")), user)
        start = checkins.parse_hhmm(body.get("start"))
        end = checkins.parse_hhmm(body.get("end"))
        if start is None or end is None or start == end:
            raise HTTPException(400, "Give the quiet hours as two different HH:MM times.")
        tz = str(body.get("tz") or "")
        if tz and tz not in pytz.all_timezones_set:
            raise HTTPException(400, "Unknown time zone.")
        try:
            every_days = int(body.get("every_days", 1))
        except (TypeError, ValueError):
            raise HTTPException(400, "The dream interval must be a whole number of days.")
        if not 1 <= every_days <= 30:
            raise HTTPException(400, "The dream interval must be between 1 and 30 days.")
        st.store.dream_update(user["id"], name, enabled=int(bool(body.get("enabled"))), every_days=every_days,
                              start_min=start, end_min=end, tz=tz)
        return _dream_view(st, user["id"], name, st.store.dream_get(user["id"], name))

    # Off-screen life: whether this chat lets a daily director write what the character did between sessions,
    # and the newest moments. A manual write is an explicit pass, counted against the server's cap.
    @router.get("/api/offscreen")
    def offscreen_get(request: Request, character: str):
        user = require(request)
        name, is_group = _resolve_profile(st, character, user)
        if is_group:
            raise HTTPException(400, "Only characters have an off-screen life.")
        return _offscreen_view(st, user["id"], name)

    @router.post("/api/offscreen")
    async def offscreen_set(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        if is_group:
            raise HTTPException(400, "Only characters have an off-screen life.")
        if body.get("enabled") is not None:
            st.store.director_update(user["id"], name, enabled=int(bool(body.get("enabled"))))
        if body.get("write"):
            if st.store.get_setting("offscreen_enabled") != "1":
                raise HTTPException(400, "An admin has not turned off-screen life on for this server.")
            if not await run_in_threadpool(_offscreen_fire, st, user["id"], name):
                raise HTTPException(400, "The off-screen pass wrote nothing. Check the server log and try again.")
        return _offscreen_view(st, user["id"], name)

    # A character's relationship with the user as the settings page shows it. Read only.
    @router.get("/api/character-attitude")
    def attitude_view(request: Request, character: str):
        user = require(request)
        name, is_group = _resolve_profile(st, character, user)
        if is_group:
            raise HTTPException(400, "Only characters have a relationship.")
        state = attitude.load(st.store.attitude_get(user["id"], name))
        rel = relationship.labels(os.path.join(st.char_root, name))
        return _attitude_view(st.store.get_setting("attitude_enabled") == "1", state, rel)

    # An admin setting affection or trust by hand. The level is read from the new scores, and the simulation carries
    # on from there, so the next exchange moves them as usual. Every other account gets 403.
    @router.post("/api/character-attitude")
    async def attitude_edit(request: Request):
        _csrf(request)
        user = require(request, admin=True)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        if is_group:
            raise HTTPException(400, "Only characters have a relationship.")
        state = attitude.load(st.store.attitude_get(user["id"], name))
        for key in ("affection", "trust"):
            if body.get(key) is None:
                continue
            try:
                value = float(body[key])
            except (TypeError, ValueError):
                raise HTTPException(400, f"{key.capitalize()} must be a number.")
            if not 0.0 <= value <= 100.0:
                raise HTTPException(400, f"{key.capitalize()} must be between 0 and 100.")
            state[key] = value
        state["level"] = attitude.level_for(state["level"], state["affection"], state["trust"])
        st.store.attitude_save(user["id"], name, attitude.to_row(state))
        rel = relationship.labels(os.path.join(st.char_root, name))
        return _attitude_view(st.store.get_setting("attitude_enabled") == "1", state, rel)

    # What a group's members feel, as shown on the settings page, with each member's mood and bond with the user in this group,
    # and each member's side of its bonds with the others. Read only, and a member with no group row yet shows its solo values.
    @router.get("/api/group-bonds")
    def group_bonds_view(request: Request, character: str):
        user = require(request)
        name, is_group = _resolve_profile(st, character, user)
        if not is_group:
            raise HTTPException(400, "Only group chats have member bonds.")
        engine = _slot(st, user, name, True).engine
        now = time.time()
        mood_on = st.store.get_setting("mood_enabled") == "1"
        att_on = st.store.get_setting("attitude_enabled") == "1"
        rels_on = st.store.get_setting("group_relations_enabled") == "1"
        labels = {m: display_for(m) for m in engine.group_members}
        members = []
        for m in engine.group_members:
            key = _group_key(name, m)
            m_row = st.store.mood_get(user["id"], key) or st.store.mood_get(user["id"], m)
            a_row = st.store.attitude_get(user["id"], key) or st.store.attitude_get(user["id"], m)
            members.append({"name": labels[m],
                            "mood": _mood_view(mood_on, mood.advance(mood.load(m_row, now), now)),
                            "attitude": _attitude_view(att_on, attitude.load(a_row))})
        rels = _load_bonds(st, user["id"], name)
        pairs = [{"from": labels[a], "to": labels[b], "warmth": round(s["warmth"]), "warmth_label": bonds.warmth_label(s["warmth"]),
                  "trust": round(s["trust"]), "trust_label": bonds.trust_label(s["trust"]), "note": s["note"]}
                 for (a, b), s in sorted(rels.items()) if a in labels and b in labels]
        return {"relations_enabled": rels_on, "members": members, "pairs": pairs}

    # A character's mood as the settings page shows it. Read only: the state is moved to now, but not saved.
    @router.get("/api/character-state")
    def mood_view(request: Request, character: str):
        user = require(request)
        name, is_group = _resolve_profile(st, character, user)
        if is_group:
            raise HTTPException(400, "Only characters have a mood.")
        now = time.time()
        state = mood.advance(mood.load(st.store.mood_get(user["id"], name), now), now)
        return _mood_view(st.store.get_setting("mood_enabled") == "1", state)

    # An admin setting energy, affinity or the emotion by hand. Saved at once, so the next reply reads the new
    # values. The emotion is re-read from the numbers unless the admin names one. Every other account gets 403.
    @router.post("/api/character-state")
    async def mood_edit(request: Request):
        _csrf(request)
        user = require(request, admin=True)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        if is_group:
            raise HTTPException(400, "Only characters have a mood.")
        now = time.time()
        state = mood.advance(mood.load(st.store.mood_get(user["id"], name), now), now)
        for key in ("energy", "affinity"):
            if body.get(key) is None:
                continue
            try:
                value = float(body[key])
            except (TypeError, ValueError):
                raise HTTPException(400, f"{key.capitalize()} must be a number.")
            if not 0.0 <= value <= 100.0:
                raise HTTPException(400, f"{key.capitalize()} must be between 0 and 100.")
            state[key] = value
        state = mood.advance(state, now)   # moves the emotion onto the new numbers, adding no energy
        emotion = body.get("emotion")
        if emotion not in (None, ""):
            if emotion not in mood.EMOTIONS:
                raise HTTPException(400, "Unknown emotion.")
            state["emotion"] = emotion
        st.store.mood_save(user["id"], name, state)
        return _mood_view(st.store.get_setting("mood_enabled") == "1", state)

    # A character's remembered items and the standing the retention policy gives each one. Read only: the scores
    # move only when a turn is scored.
    @router.get("/api/memory-policy")
    def memory_policy_view(request: Request, character: str):
        user = require(request)
        name, is_group = _resolve_profile(st, character, user)
        slot = _slot(st, user, name, is_group)
        with slot.lock:
            report = slot.engine.memory_policy_report()
        report["character"] = _label(st, user, name)
        report["limit"] = 40   # the page shows the strongest this many; the rest are counted only
        return report

    @router.get("/api/checkins/unread")
    def checkin_unread(request: Request):
        # Missed check-ins per character, keyed by the name the sidebar and home cards show.
        user = require(request)
        return {"unread": {display_for(c): n for c, n in st.store.checkin_unread_for(user["id"]).items()}}

    @router.post("/api/checkins/read")
    async def checkin_read(request: Request):
        # Opening a chat marks its missed check-ins as read.
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name = _solo_for_checkin(user, str(body.get("character", "")))
        st.store.checkin_update(user["id"], name, unread=0)
        return {"ok": True}

    return router
