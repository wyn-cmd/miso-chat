# Characters: cards, icons, backgrounds, music, expressions, voice and agentic mode.
import hashlib
import llm_backends
import os
import re
from charname import folder_for
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from starlette.concurrency import run_in_threadpool
from web import cardimport, draft, editor, expressions, music, novels, ocr, private_groups, profiles, relationship, transfer, voice

from web.app import (
    APP_VERSION,
    _check_caps,
    _count_system_call,
    _csrf,
    _known_tags,
    _label,
    _media_for,
    _private_group_root,
    _read_body,
    _read_body_limited,
    _system_sink,
    _writer_models,
    require,
    scan_characters,
)


def build(ctx):
    router = APIRouter()
    _require_editor, _voice_cfg, st = ctx._require_editor, ctx._voice_cfg, ctx.st

    # ---- character editor (admin only; friends see icons and colours, never the card)
    @router.get("/api/admin/tags")
    def tag_list(request: Request):
        # Every tag in use and how many characters carry it. Feeds the editor's suggestions.
        require(request)
        solo, _ = scan_characters(st.char_root)
        return {"tags": profiles.tag_counts(st.char_root, solo)}

    @router.get("/api/admin/characters/example")
    def editor_example(request: Request):
        require(request)
        return {"card": editor.example_card(), "examples": editor.example_messages()}

    @router.post("/api/admin/characters/draft")
    async def editor_draft(request: Request):
        # Drafts a headline, summary and tags from a card. Nothing is saved until the form is saved.
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        card = body.get("card", "")
        if not isinstance(card, str) or not card.strip():
            raise HTTPException(400, "Write the character card first.")
        _check_caps(st, user)

        def work():
            return profiles.generate(llm_backends.with_usage(st.client, _system_sink(st)), card,
                                     on_call=lambda model: _count_system_call(st, model),
                                     gate=st.profile_gate, wait_timeout=30, priority=True,
                                     known_tags=_known_tags(st), models=_writer_models(st))
        try:
            prof = await run_in_threadpool(work)
        except profiles.ProfileBusy as err:
            raise HTTPException(429, f"Auto-fill is busy, try again in a minute ({err}).")
        except profiles.ProfileError as err:
            raise HTTPException(502, f"Auto-fill failed: {err}")
        return {"headline": prof["headline"], "info": prof["info"], "tags": prof["tags"]}

    @router.get("/api/admin/characters/{name}")
    def editor_read(name: str, request: Request):
        _require_editor(require(request), name)
        try:
            out = editor.read_card(st.char_root, name)
        except editor.EditorError as err:
            raise HTTPException(404, str(err))
        out["music"] = music.character_tracks(st.char_root, name)
        out["agentic"] = expressions.view(_character_folder(name))
        return out

    @router.post("/api/admin/characters")
    async def editor_create(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        def _create():
            out = editor.write_card(st.char_root, str(body.get("name", "")), body.get("card", ""),
                                    body.get("context", ""), body.get("colour", ""), creating=True,
                                    sandbox_on=(bool(body["sandbox"]) if ("sandbox" in body and user["is_admin"]) else None),
                                    profile=body.get("profile"), example_messages=body.get("examples"),
                                    author_note=body.get("author_note"), relationship_settings=body.get("relationship"),
                                    birthday=body.get("birthday"))
            editor.record_creator(editor.folder_of(st.char_root, str(body.get("name", ""))), user["username"])
            return out
        try:
            return await run_in_threadpool(_create)
        except editor.EditorError as err:
            raise HTTPException(400, str(err))

    @router.put("/api/admin/characters/{name}")
    async def editor_update(name: str, request: Request):
        _csrf(request)
        user = require(request)
        _require_editor(user, name)
        body = _read_body(await request.json())
        old_name = name
        new_name = str(body.get("new_name") or "").strip()
        if new_name and new_name != name:
            try:
                await run_in_threadpool(editor.rename_character, st.char_root, name, new_name, st.data_dir)
            except editor.EditorError as err:
                raise HTTPException(400, str(err))
            name = new_name
        try:
            out = await run_in_threadpool(
                editor.write_card, st.char_root, name, body.get("card", ""),
                body.get("context", ""), body.get("colour", ""), creating=False,
                sandbox_on=(bool(body["sandbox"]) if ("sandbox" in body and user["is_admin"]) else None),
                profile=body.get("profile"), example_messages=body.get("examples"),
                author_note=body.get("author_note"), relationship_settings=body.get("relationship"),
                birthday=body.get("birthday"))
        except editor.EditorError as err:
            raise HTTPException(400, str(err))
        evict_folders = {folder_for(old_name), folder_for(name)}
        with st.slots_lock:
            for k in [k for k in st.slots if k[1] in evict_folders]:
                st.slots.pop(k, None)   # cached engines hold the old card or old name
        return out

    @router.put("/api/admin/characters/{name}/relationship")
    async def editor_relationship(name: str, request: Request):
        # Auto-save from the editor's sliders. Only relationship.json changes; the rest of the card is untouched.
        _csrf(request)
        user = require(request)
        _require_editor(user, name)
        body = _read_body(await request.json())
        try:
            values = relationship.checked(body)
        except ValueError as err:
            raise HTTPException(400, str(err))
        folder = editor.folder_of(st.char_root, name)
        relationship.save(folder, values)
        with st.slots_lock:
            for k in [k for k in st.slots if k[1] == folder_for(name)]:
                st.slots.pop(k, None)   # the cached engines hold the old multipliers
        return {"relationship": relationship.labels(folder), "settings": values}

    @router.post("/api/admin/characters/{name}/icon")
    async def editor_icon(name: str, request: Request):
        _csrf(request)
        _require_editor(require(request), name)
        data = await _read_body_limited(request, 25 * 1024 * 1024, "Icons can be up to 25 MB.")
        try:
            await run_in_threadpool(editor.save_icon, st.char_root, name, data)
        except editor.EditorError as err:
            raise HTTPException(400, str(err))
        return {"ok": True}

    @router.get("/api/icon/{name}")
    def character_icon(name: str, request: Request):
        user = require(request)
        # A private group's picture is kept in its owner's folder. It is not cached, so a new picture shows at once.
        private = private_groups.find_by_key(st.data_dir, user["id"], folder_for(name), folder_for)
        try:
            if private is not None:
                path = editor.icon_path(_private_group_root(st, user["id"]), private["id"])
                cache = "private, no-cache"
            else:
                path = editor.icon_path(st.char_root, name)
                cache = "private, max-age=300"
        except editor.EditorError:
            raise HTTPException(404, "No such character.")
        if path is None:
            raise HTTPException(404, "No icon.")
        media = _media_for(path)
        return FileResponse(path, media_type=media, headers={"Cache-Control": cache})

    @router.get("/api/icon/{name}/hash")
    def character_icon_hash(name: str, request: Request):
        require(request)
        try:
            path = editor.icon_path(st.char_root, name)
        except editor.EditorError:
            raise HTTPException(404, "No such character.")
        if path is None:
            raise HTTPException(404, "No icon.")
        digest = hashlib.sha256()
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(65536), b""):
                digest.update(block)
        return {"sha256": digest.hexdigest()}

    _client_hash_cache = {"key": None, "sha256": None}

    @router.get("/api/version")
    def server_version():
        # Public on purpose: the terminal client reads it before it logs in. client_sha256 is the hash of the
        # client file this server would hand out, so a client that downloads an update can check it arrived whole.
        client_file = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(ctx.app_file))), "client", "miso_remote.py")
        digest = None
        try:
            stat = os.stat(client_file)
            key = (stat.st_mtime_ns, stat.st_size)
            if _client_hash_cache["key"] == key:
                digest = _client_hash_cache["sha256"]
            else:
                with open(client_file, "rb") as f:
                    digest = hashlib.sha256(f.read()).hexdigest()
                _client_hash_cache["key"] = key
                _client_hash_cache["sha256"] = digest
        except OSError:
            digest = None
        return {"version": APP_VERSION, "client_sha256": digest}

    @router.get("/api/client/miso_remote.py")
    def terminal_client_download(request: Request):
        require(request)
        # The client ships in the repository's client folder, beside web/.
        root = os.path.dirname(os.path.dirname(os.path.abspath(ctx.app_file)))
        path = os.path.join(root, "client", "miso_remote.py")
        if not os.path.isfile(path):
            raise HTTPException(404, "The terminal client is not in this install.")
        return FileResponse(path, media_type="text/x-python", filename="miso_remote.py")

    @router.post("/api/admin/characters/import")
    async def editor_import(request: Request):
        _csrf(request)
        user = require(request)
        data = await _read_body_limited(request, 64 * 1024 * 1024, "Character archives can be up to 64 MB.")
        try:
            return await run_in_threadpool(transfer.import_zip, st.char_root, st.data_dir, user["id"],
                                           user["username"], data, admin=bool(user["is_admin"]))
        except editor.EditorError as err:
            raise HTTPException(400, str(err))

    @router.get("/api/admin/characters/{name}/export")
    async def editor_export(name: str, request: Request, history: str = "0"):
        # A zip of the character. history=1 adds this admin's chat history and memories for it.
        user = require(request)
        _require_editor(user, name)
        include = history in ("1", "true")
        try:
            body = await run_in_threadpool(transfer.export_zip, st.char_root, st.data_dir, user["id"], name, include)
        except editor.EditorError as err:
            raise HTTPException(404, str(err))
        stem = re.sub(r"[^A-Za-z0-9_-]+", "_", name).strip("_") or "character"
        suffix = "-with-history" if include else ""
        return Response(body, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{stem}{suffix}.zip"',
                                 "Cache-Control": "no-store"})

    @router.post("/api/admin/characters/{name}/backgrounds")
    async def editor_background_add(name: str, request: Request):
        _csrf(request)
        _require_editor(require(request), name)
        data = await _read_body_limited(request, 25 * 1024 * 1024, "Backgrounds can be up to 25 MB.")
        try:
            bid = await run_in_threadpool(editor.add_background, st.char_root, name, data)
        except editor.EditorError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "id": bid, "backgrounds": editor.background_ids(st.char_root, name)}

    @router.delete("/api/admin/characters/{name}/backgrounds/{bid}")
    def editor_background_remove(name: str, bid: str, request: Request):
        _csrf(request)
        _require_editor(require(request), name)
        try:
            editor.remove_background(st.char_root, name, bid)
        except editor.EditorError as err:
            raise HTTPException(404, str(err))
        return {"ok": True, "backgrounds": editor.background_ids(st.char_root, name)}

    # ---- theme music on a character: up to three tracks, played in its chat and on its card.
    def _character_folder(name):
        try:
            return editor.folder_of(st.char_root, name)
        except editor.EditorError as err:
            raise HTTPException(404, str(err))

    @router.post("/api/admin/characters/{name}/music")
    async def editor_music_add(name: str, request: Request, title: str = ""):
        _csrf(request)
        _require_editor(require(request), name)
        folder = _character_folder(name)
        data = await _read_body_limited(request, 30 * 1024 * 1024, "Music tracks can be up to 30 MB.")
        try:
            await run_in_threadpool(music.add, folder, data, title)
        except music.MusicError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "music": music.character_tracks(st.char_root, name)}

    @router.put("/api/admin/characters/{name}/music/order")
    async def editor_music_order(name: str, request: Request):
        _csrf(request)
        _require_editor(require(request), name)
        folder = _character_folder(name)
        body = _read_body(await request.json())
        try:
            music.reorder(folder, body.get("ids"))
        except music.MusicError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "music": music.character_tracks(st.char_root, name)}

    @router.delete("/api/admin/characters/{name}/music/{tid}")
    def editor_music_remove(name: str, tid: str, request: Request):
        _csrf(request)
        _require_editor(require(request), name)
        folder = _character_folder(name)
        try:
            music.remove(folder, tid)
        except music.MusicError as err:
            raise HTTPException(404, str(err))
        return {"ok": True, "music": music.character_tracks(st.char_root, name)}

    @router.get("/api/character-music/{name}/file/{fname}")
    def character_music_file(name: str, fname: str, request: Request):
        require(request)
        try:
            path = music.file_path(editor.folder_of(st.char_root, name), fname)
        except editor.EditorError:
            path = None
        if path is None:
            raise HTTPException(404, "No such track.")
        return FileResponse(path, media_type=music.SERVED[os.path.splitext(fname)[1]],
                            headers={"Cache-Control": "private, max-age=300"})

    # ---- agentic mode and the emotion pictures under it. The switches and the pictures live in the
    # character folder, so they travel with the character and a creator can change them from its editor.
    @router.get("/api/admin/characters/{name}/agentic")
    def editor_agentic_get(name: str, request: Request):
        _require_editor(require(request), name)
        return expressions.view(_character_folder(name))

    @router.put("/api/admin/characters/{name}/agentic")
    async def editor_agentic_set(name: str, request: Request):
        _csrf(request)
        _require_editor(require(request), name)
        body = _read_body(await request.json())
        folder = _character_folder(name)
        try:
            expressions.set_state(folder, bool(body.get("agentic")), bool(body.get("emotions")))
        except OSError:
            raise HTTPException(400, "Could not save agentic settings.")
        return expressions.view(folder)

    @router.post("/api/admin/characters/{name}/expression/{emotion}")
    async def editor_expression_set(name: str, emotion: str, request: Request):
        _csrf(request)
        _require_editor(require(request), name)
        folder = _character_folder(name)
        data = await _read_body_limited(request, 15 * 1024 * 1024, "Expression images can be up to 15 MB.")
        try:
            await run_in_threadpool(expressions.save_image, folder, emotion, data,
                                    editor.shrink_picture)
        except (expressions.ExpressionError, editor.EditorError) as err:
            raise HTTPException(400, str(err))
        return expressions.view(folder)

    @router.delete("/api/admin/characters/{name}/expression/{emotion}")
    def editor_expression_remove(name: str, emotion: str, request: Request):
        _csrf(request)
        _require_editor(require(request), name)
        folder = _character_folder(name)
        try:
            expressions.remove_image(folder, emotion)
        except expressions.ExpressionError as err:
            raise HTTPException(400, str(err))
        return expressions.view(folder)

    @router.get("/api/expression/{name}/{emotion}")
    def character_expression(name: str, emotion: str, request: Request):
        require(request)
        try:
            path = expressions.image_path(editor.folder_of(st.char_root, name), emotion)
        except editor.EditorError:
            path = None
        if path is None:
            raise HTTPException(404, "No such picture.")
        media = "image/gif" if path.endswith(".gif") else "image/webp"
        return FileResponse(path, media_type=media, headers={"Cache-Control": "private, max-age=300"})

    # ---- the voice an author gives a character: a default voice, a language and an optional reference clip.
    @router.get("/api/admin/characters/{name}/voice")
    def editor_voice_get(name: str, request: Request):
        _require_editor(require(request), name)
        data = voice.load_character(_character_folder(name))
        return {"voice": data["voice"], "lang": data["lang"], "sample": bool(data["sample"])}

    @router.put("/api/admin/characters/{name}/voice")
    async def editor_voice_set(name: str, request: Request):
        _csrf(request)
        _require_editor(require(request), name)
        body = _read_body(await request.json())
        try:
            data = voice.save_character(_character_folder(name), body)
        except voice.VoiceError as err:
            raise HTTPException(400, str(err))
        return {"voice": data["voice"], "lang": data["lang"], "sample": bool(data["sample"])}

    @router.post("/api/admin/characters/{name}/voice/sample")
    async def editor_voice_sample(name: str, request: Request):
        _csrf(request)
        _require_editor(require(request), name)
        data = await _read_body_limited(request, 20 * 1024 * 1024, "Voice samples can be up to 20 MB.")
        try:
            data = await run_in_threadpool(voice.save_character_sample, _character_folder(name), data)
        except voice.VoiceError as err:
            raise HTTPException(400, str(err))
        return {"voice": data["voice"], "lang": data["lang"], "sample": bool(data["sample"])}

    @router.delete("/api/admin/characters/{name}/voice/sample")
    def editor_voice_sample_remove(name: str, request: Request):
        _csrf(request)
        _require_editor(require(request), name)
        data = voice.remove_character_sample(_character_folder(name))
        return {"voice": data["voice"], "lang": data["lang"], "sample": bool(data["sample"])}

    @router.post("/api/admin/characters/{name}/voice/preview")
    async def editor_voice_preview(name: str, request: Request):
        _csrf(request)
        user = require(request)
        _require_editor(user, name)
        cfg = _voice_cfg()
        if not (cfg.get("enabled") and cfg.get("base_url")):
            raise HTTPException(409, "Speech is turned off on this server.")
        folder = _character_folder(name)
        data = voice.load_character(folder)
        label = _label(st, user, folder_for(name))
        text = f"This is how {label} will sound." if label else "This is how this character will sound."
        try:
            audio = await run_in_threadpool(voice.speak, st.data_dir, cfg, text, data["voice"],
                                            data["lang"], voice.character_sample_path(folder),
                                            1.0, 1.0, False)
        except voice.VoiceError as err:
            raise HTTPException(502, str(err))
        return Response(content=audio, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @router.get("/api/background/{name}")
    def character_background(name: str, request: Request, b: str = ""):
        user = require(request)
        private = private_groups.find_by_key(st.data_dir, user["id"], folder_for(name), folder_for)
        try:
            if novels.is_novel(name):
                if novels.get(st.data_dir, user["id"], name) is None:
                    raise HTTPException(404, "Unknown novel.")
                path = editor.background_path(_private_group_root(st, user["id"]), name, b or None)
            elif private is not None:
                path = editor.background_path(_private_group_root(st, user["id"]), private["id"], b or None)
            else:
                path = editor.background_path(st.char_root, name, b or None)
        except editor.EditorError:
            raise HTTPException(404, "No such character.")
        if path is None:
            raise HTTPException(404, "No background.")
        return FileResponse(path, media_type=_media_for(path), headers={"Cache-Control": "private, max-age=300"})

    # Reads a SillyTavern-style card (JSON, or PNG with the card in a text chunk). Nothing is saved here: the
    # result fills the new-character form, and the picture and lorebook are kept until Create.
    @router.post("/api/admin/character-import")
    async def character_import(request: Request):
        from urllib.parse import unquote
        _csrf(request)
        require(request)
        data = await _read_body_limited(request, ocr.MAX_BYTES + 4096, "Files can be up to 10 MB.")
        filename = unquote(request.headers.get("x-filename", ""))
        try:
            return await run_in_threadpool(cardimport.from_file, filename, data)
        except cardimport.CardError as err:
            raise HTTPException(400, str(err))

    @router.post("/api/admin/character-draft")
    async def character_draft(request: Request):
        # Reads one uploaded file and drafts the card from its text. Nothing is saved here.
        from urllib.parse import unquote
        _csrf(request)
        user = require(request)
        _check_caps(st, user)
        data = await _read_body_limited(request, ocr.MAX_BYTES + 4096, "Files can be up to 10 MB.")
        filename = unquote(request.headers.get("x-filename", ""))
        try:
            text, notes = await run_in_threadpool(ocr.extract, filename, data)
        except ocr.OCRError as err:
            raise HTTPException(400, str(err))

        def work():
            return draft.draft_character(llm_backends.with_usage(st.client, _system_sink(st)), text,
                                         on_call=lambda model: _count_system_call(st, model),
                                         gate=st.profile_gate, wait_timeout=30, priority=True,
                                         models=_writer_models(st))
        try:
            result = await run_in_threadpool(work)
        except profiles.ProfileBusy as err:
            raise HTTPException(429, str(err))
        except draft.DraftError as err:
            raise HTTPException(502, f"Draft failed: {err}")
        result["notes"] = notes
        return result

    return router
