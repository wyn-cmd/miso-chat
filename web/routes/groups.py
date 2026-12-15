# Group chats, with their pictures and theme music.
import os
from charname import display_for, folder_for
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool
from web import editor, music, private_groups

from web.app import (
    _csrf,
    _drop_slot,
    _private_group_root,
    _read_body,
    require,
    scan_characters,
)


def build(ctx):
    router = APIRouter()
    st = ctx.st

    def _group_context(user, exclude=None):
        # Names a group must not reuse, and the characters it may hold.
        solo, shared = scan_characters(st.char_root)
        own = [i for i in private_groups.list_for(st.data_dir, user["id"]) if i["id"] != exclude]
        taken = {folder_for(x) for x in solo + list(shared)} | {folder_for(i["name"]) for i in own}
        return solo, taken

    def _group_body(body):
        members = body.get("members")
        if not isinstance(members, list):
            raise HTTPException(400, "Pick the characters for the group.")
        return str(body.get("name", "")), [folder_for(str(m)) for m in members]

    def _group_notes(body):
        notes = body.get("notes") or {}
        if not isinstance(notes, dict):
            raise HTTPException(400, "Notes must be a list of member notes.")
        return {folder_for(str(k)): v for k, v in notes.items()}

    @router.get("/api/groups")
    def groups_list(request: Request):
        user = require(request)
        out = []
        for i in private_groups.list_for(st.data_dir, user["id"]):
            folder = os.path.join(_private_group_root(st, user["id"]), i["id"])
            out.append({"id": i["id"], "name": i["name"], "has_icon": editor.icon_path(_private_group_root(st, user["id"]), i["id"]) is not None,
                        "has_background": bool(editor.background_ids(_private_group_root(st, user["id"]), i["id"])),
                        "music": music.public(folder, "/api/group-music/%s/file/" % i["id"]),
                        "members": [{"key": m, "name": display_for(m)} for m in i["members"]],
                        "notes": {display_for(k): v for k, v in private_groups.get_notes(st.data_dir, user["id"], i["id"]).items()}})
        return {"groups": out, "max": private_groups.MAX_GROUPS, "min_members": private_groups.MIN_MEMBERS,
                "max_members": private_groups.MAX_MEMBERS, "note_max": private_groups.NOTE_MAX}

    @router.post("/api/groups")
    async def group_create(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, members = _group_body(body)
        solo, taken = _group_context(user)
        try:
            item = private_groups.create(st.data_dir, user["id"], name, members, solo, taken, folder_for)
            private_groups.set_notes(st.data_dir, user["id"], item["id"], _group_notes(body), item["members"])
        except private_groups.GroupError as err:
            raise HTTPException(400, str(err))
        return {"id": item["id"], "name": item["name"]}

    # A private group's background: one picture, shown behind its chat. A new one replaces the old.
    @router.post("/api/groups/{gid}/background")
    async def group_background_save(gid: str, request: Request):
        _csrf(request)
        user = require(request)
        if private_groups.get(st.data_dir, user["id"], gid) is None:
            raise HTTPException(404, "That group no longer exists.")
        data = await request.body()
        root = _private_group_root(st, user["id"])
        os.makedirs(os.path.join(root, gid), exist_ok=True)
        try:
            for bid in editor.background_ids(root, gid):
                editor.remove_background(root, gid, bid)
            await run_in_threadpool(editor.add_background, root, gid, data)
        except editor.EditorError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "has_background": True}

    # A private group's picture, shown in the sidebar and on the group's dialog. A new one replaces the old.
    @router.post("/api/groups/{gid}/icon")
    async def group_icon_save(gid: str, request: Request):
        _csrf(request)
        user = require(request)
        if private_groups.get(st.data_dir, user["id"], gid) is None:
            raise HTTPException(404, "That group no longer exists.")
        data = await request.body()
        root = _private_group_root(st, user["id"])
        os.makedirs(os.path.join(root, gid), exist_ok=True)
        try:
            editor.save_icon(root, gid, data)
        except editor.EditorError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "has_icon": True}

    @router.delete("/api/groups/{gid}/icon")
    def group_icon_remove(gid: str, request: Request):
        _csrf(request)
        user = require(request)
        if private_groups.get(st.data_dir, user["id"], gid) is None:
            raise HTTPException(404, "That group no longer exists.")
        path = editor.icon_path(_private_group_root(st, user["id"]), gid)
        if path is not None:
            os.remove(path)
        return {"ok": True, "has_icon": False}

    @router.delete("/api/groups/{gid}/background")
    def group_background_remove(gid: str, request: Request):
        _csrf(request)
        user = require(request)
        if private_groups.get(st.data_dir, user["id"], gid) is None:
            raise HTTPException(404, "That group no longer exists.")
        root = _private_group_root(st, user["id"])
        for bid in editor.background_ids(root, gid):
            editor.remove_background(root, gid, bid)
        return {"ok": True, "has_background": False}

    # A private group's theme music: the same three tracks a character can have, kept in the group's folder.
    @router.post("/api/groups/{gid}/music")
    async def group_music_add(gid: str, request: Request, title: str = ""):
        _csrf(request)
        user = require(request)
        if private_groups.get(st.data_dir, user["id"], gid) is None:
            raise HTTPException(404, "That group no longer exists.")
        folder = os.path.join(_private_group_root(st, user["id"]), gid)
        os.makedirs(folder, exist_ok=True)
        try:
            await run_in_threadpool(music.add, folder, await request.body(), title)
        except music.MusicError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "music": music.public(folder, "/api/group-music/%s/file/" % gid)}

    @router.delete("/api/groups/{gid}/music/{tid}")
    def group_music_remove(gid: str, tid: str, request: Request):
        _csrf(request)
        user = require(request)
        if private_groups.get(st.data_dir, user["id"], gid) is None:
            raise HTTPException(404, "That group no longer exists.")
        folder = os.path.join(_private_group_root(st, user["id"]), gid)
        try:
            music.remove(folder, tid)
        except music.MusicError as err:
            raise HTTPException(404, str(err))
        return {"ok": True, "music": music.public(folder, "/api/group-music/%s/file/" % gid)}

    @router.get("/api/group-music/{gid}/file/{fname}")
    def group_music_file(gid: str, fname: str, request: Request):
        user = require(request)
        if private_groups.get(st.data_dir, user["id"], gid) is None:
            raise HTTPException(404, "Unknown group.")
        path = music.file_path(os.path.join(_private_group_root(st, user["id"]), gid), fname)
        if path is None:
            raise HTTPException(404, "No such track.")
        return FileResponse(path, media_type=music.SERVED[os.path.splitext(fname)[1]],
                            headers={"Cache-Control": "private, max-age=300"})

    @router.put("/api/groups/{gid}")
    async def group_update(gid: str, request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, members = _group_body(body)
        solo, taken = _group_context(user, exclude=gid)
        try:
            item = private_groups.update(st.data_dir, user["id"], gid, name, members, solo, taken, folder_for)
            private_groups.set_notes(st.data_dir, user["id"], gid, _group_notes(body), item["members"])
        except private_groups.GroupError as err:
            raise HTTPException(400, str(err))
        # A member who left takes its mood, bond with the user and bonds with the others with it.
        st.store.drop_group_state(user["id"], gid, keep=set(item["members"]))
        _drop_slot(st, user, gid)
        return {"id": gid, "name": item["name"]}

    @router.delete("/api/groups/{gid}")
    async def group_delete(gid: str, request: Request):
        _csrf(request)
        user = require(request)
        try:
            private_groups.delete(st.data_dir, user["id"], gid)
        except private_groups.GroupError as err:
            raise HTTPException(400, str(err))
        st.store.drop_group_state(user["id"], gid)
        _drop_slot(st, user, gid)
        return {"ok": True}

    return router
