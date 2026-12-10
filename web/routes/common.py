# Helpers that more than one route module needs. They are put on the shared context for the others.
import asyncio
import os
from fastapi import APIRouter, HTTPException
from web import editor, providers, worlds

from web.app import LOGIN_CHECKS, _worlds_path, can_edit_card


def build(ctx):
    router = APIRouter()
    st = ctx.st

    # ---- session
    login_slots = asyncio.Semaphore(LOGIN_CHECKS)

    # ---- speech: reading replies through a local speech server, with per-account voice profiles.
    def _voice_cfg():
        return providers.load(st.data_dir)["audio"]

    # ---- worlds: an account's own settings for stories. Private to the account.
    def _world_store(st_, user):
        return worlds.load(_worlds_path(st_, user["id"]))

    def _world_ids(store):
        return {w["id"] for w in store["items"]}

    def _character_dir(name):
        try:
            folder = editor.folder_of(st.char_root, name)
        except editor.EditorError as err:
            raise HTTPException(400, str(err))
        if not os.path.isdir(folder):
            raise HTTPException(404, "Unknown character.")
        return folder

    def _require_editor(user, name):
        # Creators change their own characters; a character made as 'admin' is changed by any admin.
        if not can_edit_card(user, _character_dir(name)):
            raise HTTPException(403, "Only the character's creator can change it. Characters made as admin can be changed by any admin.")

    ctx._character_dir = _character_dir
    ctx._require_editor = _require_editor
    ctx._voice_cfg = _voice_cfg
    ctx._world_ids = _world_ids
    ctx._world_store = _world_store
    ctx.login_slots = login_slots

    return router
