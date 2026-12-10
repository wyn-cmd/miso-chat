# The open tensions of a chat.
from fastapi import APIRouter, HTTPException, Request
from web import novels, tensions

from web.app import (
    _csrf,
    _read_body,
    _resolve_profile,
    _slot,
    require,
)


def build(ctx):
    router = APIRouter()
    st = ctx.st

    # ---- tensions: the open threads of one chat, and when they are read (off, on the nightly dream, or on each memory
    # bank save). The record is held by the chat's engine, so each edit goes through the chat's slot.
    def _tension_chat(user, character):
        name, is_group = _resolve_profile(st, character, user)
        return name, _slot(st, user, name, is_group)

    @router.get("/api/tensions")
    def tensions_get(request: Request, character: str):
        user = require(request)
        name, slot = _tension_chat(user, character)
        # The world this chat is set to: a novel keeps its own, any other chat keeps a preference. "" is the default.
        if novels.is_novel(name):
            item = novels.get(st.data_dir, user["id"], name)
            world = (item["world"] or "") if item else ""
        else:
            world = st.store.get_pref(user["id"], "world:" + name) or ""
        with slot.lock:
            eng = slot.engine
            return {"mode": eng.tension_mode, "modes": list(tensions.MODES), "items": eng.tensions["items"],
                    "covered": eng.tensions["covered"], "history": len(eng.full_history), "world": world}

    @router.post("/api/tensions/mode")
    async def tensions_mode(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        mode = str(body.get("mode", ""))
        if mode not in tensions.MODES:
            raise HTTPException(400, "The tension mode must be off, dream or save.")
        name, is_group = _resolve_profile(st, body.get("character", ""), user)
        st.store.set_pref(user["id"], "tension:" + name, mode)
        slot = _slot(st, user, name, is_group)
        with slot.lock:
            slot.engine.tension_mode = mode
        return {"mode": mode}

    @router.post("/api/tensions/resolve")
    async def tensions_resolve(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        _name, slot = _tension_chat(user, body.get("character", ""))
        with slot.lock:
            slot.engine.resolve_tension(str(body.get("id", "")), str(body.get("how", "")).strip()[:tensions.FIELD_MAX])
            return {"items": slot.engine.tensions["items"]}

    @router.post("/api/tensions/drop")
    async def tensions_drop(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        _name, slot = _tension_chat(user, body.get("character", ""))
        with slot.lock:
            slot.engine.drop_tension(str(body.get("id", "")))
            return {"items": slot.engine.tensions["items"]}

    return router
