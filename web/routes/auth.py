# Sign-in, sign-out and the two-factor sign-in step.
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from web import secure
from web.store import needs_rehash

from web.app import (
    COOKIE,
    COOKIE_SECURE,
    MAX_LOGIN_PASSWORD,
    MAX_LOGIN_USERNAME,
    _account_profile_meta,
    _avatar_shape,
    _bubble_pref,
    _csrf,
    _extra_models,
    _flag,
    _has_account_page,
    _ip_error,
    _ip_limited,
    _ip_note_fail,
    _lock_error,
    _media_features,
    _model_allowed,
    _open_secret,
    _persona_info,
    _persona_list,
    _read_body,
    _reasoning_view,
    _reply_bounds,
    _reply_target,
    _server_key,
    _set_session_cookie,
    _shade_pref,
    _thinking_on,
    _totp_aad,
    _usage_summary,
    client_ip,
    require,
)


def build(ctx):
    router = APIRouter()
    login_slots, st, store = ctx.login_slots, ctx.st, ctx.store

    @router.post("/api/login")
    async def login(request: Request):
        _csrf(request)
        body = _read_body(await request.json())
        username = body.get("username")
        username = username.strip() if isinstance(username, str) else ""
        password = body.get("password")
        password = password if isinstance(password, str) else ""
        # Off unless the box is ticked: a sign-in that says nothing gets a session cookie, not a 30-day one.
        remember = _flag(body.get("remember"), False)
        ip = client_ip(request)
        # Input no account could match is refused before any lookup or hash, with the wrong-password answer.
        if not username or len(username) > MAX_LOGIN_USERNAME or len(password) > MAX_LOGIN_PASSWORD:
            raise HTTPException(401, "Wrong username or password.")
        if _ip_limited(ip):
            raise HTTPException(429, "Too many failed sign-ins from this address. Wait 15 minutes and try again.")
        # A locked name is refused before its password is checked, so the lock can't be guessed through.
        blocked = store.login_block(username)
        if blocked:
            raise _lock_error(blocked)
        if store.ip_blocked(username, ip):
            raise _ip_error()
        async with login_slots:
            user = await run_in_threadpool(store.authenticate, username, password)
        if user is None:
            # Both counters move on every wrong guess, even for names that don't exist.
            _ip_note_fail(ip)
            ip_locked = store.record_failed_ip(username, ip)
            lock = store.record_failed_login(username)
            store.audit("login_fail", username, ip)
            if lock:
                if lock[0] == "permanent":
                    found = store.find_user(username)
                    if found:
                        store.end_all_sessions(found["id"])
                    store.audit("account_lock", username, ip, "permanent")
                raise _lock_error(lock)
            if ip_locked:
                store.audit("ip_block", username, ip)
                raise _ip_error()
            raise HTTPException(401, "Wrong username or password.")
        if not user["totp_enabled"]:
            # Counters clear only once a sign-in is complete. With two-factor on, a correct password
            # is half of it, so the code step clears them when the code is right.
            store.clear_login_lock(username)
            store.clear_ip_throttle(username, ip)
            store.audit("login_success", user["username"], ip)
        if needs_rehash(user["pw_hash"]):
            # Hashes made at a lower scrypt cost are upgraded now that the password is known.
            await run_in_threadpool(store.upgrade_hash, user["id"], password)
        if user["totp_enabled"]:
            # Two-factor sign-in: the password only opens a short pending session that finishes with a code.
            key = _server_key()
            if not user["totp_confirmed"]:
                # First sign-in with two-factor on: a new secret to set up the app. The password is enough to see it.
                secret = secure.new_totp_secret()
                store.set_totp(user["id"], secure.seal(key, secret, _totp_aad(user["id"])), True, False)
                token = store.new_pending_session(user["id"], "setup", remember)
                qr = await run_in_threadpool(secure.qr_svg, secure.provisioning_uri(secret, user["username"]))
                resp = JSONResponse({"setup_2fa": True, "secret": secret, "qr": qr})
            else:
                token = store.new_pending_session(user["id"], "otp", remember)
                resp = JSONResponse({"otp_required": True})
            _set_session_cookie(resp, token, remember)
            return resp
        token = store.new_session(user["id"], remember=remember)
        resp = JSONResponse({"must_change": bool(user["must_change"]), "is_admin": bool(user["is_admin"])})
        _set_session_cookie(resp, token, remember)
        return resp

    @router.get("/api/login/2fa/setup")
    def login_2fa_setup(request: Request):
        # The set-up page reads its QR code and key again on each load. Only a pending first set-up sees them.
        user = store.pending_user(request.cookies.get(COOKIE), "setup")
        if user is None:
            raise HTTPException(401, "Sign in again.")
        secret = _open_secret(user)
        return {"secret": secret, "qr": secure.qr_svg(secure.provisioning_uri(secret, user["username"]))}

    @router.post("/api/login/2fa")
    async def login_2fa(request: Request):
        # Finishes a sign-in that needed a code: the app's code, or the first code after set-up.
        _csrf(request)
        body = _read_body(await request.json())
        token = request.cookies.get(COOKIE)
        stage, user = "otp", store.pending_user(token, "otp")
        if user is None:
            stage, user = "setup", store.pending_user(token, "setup")
        if user is None:
            raise HTTPException(401, "Sign in again.")
        ip = client_ip(request)
        if _ip_limited(ip):
            raise HTTPException(429, "Too many failed sign-ins from this address. Wait 15 minutes and try again.")
        blocked = store.login_block(user["username"])
        if blocked:
            raise _lock_error(blocked)
        ok, step = secure.check_code(_open_secret(user), str(body.get("code", "")), last_step=user["totp_step"])
        if not ok:
            _ip_note_fail(ip)
            lock = store.record_failed_login(user["username"])
            store.audit("login_2fa_fail", user["username"], ip)
            if lock:
                if lock[0] == "permanent":
                    store.end_all_sessions(user["id"])
                raise _lock_error(lock)
            raise HTTPException(401, "That code is wrong or was already used. Enter the one showing now.")
        store.clear_login_lock(user["username"])
        store.clear_ip_throttle(user["username"], client_ip(request))
        store.audit("login_success", user["username"], ip, "2fa")
        if stage == "setup":
            store.set_totp(user["id"], user["totp_secret"], True, True, step)
        else:
            store.set_totp_step(user["id"], step)
        store.promote_session(token, bool(user["remember"]))
        resp = JSONResponse({"must_change": bool(user["must_change"]), "is_admin": bool(user["is_admin"])})
        _set_session_cookie(resp, token, bool(user["remember"]))
        return resp

    @router.post("/api/logout")
    def logout(request: Request):
        _csrf(request)
        store.end_session(request.cookies.get(COOKIE))
        resp = JSONResponse({"ok": True})
        # The deleting cookie must carry the same attributes as the one it removes, or the browser keeps the old one.
        resp.delete_cookie(COOKIE, path="/", secure=COOKIE_SECURE, httponly=True, samesite="lax")
        return resp

    @router.get("/api/me")
    def me(request: Request):
        user = require(request, allow_change=True)
        info = {"username": user["username"], "is_admin": bool(user["is_admin"]),
                "must_change": bool(user["must_change"])}
        info["features"] = {"memory": st.store.get_setting("memory_enabled") == "1",
                            "palace": st.store.get_setting("palace_enabled") == "1",
                            "minigames": st.store.get_setting("minigames_enabled") == "1",
                            **_media_features(st, user)}
        if not user["must_change"]:
            info["usage"] = _usage_summary(st, user)
            info["global"] = {"requests_today": store.global_requests_today(),
                              "cap": int(store.get_setting("global_daily_cap"))}
            info["persona"] = _persona_info(st, user)
            info["thinking"] = _thinking_on(st, user)
            info["reply_length"] = _reply_target(st, user["id"])
            info["reply_length_bounds"] = list(_reply_bounds(store))
            info["avatar_shape"] = _avatar_shape(store, user["id"])
            info["bg_shade"] = _shade_pref(store, user["id"])
            info["bubble_opacity"] = _bubble_pref(store, user["id"])
            info["quench"] = store.get_pref(user["id"], "quench") == "1"
            info["clip"] = store.get_pref(user["id"], "clip") != "0"
            info["models"] = {"gemini": "auto", "extra": [m for m in _extra_models(st) if _model_allowed(st, user, m)]}
            info["model"] = store.get_pref(user["id"], "model") or ""   # the saved choice, so the picker reloads it
            info["reasoning"] = _reasoning_view(st, user, info["model"])
            info["personas"] = _persona_list(st, user)
            if _has_account_page(user):
                info["profile"] = _account_profile_meta(st, user["id"])
        resp = JSONResponse(info)
        token = request.cookies.get(COOKIE)
        if store.session_remembered(token):
            _set_session_cookie(resp, token, True)   # refreshes the persistent cookie as the session slides
        return resp

    return router
