# Two-factor set-up for the signed-in account.
from fastapi import APIRouter, HTTPException, Request
from web import secure

from web.app import (
    _check_session_code,
    _csrf,
    _read_body,
    _server_key,
    _session_gate,
    _session_miss,
    _totp_aad,
    _twofa_state,
    log,
    require,
)


def build(ctx):
    router = APIRouter()
    store = ctx.store

    # ---- two-factor sign-in for the signed-in account
    @router.get("/api/2fa")
    def twofa_status(request: Request):
        user = require(request, allow_change=True)
        return {"state": _twofa_state(user), "required": bool(user["totp_required"])}

    @router.post("/api/2fa/start")
    async def twofa_start(request: Request):
        # A new secret for the app. Two-factor sign-in stays off until a code from the app is confirmed.
        _csrf(request)
        user = require(request, allow_change=True)
        if _twofa_state(user) == "on":
            raise HTTPException(400, "Two-factor sign-in is already on.")
        secret = secure.new_totp_secret()
        store.set_totp(user["id"], secure.seal(_server_key(), secret, _totp_aad(user["id"])),
                       bool(user["totp_required"]), False, -1)
        return {"secret": secret, "qr": secure.qr_svg(secure.provisioning_uri(secret, user["username"]))}

    @router.post("/api/2fa/confirm")
    async def twofa_confirm(request: Request):
        _csrf(request)
        user = require(request, allow_change=True)
        body = _read_body(await request.json())
        if not user["totp_secret"] or user["totp_confirmed"]:
            raise HTTPException(400, "Start two-factor sign-in first.")
        step = _check_session_code(user, body.get("code"))
        store.set_totp(user["id"], user["totp_secret"], True, True, step)
        log(f"two-factor sign-in turned on for {user['username']}")
        return {"ok": True}

    @router.post("/api/2fa/disable")
    async def twofa_disable(request: Request):
        _csrf(request)
        user = require(request, allow_change=True)
        body = _read_body(await request.json())
        if user["totp_required"]:
            raise HTTPException(403, "An admin requires two-factor sign-in on this account.")
        if _twofa_state(user) != "on":
            raise HTTPException(400, "Two-factor sign-in is not on.")
        _session_gate(user)
        if store.authenticate(user["username"], str(body.get("password", ""))) is None:
            _session_miss(user, "Wrong password.")
        _check_session_code(user, body.get("code"))
        store.set_totp(user["id"], None, False, False, -1)
        log(f"two-factor sign-in turned off for {user['username']}")
        return {"ok": True}

    return router
