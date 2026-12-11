# Admin backups.
import os
import time
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from web import backup, secure

from web.app import (
    _build_backup_file,
    _check_session_code,
    _csrf,
    _read_body,
    _session_code_fails,
    _session_gate,
    _session_miss,
    _twofa_state,
    log,
    require,
)


def build(ctx):
    router = APIRouter()
    st, store = ctx.st, ctx.store

    # ---- encrypted backups: admins with two-factor sign-in on; one backup password, set once
    def _backup_admin(user, code):
        if _twofa_state(user) != "on":
            raise HTTPException(403, "Turn on two-factor sign-in for your admin account before making backups.")
        store.set_totp_step(user["id"], _check_session_code(user, code))

    @router.get("/api/admin/backup")
    def backup_status(request: Request):
        user = require(request, admin=True)
        return {"password_set": store.backup_verifier() is not None, "two_factor_on": _twofa_state(user) == "on"}

    @router.post("/api/admin/backup/password")
    async def backup_password_set(request: Request):
        _csrf(request)
        user = require(request, admin=True)
        body = _read_body(await request.json())
        _backup_admin(user, body.get("code"))
        pw = str(body.get("password", ""))
        if not secure.new_backup_password_ok(pw):
            raise HTTPException(400, "The backup password needs at least 12 characters.")
        verifier = await run_in_threadpool(secure.backup_verifier, pw)
        if not store.set_backup_verifier_once(verifier):
            raise HTTPException(409, "The backup password is already set.")
        log(f"backup password set by {user['username']}")
        return {"ok": True}

    @router.post("/api/admin/backup")
    async def backup_make(request: Request):
        _csrf(request)
        user = require(request, admin=True)
        body = _read_body(await request.json())
        kind = str(body.get("kind", ""))
        if kind not in backup.KINDS:
            raise HTTPException(400, "Choose a data backup or a full backup.")
        _backup_admin(user, body.get("code"))
        verifier = store.backup_verifier()
        if verifier is None:
            raise HTTPException(409, "Set the backup password first.")
        pw = str(body.get("password", ""))
        _session_gate(user)
        if not await run_in_threadpool(secure.check_backup_verifier, pw, verifier):
            _session_miss(user, "Wrong backup password.")
        _session_code_fails.pop(user["id"], None)
        try:
            out_path = await run_in_threadpool(_build_backup_file, st, kind, pw)
        except backup.BackupError as err:
            raise HTTPException(413, str(err))
        log(f"{kind} backup made by {user['username']}")
        name = f"miso-{kind}-backup-{time.strftime('%Y%m%d-%H%M')}.mbk"

        def _cleanup(p):
            try:
                os.unlink(p)
            except OSError:
                pass

        return FileResponse(
            out_path,
            media_type="application/octet-stream",
            filename=name,
            headers={"Cache-Control": "no-store"},
            background=BackgroundTask(_cleanup, out_path),
        )

    return router
