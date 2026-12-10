# A user's personas and their pictures.
from charname import folder_for
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from web import editor, user_personas

from web.app import (
    _csrf,
    _media_for,
    _persona_info,
    _persona_list,
    _read_body,
    load_personas,
    require,
)


def build(ctx):
    router = APIRouter()
    st, store = ctx.st, ctx.store

    @router.post("/api/persona")
    async def set_persona(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        raw_choice = str(body.get("persona", "") or "")
        if user_personas.is_own_id(raw_choice):
            if not user_personas.get(st.data_dir, user["id"], raw_choice):
                raise HTTPException(400, "Unknown persona.")
            choice = raw_choice
        else:
            choice = folder_for(raw_choice) if raw_choice else ""
            if choice and choice not in load_personas(st.char_root):
                raise HTTPException(400, "Unknown persona.")
        # the chat sessions cache the history in memory; a persona switch rebuilds them from disk,
        # so no reply may be streaming, and no stale cached copy may survive to be saved over newer messages
        with st.slots_lock:
            mine = [k for k in st.slots if k[0] == user["id"]]
            if any(st.slots[k].lock.locked() for k in mine):
                raise HTTPException(409, "Wait for the current reply to finish before changing persona.")
            for k in mine:
                st.slots.pop(k, None)
        store.set_pref(user["id"], "persona", choice)
        return {"persona": _persona_info(st, user), "personas": _persona_list(st, user)}

    # ---- personas one account makes for itself (private to that account)
    def _free_persona_sessions(st, user, pid):
        # Cached sessions that use this persona are dropped so the next message reads the new card.
        with st.slots_lock:
            mine = [k for k in st.slots if k[0] == user["id"] and k[2] == pid]
            if any(st.slots[k].lock.locked() for k in mine):
                raise HTTPException(409, "Wait for the current reply to finish first.")
            for k in mine:
                st.slots.pop(k, None)

    def _persona_reply(user):
        return {"persona": _persona_info(st, user), "personas": _persona_list(st, user)}

    @router.post("/api/personas")
    async def persona_create(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        try:
            item = user_personas.create(st.data_dir, user["id"], body.get("name"), body.get("colour"), body.get("description"))
        except user_personas.PersonaError as err:
            raise HTTPException(400, str(err))
        return dict(_persona_reply(user), id=item["id"])

    @router.post("/api/personas/{pid}")
    async def persona_update(pid: str, request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        if not user_personas.is_own_id(pid):
            raise HTTPException(404, "No such persona.")
        _free_persona_sessions(st, user, pid)
        try:
            user_personas.update(st.data_dir, user["id"], pid, body.get("name"), body.get("colour"), body.get("description"))
        except user_personas.PersonaError as err:
            raise HTTPException(400, str(err))
        return _persona_reply(user)

    @router.post("/api/personas/{pid}/delete")
    async def persona_delete(pid: str, request: Request):
        _csrf(request)
        user = require(request)
        if not user_personas.is_own_id(pid):
            raise HTTPException(404, "No such persona.")
        _free_persona_sessions(st, user, pid)
        try:
            user_personas.delete(st.data_dir, user["id"], pid)
        except user_personas.PersonaError as err:
            raise HTTPException(404, str(err))
        if st.store.get_pref(user["id"], "persona") == pid:
            st.store.set_pref(user["id"], "persona", "")   # the deleted persona was in use: play as none
        return _persona_reply(user)

    @router.post("/api/personas/{pid}/icon")
    async def persona_icon_upload(pid: str, request: Request):
        _csrf(request)
        user = require(request)
        if not user_personas.is_own_id(pid) or not user_personas.get(st.data_dir, user["id"], pid):
            raise HTTPException(404, "No such persona.")
        data = await request.body()
        try:
            editor.save_icon(user_personas.root_for(st.data_dir, user["id"]), pid, data)
        except editor.EditorError as err:
            raise HTTPException(400, str(err))
        return {"ok": True}

    @router.get("/api/persona-icon/{pid}")
    def persona_icon(pid: str, request: Request):
        user = require(request)
        if not user_personas.is_own_id(pid) or not user_personas.get(st.data_dir, user["id"], pid):
            raise HTTPException(404, "No such persona.")
        try:
            path = editor.icon_path(user_personas.root_for(st.data_dir, user["id"]), pid)
        except editor.EditorError:
            raise HTTPException(404, "No icon.")
        if path is None:
            raise HTTPException(404, "No icon.")
        media = _media_for(path)
        return FileResponse(path, media_type=media, headers={"Cache-Control": "private, max-age=300"})

    return router
