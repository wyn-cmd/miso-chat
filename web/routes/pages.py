# The HTML pages.
import os
from fastapi import APIRouter
from fastapi.responses import FileResponse

from web.app import HERE


def build(ctx):
    router = APIRouter()

    def page(name):
        return FileResponse(os.path.join(HERE, "static", name), media_type="text/html")

    @router.get("/")
    def index():
        return page("home.html")   # the character gallery

    @router.get("/chat")
    def chat_page():
        return page("app.html")

    @router.get("/gallery")
    def gallery_page():
        return page("gallery.html")

    @router.get("/u/{username}")
    def account_profile_page(username: str):
        return page("profile.html")

    @router.get("/login")
    def login_page():
        return page("login.html")

    @router.get("/2fa-setup")
    def twofa_setup_page():
        return page("twofa_setup.html")

    @router.get("/admin")
    def admin_page():
        return page("admin.html")

    @router.get("/admin/stats")
    def admin_stats_page():
        return page("stats.html")

    @router.get("/admin/sandboxes")
    def admin_sandboxes_page():
        return page("sandboxes.html")

    # The maker page for a novel or a group chat. The kind comes from the address; ?id= edits an existing one.
    @router.get("/balance")
    def balance_page():
        return page("balance.html")

    @router.get("/create/novel")
    def create_novel_page():
        return page("maker.html")

    @router.get("/create/group")
    def create_group_page():
        return page("maker.html")

    # The character wizard: a new character is made one step at a time here. Changes to one that exists stay in the editor.
    @router.get("/create/character")
    def create_character_page():
        return page("create.html")

    return router
