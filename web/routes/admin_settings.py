# Settings for a chat or a character, and the admin settings, tiers, providers and model lists.
import json
import llm_backends
import re
from charname import display_for
from fastapi import APIRouter, HTTPException, Request
from rp_core import decision_call
from starlette.concurrency import run_in_threadpool
from web import decision, decision_tests, providers, voice
from web.store import DEFAULT_SETTINGS, TIERS, budget_days

from web.app import (
    PROVIDER_ALL,
    SWITCHES,
    _avatar_shape,
    _bubble_pref,
    _chat_settings_payload,
    _csrf,
    _extra_models,
    _is_safe_webhook_url,
    _pref_int,
    _read_body,
    _reasoning_levels,
    _reasoning_view,
    _reply_bounds,
    _reply_target,
    _resolve_profile,
    _shade_pref,
    _thinking_on,
    _tier_config,
    _tier_of,
    build_client,
    log,
    require,
    scan_characters,
)


def build(ctx):
    router = APIRouter()
    client, data_dir, st, store = ctx.client, ctx.data_dir, ctx.st, ctx.store

    @router.post("/api/settings")
    async def set_settings(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        if "window" in body:
            raw = body["window"]
            if raw in (None, ""):
                value = ""
            else:
                try:
                    n = int(raw)
                except (TypeError, ValueError):
                    raise HTTPException(400, "The window must be a whole number of messages.")
                if not 1 <= n <= 100:
                    raise HTTPException(400, "The window must be between 1 and 100 messages.")
                value = str(n)
            with st.slots_lock:
                if any(st.slots[k].lock.locked() for k in st.slots if k[0] == user["id"]):
                    raise HTTPException(409, "Wait for the current reply to finish before changing the window.")
            store.set_pref(user["id"], "window", value)
        if "thinking" in body:
            store.set_pref(user["id"], "thinking", "1" if body["thinking"] else "0")
        if "model" in body:
            choice = str(body["model"] or "")
            if choice and choice not in _extra_models(st):
                raise HTTPException(400, "That model is not set up on this server.")
            store.set_pref(user["id"], "model", choice)
            # A model change can narrow the levels (standard plus DeepSeek is low only), so keep the saved one valid.
            levels = _reasoning_levels(st, user, choice)
            if (store.get_pref(user["id"], "reasoning") or "low") not in levels:
                store.set_pref(user["id"], "reasoning", levels[0])
            with st.slots_lock:
                for k in [k for k in st.slots if k[0] == user["id"]]:
                    st.slots.pop(k, None)
        if "reasoning" in body:
            level = str(body["reasoning"] or "low").lower()
            levels = _reasoning_levels(st, user, store.get_pref(user["id"], "model") or "")
            if level not in levels:
                raise HTTPException(400, "That reasoning level is not available on your tier for this model.")
            store.set_pref(user["id"], "reasoning", level)
        if "reply_length" in body:
            raw = body["reply_length"]
            if raw in (None, ""):
                value = ""
            else:
                try:
                    n = int(raw)
                except (TypeError, ValueError):
                    raise HTTPException(400, "The reply length must be a whole number of tokens.")
                lo, hi = _reply_bounds(store)
                if not lo <= n <= hi:
                    raise HTTPException(400, f"The reply length must be between {lo} and {hi} tokens.")
                value = str(n)
            with st.slots_lock:
                if any(st.slots[k].lock.locked() for k in st.slots if k[0] == user["id"]):
                    raise HTTPException(409, "Wait for the current reply to finish before changing the reply length.")
            store.set_pref(user["id"], "reply_length", value)
        if "avatar_shape" in body:
            if body["avatar_shape"] not in ("squircle", "circle"):
                raise HTTPException(400, "The icon shape must be squircle or circle.")
            store.set_pref(user["id"], "avatar_shape", body["avatar_shape"])
        if "bg_shade" in body:
            try:
                shade = int(body["bg_shade"])
            except (TypeError, ValueError):
                raise HTTPException(400, "The background brightness must be a whole number.")
            if not -100 <= shade <= 100:
                raise HTTPException(400, "The background brightness must be between -100 and 100.")
            store.set_pref(user["id"], "bg_shade", str(shade))
        if "bubble_opacity" in body:
            try:
                opacity = int(body["bubble_opacity"])
            except (TypeError, ValueError):
                raise HTTPException(400, "The bubble opacity must be a whole number.")
            if not 30 <= opacity <= 100:
                raise HTTPException(400, "The bubble opacity must be between 30 and 100.")
            store.set_pref(user["id"], "bubble_opacity", str(opacity))
        if "quench" in body:
            store.set_pref(user["id"], "quench", "1" if body["quench"] else "0")
        if "clip" in body:
            store.set_pref(user["id"], "clip", "1" if body["clip"] else "0")
        if "story_bible" in body:
            # The story bible: rebuilt on every dream when this is on, or by hand from the bible page.
            store.set_pref(user["id"], "story_bible", "1" if body["story_bible"] else "0")
        # cached engines hold the old settings; drop them so the next turn picks up the new ones
        with st.slots_lock:
            for k in [k for k in st.slots if k[0] == user["id"]]:
                st.slots.pop(k, None)
        saved_model = store.get_pref(user["id"], "model") or ""
        return {"thinking": _thinking_on(st, user), "model": saved_model,
                "reasoning": _reasoning_view(st, user, saved_model),
                "window": _pref_int(store.get_pref(user["id"], "window")),
                "reply_length": _reply_target(st, user["id"]),
                "avatar_shape": _avatar_shape(store, user["id"]),
                "bg_shade": _shade_pref(store, user["id"]), "bubble_opacity": _bubble_pref(store, user["id"]),
                "quench": store.get_pref(user["id"], "quench") == "1",
                "clip": store.get_pref(user["id"], "clip") != "0",
                "story_bible": store.get_pref(user["id"], "story_bible") == "1"}

    @router.get("/api/character-settings")
    async def character_settings_get(request: Request, character: str):
        user = require(request)
        name, is_group = _resolve_profile(st, character, user)
        return _chat_settings_payload(st, user, name, is_group)

    @router.post("/api/character-settings")
    async def character_settings_set(request: Request):
        # This account's creativity (temperature) for one character or group. Null or blank resets it.
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        if "temperature" not in body:
            raise HTTPException(400, "Nothing to save.")
        raw = body["temperature"]
        if raw in (None, ""):
            value = ""
        else:
            try:
                t = float(raw)
            except (TypeError, ValueError):
                raise HTTPException(400, "Creativity must be a number.")
            if not 0.0 <= t <= 1.5:
                raise HTTPException(400, "Creativity must be between 0 and 1.5.")
            value = f"{t:.2f}"
        with st.slots_lock:
            mine = [k for k in st.slots if k[0] == user["id"] and k[1] == name]
            if any(st.slots[k].lock.locked() for k in mine):
                raise HTTPException(409, "Wait for the current reply to finish before changing creativity.")
            for k in mine:
                st.slots.pop(k, None)
        store.set_pref(user["id"], "temp:" + name, value)
        return _chat_settings_payload(st, user, name, is_group)

    @router.get("/api/admin/providers")
    def admin_providers_get(request: Request):
        require(request, admin=True)
        return providers.public_view(providers.load(data_dir))

    @router.post("/api/admin/providers")
    async def admin_providers_set(request: Request):
        _csrf(request)
        require(request, admin=True)
        body = _read_body(await request.json())
        cfg = providers.update(data_dir, body)
        st.client = build_client(client, data_dir)   # rebuilt from the new settings
        with st.slots_lock:
            st.slots.clear()                           # cached engines still hold the old client
        return providers.public_view(cfg)

    @router.post("/api/admin/voice/models")
    async def admin_voice_models(request: Request):
        _csrf(request)
        require(request, admin=True)
        body = _read_body(await request.json())
        cfg = providers.load(data_dir)["audio"]
        base_url = str(body.get("base_url") or cfg.get("base_url") or "").strip()
        style = "openai" if str(body.get("style") or cfg.get("style")).strip().lower() == "openai" else "llama"
        api_key = str(body.get("api_key") or "").strip() or str(cfg.get("api_key") or "")
        try:
            models = await run_in_threadpool(voice.list_models, base_url, style, api_key)
        except voice.VoiceError as err:
            raise HTTPException(502, str(err))
        return {"models": models}

    def _openrouter_client(body):
        # The OpenRouter client for an admin request: the key typed into the form, else the saved keys.
        cfg = providers.load(data_dir)
        key_text = str(body.get("api_key") or "").strip()
        if key_text:
            keys = [k.strip() for k in key_text.replace(",", "\n").splitlines() if k.strip()]
        else:
            keys = providers.openrouter_keys(cfg)
        return llm_backends.OpenAIStyleClient("OpenRouter", llm_backends.OPENROUTER_BASE_URL,
                                              keys if keys else "", "openrouter")

    async def _openrouter_list(request, fetch):
        # Admin only. fetch(client) returns the model IDs, and runs off the event loop.
        _csrf(request)
        require(request, admin=True)
        body = _read_body(await request.json())
        client = _openrouter_client(body)
        try:
            models = await run_in_threadpool(fetch, client)
        except Exception as err:
            raise HTTPException(502, str(err))
        return {"models": models}

    def _openrouter_raw(client):
        data = None
        if client.keys:
            try:
                with client.open("/models", method="GET", timeout=llm_backends.OPENROUTER_LIST_TIMEOUT) as r:
                    data = json.loads(r.read().decode("utf-8"))
            except Exception:
                data = None
        if data is None:
            try:
                with client.open("/models", method="GET", timeout=llm_backends.OPENROUTER_LIST_TIMEOUT, keyless=True) as r:
                    data = json.loads(r.read().decode("utf-8"))
            except Exception:
                return []
        return [m for m in (data.get("data") or []) if isinstance(m, dict) and m.get("id")]

    def _openrouter_image_ids(client):
        ids = set()
        for m in _openrouter_raw(client):
            out = (m.get("architecture") or {}).get("output_modalities")
            if isinstance(out, list) and "image" in out:
                ids.add(m["id"])
        return sorted(ids)

    @router.post("/api/admin/openrouter/models")
    async def admin_openrouter_models(request: Request):
        return await _openrouter_list(request, lambda client: client.model_names())

    @router.post("/api/admin/openrouter/image-models")
    async def admin_openrouter_image_models(request: Request):
        return await _openrouter_list(request, _openrouter_image_ids)

    @router.post("/api/admin/openrouter/vision-models")
    async def admin_openrouter_vision_models(request: Request):
        return await _openrouter_list(request, lambda client: client.model_names())

    @router.post("/api/admin/opencode/models")
    async def admin_opencode_models(request: Request):
        _csrf(request)
        require(request, admin=True)
        cfg = providers.load(data_dir)["opencode"]
        # Use only the saved executable path; never execute an arbitrary path from the request body.
        exe = str(cfg.get("exe") or "").strip() or "opencode"
        client = llm_backends.OpencodeClient(exe)
        try:
            result = await run_in_threadpool(client.probe_models)
        except Exception as err:
            raise HTTPException(502, str(err))
        return {"models": [{"id": mid, "available": ok} for mid, ok in sorted(result.items())]}

    @router.get("/api/admin/settings")
    def admin_settings_get(request: Request):
        require(request, admin=True)
        return store.all_settings()

    @router.post("/api/favourites")
    async def favourite_set(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name = str(body.get("name", ""))
        on = body.get("on")
        if not isinstance(on, bool):
            raise HTTPException(400, "on must be true or false.")
        solo, _ = scan_characters(st.char_root)
        if name not in {display_for(s) for s in solo}:
            raise HTTPException(404, "No such character.")
        st.store.set_favourite(user["id"], name, on)
        return {"name": name, "favourite": on}

    @router.get("/api/admin/tiers")
    def admin_tiers_get(request: Request):
        require(request, admin=True)
        usage = {t: {"users": 0, "tokens_today": 0, "tokens_week": 0, "tokens_month": 0} for t in TIERS}
        today_map = store.usage_tokens_by_user(budget_days("daily"))
        week_map = store.usage_tokens_by_user(budget_days("weekly"))
        month_map = store.usage_tokens_by_user(budget_days("monthly"))
        for u in store.list_users():
            tier = _tier_of(u)
            if tier is None:   # admins with no tier have no cap and are not counted
                continue
            row = usage[tier]
            uid = u["id"]
            row["users"] += 1
            row["tokens_today"] += today_map.get(uid, 0)
            row["tokens_week"] += week_map.get(uid, 0)
            row["tokens_month"] += month_map.get(uid, 0)
        return {"tiers": _tier_config(st), "providers": PROVIDER_ALL, "models": _extra_models(st), "usage": usage}

    @router.post("/api/admin/tiers")
    async def admin_tiers_set(request: Request):
        _csrf(request)
        require(request, admin=True)
        body = _read_body(await request.json())
        new = _tier_config(st)
        for tier, cfg in (body.get("tiers") or {}).items():
            if tier not in TIERS or not isinstance(cfg, dict):
                raise HTTPException(400, f"Unknown tier: {tier}")
            if "monthly_tokens" in cfg:
                val = cfg["monthly_tokens"]
                if not isinstance(val, int) or isinstance(val, bool) or not 1 <= val <= 10**12:
                    raise HTTPException(400, f"{tier} monthly tokens must be a whole number from 1 to 1,000,000,000,000.")
                new[tier]["monthly_tokens"] = val
            if "daily_tokens" in cfg:
                val = cfg["daily_tokens"]
                if val is not None and (not isinstance(val, int) or isinstance(val, bool) or not 1 <= val <= 10**12):
                    raise HTTPException(400, f"{tier} daily tokens must be a whole number from 1 to 1,000,000,000,000, or empty.")
                new[tier]["daily_tokens"] = val
            elif "daily_pct" in cfg:
                val = cfg["daily_pct"]
                if not isinstance(val, int) or isinstance(val, bool) or not 1 <= val <= 100:
                    raise HTTPException(400, f"{tier} daily share must be a whole number from 1 to 100.")
                new[tier]["daily_pct"] = val
                new[tier]["daily_tokens"] = None
            if "weekly_tokens" in cfg:
                val = cfg["weekly_tokens"]
                if val is not None and (not isinstance(val, int) or isinstance(val, bool) or not 1 <= val <= 10**12):
                    raise HTTPException(400, f"{tier} weekly tokens must be a whole number from 1 to 1,000,000,000,000, or empty.")
                new[tier]["weekly_tokens"] = val
            elif "weekly_pct" in cfg:
                val = cfg["weekly_pct"]
                if not isinstance(val, int) or isinstance(val, bool) or not 1 <= val <= 100:
                    raise HTTPException(400, f"{tier} weekly share must be a whole number from 1 to 100.")
                new[tier]["weekly_pct"] = val
                new[tier]["weekly_tokens"] = None
            if "providers" in cfg:
                if not isinstance(cfg["providers"], list) or any(p not in PROVIDER_ALL for p in cfg["providers"]):
                    raise HTTPException(400, f"{tier} providers must come from {', '.join(PROVIDER_ALL)}.")
                new[tier]["providers"] = list(dict.fromkeys(cfg["providers"]))
            if "blocked_models" in cfg:
                if not isinstance(cfg["blocked_models"], list) or any(not isinstance(m, str) for m in cfg["blocked_models"]):
                    raise HTTPException(400, f"{tier} blocked models must be a list of model names.")
                new[tier]["blocked_models"] = list(dict.fromkeys(cfg["blocked_models"]))
        store.set_setting("tier_config", json.dumps(new))
        log(f"tier settings updated by {require(request, admin=True)['username']}")
        return {"tiers": new}

    @router.post("/api/admin/settings")
    async def admin_settings_set(request: Request):
        _csrf(request)
        require(request, admin=True)
        body = _read_body(await request.json())
        for key, val in body.items():
            if key not in DEFAULT_SETTINGS:
                raise HTTPException(400, f"Unknown setting: {key}")
            if key == "dream_every_days" and not (isinstance(val, int) and 1 <= val <= 30):
                raise HTTPException(400, "Dreams can run every 1 to 30 days.")
            if key == "decision_model":
                # Empty turns the decision model off (the keyword rules decide); otherwise a model id, kept to plain characters.
                if not isinstance(val, str) or len(val) > 100 or not re.fullmatch(r"[A-Za-z0-9._:/\-]*", val):
                    raise HTTPException(400, "The decision model must be a model name with no spaces, or empty.")
                continue
            if key == "writer_model":
                # Empty keeps the fixed Gemini list; an opencode model (for example opencode/beam-free) runs the writers on opencode.
                if not isinstance(val, str) or len(val) > 100 or not re.fullmatch(r"[A-Za-z0-9._:/\-]*", val):
                    raise HTTPException(400, "The writer model must be a model name with no spaces, or empty.")
                continue
            if key == "budget_webhook_url":
                # Empty turns the webhook off; anything else must be a public http/https address.
                if not isinstance(val, str) or len(val) > 500 or (val and not _is_safe_webhook_url(val)):
                    raise HTTPException(400, "The budget webhook must be a public http or https address, or empty.")
                continue
            if key in SWITCHES:
                if not isinstance(val, bool):
                    raise HTTPException(400, f"{key} must be on or off.")
                continue
            if not isinstance(val, int) or isinstance(val, bool) or val < 1:
                raise HTTPException(400, f"{key} must be a whole number of at least 1.")
        lo = int(body.get("reply_min_tokens", store.get_setting("reply_min_tokens")))
        hi = int(body.get("reply_max_tokens", store.get_setting("reply_max_tokens")))
        if not 10 <= lo <= hi <= 4000:
            raise HTTPException(400, "Reply length must be between 10 and 4000 tokens, and the shortest cannot be longer than the longest.")
        changed_decision = "decision_model" in body and body["decision_model"] != store.get_setting("decision_model")
        for key, val in body.items():
            store.set_setting(key, ("1" if val else "0") if key in SWITCHES else val)
        if changed_decision:
            decision.STATE.worked()   # a new model starts with a clean health record
            # The emotion instruction is in each open chat's system prompt, so the open chats are rebuilt on their next message.
            with st.slots_lock:
                st.slots.clear()
        return store.all_settings()

    @router.get("/api/admin/decision/status")
    def admin_decision_status(request: Request):
        # Whether the decision model is working, and when it was last found down.
        require(request, admin=True)
        return {"model": st.store.get_setting("decision_model") or "", **decision.STATE.status()}

    @router.post("/api/admin/decision/test")
    async def admin_decision_test(request: Request):
        # Runs the fixed decision cases against a model and reports the time taken and how often the answers were right.
        # The model is the one typed here, or else the one set in the admin settings. Nothing is saved.
        _csrf(request)
        require(request, admin=True)
        body = _read_body(await request.json())
        model = str(body.get("model") or st.store.get_setting("decision_model") or "").strip()
        if not model or not re.fullmatch(r"[A-Za-z0-9._:/\-]{1,100}", model):
            raise HTTPException(400, "Type a model name to test, or set the decision model first.")
        report = await run_in_threadpool(decision_tests.run, decision_call(st.client, model))
        report["model"] = model
        return report

    return router
