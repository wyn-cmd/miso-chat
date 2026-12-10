# Worlds, scenarios and the world a chat uses.
import datetime
import os
from fastapi import APIRouter, HTTPException, Request
from web import novels, scenarios, worlds

from web.app import (
    _csrf,
    _read_body,
    _resolve_profile,
    _scenarios_path,
    _worlds_path,
    require,
)


def build(ctx):
    router = APIRouter()
    _world_ids, _world_store, st = ctx._world_ids, ctx._world_store, ctx.st

    def _world_save(user, store):
        worlds.save(_worlds_path(st, user["id"]), store)

    @router.get("/api/worlds")
    def worlds_list(request: Request):
        user = require(request)
        store = _world_store(st, user)
        return {"worlds": store["items"], "default": store["default"], "max": worlds.MAX_WORLDS,
                "name_max": worlds.NAME_MAX, "entry_tokens": worlds.ENTRY_TOKENS, "section_tokens": worlds.SECTION_TOKENS,
                "summary_tokens": worlds.SUMMARY_TOKENS,
                "entries_max": worlds.ENTRIES_MAX,
                "sections": [{"key": k, "title": worlds.SECTION_TITLES[k]} for k in worlds.SECTIONS]}

    @router.post("/api/worlds")
    async def world_create(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        store = _world_store(st, user)
        try:
            item = worlds.create(store, body.get("name", ""), body.get("summary", ""), body.get("sections") or {},
                                 datetime.datetime.now().isoformat(timespec="seconds"))
        except worlds.WorldError as err:
            raise HTTPException(400, str(err))
        _world_save(user, store)
        return item

    @router.put("/api/worlds/{wid}")
    async def world_update(wid: str, request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        store = _world_store(st, user)
        try:
            item = worlds.update(store, wid, body.get("name", ""), body.get("summary", ""), body.get("sections") or {})
        except worlds.WorldError as err:
            raise HTTPException(400, str(err))
        _world_save(user, store)
        return item

    @router.delete("/api/worlds/{wid}")
    def world_delete(wid: str, request: Request):
        _csrf(request)
        user = require(request)
        store = _world_store(st, user)
        try:
            worlds.delete(store, wid)
        except worlds.WorldError as err:
            raise HTTPException(400, str(err))
        _world_save(user, store)
        novels.forget_world(st.data_dir, user["id"], wid)
        return {"ok": True}

    # The account's default world: used by every chat and novel that has no world of its own. None clears it.
    @router.post("/api/worlds/default")
    async def world_default(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        wid = body.get("world") or None
        store = _world_store(st, user)
        try:
            worlds.set_default(store, wid)
        except worlds.WorldError as err:
            raise HTTPException(400, str(err))
        _world_save(user, store)
        return {"default": store["default"]}

    # ---- scenarios: an account's own opening messages for chats. Private to the account.
    def _scenario_store(st_, user):
        path = _scenarios_path(st_, user["id"])
        fresh = not os.path.exists(path)
        store = scenarios.load(path)
        if fresh:
            scenarios.save(path, store)   # write the three defaults once, so edits have a file to change
        return store

    def _scenario_save(user, store):
        scenarios.save(_scenarios_path(st, user["id"]), store)

    @router.get("/api/scenarios")
    def scenarios_list(request: Request):
        user = require(request)
        store = _scenario_store(st, user)
        return {"scenarios": store["items"], "mode": store["mode"], "fixed": store["fixed"],
                "max": scenarios.MAX_SCENARIOS, "name_max": scenarios.NAME_MAX, "text_max": scenarios.TEXT_MAX,
                "modes": [{"key": "off", "label": "Off"},
                          {"key": "fixed", "label": "One chosen scenario"},
                          {"key": "random", "label": "Random each new chat"}]}

    @router.post("/api/scenarios")
    async def scenario_create(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        store = _scenario_store(st, user)
        try:
            item = scenarios.create(store, body.get("name", ""), body.get("text", ""),
                                    datetime.datetime.now().isoformat(timespec="seconds"))
        except scenarios.ScenarioError as err:
            raise HTTPException(400, str(err))
        _scenario_save(user, store)
        return item

    @router.put("/api/scenarios/{sid}")
    async def scenario_update(sid: str, request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        store = _scenario_store(st, user)
        try:
            item = scenarios.update(store, sid, body.get("name", ""), body.get("text", ""))
        except scenarios.ScenarioError as err:
            raise HTTPException(400, str(err))
        _scenario_save(user, store)
        return item

    @router.delete("/api/scenarios/{sid}")
    def scenario_delete(sid: str, request: Request):
        _csrf(request)
        user = require(request)
        store = _scenario_store(st, user)
        try:
            scenarios.delete(store, sid)
        except scenarios.ScenarioError as err:
            raise HTTPException(400, str(err))
        _scenario_save(user, store)
        return {"ok": True}

    # How a new chat gets its opening: off, one chosen scenario, or one at random.
    @router.post("/api/scenarios/mode")
    async def scenario_mode(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        store = _scenario_store(st, user)
        try:
            scenarios.set_mode(store, str(body.get("mode") or "off"), body.get("fixed") or None)
        except scenarios.ScenarioError as err:
            raise HTTPException(400, str(err))
        _scenario_save(user, store)
        return {"mode": store["mode"], "fixed": store["fixed"]}

    # The opening a new chat should offer. Nothing is sent: the page shows it with a Start button.
    @router.get("/api/scenario-draft")
    def scenario_draft(request: Request, character: str):
        user = require(request)
        _resolve_profile(st, character, user)
        store = _scenario_store(st, user)
        return {"scenario": scenarios.choose(store)}

    # The world one solo or group chat or a novel uses. A chat with no choice uses the account default; NO_WORLD means none.
    @router.post("/api/chat-world")
    async def chat_world(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, body.get("character", ""), user)
        choice = str(body.get("world") or "")
        store = _world_store(st, user)
        if choice and choice != worlds.NO_WORLD and worlds.get(store, choice) is None:
            raise HTTPException(400, "That world no longer exists.")
        if novels.is_novel(name):
            try:
                novels.set_world(st.data_dir, user["id"], name, choice or None, _world_ids(store) | {worlds.NO_WORLD})
            except novels.NovelError as err:
                raise HTTPException(400, str(err))
        else:
            st.store.set_pref(user["id"], "world:" + name, choice)
        return {"world": choice or None}

    return router
