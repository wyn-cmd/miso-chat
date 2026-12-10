# Prepaid credits and credit requests.
from fastapi import APIRouter, HTTPException, Request

from web.app import (
    _csrf,
    _read_body,
    _tier_of,
    client_ip,
    require,
)


def build(ctx):
    router = APIRouter()
    store = ctx.store

    # ---- prepaid credits (MCC): balance, top-up requests, admin approval
    @router.get("/api/credits")
    def credits_view(request: Request):
        user = require(request)
        reqs = store.credit_requests_for_user(user["id"])
        return {"tier": _tier_of(user), "balance": store.credit_balance(user["id"]),
                "auto_accept": store.get_setting("credits_auto_accept") == "1",
                "requests": reqs}

    @router.post("/api/credits/request")
    async def credits_request(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        raw = body.get("tokens")
        tokens = int(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) and float(raw).is_integer() else None
        price = body.get("price")
        if tokens is None or tokens <= 0 or tokens > 10_000_000:
            raise HTTPException(400, "tokens must be a positive whole number.")
        if not isinstance(price, (int, float)) or isinstance(price, bool) or price < 0:
            raise HTTPException(400, "price must be a non-negative number.")
        rid = store.add_credit_request(user["id"], tokens, price)
        if store.get_setting("credits_auto_accept") == "1":
            store.decide_credit_request(rid, True, user["id"])
            store.audit("credit_auto_approved", user["username"], client_ip(request), f"{tokens} tokens")
            return {"ok": True, "auto": True, "balance": store.credit_balance(user["id"])}
        store.audit("credit_request", user["username"], client_ip(request), f"{tokens} tokens")
        return {"ok": True, "auto": False, "request_id": rid}

    @router.get("/api/admin/credit-requests")
    def admin_credit_requests(request: Request):
        require(request, admin=True)
        rows = store.list_credit_requests()
        users = {u["id"]: u["username"] for u in store.list_users()}
        return {"requests": [{"id": r["id"], "user_id": r["user_id"],
                              "username": users.get(r["user_id"], "?"),
                              "tokens": r["tokens"], "price_mcc": r["price_mcc"],
                              "status": r["status"], "created_at": r["created_at"]} for r in rows]}

    @router.post("/api/admin/credit-requests/{rid}")
    async def admin_decide_credit(rid: int, request: Request):
        _csrf(request)
        me_ = require(request, admin=True)
        body = _read_body(await request.json())
        approve = bool(body.get("approve"))
        ok = store.decide_credit_request(rid, approve, me_["id"])
        if not ok:
            raise HTTPException(404, "No such pending request.")
        store.audit("credit_decide", me_["username"], client_ip(request), f"req {rid} {'approved' if approve else 'rejected'}")
        return {"ok": True}

    return router
