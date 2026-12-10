# The character catalogue, search and public account profiles.
import os
from charname import display_for
from fastapi import APIRouter, Request
from web import decision, editor, expressions, music, novels, private_groups, profiles, recommend, search

from web.app import (
    _account_target,
    _account_view,
    _backfill_character_messages,
    _background_ids_for,
    _birthday_map,
    _card_for,
    _colour_map,
    _default_art,
    _has_icon,
    _persona_list,
    _popular_set,
    _private_group_root,
    _queue_missing_profiles,
    can_edit_card,
    load_personas,
    require,
    scan_characters,
)


def build(ctx):
    router = APIRouter()
    _world_store, st = ctx._world_store, ctx.st

    @router.get("/api/account/{username}")
    def account_profile(username: str, request: Request):
        viewer = require(request)
        target = _account_target(st, username)
        return _account_view(st, viewer, target)

    # ---- characters and chat
    @router.get("/api/characters")
    def characters(request: Request):
        user = require(request)
        solo, groups = scan_characters(st.char_root)
        _queue_missing_profiles(st, user, solo)
        # The search order is the same for every list on this page; sidebar holds only characters this account has chatted with.
        ranked = recommend.order(st.char_root, st.data_dir, user["id"], solo)
        chatted = set(recommend.chatted(st.data_dir, user["id"], solo))
        favs = st.store.favourites_of(user["id"])
        _backfill_character_messages(st)
        totals = st.store.char_message_totals()
        stars = st.store.favourite_counts()
        pop = _popular_set(totals)
        bg_ids = _background_ids_for(st, user, solo, groups)
        # Emotion pictures a character has, for the chat page: a member of a group chat keeps its own.
        expression_map = {}
        for n in solo:
            info = expressions.public(os.path.join(st.char_root, n))
            if info:
                # decided: the decision model picks this character's emotion after each reply, so the reply carries no tag.
                info["decided"] = bool(st.store.get_setting("decision_model")) and not decision.STATE.is_down()
                expression_map[display_for(n)] = info
        private_icons = [i["name"] for i in private_groups.list_for(st.data_dir, user["id"])
                         if editor.icon_path(_private_group_root(st, user["id"]), i["id"]) is not None]
        # Group chats and novels carry theme music the same way a character does; the chat page plays it while
        # one of them is open. A shared group keeps its tracks in its character folder, a private one in its own.
        group_rows = [{"name": display_for(g), "members": [display_for(x) for x in m],
                       "music": music.character_tracks(st.char_root, display_for(g))}
                      for g, m in groups.items()]
        for i in private_groups.list_for(st.data_dir, user["id"]):
            folder = os.path.join(_private_group_root(st, user["id"]), i["id"])
            group_rows.append({"name": i["name"], "members": [display_for(x) for x in i["members"]],
                               "id": i["id"], "private": True,
                               "music": music.public(folder, "/api/group-music/%s/file/" % i["id"])})
        novel_rows = []
        for n in novels.list_for(st.data_dir, user["id"]):
            folder = novels.state_root(st.data_dir, user["id"], n["id"])
            novel_rows.append({"id": n["id"], "name": n["name"],
                               "members": [display_for(m) for m in n["members"]], "world": n["world"],
                               "music": music.public(folder, "/api/novel-music/%s/file/" % n["id"])})
        # The level alone, for the small married tag beside a name in the sidebar and the chat log.
        # One read per request; the scores and the tone are not needed here.
        levels = {}
        if st.store.get_setting("attitude_enabled") == "1":
            known = set(solo)
            levels = {display_for(name): level for name, level in st.store.attitude_levels(user["id"]).items()
                      if name in known}
        return {"solo": [display_for(s) for s in solo], "groups": group_rows,
                "cards": [dict(_card_for(st, s), favourite=display_for(s) in favs,
                        stars=stars.get(display_for(s), 0), messages=totals.get(display_for(s), 0),
                        popular=display_for(s) in pop) for s in ranked],
                "favourites": sorted(favs),
                "popular": sorted(pop),
                "stars": stars,
                "attitude_levels": levels,
                 "sidebar": [display_for(s) for s in ranked if s in chatted or display_for(s) in favs],
                "novels": novel_rows,
                "worlds": [{"id": w["id"], "name": w["name"]} for w in _world_store(st, user)["items"]],
                "world_default": _world_store(st, user)["default"],
                "personas": _persona_list(st, user), "colors": _colour_map(st.char_root),
                "birthdays": _birthday_map(st.char_root, solo),
                "icons": [display_for(n) for n in solo + list(groups) + load_personas(st.char_root) if _has_icon(st.char_root, display_for(n))] + private_icons,
                "backgrounds": list(bg_ids), "default_backgrounds": _default_art(), "bg_ids": bg_ids,
                "expressions": expression_map,
                "editable": [display_for(s) for s in solo if can_edit_card(user, os.path.join(st.char_root, s))],
                 "recommended": [{"name": display_for(r["folder"]), "tags": r["tags"]} for r in
                                 recommend.recommend(st.char_root, st.data_dir, user["id"], solo)]}

    # ---- Search: the gallery cards, the account's worlds, its Mind Palace entries and its saved chats.
    @router.get("/api/search")
    def search_all(request: Request, q: str = ""):
        user = require(request)
        query = str(q or "")[:search.MAX_QUERY]
        wanted = search.terms(query)
        empty = {"query": query, "characters": [], "worlds": [], "palace": [], "chats": []}
        if not wanted:
            return empty

        solo, _groups = scan_characters(st.char_root)
        favs = st.store.favourites_of(user["id"])
        totals = st.store.char_message_totals()
        stars = st.store.favourite_counts()
        popular = _popular_set(totals)
        character_hits = []
        for folder in solo:
            name = display_for(folder)
            prof = profiles.read_profile(os.path.join(st.char_root, folder))
            creator = editor.creator_of(os.path.join(st.char_root, folder))
            parts = [name, creator]
            if prof:
                parts += [prof["headline"], prof["info"], " ".join(prof["tags"])]
            if not search.matches(search.norm("\n".join(parts)), wanted):
                continue
            card = dict(_card_for(st, folder), favourite=name in favs, stars=stars.get(name, 0),
                        messages=totals.get(name, 0), popular=name in popular)
            character_hits.append(card)
            if len(character_hits) >= search.MAX_CHARACTERS:
                break
        empty["characters"] = character_hits

        store = _world_store(st, user)
        empty["worlds"] = search.world_results(store["items"], wanted)

        solo_set = set(solo)
        uid = user["id"]

        def search_label(folder):
            if folder in solo_set:
                return {"name": display_for(folder), "chat": display_for(folder), "kind": "solo"}
            if folder.startswith(private_groups.PREFIX):
                item = private_groups.get(st.data_dir, uid, folder)
                if item is not None:
                    return {"name": item["name"], "chat": item["name"], "kind": "group"}
            if novels.is_novel(folder):
                item = novels.get(st.data_dir, uid, folder)
                if item is not None:
                    return {"name": item["name"], "chat": item["id"], "kind": "novel"}
            return None

        user_root = os.path.join(st.data_dir, "users", str(uid))
        empty["palace"] = search.palace_results(user_root, wanted, search_label)
        chats = search.chat_results(user_root, wanted, search_label)
        for hit in chats:
            who = hit.get("speaker") or ""
            if who and who.lower() not in ("user", "narrator"):
                hit["speaker"] = display_for(who)
        empty["chats"] = chats
        return empty

    return router
