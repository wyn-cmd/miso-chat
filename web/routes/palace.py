# The Mind Palace of a character and of a chat.
import os
from charname import display_for
from fastapi import APIRouter, HTTPException, Request
from web import editor, lorebook, palace, palace_audit, user_personas, worlds

from web.app import (
    _csrf,
    _read_body,
    _resolve_profile,
    _worlds_path,
    require,
    scan_characters,
)


def build(ctx):
    router = APIRouter()
    _character_dir, _require_editor, st = ctx._character_dir, ctx._require_editor, ctx.st

    @router.get("/api/admin/characters/{name}/palace")
    def palace_get(name: str, request: Request, user: str = ""):
        # No user: the character's starting palace, for its editors. With user=<id>: an admin reads one non-admin's palace.
        me_ = require(request)
        folder = _character_dir(name)
        if user:
            if not me_["is_admin"]:
                raise HTTPException(403, "Admins only.")
            try:
                target = st.store.get_user(int(user))
            except ValueError:
                target = None
            if target is None:
                raise HTTPException(404, "No such account.")
            if target["is_admin"]:
                raise HTTPException(400, "Admin palaces are not shown here.")
            entries, cfg = palace.load_all(_account_palace_dir(target["id"], os.path.basename(folder)))
        else:
            _require_editor(me_, name)
            entries, cfg = palace.load_all(folder)
        return {"entries": entries, "recursive": cfg["recursive"], "budget": cfg["budget"]}

    @router.post("/api/admin/characters/{name}/palace")
    async def palace_set(name: str, request: Request):
        _csrf(request)
        _require_editor(require(request), name)
        body = _read_body(await request.json())
        settings = {"recursive": body.get("recursive"), "budget": body.get("budget")}
        try:
            entries, cfg = palace.save(_character_dir(name), body.get("entries", []), settings)
        except palace.PalaceError as err:
            raise HTTPException(400, str(err))
        return {"entries": entries, "recursive": cfg["recursive"], "budget": cfg["budget"]}

    def _merge_lore(entries, incoming):
        # Append imported entries, skipping exact duplicates and stopping at the palace's entry limit.
        seen = {(str(e.get("title") or "").strip().lower(), str(e.get("content") or "").strip())
                for e in entries}
        out = list(entries)
        added = 0
        for entry in incoming:
            key = (entry["title"].lower(), entry["content"])
            if key in seen:
                continue
            if len(out) >= palace.MAX_ENTRIES:
                break
            out.append(entry)
            seen.add(key)
            added += 1
        return out, added

    @router.post("/api/admin/characters/{name}/palace/import")
    async def palace_import(name: str, request: Request):
        # A SillyTavern World Info or JanitorAI lorebook file, added to this character's starting palace.
        # The file is read as JSON here and nothing in it is ever executed.
        _csrf(request)
        _require_editor(require(request), name)
        try:
            incoming, skipped, notes = lorebook.parse_bytes(await request.body())
        except lorebook.LorebookError as err:
            raise HTTPException(400, str(err))
        folder = _character_dir(name)
        entries, cfg = palace.load_all(folder)
        merged, added = _merge_lore(entries, incoming)
        try:
            entries, cfg = palace.save(folder, merged, {"recursive": cfg["recursive"], "budget": cfg["budget"]})
        except palace.PalaceError as err:
            raise HTTPException(400, str(err))
        return {"entries": entries, "added": added, "skipped": skipped, "notes": notes,
                "recursive": cfg["recursive"], "budget": cfg["budget"]}

    def _account_palace_dir(uid, folder):
        return os.path.join(st.data_dir, "users", str(uid), folder)

    def _palace_folder(user, character):
        # The folder a character or group keeps its palace in. A private group resolves to its grp- ID.
        name, _is_group = _resolve_profile(st, character, user)
        return name

    @router.get("/api/character-palace")
    def my_palace_get(request: Request, character: str):
        # This account's own palace for one character or group. The first read copies the starting palace, if any.
        user = require(request)
        folder = _palace_folder(user, character)
        pdir = _account_palace_dir(user["id"], folder)
        palace.copy_starting(os.path.join(st.char_root, folder), pdir)
        entries, cfg = palace.load_all(pdir)
        return {"entries": entries, "recursive": cfg["recursive"], "budget": cfg["budget"], "auto": cfg["auto"],
                "episodes": cfg["episodes"]}

    @router.post("/api/character-palace")
    async def my_palace_set(request: Request, character: str):
        _csrf(request)
        user = require(request)
        folder = _palace_folder(user, character)
        body = _read_body(await request.json())
        pdir = _account_palace_dir(user["id"], folder)
        os.makedirs(pdir, exist_ok=True)
        settings = {"recursive": body.get("recursive"), "budget": body.get("budget"), "auto": body.get("auto"),
                    "episodes": body.get("episodes")}
        try:
            entries, cfg = palace.save(pdir, body.get("entries", []), settings)
        except palace.PalaceError as err:
            raise HTTPException(400, str(err))
        return {"entries": entries, "recursive": cfg["recursive"], "budget": cfg["budget"], "auto": cfg["auto"],
                "episodes": cfg["episodes"]}

    @router.post("/api/character-palace/import")
    async def my_palace_import(request: Request, character: str):
        # A SillyTavern World Info or JanitorAI lorebook file, added to this account's own palace.
        _csrf(request)
        user = require(request)
        folder = _palace_folder(user, character)
        pdir = _account_palace_dir(user["id"], folder)
        palace.copy_starting(os.path.join(st.char_root, folder), pdir)
        try:
            incoming, skipped, notes = lorebook.parse_bytes(await request.body())
        except lorebook.LorebookError as err:
            raise HTTPException(400, str(err))
        entries, cfg = palace.load_all(pdir)
        merged, added = _merge_lore(entries, incoming)
        settings = {"recursive": cfg["recursive"], "budget": cfg["budget"], "auto": cfg["auto"],
                    "episodes": cfg["episodes"]}
        try:
            entries, cfg = palace.save(pdir, merged, settings)
        except palace.PalaceError as err:
            raise HTTPException(400, str(err))
        return {"entries": entries, "added": added, "skipped": skipped, "notes": notes,
                "recursive": cfg["recursive"], "budget": cfg["budget"], "auto": cfg["auto"],
                "episodes": cfg["episodes"]}

    def _lore_texts(user, folder):
        # Text the account's lore already holds, so a name found there is not reported as a dead reference: every
        # character and group name, the account's personas and worlds, and this character's own card and context.
        texts = []
        solo, groups = scan_characters(st.char_root)
        texts += [display_for(n) for n in solo] + [display_for(g) for g in groups]
        for persona in user_personas.list_for(st.data_dir, user["id"]):
            texts += [persona["name"], persona["description"]]
        for item in worlds.load(_worlds_path(st, user["id"]))["items"]:
            texts += [item["name"], item["summary"]]
            for section in item["sections"].values():
                texts += section
        try:
            card = editor.read_card(st.char_root, folder)
            texts += [card["card"], card["context"]]
        except editor.EditorError:
            pass
        return texts

    # The upkeep view for this account's palace: orphaned, over-firing and dead-reference entries (palace_audit.py).
    @router.get("/api/character-palace/audit")
    def my_palace_audit(request: Request, character: str):
        user = require(request)
        folder = _palace_folder(user, character)
        pdir = _account_palace_dir(user["id"], folder)
        palace.copy_starting(os.path.join(st.char_root, folder), pdir)
        entries, _cfg = palace.load_all(pdir)
        return palace_audit.audit(pdir, entries, _lore_texts(user, folder))

    # Marks or unmarks one entry as core memory. Core memory is never reported as orphaned or forgotten.
    @router.post("/api/character-palace/core")
    async def my_palace_core(request: Request, character: str):
        _csrf(request)
        user = require(request)
        folder = _palace_folder(user, character)
        body = _read_body(await request.json())
        pdir = _account_palace_dir(user["id"], folder)
        key = body.get("key")
        entries, _cfg = palace.load_all(pdir)
        if key not in {palace.palace_key(e) for e in entries}:
            raise HTTPException(404, "That entry is not in this palace.")
        try:
            palace_audit.set_core(pdir, key, body.get("core"))
        except palace_audit.AuditError as err:
            raise HTTPException(400, str(err))
        return {"key": key, "core": key in palace_audit.core_keys(pdir)}

    # Turns one entry off, or deletes it, from the upkeep view. The whole list is saved as the palace editor saves it.
    @router.post("/api/character-palace/entry")
    async def my_palace_entry(request: Request, character: str):
        _csrf(request)
        user = require(request)
        folder = _palace_folder(user, character)
        body = _read_body(await request.json())
        action = body.get("action")
        if action not in ("off", "delete"):
            raise HTTPException(400, "Choose turn off or delete.")
        pdir = _account_palace_dir(user["id"], folder)
        entries, cfg = palace.load_all(pdir)
        key = body.get("key")
        if key not in {palace.palace_key(e) for e in entries}:
            raise HTTPException(404, "That entry is not in this palace.")
        raw = []
        for entry in entries:
            if palace.palace_key(entry) == key:
                if action == "delete":
                    continue
                entry = dict(entry, enabled=False)
            raw.append(entry)
        settings = {"recursive": cfg["recursive"], "budget": cfg["budget"], "auto": cfg["auto"],
                    "episodes": cfg["episodes"]}
        try:
            saved, _cfg = palace.save(pdir, raw, settings)
        except palace.PalaceError as err:
            raise HTTPException(400, str(err))
        return {"entries": saved}

    return router
