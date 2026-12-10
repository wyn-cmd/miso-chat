# Voice settings and profiles, speech, transcription and previews.
from charname import folder_for
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from starlette.concurrency import run_in_threadpool
from web import editor, voice

from web.app import (
    _csrf,
    _label,
    _read_body,
    _resolve_profile,
    require,
)


def build(ctx):
    router = APIRouter()
    _voice_cfg, st = ctx._voice_cfg, ctx.st

    def _voice_folder_key(user, name):
        # The on-disk folder of a solo character and the folder id preferences are kept under. A group or novel
        # has no author voice, so only the id comes back.
        if not name:
            return None, ""
        try:
            folder, is_group = _resolve_profile(st, name, user)
        except HTTPException:
            return None, folder_for(str(name))
        if is_group:
            return None, folder
        try:
            return editor.folder_of(st.char_root, folder), folder
        except editor.EditorError:
            return None, folder

    def _voice_character_view(user, name):
        folder, _key = _voice_folder_key(user, name)
        data = voice.load_character(folder) if folder else {"voice": "", "lang": "", "sample": ""}
        return {"name": _label(st, user, folder_for(str(name))) if name else "",
                "voice": data["voice"], "lang": data["lang"], "sample": bool(data["sample"])}

    @router.get("/api/voice")
    def voice_settings(request: Request, character: str = ""):
        user = require(request)
        prefs = voice.load_user(st.data_dir, user["id"])
        cfg = _voice_cfg()
        _folder, key = _voice_folder_key(user, character)
        public = voice.public_prefs(st.data_dir, user["id"], prefs)
        return {"available": bool(cfg.get("enabled") and cfg.get("base_url")),
                "auto": public["auto"], "rate": public["rate"],
                "pitch": public["pitch"], "volume": public["volume"],
                "dialogue_only": public["dialogue_only"],
                "choice": prefs["charChoices"].get(key, prefs["choice"]),
                "default_choice": prefs["choice"],
                "profiles": public["profiles"], "character": _voice_character_view(user, character),
                "langs": [{"code": k, "name": v} for k, v in voice.LANGS.items()],
                "voices": list(voice.VOICES)}

    @router.post("/api/voice/prefs")
    async def voice_prefs_set(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        try:
            prefs = voice.update_user(st.data_dir, user["id"], body)
        except voice.VoiceError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "voice": voice.public_prefs(st.data_dir, user["id"], prefs)}

    @router.post("/api/voice/profiles")
    async def voice_profile_save(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        try:
            prof = voice.upsert_profile(st.data_dir, user["id"], body)
        except voice.VoiceError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "profile": voice.public_profile(st.data_dir, user["id"], prof)}

    @router.delete("/api/voice/profiles/{pid}")
    def voice_profile_remove(pid: str, request: Request):
        _csrf(request)
        user = require(request)
        try:
            voice.remove_profile(st.data_dir, user["id"], pid)
        except voice.VoiceError as err:
            raise HTTPException(404, str(err))
        return {"ok": True}

    @router.post("/api/voice/profiles/{pid}/sample")
    async def voice_profile_sample(pid: str, request: Request):
        _csrf(request)
        user = require(request)
        try:
            prof = await run_in_threadpool(voice.save_profile_sample, st.data_dir, user["id"], pid,
                                           await request.body())
        except voice.VoiceError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "profile": voice.public_profile(st.data_dir, user["id"], prof)}

    @router.get("/api/voice/profiles/{pid}/sample")
    def voice_profile_sample_file(pid: str, request: Request):
        user = require(request)
        path = voice.profile_sample_path(st.data_dir, user["id"], pid)
        if path is None:
            raise HTTPException(404, "No sample for that voice.")
        return FileResponse(path, media_type="audio/wav",
                            headers={"Cache-Control": "private, max-age=300"})

    @router.get("/api/character-voice/{name}/sample")
    def character_voice_sample(name: str, request: Request):
        user = require(request)
        folder, _key = _voice_folder_key(user, name)
        path = voice.character_sample_path(folder) if folder else None
        if path is None:
            raise HTTPException(404, "No sample for that character.")
        return FileResponse(path, media_type="audio/wav",
                            headers={"Cache-Control": "private, max-age=300"})

    def _voice_pick(user, character, speaker):
        # The voice a line should use, and the reference clip that goes with it. A group speaker is looked up
        # first, so each member can sound different; otherwise the open chat decides.
        prefs = voice.load_user(st.data_dir, user["id"])
        folder, key = _voice_folder_key(user, speaker or character)
        if folder is None and speaker:
            folder, key = _voice_folder_key(user, character)
        resolved = voice.resolve(prefs, key, folder)
        if resolved["source"] == "profile":
            sample = voice.profile_sample_path(st.data_dir, user["id"], resolved["profile"])
        else:
            sample = voice.character_sample_path(folder) if folder else None
        return prefs, resolved, sample, folder

    @router.post("/api/voice/speak")
    async def voice_speak(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        cfg = _voice_cfg()
        if not (cfg.get("enabled") and cfg.get("base_url")):
            raise HTTPException(409, "Speech is turned off on this server.")
        prefs, resolved, sample, _folder = _voice_pick(user, str(body.get("character") or ""),
                                                       str(body.get("speaker") or ""))
        dialogue_only = bool(body["dialogue_only"]) if "dialogue_only" in body else prefs["dialogue_only"]
        strict = bool(body.get("strict_dialogue"))
        text = str(body.get("text") or "")
        if dialogue_only:
            # A voice call reads only the lines inside quotation marks. With strict on, narration alone is silent.
            text = voice.clean_text(text, dialogue_only=True, strict_dialogue=strict)
            if not text:
                return Response(status_code=204)
            dialogue_only = False
        try:
            data = await run_in_threadpool(voice.speak, st.data_dir, cfg, text,
                                           resolved["voice"], resolved["lang"], sample,
                                           prefs["rate"], prefs["pitch"], dialogue_only, strict)
        except voice.VoiceError as err:
            raise HTTPException(502, str(err))
        return Response(content=data, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @router.post("/api/voice/transcribe")
    async def voice_transcribe(request: Request, character: str = ""):
        _csrf(request)
        user = require(request)
        cfg = _voice_cfg()
        if not (cfg.get("enabled") and cfg.get("base_url")):
            raise HTTPException(409, "Speech is turned off on this server.")
        try:
            declared = int(request.headers.get("content-length") or 0)
        except ValueError:
            declared = 0
        if declared > voice.STT_MAX:
            raise HTTPException(413, "That recording is too large.")
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > voice.STT_MAX:
                raise HTTPException(413, "That recording is too large.")
        data = bytes(body)
        if not data:
            raise HTTPException(400, "There is no audio to transcribe.")
        _prefs, resolved, _sample, _folder = _voice_pick(user, character, "")
        try:
            text = await run_in_threadpool(voice.transcribe, cfg, data, resolved["lang"] or "")
        except voice.VoiceError as err:
            raise HTTPException(502, str(err))
        return {"text": text}

    @router.post("/api/voice/preview")
    async def voice_preview(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        cfg = _voice_cfg()
        if not (cfg.get("enabled") and cfg.get("base_url")):
            raise HTTPException(409, "Speech is turned off on this server.")
        character = str(body.get("character") or "")
        pid = str(body.get("profile") or "")
        prefs = voice.load_user(st.data_dir, user["id"])
        sample = None
        voice_name = ""
        lang = ""
        if pid and pid in prefs["profiles"]:
            prof = prefs["profiles"][pid]
            voice_name, lang = prof["voice"], prof["lang"]
            sample = voice.profile_sample_path(st.data_dir, user["id"], pid)
        else:
            _prefs, resolved, sample, _folder = _voice_pick(user, character, "")
            voice_name, lang = resolved["voice"], resolved["lang"]
        label = _label(st, user, folder_for(character)) if character else ""
        text = f"This is how {label} will sound." if label else "This is how this character will sound."
        try:
            data = await run_in_threadpool(voice.speak, st.data_dir, cfg, text, voice_name, lang, sample,
                                           prefs["rate"], prefs["pitch"], prefs["dialogue_only"])
        except voice.VoiceError as err:
            raise HTTPException(502, str(err))
        return Response(content=data, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    return router
