# History, context and the chat turn, with regenerate, swipe, edit, undo, delete and export.
import re
import time
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool
from web import debugexport

from web.app import (
    APP_VERSION,
    MAX_DELETE,
    MAX_MESSAGE,
    SSE_HEADERS,
    _check_caps,
    _csrf,
    _export_now,
    _history,
    _history_page,
    _label,
    _parse_command,
    _read_body,
    _resolve_profile,
    _run_command,
    _run_turn,
    _slot,
    _swipe_now,
    _undo_now,
    require,
)


def build(ctx):
    router = APIRouter()
    st = ctx.st

    @router.get("/api/history")
    def history(request: Request, character: str, limit: int = 0):
        user = require(request)
        name, is_group = _resolve_profile(st, character, user)
        slot = _slot(st, user, name, is_group)

        def read():
            return _history_page(_history(slot.engine), limit)

        # A refresh must not wait for a turn that is still streaming. Take the lock if it is free; if a turn holds
        # it, read the committed history directly. A normal turn only appends its two lines after the model returns,
        # and a regenerate deletes the old tail before the call, so the read is a stable view of what is saved.
        if slot.lock.acquire(timeout=0.75):
            try:
                return read()
            finally:
                slot.lock.release()
        return read()

    @router.get("/api/context")
    def context_info(request: Request, character: str):
        # Where the next prompt's rolling window starts, and an estimate of its size (see Engine.context_estimate).
        user = require(request)
        name, is_group = _resolve_profile(st, character, user)
        slot = _slot(st, user, name, is_group)
        # Waits only briefly for the lock. A reply's save or palace check can hold it for a while, and the terminal waits
        # for this estimate before it shows the prompt again. Without the lock the estimate is read as it is (it only
        # reads); if that fails too, the caller is told to try again and leaves the figure out.
        if slot.lock.acquire(timeout=0.75):
            try:
                info = slot.engine.context_estimate()
            finally:
                slot.lock.release()
        else:
            try:
                info = slot.engine.context_estimate()
            except Exception:
                raise HTTPException(409, "The chat is saving; the estimate will show after it finishes.")
        info["character"] = _label(st, user, name)
        return info

    @router.post("/api/chat")
    async def chat(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        message = str(body.get("message", "")).strip()
        if not message:
            raise HTTPException(400, "Say something first.")
        if len(message) > MAX_MESSAGE:
            raise HTTPException(400, f"Keep messages under {MAX_MESSAGE} characters.")
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        command = _parse_command(message)
        if command is not None:
            result = await run_in_threadpool(_run_command, st, user, name, is_group, *command)
            return JSONResponse({"command": result})
        _check_caps(st, user)
        slot = await run_in_threadpool(_slot, st, user, name, is_group)
        today = str(body.get("today", "") or "")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", today):
            today = ""
        return StreamingResponse(_run_turn(st, user, name, slot, message, call=bool(body.get("call")), today=today),
                                 media_type="text/event-stream", headers=SSE_HEADERS)

    @router.post("/api/autofill")
    async def autofill(request: Request):
        # Draft the user's next message. Not saved to the chat; the user edits it and sends it.
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        _check_caps(st, user)
        slot = await run_in_threadpool(_slot, st, user, name, is_group)

        def work():
            with slot.lock:
                return slot.engine.autofill()
        try:
            text = await run_in_threadpool(work)
        except RuntimeError as err:
            raise HTTPException(502, f"Auto-fill failed: {err}")
        return {"text": text}

    @router.post("/api/roll")
    async def roll(request: Request):
        # Add a random event to the chat as a narrator note; the next reply takes it into account.
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        _check_caps(st, user)
        slot = await run_in_threadpool(_slot, st, user, name, is_group)

        def work():
            with slot.lock:
                return slot.engine.restore(slot.engine.roll_event())
        try:
            text = await run_in_threadpool(work)
        except RuntimeError as err:
            raise HTTPException(502, f"Roll failed: {err}")
        return {"event": {"speaker": "Narrator", "text": text}}

    @router.post("/api/regenerate")
    async def regenerate(request: Request):
        # A new reply to the last message. The old reply stays as an alternative (see /api/swipe).
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        _check_caps(st, user)
        slot = await run_in_threadpool(_slot, st, user, name, is_group)
        return StreamingResponse(_run_turn(st, user, name, slot, "", regen=True),
                                 media_type="text/event-stream", headers=SSE_HEADERS)

    @router.post("/api/swipe")
    async def swipe(request: Request):
        # Show the previous (-1) or next (+1) saved reply to the last message.
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        direction = body.get("direction")
        if direction not in (-1, 1):
            raise HTTPException(400, "Direction must be -1 or 1.")
        return await run_in_threadpool(_swipe_now, st, user, name, is_group, direction)

    @router.post("/api/edit")
    async def edit_message(request: Request):
        # Change the wording of one saved message. No model call, so no request is counted.
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        try:
            index = int(body.get("index"))
        except (TypeError, ValueError):
            raise HTTPException(400, "Pick a message to edit.")
        text = str(body.get("text", "")).strip()
        if not text:
            raise HTTPException(400, "A message cannot be empty.")
        if len(text) > MAX_MESSAGE:
            raise HTTPException(400, f"Keep messages under {MAX_MESSAGE} characters.")
        slot = await run_in_threadpool(_slot, st, user, name, is_group)

        def apply():
            if not slot.lock.acquire(blocking=False):
                raise HTTPException(409, "Wait for the current reply to finish before editing.")
            try:
                if not slot.engine.edit_message(index, text):
                    raise HTTPException(400, "That message no longer exists.")
                return {"messages": _history(slot.engine)}
            finally:
                slot.lock.release()

        return await run_in_threadpool(apply)

    @router.get("/api/export")
    async def export_chat(request: Request, character: str, format: str = "md"):
        # The chat as a Markdown, plain-text, JSON, EPUB or PDF file, saved by the browser.
        user = require(request)
        if format not in ("md", "txt", "json", "epub", "pdf"):
            raise HTTPException(400, "Format must be md, txt, json, epub or pdf.")
        name, is_group = _resolve_profile(st, character, user)
        body = await run_in_threadpool(_export_now, st, user, name, is_group, format)
        stem = re.sub(r"[^A-Za-z0-9_-]+", "_", name).strip("_") or "chat"
        filename = f"{stem}-{time.strftime('%Y-%m-%d')}.{format}"
        media = {"md": "text/markdown; charset=utf-8", "txt": "text/plain; charset=utf-8",
                 "json": "application/json; charset=utf-8", "epub": "application/epub+zip",
                 "pdf": "application/pdf"}[format]
        return Response(body, media_type=media,
                        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})

    @router.get("/api/debug-export")
    async def debug_export(request: Request):
        # A zip of this account's chats, relationship values and settings, for finding out what went wrong.
        # It only reads: nothing is written to data/.
        user = require(request)
        body = await run_in_threadpool(debugexport.build, st.data_dir, st.char_root, st.store, user, APP_VERSION)
        filename = f"miso-debug-{time.strftime('%Y-%m-%d-%H%M')}.zip"
        return Response(body, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})

    @router.post("/api/undo")
    async def undo(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        return await run_in_threadpool(_undo_now, st, user, name, is_group)

    @router.post("/api/delete")
    async def delete_messages(request: Request):
        # Remove chosen messages from this account's saved chat: one position, or a selection. No model call, so no
        # request is counted. The chat belongs to this account alone, so no other account is affected.
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        raw = body.get("indexes")
        if raw is None and body.get("index") is not None:
            raw = [body["index"]]
        if not isinstance(raw, list) or not raw:
            raise HTTPException(400, "Pick at least one message to delete.")
        try:
            indexes = sorted({int(i) for i in raw})
        except (TypeError, ValueError):
            raise HTTPException(400, "Message positions must be whole numbers.")
        if len(indexes) > MAX_DELETE:
            raise HTTPException(400, f"Delete at most {MAX_DELETE} messages at a time.")
        slot = await run_in_threadpool(_slot, st, user, name, is_group)

        def apply():
            if not slot.lock.acquire(blocking=False):
                raise HTTPException(409, "Wait for the current reply to finish before deleting messages.")
            try:
                removed = slot.engine.delete_messages(indexes)
                if not removed:
                    raise HTTPException(400, "Those messages are no longer in this chat.")
                return {"messages": _history(slot.engine), "removed": removed}
            finally:
                slot.lock.release()

        return await run_in_threadpool(apply)

    return router
