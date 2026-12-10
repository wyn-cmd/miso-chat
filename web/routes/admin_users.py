# Admin account management.
import time
from fastapi import APIRouter, HTTPException, Request
from web import passwords
from web.store import TIERS, budget_days

from web.app import (
    MAX_NEW_PASSWORD,
    MIN_PASSWORD,
    USERNAME_RE,
    _budget_limits,
    _csrf,
    _effective_cap,
    _lock_view,
    _password_too_long,
    _read_body,
    _tier_limit,
    _tier_of,
    _twofa_state,
    client_ip,
    log,
    require,
)


def build(ctx):
    router = APIRouter()
    st, store = ctx.st, ctx.store

    # ---- admin
    @router.get("/api/admin/users")
    def admin_users(request: Request):
        me = require(request, admin=True)
        today = store.usage_today_all()
        throttle = store.login_throttle_all()
        blocked = store.blocked_ips_all()
        now = time.time()
        out = []
        for u in store.list_users():
            used = today.get(u["id"], {"requests": 0, "tokens": 0})
            out.append({"id": u["id"], "username": u["username"], "is_admin": bool(u["is_admin"]),
                        "twofa": _twofa_state(u), "twofa_required": bool(u["totp_required"]),
                        "disabled": bool(u["disabled"]), "must_change": bool(u["must_change"]),
                        "daily_cap": u["daily_cap"], "effective_cap": _effective_cap(st, u),
                        "requests_today": used["requests"], "tokens_today": used["tokens"],
                        "created_at": u["created_at"], "blocked_ips": blocked.get(u["username"].lower(), []),
                        **_lock_view(throttle.get(u["username"].lower()), now),
                        "token_budgets": {"daily": u.get("token_daily"), "weekly": u.get("token_weekly"),
                                          "monthly": u.get("token_monthly")},
                        "budget_limits": _budget_limits(st, u),
                        "tier": _tier_of(u), "tier_monthly_limit": _tier_limit(st, _tier_of(u)),
                        "tokens_week": store.usage_tokens(u["id"], budget_days("weekly")),
                        "tokens_month": store.usage_tokens(u["id"], budget_days("monthly"))})
        # me_id lets the admin page offer two-factor set-up on the signed-in account's own row.
        return {"users": out, "global_requests_today": store.global_requests_today(), "me_id": me["id"]}

    @router.post("/api/admin/users")
    async def admin_create(request: Request):
        _csrf(request)
        me_ = require(request, admin=True)
        body = _read_body(await request.json())
        username = str(body.get("username", "")).strip()
        password = str(body.get("password", ""))
        if not USERNAME_RE.match(username):
            raise HTTPException(400, "Usernames are 2-32 letters, digits, _ or -.")
        if len(password) < MIN_PASSWORD:
            raise HTTPException(400, f"Initial password must be at least {MIN_PASSWORD} characters.")
        if _password_too_long(password):
            raise HTTPException(400, f"Initial password must be at most {MAX_NEW_PASSWORD} characters.")
        weak = passwords.refusal(password, username)
        if weak:
            raise HTTPException(400, weak)
        cap = body.get("daily_cap")
        if cap is not None and (not isinstance(cap, int) or cap < 0):
            raise HTTPException(400, "daily_cap must be a whole number or null.")
        is_admin = bool(body.get("is_admin"))
        tier = body.get("tier") or (None if is_admin else "lite")
        if tier is not None and tier not in TIERS:
            raise HTTPException(400, "tier must be free, lite, standard or pro.")
        try:
            uid = store.create_user(username, password, is_admin=is_admin,
                                    must_change=True, daily_cap=cap, tier=tier)
        except ValueError as err:
            raise HTTPException(400, str(err))
        log(f"user {username} created by {me_['username']}")
        store.audit("admin_create_user", me_["username"], client_ip(request), username)
        return {"id": uid, "username": username}

    @router.post("/api/admin/users/{uid}")
    async def admin_update(uid: int, request: Request):
        _csrf(request)
        me_ = require(request, admin=True)
        target = store.get_user(uid)
        if target is None:
            raise HTTPException(404, "No such user.")
        body = _read_body(await request.json())
        is_self = target["id"] == me_["id"]
        losing_admin = bool(target["is_admin"]) and (body.get("is_admin") is False or body.get("disabled") is True)
        if is_self and losing_admin:
            raise HTTPException(400, "You can't demote or disable your own admin account.")
        if losing_admin and store.count_enabled_admins() <= 1:
            raise HTTPException(400, "That would leave no enabled admin.")

        fields = {}
        if "is_admin" in body:
            fields["is_admin"] = int(bool(body["is_admin"]))
        if "disabled" in body:
            fields["disabled"] = int(bool(body["disabled"]))
        if "daily_cap" in body:
            cap = body["daily_cap"]
            if cap is not None and (not isinstance(cap, int) or cap < 0):
                raise HTTPException(400, "daily_cap must be a whole number or null.")
            fields["daily_cap"] = cap
        for key in ("token_daily", "token_weekly", "token_monthly"):
            if key in body:
                val = body[key]
                if val is not None and (not isinstance(val, int) or isinstance(val, bool) or val < 0):
                    raise HTTPException(400, f"{key} must be a whole number of tokens, or null for no budget.")
                fields[key] = val
        if body.get("reset_password"):
            new = str(body["reset_password"])
            if len(new) < MIN_PASSWORD:
                raise HTTPException(400, f"Password must be at least {MIN_PASSWORD} characters.")
            if _password_too_long(new):
                raise HTTPException(400, f"Password must be at most {MAX_NEW_PASSWORD} characters.")
            weak = passwords.refusal(new, target["username"])
            if weak:
                raise HTTPException(400, weak)
            store.set_password(uid, new, must_change=True)
            store.end_all_sessions(uid)
            store.audit("admin_reset_password", me_["username"], client_ip(request), target["username"])
        if body.get("unlock_sign_in"):
            store.unlock_account(target["username"])
            log(f"sign-in lock cleared for {target['username']} by {me_['username']}")
            store.audit("admin_unlock", me_["username"], client_ip(request), target["username"])
        if "require_2fa" in body:
            # Requiring it turns the account's two-factor sign-in on; it's set up at the next password sign-in.
            # Requiring it on an account that isn't set up yet ends its sessions: it must finish the set-up page first.
            if body["require_2fa"] and _twofa_state(target) != "on":
                store.end_all_sessions(uid)
            store.set_totp_required(uid, bool(body["require_2fa"]))
        if body.get("reset_2fa"):
            # Lost phone: the account sets up a new code at its next sign-in, and every session ends.
            store.set_totp(uid, None, bool(store.get_user(uid)["totp_required"]), False, -1)
            store.end_all_sessions(uid)
            log(f"two-factor sign-in reset for {target['username']} by {me_['username']}")
        if "tier" in body:
            if body["tier"] is not None and body["tier"] not in TIERS:
                raise HTTPException(400, "tier must be free, lite, standard or pro, or null.")
            fields["tier"] = body["tier"]
        if fields:
            store.update_user(uid, **fields)
        if body.get("disabled") is True:
            store.end_all_sessions(uid)
        log(f"user {target['username']} updated by {me_['username']}: {sorted(body)}")
        return {"ok": True}

    return router
