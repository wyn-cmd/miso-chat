# Novels, with their backgrounds and theme music.
import os
from charname import display_for, folder_for
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool
from web import editor, music, novels, worlds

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
    _world_ids, _world_store, st = ctx._world_ids, ctx._world_store, ctx.st

    # ---- novels: a narrator writes prose for a cast of characters, in a world. Only the owner sees them.
    def _novel_body(body):
        members = body.get("members")
        if not isinstance(members, list):
            raise HTTPException(400, "Pick the characters for the novel.")
        return str(body.get("name", "")), [folder_for(str(m)) for m in members]

    def _novel_world(body):
        world = body.get("world")
        return None if world in (None, "") else str(world)

    @router.get("/api/novels")
    def novels_list(request: Request):
        user = require(request)
        out = []
        for n in novels.list_for(st.data_dir, user["id"]):
            folder = novels.state_root(st.data_dir, user["id"], n["id"])
            ids = editor.background_ids(_private_group_root(st, user["id"]), n["id"])
            out.append({"id": n["id"], "name": n["name"],
                        "members": [{"key": m, "name": display_for(m)} for m in n["members"]],
                        "world": n["world"], "has_background": bool(ids), "backgrounds": ids,
                        "music": music.public(folder, "/api/novel-music/%s/file/" % n["id"])})
        return {"novels": out, "max": novels.MAX_NOVELS, "min_cast": novels.MIN_CAST, "max_cast": novels.MAX_CAST}

    @router.post("/api/novels")
    async def novel_create(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, members = _novel_body(body)
        solo, _shared = scan_characters(st.char_root)
        store = _world_store(st, user)
        try:
            item = novels.create(st.data_dir, user["id"], name, members, _novel_world(body), solo,
                                 _world_ids(store) | {worlds.NO_WORLD})
        except novels.NovelError as err:
            raise HTTPException(400, str(err))
        # A novel dreams by default: its own dream row is switched on here. The server's dreams_in_novels switch still
        # decides whether any novel dreams at all.
        st.store.dream_update(user["id"], item["id"], enabled=1)
        return {"id": item["id"], "name": item["name"]}

    @router.put("/api/novels/{nid}")
    async def novel_update(nid: str, request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, members = _novel_body(body)
        solo, _shared = scan_characters(st.char_root)
        store = _world_store(st, user)
        try:
            item = novels.update(st.data_dir, user["id"], nid, name, members, _novel_world(body), solo,
                                 _world_ids(store) | {worlds.NO_WORLD})
        except novels.NovelError as err:
            raise HTTPException(400, str(err))
        _drop_slot(st, user, nid)
        return {"id": nid, "name": item["name"]}

    @router.delete("/api/novels/{nid}")
    def novel_delete(nid: str, request: Request):
        _csrf(request)
        user = require(request)
        try:
            novels.delete(st.data_dir, user["id"], nid)
        except novels.NovelError as err:
            raise HTTPException(400, str(err))
        _drop_slot(st, user, nid)
        return {"ok": True}

    # A novel's background and theme music, kept in the novel's own folder: the background beside it under the
    # account folder, the music inside it, which is where every chat keeps its tracks.
    def _novel_dir(user, nid):
        if novels.get(st.data_dir, user["id"], nid) is None:
            raise HTTPException(404, "That novel no longer exists.")
        root = novels.state_root(st.data_dir, user["id"], nid)
        os.makedirs(root, exist_ok=True)
        return root

    @router.post("/api/novels/{nid}/background")
    async def novel_background_save(nid: str, request: Request):
        _csrf(request)
        user = require(request)
        _novel_dir(user, nid)
        root = _private_group_root(st, user["id"])
        data = await request.body()
        try:
            for bid in editor.background_ids(root, nid):
                editor.remove_background(root, nid, bid)
            await run_in_threadpool(editor.add_background, root, nid, data)
        except editor.EditorError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "has_background": True}

    @router.delete("/api/novels/{nid}/background")
    def novel_background_remove(nid: str, request: Request):
        _csrf(request)
        user = require(request)
        _novel_dir(user, nid)
        root = _private_group_root(st, user["id"])
        for bid in editor.background_ids(root, nid):
            editor.remove_background(root, nid, bid)
        return {"ok": True, "has_background": False}

    @router.post("/api/novels/{nid}/music")
    async def novel_music_add(nid: str, request: Request, title: str = ""):
        _csrf(request)
        user = require(request)
        root = _novel_dir(user, nid)
        try:
            await run_in_threadpool(music.add, root, await request.body(), title)
        except music.MusicError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "music": music.public(root, "/api/novel-music/%s/file/" % nid)}

    @router.delete("/api/novels/{nid}/music/{tid}")
    def novel_music_remove(nid: str, tid: str, request: Request):
        _csrf(request)
        user = require(request)
        root = _novel_dir(user, nid)
        try:
            music.remove(root, tid)
        except music.MusicError as err:
            raise HTTPException(404, str(err))
        return {"ok": True, "music": music.public(root, "/api/novel-music/%s/file/" % nid)}

    @router.get("/api/novel-music/{nid}/file/{fname}")
    def novel_music_file(nid: str, fname: str, request: Request):
        user = require(request)
        if novels.get(st.data_dir, user["id"], nid) is None:
            raise HTTPException(404, "Unknown novel.")
        path = music.file_path(novels.state_root(st.data_dir, user["id"], nid), fname)
        if path is None:
            raise HTTPException(404, "No such track.")
        return FileResponse(path, media_type=music.SERVED[os.path.splitext(fname)[1]],
                            headers={"Cache-Control": "private, max-age=300"})

    return router
