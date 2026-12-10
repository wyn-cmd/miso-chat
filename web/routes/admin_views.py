# Admin-only views: character sandboxes and usage stats.
import os
import sandbox
from charname import display_for
from fastapi import APIRouter, HTTPException, Request
from web import pricing
from web.store import recent_days

from web.app import (
    PROVIDER_KEYS,
    _admin_sandbox_root,
    _character_stats,
    _resolve_profile,
    require,
)


def build(ctx):
    router = APIRouter()
    st = ctx.st

    @router.get("/api/admin/sandboxes/{name}")
    def admin_sandbox_accounts(name: str, request: Request):
        # Every account's sandbox for one character: files and bytes held. Admin only.
        require(request, admin=True)
        folder, is_group = _resolve_profile(st, name)
        if is_group:
            raise HTTPException(404, "Groups have no sandbox.")
        users = []
        for u in st.store.list_users():
            root = sandbox.root_for(os.path.join(st.data_dir, "users", str(u["id"]), folder))
            files, size = sandbox.usage(root)
            users.append({"id": u["id"], "username": u["username"], "files": files, "bytes": size})
        return {"character": display_for(folder),
                "enabled": sandbox.is_enabled(os.path.join(st.char_root, folder)), "users": users}

    @router.get("/api/admin/sandboxes/{name}/{uid}/list")
    def admin_sandbox_list(name: str, uid: int, request: Request, path: str = "/"):
        require(request, admin=True)
        root = _admin_sandbox_root(st, name, uid)
        if not os.path.isdir(root):
            return {"path": "/", "entries": [], "truncated": False}
        try:
            return sandbox.list_dir(root, path)
        except sandbox.SandboxError as err:
            raise HTTPException(400, str(err))

    @router.get("/api/admin/sandboxes/{name}/{uid}/file")
    def admin_sandbox_file(name: str, uid: int, request: Request, path: str = "/"):
        require(request, admin=True)
        root = _admin_sandbox_root(st, name, uid)
        if not os.path.isdir(root):
            raise HTTPException(404, "This account has no sandbox for this character yet.")
        try:
            return sandbox.read_file(root, path)
        except sandbox.SandboxError as err:
            raise HTTPException(400, str(err))

    @router.get("/api/admin/stats")
    def admin_stats(request: Request, days: int = 30, provider: str = "all"):
        # Usage over time (per day, optionally one provider's key), today's usage, and the character tables.
        require(request, admin=True)
        days = min(max(int(days), 1), 365)
        if provider != "all" and provider not in PROVIDER_KEYS:
            provider = "all"
        day_list = recent_days(days)
        by_day = {r["day"]: r for r in st.store.usage_series(day_list, provider)}
        series = []
        for d in day_list:
            r = by_day.get(d, {})
            series.append({"day": d, "requests": int(r.get("requests") or 0),
                           "tokens": int(r.get("tokens") or 0), "messages": int(r.get("messages") or 0),
                           "input_tokens": int(r.get("input_tokens") or 0),
                           "cached_tokens": int(r.get("cached_tokens") or 0),
                           "output_tokens": int(r.get("output_tokens") or 0),
                           "seconds": float(r.get("seconds") or 0.0)})
        totals = {p: {"requests": 0, "tokens": 0, "messages": 0, "input_tokens": 0, "cached_tokens": 0,
                      "output_tokens": 0, "seconds": 0.0} for p in PROVIDER_KEYS}
        for r in st.store.usage_by_provider(day_list):
            totals[r["provider"]] = {"requests": int(r["requests"] or 0), "tokens": int(r["tokens"] or 0),
                                     "messages": int(r["messages"] or 0),
                                     "input_tokens": int(r.get("input_tokens") or 0),
                                     "cached_tokens": int(r.get("cached_tokens") or 0),
                                     "output_tokens": int(r.get("output_tokens") or 0),
                                     "seconds": float(r.get("seconds") or 0.0)}
        # The cached/cache-miss/output split, and the DeepSeek cost estimate built from it. The split covers
        # every provider, because the tables list them all whether or not one is selected above.
        for r in st.store.usage_breakdown(day_list):
            entry = totals.get(r["provider"])
            if entry is not None:
                for key in ("input_tokens", "cached_tokens", "output_tokens", "seconds"):
                    entry[key] = int(r.get(key) or 0) if key != "seconds" else float(r.get(key) or 0.0)
        prices = pricing.load(st.store)
        deepseek = pricing.summary(st.store.usage_model_totals(day_list, "deepseek"), prices)
        today = day_list[-1]
        characters, groups = _character_stats(st)
        return {
            "days": days, "provider": provider, "providers": PROVIDER_KEYS,
            "series": series, "totals": totals,
            "today": {"day": today, "global_requests": int(st.store.global_requests_today()),
                      "global_cap": int(st.store.get_setting("global_daily_cap")),
                      "users": st.store.usage_users_on(today, provider)},
            "deepseek": deepseek,
            "characters": characters, "groups": groups,
            "note": "Per-provider counts start when this update went live. Earlier usage is counted as Gemini, "
                    "with no message counts. The token split (cached input, uncached input, output) starts with "
                    "this update too, so earlier days show 0 there. The peak and off-peak split for DeepSeek "
                    "starts with this update as well: each call is priced by the hour its answer finished, and "
                    "earlier DeepSeek days are priced at the off-peak rate.",
        }

    return router
