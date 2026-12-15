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
import ipaddress
import json
import math
import os
import queue
import random
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from google import genai
from rp_core import Engine, MAX_REGENERATIONS, SOLO_WINDOW, GROUP_WINDOW, SOLO_TEMPERATURE, GROUP_TEMPERATURE, REASONING_LEVELS, DEFAULT_FALLBACKS, IDLE_SAVE_HOURS
from charname import display_for, folder_for
import sandbox
import llm_backends
from web import providers, editor, profiles, palace, palace_audit, palace_auto, branches, private_groups, secure, backup, user_personas, account_profiles, exporting, checkins, dreams, mood, attitude, novels, worlds, tensions, scenarios, offscreen, relationship, story_bible, music, vision, zodiac, decision, bonds
import pytz
from web.store import GROUP_KEY_SEP, REMEMBER_SECONDS, Store, TIERS, TIER_MONTHLY_TOKENS, TIER_DAILY_TOKENS, TIER_WEEKLY_TOKENS, budget_days, ADMIN_NAME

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
        try:
            os.chmod(_env_path, 0o600)
        except OSError:
            pass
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
_session_code_lock = threading.Lock()


async def _read_body_limited(request, max_bytes, message="Request body is too large."):
    # Streams raw upload bodies with a hard byte ceiling so chunked uploads cannot exhaust RAM.
    cl = request.headers.get("content-length")
    if cl:
        try:
            if int(cl) > max_bytes:
                raise HTTPException(413, message)
        except ValueError:
            raise HTTPException(400, "Invalid Content-Length header.")
    parts = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(413, message)
        parts.append(chunk)
    return b"".join(parts)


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
    now = time.time()
    with _session_code_lock:
        _misses, until = _session_code_fails.get(user["id"], (0, 0.0))
        if now < until:
            raise HTTPException(429, "Too many wrong attempts. Wait 15 minutes and try again.")
        if until and now >= until:
            _session_code_fails.pop(user["id"], None)


def _session_miss(user, message):
    now = time.time()
    with _session_code_lock:
        if len(_session_code_fails) > 1000:
            for k in [k for k, (_m, u) in _session_code_fails.items() if u and u <= now]:
                _session_code_fails.pop(k, None)
        misses, _until = _session_code_fails.get(user["id"], (0, 0.0))
        misses += 1
        _session_code_fails[user["id"]] = (0, now + 900) if misses >= 5 else (misses, 0.0)
    raise HTTPException(401, message)


def _check_session_code(user, code):
    _session_gate(user)
    ok, step = secure.check_code(_open_secret(user), str(code or ""), last_step=user["totp_step"])
    if not ok:
        _session_miss(user, "That code is wrong. Enter the one showing in your app now.")
    with _session_code_lock:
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


def _build_backup_file(st, kind, password):
    # Streams the encrypted backup into a temporary file on disk so large backups do not spike RAM.
    tmp = backup.make_snapshot_dir()
    fd, out_path = tempfile.mkstemp(prefix="miso-backup-", suffix=".mbk")
    os.close(fd)
    try:
        snap = os.path.join(tmp, "app.db")
        backup.snapshot_db(os.path.join(st.data_dir, "app.db"), snap)
        entries, total = backup.plan(st.char_root, st.data_dir, kind, snap)
        secure.encrypt_archive_to_file(password, entries, backup.manifest(kind, entries, total, APP_VERSION), out_path)
        return out_path
    except BaseException:
        try:
            os.unlink(out_path)
        except OSError:
            pass
        raise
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
        self.slots = collections.OrderedDict()  # (user_id, profile, ...) -> Slot (LRU bounded)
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
    if hasattr(request.state, "user_loaded"):
        return request.state.user
    user = S(request).store.session_user(request.cookies.get(COOKIE))
    request.state.user = user
    request.state.user_loaded = True
    return user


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


def _is_safe_webhook_url(url):
    # Reject non-http(s) URLs and hostnames resolving to loopback, private, link-local or reserved IPs.
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.strip().lower()
    if host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        return False
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except OSError:
        return False
    for info in infos:
        try:
            addr = ipaddress.ip_address(info[4][0])
        except ValueError:
            return False
        if addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_reserved or addr.is_unspecified:
            return False
    return bool(infos)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_WEBHOOK_OPENER = urllib.request.build_opener(_NoRedirect)


# Posts one JSON message to the budget webhook. Runs on its own thread so a slow receiver never holds a turn.
# The body carries "text" (read by Slack-style receivers) and "content" (Discord-style), plus the fields.
def _post_budget_webhook(url, text, fields):
    if not _is_safe_webhook_url(url):
        log("budget webhook skipped: target address is not a public host")
        return
    body = json.dumps({"text": text, "content": text, **fields}).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "miso-chat"})
    try:
        with _WEBHOOK_OPENER.open(req, timeout=8) as resp:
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
        if record is not None and record.get("relations"):
            # RELATION lines from a group's dream move the stored bonds between its members.
            try:
                rels = _load_bonds(st, uid, name)
                _save_bonds(st, uid, name, rels, bonds.apply_dream(rels, record["relations"]))
            except Exception as err:
                log(f"bonds for {name} (user {uid}) not updated by the dream: {err}")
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


def _mood_settle(st, uid, name, text="", reply="", decided=None, folder=None):
    # decided is the decision model's answers for this reply, if it ran; a missing affinity step keeps the keyword rules.
    # folder is the character's own folder when name is a group member's stored key.
    now = time.time()
    state = mood.on_exchange(mood.load(st.store.mood_get(uid, name), now), now, _lite_allowance(st), text, reply,
                             birthday=_has_birthday(st, folder or name), decided=(decided or {}).get("affinity"))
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
def _att_settle(st, uid, name, text, reply="", decided=None, folder=None):
    # decided is the decision model's answers for this reply, if it ran; without both steps the keyword rules decide.
    # folder is the character's own folder when name is a group member's stored key.
    trust_mult, affection_mult = _att_multipliers(st, folder or name)
    state, _result = attitude.apply(attitude.load(st.store.attitude_get(uid, name)), text,
                                    affection_multiplier=affection_mult, trust_multiplier=trust_mult,
                                    char_text=reply, birthday=_has_birthday(st, folder or name),
                                    decided=(decided or {}).get("attitude"))
    st.store.attitude_save(uid, name, attitude.to_row(state))


# ---- Group members. Each member has its own mood and its own bond with the user inside a group, stored under the key
# "<group>|<member folder>" in the same tables a solo character uses, so a group never moves the member's solo state. The
# first time a member is met in a group, its row starts from its solo row. Bonds between members sit in member_bonds.
def _group_key(group, member):
    return f"{group}{GROUP_KEY_SEP}{member}"


def _group_seed(st, uid, group, member):
    # Copies the member's solo mood and attitude into this group's rows when the group has none yet.
    key = _group_key(group, member)
    if not st.store.mood_get(uid, key):
        solo = st.store.mood_get(uid, member)
        if solo:
            row = dict(solo)
            row["streak"] = 0
            st.store.mood_save(uid, key, row)
    if not st.store.attitude_get(uid, key):
        solo = st.store.attitude_get(uid, member)
        if solo:
            row = dict(solo)
            row.update(exchanges=0, since_bond=0, last_fired="{}")
            st.store.attitude_save(uid, key, row)


# A proposal is a solo matter because in a group it would be taken by every member who replies.
_PROPOSAL_WORDS = re.compile(r"\bmarry me\b|\bwill you marry\b", re.I)


def _group_text(text):
    return _PROPOSAL_WORDS.sub("", text or "")


def _load_bonds(st, uid, group):
    return {(r["a"], r["b"]): bonds.load(r) for r in st.store.bond_rows(uid, group)}


def _save_bonds(st, uid, group, rels, pairs):
    for a, b in pairs:
        st.store.bond_save(uid, group, a, b, rels[(a, b)])


# Before a group turn, each member's mood and relationship notes with the user, and the group's bonds, are put on the
# engine, which sends them with the member's own block. Everything is cleared when its admin switch is off.
def _group_start(st, uid, name, slot, processed):
    eng = slot.engine
    mood_on = st.store.get_setting("mood_enabled") == "1"
    att_on = st.store.get_setting("attitude_enabled") == "1"
    eng.member_palace_dirs = {m: os.path.join(st.data_dir, "users", str(uid), m) for m in eng.group_members}
    now = time.time()
    notes = {}
    for member in eng.group_members:
        if not (mood_on or att_on):
            break
        _group_seed(st, uid, name, member)
        key = _group_key(name, member)
        parts = []
        if att_on:
            trust_mult, affection_mult = _att_multipliers(st, member)
            state, result = attitude.apply(attitude.load(st.store.attitude_get(uid, key)), _group_text(processed),
                                           affection_multiplier=affection_mult, trust_multiplier=trust_mult,
                                           birthday=_has_birthday(st, member))
            parts.append(attitude.describe_notes(state, result))
        if mood_on:
            current = mood.advance(mood.load(st.store.mood_get(uid, key), now), now)
            parts.append(mood.describe_current(current))
        if parts:
            notes[member] = "[Your own bond and mood with the user, as {}]\n".format(display_for(member)) + "\n".join(parts)
    eng.member_state = notes
    eng.bonds = _load_bonds(st, uid, name) if eng.bonds_on and len(eng.group_members) > 1 else {}


# After a group reply, every member who spoke has the exchange counted for its own mood and bond with the user, and the
# bonds between members move by what the members said about each other. The mood tick leaves these rows alone.
def _group_settle(st, uid, name, slot, job):
    eng = slot.engine
    labels = eng._member_labels()
    by_label = {label: folder for folder, label in labels.items()}
    replies = [(by_label[sp], text) for sp, text in job["replies"] if sp in by_label]
    mood_on = st.store.get_setting("mood_enabled") == "1"
    att_on = st.store.get_setting("attitude_enabled") == "1"
    for member in dict.fromkeys(m for m, _ in replies):
        mine = "\n".join(t for m, t in replies if m == member)
        key = _group_key(name, member)
        _group_seed(st, uid, name, member)
        if mood_on:
            _mood_settle(st, uid, key, _group_text(job["processed"]), reply=mine, folder=member)
        if att_on:
            _att_settle(st, uid, key, _group_text(job["processed"]), reply=mine, folder=member)
    if st.store.get_setting("group_relations_enabled") == "1" and len(labels) > 1:
        rels = _load_bonds(st, uid, name)
        moved = None
        if eng.decision_active() and bonds.interacting(replies, labels):
            # The admin's decision model reads tone, sarcasm and subtext, and when it is down, the keyword rules decide.
            decided = eng.decide_bonds(labels)
            if decided is not None:
                moved = bonds.apply_decided(rels, decided)
        if moved is None:
            moved = bonds.apply_turn(rels, replies, labels)
        _save_bonds(st, uid, name, rels, moved)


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
        if GROUP_KEY_SEP in name:
            continue   # a member's mood inside a group: it is moved by the group's turns, and never reaches out alone
        now = time.time()
        loaded = mood.load(row, now)
        state = mood.advance(dict(loaded), now)
        if not mood.outreach_due(state, now):
            if state != loaded:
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
            "minigames_enabled", "group_relations_enabled", "group_voice_enabled")


def _apply_switches(st, engine):
    # Read per request, so an admin change takes effect on the next message.
    engine.memory_enabled = st.store.get_setting("memory_enabled") == "1"
    engine.palace_enabled = st.store.get_setting("palace_enabled") == "1"
    engine.episodes_enabled = st.store.get_setting("episodes_enabled") == "1"
    engine.event_memory_enabled = st.store.get_setting("event_memory_enabled") == "1"
    engine.policy_enabled = st.store.get_setting("memory_policy_enabled") == "1"
    engine.bonds_on = st.store.get_setting("group_relations_enabled") == "1"
    engine.relations_dream = engine.bonds_on
    engine.voice_on = st.store.get_setting("group_voice_enabled") == "1"


MAX_SLOTS = 64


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
            st.slots.move_to_end(key)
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
        existing = st.slots.get(key)
        if existing is not None:
            st.slots.move_to_end(key)
            return existing
        st.slots[key] = slot
        # Evict oldest idle slots when over the LRU cap.
        if len(st.slots) > MAX_SLOTS:
            for old_key, old_slot in list(st.slots.items()):
                if len(st.slots) <= MAX_SLOTS:
                    break
                if old_key != key and not old_slot.lock.locked():
                    st.slots.pop(old_key, None)
        return slot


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


# The work that runs after a reply, keyed by (user id, character). A message on the same chat waits for the job's gate, and
# the job takes the chat's lock, so the two never overlap. The job lets go of the lock while a model answers (see
# Engine.update_memory_bank) and opens the gate then, so the message is not held for the model call. A chat on a cached
# prompt keeps the lock through the check and the save, and its gate opens when the job ends.
_SAVES_PENDING = {}
_SAVES_GUARD = threading.Lock()
SAVE_WAIT_SECONDS = 300


class _PendingSave:
    def __init__(self):
        self.gate = threading.Event()   # the next message on this chat may go ahead
        self.done = threading.Event()   # the job has ended


def _wait_for_save(uid, name):
    with _SAVES_GUARD:
        pending = _SAVES_PENDING.get((uid, name))
    if pending is not None:
        pending.gate.wait(timeout=SAVE_WAIT_SECONDS)


def _slot_is_live(st, slot):
    # False once the slot was dropped or cleared while a background job held no lock, so the job leaves the chat alone.
    with st.slots_lock:
        return any(s is slot for s in st.slots.values())


def _palace_due(pdir):
    # Counts this turn toward the Mind Palace check and says whether a check is due now. Off unless automatic entries
    # are on. Best-effort: a failure counts as not due.
    try:
        _, cfg = palace.load_all(pdir)
        return bool(cfg["auto"]["enabled"]) and palace_auto.due(pdir, cfg["auto"]["every"])
    except Exception as err:
        log(f"palace check schedule failed: {err}")
        return False


def _run_palace_check(name, user, engine, pdir, lock=None, valid=None, on_release=None):
    # The automatic Mind Palace check: a model call on the chat's cached prefix that may add or correct entries. Best-effort,
    # so a failure is logged and the chat carries on. With the chat's lock passed in, the lock is let go for the model call.
    try:
        summary = palace_auto.run(engine, pdir, lock=lock, valid=valid, on_release=on_release)
        if summary and (summary["added"] or summary["edited"]):
            log(f"palace for {name} (user {user['id']}): added {summary['added']!r}, "
                f"replaced {summary['replaced']!r}, edited {summary['edited']}")
    except Exception as err:
        log(f"palace check failed for {name}: {err}")


def _after_reply(st, user, name, slot, pending, job, prev=None):
    # Everything that runs after a reply has been sent, in order, on one thread that holds the chat's lock. The next
    # message on the chat waits for its gate (_wait_for_save). job says what is due: the affection, trust and mood steps of
    # the exchange, a Mind Palace check, and a memory save. The steps are decided by the decision model when it is set up,
    # else by the keyword rules, and they are saved before the palace check and the save read the chat. Those two let go
    # of the lock while their model answers, unless the chat sends a cached prompt, and the gate opens then.
    try:
        # Jobs on one chat run one after another. A job that is only queued behind the last one has nothing the next
        # message needs, unless it has steps to settle or the chat sends a cached prompt, so the gate opens at once.
        if prev is not None:
            if not (job["mood"] or job["att"] or job.get("group")) and not slot.engine.cache_anchored():
                pending.gate.set()
            prev.done.wait(timeout=SAVE_WAIT_SECONDS)
        with slot.lock:
            if job["mood"] or job["att"]:
                slot.engine.decide_steps()
            if job["mood"]:
                _mood_settle(st, user["id"], name, job["processed"], reply=job["reply"], decided=slot.engine.last_decisions)
            if job["att"]:
                _att_settle(st, user["id"], name, job["processed"], reply=job["reply"], decided=slot.engine.last_decisions)
            if job.get("group"):
                _group_settle(st, user["id"], name, slot, job)
            live = lambda: _slot_is_live(st, slot)
            free = None if slot.engine.cache_anchored() else slot.lock
            if job["palace"]:
                _run_palace_check(name, user, slot.engine, job["palace"], lock=free, valid=live,
                                  on_release=pending.gate.set)
            if job["memory"] and st.store.usage_today(user["id"])["requests"] < _effective_cap(st, user):
                slot.engine.update_memory_bank(lock=free, on_release=pending.gate.set, still_valid=live)
    except Exception as err:  # best-effort: a failed step never fails the reply, which has already been sent
        log(f"after-reply work failed for {name} (user {user['id']}): {err}")
    finally:
        with _SAVES_GUARD:
            if _SAVES_PENDING.get((user["id"], name)) is pending:
                del _SAVES_PENDING[(user["id"], name)]
        pending.gate.set()
        pending.done.set()


async def _run_turn(st, user, name, slot, message, regen=False, call=False, today=""):
    # today is the user's local date (YYYY-MM-DD) from the browser or terminal, for the character's birthday.
    # Run one turn on a worker thread and yield SSE events asynchronously so open streams do not hold
    # AnyIO worker threads. Events, in order: delta* (streamed text, speaker + text so far), then done
    # (final replies) or error, then usage, then the stream ends. The turn is saved on the server even
    # if the browser disconnects mid-stream.
    loop = asyncio.get_running_loop()
    events = asyncio.Queue()

    def emit(item):
        loop.call_soon_threadsafe(events.put_nowait, item)

    def on_delta(speaker, text):
        emit(("delta", {"speaker": speaker, "text": slot.engine.restore(text)}))

    def on_think(speaker, text):
        emit(("thinking", {"speaker": speaker, "text": text}))

    def worker():
        try:
            _wait_for_save(user["id"], name)
            with slot.lock:
                # re-check under the lock: two requests can pass the pre-check together
                cap = _effective_cap(st, user)
                if st.store.usage_today(user["id"])["requests"] >= cap:
                    emit(("error", {"code": "cap_reached",
                                    "message": f"Daily request cap reached ({cap}). "
                                               "It resets at midnight Pacific."}))
                    return
                blocked = _budget_block(st, user)   # re-checked under the lock, like the request cap
                if blocked:
                    emit(("error", {"code": "budget_reached", "message": blocked}))
                    return
                if regen and slot.engine.regen_count() >= MAX_REGENERATIONS:
                    emit(("error", {"code": "regen_limit",
                                    "message": f"This message already has {MAX_REGENERATIONS} regenerations, "
                                               "the most allowed. Send a new message to carry on."}))
                    return
                if regen:
                    text = slot.engine.begin_regenerate()
                    if text is None:
                        emit(("error", {"code": "nothing", "message": "There is no reply to regenerate yet."}))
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
                    if not slot.engine.is_group:
                        slot.engine.member_state, slot.engine.bonds = {}, {}
                    elif not regen:
                        _group_start(st, user["id"], name, slot, processed)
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
                    emit(("error", {"code": "server",
                                    "message": "Something broke on the server. Your message was not saved."}))
                    return
                if not result.ok:
                    _drop_slot(st, user, name)
                    detail = (result.error or "no answer")[:200]
                    emit(("error", {"code": "model_failed", "message": f"No model answered: {detail}"}))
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
                emit(("usage", _usage_summary(st, user)))
                eng = slot.engine
                hlen = len(eng.full_history)
                n_rep = len(result.replies)
                reply_indices = list(range(max(0, hlen - n_rep), hlen))
                user_idx = (reply_indices[0] - 1) if reply_indices and reply_indices[0] > 0 else None
                last_msg = eng.full_history[-1] if eng.full_history else {}
                variants_list = last_msg.get("variants") if isinstance(last_msg, dict) else None
                variant_idx = last_msg.get("variant", 0) if isinstance(last_msg, dict) else 0
                emit(("done", {
                    "replies": [{"speaker": r.speaker, "color": r.color, "text": r.display, "model": r.model,
                                 "thinking": r.thinking, "emotion": r.emotion,
                                 "idx": reply_indices[i] if i < len(reply_indices) else None}
                                for i, r in enumerate(result.replies)],
                    "selected": result.selected,
                    "selector_note": result.selector_note,
                    "history_len": hlen,
                    "user_idx": user_idx,
                    "variant": variant_idx,
                    "variants": len(variants_list) if variants_list else 1,
                    "regen_count": eng.regen_count(),
                    "context": eng.context_estimate(),
                }))
                # The decision model's emotion for a one-to-one reply, after the reply is already on its way. It arrives
                # as its own event, and is saved to the chat before the next message is read. A failure leaves the
                # reply as it is.
                if result.replies and not eng.is_group and not eng.is_novel and eng.decision_active():
                    try:
                        found = eng.decide_emotion(regen)
                        if found.get("emotion"):
                            eng.apply_decisions(found, result)
                            eng.save()
                            emit(("emotion", {"speaker": result.replies[-1].speaker,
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
                grouped = bool(slot.engine.is_group and scored and (
                    st.store.get_setting("mood_enabled") == "1" or st.store.get_setting("attitude_enabled") == "1"
                    or st.store.get_setting("group_relations_enabled") == "1"))
                job["group"] = grouped
                job["replies"] = [(r.speaker, r.text) for r in result.replies] if grouped else []
                if job["mood"] or job["att"] or job["group"] or job["palace"] or job["memory"]:
                    # One thread, started once the reply is sent, takes the chat's lock; the next message waits for its
                    # gate, which opens when the job lets go of the lock for a model call, or ends.
                    pending = _PendingSave()
                    with _SAVES_GUARD:
                        prev = _SAVES_PENDING.get((user["id"], name))
                        _SAVES_PENDING[(user["id"], name)] = pending
                    threading.Thread(target=_after_reply, args=(st, user, name, slot, pending, job, prev),
                                     daemon=True).start()
        finally:
            emit(_END)

    threading.Thread(target=worker, daemon=True).start()
    while True:
        try:
            item = await asyncio.wait_for(events.get(), timeout=15)
        except asyncio.TimeoutError:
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


_GZIP_BYPASS = (
    "/api/chat", "/api/regenerate", "/api/icon/", "/api/background/", "/api/expression/",
    "/api/character-music/", "/api/gallery/", "/api/admin/backup",
    "/static/defaults/", "/static/fonts/",
)


class StaticGzip:
    # Compresses text responses: the static scripts and styles, the HTML pages and the JSON API.
    # Bypasses SSE endpoints and already-compressed binary media so streams are never buffered and
    # images/fonts/audio/backups are not compressed twice.
    def __init__(self, app):
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=512)

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http":
            path = scope.get("path") or ""
            if path.startswith(_GZIP_BYPASS):
                await self.app(scope, receive, send)
                return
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
    _RATE_MAX_KEYS = 10000
    _rate_hits = collections.OrderedDict()
    _rate_lock = threading.Lock()

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "version": APP_VERSION}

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
                request.state.user = u
                request.state.user_loaded = True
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
            hits = _rate_hits.get(key)
            if hits is None:
                hits = collections.deque()
                _rate_hits[key] = hits
            else:
                _rate_hits.move_to_end(key)
            cutoff = now - 60.0
            while hits and hits[0] < cutoff:
                hits.popleft()
            recent_second = sum(1 for t in hits if t >= now - 1.0)
            if recent_second >= per_second or len(hits) >= per_minute:
                return JSONResponse({"detail": "Too many requests. Please wait a moment."},
                                    status_code=429, headers={"Retry-After": "2"})
            hits.append(now)
            while len(_rate_hits) > _RATE_MAX_KEYS:
                _rate_hits.popitem(last=False)
        return await call_next(request)

    # The route handlers live in web/routes, one module per area. They share this context.
    from web import routes   # here, not at the top: the route modules import from this one
    ctx = SimpleNamespace(app_file=__file__, app=app, client=client, data_dir=data_dir, char_root=char_root, st=st, store=store)
    routes.install(app, ctx)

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
