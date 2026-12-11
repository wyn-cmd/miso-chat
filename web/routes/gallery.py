# Image descriptions, scene pictures and the saved gallery.
import os
from charname import display_for
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool
from web import gallery, providers, vision

from web.app import (
    _chat_model_for,
    _check_caps,
    _csrf,
    _read_body,
    _read_body_limited,
    _resolve_profile,
    _slot,
    provider_of,
    require,
)


def build(ctx):
    router = APIRouter()
    st = ctx.st

    @router.post("/api/vision/describe")
    async def vision_describe(request: Request):
        # A standalone image description. It does not add a chat turn: the page shows the text and the
        # reader decides whether to use it. The model is the chat model when it can see, else the admin's
        # fallback vision model.
        _csrf(request)
        user = require(request)
        _check_caps(st, user)
        cfg = providers.load(st.data_dir)
        model = vision.choose_vision_model(_chat_model_for(st, user), cfg)
        if not model:
            raise HTTPException(400, "No vision model is connected on this server.")
        raw = await _read_body_limited(request, vision.MAX_IMAGE_BYTES, "Images can be up to 10 MB.")
        try:
            image, mime = await run_in_threadpool(vision.prepare_image, raw, request.headers.get("content-type", ""))
        except vision.BackendError as err:
            raise HTTPException(400, str(err))
        try:
            description = await run_in_threadpool(vision.describe, model, image, mime, cfg)
        except vision.BackendError as err:
            raise HTTPException(502, str(err))
        st.store.add_usage(user["id"], requests=1, provider=provider_of(model), model=model)
        return {"description": description}

    def _gallery_dir(user):
        return os.path.join(st.data_dir, "users", str(user["id"]))

    @router.post("/api/image/scene")
    async def image_scene(request: Request):
        # Draw the scene from the last two messages and the character's setting, then save it to this
        # account's gallery. The image model is the dedicated one from the admin provider settings.
        _csrf(request)
        user = require(request)
        _check_caps(st, user)
        cfg = providers.load(st.data_dir)
        model = vision.image_model(cfg)
        if not model:
            raise HTTPException(400, "No image model is connected on this server.")
        body = _read_body(await request.json())
        name = str(body.get("character") or "").strip()
        if not name:
            raise HTTPException(400, "Open a character or group first.")
        name, is_group = _resolve_profile(st, name, user)
        try:
            slot = await run_in_threadpool(_slot, st, user, name, is_group)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(404, "That character or group is not available.")
        engine = slot.engine
        recent = [m for m in engine.full_history
                  if m.get("role") in ("user", "model") and str(m.get("text") or "").strip()][-2:]
        lines = []
        for m in recent:
            if m["role"] == "user":
                who = engine.user_display_name
            elif m.get("speaker"):
                who = display_for(m["speaker"])
            else:
                who = engine.character_name
            lines.append(f"{who}: {str(m['text'])[:700]}")
        context = "\n".join(lines)
        setting = (engine.character_prompt or engine.system_prompt or "")[:1200]
        prompt = vision.SCENE_PROMPT
        if setting:
            prompt += f"Setting: {setting}\n\n"
        prompt += context or f"A portrait of {engine.character_name}."
        try:
            raw, mime = await run_in_threadpool(vision.generate, model, prompt[:4000], cfg)
            image, mime = await run_in_threadpool(vision.prepare_image, raw, mime)
        except vision.BackendError as err:
            raise HTTPException(502, str(err))
        st.store.add_usage(user["id"], requests=1, provider=provider_of(model), model=model)
        # A written caption for the gallery card: describe the picture when a vision model is available,
        # otherwise keep the scene context as the description.
        vmodel = vision.choose_vision_model(_chat_model_for(st, user), cfg)
        description = ""
        if vmodel:
            try:
                description = await run_in_threadpool(vision.describe, vmodel, image, mime, cfg)
                st.store.add_usage(user["id"], requests=1, provider=provider_of(vmodel), model=vmodel)
            except vision.BackendError:
                description = ""
        if not description:
            description = context[:300] or f"A scene with {engine.character_name}."
        item = await run_in_threadpool(
            gallery.add, _gallery_dir(user), image, mime, engine.character_name, context, description
        )
        return {"item": item, "url": f"/api/gallery/{item['id']}/image"}

    @router.get("/api/gallery")
    def gallery_list(request: Request):
        user = require(request)
        items = gallery.list_items(_gallery_dir(user))
        return {"items": [{**item, "url": f"/api/gallery/{item['id']}/image"} for item in items],
                "max": gallery.MAX_ITEMS}

    @router.get("/api/gallery/{item_id}/image")
    def gallery_image(item_id: str, request: Request):
        user = require(request)
        try:
            path, mime = gallery.image_path(_gallery_dir(user), item_id)
        except KeyError:
            raise HTTPException(404, "No such picture.")
        return FileResponse(path, media_type=mime, headers={
            "Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline"})

    @router.post("/api/gallery/{item_id}/delete")
    async def gallery_delete(item_id: str, request: Request):
        _csrf(request)
        user = require(request)
        try:
            gallery.remove(_gallery_dir(user), item_id)
        except KeyError:
            raise HTTPException(404, "No such picture.")
        return {"ok": True}

    return router
