# Account settings: password, profile, avatar, background and theme music.
import os
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from web import account_profiles, editor, music, passwords
from web.store import verify_password

from web.app import (
    COOKIE,
    MAX_LOGIN_PASSWORD,
    MAX_NEW_PASSWORD,
    MIN_PASSWORD,
    _account_profile_meta,
    _account_target,
    _csrf,
    _has_account_page,
    _lock_error,
    _media_for,
    _password_too_long,
    _read_body,
    _set_session_cookie,
    client_ip,
    require,
)


def build(ctx):
    router = APIRouter()
    login_slots, st, store = ctx.login_slots, ctx.st, ctx.store

    @router.post("/api/password")
    async def change_password(request: Request):
        _csrf(request)
        user = require(request, allow_change=True)
        body = _read_body(await request.json())
        old, new = str(body.get("old", "")), str(body.get("new", ""))
        # Guessing the current password here shares the sign-in lock, so it cannot be tried without limit.
        blocked = store.login_block(user["username"])
        if blocked:
            raise _lock_error(blocked)
        # The check hashes, so it runs off the event loop and under the same cap as sign-in.
        async with login_slots:
            right = len(old) <= MAX_LOGIN_PASSWORD and await run_in_threadpool(verify_password, old, user["pw_hash"])
        if not right:
            lock = store.record_failed_login(user["username"])
            if lock:
                raise _lock_error(lock)
            raise HTTPException(400, "The current password is wrong.")
        store.clear_login_lock(user["username"])
        if len(new) < MIN_PASSWORD:
            raise HTTPException(400, f"New password must be at least {MIN_PASSWORD} characters.")
        if _password_too_long(new):
            raise HTTPException(400, f"New password must be at most {MAX_NEW_PASSWORD} characters.")
        if new == old:
            raise HTTPException(400, "Pick a different password.")
        weak = passwords.refusal(new, user["username"])
        if weak:
            raise HTTPException(400, weak)
        store.set_password(user["id"], new, must_change=False)
        remember = store.session_remembered(request.cookies.get(COOKIE))
        store.end_all_sessions(user["id"])
        store.audit("password_change", user["username"], client_ip(request))
        token = store.new_session(user["id"], remember=remember)
        resp = JSONResponse({"ok": True})
        _set_session_cookie(resp, token, remember)
        return resp

    # ---- account profiles
    @router.post("/api/account/profile")
    async def account_profile_set(request: Request):
        _csrf(request)
        user = require(request)
        if not _has_account_page(user):
            raise HTTPException(403, "This account does not have a profile page.")
        body = _read_body(await request.json())
        has_description = "description" in body
        has_likes = "likes_visible" in body
        if not has_description and not has_likes:
            raise HTTPException(400, "Nothing to save.")
        if has_likes and not isinstance(body["likes_visible"], bool):
            raise HTTPException(400, "The liked characters setting must be on or off.")
        try:
            account_profiles.update(st.data_dir, user["id"],
                                    description=body.get("description") if has_description else None,
                                    likes_visible=body.get("likes_visible") if has_likes else None)
        except account_profiles.AccountProfileError as err:
            raise HTTPException(400, str(err))
        return _account_profile_meta(st, user["id"])

    @router.post("/api/account/avatar")
    async def account_avatar_save(request: Request):
        _csrf(request)
        user = require(request)
        if not _has_account_page(user):
            raise HTTPException(403, "This account does not have a profile page.")
        try:
            account_profiles.save_avatar(st.data_dir, user["id"], await request.body())
        except editor.EditorError as err:
            raise HTTPException(400, str(err))
        return _account_profile_meta(st, user["id"])

    @router.delete("/api/account/avatar")
    def account_avatar_remove(request: Request):
        _csrf(request)
        user = require(request)
        if not _has_account_page(user):
            raise HTTPException(403, "This account does not have a profile page.")
        account_profiles.remove_avatar(st.data_dir, user["id"])
        return _account_profile_meta(st, user["id"])

    @router.post("/api/account/background")
    async def account_background_save(request: Request):
        _csrf(request)
        user = require(request)
        if not _has_account_page(user):
            raise HTTPException(403, "This account does not have a profile page.")
        try:
            await run_in_threadpool(account_profiles.save_background, st.data_dir, user["id"],
                                    await request.body())
        except editor.EditorError as err:
            raise HTTPException(400, str(err))
        return _account_profile_meta(st, user["id"])

    @router.delete("/api/account/background")
    def account_background_remove(request: Request):
        _csrf(request)
        user = require(request)
        if not _has_account_page(user):
            raise HTTPException(403, "This account does not have a profile page.")
        account_profiles.remove_background(st.data_dir, user["id"])
        return _account_profile_meta(st, user["id"])

    @router.get("/api/account-avatar/{username}")
    def account_avatar_get(username: str, request: Request):
        require(request)
        target = _account_target(st, username)
        path = account_profiles.avatar_path(st.data_dir, target["id"])
        if path is None:
            raise HTTPException(404, "No profile picture.")
        return FileResponse(path, media_type=_media_for(path),
                            headers={"Cache-Control": "private, max-age=300"})

    @router.get("/api/account-background/{username}")
    def account_background_get(username: str, request: Request, fmt: str = ""):
        # fmt=mp4 asks for the H.264 copy of a profile video, which phones that cannot play VP9 use.
        require(request)
        target = _account_target(st, username)
        if fmt == "mp4":
            path = account_profiles.background_fallback_path(st.data_dir, target["id"])
        else:
            path = (account_profiles.background_video_path(st.data_dir, target["id"])
                    or account_profiles.background_path(st.data_dir, target["id"]))
        if path is None:
            raise HTTPException(404, "No profile background.")
        return FileResponse(path, media_type=_media_for(path),
                            headers={"Cache-Control": "private, max-age=300"})

    @router.get("/api/account-background-poster/{username}")
    def account_background_poster(username: str, request: Request):
        # The still frame of a video background. Shown while it loads and instead of it when the reader
        # asked for reduced motion.
        require(request)
        target = _account_target(st, username)
        path = account_profiles.background_poster_path(st.data_dir, target["id"])
        if path is None:
            raise HTTPException(404, "No poster frame.")
        return FileResponse(path, media_type="image/jpeg",
                            headers={"Cache-Control": "private, max-age=300"})

    # ---- theme music on an account's profile page: up to three tracks, played while that page is open.
    def _account_music_root(user):
        if not _has_account_page(user):
            raise HTTPException(403, "This account does not have a profile page.")
        return account_profiles.root_for(st.data_dir, user["id"])

    def _account_music_meta(user):
        return music.account_tracks(account_profiles.root_for(st.data_dir, user["id"]), user["username"])

    @router.post("/api/account/music")
    async def account_music_add(request: Request, title: str = ""):
        _csrf(request)
        user = require(request)
        root = _account_music_root(user)
        try:
            await run_in_threadpool(music.add, root, await request.body(), title)
        except music.MusicError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "music": _account_music_meta(user)}

    @router.put("/api/account/music/order")
    async def account_music_order(request: Request):
        _csrf(request)
        user = require(request)
        root = _account_music_root(user)
        body = _read_body(await request.json())
        try:
            music.reorder(root, body.get("ids"))
        except music.MusicError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "music": _account_music_meta(user)}

    @router.delete("/api/account/music/{tid}")
    def account_music_remove(tid: str, request: Request):
        _csrf(request)
        user = require(request)
        root = _account_music_root(user)
        try:
            music.remove(root, tid)
        except music.MusicError as err:
            raise HTTPException(404, str(err))
        return {"ok": True, "music": _account_music_meta(user)}

    @router.get("/api/account-music/{username}/file/{fname}")
    def account_music_file(username: str, fname: str, request: Request):
        require(request)
        target = _account_target(st, username)
        path = music.file_path(account_profiles.root_for(st.data_dir, target["id"]), fname)
        if path is None:
            raise HTTPException(404, "No such track.")
        return FileResponse(path, media_type=music.SERVED[os.path.splitext(fname)[1]],
                            headers={"Cache-Control": "private, max-age=300"})

    return router
