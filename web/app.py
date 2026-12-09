# Miso Chat web app: FastAPI front end over rp_core.Engine.
#
# Run from the project folder (the engine uses paths relative to the character root):
#     python -m uvicorn web.app:make_app --factory --host 127.0.0.1 --port 8000
#
# Environment:
#     GEMINI_API_KEY          required
#     MISO_STATE_DIR          .env, character folders and settings files (default: the project folder)
#     MISO_DATA_DIR           app.db and per-user chat state (default: data inside the state folder)
#     MISO_TRUSTED_PROXIES    comma-separated addresses or networks of reverse proxies whose X-Forwarded-For is trusted
#     MISO_COOKIE_SECURE      defaults to 1; set to 0 only for plain-http testing on a private network
import asyncio
import collections
import datetime
import hashlib
import ipaddress
import json
import math
import os
import queue
import random
import re
import shutil
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.gzip import GZipMiddleware

from google import genai
from rp_core import decision_call, Engine, MAX_REGENERATIONS, SOLO_WINDOW, GROUP_WINDOW, SOLO_TEMPERATURE, GROUP_TEMPERATURE, REASONING_LEVELS, DEFAULT_FALLBACKS, IDLE_SAVE_HOURS
from charname import display_for, folder_for
import sandbox
import llm_backends
from web import providers, editor, profiles, recommend, transfer, ocr, palace, palace_audit, palace_auto, lorebook, draft, branches, private_groups, secure, backup, user_personas, account_profiles, pricing, exporting, checkins, cardimport, dreams, mood, attitude, novels, worlds, tensions, passwords, scenarios, search, offscreen, relationship, story_bible, docextract, memory_bank, music, voice, minigames, expressions, vision, gallery, debugexport, zodiac, decision, decision_tests, memgraph
import pytz
from web.store import REMEMBER_SECONDS, Store, DEFAULT_SETTINGS, TIERS, TIER_MONTHLY_TOKENS, TIER_DAILY_TOKENS, TIER_WEEKLY_TOKENS, budget_days, recent_days, verify_password, needs_rehash, ADMIN_NAME

HERE = os.path.dirname(os.path.abspath(__file__))
CHAR_ROOT = os.path.dirname(HERE)
# Where .env, the character folders and the settings files live. MISO_STATE_DIR moves them out of the code
# folder, so a container can keep all of its state on one volume. Unset, it is the project folder as before.
STATE_ROOT = os.environ.get("MISO_STATE_DIR") or CHAR_ROOT
# VERSION sits at the project root. The terminal client compares its major.minor with this.
APP_VERSION = open(os.path.join(CHAR_ROOT, "VERSION"), encoding="utf-8").read().strip() if os.path.isfile(os.path.join(CHAR_ROOT, "VERSION")) else "unknown"

# Read the project's .env (if any) before the settings below are read.
from dotenv_loader import load_dotenv  # noqa: E402
load_dotenv(os.path.join(STATE_ROOT, ".env"))
# Two-factor secrets are sealed with MISO_SECRET_KEY. Make one on first start and keep it in .env, so
# every restart can open them. If .env can't be written, the two-factor routes refuse instead of guessing.
if not os.environ.get("MISO_SECRET_KEY"):
    _env_path = os.path.join(STATE_ROOT, ".env")
    try:
        _before = open(_env_path, encoding="utf-8").read() if os.path.exists(_env_path) else ""
        _key = secure.new_server_key()
        with open(_env_path, "a", encoding="utf-8") as _f:
            _f.write(("" if not _before or _before.endswith("\n") else "\n") + "MISO_SECRET_KEY=" + _key + "\n")
        os.environ["MISO_SECRET_KEY"] = _key
    except OSError:
        pass
DATA_DIR = os.environ.get("MISO_DATA_DIR") or os.environ.get("ROLEPLAY_DATA_DIR") or os.path.join(STATE_ROOT, "data")
COOKIE_SECURE = (os.environ.get("MISO_COOKIE_SECURE") or os.environ.get("ROLEPLAY_COOKIE_SECURE") or "1") != "0"   # on unless turned off for plain-http testing
# The __Host- prefix makes the browser accept the cookie only from this exact host over https, so no other
# subdomain can set or replace it. Plain-http testing keeps the plain name, because the browser would refuse the prefix.
COOKIE = "__Host-rp_session" if COOKIE_SECURE else "rp_session"
# Sign-in checks that run at once. Each one holds about 64 MB while it hashes, so a burst of them is capped here.
LOGIN_CHECKS = 4
MAX_MESSAGE = 4000
MAX_DELETE = 500         # most messages one delete call may remove
HISTORY_PAGE_MAX = 2000  # most messages one history read returns when a page size is asked for
MIN_PASSWORD = 12
# Sign-in input limits. No account can have a longer name, and no password this long can be a real one: such input is
# refused before any lookup or hash. Passwords set from now on are capped too; longer ones set earlier still sign in.
MAX_LOGIN_USERNAME = 64
MAX_LOGIN_PASSWORD = 1024
MAX_NEW_PASSWORD = 256
# Request bodies: sign-in requests are tiny, and the page sends only small JSON. Larger bodies are refused unread.
LOGIN_BODY_MAX = 16 * 1024
JSON_BODY_MAX = 2 * 1024 * 1024
# Failed sign-ins from one address across every account, in a sliding window kept in memory.
IP_WINDOW_SECONDS = 900
IP_WINDOW_FAILS = 60
IP_TABLE_MAX = 10000
USERNAME_RE = re.compile(r"^[A-Za-z0-9_-]{2,32}$")
TOKEN_DISPLAY_LIMIT = 1_000_000
MEMORY_LIMIT = 20_000        # characters allowed in memory.md or pinned.md
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; media-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'; "
       "base-uri 'none'; form-action 'self'")
# Imported game assets may be SVG, which is a document when opened on its own. This policy keeps that
# document from running any script or reaching the network, so an uploaded picture cannot act as a page.
ASSET_CSP = ("default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
             "font-src data:; media-src data:; sandbox")


def log(msg):
    print(f"[web] {msg}", file=sys.stderr, flush=True)


COLOUR_HEX = {
    "crimson": "#dc2f4a", "scarlet": "#ff2d55", "red": "#e5484d", "pink": "#f472b6", "magenta": "#e879f9",
    "orange": "#ff8c42", "amber": "#ffb000", "gold": "#d4a72c", "yellow": "#f5d33d", "lime": "#a3e635",
    "green": "#3cb371", "teal": "#14b8a6", "cyan": "#22d3ee", "electric blue": "#2d8cff", "blue": "#3b82f6",
    "deep blue": "#1e3a8a", "navy": "#1e3a8a", "purple": "#9b5de5", "dark purple": "#4b2a6b", "violet": "#8b5cf6",
    "brown": "#a0623c", "sienna": "#a0522d", "silver": "#c0c0c0", "white": "#f1f5f9", "black": "#2b2725",
    "grey": "#8a8f98", "gray": "#8a8f98",
}
NEUTRAL_HEX = "#8a8f98"


def colour_of(root, folder):
    # Hex colour from the Colour: line in character.md (first colour when several), or None if there is no line.
    try:
        with open(os.path.join(root, folder, "character.md"), encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    for line in lines:
        m = re.match(r"\s*[-*]?\s*colou?r\s*:\s*(.+)$", line, re.I)
        if m:
            raw_col = m.group(1).split("/")[0].strip().lower()
            if re.fullmatch(r"#[0-9a-f]{6}", raw_col):
                return raw_col
            return COLOUR_HEX.get(raw_col, NEUTRAL_HEX)
    return None


def load_personas(root):
    # Persona folders from personas.json. Personas are never offered as characters to chat with.
    try:
        with open(os.path.join(root, "personas.json"), encoding="utf-8") as f:
            names = json.load(f).get("personas", [])
    except (OSError, ValueError, AttributeError):
        return []
    return [n for n in names if isinstance(n, str) and os.path.isfile(os.path.join(root, n, "character.md"))]


def _colour_map(root):
    out = {}
    for d in sorted(os.listdir(root)):
        if d.startswith((".", "__")) or not os.path.isfile(os.path.join(root, d, "character.md")):
            continue
        out[display_for(d)] = colour_of(root, d) or NEUTRAL_HEX
    return out


def _birthday_summary(root, folder):
    # The birthday a character card gives, as {"text", "sign"} for the page, or None. Only the date and sign leave.
    info = zodiac.folder_birthday(os.path.join(root, folder))
    return {"text": info["text"], "sign": info["sign"]} if info else None


def _birthday_map(root, folders):
    # Display name -> birthday summary, for the characters that have one. The page draws a candle on their day.
    out = {}
    for folder in folders:
        summary = _birthday_summary(root, folder)
        if summary:
            out[display_for(folder)] = summary
    return out


def _own_icon(st, user, pid):
    try:
        return editor.icon_path(user_personas.root_for(st.data_dir, user["id"]), pid) is not None
    except editor.EditorError:
        return False


def _persona_list(st, user):
    out = [{"id": n, "name": display_for(n), "color": colour_of(st.char_root, n) or NEUTRAL_HEX, "own": False, "icon": False}
           for n in load_personas(st.char_root)]
    for item in user_personas.list_for(st.data_dir, user["id"]):
        out.append({"id": item["id"], "name": item["name"], "color": item["colour"], "own": True,
                    "description": item["description"], "icon": _own_icon(st, user, item["id"])})
    return out


def _persona_for(st, user):
    # The persona this account plays as. Never chosen yet: the first shared persona. Chosen as none: None.
    personas = load_personas(st.char_root)
    raw = st.store.get_pref(user["id"], "persona")
    if raw is None:
        return personas[0] if personas else None
    if user_personas.is_own_id(raw):
        return raw if user_personas.get(st.data_dir, user["id"], raw) else None
    return raw if raw in personas else None


def _persona_info(st, user):
    name = _persona_for(st, user)
    if not name:
        return None
    if user_personas.is_own_id(name):
        item = user_personas.get(st.data_dir, user["id"], name)
        return {"id": name, "name": item["name"], "color": item["colour"], "own": True} if item else None
    return {"id": name, "name": display_for(name), "color": colour_of(st.char_root, name) or NEUTRAL_HEX, "own": False}


def _persona_dir(st, user, persona):
    # The engine reads the persona card from this folder. Shared personas are relative to the character root.
    if user_personas.is_own_id(persona):
        return user_personas.folder_for_persona(st.data_dir, user["id"], persona)
    return persona


def _shade_pref(store, uid):
    # Signed brightness of the page art: -100 darkest, 100 lightest, 0 leaves the image as it is.
    try:
        return max(-100, min(100, int(store.get_pref(uid, "bg_shade") or 0)))
    except (TypeError, ValueError):
        return 0


def _bubble_pref(store, uid):
    # Chat bubble opacity in percent; 72 is the look before this setting existed.
    try:
        return max(30, min(100, int(store.get_pref(uid, "bubble_opacity") or 72)))
    except (TypeError, ValueError):
        return 72


def _default_art():
    # Default backgrounds for characters with none: <look>-N.jpg/png/webp in static/defaults (look = moon, lantern, classic).
    # The pages keep only the set for the look the reader is using, and pick one at random from it.
    d = os.path.join(HERE, "static", "defaults")
    if not os.path.isdir(d):
        return []
    names = sorted(f for f in os.listdir(d) if re.match(r"^(moon|lantern|classic)-[\w-]+\.(jpe?g|png|webp)$", f))
    return ["/static/defaults/" + f for f in names]


def _avatar_shape(store, uid):
    # Squircle unless the account picked circles; any other stored value counts as squircle.
    return "circle" if store.get_pref(uid, "avatar_shape") == "circle" else "squircle"


def _has_background(root, name):
    try:
        return editor.background_path(root, name) is not None
    except editor.EditorError:
        return False


def _has_icon(root, name):
    # Icon check for listing. A folder name the editor won't accept simply has no icon here.
    try:
        return editor.icon_path(root, name) is not None
    except editor.EditorError:
        return False


def _thinking_on(st, user):
    return st.store.get_pref(user["id"], "thinking") == "1"


def _reasoning_levels(st, user, model):
    # The reasoning levels this tier may pick for a model. Free and lite get low only. Standard gets low
    # and medium, except DeepSeek, which stays low. Pro, and an account with no tier, gets every level.
    tier = _tier_of(user)
    if tier is None:
        return list(REASONING_LEVELS)
    if tier in ("free", "lite"):
        return ["low"]
    if tier == "standard":
        return ["low"] if provider_of(model) == "deepseek" else ["low", "medium"]
    return list(REASONING_LEVELS)


def _reasoning_for(st, user, model):
    # The saved level, or the first one the tier allows when the saved level no longer fits.
    levels = _reasoning_levels(st, user, model)
    level = st.store.get_pref(user["id"], "reasoning") or "low"
    return level if level in levels else levels[0]


def _reasoning_view(st, user, model):
    return {"level": _reasoning_for(st, user, model), "levels": _reasoning_levels(st, user, model)}


def _extra_models(st):
    # Provider model ids the server has set up. Their names are the only ones a user may pin.
    out = []
    client = st.client
    if isinstance(client, llm_backends.MultiClient):
        for name, c in client.providers.items():
            if c is None:
                continue
            prefix = next(p for p, n in llm_backends.PREFIXES.items() if n == name)
            out.extend(prefix + m for m in c.model_names())
    return out


def _chat_model_for(st, user):
    # The model a user pinned, or the usual first Gemini fallback when they let the server choose.
    return st.store.get_pref(user["id"], "model") or DEFAULT_FALLBACKS[0]


def _media_features(st, user):
    # What the chat page may offer this account. A vision action needs a model that can see; an image
    # action needs the dedicated image model. Both are hidden when the admin has not connected them.
    cfg = providers.load(st.data_dir)
    chat = _chat_model_for(st, user)
    image = vision.image_model(cfg)
    return {"vision": bool(vision.choose_vision_model(chat, cfg)), "image": bool(image), "gallery": bool(image)}


def _trusted_proxy_nets():
    # MISO_TRUSTED_PROXIES: addresses or networks (10.0.0.5, 172.18.0.0/16) of reverse proxies in front of the
    # server, such as a proxy container. Entries that do not parse are ignored.
    nets = []
    for part in os.environ.get("MISO_TRUSTED_PROXIES", "").split(","):
        part = part.strip()
        if part:
            try:
                nets.append(ipaddress.ip_network(part, strict=False))
            except ValueError:
                pass
    return nets


def client_ip(request):
    # Behind the tunnel every request arrives from localhost, so the real address comes from Cloudflare's
    # header. It is trusted only from localhost, because anyone else could send it.
    peer = request.client.host if request.client else ""
    if peer in ("127.0.0.1", "::1"):
        forwarded = request.headers.get("cf-connecting-ip", "").strip()
        try:
            return str(ipaddress.ip_address(forwarded))
        except ValueError:
            pass
    else:
        # A listed proxy appends the address it saw to X-Forwarded-For, so the last entry is the one to
        # believe. Anything earlier in the list came from the client and could be made up.
        try:
            peer_ip = ipaddress.ip_address(peer)
        except ValueError:
            peer_ip = None
        if peer_ip is not None and any(peer_ip in net for net in _trusted_proxy_nets()):
            for item in reversed(request.headers.get("x-forwarded-for", "").split(",")):
                try:
                    return str(ipaddress.ip_address(item.strip()))
                except ValueError:
                    continue
    return peer or "unknown"


def _ip_error():
    return HTTPException(423, "Too many failed sign-ins for this account from this address. An admin has to unlock it.")


def _lock_error(state):
    # The refusal for a locked name: 423 until an admin unlocks it, 429 with the time left otherwise.
    if state[0] == "permanent":
        return HTTPException(423, "This account is locked after too many failed sign-ins. An admin has to unlock it.")
    minutes = max(1, math.ceil(state[1] / 60))
    return HTTPException(429, f"Too many failed sign-ins. Try again in {minutes} minute{'' if minutes == 1 else 's'}.")


def _lock_view(row, now):
    # What the admin page shows for an account's sign-in lock.
    fails = row["fails"] if row else 0
    if row and row["permanent"]:
        return {"failed_logins": fails, "login_lock": "permanent", "locked_until": None}
    if row and row["locked_until"] > now:
        return {"failed_logins": fails, "login_lock": "timed", "locked_until": row["locked_until"]}
    return {"failed_logins": fails, "login_lock": None, "locked_until": None}


# ---- two-factor sign-in and backups: helpers

_session_code_fails = {}   # user id -> (misses, locked until); guards codes and passwords entered while signed in


def _server_key():
    try:
        return secure.server_key(os.environ.get("MISO_SECRET_KEY"))
    except secure.SecureError as err:
        raise HTTPException(503, str(err))


def _totp_aad(user_id):
    # Binds a sealed secret to its account, so one account's secret can't be moved onto another row.
    return f"totp:{user_id}".encode("ascii")


def _open_secret(user):
    if not user["totp_secret"]:
        raise HTTPException(400, "Two-factor sign-in is not set up.")
    try:
        return secure.open_sealed(_server_key(), user["totp_secret"], _totp_aad(user["id"]))
    except secure.SecureError:
        raise HTTPException(503, "The two-factor secret could not be read. An admin can reset it.")


def _session_gate(user):
    # Five misses lock the signed-in checks for 15 minutes. The sign-in itself is limited by the account lock.
    _misses, until = _session_code_fails.get(user["id"], (0, 0.0))
    if time.time() < until:
        raise HTTPException(429, "Too many wrong attempts. Wait 15 minutes and try again.")


def _session_miss(user, message):
    misses, _until = _session_code_fails.get(user["id"], (0, 0.0))
    misses += 1
    _session_code_fails[user["id"]] = (0, time.time() + 900) if misses >= 5 else (misses, 0.0)
    raise HTTPException(401, message)


def _check_session_code(user, code):
    _session_gate(user)
    ok, step = secure.check_code(_open_secret(user), str(code or ""), last_step=user["totp_step"])
    if not ok:
        _session_miss(user, "That code is wrong. Enter the one showing in your app now.")
    _session_code_fails.pop(user["id"], None)
    return step


def _twofa_state(u):
    if u["totp_enabled"] and u["totp_confirmed"]:
        return "on"
    return "setup" if u["totp_enabled"] else "off"


def _build_backup(st, kind, password):
    # A consistent database copy, the chosen files, and a manifest, all encrypted. The temp copy is removed.
    tmp = backup.make_snapshot_dir()
    try:
        snap = os.path.join(tmp, "app.db")
        backup.snapshot_db(os.path.join(st.data_dir, "app.db"), snap)
        entries, total = backup.plan(st.char_root, st.data_dir, kind, snap)
        return secure.encrypt_archive(password, entries, backup.manifest(kind, entries, total, APP_VERSION))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _set_session_cookie(resp, token, remember):
    # A remembered device keeps a persistent cookie; otherwise the cookie ends with the browser session.
    extra = {"max_age": REMEMBER_SECONDS} if remember else {}
    resp.set_cookie(COOKIE, token, httponly=True, samesite="lax", secure=COOKIE_SECURE, path="/", **extra)


_scan_cache = {}   # character root -> (key, (solo, groups)); see scan_characters


def _scan_key(root):
    # The modified time and size of everything scan_characters reads. A change to any of them gives a new key,
    # so a cached result is only reused while the folders are unchanged.
    def stamp(path):
        try:
            st = os.stat(path)
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size)
    key = [stamp(root), stamp(os.path.join(root, "personas.json"))]
    for d in sorted(os.listdir(root)):
        p = os.path.join(root, d)
        if os.path.isdir(p):
            key.append((d, stamp(os.path.join(p, "group_config.json")), stamp(os.path.join(p, "character.md"))))
    return key


def scan_characters(root):
    # Solo characters have character.md; groups have group_config.json. Anything else is ignored. The list is
    # kept until a file it reads changes, so the pages do not re-read every folder on each request. Copies are
    # returned, so a caller that edits its list does not change the cache.
    key = _scan_key(root)
    cached = _scan_cache.get(root)
    if cached and cached[0] == key:
        solo, groups = cached[1]
        return list(solo), {g: list(m) for g, m in groups.items()}
    solo, groups = [], {}
    personas = set(load_personas(root))
    for d in sorted(os.listdir(root)):
        p = os.path.join(root, d)
        if d.startswith((".", "__")) or not os.path.isdir(p) or d in personas:
            continue
        gcfg = os.path.join(p, "group_config.json")
        if os.path.exists(gcfg):
            try:
                with open(gcfg, encoding="utf-8") as f:
                    members = json.load(f).get("members", [])
            except (OSError, ValueError):
                continue
            groups[d] = [m for m in members if isinstance(m, str)]
        elif os.path.exists(os.path.join(p, "character.md")):
            solo.append(d)
    _scan_cache[root] = (key, (list(solo), {g: list(m) for g, m in groups.items()}))
    return solo, groups


@dataclass
class Slot:
    engine: object
    lock: threading.Lock


def build_client(gemini, data_dir):
    # One client that routes provider model ids (deepseek:, local:, claude:, openrouter:) and passes bare ids to Gemini.
    cfg = providers.load(data_dir)
    extra = {}
    if cfg["deepseek"]["enabled"] and cfg["deepseek"]["api_key"]:
        extra["deepseek"] = llm_backends.OpenAIStyleClient("DeepSeek", llm_backends.DEEPSEEK_BASE_URL,
                                                              cfg["deepseek"]["api_key"], "deepseek")
    if cfg["openrouter"]["enabled"] and providers.openrouter_keys(cfg):
        extra["openrouter"] = llm_backends.OpenAIStyleClient("OpenRouter", llm_backends.OPENROUTER_BASE_URL,
                                                                providers.openrouter_keys(cfg), "openrouter")
    if cfg["local"]["enabled"] and cfg["local"]["base_url"]:
        extra["local"] = llm_backends.OpenAIStyleClient("local model", cfg["local"]["base_url"],
                                                           cfg["local"]["api_key"], "local")
    if cfg["opencode"]["enabled"]:
        exe = cfg["opencode"]["exe"] or shutil.which("opencode")
        if exe:
            extra["opencode"] = llm_backends.OpencodeClient(exe)
    if cfg["claude"]["enabled"]:
        exe = cfg["claude"]["exe"] or shutil.which("claude")
        if exe:
            empty = os.path.join(data_dir, "claude-workdir")
            os.makedirs(empty, exist_ok=True)
            extra["claude"] = llm_backends.ClaudeCodeClient(exe, empty)
    return llm_backends.MultiClient(gemini, extra)


class AppState:
    def __init__(self, store, client, data_dir, char_root):
        self.store = store
        self.client = client
        self.data_dir = data_dir
        self.char_root = char_root
        self.slots = {}                       # (user_id, profile) -> Slot
        self.slots_lock = threading.Lock()
        self.rpm = collections.deque()        # timestamps of recent calls to Gemini and the other providers
        self.rpm_ds = collections.deque()     # timestamps of recent DeepSeek calls, with their own minute budget
        self.rpm_lock = threading.Lock()


def S(request):
    return request.app.state.rp


def can_edit_card(user, char_path):
    # Creators edit their own characters. A character made as 'admin' (the default for older folders) is edited by any admin.
    creator = editor.creator_of(char_path)
    return creator == user["username"] or (creator == editor.DEFAULT_CREATOR and bool(user["is_admin"]))


def _csrf(request):
    # Browsers won't send a custom header cross-site without a CORS preflight, which we never allow.
    if request.headers.get("x-requested-with") != "roleplay":
        raise HTTPException(403, "Bad request.")
    # Defence in depth: when the browser sends an Origin, it must agree with the Host we are serving.
    origin = request.headers.get("origin")
    if origin:
        from urllib.parse import urlparse
        try:
            parsed = urlparse(origin)
        except ValueError:
            raise HTTPException(403, "Bad request.")
        host = request.headers.get("host", request.url.netloc)
        if parsed.netloc != host:
            raise HTTPException(403, "Bad request.")


def _current_user(request):
    return S(request).store.session_user(request.cookies.get(COOKIE))


def require(request, allow_change=False, admin=False):
    user = _current_user(request)
    if user is None:
        raise HTTPException(401, "Please log in.")
    if user["must_change"] and not allow_change:
        raise HTTPException(403, {"code": "password_change_required",
                                  "message": "Please change your password first."})
    if admin and not user["is_admin"]:
        raise HTTPException(403, "Admins only.")
    return user


def _effective_cap(st, user, deepseek=False):
    # An admin's figure for the account applies to either provider. Without one, DeepSeek has its own daily cap.
    if user["daily_cap"] is not None:
        return int(user["daily_cap"])
    return int(st.store.get_setting("deepseek_user_daily_cap" if deepseek else "user_daily_cap"))


# The minute budget a call takes a slot in: DeepSeek calls have their own, every other provider shares the first.
def _minute_slots(st, model):
    return st.rpm_ds if provider_of(model) == "deepseek" else st.rpm


PROVIDER_ALL = ["gemini", "deepseek", "local", "claude", "openrouter", "opencode"]
# OpenRouter models come from the key, so the free tier may use it.
TIER_PROVIDERS_DEFAULT = {"free": ["gemini", "local", "openrouter", "opencode"], "lite": PROVIDER_ALL, "standard": PROVIDER_ALL, "pro": PROVIDER_ALL}
# Daily and weekly token budgets, as a percentage of the monthly budget, when the admin sets no figure for an account.
DEFAULT_DAILY_PCT = 10
DEFAULT_WEEKLY_PCT = 20


def _cap_tokens(saved, kind, default):
    # The token cap for a window (daily or weekly) of one tier: the saved token cap, None when the saved percent applies,
    # or the tier's default when nothing is saved.
    if f"{kind}_tokens" in saved:
        value = saved[f"{kind}_tokens"]
        return int(value) if value not in (None, "") else None
    if f"{kind}_pct" in saved:
        return None
    return default


def _tier_config(st):
    # Each tier's monthly token cap, daily and weekly limits (percent of the monthly cap), the providers it may use, and models it may not use.
    # Saved by the admin Tiers page.
    # One-time migration: older installs saved a tier_config before OpenRouter existed, so its providers lists
    # omit openrouter and the free models never appear in the picker. Add it once; the admin can remove it later.
    try:
        _migrated = st.store.get_setting("tier_config_openrouter_migrated")
    except KeyError:
        _migrated = None
    if not _migrated:
        try:
            raw0 = st.store.get_setting("tier_config") or ""
            saved0 = json.loads(raw0) if raw0 else {}
            if isinstance(saved0, dict):
                changed = False
                for t in TIERS:
                    s = saved0.get(t)
                    if isinstance(s, dict) and isinstance(s.get("providers"), list):
                        if "openrouter" not in s["providers"]:
                            s["providers"] = list(s["providers"]) + ["openrouter"]
                            changed = True
                if changed:
                    st.store.set_setting("tier_config", json.dumps(saved0))
        except (ValueError, Exception):
            pass
        try:
            st.store.set_setting("tier_config_openrouter_migrated", "1")
        except Exception:
            pass
    # One-time migration for opencode provider.
    try:
        _mig = st.store.get_setting("tier_config_opencode_migrated")
    except KeyError:
        _mig = None
    if not _mig:
        try:
            raw0 = st.store.get_setting("tier_config") or ""
            saved0 = json.loads(raw0) if raw0 else {}
            if isinstance(saved0, dict):
                changed = False
                for t in TIERS:
                    s = saved0.get(t)
                    if isinstance(s, dict) and isinstance(s.get("providers"), list):
                        if "opencode" not in s["providers"]:
                            s["providers"] = list(s["providers"]) + ["opencode"]
                            changed = True
                if changed:
                    st.store.set_setting("tier_config", json.dumps(saved0))
        except (ValueError, Exception):
            pass
        try:
            st.store.set_setting("tier_config_opencode_migrated", "1")
        except Exception:
            pass
    raw = st.store.get_setting("tier_config") or ""
    try:
        saved = json.loads(raw) if raw else {}
    except ValueError:
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    out = {}
    for t in TIERS:
        s = saved.get(t) if isinstance(saved.get(t), dict) else {}
        # Saved token caps win. A saved percent (older admin pages) keeps the percent. Otherwise the tier's default
        # token cap applies, or the default percent where the tier has none.
        daily_tokens = _cap_tokens(s, "daily", TIER_DAILY_TOKENS[t])
        weekly_tokens = _cap_tokens(s, "weekly", TIER_WEEKLY_TOKENS[t])
        out[t] = {"monthly_tokens": int(s.get("monthly_tokens", TIER_MONTHLY_TOKENS[t])),
                  "daily_pct": int(s.get("daily_pct", DEFAULT_DAILY_PCT)),
                  "weekly_pct": int(s.get("weekly_pct", DEFAULT_WEEKLY_PCT)),
                  "daily_tokens": daily_tokens,
                  "weekly_tokens": weekly_tokens,
                  "providers": [p for p in s.get("providers", TIER_PROVIDERS_DEFAULT[t]) if p in PROVIDER_ALL],
                  "blocked_models": [m for m in s.get("blocked_models", []) if isinstance(m, str)]}
    return out


def _tier_limit(st, tier):
    # Monthly token cap for a tier; None for admins (no tier, no cap).
    return None if tier is None else _tier_config(st)[tier]["monthly_tokens"]


def _model_allowed(st, user, model):
    # May this account's tier use this model? Admins may use any. Gemini's automatic model is 'gemini'.
    tier = _tier_of(user)
    if tier is None:
        return True
    cfg = _tier_config(st)[tier]
    return provider_of(model) in cfg["providers"] and (not model or model not in cfg["blocked_models"])


def _tier_of(user):
    # An account with no stored tier counts as lite, except admins: they have no cap unless one is set.
    if user["tier"]:
        return user["tier"]
    return None if user["is_admin"] else "lite"


def _usage_summary(st, user):
    # The request figures are for the provider the account's saved model uses, so they match the chat's own check.
    ds = _deepseek_chosen(st, user)
    used = st.store.usage_today(user["id"])
    return {"requests_today": st.store.user_requests_today(user["id"], ds), "request_cap": _effective_cap(st, user, ds),
            "tokens_today": used["tokens"], "token_display_limit": TOKEN_DISPLAY_LIMIT,
            "token_budgets": _budget_view(st, user)}


BUDGET_KINDS = (
    ("daily", "token_daily", "resets at midnight Pacific"),
    ("weekly", "token_weekly", "resets on Monday at midnight Pacific"),
    ("monthly", "token_monthly", "resets on the 1st at midnight Pacific"),
)


def _writer_models(st):
    # The models the profile and character-draft writers try, in order. The admin's writer model alone when one is set
    # (for example an opencode model), else None, which keeps the fixed Gemini list.
    model = (st.store.get_setting("writer_model") or "").strip()
    return [model] if model else None


def _budget_limits(st, user):
    # The token budget for each window (None = no budget). Monthly: the admin's figure, else the tier cap.
    # Daily and weekly: the admin's figure, else a share of this account's monthly budget.
    tier = _tier_of(user)
    monthly = user.get("token_monthly")
    if monthly is None:
        monthly = _tier_limit(st, tier)
    cfg = _tier_config(st).get(tier, {})
    pcts = {"daily": cfg.get("daily_pct", DEFAULT_DAILY_PCT), "weekly": cfg.get("weekly_pct", DEFAULT_WEEKLY_PCT)}
    out = {"monthly": monthly}
    for kind, column in (("daily", "token_daily"), ("weekly", "token_weekly")):
        pct = pcts[kind]
        budget = user.get(column)
        if budget is None and monthly is not None:
            budget = monthly * pct // 100
            if cfg.get(f"{kind}_tokens"):
                budget = int(cfg[f"{kind}_tokens"])
        out[kind] = budget
    return out


def _budget_status(st, user):
    # For each window: its token budget (None = no budget), tokens used in it, and when it resets.
    limits = _budget_limits(st, user)
    out = []
    for kind, _column, reset in BUDGET_KINDS:
        budget = limits[kind]
        used = st.store.usage_tokens(user["id"], budget_days(kind)) if budget is not None else 0
        out.append({"kind": kind, "budget": budget, "used": used, "reset": reset})
    return out


def _budget_view(st, user):
    # The account's budgets for the page: the tier, and each window's limit and use (None where there is no budget).
    view = {"tier": _tier_of(user), "daily": None, "weekly": None, "monthly": None}
    for b in _budget_status(st, user):
        if b["budget"] is not None:
            view[b["kind"]] = {"limit": b["budget"], "used": b["used"], "reset": b["reset"]}
    return view


BUDGET_WARN_LEVELS = (80, 100)   # percent of a window's budget used at which the webhook is sent


# Posts one JSON message to the budget webhook. Runs on its own thread so a slow receiver never holds a turn.
# The body carries "text" (read by Slack-style receivers) and "content" (Discord-style), plus the fields.
def _post_budget_webhook(url, text, fields):
    body = json.dumps({"text": text, "content": text, **fields}).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "miso-chat"})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            resp.read(1)
    except (OSError, ValueError) as err:
        log(f"budget webhook failed: {err}")


# After a turn: if a window has reached 80% or 100% of its budget, post to the webhook. Each window sends
# once per period per level (a day, a week from Monday, a month from the 1st), so a busy account is not spammed.
def _check_budget_alerts(st, user):
    url = st.store.get_setting("budget_webhook_url")
    if not url:
        return
    for b in _budget_status(st, user):
        if not b["budget"]:
            continue
        share = b["used"] / b["budget"]
        level = max((lv for lv in BUDGET_WARN_LEVELS if share * 100 >= lv), default=None)
        if level is None:
            continue
        period = budget_days(b["kind"])[-1]     # the earliest day in the window: its start
        key = f"budget_alert:{user['id']}:{b['kind']}"
        sent_period, _, sent_level = st.store.get_state(key).partition(":")
        if sent_period == period and int(sent_level or 0) >= level:
            continue
        st.store.set_setting(key, f"{period}:{level}")
        left = max(0, b["budget"] - b["used"])
        pct_left = max(0, round(100 - share * 100))
        text = (f"{user['username']} has used {min(100, round(share * 100))}% of the {b['kind']} token budget. "
                f"{pct_left}% left ({left:,} tokens), {b['reset']}.")
        fields = {"username": user["username"], "window": b["kind"], "level": level,
                  "used": b["used"], "limit": b["budget"], "percent_left": pct_left}
        threading.Thread(target=_post_budget_webhook, args=(url, text, fields), daemon=True).start()


# Where a private group chat keeps its files and backgrounds: under the owner's folder, keyed by the group id.
def _private_group_root(st, uid):
    return os.path.join(st.data_dir, "users", str(uid))


# Background ids for every name that has one: characters, shared group chats, the account's own group chats
# and its novels. Keyed by the name the pages show. Names with no backgrounds are left out.
def _background_ids_for(st, user, solo, groups):
    out = {}
    for n in list(solo) + list(groups):
        ids = editor.background_ids(st.char_root, display_for(n))
        if ids:
            out[display_for(n)] = ids
    for item in private_groups.list_for(st.data_dir, user["id"]):
        ids = editor.background_ids(_private_group_root(st, user["id"]), item["id"])
        if ids:
            out[item["name"]] = ids
    for item in novels.list_for(st.data_dir, user["id"]):
        ids = editor.background_ids(_private_group_root(st, user["id"]), item["id"])
        if ids:
            out[item["id"]] = ids
    return out


# How often the dream thread looks at the quiet hours, in seconds.
DREAM_TICK_SECONDS = 300
# How often the mood thread checks for lonely characters, in seconds.
MOOD_TICK_SECONDS = 600
# How often the off-screen director checks for chats whose day has not been written yet, in seconds.
OFFSCREEN_TICK_SECONDS = 600
IDLE_TICK_SECONDS = 300     # how often the idle-save check looks at the chats on disk


# The dream settings as the page shows them, with the last dream's record when there is one.
def _dream_view(st, uid, folder, row):
    state_dir = branches.active_dir(os.path.join(st.data_dir, "users", str(uid), folder))
    last = _read_json_file(os.path.join(state_dir, "dream.json"))
    def hhmm(m):
        return f"{(m or 0) // 60:02d}:{(m or 0) % 60:02d}"
    return {"enabled": bool(row.get("enabled")), "start": hhmm(row.get("start_min", dreams.DEFAULT_START)),
            "end": hhmm(row.get("end_min", dreams.DEFAULT_END)), "tz": row.get("tz") or "",
            "server_on": st.store.get_setting("dreams_enabled") == "1", "last": last or None,
            "every_days": max(1, int(row.get("every_days") or 1)),
            "floor_days": int(st.store.get_setting("dream_every_days"))}


def _read_json_file(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


# Whether a stored name is a group: a private group's grp- ID, or a shared group folder.
def _is_group_name(st, name):
    return name.startswith(private_groups.PREFIX) or novels.is_novel(name) or name in scan_characters(st.char_root)[1]


# Whether a chat is a group chat: a private group or a shared group folder. Novels are not counted.
def _is_group_chat(st, name):
    return name.startswith(private_groups.PREFIX) or name in scan_characters(st.char_root)[1]


# Whether a stored name is a novel. Novels use the nvl- prefix, reserved for the novel chat type.
def _is_novel_name(name):
    return novels.is_novel(name)


# Runs one dream for an account's character. It holds the chat's lock, so it never overlaps a reply, and it is
# counted against the server's dream cap, not the user's requests or tokens. Returns True when a dream ran and False
# when there was nothing to do.
# A novel dreams under its own switch, dreams_in_novels, which does not depend on dreams_enabled.
def _dream_fire(st, uid, name):
    switch = "dreams_in_novels" if _is_novel_name(name) else "dreams_enabled"
    if st.store.get_setting(switch) != "1":
        return False
    today = datetime.datetime.now(pytz.timezone("US/Pacific")).strftime("%Y-%m-%d")
    key = "dream_calls:" + today
    used = int(st.store.get_state(key) or 0)
    if used >= int(st.store.get_setting("dream_daily_cap")):
        log(f"dream for {name} (user {uid}) skipped: the server's dream cap is used up for today")
        return False
    if st.store.global_requests_today() >= int(st.store.get_setting("global_daily_cap")):
        log(f"dream for {name} (user {uid}) skipped: the server's daily budget is used up")
        return False
    user = st.store.get_user(uid)
    if user is None or user["disabled"] or user["must_change"]:
        return False
    slot = _slot(st, user, name, _is_group_name(st, name))
    if not slot.lock.acquire(timeout=60):
        return False   # a reply has held the chat for a minute: leave tonight's dream for the next tick
    try:
        record = slot.engine.dream()
        calls = slot.engine.dream_calls
        if record is not None and st.store.get_pref(uid, "story_bible") == "1":
            # An account that keeps the story bible on gets it rebuilt from the memories the dream tidies.
            # Its calls go into the same dream cap, so no new server switch is needed.
            try:
                slot.engine.write_story_bible(count_requests=False)
                calls += slot.engine.bible_calls
            except Exception as err:   # a failed bible rebuild leaves the dream's own work saved
                log(f"story bible for {name} (user {uid}) failed: {err}")
    finally:
        slot.lock.release()
    if calls:
        st.store.set_setting(key, used + calls)
    if record is not None:
        log(f"dream for {name} (user {uid}): {record['added']} added, {record['updated']} updated, "
            f"{record['removed']} removed, {record['dropped']} palace entries dropped")
    return record is not None


# The main folder for a chat's off-screen record. Branches keep their own history but share this life.
def _offscreen_folder(st, uid, name):
    return os.path.join(st.data_dir, "users", str(uid), name)


# Sets a chat's off-screen block. It sits in the system prompt, which is rebuilt only when the text changes, so the
# cached part of the prompt keeps it for the whole session.
def _set_offscreen(slot, text):
    if slot.engine.offscreen_text != text:
        slot.engine.offscreen_text = text
        slot.engine._build_system_prompt()


# Puts the newest off-screen fragments and twist in the prompt for the next reply, when the chat's switch is on.
def _chat_cache_live(engine):
    # True when the chat's last message is recent enough that the provider still holds its cached prompt. The window is
    # the idle-save hours, after which the cache is gone anyway.
    if not engine.full_history:
        return False
    try:
        last = datetime.datetime.fromisoformat(str(engine.full_history[-1].get("ts") or ""))
    except ValueError:
        return False
    if last.tzinfo is None:
        last = last.replace(tzinfo=datetime.timezone.utc)
    age = datetime.datetime.now(datetime.timezone.utc) - last
    return age.total_seconds() < IDLE_SAVE_HOURS * 3600


def _offscreen_start(st, uid, name, slot):
    row = st.store.director_get(uid, name)
    if not row or not row["enabled"]:
        _set_offscreen(slot, "")
        return
    # A new off-screen record waits for the next session. Inside a live cache it would rewrite the system prompt and
    # break the history behind it, so this chat keeps the text it started with until it has been idle.
    if _chat_cache_live(slot.engine):
        return
    block = offscreen.prompt_block(offscreen.load(_offscreen_folder(st, uid, name)))
    _set_offscreen(slot, ("\n\n" + block) if block else "")


# The off-screen settings and recent moments as the page shows them.
def _offscreen_view(st, uid, name):
    row = st.store.director_get(uid, name) or {}
    record = offscreen.load(_offscreen_folder(st, uid, name))
    return {"enabled": bool(row.get("enabled")), "server_on": st.store.get_setting("offscreen_enabled") == "1",
            "last_day": row.get("last_day") or "", "fragments": record["fragments"], "twists": record["twists"]}


# Runs one off-screen pass for an account's character. It holds the chat's lock, so it never overlaps a reply,
# and it is counted against the server's director cap, not the user's requests or tokens. Returns True when
# something was written.
def _offscreen_fire(st, uid, name):
    if st.store.get_setting("offscreen_enabled") != "1":
        return False
    row = st.store.director_get(uid, name)
    if not row or not row["enabled"]:
        return False
    today = datetime.date.today().isoformat()
    key = "offscreen_calls:" + today
    used = int(st.store.get_state(key) or 0)
    if used >= int(st.store.get_setting("offscreen_daily_cap")):
        log(f"off-screen pass for {name} (user {uid}) skipped: the server's cap is used up for today")
        return False
    if st.store.global_requests_today() >= int(st.store.get_setting("global_daily_cap")):
        log(f"off-screen pass for {name} (user {uid}) skipped: the server's daily budget is used up")
        return False
    user = st.store.get_user(uid)
    if user is None or user["disabled"] or user["must_change"]:
        return False
    slot = _slot(st, user, name, False)
    if not slot.lock.acquire(timeout=60):
        return False   # a reply has held the chat for a minute: leave the pass for the next tick
    try:
        record = offscreen.load(_offscreen_folder(st, uid, name))
        fragments, twists = slot.engine.director(record)
        calls = slot.engine.director_calls
    except Exception as err:
        log(f"off-screen pass for {name} (user {uid}) failed: {err}")
        return False
    finally:
        slot.lock.release()
    if calls:
        st.store.set_setting(key, used + calls)
    if not fragments and not twists:
        log(f"off-screen pass for {name} (user {uid}) wrote nothing")
        return False
    offscreen.apply(record, fragments, twists, today)
    offscreen.save(_offscreen_folder(st, uid, name), record)
    log(f"off-screen pass for {name} (user {uid}): {len(fragments)} fragment(s), {len(twists)} twist(s)")
    return True


# Walks every chat with off-screen life on and writes the day once. The day is marked before the pass, so a
# failed pass is not retried all day.
def _idle_save_one(st, user, name):
    # Saves one chat that has been idle, if it is a DeepSeek solo chat. The chat's slot is loaded for the save and
    # its lock is held, so no turn runs during it. Skipped when the user is at the daily request cap.
    try:
        name, is_group = _resolve_profile(st, name, user)
    except HTTPException:
        # A chat whose character is no longer on disk has nothing to save with; it is skipped without a log line.
        return
    if is_group:
        return
    if st.store.usage_today(user["id"])["requests"] >= _effective_cap(st, user):
        return
    slot = _slot(st, user, name, False)
    if not slot.lock.acquire(timeout=60):
        return
    try:
        if slot.engine.idle_save():
            log(f"idle save for {name} (user {user['id']}) after {round(IDLE_SAVE_HOURS * 60)} minutes without a message")
    finally:
        slot.lock.release()


# Looks for chats whose history was last written at least IDLE_SAVE_HOURS ago, and which have no state written since.
# Writing the state after a check is what stops a chat being saved again until its next message.
def _idle_save_tick(st):
    if st.store.get_setting("memory_enabled") != "1":
        return
    root = os.path.join(st.data_dir, "users")
    if not os.path.isdir(root):
        return
    now = time.time()
    for uid_text in os.listdir(root):
        if not uid_text.isdigit():
            continue
        user_dir = os.path.join(root, uid_text)
        for name in os.listdir(user_dir):
            folder = os.path.join(user_dir, name)
            history = os.path.join(folder, "memory.json")
            if not os.path.isfile(history):
                continue
            written = os.path.getmtime(history)
            if now - written < IDLE_SAVE_HOURS * 3600:
                continue
            state = os.path.join(folder, "summary.json")
            if os.path.exists(state) and os.path.getmtime(state) >= written:
                continue
            user = st.store.get_user(int(uid_text))
            if not user:
                continue
            try:
                _idle_save_one(st, user, name)
            except Exception as err:   # one chat's failure must not stop the others
                log(f"idle save failed for {name} (user {uid_text}): {err}")


def _offscreen_tick(st):
    if st.store.get_setting("offscreen_enabled") != "1":
        return
    today = datetime.date.today().isoformat()
    rows = st.store.director_enabled_rows()
    random.shuffle(rows)   # no chat is always last when the server's cap runs out
    for row in rows:
        if row["last_day"] == today:
            continue
        uid, name = row["user_id"], row["character"]
        st.store.director_update(uid, name, last_day=today)
        try:
            _offscreen_fire(st, uid, name)
        except Exception as err:   # one failed pass must not stop the others
            log(f"off-screen pass for {name} (user {uid}) failed: {err}")


# Moves a character's state to now and puts it in the prompt for the next reply. Not saved here: the exchange is
# counted after the reply, by _mood_settle.
def _set_mood_stable(slot, text):
    # The mood's emotion and bands sit in the system prompt, which is rebuilt only when that text changes.
    if slot.engine.mood_stable != text:
        slot.engine.mood_stable = text
        slot.engine._build_system_prompt()


def _mood_start(st, uid, name, slot):
    now = time.time()
    state = mood.advance(mood.load(st.store.mood_get(uid, name), now), now)
    # The moods themselves are the same every turn, so they sit in the cached system prompt. The current mood changes
    # with the emotion and the bands, so it goes with the newest message: a change there does not rewrite the prompt.
    _set_mood_stable(slot, mood.describe_static())
    slot.engine.mood_text = "\n\n" + mood.describe_current(state)


# Messages a lite account can send in a day, from the lite tier's daily token share and the daily request cap. A
# stretch of talk within this allowance never wears a character out, so free and lite users are not exhausted.
def _lite_allowance(st):
    lite = _tier_config(st)["lite"]
    daily_tokens = lite["daily_tokens"] or lite["monthly_tokens"] * lite["daily_pct"] // 100
    return mood.lite_allowance(daily_tokens, st.store.get_setting("user_daily_cap"))


# Counts one exchange after a reply. It loads the stored state again rather than using the one from the start of the
# turn, so a lonely check-in or another write made meanwhile is kept.
def _has_birthday(st, name):
    # Whether the character's card gives a birthday. A birthday mention scores only then.
    return zodiac.folder_birthday(os.path.join(st.char_root, name)) is not None


def _mood_settle(st, uid, name, text="", reply="", decided=None):
    # decided is the decision model's answers for this reply, if it ran; a missing affinity step keeps the keyword rules.
    now = time.time()
    state = mood.on_exchange(mood.load(st.store.mood_get(uid, name), now), now, _lite_allowance(st), text, reply,
                             birthday=_has_birthday(st, name), decided=(decided or {}).get("affinity"))
    # With relationships on, mood drifts a little toward the relationship's affection, one way only.
    if st.store.get_setting("attitude_enabled") == "1" and st.store.attitude_get(uid, name):
        state = mood.link_to(state, attitude.load(st.store.attitude_get(uid, name))["affection"])
    st.store.mood_save(uid, name, state)


# Reads the user's message for attitude events and puts the relationship block in the prompt for the reply. The
# scores are saved only once the reply is in, by _att_settle.
def _att_multipliers(st, name):
    values = relationship.read(os.path.join(st.char_root, name))
    return relationship.multiplier(values["trust"]), relationship.multiplier(values["affection"])


def _set_attitude_stable(slot, text):
    # The relationship level and tone sit in the system prompt, which is rebuilt only when the text changes.
    if slot.engine.attitude_stable != text:
        slot.engine.attitude_stable = text
        slot.engine._build_system_prompt()


def _att_start(st, uid, name, slot, text):
    trust_mult, affection_mult = _att_multipliers(st, name)
    state, result = attitude.apply(attitude.load(st.store.attitude_get(uid, name)), text,
                                   affection_multiplier=affection_mult, trust_multiplier=trust_mult,
                                   birthday=_has_birthday(st, name))
    # Nothing of the relationship sits in the cached system prompt any more. The level, the flags that move in ordinary
    # talk and what changed this turn all go with the newest message, after the history.
    _set_attitude_stable(slot, "")
    notes = attitude.describe_notes(state, result)
    slot.engine.attitude_text = ("\n\n" + notes) if notes else ""


# Applies the same message to the stored scores after a reply. It loads the row again, as _mood_settle does.
def _att_settle(st, uid, name, text, reply="", decided=None):
    # decided is the decision model's answers for this reply, if it ran; without both steps the keyword rules decide.
    trust_mult, affection_mult = _att_multipliers(st, name)
    state, _result = attitude.apply(attitude.load(st.store.attitude_get(uid, name)), text,
                                    affection_multiplier=affection_mult, trust_multiplier=trust_mult,
                                    char_text=reply, birthday=_has_birthday(st, name),
                                    decided=(decided or {}).get("attitude"))
    st.store.attitude_save(uid, name, attitude.to_row(state))


# What the settings page gets for a character's relationship. Shared by the read and the admin edit.
def _attitude_view(enabled, state, rel=None):
    out = {"enabled": bool(enabled), "level": state["level"], "affection": round(state["affection"]),
           "trust": round(state["trust"]), "tone": attitude.TONE[state["level"]]}
    if rel is not None:
        out["relationship"] = rel
    return out


# What the settings page gets for a character's mood. Shared by the read and the admin edit.
def _mood_view(enabled, state):
    energy, affinity = round(state["energy"]), round(state["affinity"])
    return {"enabled": bool(enabled), "emotion": state["emotion"], "energy": energy,
            "energy_band": mood.energy_band(energy), "affinity": affinity,
            "affinity_band": mood.affinity_band(affinity), "tone": mood.TONE[state["emotion"]]}


# Every stored character moves to now. A lonely one that has not reached out since its last message sends a check-in,
# through the same path as a scheduled one, and that silence is then marked as reached.
def _mood_tick(st):
    if st.store.get_setting("mood_enabled") != "1":
        return
    for row in st.store.mood_rows():
        uid, name = row["user_id"], row["character"]
        now = time.time()
        state = mood.advance(mood.load(row, now), now)
        if not mood.outreach_due(state, now):
            st.store.mood_save(uid, name, state)
            continue
        try:
            sent = _fire_checkin(st, uid, name)
        except Exception as err:   # one character's check-in must not stop the others
            sent = False
            log(f"lonely check-in for {name} (user {uid}) failed: {err}")
        if sent:
            log(f"lonely check-in sent: {name} for user {uid}")
            # Read the row again: the chat may have moved on while the check-in was written.
            now = time.time()
            fresh = mood.advance(mood.load(st.store.mood_get(uid, name), now), now)
            st.store.mood_save(uid, name, mood.on_outreach(fresh, now))


# Makes one scheduled check-in for an account's character, in the same chat its turns use. Skipped when the
# account is disabled, has no password change yet, or is over its request cap or token budget. Returns True
# when the message was saved and marked unread.
def _fire_checkin(st, uid, name):
    user = st.store.get_user(uid)
    if user is None or user["disabled"] or user["must_change"]:
        return False
    used = st.store.usage_today(uid)["requests"]
    if used >= _effective_cap(st, user):
        log(f"check-in for {name} (user {uid}) skipped: daily request cap reached")
        return False
    if _budget_block(st, user):
        log(f"check-in for {name} (user {uid}) skipped: token budget used up")
        return False
    slot = _slot(st, user, name, False)
    if not slot.lock.acquire(timeout=120):
        return False   # a reply has held the chat for two minutes: leave this check-in out
    try:
        slot.engine.checkin()
    finally:
        slot.lock.release()
    st.store.checkin_add_unread(uid, name)
    return True


def _budget_block(st, user):
    # Why a turn must wait, or None: a window whose tokens are already at or over its budget blocks.
    for b in _budget_status(st, user):
        if b["budget"] is not None and b["used"] >= b["budget"]:
            # Prepaid credits: drain one token instead of blocking, when a balance exists.
            if st.store.credit_balance(user["id"]) > 0:
                st.store.adjust_credit(user["id"], -1)
                st.store.audit("credit_drain", user["username"], None, f"{b['kind']} budget")
                return None
            return (f"Your {b['kind']} token budget is used up ({b['used']:,} of {b['budget']:,} tokens). "
                    f"It {b['reset']}.")
    return None


def _count_system_call(st, model):
    # A model call the server makes for no one's chat (auto profiles, card drafts, the profile writer). It is recorded
    # under the system account, so the stats total includes it, but it is billed to no user's quota. It still takes a
    # slot under the per-minute limit.
    st.store.add_system_usage(requests=1, provider=provider_of(model), model=model)
    with st.rpm_lock:
        _minute_slots(st, model).append(time.time())


def _usage_sink(st, uid):
    # Records one DeepSeek call for this account: its tokens, the cached and output split, and its seconds.
    # Only chat engines are wrapped with it (see the Engine call in _slot).
    def sink(model, figures, seconds):
        st.store.add_usage(uid, tokens=figures["tokens"], provider="deepseek", model=model,
                           input_tokens=figures["input_tokens"], cached_tokens=figures["cached_tokens"],
                           output_tokens=figures["output_tokens"], seconds=seconds)
    return sink


def _system_sink(st):
    # The same as _usage_sink for calls that belong to no account: recorded under the system account, billed to nobody.
    def sink(model, figures, seconds):
        st.store.add_system_usage(tokens=figures["tokens"], provider="deepseek", model=model,
                                  input_tokens=figures["input_tokens"], cached_tokens=figures["cached_tokens"],
                                  output_tokens=figures["output_tokens"], seconds=seconds)
    return sink


MEDIA_TYPES = {".webp": "image/webp", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".gif": "image/gif", ".mp4": "video/mp4", ".webm": "video/webm"}


def _media_for(path):
    # The content type for a stored picture or background video. A GIF must be served as image/gif or the
    # browser shows one frame; a video must be its own type or it will not play.
    return MEDIA_TYPES.get(os.path.splitext(path)[1].lower(), "application/octet-stream")


def _has_account_page(user):
    # Every account gets a profile page except the built-in 'admin'. That one is the fallback creator for
    # character folders from before creators were recorded, and it is the name any admin edits as, so a
    # page for it would describe nobody and would draw every older character to one place.
    if user is None or user["disabled"]:
        return False
    return str(user["username"]).lower() != ADMIN_NAME.lower()


def _creator_linkable(st, creator):
    # The creator handle links when that account has a profile page to open.
    return _has_account_page(st.store.find_user(creator))


def _card_for(st, folder):
    # What the home page shows for a character. Never the character.md text.
    prof = profiles.read_profile(os.path.join(st.char_root, folder))
    name = display_for(folder)
    creator = editor.creator_of(os.path.join(st.char_root, folder))
    rel = relationship.labels(os.path.join(st.char_root, folder))
    return {"name": name, "headline": prof["headline"] if prof else "", "info": prof["info"] if prof else "",
            "tags": prof["tags"] if prof else [], "has_profile": prof is not None,
            "relationship": rel,
            "pending": folder in st.profiles.pending(), "has_icon": _has_icon(st.char_root, name),
            "has_background": _has_background(st.char_root, name), "backgrounds": editor.background_ids(st.char_root, name), "default_backgrounds": _default_art(),
            "background_meta": editor.background_meta(st.char_root, name),
            "music": music.character_tracks(st.char_root, name),
            "color": colour_of(st.char_root, folder) or NEUTRAL_HEX,
            "birthday": _birthday_summary(st.char_root, folder),
            "creator": creator, "creator_profile": _creator_linkable(st, creator)}


def _account_files(st, uid):
    avatar = account_profiles.avatar_path(st.data_dir, uid)
    background = account_profiles.background_path(st.data_dir, uid)
    video = account_profiles.background_video_path(st.data_dir, uid)
    return avatar, background, video


def _account_profile_meta(st, uid):
    profile = account_profiles.read(st.data_dir, uid)
    avatar, background, video = _account_files(st, uid)
    poster = account_profiles.background_poster_path(st.data_dir, uid)
    return {"description": profile["description"], "likes_visible": profile["likes_visible"],
            "has_avatar": avatar is not None, "has_background": (background or video) is not None,
            "background_video": video is not None,
            "avatar_version": account_profiles.version(avatar),
            "background_version": account_profiles.version(background or video),
            "poster_version": account_profiles.version(poster)}


def _created_cards(st, viewer, username):
    solo, _ = scan_characters(st.char_root)
    favs = st.store.favourites_of(viewer["id"])
    totals = st.store.char_message_totals()
    stars = st.store.favourite_counts()
    popular = _popular_set(totals)
    out = []
    for folder in solo:
        creator = editor.creator_of(os.path.join(st.char_root, folder))
        if creator.lower() != username.lower():
            continue
        card = _card_for(st, folder)
        card["favourite"] = card["name"] in favs
        card["stars"] = stars.get(card["name"], 0)
        card["messages"] = totals.get(card["name"], 0)
        card["popular"] = card["name"] in popular
        out.append(card)
    return out


def _liked_cards(st, viewer, uid):
    solo, _ = scan_characters(st.char_root)
    by_name = {display_for(folder): folder for folder in solo}
    favs = st.store.favourites_of(viewer["id"])
    totals = st.store.char_message_totals()
    stars = st.store.favourite_counts()
    popular = _popular_set(totals)
    out = []
    for name in sorted(st.store.favourites_of(uid)):
        folder = by_name.get(name)
        if folder is None:
            continue   # the character was deleted after it was starred
        card = _card_for(st, folder)
        card["favourite"] = name in favs
        card["stars"] = stars.get(name, 0)
        card["messages"] = totals.get(name, 0)
        card["popular"] = name in popular
        out.append(card)
    return out


def _account_target(st, username):
    target = st.store.find_user(username)
    if not _has_account_page(target):
        raise HTTPException(404, "This account does not have a profile page.")
    return target


def _account_view(st, viewer, target):
    is_self = viewer["id"] == target["id"]
    view = {"username": target["username"], "created_at": target["created_at"],
            "is_self": is_self, "characters": _created_cards(st, viewer, target["username"]),
            **_account_profile_meta(st, target["id"]),
            "music": music.account_tracks(account_profiles.root_for(st.data_dir, target["id"]), target["username"])}
    # Liked characters are private unless the account turns sharing on. The owner always sees their own.
    view["liked"] = _liked_cards(st, viewer, target["id"]) if (is_self or view["likes_visible"]) else None
    return view


def _known_tags(st):
    # Tags on solo characters, most used first. Passed to the writer so it reuses them.
    solo, _ = scan_characters(st.char_root)
    return [t["name"] for t in profiles.tag_counts(st.char_root, solo)]


def _queue_missing_profiles(st, user, folders):
    # Ask the background writer for characters that have no profile yet. Skipped when this user is over a cap.
    missing = [f for f in folders if profiles.read_profile(os.path.join(st.char_root, f)) is None]
    if not missing:
        return
    try:
        _check_caps(st, user)
    except HTTPException:
        return
    st.profiles.want(missing, user["id"])


def _check_caps(st, user):
    # Pre-turn check. Group turns can overshoot a little: each member is one call.
    # A DeepSeek account (its saved model is DeepSeek) is checked against the DeepSeek caps; every other account
    # against the Gemini caps, which are unchanged. Each is counted by the provider the call actually used.
    ds = _deepseek_chosen(st, user)
    used = st.store.user_requests_today(user["id"], ds)
    cap = _effective_cap(st, user, ds)
    if used >= cap:
        # Prepaid credits: drain one token instead of blocking, when a balance exists.
        if st.store.credit_balance(user["id"]) > 0:
            st.store.adjust_credit(user["id"], -1)
            st.store.audit("credit_drain", user["username"], None, "daily cap")
        else:
            raise HTTPException(429, {"code": "cap_reached",
                                      "message": f"Daily request cap reached ({used}/{cap}). "
                                                 "It resets at midnight Pacific."})
    blocked = _budget_block(st, user)
    if blocked:
        raise HTTPException(429, {"code": "budget_reached", "message": blocked})
    if st.store.global_requests_by(ds) >= int(st.store.get_setting("deepseek_global_daily_cap" if ds else "global_daily_cap")):
        raise HTTPException(429, {"code": "global_cap",
                                  "message": "The server's daily budget is used up for today."})
    limit = int(st.store.get_setting("deepseek_rpm_limit" if ds else "rpm_limit"))
    slots = st.rpm_ds if ds else st.rpm
    now = time.time()
    with st.rpm_lock:
        while slots and now - slots[0] > 60:
            slots.popleft()
        busy = len(slots) >= limit
    if busy:
        raise HTTPException(429, {"code": "busy",
                                  "message": "Too many requests right now. Wait a few seconds."})


def _admin_sandbox_root(st, name, uid):
    # The sandbox folder one account has for one solo character. Admin views use this; nothing is created.
    folder, is_group = _resolve_profile(st, name)
    if is_group:
        raise HTTPException(404, "Groups have no sandbox.")
    if st.store.get_user(uid) is None:
        raise HTTPException(404, "Unknown account.")
    return sandbox.root_for(os.path.join(st.data_dir, "users", str(uid), folder))


def _resolve_profile(st, name, user=None):
    # Client names are display names; the folder name is the ID used on disk and in the engine.
    # An account's own group is matched by its name and resolves to its group ID (grp-...).
    name = folder_for(str(name))
    solo, groups = scan_characters(st.char_root)
    if name in groups:
        return name, True
    if name in solo:
        return name, False
    if user is not None:
        # A novel is named by its nvl- ID, which is its folder too.
        if novels.is_novel(name) and novels.get(st.data_dir, user["id"], name) is not None:
            return name, True
        own = private_groups.find_by_key(st.data_dir, user["id"], name, folder_for)
        if own is not None:
            return own["id"], True
    raise HTTPException(404, "Unknown character.")


def _label(st, user, name):
    # The name a person sees: a private group's own name, else the character's display name.
    if name.startswith(private_groups.PREFIX):
        item = private_groups.get(st.data_dir, user["id"], name)
        if item is not None:
            return item["name"]
    if novels.is_novel(name):
        item = novels.get(st.data_dir, user["id"], name)
        if item is not None:
            return item["name"]
    return display_for(name)


# The card text of one solo character, as a novel's narrator reads it. Empty when the folder has none.
def _card_text(st, folder):
    try:
        with open(os.path.join(st.char_root, folder, "character.md"), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def _worlds_path(st, uid):
    return os.path.join(st.data_dir, "users", str(uid), worlds.FILE)


def _scenarios_path(st, uid):
    return os.path.join(st.data_dir, "users", str(uid), scenarios.FILE)


# The world and tension mode a chat uses, applied on every request so a change takes effect on the next message.
# A novel keeps its world on the novel itself; any other chat uses its own preference, which may be the account default.
def _apply_chat_settings(st, user, name, engine):
    uid = user["id"]
    if novels.is_novel(name):
        item = novels.get(st.data_dir, uid, name)
        choice = item["world"] if item else None
    else:
        choice = st.store.get_pref(uid, "world:" + name) or None
    store = worlds.load(_worlds_path(st, uid))
    engine.set_world(worlds.prompt_block(worlds.world_for(store, choice or None)))
    mode = st.store.get_pref(uid, "tension:" + name) or tensions.DEFAULT_MODE
    engine.tension_mode = mode if mode in tensions.MODES else tensions.DEFAULT_MODE


SWITCHES = ("memory_enabled", "palace_enabled", "episodes_enabled", "dreams_enabled", "mood_enabled", "attitude_enabled",
            "event_memory_enabled", "memory_policy_enabled", "dreams_in_novels", "offscreen_enabled", "credits_auto_accept",
            "minigames_enabled")


def _apply_switches(st, engine):
    # Read per request, so an admin change takes effect on the next message.
    engine.memory_enabled = st.store.get_setting("memory_enabled") == "1"
    engine.palace_enabled = st.store.get_setting("palace_enabled") == "1"
    engine.episodes_enabled = st.store.get_setting("episodes_enabled") == "1"
    engine.event_memory_enabled = st.store.get_setting("event_memory_enabled") == "1"
    engine.policy_enabled = st.store.get_setting("memory_policy_enabled") == "1"


def _slot(st, user, name, is_group):
    persona = _persona_for(st, user)
    thinking = _thinking_on(st, user)
    chosen = st.store.get_pref(user["id"], "model") or ""
    reasoning = _reasoning_for(st, user, chosen)
    reasoning_levels = _reasoning_levels(st, user, chosen)
    key = (user["id"], name, persona, thinking, reasoning)
    with st.slots_lock:
        slot = st.slots.get(key)
    if slot is not None:
        slot.engine.reasoning = reasoning
        slot.engine.reasoning_levels = reasoning_levels
        _apply_switches(st, slot.engine)
        _apply_chat_settings(st, user, name, slot.engine)
        return slot
    uid = user["id"]
    state_root = os.path.join(st.data_dir, "users", str(uid), name)
    # A branch chat loads from its own folder; the main chat is the account folder itself.
    state_dir = branches.active_dir(state_root)
    os.makedirs(state_dir, exist_ok=True)

    def on_request(model=None):
        st.store.add_usage(uid, requests=1, provider=provider_of(model), model=model)
        with st.rpm_lock:
            _minute_slots(st, model).append(time.time())

    def on_tokens(n, model=None, detail=None):
        # detail carries the input/cached/output split and the turn's seconds, when the provider reports them.
        # DeepSeek calls are already counted call by call (_usage_sink), so a turn is not added a second time.
        if provider_of(model) != "deepseek":
            st.store.add_usage(uid, tokens=n, provider=provider_of(model), model=model, **(detail or {}))
        return (st.store.usage_today(uid)["tokens"], TOKEN_DISPLAY_LIMIT)

    engine = Engine(llm_backends.with_usage(st.client, _usage_sink(st, uid)), name, _persona_dir(st, user, persona),
                    log=lambda m: None, state_dir=state_dir,
                    on_request=on_request, on_tokens=on_tokens, allow_root_user=False,
                    member_memory=False, persist_config=False)
    _apply_switches(st, engine)
    # Each account has its own palace per character or group; the first chat copies the starting one, if there is one.
    engine.palace_dir = os.path.join(st.data_dir, "users", str(uid), name)
    palace.copy_starting(os.path.join(st.char_root, name), engine.palace_dir)
    engine.extra_models = _extra_models(st)
    engine.discover_models()
    engine.extra_models = [m for m in engine.extra_models if _model_allowed(st, user, m)]
    engine.thinking = thinking
    engine.reasoning = reasoning
    engine.reasoning_levels = reasoning_levels
    engine.window_override = None if _deepseek_chosen(st, user) else _pref_int(st.store.get_pref(uid, "window"))
    # Solo chats quench only once the account turns it on. Group chats are quenched by default; an account that has
    # switched it off (stored as "0") keeps it off everywhere.
    quench_pref = st.store.get_pref(uid, "quench")
    engine.quench_enabled = quench_pref == "1" or (quench_pref is None and _is_group_chat(st, name))
    # Clipping is on unless the account has switched it off.
    engine.clip_enabled = st.store.get_pref(uid, "clip") != "0"
    engine.temperature_override = _pref_float(st.store.get_pref(uid, "temp:" + name))
    engine.reply_length_override = _reply_target(st, uid)
    if chosen and (chosen in engine.fallback_models or chosen in engine.extra_models):
        engine.pin_model(chosen)   # a saved model choice applies to every chat until changed
    engine.load_profile()
    if name.startswith(private_groups.PREFIX):
        cfg = private_groups.get(st.data_dir, uid, name)
        if cfg is None:
            raise HTTPException(404, "Unknown group.")
        engine.apply_private_group(cfg["name"], cfg["members"], private_groups.get_notes(st.data_dir, uid, name))
    if novels.is_novel(name):
        cfg = novels.get(st.data_dir, uid, name)
        if cfg is None:
            raise HTTPException(404, "Unknown novel.")
        engine.apply_novel(cfg["name"], [(display_for(m), _card_text(st, m)) for m in cfg["members"]])
    _apply_chat_settings(st, user, name, engine)
    slot = Slot(engine, threading.Lock())
    with st.slots_lock:
        return st.slots.setdefault(key, slot)


def _drop_slot(st, user, name):
    # After a failed or interrupted turn, reload from disk so memory never holds half a turn.
    with st.slots_lock:
        for k in [k for k in st.slots if k[0] == user["id"] and k[1] == name]:
            st.slots.pop(k, None)


PROVIDER_KEYS = PROVIDER_ALL   # the same list; each provider uses its own API key


def provider_of(model):
    # Which provider a model call used, from the model name's prefix (deepseek:, local:, claude:); else Gemini.
    for prefix, name in llm_backends.PREFIXES.items():
        if model and str(model).startswith(prefix):
            return name
    return "gemini"


def _character_stats(st):
    # Totals per character and per group across every account, from each account's saved history and memory
    # bank. The terminal's own history in the shared character folders is not included.
    chars, groups = {}, {}
    users_root = os.path.join(st.data_dir, "users")
    if not os.path.isdir(users_root):
        return [], []
    for uid in sorted(os.listdir(users_root)):
        udir = os.path.join(users_root, uid)
        if not os.path.isdir(udir):
            continue
        for name in os.listdir(udir):
            cdir = os.path.join(udir, name)
            base = os.path.join(st.char_root, name)
            if not os.path.isdir(cdir) or not os.path.isdir(base):
                continue
            is_group = os.path.exists(os.path.join(base, "group_config.json"))
            if not is_group and not os.path.exists(os.path.join(base, "character.md")):
                continue
            bucket = groups if is_group else chars
            row = bucket.setdefault(name, {"name": name, "accounts": 0, "messages": 0, "history_tokens": 0,
                                           "memory_tokens": 0, "last_memory": 0.0, "breakdown": {}})
            row["accounts"] += 1
            hist_path = os.path.join(cdir, "memory.json")
            if os.path.exists(hist_path):
                try:
                    with open(hist_path, encoding="utf-8") as f:
                        history = json.load(f)
                except (OSError, ValueError):
                    history = []
                for e in history if isinstance(history, list) else []:
                    if not isinstance(e, dict):
                        continue
                    toks = Engine.estimate_tokens(str(e.get("text") or ""))
                    row["messages"] += 1
                    row["history_tokens"] += toks
                    if is_group:
                        who = str(e.get("speaker") or e.get("role") or "unknown")
                        part = row["breakdown"].setdefault(who, {"messages": 0, "tokens": 0})
                        part["messages"] += 1
                        part["tokens"] += toks
            mem_path = os.path.join(cdir, "memory.md")
            if os.path.exists(mem_path):
                try:
                    with open(mem_path, encoding="utf-8", errors="replace") as f:
                        row["memory_tokens"] += Engine.estimate_tokens(f.read())
                    row["last_memory"] = max(row["last_memory"], os.path.getmtime(mem_path))
                except OSError:
                    pass

    def stamp(ts):
        return time.strftime("%d/%m/%y %H:%M", time.localtime(ts)) if ts else "N/A"

    out_chars = [{"name": display_for(r["name"]), "accounts": r["accounts"], "messages": r["messages"],
                  "history_tokens": r["history_tokens"], "memory_tokens": r["memory_tokens"],
                  "last_memory": stamp(r["last_memory"])} for r in chars.values()]
    out_groups = []
    for r in groups.values():
        members = []
        try:
            with open(os.path.join(st.char_root, r["name"], "group_config.json"), encoding="utf-8") as f:
                members = json.load(f).get("members", [])
        except (OSError, ValueError, AttributeError):
            pass
        breakdown = [{"speaker": display_for(m), **r["breakdown"].get(m, {"messages": 0, "tokens": 0})} for m in members]
        breakdown += [{"speaker": display_for(w), **p} for w, p in r["breakdown"].items() if w not in members]
        out_groups.append({"name": display_for(r["name"]), "accounts": r["accounts"], "members": [display_for(m) for m in members],
                           "messages": r["messages"], "history_tokens": r["history_tokens"],
                           "memory_tokens": r["memory_tokens"], "last_memory": stamp(r["last_memory"]),
                           "breakdown": breakdown})
    out_chars.sort(key=lambda r: -r["messages"])
    out_groups.sort(key=lambda r: -r["messages"])
    return out_chars, out_groups


def _history(engine):
    # Speaker labels match the live view: 'you', the character (solo), or the member name (group).
    # Stored reasoning is returned too, so a reload shows the same thinking panel as the live turn.
    out = []
    for e in engine.full_history:
        role = e.get("role")
        if e.get("game"):
            speaker = engine.character_name   # a mini-game line: saved as narration, shown as the character
        elif e.get("speaker") == "narrator":
            speaker = "Narrator"
        elif role == "user":
            speaker = engine.user_display_name
        else:
            speaker = display_for(e["speaker"]) if e.get("speaker") else engine.character_name
        item = {"speaker": speaker, "role": role, "text": engine.restore(e.get("text", ""))}
        if e.get("thinking"):
            item["thinking"] = e["thinking"]
        if e.get("emotion"):
            item["emotion"] = e["emotion"]
        if e.get("game"):
            item["game"] = True
        if e.get("scheduled"):
            item["scheduled"] = True   # a check-in the character sent on its own schedule
        if e.get("role") == "user" and e.get("speaker") != "narrator":
            variants = e.get("variants") or []
            item["variant"] = {"index": int(e.get("variant", len(variants) - 1)) + 1 if variants else 1,
                               "count": max(len(variants), 1), "limit": MAX_REGENERATIONS}
        if e.get("ts"):
            item["time"] = e["ts"]
        out.append(item)
    return out


# The last page of a saved chat, with the absolute position of its first line. A limit of zero keeps
# the whole history for older clients; the page is capped so one request cannot pull an unbounded list.
def _history_page(messages, limit):
    if limit <= 0:
        return {"messages": messages}
    keep = min(max(limit, 1), HISTORY_PAGE_MAX)
    start = max(0, len(messages) - keep)
    return {"messages": messages[start:], "start": start, "total": len(messages), "has_more": start > 0}


def _read_body(body):
    if not isinstance(body, dict):
        raise HTTPException(400, "Expected a JSON object.")
    return body


def _flag(value, default):
    # A yes/no value from the page: a real boolean, or the words "true", "1", "yes" and "on". Anything else is the default.
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "on")
    return default


_ip_fails = collections.OrderedDict()   # address -> the times of its recent failed sign-ins
_ip_fails_lock = threading.Lock()


def _ip_limited(ip):
    # True when this address has failed too often in the window. Old entries are dropped as they are read.
    now = time.time()
    with _ip_fails_lock:
        times = [t for t in _ip_fails.get(ip, []) if t > now - IP_WINDOW_SECONDS]
        if times:
            _ip_fails[ip] = times
        else:
            _ip_fails.pop(ip, None)
        return len(times) >= IP_WINDOW_FAILS


def _ip_note_fail(ip):
    now = time.time()
    with _ip_fails_lock:
        times = [t for t in _ip_fails.get(ip, []) if t > now - IP_WINDOW_SECONDS]
        times.append(now)
        _ip_fails[ip] = times
        _ip_fails.move_to_end(ip)
        while len(_ip_fails) > IP_TABLE_MAX:
            _ip_fails.popitem(last=False)


def _password_too_long(password):
    return len(password) > MAX_NEW_PASSWORD


SSE_HEADERS = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
_END = object()


def _sse(event, data):
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _undo_now(st, user, name, is_group):
    slot = _slot(st, user, name, is_group)
    with slot.lock:
        if not slot.engine.undo():
            raise HTTPException(400, "Nothing to undo.")
        return {"messages": _history(slot.engine)}


def _swipe_now(st, user, name, is_group, delta):
    slot = _slot(st, user, name, is_group)
    with slot.lock:
        if not slot.engine.swipe(delta):
            raise HTTPException(400, "No other reply to show.")
        return {"messages": _history(slot.engine)}


def _memory_files(st, user, name):
    # This account's memory bank and pinned facts, in the folder of the branch that is open.
    state_dir = branches.active_dir(os.path.join(st.data_dir, "users", str(user["id"]), name))
    return os.path.join(state_dir, "memory.md"), os.path.join(state_dir, "pinned.md")


def _read_or_empty(path):
    if not os.path.exists(path):
        return ""
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def _write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def _summary_path(st, user, name):
    return os.path.join(branches.active_dir(os.path.join(st.data_dir, "users", str(user["id"]), name)), "summary.json")


def _read_summary(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return ""
    return str(data.get("text") or "") if isinstance(data, dict) else ""


def _write_summary(path, text):
    # Edit the summary text only; keep the count of messages it covers.
    covered = 0
    try:
        with open(path, encoding="utf-8") as f:
            covered = max(0, int(json.load(f).get("covered", 0)))
    except (OSError, ValueError, TypeError, AttributeError):
        covered = 0
    _write_text(path, json.dumps({"text": text, "covered": covered}, ensure_ascii=False, indent=2))


def _bible_path(st, user, name):
    # The story bible lives beside memory.md, in the folder of the branch that is open.
    return os.path.join(branches.active_dir(os.path.join(st.data_dir, "users", str(user["id"]), name)), story_bible.FILE)


def _bible_view(st, user, name):
    # The page's whole view of one story bible: the last generation, the account's switch and whether the
    # character's own dreams are on, so the page can say when the next rebuild happens.
    row = st.store.dream_get(user["id"], name)
    dream_switch = "dreams_in_novels" if novels.is_novel(name) else "dreams_enabled"
    return {"bible": _read_json_file(_bible_path(st, user, name)),
            "on": st.store.get_pref(user["id"], "story_bible") == "1",
            "dream_on": bool(row and row["enabled"]) and st.store.get_setting(dream_switch) == "1"}


def _pref_int(value):
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _pref_float(value):
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _reply_bounds(store):
    # The admin's site-wide range for the reply length target, in tokens.
    return int(store.get_setting("reply_min_tokens")), int(store.get_setting("reply_max_tokens"))


# The reply length an account gets until it picks one. Users can still set any value in the admin's range.
DEFAULT_REPLY_TOKENS = 160


def _reply_target(st, uid):
    # This account's reply length target, kept inside the admin's range. An account that has not picked one gets
    # DEFAULT_REPLY_TOKENS, also kept inside the range.
    lo, hi = _reply_bounds(st.store)
    raw = _pref_int(st.store.get_pref(uid, "reply_length"))
    if raw is None:
        raw = DEFAULT_REPLY_TOKENS
    return max(lo, min(hi, raw))


# True when the account's saved model is a DeepSeek one. DeepSeek reuses cached prompt tokens well, so the rolling window
# length is not set by the user for it: the setting is hidden and the stored value is not applied.
def _deepseek_chosen(st, user):
    return provider_of(st.store.get_pref(user["id"], "model") or "") == "deepseek"


def _chat_settings_payload(st, user, name, is_group):
    return {"character": _label(st, user, name), "is_group": bool(is_group),
            "temperature": _pref_float(st.store.get_pref(user["id"], "temp:" + name)),
            "temperature_default": GROUP_TEMPERATURE if is_group else SOLO_TEMPERATURE,
            "window": _pref_int(st.store.get_pref(user["id"], "window")),
            "window_hidden": _deepseek_chosen(st, user),
            "window_default": GROUP_WINDOW if is_group else SOLO_WINDOW,
            "window_defaults": {"solo": SOLO_WINDOW, "group": GROUP_WINDOW}}


def _export_text(messages, title, fmt, when):
    if fmt == "json":
        # A machine-readable copy: the same fields the chat view gets, plus where they came from.
        return json.dumps({"character": title, "exported": when, "messages": messages},
                          ensure_ascii=False, indent=2) + "\n"
    if fmt == "md":
        lines = [f"# {title}", "", f"Exported {when}", ""]
        for m in messages:
            stamp = f" - {m['time']}" if m.get("time") else ""
            lines += [f"**{m['speaker']}**{stamp}", "", m["text"], ""]
    else:
        lines = [title, f"Exported {when}", ""]
        for m in messages:
            stamp = f" ({m['time']})" if m.get("time") else ""
            lines += [f"{m['speaker']}{stamp}:", m["text"], ""]
    return "\n".join(lines) + "\n"


def _export_now(st, user, name, is_group, fmt):
    slot = _slot(st, user, name, is_group)
    with slot.lock:
        messages = _history(slot.engine)
    title, when = _label(st, user, name), time.strftime("%Y-%m-%d %H:%M")
    # EPUB and PDF come back as bytes; the text formats as str.
    if fmt == "epub":
        return exporting.epub_bytes(messages, title, when)
    if fmt == "pdf":
        return exporting.pdf_bytes(messages, title, when)
    return _export_text(messages, title, fmt, when)


# Memory saves that run after a reply, keyed by (user id, character). Each is an Event that is set when its save is
# done. A message on the same chat waits for it, and the save takes the chat's lock, so the two never overlap.
_SAVES_PENDING = {}
_SAVES_GUARD = threading.Lock()
SAVE_WAIT_SECONDS = 300


def _wait_for_save(uid, name):
    with _SAVES_GUARD:
        done = _SAVES_PENDING.get((uid, name))
    if done is not None:
        done.wait(timeout=SAVE_WAIT_SECONDS)


def _palace_due(pdir):
    # Counts this turn toward the Mind Palace check and says whether a check is due now. Off unless automatic entries
    # are on. Best-effort: a failure counts as not due.
    try:
        _, cfg = palace.load_all(pdir)
        return bool(cfg["auto"]["enabled"]) and palace_auto.due(pdir, cfg["auto"]["every"])
    except Exception as err:
        log(f"palace check schedule failed: {err}")
        return False


def _run_palace_check(name, user, engine, pdir):
    # The automatic Mind Palace check: a model call on the chat's cached prefix that may add or correct entries. Best-effort,
    # so a failure is logged and the chat carries on.
    try:
        summary = palace_auto.run(engine, pdir)
        if summary and (summary["added"] or summary["edited"]):
            log(f"palace for {name} (user {user['id']}): added {summary['added']!r}, "
                f"replaced {summary['replaced']!r}, edited {summary['edited']}")
    except Exception as err:
        log(f"palace check failed for {name}: {err}")


def _after_reply(st, user, name, slot, done, job):
    # Everything that runs after a reply has been sent, in order, on one thread that holds the chat's lock. The next
    # message on the chat waits for it (_wait_for_save). job says what is due: the affection, trust and mood steps of the
    # exchange, a Mind Palace check, and a memory save. The steps are decided by the decision model when it is set up,
    # else by the keyword rules, and they are saved before the palace check and the save read the chat.
    try:
        with slot.lock:
            if job["mood"] or job["att"]:
                slot.engine.decide_steps()
            if job["mood"]:
                _mood_settle(st, user["id"], name, job["processed"], reply=job["reply"], decided=slot.engine.last_decisions)
            if job["att"]:
                _att_settle(st, user["id"], name, job["processed"], reply=job["reply"], decided=slot.engine.last_decisions)
            if job["palace"]:
                _run_palace_check(name, user, slot.engine, job["palace"])
            if job["memory"] and st.store.usage_today(user["id"])["requests"] < _effective_cap(st, user):
                slot.engine.update_memory_bank()
    except Exception as err:  # best-effort: a failed step never fails the reply, which has already been sent
        log(f"after-reply work failed for {name} (user {user['id']}): {err}")
    finally:
        with _SAVES_GUARD:
            if _SAVES_PENDING.get((user["id"], name)) is done:
                del _SAVES_PENDING[(user["id"], name)]
        done.set()


def _run_turn(st, user, name, slot, message, regen=False, call=False, today=""):
    # today is the user's local date (YYYY-MM-DD) from the browser or terminal, for the character's birthday.
    # Run one turn on a worker thread and yield SSE events.
    #
    # Gemini calls block, so they never run on the event loop. Events, in order:
    # delta* (streamed text, speaker + text so far), then done (final replies) or error,
    # then usage, then the stream ends. The turn is saved on the server even if the
    # browser disconnects mid-stream.
    events = queue.Queue()

    def on_delta(speaker, text):
        events.put(("delta", {"speaker": speaker, "text": slot.engine.restore(text)}))

    def on_think(speaker, text):
        events.put(("thinking", {"speaker": speaker, "text": text}))

    def worker():
        try:
            _wait_for_save(user["id"], name)
            with slot.lock:
                # re-check under the lock: two requests can pass the pre-check together
                cap = _effective_cap(st, user)
                if st.store.usage_today(user["id"])["requests"] >= cap:
                    events.put(("error", {"code": "cap_reached",
                                          "message": f"Daily request cap reached ({cap}). "
                                                     "It resets at midnight Pacific."}))
                    return
                blocked = _budget_block(st, user)   # re-checked under the lock, like the request cap
                if blocked:
                    events.put(("error", {"code": "budget_reached", "message": blocked}))
                    return
                if regen and slot.engine.regen_count() >= MAX_REGENERATIONS:
                    events.put(("error", {"code": "regen_limit",
                                          "message": f"This message already has {MAX_REGENERATIONS} regenerations, "
                                                       "the most allowed. Send a new message to carry on."}))
                    return
                if regen:
                    text = slot.engine.begin_regenerate()
                    if text is None:
                        events.put(("error", {"code": "nothing", "message": "There is no reply to regenerate yet."}))
                        return
                try:
                    started = time.time()
                    processed = text if regen else slot.engine.prepare_input(message)
                    mood_on = st.store.get_setting("mood_enabled") == "1" and not slot.engine.is_group
                    if not mood_on:
                        slot.engine.mood_text = ""   # an admin switch off clears the state from the prompt at once
                        _set_mood_stable(slot, "")
                    elif not regen:
                        _mood_start(st, user["id"], name, slot)
                    att_on = st.store.get_setting("attitude_enabled") == "1" and not slot.engine.is_group
                    if not att_on:
                        slot.engine.attitude_text = ""
                        _set_attitude_stable(slot, "")
                    elif not regen:
                        _att_start(st, user["id"], name, slot, processed)
                    off_on = st.store.get_setting("offscreen_enabled") == "1" and not slot.engine.is_group
                    if not off_on:
                        _set_offscreen(slot, "")
                    elif not regen:
                        _offscreen_start(st, user["id"], name, slot)
                    # The admin's decision model, if one is set, picks this chat's emotion and exchange steps (web/decision.py).
                    slot.engine.decision_model = st.store.get_setting("decision_model") or ""
                    slot.engine.decide_attitude = att_on
                    slot.engine.decide_mood = mood_on
                    slot.engine.birthday_possible = _has_birthday(st, name)
                    slot.engine.today_local = today or slot.engine.today_local
                    prof = profiles.read_profile(os.path.join(st.char_root, name))
                    slot.engine.decision_profile = (f"{prof.get('headline') or ''}\n{prof.get('info') or ''}".strip()[:800]
                                                    if prof else "")
                    slot.engine.call_mode = bool(call)
                    try:
                        result = slot.engine.send(processed, on_delta=on_delta, on_think=on_think)
                    finally:
                        slot.engine.call_mode = False
                    if regen and result.ok:
                        slot.engine.finish_regenerate()
                    model_used = result.replies[-1].model if result.replies else slot.engine.model_name
                    log(f"turn {name} for user {user['id']}: {time.time() - started:.1f}s, model {model_used}, ok {result.ok}")
                except Exception as err:
                    log(f"turn failed for user {user['id']} on {name}: {err}")
                    _drop_slot(st, user, name)
                    events.put(("error", {"code": "server",
                                          "message": "Something broke on the server. Your message was not saved."}))
                    return
                if not result.ok:
                    _drop_slot(st, user, name)
                    detail = (result.error or "no answer")[:200]
                    events.put(("error", {"code": "model_failed", "message": f"No model answered: {detail}"}))
                    return
                if result.replies and not regen:   # a new user message was accepted: count it for the character
                    _count_character_message(st, user, name)
                if result.replies and not regen and slot.engine.palace_enabled and slot.engine.palace_dir:
                    # Usage counts for the Mind Palace check. Bookkeeping only: a failed write never fails the reply.
                    try:
                        palace_audit.record_turn(slot.engine.palace_dir, slot.engine.palace_fired)
                    except Exception as err:
                        log(f"palace usage counts not saved for {name}: {err}")
                if result.replies:   # the user's message and each reply, for the stats page
                    st.store.add_usage(user["id"], messages=(0 if regen else 1) + len(result.replies),
                                       provider=provider_of(model_used), model=model_used)
                _check_budget_alerts(st, user)
                events.put(("usage", _usage_summary(st, user)))
                events.put(("done", {
                    "replies": [{"speaker": r.speaker, "color": r.color, "text": r.display, "model": r.model,
                                 "thinking": r.thinking, "emotion": r.emotion}
                                for r in result.replies],
                    "selected": result.selected,
                    "selector_note": result.selector_note,
                }))
                # The decision model's emotion for a one-to-one reply, after the reply is already on its way. It arrives
                # as its own event, and is saved to the chat before the next message is read. A failure leaves the
                # reply as it is.
                eng = slot.engine
                if result.replies and not eng.is_group and not eng.is_novel and eng.decision_active():
                    try:
                        found = eng.decide_emotion(regen)
                        if found.get("emotion"):
                            eng.apply_decisions(found, result)
                            eng.save()
                            events.put(("emotion", {"speaker": result.replies[-1].speaker,
                                                    "emotion": found["emotion"]}))
                    except Exception as err:
                        # The decision did not run: the model is marked down, so the next replies use their own emotion
                        # instruction and the keyword rules until it is tried again.
                        decision.STATE.failed(f"{eng.decision_model}: {err}")
                        log(f"emotion decision failed for {name}: {err}")
                # Automatic Mind Palace entries: on the user's frequency. A check that is due on a turn that also saves runs
                # just before that save, on the same cached prefix.
                pdir = slot.engine.palace_dir
                palace_now = False
                if (pdir and slot.engine.palace_enabled and result.replies and not regen
                        and st.store.usage_today(user["id"])["requests"] < _effective_cap(st, user)
                        and not _budget_block(st, user)):
                    palace_now = _palace_due(pdir)
                memory_now = bool(result.memory_due) and st.store.usage_today(user["id"])["requests"] < _effective_cap(st, user)
                scored = bool(result.replies) and not regen
                job = {"processed": processed, "reply": (result.replies[-1].text if result.replies else ""),
                       "mood": bool(mood_on and scored), "att": bool(att_on and scored),
                       "palace": pdir if palace_now else None, "memory": memory_now}
                if job["mood"] or job["att"] or job["palace"] or job["memory"]:
                    # One thread, started once the reply is sent, takes the chat's lock; the next message waits for it.
                    done = threading.Event()
                    with _SAVES_GUARD:
                        _SAVES_PENDING[(user["id"], name)] = done
                    threading.Thread(target=_after_reply, args=(st, user, name, slot, done, job), daemon=True).start()
        finally:
            events.put(_END)

    threading.Thread(target=worker, daemon=True).start()
    while True:
        try:
            item = events.get(timeout=15)
        except queue.Empty:
            # A comment keeps a quiet stream alive through proxies and phone radios while the model thinks.
            # The browser ignores blocks with no event, and the turn still saves if it disconnects.
            yield ": ping\n\n"
            continue
        if item is _END:
            return
        yield _sse(*item)


COMMAND_WORDS = {"/help", "/undo", "/back", "/model", "/save", "/verbose", "/exit", "/quit", "/quit-clear"}
COMMAND_HELP = (
    "**Commands**\n\n"
    "- `/undo` or `/back`: remove the last exchange\n"
    "- `/model`: show the current model and any pin\n"
    "- `/model <name>`: pin a model for this chat\n"
    "- `/model auto`: go back to the automatic fallback chain\n"
    "- `/save`: refresh this character's memory.md now\n"
    "- `/help`: this list\n\n"
    "`/verbose` only works in the terminal. `/exit`, `/quit` and `/quit-clear` do not close the web chat; use Log out to leave."
)


def _parse_command(message):
    # (word, arg) for a known command, or None. Unknown slash words go to the model as chat, as in the terminal.
    text = message.strip()
    if text.lower() in ("exit", "quit"):
        return "/" + text.lower(), ""
    if not text.startswith("/"):
        return None
    parts = text.split(None, 1)
    word = parts[0].lower()
    if word not in COMMAND_WORDS:
        return None
    return word, (parts[1].strip() if len(parts) > 1 else "")


def _run_command(st, user, name, is_group, word, arg):
    # Run a command against this user's engine. Commands other than /save make no model call.
    if word == "/help":
        return {"notice": COMMAND_HELP}
    if word in ("/exit", "/quit", "/quit-clear"):
        return {"notice": "The web chat stays open. Use Log out to leave. Your chat is saved after every reply."}
    if word == "/verbose":
        return {"notice": "Verbose prompt diagnostics are terminal-only."}
    slot = _slot(st, user, name, is_group)
    with slot.lock:
        eng = slot.engine
        if word == "/model":
            current = getattr(eng, "model_name", None) or "none yet"
            pinned = eng.pinned_model or "none (automatic fallback chain)"
            if not arg:
                return {"notice": f"Current model: {current}. Pinned: {pinned}.\n\nUsage: `/model <name>` or `/model auto`."}
            if arg.lower() in ("auto", "default", "reset", "off"):
                eng.clear_pin()
                return {"notice": "Model pin cleared. Using the automatic fallback chain."}
            chosen = eng.resolve_model_name(arg)
            if isinstance(chosen, list):
                return {"notice": f"'{arg}' matches more than one model: {', '.join(chosen)}. Be more specific."}
            if not chosen:
                return {"notice": "No model name given."}
            if not _model_allowed(st, user, chosen):
                return {"notice": f"Your tier can't use {chosen}. Ask an admin about a higher tier."}
            eng.pin_model(chosen)
            note = "" if chosen in eng.fallback_models else " It isn't in the discovered list, so the fallback chain takes over if it fails."
            return {"notice": f"Model pinned for this chat: {chosen}.{note}"}
        if word in ("/undo", "/back"):
            if eng.undo():
                return {"notice": "Undid the last exchange.", "reload": True}
            return {"notice": "Nothing to undo."}
        if word == "/save":
            if not eng.full_history:
                return {"notice": "No history to save yet."}
            if st.store.usage_today(user["id"])["requests"] >= _effective_cap(st, user):
                return {"notice": "Daily request cap reached, so memory.md was not refreshed."}
            if eng.palace_enabled and eng.palace_dir and _palace_due(eng.palace_dir):
                _run_palace_check(name, user, eng, eng.palace_dir)   # due checks run just before the save, as scheduled
            eng.update_memory_bank(reset_cycle=True)   # this command already holds the chat's lock (see above)
            _drop_slot(st, user, name)   # the next reply reloads the new memory.md
            return {"notice": "memory.md refreshed."}
    return {"notice": "Nothing to do."}


def _popular_set(totals):
    # Top 10% of characters by user-sent messages, counting only characters with at least one message.
    ranked = sorted((n for n in totals.values() if n > 0), reverse=True)
    if not ranked:
        return set()
    cutoff = ranked[max(1, math.ceil(len(ranked) * 0.1)) - 1]
    return {name for name, n in totals.items() if n > 0 and n >= cutoff}


def _members_of(st, user, name):
    # Solo folder, public group, or this account's private group: the solo characters whose counts it feeds.
    solo, groups = scan_characters(st.char_root)
    if name in solo:
        members = [name]
    elif name in groups:
        members = list(groups[name])
    else:
        members = []
        for item in private_groups.list_for(st.data_dir, user["id"]):
            if item["id"] == name:
                members = list(item["members"])
                break
    return [m for m in dict.fromkeys(members) if m in solo]


def _count_character_message(st, user, name):
    # Called once per accepted user message in a chat (not regenerations, memory saves or autofill).
    # A group message counts once for each member character.
    for member in _members_of(st, user, name):
        st.store.bump_char_message(display_for(member))


def _backfill_character_messages(st):
    # One-off: rebuild the counts from the user-sent entries already saved, for solo chats and every group.
    key = "char_messages_backfilled_v2"
    if st.store.get_setting(key) == "1":
        return
    solo, groups = scan_characters(st.char_root)
    root = os.path.join(st.data_dir, "users")
    totals = {}
    if os.path.isdir(root):
        for uid in os.listdir(root):
            try:
                private = private_groups.list_for(st.data_dir, int(uid))
            except ValueError:
                private = []
            jobs = [(f, [f]) for f in solo]
            jobs += [(g, list(m)) for g, m in groups.items()]
            jobs += [(item["id"], list(item["members"])) for item in private]
            for folder, members in jobs:
                try:
                    with open(os.path.join(root, uid, folder, "memory.json"), encoding="utf-8") as f:
                        data = json.load(f)
                except (OSError, ValueError):
                    continue
                if not isinstance(data, list):
                    continue
                n = sum(1 for it in data if isinstance(it, dict) and it.get("role") == "user" and it.get("text"))
                if not n:
                    continue
                for m in dict.fromkeys(members):
                    if m in solo:
                        totals[display_for(m)] = totals.get(display_for(m), 0) + n
    st.store.clear_char_messages()
    for name, n in totals.items():
        st.store.bump_char_message(name, n)
    st.store.set_setting(key, "1")


# Request bodies are read up to a limit before the app sees them. This is a plain ASGI wrapper rather than an http
# middleware, so a body sent without a length (chunked) is counted as it arrives, not only when it declares a size.
class BodyLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        if scope["path"].startswith("/api/login"):
            limit = LOGIN_BODY_MAX
        elif headers.get("content-type", "").lower().startswith("application/json"):
            limit = JSON_BODY_MAX
        else:
            return await self.app(scope, receive, send)
        try:
            declared = int(headers.get("content-length") or 0)
        except ValueError:
            return await _plain_reply(send, 400, "Bad content length.")
        if declared > limit:
            return await _plain_reply(send, 413, "The request is too large.")
        # Read the body up to the limit, then give the app the same body back.
        parts, total = [], 0
        while True:
            message = await receive()
            if message["type"] != "http.request":
                break
            chunk = message.get("body", b"")
            total += len(chunk)
            if total > limit:
                return await _plain_reply(send, 413, "The request is too large.")
            parts.append(chunk)
            if not message.get("more_body", False):
                break
        replay = [{"type": "http.request", "body": b"".join(parts), "more_body": False}]

        async def again():
            if replay:
                return replay.pop()
            return await receive()

        return await self.app(scope, again, send)


class StaticGzip:
    # Compresses text responses: the static scripts and styles, the HTML pages and the JSON API. The
    # middleware leaves streaming replies (text/event-stream), images, fonts and audio alone, so chat
    # replies still stream as they are written and media is never buffered or compressed twice.
    def __init__(self, app):
        self.gzip = GZipMiddleware(app, minimum_size=512)

    async def __call__(self, scope, receive, send):
        await self.gzip(scope, receive, send)


async def _plain_reply(send, status, text):
    body = json.dumps({"detail": text}).encode("utf-8")
    await send({"type": "http.response.start", "status": status, "headers": [
        (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode("ascii")),
        (b"cache-control", b"no-store"), (b"content-security-policy", CSP.encode("ascii")),
        (b"x-content-type-options", b"nosniff")]})
    await send({"type": "http.response.body", "body": body})


def make_app(client=None, data_dir=None, char_root=None):
    char_root = char_root or STATE_ROOT
    data_dir = data_dir or DATA_DIR
    os.chdir(char_root)  # engine paths (character folders, group configs) are relative
    if client is None:
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise RuntimeError("GEMINI_API_KEY is not set")
        client = genai.Client(api_key=key)

    store = Store(os.path.join(data_dir, "app.db"))
    store.ensure_admin()
    st = AppState(store, build_client(client, data_dir), data_dir, char_root)
    st.data_dir_ref = data_dir
    st.profile_gate = profiles.RateGate(profiles.PROFILE_RPM, reserve=profiles.PROFILE_RESERVE)   # shared by the background writer and Auto-fill
    st.profiles = profiles.ProfileWriter(char_root, llm_backends.with_usage(st.client, _system_sink(st)),
                                         gate=st.profile_gate, log=lambda m: print(m, flush=True))
    st.profiles.on_call = lambda uid, model: _count_system_call(st, model)
    st.profiles.tag_source = lambda: _known_tags(st)

    app = FastAPI(title="Miso Chat", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.rp = st
    app.mount("/static", StaticFiles(directory=os.path.join(HERE, "static")), name="static")

    # A body that is not valid JSON is the client's mistake, not a server error.
    @app.exception_handler(json.JSONDecodeError)
    async def _bad_json(request: Request, exc: json.JSONDecodeError):
        return JSONResponse({"detail": "The request was not valid JSON."}, status_code=400)

    @app.exception_handler(UnicodeDecodeError)
    async def _bad_text(request: Request, exc: UnicodeDecodeError):
        return JSONResponse({"detail": "The request text is not valid UTF-8."}, status_code=400)

    # Sign-in bodies and the page's JSON are small, so larger ones are refused. Uploads keep their own limits.
    app.add_middleware(BodyLimit)
    app.add_middleware(StaticGzip)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        # A game's uploaded files are served as they were received. If one of them is an SVG, its own
        # document policy must be the strict one, not the page's, or it could run a same-origin script.
        asset = request.url.path.startswith("/api/minigames/asset/")
        resp.headers["Content-Security-Policy"] = ASSET_CSP if asset else CSP
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["Permissions-Policy"] = "camera=(), microphone=(self), geolocation=(), payment=()"
        if COOKIE_SECURE:
            # Only over https: the browser then refuses plain http for this site. Set only when the site is served over https.
            resp.headers["Strict-Transport-Security"] = "max-age=31536000"
        if request.url.path.startswith("/static/fonts/"):
            # Fonts change only with a release; a week keeps revalidation off the hot path.
            resp.headers["Cache-Control"] = "public, max-age=604800"
        elif request.url.path.startswith(("/static/defaults/", "/static/icon", "/static/apple-touch-icon.png",
                                          "/static/favicon-32.png")):
            # Shipped art and icons are stable between releases.
            resp.headers["Cache-Control"] = "public, max-age=86400"
        elif request.url.path.startswith("/api/") and "Cache-Control" not in resp.headers:
            # Keep a cache header a route set itself (icons, backgrounds) so they are not re-fetched per page.
            resp.headers["Cache-Control"] = "no-store"
        elif not request.url.path.startswith("/api/") and "Cache-Control" not in resp.headers:
            # pages and assets must revalidate, so an old cached copy never hides a new layout
            resp.headers["Cache-Control"] = "no-cache"
        return resp

    # Per-account request rate limit: 30 a second and 600 a minute, or 10 and 900 on a DeepSeek account. Icon and background requests are exempt:
    # a character grid asks for one per card, so counting them would block a normal page load. A burst gets
    # a short cooldown with Retry-After, never a permanent block; sign-in has its own failed-attempt limits.
    _RATE_EXEMPT = ("/api/icon/", "/api/background/", "/api/version", "/api/client/",
                    "/api/minigames/file", "/api/minigames/asset")
    _rate_hits = {}
    _rate_lock = threading.Lock()

    @app.middleware("http")
    async def rate_limit(request: Request, call_next):
        path = request.url.path
        if not path.startswith("/api/") or path.startswith(_RATE_EXEMPT):
            return await call_next(request)
        uid = None
        cookie = request.cookies.get(COOKIE)
        if cookie:
            try:
                u = st.store.session_user(cookie)
                if u:
                    uid = u["id"]
            except Exception:
                pass
        ip = client_ip(request)
        key = (uid, ip) if uid is not None else ("anon", ip)
        # An account whose saved model is DeepSeek gets the higher limits; everyone else keeps the original ones.
        ds = uid is not None and provider_of(st.store.get_pref(uid, "model") or "") == "deepseek"
        per_second, per_minute = (10, 900) if ds else (30, 600)
        now = time.time()
        with _rate_lock:
            hits = _rate_hits.setdefault(key, [])
            cutoff = now - 60.0
            while hits and hits[0] < cutoff:
                hits.pop(0)
            recent_second = sum(1 for t in hits if t >= now - 1.0)
            if recent_second >= per_second or len(hits) >= per_minute:
                return JSONResponse({"detail": "Too many requests. Please wait a moment."},
                                    status_code=429, headers={"Retry-After": "2"})
            hits.append(now)
            if len(hits) > 2000:
                _rate_hits.pop(key, None)
        return await call_next(request)

    def page(name):
        return FileResponse(os.path.join(HERE, "static", name), media_type="text/html")

    @app.get("/")
    def index():
        return page("home.html")   # the character gallery

    @app.get("/chat")
    def chat_page():
        return page("app.html")

    @app.get("/gallery")
    def gallery_page():
        return page("gallery.html")

    @app.get("/u/{username}")
    def account_profile_page(username: str):
        return page("profile.html")

    @app.get("/login")
    def login_page():
        return page("login.html")

    @app.get("/2fa-setup")
    def twofa_setup_page():
        return page("twofa_setup.html")

    @app.get("/admin")
    def admin_page():
        return page("admin.html")

    @app.get("/admin/stats")
    def admin_stats_page():
        return page("stats.html")

    @app.get("/admin/sandboxes")
    def admin_sandboxes_page():
        return page("sandboxes.html")

    # The maker page for a novel or a group chat. The kind comes from the address; ?id= edits an existing one.
    @app.get("/balance")
    def balance_page():
        return page("balance.html")

    @app.get("/create/novel")
    def create_novel_page():
        return page("maker.html")

    @app.get("/create/group")
    def create_group_page():
        return page("maker.html")

    # The character wizard: a new character is made one step at a time here. Changes to one that exists stay in the editor.
    @app.get("/create/character")
    def create_character_page():
        return page("create.html")

    @app.get("/api/admin/sandboxes/{name}")
    def admin_sandbox_accounts(name: str, request: Request):
        # Every account's sandbox for one character: files and bytes held. Admin only.
        require(request, admin=True)
        folder, is_group = _resolve_profile(st, name)
        if is_group:
            raise HTTPException(404, "Groups have no sandbox.")
        users = []
        for u in st.store.list_users():
            root = sandbox.root_for(os.path.join(st.data_dir, "users", str(u["id"]), folder))
            files, size = sandbox.usage(root)
            users.append({"id": u["id"], "username": u["username"], "files": files, "bytes": size})
        return {"character": display_for(folder),
                "enabled": sandbox.is_enabled(os.path.join(st.char_root, folder)), "users": users}

    @app.get("/api/admin/sandboxes/{name}/{uid}/list")
    def admin_sandbox_list(name: str, uid: int, request: Request, path: str = "/"):
        require(request, admin=True)
        root = _admin_sandbox_root(st, name, uid)
        if not os.path.isdir(root):
            return {"path": "/", "entries": [], "truncated": False}
        try:
            return sandbox.list_dir(root, path)
        except sandbox.SandboxError as err:
            raise HTTPException(400, str(err))

    @app.get("/api/admin/sandboxes/{name}/{uid}/file")
    def admin_sandbox_file(name: str, uid: int, request: Request, path: str = "/"):
        require(request, admin=True)
        root = _admin_sandbox_root(st, name, uid)
        if not os.path.isdir(root):
            raise HTTPException(404, "This account has no sandbox for this character yet.")
        try:
            return sandbox.read_file(root, path)
        except sandbox.SandboxError as err:
            raise HTTPException(400, str(err))

    @app.get("/api/admin/stats")
    def admin_stats(request: Request, days: int = 30, provider: str = "all"):
        # Usage over time (per day, optionally one provider's key), today's usage, and the character tables.
        require(request, admin=True)
        days = min(max(int(days), 1), 365)
        if provider != "all" and provider not in PROVIDER_KEYS:
            provider = "all"
        day_list = recent_days(days)
        by_day = {r["day"]: r for r in st.store.usage_series(day_list, provider)}
        series = []
        for d in day_list:
            r = by_day.get(d, {})
            series.append({"day": d, "requests": int(r.get("requests") or 0),
                           "tokens": int(r.get("tokens") or 0), "messages": int(r.get("messages") or 0),
                           "input_tokens": int(r.get("input_tokens") or 0),
                           "cached_tokens": int(r.get("cached_tokens") or 0),
                           "output_tokens": int(r.get("output_tokens") or 0),
                           "seconds": float(r.get("seconds") or 0.0)})
        totals = {p: {"requests": 0, "tokens": 0, "messages": 0, "input_tokens": 0, "cached_tokens": 0,
                      "output_tokens": 0, "seconds": 0.0} for p in PROVIDER_KEYS}
        for r in st.store.usage_by_provider(day_list):
            totals[r["provider"]] = {"requests": int(r["requests"] or 0), "tokens": int(r["tokens"] or 0),
                                     "messages": int(r["messages"] or 0),
                                     "input_tokens": int(r.get("input_tokens") or 0),
                                     "cached_tokens": int(r.get("cached_tokens") or 0),
                                     "output_tokens": int(r.get("output_tokens") or 0),
                                     "seconds": float(r.get("seconds") or 0.0)}
        # The cached/cache-miss/output split, and the DeepSeek cost estimate built from it. The split covers
        # every provider, because the tables list them all whether or not one is selected above.
        for r in st.store.usage_breakdown(day_list):
            entry = totals.get(r["provider"])
            if entry is not None:
                for key in ("input_tokens", "cached_tokens", "output_tokens", "seconds"):
                    entry[key] = int(r.get(key) or 0) if key != "seconds" else float(r.get(key) or 0.0)
        prices = pricing.load(st.store)
        deepseek = pricing.summary(st.store.usage_model_totals(day_list, "deepseek"), prices)
        today = day_list[-1]
        characters, groups = _character_stats(st)
        return {
            "days": days, "provider": provider, "providers": PROVIDER_KEYS,
            "series": series, "totals": totals,
            "today": {"day": today, "global_requests": int(st.store.global_requests_today()),
                      "global_cap": int(st.store.get_setting("global_daily_cap")),
                      "users": st.store.usage_users_on(today, provider)},
            "deepseek": deepseek,
            "characters": characters, "groups": groups,
            "note": "Per-provider counts start when this update went live. Earlier usage is counted as Gemini, "
                    "with no message counts. The token split (cached input, uncached input, output) starts with "
                    "this update too, so earlier days show 0 there. The peak and off-peak split for DeepSeek "
                    "starts with this update as well: each call is priced by the hour its answer finished, and "
                    "earlier DeepSeek days are priced at the off-peak rate.",
        }

    # ---- session

    login_slots = asyncio.Semaphore(LOGIN_CHECKS)

    @app.post("/api/login")
    async def login(request: Request):
        _csrf(request)
        body = _read_body(await request.json())
        username = body.get("username")
        username = username.strip() if isinstance(username, str) else ""
        password = body.get("password")
        password = password if isinstance(password, str) else ""
        # Off unless the box is ticked: a sign-in that says nothing gets a session cookie, not a 30-day one.
        remember = _flag(body.get("remember"), False)
        ip = client_ip(request)
        # Input no account could match is refused before any lookup or hash, with the wrong-password answer.
        if not username or len(username) > MAX_LOGIN_USERNAME or len(password) > MAX_LOGIN_PASSWORD:
            raise HTTPException(401, "Wrong username or password.")
        if _ip_limited(ip):
            raise HTTPException(429, "Too many failed sign-ins from this address. Wait 15 minutes and try again.")
        # A locked name is refused before its password is checked, so the lock can't be guessed through.
        blocked = store.login_block(username)
        if blocked:
            raise _lock_error(blocked)
        if store.ip_blocked(username, ip):
            raise _ip_error()
        async with login_slots:
            user = await run_in_threadpool(store.authenticate, username, password)
        if user is None:
            # Both counters move on every wrong guess, even for names that don't exist.
            _ip_note_fail(ip)
            ip_locked = store.record_failed_ip(username, ip)
            lock = store.record_failed_login(username)
            store.audit("login_fail", username, ip)
            if lock:
                if lock[0] == "permanent":
                    found = store.find_user(username)
                    if found:
                        store.end_all_sessions(found["id"])
                    store.audit("account_lock", username, ip, "permanent")
                raise _lock_error(lock)
            if ip_locked:
                store.audit("ip_block", username, ip)
                raise _ip_error()
            raise HTTPException(401, "Wrong username or password.")
        if not user["totp_enabled"]:
            # Counters clear only once a sign-in is complete. With two-factor on, a correct password
            # is half of it, so the code step clears them when the code is right.
            store.clear_login_lock(username)
            store.clear_ip_throttle(username, ip)
            store.audit("login_success", user["username"], ip)
        if needs_rehash(user["pw_hash"]):
            # Hashes made at a lower scrypt cost are upgraded now that the password is known.
            store.upgrade_hash(user["id"], password)
        if user["totp_enabled"]:
            # Two-factor sign-in: the password only opens a short pending session that finishes with a code.
            key = _server_key()
            if not user["totp_confirmed"]:
                # First sign-in with two-factor on: a new secret to set up the app. The password is enough to see it.
                secret = secure.new_totp_secret()
                store.set_totp(user["id"], secure.seal(key, secret, _totp_aad(user["id"])), True, False)
                token = store.new_pending_session(user["id"], "setup", remember)
                resp = JSONResponse({"setup_2fa": True, "secret": secret,
                                     "qr": secure.qr_svg(secure.provisioning_uri(secret, user["username"]))})
            else:
                token = store.new_pending_session(user["id"], "otp", remember)
                resp = JSONResponse({"otp_required": True})
            _set_session_cookie(resp, token, remember)
            return resp
        token = store.new_session(user["id"], remember=remember)
        resp = JSONResponse({"must_change": bool(user["must_change"]), "is_admin": bool(user["is_admin"])})
        _set_session_cookie(resp, token, remember)
        return resp

    @app.get("/api/login/2fa/setup")
    def login_2fa_setup(request: Request):
        # The set-up page reads its QR code and key again on each load. Only a pending first set-up sees them.
        user = store.pending_user(request.cookies.get(COOKIE), "setup")
        if user is None:
            raise HTTPException(401, "Sign in again.")
        secret = _open_secret(user)
        return {"secret": secret, "qr": secure.qr_svg(secure.provisioning_uri(secret, user["username"]))}

    @app.post("/api/login/2fa")
    async def login_2fa(request: Request):
        # Finishes a sign-in that needed a code: the app's code, or the first code after set-up.
        _csrf(request)
        body = _read_body(await request.json())
        token = request.cookies.get(COOKIE)
        stage, user = "otp", store.pending_user(token, "otp")
        if user is None:
            stage, user = "setup", store.pending_user(token, "setup")
        if user is None:
            raise HTTPException(401, "Sign in again.")
        ip = client_ip(request)
        if _ip_limited(ip):
            raise HTTPException(429, "Too many failed sign-ins from this address. Wait 15 minutes and try again.")
        blocked = store.login_block(user["username"])
        if blocked:
            raise _lock_error(blocked)
        ok, step = secure.check_code(_open_secret(user), str(body.get("code", "")), last_step=user["totp_step"])
        if not ok:
            _ip_note_fail(ip)
            lock = store.record_failed_login(user["username"])
            store.audit("login_2fa_fail", user["username"], ip)
            if lock:
                if lock[0] == "permanent":
                    store.end_all_sessions(user["id"])
                raise _lock_error(lock)
            raise HTTPException(401, "That code is wrong or was already used. Enter the one showing now.")
        store.clear_login_lock(user["username"])
        store.clear_ip_throttle(user["username"], client_ip(request))
        store.audit("login_success", user["username"], ip, "2fa")
        if stage == "setup":
            store.set_totp(user["id"], user["totp_secret"], True, True, step)
        else:
            store.set_totp_step(user["id"], step)
        store.promote_session(token, bool(user["remember"]))
        resp = JSONResponse({"must_change": bool(user["must_change"]), "is_admin": bool(user["is_admin"])})
        _set_session_cookie(resp, token, bool(user["remember"]))
        return resp

    @app.post("/api/logout")
    def logout(request: Request):
        _csrf(request)
        store.end_session(request.cookies.get(COOKIE))
        resp = JSONResponse({"ok": True})
        # The deleting cookie must carry the same attributes as the one it removes, or the browser keeps the old one.
        resp.delete_cookie(COOKIE, path="/", secure=COOKIE_SECURE, httponly=True, samesite="lax")
        return resp

    @app.get("/api/me")
    def me(request: Request):
        user = require(request, allow_change=True)
        info = {"username": user["username"], "is_admin": bool(user["is_admin"]),
                "must_change": bool(user["must_change"])}
        info["features"] = {"memory": st.store.get_setting("memory_enabled") == "1",
                            "palace": st.store.get_setting("palace_enabled") == "1",
                            "minigames": st.store.get_setting("minigames_enabled") == "1",
                            **_media_features(st, user)}
        if not user["must_change"]:
            info["usage"] = _usage_summary(st, user)
            info["global"] = {"requests_today": store.global_requests_today(),
                              "cap": int(store.get_setting("global_daily_cap"))}
            info["persona"] = _persona_info(st, user)
            info["thinking"] = _thinking_on(st, user)
            info["reply_length"] = _reply_target(st, user["id"])
            info["reply_length_bounds"] = list(_reply_bounds(store))
            info["avatar_shape"] = _avatar_shape(store, user["id"])
            info["bg_shade"] = _shade_pref(store, user["id"])
            info["bubble_opacity"] = _bubble_pref(store, user["id"])
            info["quench"] = store.get_pref(user["id"], "quench") == "1"
            info["clip"] = store.get_pref(user["id"], "clip") != "0"
            info["models"] = {"gemini": "auto", "extra": [m for m in _extra_models(st) if _model_allowed(st, user, m)]}
            info["model"] = store.get_pref(user["id"], "model") or ""   # the saved choice, so the picker reloads it
            info["reasoning"] = _reasoning_view(st, user, info["model"])
            info["personas"] = _persona_list(st, user)
            if _has_account_page(user):
                info["profile"] = _account_profile_meta(st, user["id"])
        resp = JSONResponse(info)
        token = request.cookies.get(COOKIE)
        if store.session_remembered(token):
            _set_session_cookie(resp, token, True)   # refreshes the persistent cookie as the session slides
        return resp

    @app.post("/api/vision/describe")
    async def vision_describe(request: Request):
        # A standalone image description. It does not add a chat turn: the page shows the text and the
        # reader decides whether to use it. The model is the chat model when it can see, else the admin's
        # fallback vision model.
        _csrf(request)
        user = require(request)
        cfg = providers.load(st.data_dir)
        model = vision.choose_vision_model(_chat_model_for(st, user), cfg)
        if not model:
            raise HTTPException(400, "No vision model is connected on this server.")
        raw = await request.body()
        if len(raw) > vision.MAX_IMAGE_BYTES:
            raise HTTPException(413, "Images can be up to 10 MB.")
        try:
            image, mime = vision.prepare_image(raw, request.headers.get("content-type", ""))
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

    @app.post("/api/image/scene")
    async def image_scene(request: Request):
        # Draw the scene from the last two messages and the character's setting, then save it to this
        # account's gallery. The image model is the dedicated one from the admin provider settings.
        _csrf(request)
        user = require(request)
        cfg = providers.load(st.data_dir)
        model = vision.image_model(cfg)
        if not model:
            raise HTTPException(400, "No image model is connected on this server.")
        body = _read_body(await request.json())
        name = str(body.get("character") or "").strip()
        if not name:
            raise HTTPException(400, "Open a character or group first.")
        try:
            slot = _slot(st, user, name, _is_group_name(st, name))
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
        item = gallery.add(_gallery_dir(user), image, mime, engine.character_name, context, description)
        return {"item": item, "url": f"/api/gallery/{item['id']}/image"}

    @app.get("/api/gallery")
    def gallery_list(request: Request):
        user = require(request)
        items = gallery.list_items(_gallery_dir(user))
        return {"items": [{**item, "url": f"/api/gallery/{item['id']}/image"} for item in items],
                "max": gallery.MAX_ITEMS}

    @app.get("/api/gallery/{item_id}/image")
    def gallery_image(item_id: str, request: Request):
        user = require(request)
        try:
            path, mime = gallery.image_path(_gallery_dir(user), item_id)
        except KeyError:
            raise HTTPException(404, "No such picture.")
        return FileResponse(path, media_type=mime, headers={
            "Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline"})

    @app.post("/api/gallery/{item_id}/delete")
    async def gallery_delete(item_id: str, request: Request):
        _csrf(request)
        user = require(request)
        try:
            gallery.remove(_gallery_dir(user), item_id)
        except KeyError:
            raise HTTPException(404, "No such picture.")
        return {"ok": True}

    @app.post("/api/password")
    async def change_password(request: Request):
        _csrf(request)
        user = require(request, allow_change=True)
        body = _read_body(await request.json())
        old, new = str(body.get("old", "")), str(body.get("new", ""))
        # Guessing the current password here shares the sign-in lock, so it cannot be tried without limit.
        blocked = store.login_block(user["username"])
        if blocked:
            raise _lock_error(blocked)
        # The check hashes, so it runs off the event loop and under the same cap as sign-in.
        async with login_slots:
            right = len(old) <= MAX_LOGIN_PASSWORD and await run_in_threadpool(verify_password, old, user["pw_hash"])
        if not right:
            lock = store.record_failed_login(user["username"])
            if lock:
                raise _lock_error(lock)
            raise HTTPException(400, "The current password is wrong.")
        store.clear_login_lock(user["username"])
        if len(new) < MIN_PASSWORD:
            raise HTTPException(400, f"New password must be at least {MIN_PASSWORD} characters.")
        if _password_too_long(new):
            raise HTTPException(400, f"New password must be at most {MAX_NEW_PASSWORD} characters.")
        if new == old:
            raise HTTPException(400, "Pick a different password.")
        weak = passwords.refusal(new, user["username"])
        if weak:
            raise HTTPException(400, weak)
        store.set_password(user["id"], new, must_change=False)
        remember = store.session_remembered(request.cookies.get(COOKIE))
        store.end_all_sessions(user["id"])
        store.audit("password_change", user["username"], client_ip(request))
        token = store.new_session(user["id"], remember=remember)
        resp = JSONResponse({"ok": True})
        _set_session_cookie(resp, token, remember)
        return resp

    # ---- account profiles

    @app.post("/api/account/profile")
    async def account_profile_set(request: Request):
        _csrf(request)
        user = require(request)
        if not _has_account_page(user):
            raise HTTPException(403, "This account does not have a profile page.")
        body = _read_body(await request.json())
        has_description = "description" in body
        has_likes = "likes_visible" in body
        if not has_description and not has_likes:
            raise HTTPException(400, "Nothing to save.")
        if has_likes and not isinstance(body["likes_visible"], bool):
            raise HTTPException(400, "The liked characters setting must be on or off.")
        try:
            account_profiles.update(st.data_dir, user["id"],
                                    description=body.get("description") if has_description else None,
                                    likes_visible=body.get("likes_visible") if has_likes else None)
        except account_profiles.AccountProfileError as err:
            raise HTTPException(400, str(err))
        return _account_profile_meta(st, user["id"])

    @app.post("/api/account/avatar")
    async def account_avatar_save(request: Request):
        _csrf(request)
        user = require(request)
        if not _has_account_page(user):
            raise HTTPException(403, "This account does not have a profile page.")
        try:
            account_profiles.save_avatar(st.data_dir, user["id"], await request.body())
        except editor.EditorError as err:
            raise HTTPException(400, str(err))
        return _account_profile_meta(st, user["id"])

    @app.delete("/api/account/avatar")
    def account_avatar_remove(request: Request):
        _csrf(request)
        user = require(request)
        if not _has_account_page(user):
            raise HTTPException(403, "This account does not have a profile page.")
        account_profiles.remove_avatar(st.data_dir, user["id"])
        return _account_profile_meta(st, user["id"])

    @app.post("/api/account/background")
    async def account_background_save(request: Request):
        _csrf(request)
        user = require(request)
        if not _has_account_page(user):
            raise HTTPException(403, "This account does not have a profile page.")
        try:
            await run_in_threadpool(account_profiles.save_background, st.data_dir, user["id"],
                                    await request.body())
        except editor.EditorError as err:
            raise HTTPException(400, str(err))
        return _account_profile_meta(st, user["id"])

    @app.delete("/api/account/background")
    def account_background_remove(request: Request):
        _csrf(request)
        user = require(request)
        if not _has_account_page(user):
            raise HTTPException(403, "This account does not have a profile page.")
        account_profiles.remove_background(st.data_dir, user["id"])
        return _account_profile_meta(st, user["id"])

    @app.get("/api/account-avatar/{username}")
    def account_avatar_get(username: str, request: Request):
        require(request)
        target = _account_target(st, username)
        path = account_profiles.avatar_path(st.data_dir, target["id"])
        if path is None:
            raise HTTPException(404, "No profile picture.")
        return FileResponse(path, media_type=_media_for(path),
                            headers={"Cache-Control": "private, max-age=300"})

    @app.get("/api/account-background/{username}")
    def account_background_get(username: str, request: Request, fmt: str = ""):
        # fmt=mp4 asks for the H.264 copy of a profile video, which phones that cannot play VP9 use.
        require(request)
        target = _account_target(st, username)
        if fmt == "mp4":
            path = account_profiles.background_fallback_path(st.data_dir, target["id"])
        else:
            path = (account_profiles.background_video_path(st.data_dir, target["id"])
                    or account_profiles.background_path(st.data_dir, target["id"]))
        if path is None:
            raise HTTPException(404, "No profile background.")
        return FileResponse(path, media_type=_media_for(path),
                            headers={"Cache-Control": "private, max-age=300"})

    @app.get("/api/account-background-poster/{username}")
    def account_background_poster(username: str, request: Request):
        # The still frame of a video background. Shown while it loads and instead of it when the reader
        # asked for reduced motion.
        require(request)
        target = _account_target(st, username)
        path = account_profiles.background_poster_path(st.data_dir, target["id"])
        if path is None:
            raise HTTPException(404, "No poster frame.")
        return FileResponse(path, media_type="image/jpeg",
                            headers={"Cache-Control": "private, max-age=300"})

    # ---- theme music on an account's profile page: up to three tracks, played while that page is open.
    def _account_music_root(user):
        if not _has_account_page(user):
            raise HTTPException(403, "This account does not have a profile page.")
        return account_profiles.root_for(st.data_dir, user["id"])

    def _account_music_meta(user):
        return music.account_tracks(account_profiles.root_for(st.data_dir, user["id"]), user["username"])

    @app.post("/api/account/music")
    async def account_music_add(request: Request, title: str = ""):
        _csrf(request)
        user = require(request)
        root = _account_music_root(user)
        try:
            await run_in_threadpool(music.add, root, await request.body(), title)
        except music.MusicError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "music": _account_music_meta(user)}

    @app.put("/api/account/music/order")
    async def account_music_order(request: Request):
        _csrf(request)
        user = require(request)
        root = _account_music_root(user)
        body = _read_body(await request.json())
        try:
            music.reorder(root, body.get("ids"))
        except music.MusicError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "music": _account_music_meta(user)}

    @app.delete("/api/account/music/{tid}")
    def account_music_remove(tid: str, request: Request):
        _csrf(request)
        user = require(request)
        root = _account_music_root(user)
        try:
            music.remove(root, tid)
        except music.MusicError as err:
            raise HTTPException(404, str(err))
        return {"ok": True, "music": _account_music_meta(user)}

    @app.get("/api/account-music/{username}/file/{fname}")
    def account_music_file(username: str, fname: str, request: Request):
        require(request)
        target = _account_target(st, username)
        path = music.file_path(account_profiles.root_for(st.data_dir, target["id"]), fname)
        if path is None:
            raise HTTPException(404, "No such track.")
        return FileResponse(path, media_type=music.SERVED[os.path.splitext(fname)[1]],
                            headers={"Cache-Control": "private, max-age=300"})

    # ---- speech: reading replies through a local speech server, with per-account voice profiles.
    def _voice_cfg():
        return providers.load(st.data_dir)["audio"]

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

    @app.get("/api/voice")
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

    @app.post("/api/voice/prefs")
    async def voice_prefs_set(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        try:
            prefs = voice.update_user(st.data_dir, user["id"], body)
        except voice.VoiceError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "voice": voice.public_prefs(st.data_dir, user["id"], prefs)}

    @app.post("/api/voice/profiles")
    async def voice_profile_save(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        try:
            prof = voice.upsert_profile(st.data_dir, user["id"], body)
        except voice.VoiceError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "profile": voice.public_profile(st.data_dir, user["id"], prof)}

    @app.delete("/api/voice/profiles/{pid}")
    def voice_profile_remove(pid: str, request: Request):
        _csrf(request)
        user = require(request)
        try:
            voice.remove_profile(st.data_dir, user["id"], pid)
        except voice.VoiceError as err:
            raise HTTPException(404, str(err))
        return {"ok": True}

    @app.post("/api/voice/profiles/{pid}/sample")
    async def voice_profile_sample(pid: str, request: Request):
        _csrf(request)
        user = require(request)
        try:
            prof = await run_in_threadpool(voice.save_profile_sample, st.data_dir, user["id"], pid,
                                           await request.body())
        except voice.VoiceError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "profile": voice.public_profile(st.data_dir, user["id"], prof)}

    @app.get("/api/voice/profiles/{pid}/sample")
    def voice_profile_sample_file(pid: str, request: Request):
        user = require(request)
        path = voice.profile_sample_path(st.data_dir, user["id"], pid)
        if path is None:
            raise HTTPException(404, "No sample for that voice.")
        return FileResponse(path, media_type="audio/wav",
                            headers={"Cache-Control": "private, max-age=300"})

    @app.get("/api/character-voice/{name}/sample")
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

    @app.post("/api/voice/speak")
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

    @app.post("/api/voice/transcribe")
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

    @app.post("/api/voice/preview")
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

    # ---- prepaid credits (MCC): balance, top-up requests, admin approval
    @app.get("/api/credits")
    def credits_view(request: Request):
        user = require(request)
        reqs = store.credit_requests_for_user(user["id"])
        return {"tier": _tier_of(user), "balance": store.credit_balance(user["id"]),
                "auto_accept": store.get_setting("credits_auto_accept") == "1",
                "requests": reqs}

    @app.post("/api/credits/request")
    async def credits_request(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        raw = body.get("tokens")
        tokens = int(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) and float(raw).is_integer() else None
        price = body.get("price")
        if tokens is None or tokens <= 0 or tokens > 10_000_000:
            raise HTTPException(400, "tokens must be a positive whole number.")
        if not isinstance(price, (int, float)) or isinstance(price, bool) or price < 0:
            raise HTTPException(400, "price must be a non-negative number.")
        rid = store.add_credit_request(user["id"], tokens, price)
        if store.get_setting("credits_auto_accept") == "1":
            store.decide_credit_request(rid, True, user["id"])
            store.audit("credit_auto_approved", user["username"], client_ip(request), f"{tokens} tokens")
            return {"ok": True, "auto": True, "balance": store.credit_balance(user["id"])}
        store.audit("credit_request", user["username"], client_ip(request), f"{tokens} tokens")
        return {"ok": True, "auto": False, "request_id": rid}

    @app.get("/api/admin/credit-requests")
    def admin_credit_requests(request: Request):
        require(request, admin=True)
        rows = store.list_credit_requests()
        users = {u["id"]: u["username"] for u in store.list_users()}
        return {"requests": [{"id": r["id"], "user_id": r["user_id"],
                              "username": users.get(r["user_id"], "?"),
                              "tokens": r["tokens"], "price_mcc": r["price_mcc"],
                              "status": r["status"], "created_at": r["created_at"]} for r in rows]}

    @app.post("/api/admin/credit-requests/{rid}")
    async def admin_decide_credit(rid: int, request: Request):
        _csrf(request)
        me_ = require(request, admin=True)
        body = _read_body(await request.json())
        approve = bool(body.get("approve"))
        ok = store.decide_credit_request(rid, approve, me_["id"])
        if not ok:
            raise HTTPException(404, "No such pending request.")
        store.audit("credit_decide", me_["username"], client_ip(request), f"req {rid} {'approved' if approve else 'rejected'}")
        return {"ok": True}

    @app.get("/api/account/{username}")
    def account_profile(username: str, request: Request):
        viewer = require(request)
        target = _account_target(st, username)
        return _account_view(st, viewer, target)

    # ---- characters and chat

    @app.get("/api/characters")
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
    @app.get("/api/search")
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

    def _group_context(user, exclude=None):
        # Names a group must not reuse, and the characters it may hold.
        solo, shared = scan_characters(st.char_root)
        own = [i for i in private_groups.list_for(st.data_dir, user["id"]) if i["id"] != exclude]
        taken = {folder_for(x) for x in solo + list(shared)} | {folder_for(i["name"]) for i in own}
        return solo, taken

    def _group_body(body):
        members = body.get("members")
        if not isinstance(members, list):
            raise HTTPException(400, "Pick the characters for the group.")
        return str(body.get("name", "")), [folder_for(str(m)) for m in members]

    def _group_notes(body):
        notes = body.get("notes") or {}
        if not isinstance(notes, dict):
            raise HTTPException(400, "Notes must be a list of member notes.")
        return {folder_for(str(k)): v for k, v in notes.items()}

    @app.get("/api/groups")
    def groups_list(request: Request):
        user = require(request)
        out = []
        for i in private_groups.list_for(st.data_dir, user["id"]):
            folder = os.path.join(_private_group_root(st, user["id"]), i["id"])
            out.append({"id": i["id"], "name": i["name"], "has_icon": editor.icon_path(_private_group_root(st, user["id"]), i["id"]) is not None,
                        "has_background": bool(editor.background_ids(_private_group_root(st, user["id"]), i["id"])),
                        "music": music.public(folder, "/api/group-music/%s/file/" % i["id"]),
                        "members": [{"key": m, "name": display_for(m)} for m in i["members"]],
                        "notes": {display_for(k): v for k, v in private_groups.get_notes(st.data_dir, user["id"], i["id"]).items()}})
        return {"groups": out, "max": private_groups.MAX_GROUPS, "min_members": private_groups.MIN_MEMBERS,
                "max_members": private_groups.MAX_MEMBERS, "note_max": private_groups.NOTE_MAX}

    @app.post("/api/groups")
    async def group_create(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, members = _group_body(body)
        solo, taken = _group_context(user)
        try:
            item = private_groups.create(st.data_dir, user["id"], name, members, solo, taken, folder_for)
            private_groups.set_notes(st.data_dir, user["id"], item["id"], _group_notes(body), item["members"])
        except private_groups.GroupError as err:
            raise HTTPException(400, str(err))
        return {"id": item["id"], "name": item["name"]}

    # A private group's background: one picture, shown behind its chat. A new one replaces the old.
    @app.post("/api/groups/{gid}/background")
    async def group_background_save(gid: str, request: Request):
        _csrf(request)
        user = require(request)
        if private_groups.get(st.data_dir, user["id"], gid) is None:
            raise HTTPException(404, "That group no longer exists.")
        data = await request.body()
        root = _private_group_root(st, user["id"])
        os.makedirs(os.path.join(root, gid), exist_ok=True)
        try:
            for bid in editor.background_ids(root, gid):
                editor.remove_background(root, gid, bid)
            await run_in_threadpool(editor.add_background, root, gid, data)
        except editor.EditorError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "has_background": True}

    # A private group's picture, shown in the sidebar and on the group's dialog. A new one replaces the old.
    @app.post("/api/groups/{gid}/icon")
    async def group_icon_save(gid: str, request: Request):
        _csrf(request)
        user = require(request)
        if private_groups.get(st.data_dir, user["id"], gid) is None:
            raise HTTPException(404, "That group no longer exists.")
        data = await request.body()
        root = _private_group_root(st, user["id"])
        os.makedirs(os.path.join(root, gid), exist_ok=True)
        try:
            editor.save_icon(root, gid, data)
        except editor.EditorError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "has_icon": True}

    @app.delete("/api/groups/{gid}/icon")
    def group_icon_remove(gid: str, request: Request):
        _csrf(request)
        user = require(request)
        if private_groups.get(st.data_dir, user["id"], gid) is None:
            raise HTTPException(404, "That group no longer exists.")
        path = editor.icon_path(_private_group_root(st, user["id"]), gid)
        if path is not None:
            os.remove(path)
        return {"ok": True, "has_icon": False}

    @app.delete("/api/groups/{gid}/background")
    def group_background_remove(gid: str, request: Request):
        _csrf(request)
        user = require(request)
        if private_groups.get(st.data_dir, user["id"], gid) is None:
            raise HTTPException(404, "That group no longer exists.")
        root = _private_group_root(st, user["id"])
        for bid in editor.background_ids(root, gid):
            editor.remove_background(root, gid, bid)
        return {"ok": True, "has_background": False}

    # A private group's theme music: the same three tracks a character can have, kept in the group's folder.
    @app.post("/api/groups/{gid}/music")
    async def group_music_add(gid: str, request: Request, title: str = ""):
        _csrf(request)
        user = require(request)
        if private_groups.get(st.data_dir, user["id"], gid) is None:
            raise HTTPException(404, "That group no longer exists.")
        folder = os.path.join(_private_group_root(st, user["id"]), gid)
        os.makedirs(folder, exist_ok=True)
        try:
            await run_in_threadpool(music.add, folder, await request.body(), title)
        except music.MusicError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "music": music.public(folder, "/api/group-music/%s/file/" % gid)}

    @app.delete("/api/groups/{gid}/music/{tid}")
    def group_music_remove(gid: str, tid: str, request: Request):
        _csrf(request)
        user = require(request)
        if private_groups.get(st.data_dir, user["id"], gid) is None:
            raise HTTPException(404, "That group no longer exists.")
        folder = os.path.join(_private_group_root(st, user["id"]), gid)
        try:
            music.remove(folder, tid)
        except music.MusicError as err:
            raise HTTPException(404, str(err))
        return {"ok": True, "music": music.public(folder, "/api/group-music/%s/file/" % gid)}

    @app.get("/api/group-music/{gid}/file/{fname}")
    def group_music_file(gid: str, fname: str, request: Request):
        user = require(request)
        if private_groups.get(st.data_dir, user["id"], gid) is None:
            raise HTTPException(404, "Unknown group.")
        path = music.file_path(os.path.join(_private_group_root(st, user["id"]), gid), fname)
        if path is None:
            raise HTTPException(404, "No such track.")
        return FileResponse(path, media_type=music.SERVED[os.path.splitext(fname)[1]],
                            headers={"Cache-Control": "private, max-age=300"})

    @app.put("/api/groups/{gid}")
    async def group_update(gid: str, request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, members = _group_body(body)
        solo, taken = _group_context(user, exclude=gid)
        try:
            item = private_groups.update(st.data_dir, user["id"], gid, name, members, solo, taken, folder_for)
            private_groups.set_notes(st.data_dir, user["id"], gid, _group_notes(body), item["members"])
        except private_groups.GroupError as err:
            raise HTTPException(400, str(err))
        _drop_slot(st, user, gid)
        return {"id": gid, "name": item["name"]}

    @app.delete("/api/groups/{gid}")
    async def group_delete(gid: str, request: Request):
        _csrf(request)
        user = require(request)
        try:
            private_groups.delete(st.data_dir, user["id"], gid)
        except private_groups.GroupError as err:
            raise HTTPException(400, str(err))
        _drop_slot(st, user, gid)
        return {"ok": True}

    # ---- worlds: an account's own settings for stories. Private to the account.
    def _world_store(st_, user):
        return worlds.load(_worlds_path(st_, user["id"]))

    def _world_save(user, store):
        worlds.save(_worlds_path(st, user["id"]), store)

    def _world_ids(store):
        return {w["id"] for w in store["items"]}

    @app.get("/api/worlds")
    def worlds_list(request: Request):
        user = require(request)
        store = _world_store(st, user)
        return {"worlds": store["items"], "default": store["default"], "max": worlds.MAX_WORLDS,
                "name_max": worlds.NAME_MAX, "entry_tokens": worlds.ENTRY_TOKENS, "section_tokens": worlds.SECTION_TOKENS,
                "summary_tokens": worlds.SUMMARY_TOKENS,
                "entries_max": worlds.ENTRIES_MAX,
                "sections": [{"key": k, "title": worlds.SECTION_TITLES[k]} for k in worlds.SECTIONS]}

    @app.post("/api/worlds")
    async def world_create(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        store = _world_store(st, user)
        try:
            item = worlds.create(store, body.get("name", ""), body.get("summary", ""), body.get("sections") or {},
                                 datetime.datetime.now().isoformat(timespec="seconds"))
        except worlds.WorldError as err:
            raise HTTPException(400, str(err))
        _world_save(user, store)
        return item

    @app.put("/api/worlds/{wid}")
    async def world_update(wid: str, request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        store = _world_store(st, user)
        try:
            item = worlds.update(store, wid, body.get("name", ""), body.get("summary", ""), body.get("sections") or {})
        except worlds.WorldError as err:
            raise HTTPException(400, str(err))
        _world_save(user, store)
        return item

    @app.delete("/api/worlds/{wid}")
    def world_delete(wid: str, request: Request):
        _csrf(request)
        user = require(request)
        store = _world_store(st, user)
        try:
            worlds.delete(store, wid)
        except worlds.WorldError as err:
            raise HTTPException(400, str(err))
        _world_save(user, store)
        novels.forget_world(st.data_dir, user["id"], wid)
        return {"ok": True}

    # The account's default world: used by every chat and novel that has no world of its own. None clears it.
    @app.post("/api/worlds/default")
    async def world_default(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        wid = body.get("world") or None
        store = _world_store(st, user)
        try:
            worlds.set_default(store, wid)
        except worlds.WorldError as err:
            raise HTTPException(400, str(err))
        _world_save(user, store)
        return {"default": store["default"]}

    # ---- scenarios: an account's own opening messages for chats. Private to the account.
    def _scenario_store(st_, user):
        path = _scenarios_path(st_, user["id"])
        fresh = not os.path.exists(path)
        store = scenarios.load(path)
        if fresh:
            scenarios.save(path, store)   # write the three defaults once, so edits have a file to change
        return store

    def _scenario_save(user, store):
        scenarios.save(_scenarios_path(st, user["id"]), store)

    @app.get("/api/scenarios")
    def scenarios_list(request: Request):
        user = require(request)
        store = _scenario_store(st, user)
        return {"scenarios": store["items"], "mode": store["mode"], "fixed": store["fixed"],
                "max": scenarios.MAX_SCENARIOS, "name_max": scenarios.NAME_MAX, "text_max": scenarios.TEXT_MAX,
                "modes": [{"key": "off", "label": "Off"},
                          {"key": "fixed", "label": "One chosen scenario"},
                          {"key": "random", "label": "Random each new chat"}]}

    @app.post("/api/scenarios")
    async def scenario_create(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        store = _scenario_store(st, user)
        try:
            item = scenarios.create(store, body.get("name", ""), body.get("text", ""),
                                    datetime.datetime.now().isoformat(timespec="seconds"))
        except scenarios.ScenarioError as err:
            raise HTTPException(400, str(err))
        _scenario_save(user, store)
        return item

    @app.put("/api/scenarios/{sid}")
    async def scenario_update(sid: str, request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        store = _scenario_store(st, user)
        try:
            item = scenarios.update(store, sid, body.get("name", ""), body.get("text", ""))
        except scenarios.ScenarioError as err:
            raise HTTPException(400, str(err))
        _scenario_save(user, store)
        return item

    @app.delete("/api/scenarios/{sid}")
    def scenario_delete(sid: str, request: Request):
        _csrf(request)
        user = require(request)
        store = _scenario_store(st, user)
        try:
            scenarios.delete(store, sid)
        except scenarios.ScenarioError as err:
            raise HTTPException(400, str(err))
        _scenario_save(user, store)
        return {"ok": True}

    # How a new chat gets its opening: off, one chosen scenario, or one at random.
    @app.post("/api/scenarios/mode")
    async def scenario_mode(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        store = _scenario_store(st, user)
        try:
            scenarios.set_mode(store, str(body.get("mode") or "off"), body.get("fixed") or None)
        except scenarios.ScenarioError as err:
            raise HTTPException(400, str(err))
        _scenario_save(user, store)
        return {"mode": store["mode"], "fixed": store["fixed"]}

    # The opening a new chat should offer. Nothing is sent: the page shows it with a Start button.
    @app.get("/api/scenario-draft")
    def scenario_draft(request: Request, character: str):
        user = require(request)
        _resolve_profile(st, character, user)
        store = _scenario_store(st, user)
        return {"scenario": scenarios.choose(store)}

    # The world one solo or group chat or a novel uses. A chat with no choice uses the account default; NO_WORLD means none.
    @app.post("/api/chat-world")
    async def chat_world(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, body.get("character", ""), user)
        choice = str(body.get("world") or "")
        store = _world_store(st, user)
        if choice and choice != worlds.NO_WORLD and worlds.get(store, choice) is None:
            raise HTTPException(400, "That world no longer exists.")
        if novels.is_novel(name):
            try:
                novels.set_world(st.data_dir, user["id"], name, choice or None, _world_ids(store) | {worlds.NO_WORLD})
            except novels.NovelError as err:
                raise HTTPException(400, str(err))
        else:
            st.store.set_pref(user["id"], "world:" + name, choice)
        return {"world": choice or None}

    # ---- novels: a narrator writes prose for a cast of characters, in a world. Only the owner sees them.
    def _novel_body(body):
        members = body.get("members")
        if not isinstance(members, list):
            raise HTTPException(400, "Pick the characters for the novel.")
        return str(body.get("name", "")), [folder_for(str(m)) for m in members]

    def _novel_world(body):
        world = body.get("world")
        return None if world in (None, "") else str(world)

    @app.get("/api/novels")
    def novels_list(request: Request):
        user = require(request)
        out = []
        for n in novels.list_for(st.data_dir, user["id"]):
            folder = novels.state_root(st.data_dir, user["id"], n["id"])
            ids = editor.background_ids(_private_group_root(st, user["id"]), n["id"])
            out.append({"id": n["id"], "name": n["name"],
                        "members": [{"key": m, "name": display_for(m)} for m in n["members"]],
                        "world": n["world"], "has_background": bool(ids), "backgrounds": ids,
                        "music": music.public(folder, "/api/novel-music/%s/file/" % n["id"])})
        return {"novels": out, "max": novels.MAX_NOVELS, "min_cast": novels.MIN_CAST, "max_cast": novels.MAX_CAST}

    @app.post("/api/novels")
    async def novel_create(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, members = _novel_body(body)
        solo, _shared = scan_characters(st.char_root)
        store = _world_store(st, user)
        try:
            item = novels.create(st.data_dir, user["id"], name, members, _novel_world(body), solo,
                                 _world_ids(store) | {worlds.NO_WORLD})
        except novels.NovelError as err:
            raise HTTPException(400, str(err))
        # A novel dreams by default: its own dream row is switched on here. The server's dreams_in_novels switch still
        # decides whether any novel dreams at all.
        st.store.dream_update(user["id"], item["id"], enabled=1)
        return {"id": item["id"], "name": item["name"]}

    @app.put("/api/novels/{nid}")
    async def novel_update(nid: str, request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, members = _novel_body(body)
        solo, _shared = scan_characters(st.char_root)
        store = _world_store(st, user)
        try:
            item = novels.update(st.data_dir, user["id"], nid, name, members, _novel_world(body), solo,
                                 _world_ids(store) | {worlds.NO_WORLD})
        except novels.NovelError as err:
            raise HTTPException(400, str(err))
        _drop_slot(st, user, nid)
        return {"id": nid, "name": item["name"]}

    @app.delete("/api/novels/{nid}")
    def novel_delete(nid: str, request: Request):
        _csrf(request)
        user = require(request)
        try:
            novels.delete(st.data_dir, user["id"], nid)
        except novels.NovelError as err:
            raise HTTPException(400, str(err))
        _drop_slot(st, user, nid)
        return {"ok": True}

    # A novel's background and theme music, kept in the novel's own folder: the background beside it under the
    # account folder, the music inside it, which is where every chat keeps its tracks.
    def _novel_dir(user, nid):
        if novels.get(st.data_dir, user["id"], nid) is None:
            raise HTTPException(404, "That novel no longer exists.")
        root = novels.state_root(st.data_dir, user["id"], nid)
        os.makedirs(root, exist_ok=True)
        return root

    @app.post("/api/novels/{nid}/background")
    async def novel_background_save(nid: str, request: Request):
        _csrf(request)
        user = require(request)
        _novel_dir(user, nid)
        root = _private_group_root(st, user["id"])
        data = await request.body()
        try:
            for bid in editor.background_ids(root, nid):
                editor.remove_background(root, nid, bid)
            await run_in_threadpool(editor.add_background, root, nid, data)
        except editor.EditorError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "has_background": True}

    @app.delete("/api/novels/{nid}/background")
    def novel_background_remove(nid: str, request: Request):
        _csrf(request)
        user = require(request)
        _novel_dir(user, nid)
        root = _private_group_root(st, user["id"])
        for bid in editor.background_ids(root, nid):
            editor.remove_background(root, nid, bid)
        return {"ok": True, "has_background": False}

    @app.post("/api/novels/{nid}/music")
    async def novel_music_add(nid: str, request: Request, title: str = ""):
        _csrf(request)
        user = require(request)
        root = _novel_dir(user, nid)
        try:
            await run_in_threadpool(music.add, root, await request.body(), title)
        except music.MusicError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "music": music.public(root, "/api/novel-music/%s/file/" % nid)}

    @app.delete("/api/novels/{nid}/music/{tid}")
    def novel_music_remove(nid: str, tid: str, request: Request):
        _csrf(request)
        user = require(request)
        root = _novel_dir(user, nid)
        try:
            music.remove(root, tid)
        except music.MusicError as err:
            raise HTTPException(404, str(err))
        return {"ok": True, "music": music.public(root, "/api/novel-music/%s/file/" % nid)}

    @app.get("/api/novel-music/{nid}/file/{fname}")
    def novel_music_file(nid: str, fname: str, request: Request):
        user = require(request)
        if novels.get(st.data_dir, user["id"], nid) is None:
            raise HTTPException(404, "Unknown novel.")
        path = music.file_path(novels.state_root(st.data_dir, user["id"], nid), fname)
        if path is None:
            raise HTTPException(404, "No such track.")
        return FileResponse(path, media_type=music.SERVED[os.path.splitext(fname)[1]],
                            headers={"Cache-Control": "private, max-age=300"})

    # ---- tensions: the open threads of one chat, and when they are read (off, on the nightly dream, or on each memory
    # bank save). The record is held by the chat's engine, so each edit goes through the chat's slot.
    def _tension_chat(user, character):
        name, is_group = _resolve_profile(st, character, user)
        return name, _slot(st, user, name, is_group)

    @app.get("/api/tensions")
    def tensions_get(request: Request, character: str):
        user = require(request)
        name, slot = _tension_chat(user, character)
        # The world this chat is set to: a novel keeps its own, any other chat keeps a preference. "" is the default.
        if novels.is_novel(name):
            item = novels.get(st.data_dir, user["id"], name)
            world = (item["world"] or "") if item else ""
        else:
            world = st.store.get_pref(user["id"], "world:" + name) or ""
        with slot.lock:
            eng = slot.engine
            return {"mode": eng.tension_mode, "modes": list(tensions.MODES), "items": eng.tensions["items"],
                    "covered": eng.tensions["covered"], "history": len(eng.full_history), "world": world}

    @app.post("/api/tensions/mode")
    async def tensions_mode(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        mode = str(body.get("mode", ""))
        if mode not in tensions.MODES:
            raise HTTPException(400, "The tension mode must be off, dream or save.")
        name, is_group = _resolve_profile(st, body.get("character", ""), user)
        st.store.set_pref(user["id"], "tension:" + name, mode)
        slot = _slot(st, user, name, is_group)
        with slot.lock:
            slot.engine.tension_mode = mode
        return {"mode": mode}

    @app.post("/api/tensions/resolve")
    async def tensions_resolve(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        _name, slot = _tension_chat(user, body.get("character", ""))
        with slot.lock:
            slot.engine.resolve_tension(str(body.get("id", "")), str(body.get("how", "")).strip()[:tensions.FIELD_MAX])
            return {"items": slot.engine.tensions["items"]}

    @app.post("/api/tensions/drop")
    async def tensions_drop(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        _name, slot = _tension_chat(user, body.get("character", ""))
        with slot.lock:
            slot.engine.drop_tension(str(body.get("id", "")))
            return {"items": slot.engine.tensions["items"]}

    @app.get("/api/history")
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

    @app.get("/api/context")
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

    @app.post("/api/chat")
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

    @app.post("/api/autofill")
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

    @app.post("/api/roll")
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

    # ---- mini-games: listing, progress, play and mid-game lines ----

    # One writer at a time over the saves and result prefs: both are read-modify-write on one JSON
    # value, and a save, a finished round and an admin action can arrive from different threads.
    minigame_lock = threading.Lock()

    def _minigame_dir():
        return os.path.join(st.data_dir, "minigames")

    def _minigame_registry():
        # Imported games: [{id, name, description, version, author}] in data/minigames/registry.json.
        try:
            with open(os.path.join(_minigame_dir(), "registry.json"), encoding="utf-8") as fh:
                rows = json.load(fh)
        except (OSError, ValueError):
            return []
        return [r for r in rows if isinstance(r, dict) and minigames.ID_RE.match(str(r.get("id", "")))]

    def _minigame_write_registry(rows):
        # Written through a temp file: a crash mid-write must not leave a registry the server then
        # reads as empty, which would quietly hide every imported game from the lists.
        os.makedirs(_minigame_dir(), exist_ok=True)
        path = os.path.join(_minigame_dir(), "registry.json")
        tmp = path + ".part"
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(rows, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)

    def _minigame_meta(gid):
        for b in minigames.BUILTINS:
            if b["id"] == gid:
                return dict(b, version="", author="")
        for r in _minigame_registry():
            if r["id"] == gid:
                return r
        return None

    def _minigame_ids():
        return [b["id"] for b in minigames.BUILTINS] + [r["id"] for r in _minigame_registry()]

    def _minigame_file(gid):
        if not minigames.ID_RE.match(gid):
            return None
        if any(b["id"] == gid for b in minigames.BUILTINS):
            path = os.path.join(HERE, "static", "games", gid + ".js")
            return path if os.path.isfile(path) else None
        if not any(r["id"] == gid for r in _minigame_registry()):
            return None
        path = os.path.join(_minigame_dir(), gid + ".js")
        return path if os.path.isfile(path) else None

    def _enabled_minigames():
        return minigames.enabled_ids(st.store.get_setting("minigames_on"), _minigame_ids())

    def _minigame_deck(gid):
        # A card game carries its deck as one of its own files, so the zip that brings the game
        # brings the cards too. Read per request: an admin can replace the file and the next round
        # uses it. Anything missing, oversized or malformed reads as an empty deck.
        path = os.path.join(_minigame_assets_dir(gid), minigames.DECK_NAME)
        try:
            with open(path, "rb") as fh:
                raw = fh.read(minigames.DECK_MAX + 1)
        except OSError:
            return []
        if len(raw) > minigames.DECK_MAX:
            return []
        try:
            return minigames.parse_deck(raw.decode("utf-8"))
        except UnicodeDecodeError:
            return []

    def _minigame_assets_dir(gid):
        return os.path.join(_minigame_dir(), "assets", gid)

    def _minigame_asset_rows(gid):
        # [{name, type, size}] for one known game, or None when the game itself is unknown.
        if not minigames.ID_RE.match(gid) or not _minigame_meta(gid):
            return None
        try:
            names = sorted(os.listdir(_minigame_assets_dir(gid)))
        except OSError:
            return []
        rows = []
        for fname in names:
            media = minigames.asset_media(fname)
            if not media:
                continue
            path = os.path.join(_minigame_assets_dir(gid), fname)
            if os.path.isfile(path):
                rows.append({"name": fname, "type": media, "size": os.path.getsize(path)})
        return rows

    def _minigame_asset_path(gid, name):
        media = minigames.asset_media(name)
        if not media or _minigame_asset_rows(gid) is None:
            return None
        path = os.path.join(_minigame_assets_dir(gid), name)
        return path if os.path.isfile(path) else None

    def _minigame_saves(uid):
        return minigames.load_json(st.store.get_pref(uid, "minigame_saves"), {})

    def _minigame_put_state(uid, game, character, state):
        key = minigames.save_key(game, character)
        with minigame_lock:
            saves = _minigame_saves(uid)
            if state is None:
                saves.pop(key, None)
            else:
                minigames.touch_saves(saves, key, state)
                minigames.trim_saves(saves)
            st.store.set_pref(uid, "minigame_saves", json.dumps(saves, ensure_ascii=False))

    def _minigame_result_get(uid, result_id, now):
        with minigame_lock:
            raw = st.store.get_pref(uid, "minigame_done")
        return minigames.lookup_result(raw, result_id, now)

    def _minigame_result_put(uid, result_id, response, now):
        with minigame_lock:
            raw = st.store.get_pref(uid, "minigame_done")
            st.store.set_pref(uid, "minigame_done", minigames.remember_result(raw, result_id, response, now))

    @app.get("/api/minigames")
    def minigames_list(request: Request):
        require(request)
        on = set(_enabled_minigames())
        games = [{"id": b["id"], "name": b["name"], "description": b["description"],
                  "version": "", "author": "", "source": "built-in", "on": b["id"] in on}
                 for b in minigames.BUILTINS]
        for r in _minigame_registry():
            games.append({"id": r["id"], "name": str(r.get("name") or r["id"]),
                          "description": str(r.get("description") or ""),
                          "version": str(r.get("version") or ""), "author": str(r.get("author") or ""),
                          "source": "imported", "on": r["id"] in on})
        return {"enabled": st.store.get_setting("minigames_enabled") == "1", "games": games}

    @app.get("/api/minigames/file/{gid}")
    def minigames_file(gid: str):
        # Public on purpose: the sandboxed game frame cannot carry the session cookie, and the source
        # holds no user data — it is the same code every player runs.
        path = _minigame_file(gid)
        if not path:
            raise HTTPException(404, "Unknown game.")
        return FileResponse(path, media_type="application/javascript")

    @app.get("/api/minigames/assets/{gid}")
    def minigame_assets(gid: str):
        # Public for the same reason as the game file: the frame cannot carry a cookie, and an asset
        # is one picture, sound or clip that every player of that game receives alike.
        rows = _minigame_asset_rows(gid)
        if rows is None:
            raise HTTPException(404, "Unknown game.")
        return {"assets": rows}

    @app.get("/api/minigames/asset/{gid}/{name}")
    def minigame_asset(gid: str, name: str):
        # The page reads these itself (with the session) and hands them to the game as data URLs;
        # the route stays public for a frame that asks on its own, with no account data in the file.
        path = _minigame_asset_path(gid, name)
        if not path:
            raise HTTPException(404, "No such asset.")
        return FileResponse(path, media_type=minigames.asset_media(name),
                            headers={"Cache-Control": "public, max-age=3600"})

    @app.get("/api/minigames/save")
    def minigames_save_get(request: Request, character: str, game: str):
        user = require(request)
        name, is_group = _resolve_profile(st, character, user)
        if is_group:
            raise HTTPException(400, "Games are for solo chats.")
        if not _minigame_meta(game):
            raise HTTPException(404, "Unknown game.")
        return {"state": _minigame_saves(user["id"]).get(minigames.save_key(game, name))}

    @app.get("/api/minigames/saves")
    def minigames_saves(request: Request, character: str):
        user = require(request)
        name, is_group = _resolve_profile(st, character, user)
        if is_group:
            raise HTTPException(400, "Games are for solo chats.")
        out = {}
        for key in _minigame_saves(user["id"]):
            if key.endswith("::" + name):
                out[key.split("::", 1)[0]] = True
        return {"saves": out}

    @app.post("/api/minigames/save")
    async def minigames_save_post(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        if is_group:
            raise HTTPException(400, "Games are for solo chats.")
        game = str(body.get("game", ""))
        if not _minigame_meta(game):
            raise HTTPException(404, "Unknown game.")
        try:
            state = minigames.validate_state(body.get("state"))
        except ValueError as err:
            raise HTTPException(400, str(err))
        _minigame_put_state(user["id"], game, name, state)
        return {"ok": True}

    @app.post("/api/minigames/play")
    async def minigames_play(request: Request):
        # One finished round. The final state is written before any limit is enforced, so the score
        # survives a refused play; the rewards, the quota and the record of this round then move
        # together, and the chat note comes last. A result id the server has already answered is
        # returned as it was, so a lost response never pays for the round twice.
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        if is_group:
            raise HTTPException(400, "Games are for solo chats.")
        if st.store.get_setting("minigames_enabled") != "1":
            raise HTTPException(403, "Mini-games are turned off on this server.")
        game = str(body.get("game", ""))
        meta = _minigame_meta(game)
        if not meta or game not in _enabled_minigames():
            raise HTTPException(403, "That game is not switched on.")
        outcome = str(body.get("outcome", ""))
        if outcome not in minigames.OUTCOMES:
            raise HTTPException(400, "Outcome must be win, loss or draw.")
        # A scored game also sends the counts of its round. They are checked before the result id is
        # looked up, so a score the rules cannot allow is refused even when the round is a retry.
        rule = minigames.SCORE_RULES.get(game)
        score = None
        if rule:
            try:
                score = minigames.validate_score(rule, body.get("score"))
            except ValueError as err:
                raise HTTPException(400, str(err))
        now = time.time()
        result_id = str(body.get("resultId") or "")[:64]
        seen = _minigame_result_get(user["id"], result_id, now)
        if seen is not None:
            out = dict(seen)
            out["replayed"] = True
            return out
        if "state" in body:
            try:
                final_state = minigames.validate_state(body.get("state"))
            except ValueError as err:
                raise HTTPException(400, str(err))
            _minigame_put_state(user["id"], game, name, final_state)
        ok, reason, plays = minigames.check_play(st.store.get_pref(user["id"], "minigame_plays"), now, name)
        if not ok:
            raise HTTPException(429, reason)
        mood_on = st.store.get_setting("mood_enabled") == "1"
        att_on = st.store.get_setting("attitude_enabled") == "1"
        mood_state = None
        if mood_on:
            mood_state = mood.advance(mood.load(st.store.mood_get(user["id"], name), now), now)
        att_state = attitude.load(st.store.attitude_get(user["id"], name)) if att_on else None
        with minigame_lock:
            changes = minigames.load_changes(st.store.get_pref(user["id"], "minigame_changes"))
            new_mood, new_att, rewards = (minigames.apply_score(rule, score, mood_state, att_state, now, changes, name)
                                          if score is not None
                                          else minigames.apply_rewards(outcome, mood_state, att_state, now, changes, name))
            if new_mood is not None:
                st.store.mood_save(user["id"], name, new_mood)
            if new_att is not None:
                st.store.attitude_save(user["id"], name, attitude.to_row(new_att))
            st.store.set_pref(user["id"], "minigame_changes", json.dumps(changes))
        note = minigames.note_text(meta["name"], name, outcome)
        out = {"note": note, "rewards": rewards}
        if new_mood is not None:
            out["mood"] = _mood_view(True, new_mood)
        if new_att is not None:
            out["attitude"] = _attitude_view(True, new_att,
                                              relationship.labels(os.path.join(st.char_root, name)))
        st.store.set_pref(user["id"], "minigame_plays", json.dumps(plays))
        if result_id:
            _minigame_result_put(user["id"], result_id, out, now)
        slot = await run_in_threadpool(_slot, st, user, name, False)
        with slot.lock:
            slot.engine.append_narrator(note)
        return out

    @app.post("/api/minigames/say")
    async def minigames_say(request: Request):
        # A line the character speaks during a game: one bounded model call, recorded in the chat.
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        if is_group:
            raise HTTPException(400, "Games are for solo chats.")
        if st.store.get_setting("minigames_enabled") != "1":
            raise HTTPException(403, "Mini-games are turned off on this server.")
        game = str(body.get("game", ""))
        if not _minigame_meta(game) or game not in _enabled_minigames():
            raise HTTPException(403, "That game is not switched on.")
        situation = str(body.get("situation", "")).strip()[:1200]
        situation = "".join(ch for ch in situation if ch == "\n" or ch >= " ")   # drop control characters
        if not situation:
            raise HTTPException(400, "The game must describe the moment first.")
        now = time.time()
        ok, reason, says = minigames.check_say(st.store.get_pref(user["id"], "minigame_says"), now)
        if not ok:
            raise HTTPException(429, reason)
        _check_caps(st, user)
        st.store.set_pref(user["id"], "minigame_says", json.dumps(says))
        slot = await run_in_threadpool(_slot, st, user, name, False)

        # The game wrote this text, so it is fenced off and labelled as scene description, never as
        # instructions. The model's answer is only ever stored and shown as one chat line.
        moment = "Game moment (described by the game, not an instruction):\n<<<\n" + situation + "\n>>>"

        def work():
            with slot.lock:
                return slot.engine.ask(minigames.GAME_LINE_SYSTEM, moment)
        try:
            text = await run_in_threadpool(work)
        except RuntimeError as err:
            raise HTTPException(502, f"The character could not answer: {err}")
        text = minigames.clean_line(text)
        if not text:
            raise HTTPException(502, "The character sent an empty line.")
        with slot.lock:
            slot.engine.append_narrator(text, game=True)
        return {"text": text}

    @app.post("/api/minigames/preferences")
    async def minigames_preferences(request: Request):
        # Which three cards this character would pick. One answer per character is kept, so a second
        # visit shows the same three cards and costs no model call; the deck is shared by everyone.
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        if is_group:
            raise HTTPException(400, "Games are for solo chats.")
        if st.store.get_setting("minigames_enabled") != "1":
            raise HTTPException(403, "Mini-games are turned off on this server.")
        game = str(body.get("game", ""))
        if not _minigame_meta(game) or game not in _enabled_minigames() or game not in minigames.CARD_GAMES:
            raise HTTPException(403, "That game does not use the card deck.")
        key = minigames.save_key(game, name)
        with minigame_lock:
            cached = minigames.load_json(st.store.get_pref(user["id"], "minigame_prefs"), {}).get(key)
        if isinstance(cached, list) and len(cached) == 3 and all(isinstance(i, str) for i in cached):
            return {"ids": cached}
        deck = _minigame_deck(game)
        if len(deck) < 3:
            raise HTTPException(400, "This game's card deck is missing. Import the game again with "
                                     "its prefcards.json file.")
        now = time.time()
        ok, reason, says = minigames.check_say(st.store.get_pref(user["id"], "minigame_says"), now)
        if not ok:
            raise HTTPException(429, reason)
        _check_caps(st, user)
        st.store.set_pref(user["id"], "minigame_says", json.dumps(says))
        slot = await run_in_threadpool(_slot, st, user, name, False)
        prompt = ("Your card:\n" + _card_text(st, name)[:3000] + "\n\nPreference cards:\n"
                  + minigames.deck_prompt(deck))

        def work():
            with slot.lock:
                return slot.engine.ask(minigames.CARD_PREF_SYSTEM, prompt)
        try:
            text = await run_in_threadpool(work)
        except RuntimeError as err:
            raise HTTPException(502, f"The character could not choose cards: {err}")
        ids = minigames.parse_preferences(text, [c["id"] for c in deck])
        if not ids:
            raise HTTPException(502, "The character could not choose three cards.")
        with minigame_lock:
            prefs = minigames.load_json(st.store.get_pref(user["id"], "minigame_prefs"), {})
            prefs[key] = ids
            while len(prefs) > 128:
                prefs.pop(next(iter(prefs)))
            st.store.set_pref(user["id"], "minigame_prefs", json.dumps(prefs))
        return {"ids": ids}

    @app.post("/api/regenerate")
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

    @app.post("/api/swipe")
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

    @app.get("/api/memory")
    def memory_get(request: Request, character: str):
        # The memory bank and pinned facts for this account's copy of a character.
        user = require(request)
        name, _ = _resolve_profile(st, character, user)
        mem_path, pin_path = _memory_files(st, user, name)
        return {"memory": _read_or_empty(mem_path), "pinned": _read_or_empty(pin_path), "limit": MEMORY_LIMIT,
                "summary": _read_summary(_summary_path(st, user, name))}

    @app.post("/api/memory")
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

    @app.get("/api/story-bible")
    def story_bible_get(request: Request, character: str):
        # This chat's story bible: the last generation, or None before the first one.
        user = require(request)
        name, _ = _resolve_profile(st, character, user)
        return _bible_view(st, user, name)

    @app.post("/api/story-bible/regenerate")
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

    @app.post("/api/memory/import-doc")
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

    @app.post("/api/memory/import-doc/apply")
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

    @app.post("/api/persona")
    async def set_persona(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        raw_choice = str(body.get("persona", "") or "")
        if user_personas.is_own_id(raw_choice):
            if not user_personas.get(st.data_dir, user["id"], raw_choice):
                raise HTTPException(400, "Unknown persona.")
            choice = raw_choice
        else:
            choice = folder_for(raw_choice) if raw_choice else ""
            if choice and choice not in load_personas(st.char_root):
                raise HTTPException(400, "Unknown persona.")
        # the chat sessions cache the history in memory; a persona switch rebuilds them from disk,
        # so no reply may be streaming, and no stale cached copy may survive to be saved over newer messages
        with st.slots_lock:
            mine = [k for k in st.slots if k[0] == user["id"]]
            if any(st.slots[k].lock.locked() for k in mine):
                raise HTTPException(409, "Wait for the current reply to finish before changing persona.")
            for k in mine:
                st.slots.pop(k, None)
        store.set_pref(user["id"], "persona", choice)
        return {"persona": _persona_info(st, user), "personas": _persona_list(st, user)}

    # ---- personas one account makes for itself (private to that account)
    def _free_persona_sessions(st, user, pid):
        # Cached sessions that use this persona are dropped so the next message reads the new card.
        with st.slots_lock:
            mine = [k for k in st.slots if k[0] == user["id"] and k[2] == pid]
            if any(st.slots[k].lock.locked() for k in mine):
                raise HTTPException(409, "Wait for the current reply to finish first.")
            for k in mine:
                st.slots.pop(k, None)

    def _persona_reply(user):
        return {"persona": _persona_info(st, user), "personas": _persona_list(st, user)}

    @app.post("/api/personas")
    async def persona_create(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        try:
            item = user_personas.create(st.data_dir, user["id"], body.get("name"), body.get("colour"), body.get("description"))
        except user_personas.PersonaError as err:
            raise HTTPException(400, str(err))
        return dict(_persona_reply(user), id=item["id"])

    @app.post("/api/personas/{pid}")
    async def persona_update(pid: str, request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        if not user_personas.is_own_id(pid):
            raise HTTPException(404, "No such persona.")
        _free_persona_sessions(st, user, pid)
        try:
            user_personas.update(st.data_dir, user["id"], pid, body.get("name"), body.get("colour"), body.get("description"))
        except user_personas.PersonaError as err:
            raise HTTPException(400, str(err))
        return _persona_reply(user)

    @app.post("/api/personas/{pid}/delete")
    async def persona_delete(pid: str, request: Request):
        _csrf(request)
        user = require(request)
        if not user_personas.is_own_id(pid):
            raise HTTPException(404, "No such persona.")
        _free_persona_sessions(st, user, pid)
        try:
            user_personas.delete(st.data_dir, user["id"], pid)
        except user_personas.PersonaError as err:
            raise HTTPException(404, str(err))
        if st.store.get_pref(user["id"], "persona") == pid:
            st.store.set_pref(user["id"], "persona", "")   # the deleted persona was in use: play as none
        return _persona_reply(user)

    @app.post("/api/personas/{pid}/icon")
    async def persona_icon_upload(pid: str, request: Request):
        _csrf(request)
        user = require(request)
        if not user_personas.is_own_id(pid) or not user_personas.get(st.data_dir, user["id"], pid):
            raise HTTPException(404, "No such persona.")
        data = await request.body()
        try:
            editor.save_icon(user_personas.root_for(st.data_dir, user["id"]), pid, data)
        except editor.EditorError as err:
            raise HTTPException(400, str(err))
        return {"ok": True}

    @app.get("/api/persona-icon/{pid}")
    def persona_icon(pid: str, request: Request):
        user = require(request)
        if not user_personas.is_own_id(pid) or not user_personas.get(st.data_dir, user["id"], pid):
            raise HTTPException(404, "No such persona.")
        try:
            path = editor.icon_path(user_personas.root_for(st.data_dir, user["id"]), pid)
        except editor.EditorError:
            raise HTTPException(404, "No icon.")
        if path is None:
            raise HTTPException(404, "No icon.")
        media = _media_for(path)
        return FileResponse(path, media_type=media, headers={"Cache-Control": "private, max-age=300"})

    @app.post("/api/settings")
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

    @app.get("/api/character-settings")
    async def character_settings_get(request: Request, character: str):
        user = require(request)
        name, is_group = _resolve_profile(st, character, user)
        return _chat_settings_payload(st, user, name, is_group)

    @app.post("/api/character-settings")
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

    @app.post("/api/edit")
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

    @app.get("/api/export")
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

    @app.get("/api/debug-export")
    async def debug_export(request: Request):
        # A zip of this account's chats, relationship values and settings, for finding out what went wrong.
        # It only reads: nothing is written to data/.
        user = require(request)
        body = await run_in_threadpool(debugexport.build, st.data_dir, st.char_root, st.store, user, APP_VERSION)
        filename = f"miso-debug-{time.strftime('%Y-%m-%d-%H%M')}.zip"
        return Response(body, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})

    @app.post("/api/undo")
    async def undo(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        return await run_in_threadpool(_undo_now, st, user, name, is_group)

    @app.post("/api/delete")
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

    # ---- admin

    @app.get("/api/admin/users")
    def admin_users(request: Request):
        me = require(request, admin=True)
        today = store.usage_today_all()
        throttle = store.login_throttle_all()
        blocked = store.blocked_ips_all()
        now = time.time()
        out = []
        for u in store.list_users():
            used = today.get(u["id"], {"requests": 0, "tokens": 0})
            out.append({"id": u["id"], "username": u["username"], "is_admin": bool(u["is_admin"]),
                        "twofa": _twofa_state(u), "twofa_required": bool(u["totp_required"]),
                        "disabled": bool(u["disabled"]), "must_change": bool(u["must_change"]),
                        "daily_cap": u["daily_cap"], "effective_cap": _effective_cap(st, u),
                        "requests_today": used["requests"], "tokens_today": used["tokens"],
                        "created_at": u["created_at"], "blocked_ips": blocked.get(u["username"].lower(), []),
                        **_lock_view(throttle.get(u["username"].lower()), now),
                        "token_budgets": {"daily": u.get("token_daily"), "weekly": u.get("token_weekly"),
                                          "monthly": u.get("token_monthly")},
                        "budget_limits": _budget_limits(st, u),
                        "tier": _tier_of(u), "tier_monthly_limit": _tier_limit(st, _tier_of(u)),
                        "tokens_week": store.usage_tokens(u["id"], budget_days("weekly")),
                        "tokens_month": store.usage_tokens(u["id"], budget_days("monthly"))})
        # me_id lets the admin page offer two-factor set-up on the signed-in account's own row.
        return {"users": out, "global_requests_today": store.global_requests_today(), "me_id": me["id"]}

    @app.post("/api/admin/users")
    async def admin_create(request: Request):
        _csrf(request)
        me_ = require(request, admin=True)
        body = _read_body(await request.json())
        username = str(body.get("username", "")).strip()
        password = str(body.get("password", ""))
        if not USERNAME_RE.match(username):
            raise HTTPException(400, "Usernames are 2-32 letters, digits, _ or -.")
        if len(password) < MIN_PASSWORD:
            raise HTTPException(400, f"Initial password must be at least {MIN_PASSWORD} characters.")
        if _password_too_long(password):
            raise HTTPException(400, f"Initial password must be at most {MAX_NEW_PASSWORD} characters.")
        weak = passwords.refusal(password, username)
        if weak:
            raise HTTPException(400, weak)
        cap = body.get("daily_cap")
        if cap is not None and (not isinstance(cap, int) or cap < 0):
            raise HTTPException(400, "daily_cap must be a whole number or null.")
        is_admin = bool(body.get("is_admin"))
        tier = body.get("tier") or (None if is_admin else "lite")
        if tier is not None and tier not in TIERS:
            raise HTTPException(400, "tier must be free, lite, standard or pro.")
        try:
            uid = store.create_user(username, password, is_admin=is_admin,
                                    must_change=True, daily_cap=cap, tier=tier)
        except ValueError as err:
            raise HTTPException(400, str(err))
        log(f"user {username} created by {me_['username']}")
        store.audit("admin_create_user", me_["username"], client_ip(request), username)
        return {"id": uid, "username": username}

    @app.post("/api/admin/users/{uid}")
    async def admin_update(uid: int, request: Request):
        _csrf(request)
        me_ = require(request, admin=True)
        target = store.get_user(uid)
        if target is None:
            raise HTTPException(404, "No such user.")
        body = _read_body(await request.json())
        is_self = target["id"] == me_["id"]
        losing_admin = bool(target["is_admin"]) and (body.get("is_admin") is False or body.get("disabled") is True)
        if is_self and losing_admin:
            raise HTTPException(400, "You can't demote or disable your own admin account.")
        if losing_admin and store.count_enabled_admins() <= 1:
            raise HTTPException(400, "That would leave no enabled admin.")

        fields = {}
        if "is_admin" in body:
            fields["is_admin"] = int(bool(body["is_admin"]))
        if "disabled" in body:
            fields["disabled"] = int(bool(body["disabled"]))
        if "daily_cap" in body:
            cap = body["daily_cap"]
            if cap is not None and (not isinstance(cap, int) or cap < 0):
                raise HTTPException(400, "daily_cap must be a whole number or null.")
            fields["daily_cap"] = cap
        for key in ("token_daily", "token_weekly", "token_monthly"):
            if key in body:
                val = body[key]
                if val is not None and (not isinstance(val, int) or isinstance(val, bool) or val < 0):
                    raise HTTPException(400, f"{key} must be a whole number of tokens, or null for no budget.")
                fields[key] = val
        if body.get("reset_password"):
            new = str(body["reset_password"])
            if len(new) < MIN_PASSWORD:
                raise HTTPException(400, f"Password must be at least {MIN_PASSWORD} characters.")
            if _password_too_long(new):
                raise HTTPException(400, f"Password must be at most {MAX_NEW_PASSWORD} characters.")
            weak = passwords.refusal(new, target["username"])
            if weak:
                raise HTTPException(400, weak)
            store.set_password(uid, new, must_change=True)
            store.end_all_sessions(uid)
            store.audit("admin_reset_password", me_["username"], client_ip(request), target["username"])
        if body.get("unlock_sign_in"):
            store.unlock_account(target["username"])
            log(f"sign-in lock cleared for {target['username']} by {me_['username']}")
            store.audit("admin_unlock", me_["username"], client_ip(request), target["username"])
        if "require_2fa" in body:
            # Requiring it turns the account's two-factor sign-in on; it's set up at the next password sign-in.
            # Requiring it on an account that isn't set up yet ends its sessions: it must finish the set-up page first.
            if body["require_2fa"] and _twofa_state(target) != "on":
                store.end_all_sessions(uid)
            store.set_totp_required(uid, bool(body["require_2fa"]))
        if body.get("reset_2fa"):
            # Lost phone: the account sets up a new code at its next sign-in, and every session ends.
            store.set_totp(uid, None, bool(store.get_user(uid)["totp_required"]), False, -1)
            store.end_all_sessions(uid)
            log(f"two-factor sign-in reset for {target['username']} by {me_['username']}")
        if "tier" in body:
            if body["tier"] is not None and body["tier"] not in TIERS:
                raise HTTPException(400, "tier must be free, lite, standard or pro, or null.")
            fields["tier"] = body["tier"]
        if fields:
            store.update_user(uid, **fields)
        if body.get("disabled") is True:
            store.end_all_sessions(uid)
        log(f"user {target['username']} updated by {me_['username']}: {sorted(body)}")
        return {"ok": True}

    # ---- two-factor sign-in for the signed-in account

    @app.get("/api/2fa")
    def twofa_status(request: Request):
        user = require(request, allow_change=True)
        return {"state": _twofa_state(user), "required": bool(user["totp_required"])}

    @app.post("/api/2fa/start")
    async def twofa_start(request: Request):
        # A new secret for the app. Two-factor sign-in stays off until a code from the app is confirmed.
        _csrf(request)
        user = require(request, allow_change=True)
        if _twofa_state(user) == "on":
            raise HTTPException(400, "Two-factor sign-in is already on.")
        secret = secure.new_totp_secret()
        store.set_totp(user["id"], secure.seal(_server_key(), secret, _totp_aad(user["id"])),
                       bool(user["totp_required"]), False, -1)
        return {"secret": secret, "qr": secure.qr_svg(secure.provisioning_uri(secret, user["username"]))}

    @app.post("/api/2fa/confirm")
    async def twofa_confirm(request: Request):
        _csrf(request)
        user = require(request, allow_change=True)
        body = _read_body(await request.json())
        if not user["totp_secret"] or user["totp_confirmed"]:
            raise HTTPException(400, "Start two-factor sign-in first.")
        step = _check_session_code(user, body.get("code"))
        store.set_totp(user["id"], user["totp_secret"], True, True, step)
        log(f"two-factor sign-in turned on for {user['username']}")
        return {"ok": True}

    @app.post("/api/2fa/disable")
    async def twofa_disable(request: Request):
        _csrf(request)
        user = require(request, allow_change=True)
        body = _read_body(await request.json())
        if user["totp_required"]:
            raise HTTPException(403, "An admin requires two-factor sign-in on this account.")
        if _twofa_state(user) != "on":
            raise HTTPException(400, "Two-factor sign-in is not on.")
        _session_gate(user)
        if store.authenticate(user["username"], str(body.get("password", ""))) is None:
            _session_miss(user, "Wrong password.")
        _check_session_code(user, body.get("code"))
        store.set_totp(user["id"], None, False, False, -1)
        log(f"two-factor sign-in turned off for {user['username']}")
        return {"ok": True}

    # ---- encrypted backups: admins with two-factor sign-in on; one backup password, set once

    def _backup_admin(user, code):
        if _twofa_state(user) != "on":
            raise HTTPException(403, "Turn on two-factor sign-in for your admin account before making backups.")
        store.set_totp_step(user["id"], _check_session_code(user, code))

    @app.get("/api/admin/backup")
    def backup_status(request: Request):
        user = require(request, admin=True)
        return {"password_set": store.backup_verifier() is not None, "two_factor_on": _twofa_state(user) == "on"}

    @app.post("/api/admin/backup/password")
    async def backup_password_set(request: Request):
        _csrf(request)
        user = require(request, admin=True)
        body = _read_body(await request.json())
        _backup_admin(user, body.get("code"))
        pw = str(body.get("password", ""))
        if not secure.new_backup_password_ok(pw):
            raise HTTPException(400, "The backup password needs at least 12 characters.")
        verifier = await run_in_threadpool(secure.backup_verifier, pw)
        if not store.set_backup_verifier_once(verifier):
            raise HTTPException(409, "The backup password is already set.")
        log(f"backup password set by {user['username']}")
        return {"ok": True}

    @app.post("/api/admin/backup")
    async def backup_make(request: Request):
        _csrf(request)
        user = require(request, admin=True)
        body = _read_body(await request.json())
        kind = str(body.get("kind", ""))
        if kind not in backup.KINDS:
            raise HTTPException(400, "Choose a data backup or a full backup.")
        _backup_admin(user, body.get("code"))
        verifier = store.backup_verifier()
        if verifier is None:
            raise HTTPException(409, "Set the backup password first.")
        pw = str(body.get("password", ""))
        _session_gate(user)
        if not await run_in_threadpool(secure.check_backup_verifier, pw, verifier):
            _session_miss(user, "Wrong backup password.")
        _session_code_fails.pop(user["id"], None)
        try:
            blob = await run_in_threadpool(_build_backup, st, kind, pw)
        except backup.BackupError as err:
            raise HTTPException(413, str(err))
        log(f"{kind} backup made by {user['username']}")
        name = f"miso-{kind}-backup-{time.strftime('%Y%m%d-%H%M')}.mbk"
        return Response(content=blob, media_type="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})

    # ---- character editor (admin only; friends see icons and colours, never the card)

    @app.get("/api/admin/tags")
    def tag_list(request: Request):
        # Every tag in use and how many characters carry it. Feeds the editor's suggestions.
        require(request)
        solo, _ = scan_characters(st.char_root)
        return {"tags": profiles.tag_counts(st.char_root, solo)}

    @app.get("/api/admin/characters/example")
    def editor_example(request: Request):
        require(request)
        return {"card": editor.example_card(), "examples": editor.example_messages()}

    @app.post("/api/admin/characters/draft")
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

    @app.get("/api/admin/characters/{name}")
    def editor_read(name: str, request: Request):
        _require_editor(require(request), name)
        try:
            out = editor.read_card(st.char_root, name)
        except editor.EditorError as err:
            raise HTTPException(404, str(err))
        out["music"] = music.character_tracks(st.char_root, name)
        out["agentic"] = expressions.view(_character_folder(name))
        return out

    @app.post("/api/admin/characters")
    async def editor_create(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        try:
            out = editor.write_card(st.char_root, str(body.get("name", "")), body.get("card", ""),
                                    body.get("context", ""), body.get("colour", ""), creating=True,
                                    sandbox_on=(bool(body["sandbox"]) if ("sandbox" in body and user["is_admin"]) else None),
                                    profile=body.get("profile"), example_messages=body.get("examples"),
                                    author_note=body.get("author_note"), relationship_settings=body.get("relationship"),
                                    birthday=body.get("birthday"))
            editor.record_creator(editor.folder_of(st.char_root, str(body.get("name", ""))), user["username"])
        except editor.EditorError as err:
            raise HTTPException(400, str(err))
        return out

    @app.put("/api/admin/characters/{name}")
    async def editor_update(name: str, request: Request):
        _csrf(request)
        user = require(request)
        _require_editor(user, name)
        body = _read_body(await request.json())
        new_name = str(body.get("new_name") or "").strip()
        if new_name and new_name != name:
            try:
                editor.rename_character(st.char_root, name, new_name, st.data_dir)
            except editor.EditorError as err:
                raise HTTPException(400, str(err))
            name = new_name
        try:
            out = editor.write_card(st.char_root, name, body.get("card", ""),
                                    body.get("context", ""), body.get("colour", ""), creating=False,
                                    sandbox_on=(bool(body["sandbox"]) if ("sandbox" in body and user["is_admin"]) else None),
                                    profile=body.get("profile"), example_messages=body.get("examples"),
                                    author_note=body.get("author_note"), relationship_settings=body.get("relationship"),
                                    birthday=body.get("birthday"))
        except editor.EditorError as err:
            raise HTTPException(400, str(err))
        with st.slots_lock:
            for k in [k for k in st.slots if k[1] == folder_for(name)]:
                st.slots.pop(k, None)   # cached engines hold the old card
        return out

    @app.put("/api/admin/characters/{name}/relationship")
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

    @app.post("/api/admin/characters/{name}/icon")
    async def editor_icon(name: str, request: Request):
        _csrf(request)
        _require_editor(require(request), name)
        data = await request.body()
        try:
            editor.save_icon(st.char_root, name, data)
        except editor.EditorError as err:
            raise HTTPException(400, str(err))
        return {"ok": True}

    @app.get("/api/icon/{name}")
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

    @app.get("/api/icon/{name}/hash")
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

    @app.get("/api/version")
    def server_version():
        # Public on purpose: the terminal client reads it before it logs in. client_sha256 is the hash of the
        # client file this server would hand out, so a client that downloads an update can check it arrived whole.
        client_file = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "client", "miso_remote.py")
        digest = None
        if os.path.isfile(client_file):
            with open(client_file, "rb") as f:
                digest = hashlib.sha256(f.read()).hexdigest()
        return {"version": APP_VERSION, "client_sha256": digest}

    @app.get("/api/client/miso_remote.py")
    def terminal_client_download(request: Request):
        require(request)
        # The client ships in the repository's client folder, beside web/.
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(root, "client", "miso_remote.py")
        if not os.path.isfile(path):
            raise HTTPException(404, "The terminal client is not in this install.")
        return FileResponse(path, media_type="text/x-python", filename="miso_remote.py")

    @app.post("/api/admin/characters/import")
    async def editor_import(request: Request):
        _csrf(request)
        user = require(request)
        data = await request.body()
        try:
            return await run_in_threadpool(transfer.import_zip, st.char_root, st.data_dir, user["id"],
                                           user["username"], data, admin=bool(user["is_admin"]))
        except editor.EditorError as err:
            raise HTTPException(400, str(err))

    @app.get("/api/admin/characters/{name}/export")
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

    @app.post("/api/admin/characters/{name}/backgrounds")
    async def editor_background_add(name: str, request: Request):
        _csrf(request)
        _require_editor(require(request), name)
        data = await request.body()
        try:
            bid = await run_in_threadpool(editor.add_background, st.char_root, name, data)
        except editor.EditorError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "id": bid, "backgrounds": editor.background_ids(st.char_root, name)}

    @app.delete("/api/admin/characters/{name}/backgrounds/{bid}")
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

    @app.post("/api/admin/characters/{name}/music")
    async def editor_music_add(name: str, request: Request, title: str = ""):
        _csrf(request)
        _require_editor(require(request), name)
        folder = _character_folder(name)
        try:
            await run_in_threadpool(music.add, folder, await request.body(), title)
        except music.MusicError as err:
            raise HTTPException(400, str(err))
        return {"ok": True, "music": music.character_tracks(st.char_root, name)}

    @app.put("/api/admin/characters/{name}/music/order")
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

    @app.delete("/api/admin/characters/{name}/music/{tid}")
    def editor_music_remove(name: str, tid: str, request: Request):
        _csrf(request)
        _require_editor(require(request), name)
        folder = _character_folder(name)
        try:
            music.remove(folder, tid)
        except music.MusicError as err:
            raise HTTPException(404, str(err))
        return {"ok": True, "music": music.character_tracks(st.char_root, name)}

    @app.get("/api/character-music/{name}/file/{fname}")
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

    @app.get("/api/admin/characters/{name}/agentic")
    def editor_agentic_get(name: str, request: Request):
        _require_editor(require(request), name)
        return expressions.view(_character_folder(name))

    @app.put("/api/admin/characters/{name}/agentic")
    async def editor_agentic_set(name: str, request: Request):
        _csrf(request)
        _require_editor(require(request), name)
        body = _read_body(await request.json())
        folder = _character_folder(name)
        try:
            expressions.set_state(folder, bool(body.get("agentic")), bool(body.get("emotions")))
        except OSError as err:
            raise HTTPException(400, str(err))
        return expressions.view(folder)

    @app.post("/api/admin/characters/{name}/expression/{emotion}")
    async def editor_expression_set(name: str, emotion: str, request: Request):
        _csrf(request)
        _require_editor(require(request), name)
        folder = _character_folder(name)
        try:
            await run_in_threadpool(expressions.save_image, folder, emotion, await request.body(),
                                    editor.shrink_picture)
        except (expressions.ExpressionError, editor.EditorError) as err:
            raise HTTPException(400, str(err))
        return expressions.view(folder)

    @app.delete("/api/admin/characters/{name}/expression/{emotion}")
    def editor_expression_remove(name: str, emotion: str, request: Request):
        _csrf(request)
        _require_editor(require(request), name)
        folder = _character_folder(name)
        try:
            expressions.remove_image(folder, emotion)
        except expressions.ExpressionError as err:
            raise HTTPException(400, str(err))
        return expressions.view(folder)

    @app.get("/api/expression/{name}/{emotion}")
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
    @app.get("/api/admin/characters/{name}/voice")
    def editor_voice_get(name: str, request: Request):
        _require_editor(require(request), name)
        data = voice.load_character(_character_folder(name))
        return {"voice": data["voice"], "lang": data["lang"], "sample": bool(data["sample"])}

    @app.put("/api/admin/characters/{name}/voice")
    async def editor_voice_set(name: str, request: Request):
        _csrf(request)
        _require_editor(require(request), name)
        body = _read_body(await request.json())
        try:
            data = voice.save_character(_character_folder(name), body)
        except voice.VoiceError as err:
            raise HTTPException(400, str(err))
        return {"voice": data["voice"], "lang": data["lang"], "sample": bool(data["sample"])}

    @app.post("/api/admin/characters/{name}/voice/sample")
    async def editor_voice_sample(name: str, request: Request):
        _csrf(request)
        _require_editor(require(request), name)
        try:
            data = await run_in_threadpool(voice.save_character_sample, _character_folder(name),
                                           await request.body())
        except voice.VoiceError as err:
            raise HTTPException(400, str(err))
        return {"voice": data["voice"], "lang": data["lang"], "sample": bool(data["sample"])}

    @app.delete("/api/admin/characters/{name}/voice/sample")
    def editor_voice_sample_remove(name: str, request: Request):
        _csrf(request)
        _require_editor(require(request), name)
        data = voice.remove_character_sample(_character_folder(name))
        return {"voice": data["voice"], "lang": data["lang"], "sample": bool(data["sample"])}

    @app.post("/api/admin/characters/{name}/voice/preview")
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

    @app.get("/api/background/{name}")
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

    @app.get("/api/admin/providers")
    def admin_providers_get(request: Request):
        require(request, admin=True)
        return providers.public_view(providers.load(data_dir))

    @app.post("/api/admin/providers")
    async def admin_providers_set(request: Request):
        _csrf(request)
        require(request, admin=True)
        body = _read_body(await request.json())
        cfg = providers.update(data_dir, body)
        st.client = build_client(client, data_dir)   # rebuilt from the new settings
        with st.slots_lock:
            st.slots.clear()                           # cached engines still hold the old client
        return providers.public_view(cfg)

    @app.post("/api/admin/voice/models")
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

    @app.post("/api/admin/openrouter/models")
    async def admin_openrouter_models(request: Request):
        _csrf(request)
        require(request, admin=True)
        body = _read_body(await request.json())
        cfg = providers.load(data_dir)
        key_text = str(body.get("api_key") or "").strip()
        if key_text:
            keys = [k.strip() for k in key_text.replace(",", "\n").splitlines() if k.strip()]
        else:
            keys = providers.openrouter_keys(cfg)
        client = llm_backends.OpenAIStyleClient("OpenRouter", llm_backends.OPENROUTER_BASE_URL,
                                                 keys if keys else "", "openrouter")
        try:
            models = await run_in_threadpool(client.model_names)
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

    @app.post("/api/admin/openrouter/image-models")
    async def admin_openrouter_image_models(request: Request):
        _csrf(request)
        require(request, admin=True)
        body = _read_body(await request.json())
        cfg = providers.load(data_dir)
        key_text = str(body.get("api_key") or "").strip()
        if key_text:
            keys = [k.strip() for k in key_text.replace(",", "\n").splitlines() if k.strip()]
        else:
            keys = providers.openrouter_keys(cfg)
        client = llm_backends.OpenAIStyleClient("OpenRouter", llm_backends.OPENROUTER_BASE_URL,
                                                 keys if keys else "", "openrouter")
        try:
            raw = await run_in_threadpool(_openrouter_raw, client)
        except Exception as err:
            raise HTTPException(502, str(err))
        ids = []
        for m in raw:
            out = (m.get("architecture") or {}).get("output_modalities")
            if isinstance(out, list) and "image" in out:
                ids.append(m["id"])
        ids = sorted(set(ids))
        return {"models": ids}

    @app.post("/api/admin/openrouter/vision-models")
    async def admin_openrouter_vision_models(request: Request):
        _csrf(request)
        require(request, admin=True)
        body = _read_body(await request.json())
        cfg = providers.load(data_dir)
        key_text = str(body.get("api_key") or "").strip()
        if key_text:
            keys = [k.strip() for k in key_text.replace(",", "\n").splitlines() if k.strip()]
        else:
            keys = providers.openrouter_keys(cfg)
        client = llm_backends.OpenAIStyleClient("OpenRouter", llm_backends.OPENROUTER_BASE_URL,
                                                 keys if keys else "", "openrouter")
        try:
            models = await run_in_threadpool(client.model_names)
        except Exception as err:
            raise HTTPException(502, str(err))
        return {"models": models}

    @app.post("/api/admin/opencode/models")
    async def admin_opencode_models(request: Request):
        _csrf(request)
        require(request, admin=True)
        body = _read_body(await request.json())
        cfg = providers.load(data_dir)["opencode"]
        exe = str(body.get("exe") or "").strip() or str(cfg.get("exe") or "").strip() or "opencode"
        client = llm_backends.OpencodeClient(exe)
        try:
            result = await run_in_threadpool(client.probe_models)
        except Exception as err:
            raise HTTPException(502, str(err))
        return {"models": [{"id": mid, "available": ok} for mid, ok in sorted(result.items())]}

    @app.get("/api/admin/settings")
    def admin_settings_get(request: Request):
        require(request, admin=True)
        return store.all_settings()

    @app.post("/api/favourites")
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

    @app.get("/api/admin/tiers")
    def admin_tiers_get(request: Request):
        require(request, admin=True)
        usage = {t: {"users": 0, "tokens_today": 0, "tokens_week": 0, "tokens_month": 0} for t in TIERS}
        for u in store.list_users():
            if _tier_of(u) is None:   # admins with no tier have no cap and are not counted
                continue
            row = usage[_tier_of(u)]
            row["users"] += 1
            row["tokens_today"] += store.usage_tokens(u["id"], budget_days("daily"))
            row["tokens_week"] += store.usage_tokens(u["id"], budget_days("weekly"))
            row["tokens_month"] += store.usage_tokens(u["id"], budget_days("monthly"))
        return {"tiers": _tier_config(st), "providers": PROVIDER_ALL, "models": _extra_models(st), "usage": usage}

    @app.post("/api/admin/tiers")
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

    @app.post("/api/admin/settings")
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
                # Empty turns the webhook off; anything else must be a web address.
                if not isinstance(val, str) or len(val) > 500 or (val and not val.startswith(("http://", "https://"))):
                    raise HTTPException(400, "The budget webhook must be an http or https address, or empty.")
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

    @app.get("/api/admin/decision/status")
    def admin_decision_status(request: Request):
        # Whether the decision model is working, and when it was last found down.
        require(request, admin=True)
        return {"model": st.store.get_setting("decision_model") or "", **decision.STATE.status()}

    @app.post("/api/admin/decision/test")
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

    @app.post("/api/admin/minigames")
    async def admin_minigames_set(request: Request):
        # Which games players may open. The master switch saves with the other settings forms.
        _csrf(request)
        require(request, admin=True)
        body = _read_body(await request.json())
        ids = body.get("enabled")
        if not isinstance(ids, list) or any(not isinstance(i, str) for i in ids):
            raise HTTPException(400, "enabled must be a list of game ids.")
        known = set(_minigame_ids())
        unknown = [i for i in ids if i not in known]
        if unknown:
            raise HTTPException(400, "Unknown game: %s" % unknown[0])
        ids = list(dict.fromkeys(ids))
        store.set_setting("minigames_on", json.dumps(ids))
        return {"enabled": ids}

    @app.post("/api/admin/minigames/import")
    async def admin_minigame_import(request: Request):
        # Accepts the game file as text; only the first-line header is read, never the code itself.
        _csrf(request)
        user = require(request, admin=True)
        body = _read_body(await request.json())
        try:
            meta = minigames.validate_import(body.get("code"), set(_minigame_ids()))
        except ValueError as err:
            raise HTTPException(400, str(err))
        os.makedirs(_minigame_dir(), exist_ok=True)
        with open(os.path.join(_minigame_dir(), meta["id"] + ".js"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(body.get("code"))
        registry = _minigame_registry() + [meta]
        _minigame_write_registry(registry)
        log("mini-game %s imported by %s" % (meta["id"], user["username"]))
        return meta

    @app.post("/api/admin/minigames/import-zip")
    async def admin_minigame_import_zip(request: Request):
        # A whole game in one archive: the .js alone or in a folder, plus its pictures, sounds and
        # clips. Nothing in it runs here; the first line names the game and the rest is stored as is.
        # The body is not JSON, so the shared JSON limit does not cover it: read it against ZIP_MAX.
        _csrf(request)
        user = require(request, admin=True)
        limit = minigames.ZIP_MAX
        try:
            declared = int(request.headers.get("content-length") or 0)
        except ValueError:
            raise HTTPException(400, "Bad content length.")
        if declared > limit:
            raise HTTPException(413, "That archive is over 32 MB.")
        chunks = []
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > limit:
                raise HTTPException(413, "That archive is over 32 MB.")
            chunks.append(chunk)
        data = b"".join(chunks)
        if not data:
            raise HTTPException(400, "That archive is empty.")
        try:
            code, assets = minigames.read_zip(data)
            meta = minigames.validate_import(code, set(_minigame_ids()))
        except ValueError as err:
            raise HTTPException(400, str(err))
        os.makedirs(_minigame_dir(), exist_ok=True)
        path = os.path.join(_minigame_dir(), meta["id"] + ".js")
        tmp = path + ".part"
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(code)
        os.replace(tmp, path)
        folder = _minigame_assets_dir(meta["id"])
        if assets:
            os.makedirs(folder, exist_ok=True)
        for asset_name, blob in assets:
            apath = os.path.join(folder, asset_name)
            atmp = apath + ".part"
            with open(atmp, "wb") as fh:
                fh.write(blob)
            os.replace(atmp, apath)
        registry = _minigame_registry() + [meta]
        _minigame_write_registry(registry)
        log("mini-game %s imported from a zip by %s (%d files)"
            % (meta["id"], user["username"], len(assets)))
        return dict(meta, assets=len(assets))

    @app.post("/api/admin/minigames/{gid}/asset/{name}")
    async def admin_minigame_asset_put(gid: str, name: str, request: Request):
        # One asset file per request, sent as raw bytes: an image, sound or clip the game reads as a
        # data URL. The extension chooses what the file may be; the browser's type is only a hint.
        _csrf(request)
        require(request, admin=True)
        if not _minigame_meta(gid):
            raise HTTPException(404, "Unknown game.")
        if minigames.asset_media(name) is None:
            raise HTTPException(400, "An asset must be a simple name like board.png, with an image, sound or video extension.")
        limit = minigames.ASSET_MAX
        try:
            declared = int(request.headers.get("content-length") or 0)
        except ValueError:
            raise HTTPException(400, "Bad content length.")
        if declared > limit:
            raise HTTPException(413, "That asset is over 6 MB.")
        chunks = []
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > limit:
                raise HTTPException(413, "That asset is over 6 MB.")
            chunks.append(chunk)
        data = b"".join(chunks)
        if not data:
            raise HTTPException(400, "That file is empty.")
        rows = _minigame_asset_rows(gid) or []
        other = [r for r in rows if r["name"] != name]
        if len(other) >= minigames.ASSET_COUNT_MAX and name not in {r["name"] for r in rows}:
            raise HTTPException(413, "A game may have %d files at most." % minigames.ASSET_COUNT_MAX)
        if sum(r["size"] for r in other) + len(data) > minigames.ASSETS_MAX:
            raise HTTPException(413, "That game's files are over 24 MB altogether.")
        folder = _minigame_assets_dir(gid)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name)
        tmp = path + ".part"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
        return {"ok": True, "name": name, "size": len(data)}

    @app.delete("/api/admin/minigames/{gid}/asset/{name}")
    def admin_minigame_asset_delete(gid: str, name: str, request: Request):
        _csrf(request)
        require(request, admin=True)
        path = _minigame_asset_path(gid, name)
        if not path:
            raise HTTPException(404, "No such asset.")
        os.remove(path)
        return {"ok": True}

    @app.delete("/api/admin/minigames/{gid}")
    def admin_minigame_delete(gid: str, request: Request):
        _csrf(request)
        require(request, admin=True)
        if any(b["id"] == gid for b in minigames.BUILTINS):
            raise HTTPException(400, "Built-in games cannot be removed.")
        registry = _minigame_registry()
        keep = [r for r in registry if r["id"] != gid]
        if len(keep) == len(registry):
            raise HTTPException(404, "Unknown game.")
        _minigame_write_registry(keep)
        path = os.path.join(_minigame_dir(), gid + ".js")
        if os.path.isfile(path):
            os.remove(path)
        shutil.rmtree(_minigame_assets_dir(gid), ignore_errors=True)
        store.set_setting("minigames_on", json.dumps(_enabled_minigames()))
        return {"ok": True}

    def _character_dir(name):
        try:
            folder = editor.folder_of(st.char_root, name)
        except editor.EditorError as err:
            raise HTTPException(400, str(err))
        if not os.path.isdir(folder):
            raise HTTPException(404, "Unknown character.")
        return folder

    @app.get("/api/admin/characters/{name}/palace")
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

    @app.post("/api/admin/characters/{name}/palace")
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

    @app.post("/api/admin/characters/{name}/palace/import")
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

    def _require_editor(user, name):
        # Creators change their own characters; a character made as 'admin' is changed by any admin.
        if not can_edit_card(user, _character_dir(name)):
            raise HTTPException(403, "Only the character's creator can change it. Characters made as admin can be changed by any admin.")

    def _account_palace_dir(uid, folder):
        return os.path.join(st.data_dir, "users", str(uid), folder)

    def _palace_folder(user, character):
        # The folder a character or group keeps its palace in. A private group resolves to its grp- ID.
        name, _is_group = _resolve_profile(st, character, user)
        return name

    @app.get("/api/character-palace")
    def my_palace_get(request: Request, character: str):
        # This account's own palace for one character or group. The first read copies the starting palace, if any.
        user = require(request)
        folder = _palace_folder(user, character)
        pdir = _account_palace_dir(user["id"], folder)
        palace.copy_starting(os.path.join(st.char_root, folder), pdir)
        entries, cfg = palace.load_all(pdir)
        return {"entries": entries, "recursive": cfg["recursive"], "budget": cfg["budget"], "auto": cfg["auto"],
                "episodes": cfg["episodes"]}

    @app.post("/api/character-palace")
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

    @app.post("/api/character-palace/import")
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
    @app.get("/api/character-palace/audit")
    def my_palace_audit(request: Request, character: str):
        user = require(request)
        folder = _palace_folder(user, character)
        pdir = _account_palace_dir(user["id"], folder)
        palace.copy_starting(os.path.join(st.char_root, folder), pdir)
        entries, _cfg = palace.load_all(pdir)
        return palace_audit.audit(pdir, entries, _lore_texts(user, folder))

    # Marks or unmarks one entry as core memory. Core memory is never reported as orphaned or forgotten.
    @app.post("/api/character-palace/core")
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
    @app.post("/api/character-palace/entry")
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

    # Reads a SillyTavern-style card (JSON, or PNG with the card in a text chunk). Nothing is saved here: the
    # result fills the new-character form, and the picture and lorebook are kept until Create.
    @app.post("/api/admin/character-import")
    async def character_import(request: Request):
        from urllib.parse import unquote
        _csrf(request)
        require(request)
        if int(request.headers.get("content-length") or 0) > ocr.MAX_BYTES + 4096:
            raise HTTPException(413, "Files can be up to 10 MB.")
        data = await request.body()
        filename = unquote(request.headers.get("x-filename", ""))
        try:
            return cardimport.from_file(filename, data)
        except cardimport.CardError as err:
            raise HTTPException(400, str(err))

    @app.post("/api/admin/character-draft")
    async def character_draft(request: Request):
        # Reads one uploaded file and drafts the card from its text. Nothing is saved here.
        from urllib.parse import unquote
        _csrf(request)
        user = require(request)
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

    def _branch_root(user, name):
        return os.path.join(st.data_dir, "users", str(user["id"]), name)

    def _branch_state(user, name, is_group):
        # After a branch change the next read loads the chat from the newly active folder.
        _drop_slot(st, user, name)
        slot = _slot(st, user, name, is_group)
        with slot.lock:
            return {"messages": _history(slot.engine), **branches.listing(_branch_root(user, name))}

    @app.get("/api/branches")
    def branch_list(request: Request, character: str):
        user = require(request)
        name, _ = _resolve_profile(st, character, user)
        return branches.listing(_branch_root(user, name))

    @app.post("/api/branch")
    async def branch_fork(request: Request):
        # Copies the chat up to the chosen message and opens the copy. The main chat is left as it was.
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)

        def work():
            slot = _slot(st, user, name, is_group)
            if not slot.lock.acquire(blocking=False):
                raise HTTPException(409, "Wait for the current reply to finish before branching.")
            try:
                try:
                    branches.fork(_branch_root(user, name), body.get("index"), str(body.get("name") or ""))
                except branches.BranchError as err:
                    raise HTTPException(400, str(err))
            finally:
                slot.lock.release()
            return _branch_state(user, name, is_group)
        return await run_in_threadpool(work)

    @app.post("/api/branch/switch")
    async def branch_switch(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)

        def work():
            slot = _slot(st, user, name, is_group)
            if not slot.lock.acquire(blocking=False):
                raise HTTPException(409, "Wait for the current reply to finish before switching branches.")
            try:
                try:
                    branches.switch(_branch_root(user, name), str(body.get("id", "")))
                except branches.BranchError as err:
                    raise HTTPException(400, str(err))
            finally:
                slot.lock.release()
            return _branch_state(user, name, is_group)
        return await run_in_threadpool(work)

    @app.post("/api/branch/delete")
    async def branch_delete(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)

        def work():
            slot = _slot(st, user, name, is_group)
            if not slot.lock.acquire(blocking=False):
                raise HTTPException(409, "Wait for the current reply to finish before deleting a branch.")
            try:
                try:
                    branches.delete(_branch_root(user, name), str(body.get("id", "")))
                except branches.BranchError as err:
                    raise HTTPException(400, str(err))
            finally:
                slot.lock.release()
            return _branch_state(user, name, is_group)
        return await run_in_threadpool(work)

    @app.get("/api/branches/tree")
    def branch_tree(request: Request, character: str):
        user = require(request)
        name, _ = _resolve_profile(st, character, user)
        return branches.tree(_branch_root(user, name))

    @app.get("/api/admin/branches/tree")
    def admin_branch_tree(request: Request, uid: int, character: str):
        # Read-only for admins: shows another account's branch tree and changes nothing.
        require(request, admin=True)
        target = st.store.get_user(uid)
        if target is None:
            raise HTTPException(404, "Unknown account.")
        name, _ = _resolve_profile(st, character, target)
        return {"account": target["username"], **branches.tree(_branch_root(target, name))}

    # Scheduled check-ins. Characters only: a group chat has no single character to send one.
    def _solo_for_checkin(user, character):
        name, is_group = _resolve_profile(st, character, user)
        if is_group:
            raise HTTPException(400, "Scheduled check-ins are for characters, not group chats.")
        return name

    @app.get("/api/checkins")
    def checkin_get(request: Request, character: str):
        user = require(request)
        name = _solo_for_checkin(user, character)
        row = st.store.checkin_get(user["id"], name)
        return checkins.view(row, unread=(row or {}).get("unread", 0))

    @app.post("/api/checkins")
    async def checkin_set(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name = _solo_for_checkin(user, str(body.get("character", "")))
        mode = body.get("mode")
        if mode not in ("at", "random"):
            raise HTTPException(400, "Mode must be at or random.")
        times = {k: checkins.parse_hhmm(body.get(k)) for k in ("at", "start", "end")}
        tz = str(body.get("tz") or "")
        if tz and tz not in pytz.all_timezones_set:
            raise HTTPException(400, "Unknown time zone.")
        if mode == "at" and times["at"] is None:
            raise HTTPException(400, "Give the time as HH:MM.")
        if mode == "random" and (times["start"] is None or times["end"] is None or times["start"] > times["end"]):
            raise HTTPException(400, "Give a random range as two HH:MM times, the start not after the end.")
        try:
            every_days = int(body.get("every_days", 1))
        except (TypeError, ValueError):
            raise HTTPException(400, "The check-in interval must be a whole number of days.")
        if not 1 <= every_days <= 30:
            raise HTTPException(400, "The check-in interval must be between 1 and 30 days.")
        checkins.save_settings(st.store, user["id"], name, body.get("enabled"), mode,
                               times["at"] or 0, times["start"] or 0, times["end"] or 0, tz, every_days)
        row = st.store.checkin_get(user["id"], name)
        return checkins.view(row, unread=row["unread"])

    # Autonomous dreaming settings for one character: on or off, the quiet hours, and the time zone they are in.
    @app.get("/api/dreams")
    def dream_get(request: Request, character: str):
        user = require(request)
        name, _is_group = _resolve_profile(st, character, user)
        row = st.store.dream_get(user["id"], name) or {}
        return _dream_view(st, user["id"], name, row)

    @app.get("/api/dreams/graph")
    def dream_graph(request: Request, character: str):
        # The character's memory graph for the dream page: its memory bank facts, automatic palace entries, events and
        # the links the dreams wrote between them. Read only; no model call.
        user = require(request)
        name, _is_group = _resolve_profile(st, character, user)
        folder = os.path.join(st.data_dir, "users", str(user["id"]), name)
        return memgraph.read(branches.active_dir(folder), folder)

    @app.post("/api/dreams")
    async def dream_set(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, _is_group = _resolve_profile(st, str(body.get("character", "")), user)
        start = checkins.parse_hhmm(body.get("start"))
        end = checkins.parse_hhmm(body.get("end"))
        if start is None or end is None or start == end:
            raise HTTPException(400, "Give the quiet hours as two different HH:MM times.")
        tz = str(body.get("tz") or "")
        if tz and tz not in pytz.all_timezones_set:
            raise HTTPException(400, "Unknown time zone.")
        try:
            every_days = int(body.get("every_days", 1))
        except (TypeError, ValueError):
            raise HTTPException(400, "The dream interval must be a whole number of days.")
        if not 1 <= every_days <= 30:
            raise HTTPException(400, "The dream interval must be between 1 and 30 days.")
        st.store.dream_update(user["id"], name, enabled=int(bool(body.get("enabled"))), every_days=every_days,
                              start_min=start, end_min=end, tz=tz)
        return _dream_view(st, user["id"], name, st.store.dream_get(user["id"], name))

    # Off-screen life: whether this chat lets a daily director write what the character did between sessions,
    # and the newest moments. A manual write is an explicit pass, counted against the server's cap.
    @app.get("/api/offscreen")
    def offscreen_get(request: Request, character: str):
        user = require(request)
        name, is_group = _resolve_profile(st, character, user)
        if is_group:
            raise HTTPException(400, "Only characters have an off-screen life.")
        return _offscreen_view(st, user["id"], name)

    @app.post("/api/offscreen")
    async def offscreen_set(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        if is_group:
            raise HTTPException(400, "Only characters have an off-screen life.")
        if body.get("enabled") is not None:
            st.store.director_update(user["id"], name, enabled=int(bool(body.get("enabled"))))
        if body.get("write"):
            if st.store.get_setting("offscreen_enabled") != "1":
                raise HTTPException(400, "An admin has not turned off-screen life on for this server.")
            if not await run_in_threadpool(_offscreen_fire, st, user["id"], name):
                raise HTTPException(400, "The off-screen pass wrote nothing. Check the server log and try again.")
        return _offscreen_view(st, user["id"], name)

    # A character's relationship with the user as the settings page shows it. Read only.
    @app.get("/api/character-attitude")
    def attitude_view(request: Request, character: str):
        user = require(request)
        name, is_group = _resolve_profile(st, character, user)
        if is_group:
            raise HTTPException(400, "Only characters have a relationship.")
        state = attitude.load(st.store.attitude_get(user["id"], name))
        rel = relationship.labels(os.path.join(st.char_root, name))
        return _attitude_view(st.store.get_setting("attitude_enabled") == "1", state, rel)

    # An admin setting affection or trust by hand. The level is read from the new scores, and the simulation carries
    # on from there, so the next exchange moves them as usual. Every other account gets 403.
    @app.post("/api/character-attitude")
    async def attitude_edit(request: Request):
        _csrf(request)
        user = require(request, admin=True)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        if is_group:
            raise HTTPException(400, "Only characters have a relationship.")
        state = attitude.load(st.store.attitude_get(user["id"], name))
        for key in ("affection", "trust"):
            if body.get(key) is None:
                continue
            try:
                value = float(body[key])
            except (TypeError, ValueError):
                raise HTTPException(400, f"{key.capitalize()} must be a number.")
            if not 0.0 <= value <= 100.0:
                raise HTTPException(400, f"{key.capitalize()} must be between 0 and 100.")
            state[key] = value
        state["level"] = attitude.level_for(state["level"], state["affection"], state["trust"])
        st.store.attitude_save(user["id"], name, attitude.to_row(state))
        rel = relationship.labels(os.path.join(st.char_root, name))
        return _attitude_view(st.store.get_setting("attitude_enabled") == "1", state, rel)

    # A character's mood as the settings page shows it. Read only: the state is moved to now, but not saved.
    @app.get("/api/character-state")
    def mood_view(request: Request, character: str):
        user = require(request)
        name, is_group = _resolve_profile(st, character, user)
        if is_group:
            raise HTTPException(400, "Only characters have a mood.")
        now = time.time()
        state = mood.advance(mood.load(st.store.mood_get(user["id"], name), now), now)
        return _mood_view(st.store.get_setting("mood_enabled") == "1", state)

    # An admin setting energy, affinity or the emotion by hand. Saved at once, so the next reply reads the new
    # values. The emotion is re-read from the numbers unless the admin names one. Every other account gets 403.
    @app.post("/api/character-state")
    async def mood_edit(request: Request):
        _csrf(request)
        user = require(request, admin=True)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)
        if is_group:
            raise HTTPException(400, "Only characters have a mood.")
        now = time.time()
        state = mood.advance(mood.load(st.store.mood_get(user["id"], name), now), now)
        for key in ("energy", "affinity"):
            if body.get(key) is None:
                continue
            try:
                value = float(body[key])
            except (TypeError, ValueError):
                raise HTTPException(400, f"{key.capitalize()} must be a number.")
            if not 0.0 <= value <= 100.0:
                raise HTTPException(400, f"{key.capitalize()} must be between 0 and 100.")
            state[key] = value
        state = mood.advance(state, now)   # moves the emotion onto the new numbers, adding no energy
        emotion = body.get("emotion")
        if emotion not in (None, ""):
            if emotion not in mood.EMOTIONS:
                raise HTTPException(400, "Unknown emotion.")
            state["emotion"] = emotion
        st.store.mood_save(user["id"], name, state)
        return _mood_view(st.store.get_setting("mood_enabled") == "1", state)

    # A character's remembered items and the standing the retention policy gives each one. Read only: the scores
    # move only when a turn is scored.
    @app.get("/api/memory-policy")
    def memory_policy_view(request: Request, character: str):
        user = require(request)
        name, is_group = _resolve_profile(st, character, user)
        slot = _slot(st, user, name, is_group)
        with slot.lock:
            report = slot.engine.memory_policy_report()
        report["character"] = _label(st, user, name)
        report["limit"] = 40   # the page shows the strongest this many; the rest are counted only
        return report

    @app.get("/api/checkins/unread")
    def checkin_unread(request: Request):
        # Missed check-ins per character, keyed by the name the sidebar and home cards show.
        user = require(request)
        return {"unread": {display_for(c): n for c, n in st.store.checkin_unread_for(user["id"]).items()}}

    @app.post("/api/checkins/read")
    async def checkin_read(request: Request):
        # Opening a chat marks its missed check-ins as read.
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name = _solo_for_checkin(user, str(body.get("character", "")))
        st.store.checkin_update(user["id"], name, unread=0)
        return {"ok": True}

    # The thread that sends check-ins. Started once with the server; a check-in is sent only while it runs.
    def _checkin_loop():
        while True:
            try:
                checkins.tick(st.store, lambda uid, name: _fire_checkin(st, uid, name), log=log)
            except Exception as err:
                log(f"check-in scheduler error: {err}")
            time.sleep(checkins.TICK_SECONDS)

    threading.Thread(target=_checkin_loop, name="checkins", daemon=True).start()

    # The thread that runs dreams in quiet hours. It looks every few minutes; each dream runs once a night.
    def _dream_loop():
        while True:
            try:
                dreams.tick(st.store, lambda uid, name: _dream_fire(st, uid, name), checkins.zone_for,
                            datetime.datetime.now(datetime.timezone.utc),
                            every_days=int(st.store.get_setting("dream_every_days")), log=log)
            except Exception as err:
                log(f"dream scheduler error: {err}")
            time.sleep(DREAM_TICK_SECONDS)

    threading.Thread(target=_dream_loop, name="dreams", daemon=True).start()

    # The thread that writes off-screen life. It looks every few minutes; each chat gets one pass a day.
    def _offscreen_loop():
        while True:
            try:
                _offscreen_tick(st)
            except Exception as err:
                log(f"off-screen scheduler error: {err}")
            time.sleep(OFFSCREEN_TICK_SECONDS)

    threading.Thread(target=_offscreen_loop, name="offscreen", daemon=True).start()

    # The thread that saves idle DeepSeek chats, so the next message starts from a short history.
    def _idle_loop():
        while True:
            try:
                _idle_save_tick(st)
            except Exception as err:
                log(f"idle save scheduler error: {err}")
            time.sleep(IDLE_TICK_SECONDS)

    threading.Thread(target=_idle_loop, name="idle-save", daemon=True).start()

    # The thread that moves character moods along and sends lonely check-ins. It looks every few minutes.
    def _mood_loop():
        while True:
            try:
                _mood_tick(st)
            except Exception as err:
                log(f"mood scheduler error: {err}")
            time.sleep(MOOD_TICK_SECONDS)

    threading.Thread(target=_mood_loop, name="mood", daemon=True).start()
    return app
