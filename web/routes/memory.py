# The memory bank, the story bible and document imports.
import os
from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from web import docextract, memory_bank, ocr, palace

from web.app import (
    MEMORY_LIMIT,
    _bible_view,
    _check_caps,
    _csrf,
    _drop_slot,
    _memory_files,
    _read_body,
    _read_or_empty,
    _read_summary,
    _resolve_profile,
    _slot,
    _summary_path,
    _write_summary,
    _write_text,
    require,
)


def build(ctx):
    router = APIRouter()
    st = ctx.st

    @router.get("/api/memory")
    def memory_get(request: Request, character: str):
        # The memory bank and pinned facts for this account's copy of a character.
        user = require(request)
        name, _ = _resolve_profile(st, character, user)
        mem_path, pin_path = _memory_files(st, user, name)
        return {"memory": _read_or_empty(mem_path), "pinned": _read_or_empty(pin_path), "limit": MEMORY_LIMIT,
                "summary": _read_summary(_summary_path(st, user, name))}

    @router.post("/api/memory")
    async def memory_set(request: Request):
        # Save edits to the memory bank and pinned facts. The next reply loads them.
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, _ = _resolve_profile(st, str(body.get("character", "")), user)
        memory = str(body.get("memory", ""))
        pinned = str(body.get("pinned", ""))
        summary_given = "summary" in body
        summary = str(body.get("summary") or "")
        if len(memory) > MEMORY_LIMIT or len(pinned) > MEMORY_LIMIT or len(summary) > MEMORY_LIMIT:
            raise HTTPException(400, f"Keep each part under {MEMORY_LIMIT} characters.")
        mem_path, pin_path = _memory_files(st, user, name)
        sum_path = _summary_path(st, user, name)

        def save_now():
            with st.slots_lock:
                mine = [k for k in st.slots if k[0] == user["id"] and k[1] == name]
                if any(st.slots[k].lock.locked() for k in mine):
                    raise HTTPException(409, "Wait for the current reply to finish before editing memory.")
                _write_text(mem_path, memory)
                _write_text(pin_path, pinned)
                if summary_given:
                    _write_summary(sum_path, summary)
                for k in mine:
                    st.slots.pop(k, None)
        await run_in_threadpool(save_now)
        return {"memory": memory, "pinned": pinned, "summary": _read_summary(sum_path)}

    @router.get("/api/story-bible")
    def story_bible_get(request: Request, character: str):
        # This chat's story bible: the last generation, or None before the first one.
        user = require(request)
        name, _ = _resolve_profile(st, character, user)
        return _bible_view(st, user, name)

    @router.post("/api/story-bible/regenerate")
    async def story_bible_regen(request: Request):
        # Rebuild the story bible now, from every memory source plus the first and last 30 messages.
        # The generation is counted like the reader's own requests. Nothing else changes.
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        _check_caps(st, user)

        def work():
            slot = _slot(st, user, name, is_group)
            if not slot.lock.acquire(timeout=10):
                raise HTTPException(409, "Wait for the current reply to finish before rebuilding the bible.")
            try:
                slot.engine.write_story_bible(count_requests=True)
            finally:
                slot.lock.release()
            return _bible_view(st, user, name)
        return await run_in_threadpool(work)

    @router.post("/api/memory/import-doc")
    async def memory_import_doc(request: Request, character: str):
        # Upload a backstory, novel or setting document; nothing is saved here. The text is mined once
        # into candidate Mind Palace entries and character facts, shown on the page for review.
        from urllib.parse import unquote
        _csrf(request)
        user = require(request)
        name, is_group = _resolve_profile(st, character, user)
        if int(request.headers.get("content-length") or 0) > ocr.MAX_BYTES + 4096:
            raise HTTPException(413, "Files can be up to 10 MB.")
        _check_caps(st, user)
        data = await request.body()
        filename = unquote(request.headers.get("x-filename", ""))
        try:
            text, notes = await run_in_threadpool(ocr.extract, filename, data)
        except ocr.OCRError as err:
            raise HTTPException(400, str(err))

        def work():
            slot = _slot(st, user, name, is_group)
            return slot.engine.import_doc(text)
        try:
            mined = await run_in_threadpool(work)
        except RuntimeError as err:
            raise HTTPException(502, f"Mining failed: {err}")
        mined["notes"] = notes
        return mined

    @router.post("/api/memory/import-doc/apply")
    async def memory_import_doc_apply(request: Request):
        # Save the reviewed candidates: approved facts become memory bank lines, approved entries join the
        # Mind Palace as the reader's own entries (never scored, never dream-dropped). Capped counts.
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        entries = body.get("entries") if isinstance(body.get("entries"), list) else []
        facts = body.get("facts") if isinstance(body.get("facts"), list) else []
        if len(entries) > min(20, docextract.PALACE_CANDIDATES):
            raise HTTPException(400, "At most 12 entries can be saved at once.")
        if len(facts) > min(60, docextract.FACT_CANDIDATES):
            raise HTTPException(400, "At most 40 facts can be saved at once.")

        def work():
            # A reply streaming on this chat keeps its own engine; it must not save over the merge below.
            with st.slots_lock:
                mine = [k for k in st.slots if k[0] == user["id"] and k[1] == name]
                if any(st.slots[k].lock.locked() for k in mine):
                    raise HTTPException(409, "Wait for the current reply to finish before saving.")
            pdir = os.path.join(st.data_dir, "users", str(user["id"]), name)
            palace.copy_starting(os.path.join(st.char_root, name), pdir)
            existing, cfg = palace.load_all(pdir)
            if len(existing) + len(entries) > palace.MAX_ENTRIES:
                raise HTTPException(400, "The Mind Palace is full: remove an entry or two first.")
            for raw in entries:
                if not isinstance(raw, dict):
                    raise HTTPException(400, "Each entry needs a title, keys and content.")
                raw["id"] = palace.new_id()
                raw["auto"] = False
            if entries:
                try:
                    palace.save(pdir, (existing or []) + entries,
                                {"recursive": cfg["recursive"], "budget": cfg["budget"], "auto": cfg["auto"],
                                 "episodes": cfg["episodes"]})
                except palace.PalaceError as err:
                    raise HTTPException(400, str(err))
            mem_path, _pin_path = _memory_files(st, user, name)
            current = _read_or_empty(mem_path)
            added = 0
            if facts:
                lines = []
                for fact in facts:
                    section = str((fact or {}).get("section") or "Key Facts").strip()
                    text_fact = " ".join(str((fact or {}).get("text") or "").split()).lstrip("-*+ ")
                    if text_fact:
                        lines.append(f"ADD: [{section}] {text_fact}")
                merged, counts = memory_bank.apply(current, "\n".join(lines))
                _write_text(mem_path, merged)
                added = counts["added"]
            _drop_slot(st, user, name)
            return {"palace_added": len(entries), "facts_added": added,
                    "entries": palace.load_all(pdir)[0]}
        return await run_in_threadpool(work)

    return router
