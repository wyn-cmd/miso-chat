# Terminal client for a Miso Chat server, over its web API.
#
# Standard library only. The password is typed at a prompt and kept only for the login call.
# Character pictures need the chafa program (optional). Renders are cached under ~/.miso_remote.
import argparse
import codecs
import getpass
import glob
import hashlib
import http.cookiejar
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

HEADER = {"X-Requested-With": "roleplay", "Content-Type": "application/json"}
RESET, BOLD, DIM = "\033[0m", "\033[1m", "\033[2m"
RED, GREEN, YELLOW = "\033[31m", "\033[32m", "\033[33m"
CLEAR = "\033[2J\033[H"
HIDE_CURSOR, SHOW_CURSOR = "\033[?25l", "\033[?25h"
# Synchronized output: a terminal that supports it paints each frame at once, and others ignore it.
SYNC_START, SYNC_END = "\033[?2026h", "\033[?2026l"
FALLBACK_WIDTH = 80
FALLBACK_HEIGHT = 24
# Pictures are drawn to fit this box; the terminal width caps the columns. A taller box on a big
# window gives the chafa render more cells to work with, and so more definition.
PORTRAIT_ROWS = 66
PORTRAIT_MAX_COLS = 164
CACHE_DIR = os.path.join(os.path.expanduser("~"), ".miso_remote", "portraits")
# Terminal-only preferences, such as which token window the status bar shows.
SETTINGS_PATH = os.path.join(os.path.expanduser("~"), ".miso_remote", "settings.json")
USAGE_BAR_KINDS = ("daily", "weekly", "monthly")
DEFAULT_USAGE_BAR = "daily"
# Keep in step with VERSION at the project root. A server must share this major.minor.
CLIENT_VERSION = "1.8.4"
# Seconds to wait for the server during sign-in. Chat replies keep the longer default.
LOGIN_TIMEOUT = 30
# Seconds to wait for a plain read (GET) before one retry.
GET_TIMEOUT = 45


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _detail(err):
    try:
        payload = json.loads(err.read().decode("utf-8") or "{}")
    except (ValueError, OSError):
        payload = {}
    detail = payload.get("detail", payload.get("message", err.reason))
    if isinstance(detail, dict):
        return detail.get("message", str(detail))
    return str(detail)


def enable_ansi():
    # Older Windows consoles ignore ANSI colour codes until virtual terminal mode is switched on.
    if sys.platform != "win32":
        return
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.SetConsoleMode(kernel32.GetStdHandle(-11), 7)
    except (AttributeError, OSError):
        pass


def ask_password(prompt="Password: "):
    # Reads a password with no echo and one * per character typed, so the length is visible.
    # A piped session cannot redraw a * or hide anything useful, so it falls back to getpass.
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return getpass.getpass(prompt)
    _out(prompt)
    chars = []
    try:
        if sys.platform == "win32":
            _read_password_windows(chars)
        else:
            _read_password_posix(chars)
    finally:
        _out("\n")
    return "".join(chars)


def _read_password_windows(chars):
    import msvcrt
    while True:
        ch = msvcrt.getwch()
        if ch in ("\r", "\n"):
            return
        if ch == "\x03":
            raise KeyboardInterrupt
        if ch in ("\x08", "\x7f"):
            if chars:
                chars.pop()
                _out("\b \b")
            continue
        if ch in ("\x00", "\xe0"):
            msvcrt.getwch()      # the second half of a special key, such as an arrow
            continue
        if "\ud800" <= ch <= "\udbff":
            # A pasted or typed emoji arrives as two UTF-16 halves; join them back into one character.
            try:
                pair = ch + msvcrt.getwch()
                ch = pair.encode("utf-16-le", "surrogatepass").decode("utf-16-le")
            except (OSError, UnicodeDecodeError):
                continue
        if ch < " ":
            continue
        chars.append(ch)
        _out("*")


def _read_password_posix(chars):
    # cbreak keeps Ctrl+C as a signal, so the caller's finally can restore the terminal.
    import termios
    import tty
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    try:
        tty.setcbreak(fd)
        while True:
            data = os.read(fd, 1)
            if not data:
                return            # end of input: accept what was typed
            ch = decoder.decode(data)
            if not ch:
                continue          # the first byte of a multi-byte character
            if ch in ("\r", "\n"):
                return
            if ch in ("\x7f", "\x08"):
                if chars:
                    chars.pop()
                    _out("\b \b")
                continue
            if ch < " ":
                continue
            chars.append(ch)
            _out("*")
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)


def paint(hex_colour, text):
    # 24-bit colour from the server's #rrggbb value; plain text when there is none.
    m = re.fullmatch(r"#([0-9a-fA-F]{6})", hex_colour or "")
    if not m:
        return text
    r, g, b = (int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4))
    return f"\033[1;38;2;{r};{g};{b}m{text}{RESET}"


def term_size():
    return shutil.get_terminal_size((FALLBACK_WIDTH, FALLBACK_HEIGHT))


def cell_width(text):
    # Columns a plain string takes in the terminal: wide characters (CJK, emoji) take two.
    width = 0
    for c in text:
        if unicodedata.combining(c):
            continue
        width += 2 if unicodedata.east_asian_width(c) in ("W", "F") else 1
    return width


def clip(text, limit):
    return text if len(text) <= limit else text[:max(1, limit - 1)] + "…"


ANSI_CODE = re.compile(r"\x1b\[[0-9;]*m")


def strip_ansi(text):
    return ANSI_CODE.sub("", str(text))


def draw_table(headers, rows, align=None):
    # A bordered table for the info commands. Cells may carry colour codes; widths are measured without them. Columns
    # are right-aligned where align says "r". When the table would be wider than the terminal, the widest column is
    # shortened, and its text is clipped where it does not fit.
    cols = len(headers)
    align = align or ["l"] * cols
    body = [[str(c) for c in row] + [""] * (cols - len(row)) for row in rows]
    widths = [max([cell_width(strip_ansi(headers[i]))] + [cell_width(strip_ansi(r[i])) for r in body])
              for i in range(cols)]
    room = max(20, term_size().columns - 1) - (3 * cols + 1)
    while sum(widths) > room and max(widths) > 8:
        widths[widths.index(max(widths))] -= 1

    def fit(text, width, how):
        plain = strip_ansi(text)
        if cell_width(plain) > width:
            text, plain = clip(plain, width), clip(plain, width)
        pad = " " * max(0, width - cell_width(plain))
        return pad + text if how == "r" else text + pad

    def line(left, mid, right):
        return f"{DIM}{left}" + mid.join("─" * (w + 2) for w in widths) + f"{right}{RESET}"

    def row(cells, styled=False):
        parts = []
        for i, cell in enumerate(cells):
            text = fit(cell, widths[i], align[i])
            if styled:
                text = f"{BOLD}{strip_ansi(text)}{RESET}"
            parts.append(f" {text} ")
        return f"{DIM}│{RESET}" + f"{DIM}│{RESET}".join(parts) + f"{DIM}│{RESET}"

    print(line("┌", "┬", "┐"))
    print(row(headers, styled=True))
    print(line("├", "┼", "┤"))
    for cells in body:
        print(row(cells))
    print(line("└", "┴", "┘"))


def short_number(n):
    # 1234 -> 1.2k, 12400 -> 12k, 999999 -> 1.0M.
    try:
        n = int(n)
    except (TypeError, ValueError):
        return "?"
    if n >= 999_950:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1000:
        value = n / 1000
        return f"{value:.0f}k" if value >= 10 else f"{value:.1f}k"
    return str(n)


def load_settings():
    # Local preferences for this machine. A damaged or missing file means the defaults, never an error.
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_setting(key, value):
    data = load_settings()
    data[key] = value
    os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
    tmp = SETTINGS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, SETTINGS_PATH)


def usage_meter(usage, kind=DEFAULT_USAGE_BAR):
    # The chosen token window as (kind, used, limit, share): daily unless the user picked another.
    # When that window has no limit for this account, the tightest window that does is used instead,
    # so an admin or an unmetered account still sees nothing while a metered one always sees a bar.
    budgets = (usage or {}).get("token_budgets") or {}
    chosen = budgets.get(kind)
    if isinstance(chosen, dict) and chosen.get("limit"):
        limit = int(chosen["limit"])
        used = int(chosen.get("used", 0))
        return kind, used, limit, used / limit
    best = None
    for name in USAGE_BAR_KINDS:
        window = budgets.get(name)
        if not isinstance(window, dict) or not window.get("limit"):
            continue
        limit = int(window["limit"])
        used = int(window.get("used", 0))
        share = used / limit
        if best is None or share > best[3]:
            best = (name, used, limit, share)
    return best


def prompt_estimate(context, typed=""):
    # Tokens the next prompt should carry: the system prompt, the stored messages in the rolling
    # window, and what is in the input line. Same arithmetic as Engine.context_estimate and the web app.
    if not context:
        return None
    typed_tokens = (len(typed) + 3) // 4
    return (context.get("system_tokens") or 0) + (context.get("window_tokens") or 0) + typed_tokens


def major_minor(version):
    # 1.3.0-beta and 1.3.2 both count as 1.3, so patch releases never block a connection.
    m = re.match(r"(\d+)\.(\d+)", version or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def full_version(version):
    # (major, minor, patch) as numbers, so two versions can be put in order. A pre-release tag such as -beta
    # is ignored here; None when the string has no three numbers.
    m = re.match(r"(\d+)\.(\d+)\.(\d+)", version or "")
    return tuple(int(x) for x in m.groups()) if m else None


def offer_update(client, server, expected_sha, ask):
    # Offers to replace this file with the server's copy when the server runs a newer patch of the same
    # major.minor. It never downgrades, never crosses a minor version, and changes nothing without a yes.
    # Returns True when the file was replaced; the client should then be run again.
    ours, theirs = full_version(CLIENT_VERSION), full_version(server)
    if ours is None or theirs is None or theirs <= ours or theirs[:2] != ours[:2]:
        return False
    if not expected_sha:
        print(f"{DIM}The server runs {server}, but it does not publish a checksum for its client, so it cannot be "
              f"updated from here safely. Download the client from the web app.{RESET}")
        return False
    answer = ask(f"The server runs {server} and this client is {CLIENT_VERSION}. Update this client now? [y/N] ")
    if answer.strip().lower() not in ("y", "yes"):
        print(f"{DIM}Keeping this client at {CLIENT_VERSION}.{RESET}")
        return False
    try:
        data = client.download_client()
    except ApiError as err:
        raise SystemExit(f"Could not download the update: {err}. Nothing was changed.")
    # The file must match the checksum the server gave, and must itself report the server's version.
    if hashlib.sha256(data).hexdigest() != expected_sha:
        raise SystemExit("The downloaded client does not match the server's checksum. Nothing was changed; try again later.")
    try:
        text = data.decode("utf-8")
        compile(text, "miso_remote.py", "exec")
    except (UnicodeDecodeError, SyntaxError) as err:
        raise SystemExit(f"The downloaded client is not valid Python ({err}). Nothing was changed.")
    m = re.search(r'^CLIENT_VERSION = "([^"]+)"', text, re.M)
    if not m or m.group(1) != server:
        raise SystemExit(f"The server's client file reports {m.group(1) if m else 'no version'}, not {server}. "
                         "Nothing was changed; the server's VERSION file and client need to agree first.")
    # Write beside the running file, keep the old copy as a .bak, then swap the new one in.
    path = os.path.abspath(__file__)
    shutil.copy2(path, path + ".bak")
    with open(path + ".new", "wb") as f:
        f.write(data)
    os.replace(path + ".new", path)
    print(f"{GREEN}Updated this client to {server}. The old copy is saved as {os.path.basename(path)}.bak.{RESET}")
    print("Run the client again to use the new version.")
    return True


class PortraitError(Exception):
    pass


def find_chafa():
    exe = shutil.which("chafa")
    if exe:
        return exe
    # A fresh winget install is not on PATH until the shell restarts, so look where it lands.
    hits = glob.glob(os.path.expandvars(
        r"%LOCALAPPDATA%\Microsoft\WinGet\Packages\hpjansson.Chafa*\**\chafa.exe"), recursive=True)
    return hits[0] if hits else None


def _portrait_box():
    size = term_size()
    # The picture takes nearly all the window above the prompt: the heading, two messages and the
    # prompt need about eight rows, so the picture gets the rest, up to PORTRAIT_ROWS. The chafa box
    # is capped at PORTRAIT_MAX_COLS so a very wide window still leaves the picture centred.
    rows = max(6, min(PORTRAIT_ROWS, size.lines - 8))
    return max(20, min(size.columns - 2, PORTRAIT_MAX_COLS)), rows


def _image_suffix(data):
    if data[:4] == b"\x89PNG":
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return ".img"


def _read_meta(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _chafa_render(exe, image, cols, rows):
    cmd = [exe, "-f", "symbols", "-c", "full", "--symbols", "braille",
           "--dither", "diffusion", "--size", f"{cols}x{rows}", image]
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise PortraitError(f"chafa could not run: {err}")
    if done.returncode:
        raise PortraitError("chafa could not draw this picture.")
    # Cursor hide and show codes are not part of the picture; keep them out of the cache.
    text = done.stdout.decode("utf-8", "replace").replace("\r", "")
    return re.sub(r"\x1b\[\?[0-9;]*[hl]", "", text).rstrip("\n")


def portrait(client, name):
    # Returns the chafa render of a character's picture, or None when it has none. The image
    # is downloaded only when the server's hash differs from the saved one. The render is
    # redone only when the image or the box size changes.
    server_hash = client.icon_hash(name)
    if server_hash is None:
        return None
    exe = find_chafa()
    if exe is None:
        raise PortraitError("Pictures need chafa. Install it: winget install hpjansson.Chafa")
    os.makedirs(CACHE_DIR, exist_ok=True)
    key = hashlib.sha1(name.encode("utf-8")).hexdigest()[:16]
    meta_path = os.path.join(CACHE_DIR, key + ".json")
    meta = _read_meta(meta_path)
    image = os.path.join(CACHE_DIR, key + meta.get("suffix", ""))
    if meta.get("sha256") != server_hash or not meta.get("suffix") or not os.path.isfile(image):
        data = client.icon_bytes(name)
        if data is None:
            return None
        meta = {"sha256": hashlib.sha256(data).hexdigest(), "suffix": _image_suffix(data)}
        image = os.path.join(CACHE_DIR, key + meta["suffix"])
        with open(image, "wb") as f:
            f.write(data)
    cols, rows = _portrait_box()
    box = f"{cols}x{rows}"
    text_path = os.path.join(CACHE_DIR, key + ".txt")
    if meta.get("box") != box or not os.path.isfile(text_path):
        text = _chafa_render(exe, image, cols, rows)
        with open(text_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        meta["box"] = box
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f)
    with open(text_path, encoding="utf-8") as f:
        return f.read()


class _HttpsOnlyRedirects(urllib.request.HTTPRedirectHandler):
    # A redirect must not move the password onto plain http. Localhost stays allowed for testing.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urlparse(newurl)
        if target.scheme != "https" and target.hostname not in ("127.0.0.1", "localhost"):
            raise urllib.error.URLError("the server redirected to an address that is not https")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def char_path(name):
    # The admin route for one character, with its name escaped for the URL.
    return "/api/admin/characters/" + urllib.parse.quote(name, safe="")


class Client:
    def __init__(self, base):
        self.base = base
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()), _HttpsOnlyRedirects())

    def _request(self, method, path, body=None, stream=False, timeout=600):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = dict(HEADER)
        if stream:
            headers["Accept"] = "text/event-stream"
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        return self.opener.open(req, timeout=timeout)

    def _json(self, method, path, body=None, timeout=None):
        # A GET changes nothing on the server, so it gets a short wait and one retry: a stalled tunnel or
        # server then costs seconds, not ten minutes. Other calls (a model may be answering) keep the long wait.
        if timeout is None:
            timeout = GET_TIMEOUT if method == "GET" else 600
        attempts = 2 if method == "GET" else 1
        for attempt in range(attempts):
            try:
                with self._request(method, path, body, timeout=timeout) as r:
                    return json.loads(r.read().decode("utf-8") or "{}")
            except urllib.error.HTTPError as err:
                raise ApiError(err.code, _detail(err))
            except urllib.error.URLError as err:
                if isinstance(err.reason, TimeoutError) and attempt + 1 < attempts:
                    continue
                raise ApiError(0, f"request stopped: {err.reason}")
            except TimeoutError:
                if attempt + 1 < attempts:
                    print(f"{DIM}The server is slow to answer; trying once more ...{RESET}", flush=True)
                    continue
                raise ApiError(0, f"the server did not answer within {timeout} seconds")

    def _raw(self, method, path, data, content_type, filename=None):
        # A file sent as the request body, as the web wizard sends it. The server reads the file name from X-Filename.
        headers = {"X-Requested-With": "roleplay", "Content-Type": content_type or "application/octet-stream"}
        if filename:
            headers["X-Filename"] = urllib.parse.quote(filename, safe="")
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with self.opener.open(req, timeout=600) as r:
                try:
                    return json.loads(r.read().decode("utf-8") or "{}")
                except ValueError:
                    return {}
        except urllib.error.HTTPError as err:
            raise ApiError(err.code, _detail(err))
        except urllib.error.URLError as err:
            raise ApiError(0, f"request stopped: {err.reason}")

    def attitude(self, character):
        # The relationship as the settings page shows it, for this account. Read only.
        return self._json("GET", "/api/character-attitude?character=" + urllib.parse.quote(character))

    def check_version(self):
        # Runs before any password is asked for, so a mismatched client never sends one.
        # Returns what the server reported: its version, and the checksum of the client file it serves (or None).
        details = {}
        try:
            info = self._json("GET", "/api/version")
            details = info if isinstance(info, dict) else {}
        except ApiError as err:
            if err.status != 404:
                raise SystemExit(f"Could not check the server version: {err}")
            # 404 means a server older than 1.3.0-beta, which does not report one
        except ValueError:
            pass  # a page that is not JSON, so not a Miso Chat API
        except OSError as err:
            raise SystemExit(f"Could not reach the server: {err}")
        server = details.get("version", "") or ""
        theirs = major_minor(server)
        if theirs is None:
            raise SystemExit(
                f"This server does not report its version, so this client ({CLIENT_VERSION}) cannot confirm they match. "
                "The server is older than 1.3.0-beta; download the client from its web app instead.")
        if theirs != major_minor(CLIENT_VERSION):
            raise SystemExit(
                f"Version mismatch: this client is {CLIENT_VERSION} but the server runs {server}. "
                "They must share the same major and minor version. Download the client from this server's web app, which always matches it.")
        return {"version": server, "client_sha256": details.get("client_sha256") or None}

    def download_client(self):
        # The client file this server serves, as bytes. Needs a signed-in session.
        try:
            with self._request("GET", "/api/client/miso_remote.py") as r:
                return r.read()
        except urllib.error.HTTPError as err:
            raise ApiError(err.code, _detail(err))
        except urllib.error.URLError as err:
            raise ApiError(0, f"request stopped: {err.reason}")

    def login(self, username, password):
        # A short timeout, so a stalled server gives an error instead of a silent wait.
        return self._json("POST", "/api/login", {"username": username, "password": password, "remember": False},
                          timeout=LOGIN_TIMEOUT)

    def login_2fa(self, code):
        # Finishes a sign-in that needed a code. The pending cookie from the password step is kept in the jar.
        return self._json("POST", "/api/login/2fa", {"code": code}, timeout=LOGIN_TIMEOUT)

    def logout(self):
        try:
            self._json("POST", "/api/logout", {})
        except (ApiError, OSError):
            pass

    def me(self):
        return self._json("GET", "/api/me")

    def characters(self):
        return self._json("GET", "/api/characters")

    def icon_hash(self, name):
        try:
            return self._json("GET", "/api/icon/" + urllib.parse.quote(name) + "/hash")["sha256"]
        except ApiError as err:
            if err.status == 404:
                return None
            raise

    def icon_bytes(self, name):
        try:
            with self._request("GET", "/api/icon/" + urllib.parse.quote(name)) as r:
                return r.read()
        except urllib.error.HTTPError as err:
            if err.code == 404:
                return None
            raise ApiError(err.code, _detail(err))

    def context(self, character):
        # Estimated prompt size for the next message: see Engine.context_estimate.
        return self._json("GET", "/api/context?" + urllib.parse.urlencode({"character": character}))

    def history(self, character):
        return self._json("GET", "/api/history?" + urllib.parse.urlencode({"character": character})).get("messages", [])

    def edit_message(self, character, index, text):
        # Changes the wording of one saved message on the server. No model call. Returns the whole chat after the edit.
        return self._json("POST", "/api/edit", {"character": character, "index": index, "text": text})

    def memory(self, character):
        return self._json("GET", "/api/memory?" + urllib.parse.urlencode({"character": character}))

    def set_persona(self, name):
        return self._json("POST", "/api/persona", {"persona": name})

    def palace(self, character):
        # This account's Mind Palace for one character; the first read copies the character's starting one.
        return self._json("GET", "/api/character-palace?" + urllib.parse.urlencode({"character": character}))

    def set_palace(self, character, entries, recursive=None, budget=None):
        # Saves the whole entry list. The settings are sent back as read, so an entry never resets them.
        body = {"entries": entries}
        if recursive is not None:
            body["recursive"] = recursive
        if budget is not None:
            body["budget"] = budget
        return self._json("POST", "/api/character-palace?" + urllib.parse.urlencode({"character": character}), body)

    # ---- the character editor (admin routes). A read gives the card as the editor shows it; a write saves one part.

    def admin_character(self, name):
        return self._json("GET", char_path(name))

    def save_character(self, name, body):
        # The whole card is sent every time: the server writes the card's text from the body it gets.
        return self._json("PUT", char_path(name), body)

    def set_relationship(self, name, values):
        return self._json("PUT", char_path(name) + "/relationship", values)

    def agentic(self, name):
        return self._json("GET", char_path(name) + "/agentic")

    def set_agentic(self, name, agentic, emotions):
        return self._json("PUT", char_path(name) + "/agentic", {"agentic": agentic, "emotions": emotions})

    def expression_put(self, name, emotion, data, kind):
        return self._raw("POST", char_path(name) + "/expression/" + urllib.parse.quote(emotion, safe=""), data, kind)

    def expression_remove(self, name, emotion):
        return self._json("DELETE", char_path(name) + "/expression/" + urllib.parse.quote(emotion, safe=""))

    def icon_put(self, name, data, kind):
        return self._raw("POST", char_path(name) + "/icon", data, kind)

    def background_add(self, name, data, kind):
        return self._raw("POST", char_path(name) + "/backgrounds", data, kind)

    def background_remove(self, name, bid):
        return self._json("DELETE", char_path(name) + "/backgrounds/" + urllib.parse.quote(bid, safe=""))

    def music_add(self, name, data, kind, title):
        query = urllib.parse.urlencode({"title": title})
        return self._raw("POST", char_path(name) + "/music?" + query, data, kind)

    def music_order(self, name, ids):
        return self._json("PUT", char_path(name) + "/music/order", {"ids": ids})

    def music_remove(self, name, tid):
        return self._json("DELETE", char_path(name) + "/music/" + urllib.parse.quote(tid, safe=""))

    def voice(self, name):
        return self._json("GET", char_path(name) + "/voice")

    def set_voice(self, name, body):
        return self._json("PUT", char_path(name) + "/voice", body)

    def voice_sample_put(self, name, data, kind):
        return self._raw("POST", char_path(name) + "/voice/sample", data, kind)

    def voice_sample_remove(self, name):
        return self._json("DELETE", char_path(name) + "/voice/sample")

    def starting_palace(self, name):
        # The palace every new account starts from. Only the character's editors can change it.
        return self._json("GET", char_path(name) + "/palace")

    def set_starting_palace(self, name, entries, recursive, budget):
        return self._json("POST", char_path(name) + "/palace",
                          {"entries": entries, "recursive": recursive, "budget": budget})

    def export_character(self, name, history):
        # The character's zip as bytes. history=True adds this account's chat history and memories for it.
        query = urllib.parse.urlencode({"history": "1" if history else "0"})
        try:
            with self._request("GET", char_path(name) + "/export?" + query) as r:
                return r.read()
        except urllib.error.HTTPError as err:
            raise ApiError(err.code, _detail(err))
        except urllib.error.URLError as err:
            raise ApiError(0, f"request stopped: {err.reason}")

    # ---- read-only views for /mood, /tensions and /stats

    def mood(self, character):
        return self._json("GET", "/api/character-state?" + urllib.parse.urlencode({"character": character}))

    def palace_audit(self, character):
        return self._json("GET", "/api/character-palace/audit?" + urllib.parse.urlencode({"character": character}))

    def tensions(self, character):
        return self._json("GET", "/api/tensions?" + urllib.parse.urlencode({"character": character}))

    # ---- worlds: the account's own settings for stories. The default is used by chats that have no world of their own.

    def worlds(self):
        return self._json("GET", "/api/worlds")

    def create_world(self, body):
        return self._json("POST", "/api/worlds", body)

    def set_default_world(self, wid):
        # None clears the default.
        return self._json("POST", "/api/worlds/default", {"world": wid})

    def set_settings(self, body):
        return self._json("POST", "/api/settings", body)

    def group_limits(self):
        return self._json("GET", "/api/groups")

    def create_group(self, name, members):
        return self._json("POST", "/api/groups", {"name": name, "members": members})

    def autofill(self, character):
        # The server drafts the user's next message; nothing is saved to the chat until it is sent.
        return self._json("POST", "/api/autofill", {"character": character})

    def send(self, character, message, on_event):
        self._stream("/api/chat", {"character": character, "message": message, "today": time.strftime("%Y-%m-%d")}, on_event)

    def regenerate(self, character, on_event):
        # A new reply to the last message. The server keeps the old one as an alternative.
        self._stream("/api/regenerate", {"character": character}, on_event)

    def _stream(self, path, body, on_event):
        # Each SSE event is `event: <name>` then `data: <json>`, with a blank line after it.
        try:
            resp = self._request("POST", path, body, stream=True)
        except urllib.error.HTTPError as err:
            raise ApiError(err.code, _detail(err))
        with resp:
            if "application/json" in (resp.headers.get("Content-Type") or ""):
                on_event("command", json.loads(resp.read().decode("utf-8")).get("command") or {})
                return
            event, data = "message", []
            for raw in resp:
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if line == "":
                    if data:
                        on_event(event, json.loads("\n".join(data)))
                    event, data = "message", []
                elif line.startswith("event: "):
                    event = line[7:]
                elif line.startswith("data: "):
                    data.append(line[6:])


PLAIN = (False, False, False)


def _out(s):
    sys.stdout.write(s)
    sys.stdout.flush()


def sgr_for(style):
    # Full style each time: reset, then the attributes that are on.
    bold, italic, quote = style
    codes = ["0"]
    if bold:
        codes.append("1")
    if italic:
        codes.append("3")
    if quote:
        codes.append("32")
    return f"\x1b[{';'.join(codes)}m"


def to_ansi(segments):
    # Joins (character, style) pairs; SGR codes are written only where the style changes.
    out, pen = [], PLAIN
    for ch, style in segments:
        if style != pen:
            out.append(sgr_for(style))
            pen = style
        out.append(ch)
    if pen != PLAIN:
        out.append(RESET)
    return "".join(out)


class TextStyler:
    # Turns chat text into (character, style) pairs, where style is (bold, italic, quote).
    # *x* is italic, **x** is bold and "quoted speech" is green. A star run waits for the next
    # character, because only then is it known whether it opens or closes a style.
    # A line break closes every open style, so an unclosed star cannot run past its line.
    def __init__(self):
        self.quote = self.italic = self.bold = False
        self.stars = 0
        self.prev = " "

    def _style(self):
        return (self.bold, self.italic, self.quote)

    def _marker(self, n, nxt):
        if n not in (1, 2):
            return [("*", self._style())] * n
        kind = "italic" if n == 1 else "bold"
        is_open = getattr(self, kind)
        # A marker opens at the start of a word and closes at the end of one, so a*b stays literal.
        starts_word = self.prev.isspace() or self.prev in "([{\"'"
        if is_open and not self.prev.isspace():
            setattr(self, kind, False)
        elif not is_open and starts_word and nxt and not nxt.isspace():
            setattr(self, kind, True)
        else:
            return [("*", self._style())] * n
        return []

    def feed(self, text):
        out = []
        for c in text:
            if c == "*":
                self.stars += 1
                continue
            if self.stars:
                out.extend(self._marker(self.stars, c))
                self.stars = 0
            if c == "\n":
                self.quote = self.italic = self.bold = False
            elif c == '"':
                self.quote = not self.quote
            out.append((c, self._style()))
            self.prev = c
        return out

    def finish(self):
        out = self._marker(self.stars, "") if self.stars else []
        self.stars = 0
        self.quote = self.italic = self.bold = False
        return out

    @staticmethod
    def segments(text):
        styler = TextStyler()
        return styler.feed(text) + styler.finish()

    @staticmethod
    def render(text):
        return to_ansi(TextStyler.segments(text))


# The emotion tag the model puts at the very start of a reply, as the server reads it (rp_core.EMOTION_TAG).
# A tag naming an emotion the speaker does not have is left in the text, as the server leaves it.
EMOTION_TAG = re.compile(r"^\s*\[\[\s*(?:[^\]|\n]+\|)?\s*([a-z]+)\s*\]{2,}\s*", re.I)
# Names the server reads as another emotion (web/expressions.EMOTION_ALIASES). "warm" is read as "happy".
EMOTION_ALIASES = {"warm": "happy"}
# How far into a reply the client waits for a tag to finish before it gives up and shows the text as it is.
TAG_LIMIT = 80


def split_emotion(body, known, final=False):
    # Takes the emotion tag off the front of a reply, always, so no [[...]] is shown. known is the emotions the speaker
    # has an emoticon for; the emotion is returned only when it is one of them. Returns (emotion, text). While the start
    # of the reply could still be a tag that has not finished arriving, returns (None, None) so the caller waits.
    match = EMOTION_TAG.match(body)
    if match:
        name = EMOTION_ALIASES.get(match.group(1).lower(), match.group(1).lower())
        return (name if name in known else ""), body[match.end():]
    head = body.lstrip()
    if not final and len(head) < TAG_LIMIT and ("[[".startswith(head[:2]) or head.startswith("[[")) and "]]" not in head:
        return None, None
    return "", body


class Message:
    # One message: a bullet and the speaker's name in the speaker's colour, with the text
    # wrapped under them. The name appears at once; the text follows as it arrives, a word
    # at a time, so a word is never split between rows. No borders are drawn.
    INDENT = 2

    def __init__(self, speaker, colour, emote=""):
        self.width = max(20, term_size().columns)
        self.room = max(8, self.width - self.INDENT)
        self.styler = TextStyler()
        self.word = []
        self.col = 0
        self.pen = PLAIN
        self.row_started = False
        name = speaker[:max(1, self.width - 4)]
        # The emoticon sits beside the name when the speaker has emotions on; it is text, not a picture.
        tail = f" {BOLD}({emote}){RESET}" if emote else ""
        if colour:
            _out(f"{paint(colour, '●')} {paint(colour, name)}{tail}\n")
        else:
            _out(f"● {BOLD}{name}{RESET}{tail}\n")

    def _begin(self):
        self.col = 0
        self.pen = PLAIN
        self.row_started = False

    def _put(self, seg):
        ch, style = seg
        if not self.row_started:
            _out(" " * self.INDENT)
            self.row_started = True
        if style != self.pen:
            _out(sgr_for(style))
            self.pen = style
        _out(ch)
        self.col += cell_width(ch)

    def _end_line(self):
        if self.pen != PLAIN:
            _out(RESET)
        _out("\n")
        self._begin()

    def _word_width(self):
        return sum(cell_width(seg[0]) for seg in self.word)

    def _flush_word(self):
        while self.word:
            room = self.room - self.col
            if room <= 0:
                self._end_line()
                continue
            if self._word_width() <= room:
                for seg in self.word:
                    self._put(seg)
                self.word = []
                return
            if self.col > 0:
                self._end_line()
                continue
            # A word wider than the whole row is split across rows.
            moved = False
            while self.word:
                width = cell_width(self.word[0][0])
                if moved and width > room:
                    break
                self._put(self.word.pop(0))
                room -= width
                moved = True
                if room <= 0:
                    break
            self._end_line()

    def _segment(self, seg):
        ch = seg[0]
        if ch == "\n":
            self._flush_word()
            self._end_line()
        elif ch == " ":
            self._flush_word()
            if 0 < self.col < self.room:
                self._put(seg)
        else:
            self.word.append(seg)

    def write_text(self, text):
        for seg in self.styler.feed(text):
            self._segment(seg)

    def close(self):
        for seg in self.styler.finish():
            self._segment(seg)
        self._flush_word()
        if not self.row_started:
            _out("\n")
        else:
            self._end_line()
            _out("\n")   # a second blank line between messages, so each one stands apart
        _out("\n")


class KeyReader:
    # Reads keys one at a time, with no echo, and names the ones the composer acts on.
    # Windows reads through msvcrt; elsewhere the terminal is put in cbreak mode. The menus of
    # the client keep plain input(); this is only open while a chat is.

    CONTROL = {"\x03": "ctrl-c", "\x04": "ctrl-d", "\x15": "ctrl-u", "\x17": "ctrl-w",
               "\x01": "ctrl-a", "\x05": "ctrl-e", "\x0b": "ctrl-k", "\x0c": "ctrl-l"}
    CSI = {"A": "up", "B": "down", "C": "right", "D": "left", "H": "home", "F": "end", "Z": "tab"}
    TILDE = {"1": "home", "3": "delete", "4": "end", "5": "pageup", "6": "pagedown",
             "200": "paste-start", "201": "paste-end"}

    def __init__(self):
        self.windows = sys.platform == "win32"
        self.fd = None
        self.saved = None
        self.pending = []
        self.last_key = None
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")

    def __enter__(self):
        if not self.windows:
            import termios
            import tty
            self.fd = sys.stdin.fileno()
            self.saved = termios.tcgetattr(self.fd)
            tty.setcbreak(self.fd)
            # Keep Enter as a carriage return and send Ctrl+J as a line feed, so Ctrl+J can add a newline
            # without sending. The terminal driver otherwise turns both into the same key.
            attrs = termios.tcgetattr(self.fd)
            attrs[0] &= ~termios.ICRNL
            termios.tcsetattr(self.fd, termios.TCSANOW, attrs)
            # Bracket pastes, so a line break in a pasted paragraph is not taken as a send.
            _out("\x1b[?2004h")
        return self

    def __exit__(self, *exc):
        if not self.windows:
            import termios
            _out("\x1b[?2004l")
            if self.saved is not None:
                termios.tcsetattr(self.fd, termios.TCSADRAIN, self.saved)
                self.saved = None
        self.pending = []
        return False

    def read(self, timeout=None):
        # One key, or None when nothing arrived before the timeout.
        if self.pending:
            return self.pending.pop(0)
        return self._read_windows(timeout) if self.windows else self._read_posix(timeout)

    def _read_windows(self, timeout):
        import msvcrt
        end = None if timeout is None else time.monotonic() + timeout
        while not msvcrt.kbhit():
            if end is not None and time.monotonic() >= end:
                return None
            time.sleep(0.02)
        ch = msvcrt.getwch()
        now = time.monotonic()
        # A paste reaches the console as a burst of keys, far faster than a person types.
        burst = self.last_key is not None and now - self.last_key < 0.03
        self.last_key = now
        if ch in ("\x00", "\xe0"):
            return {"H": "up", "P": "down", "K": "left", "M": "right", "G": "home",
                    "O": "end", "S": "delete", "I": "pageup", "Q": "pagedown"}.get(msvcrt.getwch(), "")
        if "\ud800" <= ch <= "\udbff":
            # An emoji arrives as two UTF-16 halves; join them back into one character.
            try:
                pair = ch + msvcrt.getwch()
                ch = pair.encode("utf-16-le", "surrogatepass").decode("utf-16-le")
            except (OSError, UnicodeDecodeError):
                return ""
        if ch == "\r":
            # The console offers no bracket marks for a paste, so a line break that arrives inside a
            # burst of keys is taken as text rather than a send. A CRLF pair counts once.
            if burst and msvcrt.kbhit():
                follow = msvcrt.getwch()
                if follow in ("\r", "\n"):
                    pass
                elif follow in ("\x00", "\xe0"):
                    msvcrt.getwch()      # the rest of a special key, which a paste cannot carry
                else:
                    self.pending.insert(0, follow)
                return "\n"
            return "enter"
        if ch == "\n":
            if burst:
                return "\n"
            return "shift-enter"
        if ch in ("\x08", "\x7f"):
            return "backspace"
        if ch == "\t":
            return "tab"
        if ch == "\x1b":
            # Windows Terminal and other modern hosts send Shift+Enter as an escape sequence.
            # Collect the whole sequence before deciding, so a lone Escape still works.
            seq = ch
            end = time.monotonic() + 0.05
            while True:
                if msvcrt.kbhit():
                    seq += msvcrt.getwch()
                    end = time.monotonic() + 0.05
                elif time.monotonic() >= end:
                    break
                else:
                    time.sleep(0.01)
            if seq in ("\x1b\r", "\x1b\n", "\x1b[13;2u"):
                return "shift-enter"
            m = re.match(r"\x1b\[(\d+);(\d+)u", seq)
            if m and m.group(1) == "13" and m.group(2) in ("2", "3", "4", "5", "6"):
                return "shift-enter"
            return "escape"
        if ch in self.CONTROL:
            return self.CONTROL[ch]
        return "" if ord(ch[:1]) < 32 else ch

    def _read_posix(self, timeout):
        import select
        if self.fd is None:
            self.fd = sys.stdin.fileno()
        ready, _, _ = select.select([self.fd], [], [], timeout)
        if not ready:
            return None
        data = os.read(self.fd, 256)
        if not data:
            return "eof"
        self.pending.extend(self._parse(self.decoder.decode(data)))
        return self.pending.pop(0) if self.pending else None

    def _parse(self, chars):
        # One read can hold a whole pasted line, so an escape sequence, or a run of text, is split here.
        out, i = [], 0
        while i < len(chars):
            c = chars[i]
            if c == "\x1b":
                mouse = re.match(r"\x1b\[<(\d+);(\d+);(\d+)([Mm])", chars[i:])
                if mouse:
                    # A left-button press, as click:column:row (1-based). Releases, drags and the wheel are dropped.
                    if mouse.group(4) == "M" and int(mouse.group(1)) == 0:
                        out.append(f"click:{mouse.group(2)}:{mouse.group(3)}")
                    i += mouse.end()
                    continue
                m = re.match(r"\x1b\[(\d*)(?:;(\d+))?([A-Za-z~])", chars[i:])
                if m:
                    first, final, mod = m.group(1), m.group(3), m.group(2)
                    if final == "u" and first == "13" and mod == "2":
                        out.append("shift-enter")
                    elif final == "R" and mod:
                        out.append(f"cursor:{first}:{mod}")   # the terminal's answer to a cursor position query
                    elif final == "~":
                        out.append(self.TILDE.get(first, ""))
                    elif first == "1" and final in ("A", "B"):
                        out.append("home" if final == "A" else "end")
                    else:
                        out.append(self.CSI.get(final, ""))
                    i += m.end()
                    continue
                if i + 1 < len(chars) and chars[i + 1] in ("\r", "\n"):
                    out.append("shift-enter")
                    i += 2
                    continue
                out.append("escape")

            elif c == "\r":
                # A CRLF pair, as a paste may carry, is one line break.
                out.append("enter")
                if i + 1 < len(chars) and chars[i + 1] == "\n":
                    i += 1
            elif c == "\n":
                # Ctrl+J: a newline that does not send.
                out.append("shift-enter")
            elif c in ("\x7f", "\x08"):
                out.append("backspace")
            elif c == "\t":
                out.append("tab")
            elif c in self.CONTROL:
                out.append(self.CONTROL[c])
            elif c >= " ":
                out.append(c)
            i += 1
        return out


class Spinner:
    # A one-line "working" mark for the wait before the first token. halt() is called before
    # anything else is printed, so the mark never runs into the reply.

    FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

    def __init__(self, label):
        self.label = label
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.thread = None
        self.running = False

    def start(self):
        self.running = True
        self.thread = threading.Thread(target=self._spin, daemon=True)
        self.thread.start()

    def _spin(self):
        i = 0
        while not self.stop.is_set():
            frame = self.FRAMES[i % len(self.FRAMES)]
            with self.lock:
                if self.stop.is_set():
                    return
                _out(f"\r{DIM}{frame} {self.label}{RESET}\x1b[K")
            i += 1
            self.stop.wait(0.09)

    def halt(self):
        if not self.running:
            return
        self.stop.set()
        self.thread.join(timeout=0.3)
        with self.lock:
            _out("\r\x1b[K")
        self.running = False


class Composer:
    # The prompt at the bottom of a chat, drawn as a rounded box the way Codewhale's is.
    #
    # The box spans the window width. The character's name sits in the top border, the typed line
    # follows an accent ❯, and the status row (model, clock, token meter, next prompt size) sits in
    # the bottom border. The box redraws in place, so the chat scrolls above it, and it is redrawn
    # while idle when the window is resized or the clock moves on.

    GLYPH = "❯"
    PREFIX = 2          # the glyph and a space; continuation rows line up under the text
    EDGE = 2            # the border and its inner space, on each side

    def __init__(self, status_fn, label="", colour=None):
        self.status_fn = status_fn
        self.label = label or ""      # shown in the top border, usually the character's name
        self.colour = colour          # the accent for the glyph and the name
        self.face = ""                # the character's emoticon, shown after the name (decision model chats)
        self.face_dim = False         # True while the face is only the placeholder, not a decided emotion
        self.face_dirty = False       # set when the face changed; the idle loop redraws the box for it
        self.keys = KeyReader()
        self.text = []
        self.cursor = 0
        self.drawn = 0
        self.cursor_row = 0
        self.history = []
        self.hist = 0
        self.pasting = False
        self.goal_col = None       # the column Up and Down aim for, kept while moving through short lines
        self.row_starts = [0]      # text index where each laid-out row begins, from the last draw
        self.row_offset = 0        # rows scrolled off the top of the box in the last draw
        self.row_shown = 0         # the row of the cursor inside the visible part of the box
        self.click = None          # a click waiting for the terminal to say where the cursor is
        # Set while a message is being edited: Ctrl+C then cancels the edit even when the line has text.
        self.cancel_on_ctrl_c = False
        self.interactive = bool(sys.stdin.isatty() and sys.stdout.isatty())

    def read(self, initial=""):
        # One line of input. Raises KeyboardInterrupt on an empty line's Ctrl+C, EOFError on Ctrl+D.
        # initial is text put in the prompt to be edited, as /autofill does with its draft.
        self.text, self.cursor = list(initial), len(initial)
        self.hist, self.pasting = len(self.history), False
        if not self.interactive:
            return self._read_plain(initial)
        mouse = self.cancel_on_ctrl_c and not self.keys.windows
        with self.keys:
            if mouse:
                _out("\x1b[?1000h\x1b[?1006h")    # button presses, with coordinates that survive wide windows
            try:
                self._render()
                size, clock = term_size(), time.strftime("%H:%M")
                while True:
                    try:
                        key = self.keys.read(0.25)
                    except KeyboardInterrupt:
                        key = "ctrl-c"
                    if key is None:
                        # A face that arrived after the reply is drawn here, in place, while the reader types.
                        if self.face_dirty:
                            self.face_dirty = False
                            self._render()
                        # An idle prompt still follows the window and the clock, the way a coding
                        # agent's footer does: a resize or a new minute redraws it in place.
                        now, minute = term_size(), time.strftime("%H:%M")
                        if now != size or minute != clock:
                            size, clock = now, minute
                            self._render()
                        continue
                    line = self._apply(key)
                    if line is not None:
                        return line
            finally:
                if mouse:
                    _out("\x1b[?1006l\x1b[?1000l")
                self._erase()

    def _read_plain(self, initial=""):
        status_plain, status_styled = self.status_fn("", term_size().columns)
        if status_plain:
            print(status_styled or status_plain, file=sys.stderr)
        if initial:
            # A piped prompt cannot be edited in place, so the draft is shown and the line is read as usual.
            print(f"{DIM}draft: {initial}{RESET}", file=sys.stderr)
        line = input(f"{self.GLYPH} ")
        print()
        return line

    def _apply(self, key):
        # Returns the line on Enter, otherwise None. Keys that end the chat raise.
        if key == "ctrl-c":
            if not self.text or self.cancel_on_ctrl_c:
                raise KeyboardInterrupt
            self.text, self.cursor = [], 0
            self._render()
            return None
        if key == "ctrl-d":
            if not self.text:
                raise EOFError
            del self.text[self.cursor:self.cursor + 1]
            self._render()
            return None
        if key == "eof":
            raise EOFError
        if key == "paste-start":
            self.pasting = True
            return None
        if key == "paste-end":
            self.pasting = False
            self._render()
            return None
        if self.pasting:
            self._insert("\n" if key in ("enter", "shift-enter") else key)
            if not self.keys.pending:   # one redraw for the whole paste, not one per character
                self._render()
            return None
        if key.startswith("click:"):
            # Ask where the cursor is on screen; the reply arrives as a cursor: key and places the click.
            if self.drawn:
                self.click = key.split(":")[1:]
                _out("\x1b[6n")
            return None
        if key.startswith("cursor:"):
            self._place_click(int(key.split(":")[1]))
            return None
        vertical = key in ("up", "down")
        if not vertical:
            self.goal_col = None
        if key == "shift-enter":
            self._insert("\n")
            self._render()
            return None
        if key == "enter":
            line = "".join(self.text).strip()
            if not line:
                if self.cancel_on_ctrl_c:
                    return ""      # an emptied edit is handed back, and the edit is cancelled
                self._render()
                return None
            if not self.history or self.history[-1] != line:
                self.history.append(line)
            return line
        if key == "backspace":
            if self.cursor:
                del self.text[self.cursor - 1]
                self.cursor -= 1
        elif key in ("delete", "ctrl-k"):
            del self.text[self.cursor:self.cursor + (1 if key == "delete" else len(self.text))]
        elif key == "left":
            self.cursor = max(0, self.cursor - 1)
        elif key == "right":
            self.cursor = min(len(self.text), self.cursor + 1)
        elif vertical:
            self._move_vertical(-1 if key == "up" else 1)
        elif key in ("home", "ctrl-a"):
            self.cursor = 0
        elif key in ("end", "ctrl-e"):
            self.cursor = len(self.text)
        elif key == "ctrl-u":
            del self.text[:self.cursor]
            self.cursor = 0
        elif key == "ctrl-w":
            self._kill_word()
        elif key == "ctrl-l":
            _out(CLEAR)
            self.drawn = 0
        elif key == "tab":
            self._insert("    ")
        elif len(key) == 1:
            self._insert(key)
        self._render()
        return None

    def _insert(self, text):
        # A tab has no fixed width in a terminal, so it becomes spaces; other control characters
        # cannot be laid out at all and are dropped.
        clean = text.replace("\t", "    ")
        clean = "".join(c for c in clean if c == "\n" or c >= " ")
        self.text[self.cursor:self.cursor] = list(clean)
        self.cursor += len(clean)

    def _kill_word(self):
        end = start = self.cursor
        while start > 0 and self.text[start - 1].isspace():
            start -= 1
        while start > 0 and not self.text[start - 1].isspace():
            start -= 1
        del self.text[start:end]
        self.cursor = start

    def _row_bounds(self, row):
        # The text indices a laid-out row covers: its first character, and the index just past its last one.
        start = self.row_starts[row]
        stop = self.row_starts[row + 1] if row + 1 < len(self.row_starts) else len(self.text) + 1
        end = start
        while end < len(self.text) and end < stop and self.text[end] != "\n":
            end += 1
        return start, end

    def _index_at(self, row, col):
        # The cursor position in a laid-out row nearest to a screen column; past the end of the row lands on its end.
        start, end = self._row_bounds(row)
        width = 0
        for i in range(start, end):
            w = cell_width(self.text[i])
            if width + w > col:
                return i if col - width < w - col + width or w == 1 else i + 1
            width += w
        return end

    def _move_vertical(self, step):
        # Up and Down move through the rows of the text. History is recalled only when the cursor is already on the
        # first row (Up) or the last (Down), and never while a message is being edited, so the edit is not lost.
        _, row, col = self._wrap(max(24, term_size().columns) - 2 * self.EDGE - self.PREFIX)
        target = row + step
        if 0 <= target < len(self.row_starts):
            if self.goal_col is None:
                self.goal_col = col
            self.cursor = self._index_at(target, self.goal_col)
        elif not self.cancel_on_ctrl_c:
            self.goal_col = None
            self._recall(step)

    def _place_click(self, screen_row):
        # screen_row is where the terminal says the typed row is. The click lands that many rows above or below it.
        click, self.click = self.click, None
        if not click or not self.drawn:
            return
        col, row = int(click[0]), int(click[1])
        target = self.row_offset + self.row_shown + (row - screen_row)
        shown = target - self.row_offset
        if not 0 <= target < len(self.row_starts) or not 0 <= shown < self.drawn - 2:
            return      # a click on a border, or outside the box
        self.goal_col = None
        self.cursor = self._index_at(target, max(0, col - 1 - self.EDGE - self.PREFIX))
        self._render()

    def _recall(self, step):
        if not self.history:
            return
        self.hist = max(0, min(len(self.history), self.hist + step))
        self.text = list(self.history[self.hist]) if self.hist < len(self.history) else []
        self.cursor = len(self.text)

    def _wrap(self, room):
        # The typed text as rows that fit the room between the borders, and where the cursor sits.
        # Widths are carried along as each row is built, so a long line stays cheap to lay out.
        room = max(8, room)
        rows, widths = [[]], [0]
        starts = [0]
        cursor_row = cursor_col = 0
        for index, c in enumerate(self.text):
            if index == self.cursor:
                cursor_row, cursor_col = len(rows) - 1, widths[-1]
            if c == "\n":
                rows.append([])
                widths.append(0)
                starts.append(index + 1)
                continue
            width = cell_width(c)
            if widths[-1] + width > room:
                if c == " ":
                    continue      # a space that would overflow is dropped, not carried to the next row
                rows.append([])
                widths.append(0)
                starts.append(index)
            rows[-1].append(c)
            widths[-1] += width
        if self.cursor >= len(self.text):
            cursor_row, cursor_col = len(rows) - 1, widths[-1]
        self.row_starts = starts
        return ["".join(row) for row in rows], cursor_row, cursor_col

    def _border(self, columns, left, right, plain, styled):
        # A border row: one cap, the label, a fill to the far edge, then the other cap.
        fill = columns - 2 - cell_width(plain)
        return f"{DIM}{left}{RESET}{styled}{DIM}{'─' * max(0, fill)}{right}{RESET}\n"

    def _render(self):
        size = term_size()
        columns = max(24, size.columns)
        text_room = columns - 2 * self.EDGE - self.PREFIX
        rows, cursor_row, cursor_col = self._wrap(text_room)
        # A long message scrolls inside the box rather than pushing the transcript off the screen.
        room = max(1, size.lines - 6)
        offset = 0
        if len(rows) > room:
            offset = min(max(0, cursor_row - room + 1), len(rows) - room)
            rows = rows[offset:offset + room]
            cursor_row -= offset
        self.row_offset, self.row_shown = offset, cursor_row
        status_plain, status_styled = self.status_fn("".join(self.text), max(12, columns - 6))
        title = clip(self.label, max(4, columns - 14)) if self.label else ""
        if title:
            face_plain = f" {self.face}" if self.face else ""
            face_styled = (f" {DIM}{self.face}{RESET}" if self.face_dim else f" {BOLD}{self.face}{RESET}") if self.face else ""
            head_plain = f"─ {title}{face_plain} "
            head_styled = f"{DIM}─ {RESET}{paint(self.colour, title)}{face_styled}{DIM} "
        else:
            head_plain, head_styled = "─ ", f"{DIM}─ {RESET}"
        foot_plain = f"─ {status_plain} " if status_plain else "─ "
        foot_styled = f"{DIM}─ {RESET}{status_styled}{DIM} " if status_plain else f"{DIM}─ {RESET}"
        # The old box is lifted and the new one drawn in a single write, so no blank frame is shown between.
        out = [HIDE_CURSOR, SYNC_START, self._erase_code(), self._border(columns, "╭", "╮", head_plain, head_styled)]
        for i, row in enumerate(rows):
            if i == 0 and offset:
                glyph = f"{DIM}↑ {RESET}"
            elif i == 0:
                glyph = f"{paint(self.colour, self.GLYPH)}{BOLD}{RESET} " if self.colour else f"{GREEN}{BOLD}{self.GLYPH}{RESET} "
            else:
                glyph = " " * self.PREFIX
            pad = " " * max(0, text_room - cell_width(row))
            out.append(f"{DIM}│{RESET} {glyph}{row}{pad} {DIM}│{RESET}\n")
        out.append(self._border(columns, "╰", "╯", foot_plain, foot_styled))
        self.drawn = len(rows) + 2
        self.cursor_row = 1 + cursor_row          # the typed row, counted from the top border
        up = self.drawn - self.cursor_row         # from the row under the box back to the typed row
        if up > 0:
            out.append(f"\x1b[{up}A")
        out.append(f"\r\x1b[{self.EDGE + self.PREFIX + cursor_col}C")
        out.append(SHOW_CURSOR + SYNC_END)
        _out("".join(out))

    def _erase_code(self):
        # The codes that lift any drawing of the box, leaving the cursor where the transcript continues.
        if not self.drawn:
            return ""
        below = self.drawn - self.cursor_row   # the typed row down to the row under the box
        down = f"\x1b[{below}B" if below > 0 else ""
        return f"{down}\r\x1b[{self.drawn}A\x1b[J"

    def _erase(self):
        if not self.drawn:
            return
        _out(self._erase_code())
        self.drawn = 0


# ---- Creating a character from files (the terminal form of the web character wizard)

UPLOAD_LIMIT = {"draft": 10 * 1024 * 1024, "image": 10 * 1024 * 1024, "zip": 60 * 1024 * 1024,
                "background": 60 * 1024 * 1024, "music": 60 * 1024 * 1024, "voice": 20 * 1024 * 1024}
CARD_TEXT_MAX = 20000     # the editor's limit for the card and the context, as the server enforces it
PALACE_BUDGET = 3000      # the budget the web wizard saves an imported lorebook with
EXTRA_TYPES = {".webp": "image/webp", ".webm": "video/webm", ".mov": "video/quicktime", ".md": "text/markdown"}
VOICE_CHOICES = ("female", "male")
# The seven sections of a world, in the order the web editor shows them.
WORLD_SECTIONS = (("locations", "Locations"), ("magic", "Magic systems"), ("rules", "Rules"),
                  ("civilisations", "Civilisations"), ("factions", "Factions"), ("technology", "Technology"),
                  ("other", "Other details"))
# The language codes web/voice.py accepts. Kept in step with its LANGS table.
VOICE_LANG_CODES = ("en", "en-GB", "en-US", "ar", "da", "de", "el", "fi", "fr", "he", "it", "ja", "ko", "nl",
                    "pl", "pt", "es", "sv", "tr", "zh")


# The reasons the Mind Palace audit gives for an entry, in words for the terminal.
PALACE_FLAGS = {"never_triggered": "never used", "orphaned": "unused for a long time",
                "over_firing": "fires in most recent messages", "dead_reference": "names something that is not defined"}


def tokens_for(chars):
    # Estimated tokens for a number of characters, at about four characters a token, as the server counts them.
    return (int(chars) + 3) // 4


def track_length(seconds):
    # A track's length as m:ss, or empty when the server did not give one.
    try:
        total = int(float(seconds))
    except (TypeError, ValueError):
        return ""
    return f"{total // 60}:{total % 60:02d}"


def clean_path(text):
    # A path as typed or dragged into the terminal: outer quotes, a file:// address, backslash escapes on
    # Linux and macOS, and ~ are all accepted.
    p = (text or "").strip()
    if len(p) >= 2 and p[0] == p[-1] and p[0] in "\"'":
        p = p[1:-1].strip()
    if p.lower().startswith("file://"):
        p = urllib.parse.unquote(urllib.parse.urlparse(p).path)
        if sys.platform == "win32" and len(p) > 2 and p[0] == "/" and p[2] == ":":
            p = p[1:]          # file:///C:/... keeps a slash in front of the drive letter
    if sys.platform != "win32":
        p = re.sub(r"\\(.)", r"\1", p)   # a backslash before a space or bracket, as a shell writes it
    return os.path.expanduser(p)


def read_upload(path, limit):
    # A file for upload, as (bytes, name, content type). Raises ValueError with a message for the user.
    if not os.path.isfile(path):
        raise ValueError("No file at that path.")
    if os.path.getsize(path) > limit:
        raise ValueError(f"That file is larger than {limit // (1024 * 1024)} MB.")
    with open(path, "rb") as f:
        data = f.read()
    name = os.path.basename(path)
    ext = os.path.splitext(name)[1].lower()
    kind = EXTRA_TYPES.get(ext) or mimetypes.guess_type(name)[0] or "application/octet-stream"
    return data, name, kind


def read_field(prompt, initial=""):
    # One line typed into a field of the character wizard. The arrow keys, Home and End, Backspace and Delete,
    # Ctrl+A and Ctrl+E, Ctrl+U, Ctrl+K and Ctrl+W work, as in a chat. Enter ends the line. A paste keeps its line
    # breaks, and Ctrl+J adds one by hand. Off a terminal, such as a piped test, this is plain input().
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return input(prompt)
    text, cur = list(initial), len(initial)
    pasting = False
    keys = KeyReader()

    def draw():
        # The line is redrawn in place. A line break in the text is shown as a return mark, one cell wide.
        shown = "".join("↵" if c == "\n" else c for c in text)
        back = len(text) - cur
        sys.stdout.write("\r" + prompt + shown + "\x1b[K" + (f"\x1b[{back}D" if back else ""))
        sys.stdout.flush()

    with keys:
        draw()
        while True:
            try:
                key = keys.read()
            except KeyboardInterrupt:
                key = "ctrl-c"
            if key is None or key == "":
                continue
            if key == "paste-start":
                pasting = True
                continue
            if key == "paste-end":
                pasting = False
                draw()
                continue
            if key == "enter" and not pasting:
                break
            if key == "ctrl-c":
                sys.stdout.write("\n")
                sys.stdout.flush()
                raise KeyboardInterrupt
            if key in ("ctrl-d", "eof"):
                if not text:
                    sys.stdout.write("\n")
                    sys.stdout.flush()
                    raise EOFError
                del text[cur:cur + 1]
            elif key in ("enter", "shift-enter"):
                text[cur:cur] = ["\n"]          # a pasted line break, or Ctrl+J: kept as a new line
                cur += 1
            elif key == "backspace":
                if cur:
                    del text[cur - 1]
                    cur -= 1
            elif key == "delete":
                del text[cur:cur + 1]
            elif key == "left":
                cur = max(0, cur - 1)
            elif key == "right":
                cur = min(len(text), cur + 1)
            elif key in ("home", "ctrl-a"):
                cur = 0
            elif key in ("end", "ctrl-e"):
                cur = len(text)
            elif key == "ctrl-u":
                del text[:cur]
                cur = 0
            elif key == "ctrl-k":
                del text[cur:]
            elif key == "ctrl-w":
                # Removes the word before the cursor, and the spaces before it.
                j = cur
                while j > 0 and text[j - 1] == " ":
                    j -= 1
                while j > 0 and text[j - 1] != " ":
                    j -= 1
                del text[j:cur]
                cur = j
            elif key == "tab":
                text[cur:cur] = list("    ")
                cur += 4
            elif len(key) == 1:
                text[cur:cur] = [key]
                cur += 1
            # Any other special key (arrows up and down, page keys, Escape) does nothing here.
            draw()
    sys.stdout.write("\n")
    sys.stdout.flush()
    return "".join(text)


def read_text_field(label):
    # A long text field, such as the card. Type or paste the text. Each typed \n becomes a new line, so a blank
    # line between paragraphs is \n on a line of its own. An empty line ends the field. A path to a text file on
    # the first line fills the field from that file instead. An empty first line leaves the field empty.
    first = read_field(f"{label} (type or paste; \\n starts a new line, an empty line ends it, or a file path)> ").strip()
    if not first:
        return ""
    if os.path.isfile(clean_path(first)):
        return text_or_file(first)
    lines = [first.replace("\\n", "\n")]
    while True:
        more = read_field("  ").rstrip()
        if not more:
            break
        lines.append(more.replace("\\n", "\n"))
    text = "\n".join(lines).strip()
    if len(text) > CARD_TEXT_MAX:
        raise ValueError(f"That text is longer than {CARD_TEXT_MAX} characters.")
    return text


def text_or_file(value):
    # A text field typed on one line, or a path to a text file whose contents fill the field.
    value = (value or "").strip()
    if not value:
        return ""
    path = clean_path(value)
    if os.path.isfile(path):
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
        if len(text) > CARD_TEXT_MAX:
            raise ValueError(f"That text is longer than {CARD_TEXT_MAX} characters.")
        return text
    return value


def palace_entry(entry):
    # An imported lorebook entry in the shape the Mind Palace saves, as the web wizard sends it.
    try:
        depth = int(entry.get("depth") or 6)
    except (TypeError, ValueError):
        depth = 6
    try:
        order = int(entry.get("order") if entry.get("order") is not None else 100)
    except (TypeError, ValueError):
        order = 100
    return {"id": entry.get("id") or "", "auto": bool(entry.get("auto")), "title": entry.get("title") or "",
            "keys": entry.get("keys") or [], "secondary": entry.get("secondary") or [],
            "logic": entry.get("logic") or "and_any", "content": entry.get("content") or "",
            "constant": bool(entry.get("constant")), "enabled": entry.get("enabled") is not False,
            "whole": entry.get("whole") is not False, "depth": depth, "order": order}


class Session:
    def __init__(self, client, show_images=True):
        self.client = client
        self.show_images = show_images   # False with --no-image: no picture when a chat opens (/portrait still works)
        self.solo, self.groups, self.personas = [], [], []
        self.colours = {}        # display name -> #rrggbb
        self.faces = {}          # display name -> {"emoticons", "default"}, for speakers with emotions on
        self.persona = None
        self.user_colour = None
        self.user_name = ""
        self.username = ""
        self.portrait_warned = False
        self.usage = None          # the last usage summary the server sent (see _usage_summary)
        self.pinned_model = ""
        self.model = ""            # the model that last answered this chat
        self.estimate = None       # the server's estimate of the next prompt (see /api/context)
        self.reply_length = None   # this account's reply length target in tokens; None = the character decides
        self.reply_bounds = (None, None)   # the admin's allowed range for that target
        self.usage_bar = self._saved_usage_bar()   # which token window the status bar shows
        self.composer = None       # the prompt at the bottom, while a chat is open
        self.box_faces = {}        # character -> the emoticon from its last decided emotion, shown in the prompt box
        self.refresh_me()

    @staticmethod
    def _saved_usage_bar():
        # The window picked with /settings-usage-bar, kept in the local settings file.
        saved = str(load_settings().get("usage_bar") or "").lower()
        return saved if saved in USAGE_BAR_KINDS else DEFAULT_USAGE_BAR

    def refresh_me(self):
        me = self.client.me()
        self.username = me["username"]
        self.persona = (me.get("persona") or {}).get("name")
        self.user_colour = (me.get("persona") or {}).get("color")
        self.user_name = self.persona or self.username
        self.usage = me.get("usage") or self.usage
        self.pinned_model = me.get("model") or ""
        self.reply_length = me.get("reply_length")
        bounds = me.get("reply_length_bounds") or [None, None]
        self.reply_bounds = (bounds[0], bounds[1]) if len(bounds) >= 2 else (None, None)
        return me

    def load_catalog(self):
        data = self.client.characters()
        self.colours = data.get("colors", {})
        # Only speakers with emotions on are listed here; the server leaves the others out.
        self.faces = data.get("expressions") or {}
        self.solo = data.get("solo", [])
        self.groups = data.get("groups", [])
        # The server sends personas as {"name", "color"} objects; the picker needs only the names.
        self.personas = [p["name"] for p in data.get("personas", [])]

    def catalog(self):
        return self.solo + [g["name"] for g in self.groups]

    def list_characters(self):
        self.load_catalog()
        print(f"{BOLD}Characters{RESET}")
        for i, name in enumerate(self.solo, 1):
            print(f"  {i:>2}. {paint(self.colours.get(name), name)}")
        if self.groups:
            print(f"{BOLD}Groups{RESET}")
        for j, g in enumerate(self.groups, len(self.solo) + 1):
            tag = " (yours)" if g.get("private") else ""
            members = ", ".join(g.get("members", []))
            print(f"  {j:>2}. {g['name']}{tag}: {members}")

    def resolve(self, raw):
        catalog = self.catalog()
        if raw.isdigit() and 1 <= int(raw) <= len(catalog):
            return catalog[int(raw) - 1]
        for name in catalog:
            if name.lower() == raw.lower():
                return name
        return None

    def colour_of(self, speaker):
        return self.colours.get(speaker)

    def emoticon_for(self, speaker, emotion=""):
        # The emoticon for one reply: the emotion the model set, else the character's default. Empty when
        # the speaker has emotions off, so nothing is drawn for it.
        info = self.faces.get(speaker)
        if not info:
            return ""
        emoticons = info.get("emoticons") or {}
        return emoticons.get(emotion or info.get("default") or "relaxed", "")

    def has_face(self, speaker):
        # True when this character has emotion pictures on, so its replies carry an emotion (from its own tag or from
        # the decision model). Its face is shown in the prompt box, never beside the name in a reply.
        return bool(self.faces.get(speaker))

    def reply_emote(self, speaker, emotion=""):
        # Replies never print an emoticon beside the name: the face goes to the prompt box (face_in_box).
        return ""

    def note_face(self, speaker, emotion):
        # An emotion, from the reply's own tag or the decision model, becomes the face in the prompt box. A reply with
        # no emotion leaves the box as it was.
        if emotion and self.has_face(speaker):
            self.box_faces[speaker] = self.emoticon_for(speaker, emotion)

    def show_face(self, speaker, emotion):
        # Puts an emotion into the prompt box's face at once, whether it came from the reply's tag or the decision model,
        # and marks the box to be drawn again.
        self.note_face(speaker, emotion)
        if self.composer is not None and speaker == self.composer.label:
            self.composer.face, self.composer.face_dim = self.face_in_box(speaker)
            self.composer.face_dirty = True

    def face_in_box(self, character):
        # The face for the prompt box: (text, placeholder). Empty when the character has no emotion pictures on.
        # Until the first emotion arrives the box shows the character's default emoticon as a placeholder.
        if not self.has_face(character):
            return "", False
        if self.box_faces.get(character):
            return self.box_faces[character], False
        return self.emoticon_for(character, ""), True

    def print_message(self, speaker, text, role, emotion=""):
        if role == "user":
            message = Message(speaker, self.user_colour)
        else:
            message = Message(speaker, self.colour_of(speaker), self.reply_emote(speaker, emotion))
            self.note_face(speaker, emotion)
        message.write_text(text)
        message.close()

    def refresh_faces(self):
        # Re-read which speakers have emotions on, so a switch changed on the web shows up when a chat opens.
        # On failure the emoticons keep the last list the client had.
        try:
            self.faces = self.client.characters().get("expressions") or {}
        except (ApiError, OSError):
            pass

    def refresh_estimate(self, character):
        # The server's picture of the next prompt: the system prompt and the messages the rolling
        # window will carry. One read-only call; on failure the status row simply leaves the figure out.
        try:
            self.estimate = self.client.context(character)
        except (ApiError, OSError):
            self.estimate = None

    def status_line(self, typed="", columns=FALLBACK_WIDTH):
        # The row under the prompt, in the manner of a coding agent's footer: the model that answers,
        # the clock, the token window the user chose for the bar (daily unless set otherwise), and the
        # estimated size of the next prompt. The richest line that fits the window is used; the clock
        # goes first, then the window name, then the remaining figure. Colours follow the web app:
        # green, amber near the limit, red past it. Returns (plain, styled): the composer needs the
        # plain text to measure the border row it sits in.
        meter = usage_meter(self.usage, self.usage_bar)
        estimate = prompt_estimate(self.estimate, typed)
        # The model name gets as much room as the window allows, so a wide terminal shows the full id;
        # it still falls back to a short clip when the window is narrow.
        model = clip(self.model or self.pinned_model or "auto", max(12, min(60, columns - 40)))
        clock = time.strftime("%H:%M")
        estimate_label = "" if estimate is None else f"~{short_number(estimate)} next"

        def build(bar_cells, show_clock, show_kind, show_left, show_bar):
            parts = [(model, f"{BOLD}{model}{RESET}")]
            if show_clock:
                parts.append((clock, f"{DIM}{clock}{RESET}"))
            if meter and show_bar and bar_cells:
                kind, used, limit, share = meter
                filled = int(round(min(max(share, 0.0), 1.0) * bar_cells))
                if share > 0 and filled == 0:
                    filled = 1
                colour = GREEN if share < 0.7 else YELLOW if share < 0.9 else RED
                bar = "█" * filled + "░" * (bar_cells - filled)
                parts.append((bar, f"{colour}{'█' * filled}{DIM}{'░' * (bar_cells - filled)}{RESET}"))
                if show_left:
                    left = max(0, limit - used)
                    label = f"{short_number(left)} left" + (f" {kind}" if show_kind else "")
                    parts.append((label, f"{DIM}{label}{RESET}"))
            if estimate_label:
                parts.append((estimate_label, f"{DIM}{estimate_label}{RESET}"))
            plain = " · ".join(text for text, _ in parts)
            return plain, f"{DIM} · {RESET}".join(styled for _, styled in parts)

        cells = 10 if columns >= 76 else 6
        tries = [(cells, True, True, True, True), (cells, True, False, True, True),
                 (cells, False, False, True, True), (6, False, False, False, True)]
        if not meter:
            tries = [(0, True, False, False, False), (0, False, False, False, False)]
        for cells_n, show_clock, show_kind, show_left, show_bar in tries:
            plain, styled = build(cells_n, show_clock, show_kind, show_left, show_bar)
            if cell_width(plain) <= columns:
                return plain, styled
        fallback = estimate_label or model
        return fallback, f"{DIM}{fallback}{RESET}"

    def open_chat(self, character):
        # What the window holds when a chat opens: the character's picture, then the tail of the chat.
        self.model = ""            # the last answer came from another chat, so wait for this one's reply
        if self.show_images:
            self.show_portrait(character, from_open=True)
        group = next((g for g in self.groups if g["name"] == character), None)
        if group:
            heading = f"{BOLD}{character}{RESET} {DIM}· {', '.join(group.get('members', []))}"
        else:
            heading = f"{BOLD}{paint(self.colour_of(character), character)}{RESET}"
        print(f"{heading} {DIM}· you are {self.user_name} · /help for commands{RESET}")
        self.refresh_estimate(character)
        self.refresh_faces()
        try:
            msgs = self.client.history(character)
        except (ApiError, OSError) as err:
            # A slow or failed history read should not close the chat; /history tries again.
            print(f"{YELLOW}! Could not load the chat history: {err}{RESET}")
            print(f"{DIM}You can still type; /history reads it again.{RESET}\n")
            return
        if not msgs:
            print(f"{DIM}(start of the chat){RESET}\n")
        else:
            # Group chats show more context because several characters speak in turn.
            shown = 4 if group else 2
            print(f"{DIM}last {min(shown, len(msgs))} of {len(msgs)} messages{RESET}")
            for m in msgs[-shown:]:
                self.print_message(m["speaker"], m["text"], m["role"], m.get("emotion", ""))

    def start_edit(self, character):
        # Puts the last message in the prompt for editing. Returns (prompt text, (index, speaker, role)), or ("", None).
        try:
            msgs = self.client.history(character)
        except (ApiError, OSError) as err:
            print(f"{RED}! {err}{RESET}")
            return "", None
        if not msgs:
            print(f"{DIM}There is no message to edit yet.{RESET}")
            return "", None
        index = len(msgs) - 1
        last = msgs[index]
        print(f"{DIM}Editing the last message. Change it in the prompt and press Enter. Leave it empty to cancel.{RESET}")
        return last.get("text", ""), (index, last.get("speaker", ""), last.get("role", "user"))

    def finish_edit(self, character, index, speaker, role, text):
        # Saves the edited wording on the server, then shows the message again in its place in the transcript.
        text = (text or "").strip()
        if not text:
            print(f"{DIM}Edit cancelled.{RESET}")
            return
        try:
            data = self.client.edit_message(character, index, text)
        except (ApiError, OSError) as err:
            print(f"{RED}! Could not edit the message: {err}{RESET}")
            return
        msgs = data.get("messages") or []
        if index < len(msgs):
            speaker, role, text = msgs[index].get("speaker", speaker), msgs[index].get("role", role), msgs[index].get("text", text)
        print(f"{DIM}Message edited.{RESET}")
        self.print_message(speaker, text, role)

    def show_history(self, character, arg=""):
        msgs = self.client.history(character)
        arg = (arg or "").strip()
        if arg.lower() == "full":
            selected = msgs
        elif arg.isdigit() and int(arg) > 0:
            selected = msgs[-int(arg):]
        else:
            # Default: the last 30 exchanges (user turns), so a long chat does not flood the screen.
            user_indices = [i for i, m in enumerate(msgs) if m.get("role") == "user"]
            if len(user_indices) <= 30:
                selected = msgs
            else:
                selected = msgs[user_indices[-30]:]
        print(f"{BOLD}Chat history ({len(selected)} of {len(msgs)} messages){RESET}")
        for m in selected:
            self.print_message(m["speaker"], m["text"], m["role"], m.get("emotion", ""))
        if len(selected) < len(msgs):
            print(f"{DIM}Showing the last {len(selected)} messages. /history full or /history <n> shows more.{RESET}")
        print(f"{DIM}--- end of chat ---{RESET}")

    def show_memory(self, character):
        data = self.client.memory(character)
        print(f"{BOLD}Memory bank{RESET} {DIM}(limit {data.get('limit')} characters){RESET}")
        print(data.get("memory") or f"{DIM}(empty){RESET}")
        print(f"\n{BOLD}Pinned facts{RESET}")
        print(data.get("pinned") or f"{DIM}(none){RESET}")

    def choose_character(self, current):
        # The in-chat switcher: the numbered list, then one answer. Returns the new name, or None to stay.
        self.list_characters()
        raw = input("Switch to (number or name, blank to stay): ").strip()
        if not raw:
            return None
        name = self.resolve(raw)
        if name is None:
            print("No such character. /characters lists them.")
            return None
        if name == current:
            print(f"Already chatting with {name}.")
            return None
        return name

    def show_relationship(self, character):
        # Level, scores and the categories for this account's relationship with one character.
        try:
            data = self.client.attitude(character)
        except (ApiError, OSError) as err:
            print(f"{RED}! {err}{RESET}")
            return
        if not data.get("enabled"):
            print(f"{DIM}Relationship tracking is off on this server.{RESET}")
            return
        rel = data.get("relationship") or {}
        rows = [
            ["Level", str(data.get("level", ""))],
            ["Affection", f"{data.get('affection')} of 100 ({rel.get('affection', '')})"],
            ["Trust", f"{data.get('trust')} of 100 ({rel.get('trust', '')})"],
            ["Type", str(rel.get("type", ""))],
        ]
        print(f"{BOLD}Relationship with {character}{RESET}")
        draw_table(["Measure", "Value"], rows)
        if data.get("tone"):
            print(f"{DIM}{data['tone']}{RESET}")

    def show_usage(self):
        # Requests and every token window, read fresh from the server so the figures are current.
        try:
            me = self.refresh_me()
        except (ApiError, OSError) as err:
            print(f"{RED}! {err}{RESET}")
            return
        usage = me.get("usage") or {}
        budgets = usage.get("token_budgets") or {}
        meter = usage_meter(usage, self.usage_bar)
        # The bar follows the chosen window; mark the window it actually falls back to, if it had no limit.
        bar_kind = meter[0] if meter else self.usage_bar
        print(f"{BOLD}Usage{RESET} {DIM}(tier {budgets.get('tier') or 'unknown'}, bar shows {bar_kind}){RESET}")
        cap = usage.get("request_cap")
        requests_today = usage.get("requests_today", 0)
        tokens = usage.get("tokens_today", 0)
        display_limit = usage.get("token_display_limit")
        lo, hi = self.reply_bounds
        length = f"{self.reply_length} tokens" if self.reply_length else "automatic"
        span = f" (allowed {lo} to {hi})" if lo and hi else ""
        draw_table(["Measure", "Value"], [
            ["Requests today", f"{requests_today}" + (f" of {cap}" if cap else "")],
            ["Tokens today", short_number(tokens) + (f" of {short_number(display_limit)}" if display_limit else "")],
            ["Reply length", length + span],
        ], align=["l", "r"])
        windows = []
        for kind in USAGE_BAR_KINDS:
            window = budgets.get(kind)
            if not isinstance(window, dict) or not window.get("limit"):
                continue
            used, limit = int(window.get("used", 0)), int(window["limit"])
            share = min(max(used / limit, 0.0), 1.0)
            cells = 12
            filled = int(round(share * cells))
            if share > 0 and filled == 0:
                filled = 1
            colour = GREEN if share < 0.7 else YELLOW if share < 0.9 else RED
            bar = f"{colour}{'█' * filled}{DIM}{'░' * (cells - filled)}{RESET} {round(share * 100)}%"
            name = kind.title() + (" (bar)" if kind == bar_kind else "")
            windows.append([name, bar, short_number(used), short_number(limit), window.get("reset") or ""])
        if windows:
            draw_table(["Window", "Used", "Limit", "Share", "Resets"], [
                [w[0], w[2], w[3], w[1], w[4]] for w in windows], align=["l", "r", "r", "l", "l"])

    def set_message_length(self, arg):
        # The reply length target is an account setting, so it holds for every chat.
        try:
            me = self.refresh_me()
        except (ApiError, OSError) as err:
            print(f"{RED}! {err}{RESET}")
            return
        lo, hi = self.reply_bounds
        if not arg:
            shown = f"{self.reply_length} tokens" if self.reply_length else "automatic (the character decides)"
            print(f"Reply length target: {shown}.")
            if lo and hi:
                print(f"{DIM}Set it with /message-length <tokens>, from {lo} to {hi}. /message-length auto clears it.{RESET}")
            return
        if arg.lower() in ("auto", "off", "default", "none", "0"):
            value = ""
        else:
            try:
                value = int(arg)
            except ValueError:
                print("Give a whole number of tokens, or auto.")
                return
        try:
            res = self.client.set_settings({"reply_length": value})
        except (ApiError, OSError) as err:
            print(f"{RED}! {err}{RESET}")
            return
        self.reply_length = res.get("reply_length")
        if self.reply_length:
            if me.get("thinking"):
                print(f"Reply length target set to {self.reply_length} tokens, not counting reasoning.")
            else:
                print(f"Reply length target set to {self.reply_length} tokens.")
        else:
            print("Reply length target cleared; each reply follows the character's own length.")

    def set_model(self, arg):
        # Pin or clear the account's model. With no argument, show a numbered list of every model
        # the server offers (Gemini fallback plus the provider models) and let one be picked.
        try:
            me = self.refresh_me()
        except (ApiError, OSError) as err:
            print(f"{RED}! {err}{RESET}")
            return
        models = (me.get("models") or {}).get("extra") or []
        current = self.pinned_model or ""
        if not arg:
            print(f"{BOLD}Models{RESET} (you are {self.user_name})")
            mark = "  <- current" if not current else ""
            print(f"   0. automatic (Gemini fallback chain){mark}")
            for i, name in enumerate(models, 1):
                mark = "  <- current" if name == current else ""
                print(f"  {i:>2}. {name}{mark}")
            raw = input("Model (number or name, blank to keep): ").strip()
            if not raw:
                return
            if raw == "0" or raw.lower() in ("auto", "none", "default", "off"):
                choice = ""
            elif raw.isdigit() and 1 <= int(raw) <= len(models):
                choice = models[int(raw) - 1]
            else:
                matches = [m for m in models if m.lower() == raw.lower()]
                if not matches and raw.lower() not in ("auto", "none", "default", "off"):
                    print("No such model.")
                    return
                choice = matches[0] if matches else ""
        else:
            if arg.lower() in ("auto", "none", "default", "off", "0"):
                choice = ""
            elif arg in models:
                choice = arg
            else:
                matches = [m for m in models if m.lower() == arg.lower()]
                if not matches:
                    print("No such model. Run /model with no argument to see the list.")
                    return
                choice = matches[0]
        try:
            res = self.client.set_settings({"model": choice})
        except (ApiError, OSError) as err:
            print(f"{RED}! {err}{RESET}")
            return
        self.pinned_model = res.get("model") or ""
        if self.pinned_model:
            print(f"Model pinned to {self.pinned_model}.")
        else:
            print("Model set to automatic (Gemini fallback chain).")

    def set_usage_bar(self, arg):
        # Which of the three token windows the prompt's bar follows. A terminal-only preference, kept
        # in ~/.miso_remote/settings.json, so it applies to every account on this machine.
        if not arg:
            print(f"The prompt's usage bar shows the {BOLD}{self.usage_bar}{RESET} window.")
            print(f"{DIM}Choose with /settings-usage-bar daily, weekly or monthly.{RESET}")
            return
        choice = arg.strip().lower()
        if choice not in USAGE_BAR_KINDS:
            print(f"Pick one of: {', '.join(USAGE_BAR_KINDS)}.")
            return
        self.usage_bar = choice
        try:
            save_setting("usage_bar", choice)
        except OSError as err:
            print(f"{DIM}(could not save the setting: {err}){RESET}")
        print(f"The prompt's usage bar now shows the {choice} window.")

    def autofill(self, character):
        # Asks the server to draft the user's next message. The draft is returned to be put in the
        # prompt for editing; it is not saved to the chat and not sent.
        spinner = None
        if self.composer is not None and self.composer.interactive:
            spinner = Spinner(f"drafting a message for {character}")
            spinner.start()
        try:
            res = self.client.autofill(character)
        except ApiError as err:
            print(f"{RED}! {err}{RESET}")
            return ""
        except OSError as err:
            print(f"{RED}! The connection dropped ({err}).{RESET}")
            return ""
        finally:
            if spinner is not None:
                spinner.halt()
        draft = str(res.get("text") or "").strip()
        if not draft:
            print("The server sent no draft. Try again.")
            return ""
        if self.composer is not None and self.composer.interactive:
            print(f"{DIM}drafted a message; edit it in the prompt, or Ctrl+U to clear it{RESET}")
        return draft

    def add_palace_entry(self, character, arg=""):
        # One Mind Palace entry: title, trigger keys and text. Reads the current list first, because the
        # server saves the whole list, and keeps the palace's own settings as they were.
        try:
            data = self.client.palace(character)
        except (ApiError, OSError) as err:
            print(f"{RED}! {err}{RESET}")
            return
        entries = data.get("entries") or []
        print(f"{BOLD}Mind Palace{RESET} {DIM}({len(entries)} entries for {character}, budget "
              f"{short_number(data.get('budget'))} characters){RESET}")
        for i, entry in enumerate(entries, 1):
            keys = ", ".join(entry.get("keys") or [])
            if not keys:
                keys = "always on" if entry.get("constant") else "no keys"
            print(f"  {i:>2}. {entry.get('title') or '(untitled)'} {DIM}[{keys}]{RESET}")
        # One-line form: /memory-palace Title | key, key | the text. Otherwise each part is asked for.
        parts = [p.strip() for p in arg.split("|", 2)] if "|" in arg else []
        if parts and len(parts) != 3:
            print("Use /memory-palace Title | key, key | text, or /memory-palace on its own to be asked for each part.")
            return
        if parts:
            title, keys_text, content = parts
        else:
            title = (arg or input("Title (blank to cancel): ")).strip()
            if not title:
                return
            keys_text = input("Trigger keys (comma separated, blank for always on): ").strip()
            content = input("Entry text: ").strip()
        if not title:
            print("An entry needs a title. Nothing was saved.")
            return
        if not content:
            print("An entry needs text. Nothing was saved.")
            return
        keys = [k.strip() for k in keys_text.split(",") if k.strip()]
        entry = {"title": title, "keys": keys, "content": content, "constant": not keys}
        try:
            res = self.client.set_palace(character, entries + [entry], data.get("recursive"), data.get("budget"))
        except (ApiError, OSError) as err:
            print(f"{RED}! {err}{RESET}")
            return
        print(f"Saved '{title}' to {character}'s Mind Palace ({len(res.get('entries') or [])} entries).")

    # ---- /edit: a character's card, pictures, music, voice and settings, as the web editor has them

    def edit_character(self, arg=""):
        # Each change saves one part. The server writes the card's text from every save, so each save sends the
        # rest of the card back as it was read.
        self.load_catalog()
        raw = (arg or "").strip()
        if not raw:
            print(f"{BOLD}Characters{RESET}")
            for i, n in enumerate(self.solo, 1):
                print(f"  {i:>2}. {n}")
            raw = input("Character (number or name, blank to cancel): ").strip()
            if not raw:
                return
        name = self._solo_named(raw)
        if name is None:
            print("No such character. /characters lists them.")
            return
        while True:
            try:
                info = self.client.admin_character(name)
            except (ApiError, OSError) as err:
                print(f"{RED}! {err}{RESET}")
                return
            self._show_edit_menu(name, info)
            pick = input(f"edit {name}> ").strip().lower()
            if not pick or pick in ("q", "done", "back"):
                return
            try:
                name = self._edit_part(name, info, pick)
            except (ApiError, OSError, ValueError) as err:
                print(f"{RED}! {err}{RESET}")

    def _solo_named(self, raw):
        if raw.isdigit() and 1 <= int(raw) <= len(self.solo):
            return self.solo[int(raw) - 1]
        return next((n for n in self.solo if n.lower() == raw.lower()), None)

    def _show_edit_menu(self, name, info):
        profile = info.get("profile") or {}
        rel = info.get("relationship") or {}

        def size(text):
            return f"{len(text)} characters" if text else "(empty)"
        rows = [("1", "Name", name),
                ("2", "Card", size(info.get("card"))),
                ("3", "Context", size(info.get("context"))),
                ("4", "Author's note", size(info.get("author_note"))),
                ("5", "Colour", info.get("colour") or "(none)"),
                ("6", "Headline", profile.get("headline") or "(none)"),
                ("7", "Summary", size(profile.get("info"))),
                ("8", "Tags", ", ".join(profile.get("tags") or []) or "(none)"),
                ("9", "Example messages", str(len(info.get("examples") or []))),
                ("10", "Relationship", f"trust {rel.get('trust', '?')}, affection {rel.get('affection', '?')}"),
                ("11", "Sandbox", "on" if info.get("sandbox") else "off"),
                ("12", "Agentic and emotion switches", "open to change"),
                ("13", "Emotion pictures", "open to change"),
                ("14", "Picture", "set" if info.get("has_icon") else "(none)"),
                ("15", "Backgrounds", str(len(info.get("backgrounds") or []))),
                ("16", "Music", str(len(info.get("music") or []))),
                ("17", "Voice", "open to change"),
                ("18", "Starting Mind Palace", "open to change"),
                ("19", "Export a zip", "save the character to this folder")]
        print(f"{BOLD}Edit {name}{RESET}")
        for num, label, value in rows:
            print(f"  {num:>2}  {label:<28} {value}")
        print(f"{DIM}Enter a number, or done to leave. Changes are saved as you make them.{RESET}")

    @staticmethod
    def _card_body(info, **changes):
        # The card as the server needs it for a save: the text fields as read, with the changes applied.
        body = {"card": info.get("card") or "", "context": info.get("context") or "",
                "colour": info.get("colour") or "", "author_note": info.get("author_note") or ""}
        body.update(changes)
        return body

    @staticmethod
    def _profile_body(info, **changes):
        profile = dict(info.get("profile") or {})
        profile.update(changes)
        return {"headline": profile.get("headline") or "", "info": profile.get("info") or "",
                "tags": list(profile.get("tags") or [])}

    def _edit_part(self, name, info, pick):
        # Returns the character's name, which changes when it is renamed.
        if pick == "1":
            new = input("New name (blank to keep)> ").strip()
            if not new or new == name:
                return name
            self.client.save_character(name, self._card_body(info, new_name=new))
            self.load_catalog()
            print(f"{GREEN}Renamed to {new}.{RESET}")
            return new
        if pick == "2":
            self._set_text(name, info, "card", "Card")
        elif pick == "3":
            self._set_text(name, info, "context", "Context", allow_clear=True)
        elif pick == "4":
            self._set_text(name, info, "author_note", "Author's note", allow_clear=True)
        elif pick == "5":
            colour = input("Colour as #rrggbb (blank to keep)> ").strip()
            if colour:
                self.client.save_character(name, self._card_body(info, colour=colour))
                print(f"{GREEN}Colour saved.{RESET}")
        elif pick == "6":
            self._set_profile(name, info, "headline", "Headline")
        elif pick == "7":
            self._set_profile(name, info, "info", "Summary")
        elif pick == "8":
            self._set_profile(name, info, "tags", "Tags, comma separated")
        elif pick == "9":
            self._edit_examples(name, info)
        elif pick == "10":
            self._edit_relationship(name, info)
        elif pick == "11":
            raw = input("Sandbox: on or off (blank to keep)> ").strip().lower()
            if raw in ("on", "off"):
                self.client.save_character(name, self._card_body(info, sandbox=(raw == "on")))
                print(f"{GREEN}Sandbox {raw}. Only admins can change it; the server ignores the change otherwise.{RESET}")
        elif pick == "12":
            self._edit_switches(name)
        elif pick == "13":
            self._edit_emotions(name)
        elif pick == "14":
            self._edit_picture(name)
        elif pick == "15":
            self._edit_backgrounds(name, info)
        elif pick == "16":
            self._edit_music(name, info)
        elif pick == "17":
            self._edit_voice(name)
        elif pick == "18":
            self.palace_editor(f"starting palace for {name}",
                               lambda: self._palace_parts(self.client.starting_palace(name)),
                               lambda entries, rec, bud: self.client.set_starting_palace(name, entries, rec, bud))
        elif pick == "19":
            self._export_character(name)
        else:
            print("Enter a number from the list, or done.")
        return name

    def _set_text(self, name, info, key, label, allow_clear=False):
        hint = ", 'clear' to remove" if allow_clear else ""
        raw = input(f"{label} (text or a file path, blank to keep{hint})> ").strip()
        if not raw:
            print(f"{DIM}Nothing changed.{RESET}")
            return
        value = "" if (allow_clear and raw.lower() == "clear") else text_or_file(raw)
        self.client.save_character(name, self._card_body(info, **{key: value}))
        print(f"{GREEN}{label} saved.{RESET}")

    def _set_profile(self, name, info, key, label):
        raw = input(f"{label} (blank to keep, 'clear' to remove)> ").strip()
        if not raw:
            print(f"{DIM}Nothing changed.{RESET}")
            return
        clear = raw.lower() == "clear"
        if key == "tags":
            value = [] if clear else [t.strip() for t in raw.split(",") if t.strip()]
        elif key == "info":
            value = "" if clear else text_or_file(raw)
        else:
            value = "" if clear else raw
        self.client.save_character(name, self._card_body(info, profile=self._profile_body(info, **{key: value})))
        print(f"{GREEN}{label} saved.{RESET}")

    def _edit_examples(self, name, info):
        examples = list(info.get("examples") or [])
        while True:
            print(f"{BOLD}Example messages{RESET} {DIM}({len(examples)}){RESET}")
            for i, pair in enumerate(examples, 1):
                print(f"  {i:>2}. {clip(pair.get('user') or '', 40)}  /  {clip(pair.get('character') or '', 40)}")
            raw = input("examples> add | remove N | clear | done> ").strip()
            word, _, arg = raw.partition(" ")
            word, arg = word.lower(), arg.strip()
            if not raw or word == "done":
                return
            if word == "add":
                user_line = input("User line> ").strip()
                char_line = input("Character line> ").strip()
                if not user_line or not char_line:
                    print("An example needs both lines. Nothing was saved.")
                    continue
                examples.append({"user": user_line, "character": char_line})
            elif word == "remove" and arg.isdigit() and 1 <= int(arg) <= len(examples):
                del examples[int(arg) - 1]
            elif word == "clear":
                examples = []
            else:
                print("Use add, remove N, clear or done.")
                continue
            self.client.save_character(name, self._card_body(info, examples=examples))

    def _edit_relationship(self, name, info):
        rel = info.get("relationship") or {}
        values = {"trust": rel.get("trust"), "affection": rel.get("affection")}
        for key in ("trust", "affection"):
            raw = input(f"{key.capitalize()}, 1.00 to 6.00 (now {values[key] if values[key] is not None else '?'}, "
                        "blank to keep)> ").strip()
            if raw:
                try:
                    values[key] = float(raw)
                except ValueError:
                    raise ValueError(f"{key.capitalize()} must be a number from 1.00 to 6.00.") from None
        values = {k: v for k, v in values.items() if v is not None}
        self.client.set_relationship(name, values)
        print(f"{GREEN}Relationship saved.{RESET}")

    def _edit_switches(self, name):
        view = self.client.agentic(name)
        agentic, emotions = bool(view.get("agentic")), bool(view.get("emotions"))
        print(f"Agentic mode is {'on' if agentic else 'off'}; emotion pictures are {'on' if emotions else 'off'}.")
        raw = input("a to toggle agentic, e to toggle emotions, blank to keep> ").strip().lower()
        if raw == "a":
            agentic = not agentic
        elif raw == "e":
            emotions = not emotions
        else:
            if raw:
                print("Enter a or e.")
            return
        view = self.client.set_agentic(name, agentic, emotions)
        print(f"{GREEN}Agentic {'on' if view.get('agentic') else 'off'}, emotions "
              f"{'on' if view.get('emotions') else 'off'}.{RESET}")

    def _edit_emotions(self, name):
        view = self.client.agentic(name)
        labels = view.get("labels") or {}
        have = set(view.get("images") or [])
        emotions = view.get("emotions_list") or []
        for i, emotion in enumerate(emotions, 1):
            state = "picture" if emotion in have else "emoticon only"
            print(f"  {i:>2}. {labels.get(emotion, emotion)} {DIM}({state}){RESET}")
        raw = input("N PATH to set a picture, remove N, or blank to finish> ").strip()
        if not raw:
            return
        word, _, arg = raw.partition(" ")
        word, arg = word.lower(), arg.strip()
        if word == "remove" and arg.isdigit() and 1 <= int(arg) <= len(emotions):
            emotion = emotions[int(arg) - 1]
            self.client.expression_remove(name, emotion)
            print(f"{GREEN}Picture removed for {labels.get(emotion, emotion)}.{RESET}")
            return
        if not (word.isdigit() and 1 <= int(word) <= len(emotions) and arg):
            print("Give a number from the list, then a picture path.")
            return
        emotion = emotions[int(word) - 1]
        data, _filename, kind = read_upload(clean_path(arg), UPLOAD_LIMIT["image"])
        if not kind.startswith("image/"):
            raise ValueError("A picture must be an image.")
        self.client.expression_put(name, emotion, data, kind)
        print(f"{GREEN}Picture saved for {labels.get(emotion, emotion)}.{RESET}")

    def _edit_picture(self, name):
        raw = input("Picture file path (blank to keep)> ").strip()
        if not raw:
            return
        data, _filename, kind = read_upload(clean_path(raw), UPLOAD_LIMIT["image"])
        if not kind.startswith("image/"):
            raise ValueError("A picture must be an image.")
        self.client.icon_put(name, data, kind)
        print(f"{GREEN}Picture saved.{RESET}")

    def _edit_backgrounds(self, name, info):
        while True:
            ids = list(info.get("backgrounds") or [])
            print(f"{BOLD}Backgrounds{RESET} {DIM}({len(ids)}){RESET}")
            for i, bid in enumerate(ids, 1):
                print(f"  {i:>2}. {bid}")
            raw = input("backgrounds> add PATH | remove N | clear | done> ").strip()
            word, _, arg = raw.partition(" ")
            word, arg = word.lower(), arg.strip()
            if not raw or word == "done":
                return
            if word == "add":
                data, _filename, kind = read_upload(clean_path(arg), UPLOAD_LIMIT["background"])
                res = self.client.background_add(name, data, kind)
                info["backgrounds"] = res.get("backgrounds") or ids
            elif word == "remove" and arg.isdigit() and 1 <= int(arg) <= len(ids):
                res = self.client.background_remove(name, ids[int(arg) - 1])
                info["backgrounds"] = res.get("backgrounds") or []
            elif word == "clear":
                for bid in ids:
                    self.client.background_remove(name, bid)
                info["backgrounds"] = []
            else:
                print("Use add PATH, remove N, clear or done.")

    def _edit_music(self, name, info):
        while True:
            tracks = list(info.get("music") or [])
            print(f"{BOLD}Music{RESET} {DIM}({len(tracks)} tracks){RESET}")
            for i, track in enumerate(tracks, 1):
                print(f"  {i:>2}. {track.get('title') or '(untitled)'}  {DIM}{track_length(track.get('duration'))}{RESET}")
            raw = input("music> add PATH | remove N | up N | down N | done> ").strip()
            word, _, arg = raw.partition(" ")
            word, arg = word.lower(), arg.strip()
            if not raw or word == "done":
                return
            if word == "add":
                data, filename, kind = read_upload(clean_path(arg), UPLOAD_LIMIT["music"])
                title = input(f"Title (blank for {filename})> ").strip() or filename
                res = self.client.music_add(name, data, kind, title)
                info["music"] = res.get("music") or tracks
            elif word in ("remove", "up", "down") and arg.isdigit() and 1 <= int(arg) <= len(tracks):
                i = int(arg) - 1
                if word == "remove":
                    res = self.client.music_remove(name, tracks[i]["id"])
                else:
                    j = i - 1 if word == "up" else i + 1
                    if not 0 <= j < len(tracks):
                        print("That track cannot move that way.")
                        continue
                    tracks[i], tracks[j] = tracks[j], tracks[i]
                    res = self.client.music_order(name, [t["id"] for t in tracks])
                info["music"] = res.get("music") or []
            else:
                print("Use add PATH, remove N, up N, down N or done.")

    def _edit_voice(self, name):
        data = self.client.voice(name)
        print(f"Voice {data.get('voice') or '(default)'}, language {data.get('lang') or '(default)'}, "
              f"reference clip {'yes' if data.get('sample') else 'no'}.")
        print(f"{DIM}voice female|male    language CODE    sample PATH    sample remove    done{RESET}")
        raw = input("voice> ").strip()
        word, _, arg = raw.partition(" ")
        word, arg = word.lower(), arg.strip()
        if not raw or word == "done":
            return
        voice_now, lang_now = data.get("voice") or "", data.get("lang") or ""
        if word == "voice":
            if arg.lower() not in VOICE_CHOICES:
                print("Choose female or male.")
                return
            self.client.set_voice(name, {"voice": arg.lower(), "lang": lang_now})
        elif word == "language":
            if arg not in VOICE_LANG_CODES:
                print("That language code is not one the server accepts. Codes: " + ", ".join(VOICE_LANG_CODES))
                return
            self.client.set_voice(name, {"voice": voice_now, "lang": arg})
        elif word == "sample" and arg.lower() == "remove":
            self.client.voice_sample_remove(name)
        elif word == "sample":
            data_bytes, _filename, kind = read_upload(clean_path(arg), UPLOAD_LIMIT["voice"])
            self.client.voice_sample_put(name, data_bytes, kind)
        else:
            print("Use voice, language, sample or done.")
            return
        print(f"{GREEN}Voice saved.{RESET}")

    def _export_character(self, name):
        history = input("Include this account's chat history and memories for it? (y/N)> ").strip().lower() in ("y", "yes")
        body = self.client.export_character(name, history)
        stem = re.sub(r'[\\/:*?"<>|]+', "_", name) + "-export"
        folder = os.getcwd()
        n = 1
        while True:
            path = os.path.join(folder, stem + (".zip" if n == 1 else f"-{n}.zip"))
            try:
                with open(path, "xb") as f:      # "xb" never overwrites a file that already exists
                    f.write(body)
                break
            except FileExistsError:
                n += 1
        print(f"{GREEN}Saved {path}.{RESET}")

    # ---- /mind-palace: this account's Mind Palace for a character or group, the one chats use

    @staticmethod
    def _palace_parts(data):
        return data.get("entries") or [], data.get("recursive"), data.get("budget")

    def mind_palace(self, character, first=""):
        # first is a command given on the same line, such as "add Title"; the editor runs it and then stays open.
        self.palace_editor(f"your palace for {character}",
                           lambda: self._palace_parts(self.client.palace(character)),
                           lambda entries, rec, bud: self.client.set_palace(character, entries, rec, bud),
                           first)

    def _palace_target(self, arg):
        # Returns (character or group, a command for the palace editor). The name is the longest leading part of
        # the argument that matches one, so a name with spaces works; the rest of the words are the command.
        self.load_catalog()
        raw = (arg or "").strip()
        if not raw:
            print(f"{BOLD}Characters and groups{RESET}")
            for i, n in enumerate(self.catalog(), 1):
                print(f"  {i:>2}. {n}")
            raw = input("Character or group (number or name, blank to cancel)> ").strip()
            if not raw:
                return None, ""
            found = self.resolve(raw)
            if found is None:
                print("No such character or group. /characters lists them.")
            return found, ""
        words = raw.split()
        for cut in range(len(words), 0, -1):
            found = self.resolve(" ".join(words[:cut]))
            if found is not None:
                return found, " ".join(words[cut:])
        print("No such character or group. /characters lists them.")
        return None, ""

    def palace_editor(self, label, load, save, first=""):
        # Lists a Mind Palace and changes it one command at a time. Each change saves the whole list, which is how
        # the server takes it.
        while True:
            try:
                entries, recursive, budget = load()
            except (ApiError, OSError) as err:
                print(f"{RED}! {err}{RESET}")
                return
            print(f"{BOLD}Mind Palace{RESET} {DIM}({label}, {len(entries)} entries, budget "
                  f"{short_number(budget)} characters){RESET}")
            if not entries:
                print(f"{DIM}  No entries yet.{RESET}")
            for i, entry in enumerate(entries, 1):
                keys = ", ".join(entry.get("keys") or []) or ("always on" if entry.get("constant") else "no keys")
                off = " (off)" if entry.get("enabled") is False else ""
                auto = " (automatic)" if entry.get("auto") else ""
                print(f"  {i:>2}. {entry.get('title') or '(untitled)'} {DIM}[{keys}]{off}{auto}{RESET}")
            if first:
                raw, first = first.strip(), ""     # a command given on the command line runs once, then the list shows
            else:
                raw = input("palace> add [title] | remove N | off N | on N | done> ").strip()
            word, _, arg = raw.partition(" ")
            word, arg = word.lower(), arg.strip()
            if not raw or word in ("done", "q", "back"):
                return
            try:
                if word == "add":
                    entry = self._palace_new_entry(arg)
                    if entry is None:
                        continue
                    entries = entries + [entry]
                elif word in ("remove", "off", "on") and arg.isdigit() and 1 <= int(arg) <= len(entries):
                    index = int(arg) - 1
                    if word == "remove":
                        entries = entries[:index] + entries[index + 1:]
                    else:
                        entries = [dict(e, enabled=(word == "on")) if i == index else e
                                   for i, e in enumerate(entries)]
                else:
                    print("Use add, remove N, off N, on N or done.")
                    continue
                save(entries, recursive, budget)
            except (ApiError, OSError, ValueError) as err:
                print(f"{RED}! {err}{RESET}")

    def _palace_new_entry(self, title=""):
        # Asks for one entry. Returns None when the title or the text is left blank.
        title = (title or input("Title (blank to cancel)> ")).strip()
        if not title:
            return None
        keys = [k.strip() for k in input("Trigger keys (comma separated, blank for always on)> ").split(",") if k.strip()]
        content = input("Entry text> ").strip()
        if not content:
            print("An entry needs text. Nothing was saved.")
            return None
        return {"title": title, "keys": keys, "content": content, "constant": not keys, "enabled": True}

    # ---- /mood, /tensions and /stats: what the chat's character is carrying. Read only.

    def show_mood(self, character):
        try:
            data = self.client.mood(character)
        except (ApiError, OSError) as err:
            print(f"{RED}! {err}{RESET}")
            return
        if not data.get("enabled"):
            print(f"{DIM}Mood tracking is off on this server.{RESET}")
            return
        rows = [["Emotion", str(data.get("emotion", ""))],
                ["Energy", f"{data.get('energy')} of 100 ({data.get('energy_band', '')})"],
                ["Affinity", f"{data.get('affinity')} of 100 ({data.get('affinity_band', '')})"]]
        print(f"{BOLD}Mood of {character}{RESET}")
        draw_table(["Measure", "Value"], rows)
        if data.get("tone"):
            print(f"{DIM}{data['tone']}{RESET}")

    def show_tensions(self, character):
        try:
            data = self.client.tensions(character)
        except (ApiError, OSError) as err:
            print(f"{RED}! {err}{RESET}")
            return
        items = data.get("items") or []
        open_items = [i for i in items if i.get("status") == "open"]
        resolved = [i for i in items if i.get("status") == "resolved"]
        print(f"{BOLD}Tensions with {character}{RESET} {DIM}(mode {data.get('mode', 'off')}, "
              f"{len(open_items)} open){RESET}")
        if not open_items:
            print(f"{DIM}None open.{RESET}")
        else:
            draw_table(["ID", "Kind", "Open thread", "Who"],
                       [[i.get("id", ""), i.get("kind", ""), clip(i.get("text", ""), 90), i.get("who", "")]
                        for i in open_items])
        if resolved:
            print(f"{DIM}Resolved, most recent last:{RESET}")
            draw_table(["ID", "Kind", "Thread", "Resolved as"],
                       [[i.get("id", ""), i.get("kind", ""), clip(i.get("text", ""), 60), clip(i.get("how", ""), 60)]
                        for i in resolved[-5:]])

    def show_memory_stats(self, character):
        try:
            data = self.client.memory(character)
        except (ApiError, OSError) as err:
            print(f"{RED}! {err}{RESET}")
            return
        limit = int(data.get("limit") or 0)
        print(f"{BOLD}Memory{RESET}")
        rows = []
        for label, key in (("memory.md", "memory"), ("pinned.md", "pinned")):
            text = data.get(key) or ""
            size = f"{len(text)} of {limit}" if limit else f"{len(text)}"
            rows.append([label, size, str(tokens_for(len(text)))])
        draw_table(["File", "Characters", "About tokens"], rows, align=["l", "r", "r"])

    def show_palace_stats(self, character):
        try:
            data = self.client.palace_audit(character)
        except (ApiError, OSError) as err:
            print(f"{RED}! {err}{RESET}")
            return
        entries = data.get("entries") or []
        print(f"{BOLD}Mind Palace{RESET}")
        if not entries:
            print(f"{DIM}  No entries.{RESET}")
            return
        on = [e for e in entries if e.get("enabled")]
        total = sum(tokens_for(e.get("chars") or 0) for e in on)
        measured = [e for e in on if e.get("per_reply_chars") is not None]
        per_reply = tokens_for(sum(e["per_reply_chars"] for e in measured)) if measured else 0
        recent = (data.get("limits") or {}).get("recent_turns", 50)
        print(f"  {len(on)} of {len(entries)} entries on, about {total} tokens if all of them fire")
        if measured:
            print(f"  about {per_reply} tokens a reply on average, over the last {recent} messages")
        rows = []
        for n, e in enumerate(entries, 1):
            title = clip(e.get("title") or "(untitled)", 26)
            if e.get("constant"):
                use = "always on"
            elif e.get("rate") is None:
                use = f"{e.get('hits', 0)} hits, rate not measured yet"
            else:
                use = f"{e.get('hits', 0)} hits, {e['rate']}% of recent messages"
            last = "never used" if not e.get("hits") else f"{e.get('turns_unused')} messages ago"
            notes = [] if e.get("enabled") else ["off"]
            notes += ["automatic"] if e.get("auto") else []
            notes += ["core"] if e.get("core") else []
            notes += [PALACE_FLAGS.get(f, f) for f in e.get("flags") or []]
            rows.append([str(n), title, str(tokens_for(e.get("chars") or 0)), use, last, "; ".join(notes)])
        draw_table(["#", "Entry", "Tokens", "Use", "Last used", "Notes"], rows, align=["r", "l", "r", "l", "l", "l"])

    def show_stats(self, character):
        self.show_relationship(character)
        print()
        self.show_mood(character)
        print()
        self.show_memory_stats(character)
        print()
        self.show_palace_stats(character)
        print()
        self.show_tensions(character)

    # ---- /worlds: the account's worlds. Lists them, sets the default, and adds one with a wizard

    def manage_worlds(self, arg=""):
        raw = (arg or "").strip()
        word, _, rest = raw.partition(" ")
        if word.lower() == "add":
            self.world_wizard(rest.strip())
            return
        if raw:
            print("Use /worlds, or /worlds add [world name].")
            return
        try:
            data = self.client.worlds()
        except (ApiError, OSError) as err:
            print(f"{RED}! {err}{RESET}")
            return
        worlds = data.get("worlds") or []
        self._show_worlds(worlds, data.get("default"), data.get("max"))
        raw = input("number to set the default, none to clear it, blank to leave> ").strip().lower()
        if not raw:
            return
        if raw == "none":
            wid = None
        elif raw.isdigit() and 1 <= int(raw) <= len(worlds):
            wid = worlds[int(raw) - 1]["id"]
        else:
            print("Enter a number from the list, or none.")
            return
        try:
            self.client.set_default_world(wid)
        except (ApiError, OSError) as err:
            print(f"{RED}! {err}{RESET}")
            return
        if wid is None:
            print(f"{GREEN}No default world. Chats without a world of their own use none.{RESET}")
        else:
            name = worlds[int(raw) - 1]["name"]
            print(f"{GREEN}Default world: {name}.{RESET}")

    @staticmethod
    def _show_worlds(worlds, default, limit):
        print(f"{BOLD}Worlds{RESET} {DIM}({len(worlds)} of up to {limit or 20}){RESET}")
        if not worlds:
            print(f"{DIM}  No worlds yet. /worlds add [world name] makes one.{RESET}")
        for i, w in enumerate(worlds, 1):
            count = sum(len(v or []) for v in (w.get("sections") or {}).values())
            mark = f"  {GREEN}<- default{RESET}" if w.get("id") == default else ""
            print(f"  {i:>2}. {w.get('name') or '(unnamed)'} {DIM}({count} entries){RESET}{mark}")

    def world_wizard(self, name=""):
        # The terminal form of the web world editor. Fills in a new world, then saves it on c. Returns the name, or None.
        form = {"name": name, "summary": "", "sections": {key: [] for key, _title in WORLD_SECTIONS}}
        if not form["name"]:
            form["name"] = input("World name (blank to cancel)> ").strip()
            if not form["name"]:
                return None
        while True:
            self._show_world_form(form)
            pick = input("edit 1-9, c to create, q to cancel> ").strip().lower()
            if not pick:
                continue
            if pick == "q":
                print(f"{DIM}Nothing was created.{RESET}")
                return None
            if pick == "c":
                made = self._create_world(form)
                if made:
                    return made
                continue
            try:
                self._edit_world_form(form, pick)
            except (ValueError, OSError) as err:
                print(f"{RED}! {err}{RESET}")

    @staticmethod
    def _show_world_form(form):
        def count(key):
            return f"{len(form['sections'][key])} entries"
        print(f"{BOLD}New world{RESET}")
        print(f"  {1:>2}  {'Name':<18} {form['name'] or '(not set)'}")
        print(f"  {2:>2}  {'Summary':<18} {str(len(form['summary'])) + ' characters' if form['summary'] else '(empty)'}")
        for n, (key, title) in enumerate(WORLD_SECTIONS, 3):
            print(f"  {n:>2}  {title:<18} {count(key)}")

    def _edit_world_form(self, form, pick):
        if pick == "1":
            new = input("name> ").strip()
            if new:
                form["name"] = new
        elif pick == "2":
            raw = input("summary (text or a file path, blank to keep)> ").strip()
            if raw:
                form["summary"] = text_or_file(raw)
        elif pick.isdigit() and 3 <= int(pick) <= 2 + len(WORLD_SECTIONS):
            key, title = WORLD_SECTIONS[int(pick) - 3]
            self._edit_world_section(form["sections"][key], title)
        else:
            print("Enter a number from the list, c or q.")

    @staticmethod
    def _edit_world_section(entries, title):
        # One entry per line. A file of lines can be added in one go.
        while True:
            print(f"{BOLD}{title}{RESET} {DIM}({len(entries)} entries){RESET}")
            for i, entry in enumerate(entries, 1):
                print(f"  {i:>2}. {clip(entry, 70)}")
            raw = input("add TEXT | file PATH | remove N | clear | done> ").strip()
            word, _, arg = raw.partition(" ")
            word, arg = word.lower(), arg.strip()
            if not raw or word == "done":
                return
            if word == "add":
                text = arg or input("Entry (one line)> ").strip()
                if text:
                    entries.append(text)
            elif word == "file":
                path = clean_path(arg)
                if not os.path.isfile(path):
                    raise ValueError("No file at that path.")
                with open(path, encoding="utf-8", errors="replace") as f:
                    entries.extend(line.strip() for line in f if line.strip())
            elif word == "remove" and arg.isdigit() and 1 <= int(arg) <= len(entries):
                del entries[int(arg) - 1]
            elif word == "clear":
                del entries[:]
            else:
                print("Use add TEXT, file PATH, remove N, clear or done.")

    def _create_world(self, form):
        # Returns the new world's name, or None when the server refused it. A refusal keeps the form as it is.
        name = form["name"].strip()
        if not name:
            print(f"{RED}! Name the world first (field 1).{RESET}")
            return None
        body = {"name": name, "summary": form["summary"], "sections": form["sections"]}
        try:
            item = self.client.create_world(body)
        except (ApiError, OSError) as err:
            print(f"{RED}! {err}{RESET}")
            return None
        print(f"{GREEN}Created {item.get('name') or name}.{RESET}")
        return item.get("name") or name

    def pick_persona(self):
        self.load_catalog()
        names = list(self.personas)
        if not names:
            print("No personas are set up on this server.")
            return
        print(f"{BOLD}Personas{RESET} (you are {self.user_name})")
        print(f"   0. none{'  <- current' if not self.persona else ''}")
        for i, name in enumerate(names, 1):
            mark = "  <- current" if name == self.persona else ""
            print(f"  {i:>2}. {paint(self.colours.get(name), name)}{mark}")
        raw = input("Persona (number or name, blank to keep): ").strip()
        if not raw:
            return
        if raw == "0" or raw.lower() == "none":
            choice = ""
        elif raw.isdigit() and 1 <= int(raw) <= len(names):
            choice = names[int(raw) - 1]
        else:
            matches = [n for n in names if n.lower() == raw.lower()]
            if not matches:
                print("No such persona.")
                return
            choice = matches[0]
        self.apply_persona(choice)

    def apply_persona(self, choice):
        try:
            self.client.set_persona(choice)
        except ApiError as err:
            print(f"{RED}! {err}{RESET}")
            return False
        self.refresh_me()
        print(f"Playing as {self.user_name}.")
        return True

    def create_wizard(self):
        # The terminal form of the web character wizard. A character can start from a file, typed or dragged into
        # the window, or from scratch with every field typed in. Returns the new character's name, or None when
        # nothing was created.
        print(f"{BOLD}Create a character{RESET}")
        print("  1  draft a character from a document (.txt, .md, .docx, .pdf, or an image)")
        print("  2  import a card (.json or .png)")
        print("  3  import a character zip")
        print("  4  start from scratch, typing each field (no file)")
        print(f"{DIM}Enter a number. For 1 to 3, then the file's path; drag a file into this window to paste its path.{RESET}")
        choice = read_field("create> ").strip()
        if choice not in ("1", "2", "3", "4"):
            return None
        if choice == "4":
            return self._review_form(self._blank_form())
        limit = UPLOAD_LIMIT["zip"] if choice == "3" else UPLOAD_LIMIT["draft"]
        while True:
            raw = read_field("file> ").strip()
            if not raw:
                return None
            try:
                data, filename, kind = read_upload(clean_path(raw), limit)
                break
            except (ValueError, OSError) as err:
                print(f"{RED}! {err}{RESET}")
        try:
            if choice == "3":
                out = self.client._raw("POST", "/api/admin/characters/import", data, kind, filename)
                print(f"{GREEN}Imported {out.get('name', '')}.{RESET}")
                return out.get("name") or None
            route = "/api/admin/character-draft" if choice == "1" else "/api/admin/character-import"
            found = self.client._raw("POST", route, data, kind, filename)
        except ApiError as err:
            print(f"{RED}! {err}{RESET}")
            return None
        form = {"name": found.get("name") or "", "card": found.get("character") or "",
                "context": found.get("context") or "", "author_note": found.get("author_note") or "",
                "headline": found.get("headline") or "", "info": found.get("info") or "",
                "tags": list(found.get("tags") or []), "examples": found.get("examples"),
                "picture": None, "palace": [], "backgrounds": []}
        # The server needs a hex colour to create a character. Use the card's own Colour line when it has one,
        # otherwise the grey the web wizard starts with.
        found_colour = re.search(r"^Colour:\s*(#[0-9a-fA-F]{6})", form["card"], re.M)
        form["colour"] = found_colour.group(1).lower() if found_colour else "#808080"
        if choice == "2":
            form["palace"] = found.get("palace") or []
            if found.get("icon"):
                form["picture"] = (data, filename, kind)   # a PNG card is its own picture, as on the web
        for note in found.get("notes") or []:
            print(f"{DIM}{note}{RESET}")
        if form["palace"]:
            print(f"{DIM}{len(form['palace'])} lorebook entries will be saved to the Mind Palace.{RESET}")
        return self._review_form(form)

    def _blank_form(self):
        # Every field empty, with the grey colour the web wizard starts with.
        return {"name": "", "card": "", "context": "", "author_note": "", "headline": "", "info": "",
                "tags": [], "examples": None, "picture": None, "palace": [], "backgrounds": [], "colour": "#808080"}

    def _review_form(self, form):
        # The review screen: pick a field to change, c to create, q to cancel. Returns the new name or None.
        while True:
            self._show_form(form)
            pick = read_field("edit 1-11, c to create, q to cancel> ").strip().lower()
            if not pick:
                continue
            if pick == "q":
                print(f"{DIM}Nothing was created.{RESET}")
                return None
            if pick == "c":
                made = self._create_form(form)
                if made:
                    return made
                continue
            try:
                self._edit_form(form, pick)
            except (ValueError, OSError) as err:
                print(f"{RED}! {err}{RESET}")

    def _show_form(self, form):
        def size(text):
            return f"{len(text)} characters" if text else "(empty)"
        rows = [("1", "Name", form["name"] or "(not set)"),
                ("2", "Card", size(form["card"])),
                ("3", "Context", size(form["context"])),
                ("4", "Author's note", size(form["author_note"])),
                ("5", "Headline", form["headline"] or "(none)"),
                ("6", "Summary", size(form["info"])),
                ("7", "Tags", ", ".join(form["tags"]) or "(none)"),
                ("8", "Picture", form["picture"][1] if form["picture"] else "(none)"),
                ("9", "Lorebook entries", str(len(form["palace"]))),
                ("10", "Backgrounds", str(len(form["backgrounds"]))),
                ("11", "Colour", form["colour"])]
        print(f"{BOLD}Review{RESET}")
        for num, label, value in rows:
            print(f"  {num:>2}  {label:<17} {value}")

    def _edit_form(self, form, pick):
        # Changes one field. The long text fields take typed or pasted text, or a path to a text file.
        if pick == "1":
            form["name"] = read_field("name> ").strip()
        elif pick == "2":
            form["card"] = read_text_field("card")
        elif pick == "3":
            form["context"] = read_text_field("context")
        elif pick == "4":
            form["author_note"] = read_text_field("author's note")
        elif pick == "5":
            form["headline"] = read_field("headline> ").strip()
        elif pick == "6":
            form["info"] = read_text_field("summary")
        elif pick == "7":
            form["tags"] = [t.strip() for t in read_field("tags, comma separated> ").split(",") if t.strip()]
        elif pick == "8":
            value = read_field("picture file path, or 'none'> ").strip()
            if value.lower() == "none":
                form["picture"] = None
            elif value:
                data, name, kind = read_upload(clean_path(value), UPLOAD_LIMIT["image"])
                if not kind.startswith("image/"):
                    raise ValueError("A picture must be an image.")
                form["picture"] = (data, name, kind)
        elif pick == "9":
            print(f"{DIM}Lorebook entries come from the imported card.{RESET}")
        elif pick == "10":
            value = read_field("background file path to add, or 'clear'> ").strip()
            if value.lower() == "clear":
                form["backgrounds"] = []
            elif value:
                form["backgrounds"].append(read_upload(clean_path(value), UPLOAD_LIMIT["background"]))
        elif pick == "11":
            value = read_field("colour as a hex code, such as #c0392b> ").strip().lower()
            if not re.fullmatch(r"#[0-9a-f]{6}", value):
                raise ValueError("A colour must be a hex code such as #c0392b.")
            form["colour"] = value
        else:
            print("Enter a number from the list, c, or q.")

    def _create_form(self, form):
        # Creates the character, then uploads the picture, lorebook and backgrounds. A part that fails is reported,
        # not retried, as the web wizard does. Returns the name, or None when the character was not created.
        name = form["name"].strip()
        if not name:
            print(f"{RED}! Name the character first (field 1).{RESET}")
            return None
        if not form["card"].strip():
            print(f"{RED}! Write the character card first (field 2).{RESET}")
            return None
        body = {"name": name, "card": form["card"], "context": form["context"], "author_note": form["author_note"],
                "colour": form["colour"],
                "profile": {"headline": form["headline"], "info": form["info"], "tags": form["tags"]}}
        if form["examples"]:
            body["examples"] = form["examples"]
        try:
            saved = self.client._json("POST", "/api/admin/characters", body)
        except ApiError as err:
            print(f"{RED}! {err}{RESET}")
            return None
        base = "/api/admin/characters/" + urllib.parse.quote(saved["name"], safe="")
        notes = []
        if form["picture"]:
            data, _name, kind = form["picture"]
            try:
                self.client._raw("POST", base + "/icon", data, kind)
            except ApiError as err:
                notes.append(f"The picture was not saved: {err}")
        if form["palace"]:
            try:
                self.client._json("POST", base + "/palace", {"entries": [palace_entry(e) for e in form["palace"]],
                                                             "recursive": False, "budget": PALACE_BUDGET})
            except ApiError as err:
                notes.append(f"The lorebook was not saved: {err}")
        for data, _name, kind in form["backgrounds"]:
            try:
                self.client._raw("POST", base + "/backgrounds", data, kind)
            except ApiError as err:
                notes.append(f"A background did not upload: {err}")
                break
        print(f"{GREEN}Created {saved['name']}.{RESET}")
        for note in notes:
            print(f"{DIM}{note}{RESET}")
        return saved["name"]

    def new_group(self):
        self.load_catalog()
        limits = self.client.group_limits()
        lo, hi = limits.get("min_members", 2), limits.get("max_members", 8)
        name = input("Group name (blank to cancel): ").strip()
        if not name:
            return None
        print("Pick the characters for the group:")
        for i, n in enumerate(self.solo, 1):
            print(f"  {i:>2}. {n}")
        raw = input(f"Members ({lo} to {hi}, numbers or names separated by commas): ")
        members = []
        for part in (p.strip() for p in raw.split(",")):
            if not part:
                continue
            if part.isdigit() and 1 <= int(part) <= len(self.solo):
                found = self.solo[int(part) - 1]
            else:
                found = next((n for n in self.solo if n.lower() == part.lower()), None)
            if found is None:
                print(f"No character called {part!r}. Group not made.")
                return None
            if found not in members:
                members.append(found)
        if not lo <= len(members) <= hi:
            print(f"A group needs {lo} to {hi} characters. Group not made.")
            return None
        try:
            res = self.client.create_group(name, members)
        except ApiError as err:
            print(f"{RED}! {err}{RESET}")
            return None
        print(f"Group made: {res['name']} ({len(members)} characters).")
        return res["name"]

    def help(self, in_chat):
        print(f"{BOLD}Commands{RESET}")
        if in_chat:
            rows = [
                ("/characters", "pick another character or group to chat with"),
                ("/character-create", "make a character, from a file or from scratch, then chat with it"),
                ("/autofill", "draft your next message and put it in the prompt"),
                ("/save", "refresh the memory bank now (server)"),
                ("/memory-palace", "add an entry to this character's or group's Mind Palace"),
                ("/mind-palace", "view and change this chat's Mind Palace, with add, remove, off and on"),
                ("/mood", "energy, affinity and emotion"),
                ("/tensions", "open secrets, promises and contradictions"),
                ("/stats", "relationship, mood, memory, Mind Palace use and tensions"),
                ("/usage", "requests and token budgets"),
                ("/settings-usage-bar [w]", "which window the prompt bar shows"),
                ("/message-length [n]", "show or set the reply length in tokens"),
                ("/model [name|auto]", "show or pin the model (server)"),
                ("/back or /undo", "remove the last exchange (server)"),
                ("/redo or /regenerate", "write a new reply to the last message (server)"),
                ("/history", "print the whole chat"),
                ("/edit", "change the last message: it opens in the prompt, Enter saves it"),
                ("/portrait", "show this character's picture"),
                ("/memory", "show the memory bank and pinned facts"),
                ("/relationship", "show your relationship with this character"),
                ("/persona", "pick the persona you play as"),
                ("/clear", "clear the screen"),
                ("/switch", "go back to the character list"),
                ("/exit", "log out and quit"),
            ]
        else:
            rows = [
                ("<number or name>", "open a character or group"),
                ("/characters", "list characters and groups"),
                ("/persona", "pick the persona you play as"),
                ("/group new", "make a private group from characters"),
                ("/character-create", "make a character from a file, or start from scratch with no file"),
                ("/edit [character]", "change a character's card, pictures, music, voice and settings"),
                ("/mind-palace [character]", "view or change your Mind Palace; add TITLE adds an entry"),
                ("/worlds", "list your worlds and set the default"),
                ("/model [name|auto]", "list the models, or pin one for your account"),
                ("/worlds add [world name]", "make a new world with a wizard"),
                ("/usage", "requests and token budgets"),
                ("/settings-usage-bar [w]", "which window the prompt bar shows"),
                ("/message-length [n]", "show or set the reply length in tokens"),
                ("/clear", "clear the screen"),
                ("/exit", "log out and quit"),
            ]
        for cmd, desc in rows:
            print(f"  {cmd:<24} {desc}")
        if in_chat:
            print(f"{DIM}/memory-palace Title | key, key | text adds an entry in one line.{RESET}")
            print(f"{DIM}/settings-usage-bar takes daily, weekly or monthly; the default is daily.{RESET}")

    def show_portrait(self, character, from_open=False):
        try:
            text = portrait(self.client, character)
        except PortraitError as err:
            # Say once when a chat opens that pictures need chafa; /portrait always says why.
            if not (from_open and self.portrait_warned):
                print(f"{DIM}({err}){RESET}")
            self.portrait_warned = True
            return
        except (ApiError, OSError) as err:
            print(f"{DIM}(picture unavailable: {err}){RESET}")
            return
        if text is None:
            if not from_open:
                print(f"{DIM}(no picture for this character){RESET}")
            return
        print(text)
        print()

    def chat(self, character):
        # Returns (action, target): "exit", "switch" back to the list, or "open" another character.
        self.open_chat(character)
        composer = Composer(self.status_line, label=character, colour=self.colour_of(character))
        self.composer = composer
        pending = ""      # text the next prompt opens with, as /autofill leaves its draft
        edit_target = None  # set by /edit: the next line typed replaces that message instead of being sent
        try:
            while True:
                editing = edit_target is not None
                composer.cancel_on_ctrl_c = editing
                try:
                    # The face in the box follows the last decided emotion; it is set here, before the box is drawn.
                    composer.face, composer.face_dim = self.face_in_box(character)
                    text = composer.read(pending)
                except EOFError:
                    return "exit", None
                except KeyboardInterrupt:
                    # Ctrl+C during an edit cancels the edit. Anywhere else it leaves the chat, as before.
                    if not editing:
                        raise
                    edit_target, pending = None, ""
                    print(f"{DIM}Edit cancelled.{RESET}")
                    continue
                finally:
                    composer.cancel_on_ctrl_c = False
                pending = ""
                if edit_target is not None:
                    index, speaker, role = edit_target
                    edit_target = None
                    self.finish_edit(character, index, speaker, role, text)
                    continue
                low = text.lower()
                if low in ("/exit", "/quit", "exit", "quit"):
                    return "exit", None
                if low == "/switch":
                    return "switch", None
                word, _, arg = text.partition(" ")
                word, arg = word.lower(), arg.strip()
                if word == "/help":
                    self.help(in_chat=True)
                elif word == "/autofill":
                    pending = self.autofill(character)
                    continue
                elif word == "/characters":
                    chosen = self.choose_character(character)
                    if chosen:
                        return "open", chosen
                elif word == "/character-create":
                    # A character made here opens straight away; a cancelled wizard stays in this chat.
                    made = self.create_wizard()
                    if made:
                        return "open", made
                elif word == "/usage":
                    self.show_usage()
                elif word == "/settings-usage-bar":
                    self.set_usage_bar(arg)
                elif word == "/message-length":
                    self.set_message_length(arg)
                elif word == "/memory-palace":
                    self.add_palace_entry(character, arg)
                elif word == "/mind-palace":
                    self.mind_palace(character, arg)
                elif word == "/mood":
                    self.show_mood(character)
                elif word == "/tensions":
                    self.show_tensions(character)
                elif word == "/stats":
                    self.show_stats(character)
                elif word == "/history":
                    self.show_history(character, arg)
                elif word == "/relationship":
                    self.show_relationship(character)
                elif word == "/memory":
                    self.show_memory(character)
                elif word == "/persona":
                    self.pick_persona()
                elif word == "/portrait":
                    self.show_portrait(character)
                elif word == "/model":
                    self.set_model(arg)
                elif word in ("/save", "/back", "/undo", "/verbose"):
                    # Server commands: no message bubble, only the server's notice.
                    self.send(character, text, show_user=False)
                    continue
                elif word in ("/redo", "/regenerate"):
                    # A new reply to the last message, from the server. No message bubble is shown for the command.
                    self.send(character, text, show_user=False, regenerate=True)
                    continue
                elif word == "/clear":
                    _out(CLEAR)
                    continue
                elif word == "/edit" and not arg:
                    # The last message goes into the prompt to change; the line typed next replaces it.
                    pending, edit_target = self.start_edit(character)
                    continue
                else:
                    # Anything else, including an unknown slash word, is sent as a chat message.
                    self.send(character, text)
                    continue
                self.refresh_estimate(character)
        finally:
            self.composer = None

    def send(self, character, text, show_user=True, regenerate=False):
        # raw is the speaker's reply so far, tag included; written is how much of the visible text is drawn.
        state = {"speaker": None, "writer": None, "raw": "", "written": 0, "streamed": False,
                 "replies": [], "started": time.time(), "model": None, "done": False, "usage": None}
        # The composer was lifted to get the line; put the message into the transcript in its place.
        # A server command is not a message, so show_user is off for those.
        if show_user:
            self.print_message(self.user_name, text, "user")
        spinner = None
        if self.composer is not None and self.composer.interactive:
            spinner = Spinner(f"waiting for {character}")
            spinner.start()

        def draw_stream(final=False):
            # Draws the current speaker's reply as far as it is known. The name line waits until the emotion tag
            # is read, so the emoticon is drawn beside the name from the first line of the reply.
            speaker = state["speaker"]
            emotion, text = split_emotion(state["raw"], list(self.faces.get(speaker, {}).get("emoticons", {})), final)
            if text is None:
                return
            # The emotion goes to the prompt box as soon as the reply's tag has been read, whoever made it.
            if emotion:
                self.show_face(speaker, emotion)
            if state["writer"] is None:
                state["writer"] = Message(speaker, self.colour_of(speaker), self.reply_emote(speaker, emotion))
                state["written"] = 0
            if len(text) > state["written"]:
                state["writer"].write_text(text[state["written"]:])
                state["written"] = len(text)

        def finish_stream():
            # Draws any text still held back for a tag, then closes the open message.
            if state["speaker"] is not None and state["raw"] and state["writer"] is None:
                draw_stream(final=True)
            if state["writer"]:
                state["writer"].close()
                state["writer"] = None

        def show_usage():
            # The usage line goes on its own row after the reply. The server sends usage before done, while the
            # reply is still open, so the line is held until the reply has been closed.
            if not state["done"] or state["usage"] is None:
                return
            took, payload = state["usage"]
            state["usage"] = None
            print(f"{DIM}{took:.1f}s · requests {payload.get('requests_today')}/{payload.get('request_cap')} today{RESET}")

        def on_event(event, payload):
            if spinner is not None:
                spinner.halt()      # the reply is about to be drawn; the mark must be gone first
            if event == "delta":
                speaker, body = payload.get("speaker") or "", payload.get("text") or ""
                if state["speaker"] != speaker:
                    finish_stream()
                    state["speaker"], state["raw"], state["written"] = speaker, "", 0
                if body.startswith(state["raw"]) and len(body) > len(state["raw"]):
                    state["raw"] = body
                    state["streamed"] = True
                    draw_stream()
            elif event == "done":
                state["replies"] = payload.get("replies", [])
                finish_stream()
                state["done"] = True
                if not state["streamed"] and state["replies"]:
                    for r in state["replies"]:
                        speaker = r.get("speaker", "")
                        message = Message(speaker, r.get("color") or self.colour_of(speaker),
                                          self.reply_emote(speaker, r.get("emotion", "")))
                        self.note_face(speaker, r.get("emotion", ""))
                        message.write_text(r.get("text", ""))
                        message.close()
                if state["replies"]:
                    state["model"] = state["replies"][-1].get("model")
                    if state["model"]:
                        self.model = state["model"]
                if payload.get("selector_note"):
                    print(f"{DIM}({payload['selector_note']}){RESET}")
                show_usage()
            elif event == "emotion":
                # The decision model's emotion, after the reply has been drawn. It goes to the prompt box.
                speaker = payload.get("speaker") or ""
                self.show_face(speaker, payload.get("emotion") or "")
            elif event == "usage":
                took = time.time() - state["started"]
                self.usage = payload
                state["usage"] = (took, payload)
                show_usage()   # prints now only when the reply has already closed
            elif event == "error":
                finish_stream()
                print(f"\n{RED}! {payload.get('message', 'Something went wrong.')}{RESET}")
            elif event == "command":
                notice = payload.get("notice")
                if notice:
                    # Server notices use Markdown marks; style them instead of showing the raw marks.
                    print(TextStyler.render(notice.replace("`", "")))
                if payload.get("reload"):
                    print(f"{DIM}(chat changed on the server; /history shows it){RESET}")

        # The stream runs on its own thread. send returns once the reply is drawn (done); the connection stays open a
        # little longer for the decision model's emotion, which then updates the prompt box.
        replied = threading.Event()
        outcome = {"raise": None}

        def on_event_then_mark(event, payload):
            on_event(event, payload)
            if event == "done":
                replied.set()

        def stream():
            try:
                if regenerate:
                    self.client.regenerate(character, on_event_then_mark)
                else:
                    self.client.send(character, text, on_event_then_mark)
            except ApiError as err:
                if err.status == 401:
                    outcome["raise"] = err
                else:
                    print(f"{RED}! {err}{RESET}")
            except OSError as err:
                print(f"{RED}! The connection dropped ({err}). Your message may still be saved on the server.{RESET}")
            finally:
                replied.set()

        threading.Thread(target=stream, daemon=True).start()
        replied.wait()
        if spinner is not None:
            spinner.halt()
        if outcome["raise"] is not None:
            raise outcome["raise"]
        # The turn is saved now, so the next prompt's window has moved on.
        self.refresh_estimate(character)

    def menu(self):
        self.list_characters()
        print()
        while True:
            try:
                raw = input("menu> ").strip()
            except EOFError:
                return None
            low = raw.lower()
            word, _, arg = raw.partition(" ")
            word, arg = word.lower(), arg.strip()
            if not raw:
                continue
            if low in ("/exit", "/quit", "exit", "quit"):
                return None
            if word == "/help":
                self.help(in_chat=False)
            elif word == "/characters":
                self.list_characters()
            elif word == "/persona":
                self.pick_persona()
            elif word == "/usage":
                self.show_usage()
            elif word == "/settings-usage-bar":
                self.set_usage_bar(arg)
            elif word == "/message-length":
                self.set_message_length(arg)
            elif word == "/group new":
                made = self.new_group()
                if made:
                    return made
            elif word == "/character-create":
                made = self.create_wizard()
                if made:
                    return made
            elif word == "/edit":
                self.edit_character(arg)
            elif word == "/mind-palace":
                target, command = self._palace_target(arg)
                if target:
                    self.mind_palace(target, command)
            elif word == "/worlds":
                self.manage_worlds(arg)
            elif word == "/model":
                self.set_model(arg)
            elif word == "/clear":
                print(CLEAR, end="")
            else:
                name = self.resolve(raw)
                if name:
                    return name
                print("No such character. /characters lists them.")


def finish_sign_in(client, info, ask):
    # The password only opens a pending session when two-factor sign-in is on; a code finishes it.
    # A first sign-in with it on also gets the key to add to an authenticator app, shown here once.
    if not info.get("setup_2fa") and not info.get("otp_required"):
        return info
    if info.get("setup_2fa"):
        secret = info.get("secret", "")
        grouped = " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))
        print("Two-factor sign-in is on for this account. Add it to an authenticator app")
        print("(Google Authenticator, Aegis, 1Password and similar) by typing this key in:")
        print("    " + grouped)
        print("The key is shown only now. Then enter the 6-digit code the app shows.\n")
    else:
        print("Two-factor sign-in: enter the 6-digit code from your authenticator app.")
    for _ in range(3):
        try:
            return client.login_2fa(ask("Code: ").strip())
        except ApiError as err:
            # Only a wrong code is worth asking again. Anything else (lock, expired sign-in) stops here.
            if err.status != 401 or not str(err).startswith("That code is wrong"):
                raise
            print(err)
    raise SystemExit("Too many wrong codes. Sign in again.")


def main():
    enable_ansi()
    parser = argparse.ArgumentParser(description="Chat with your characters on a Miso Chat server.")
    parser.add_argument("server", help="server address, for example https://your-server.example")
    parser.add_argument("--character", help="open this character or group straight away")
    parser.add_argument("--persona", help="play as this persona from the start")
    parser.add_argument("--username", help="account name (asked for if not given)")
    parser.add_argument("--no-image", action="store_true", help="don't show the character's picture when a chat opens")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    base = args.server.rstrip("/")
    host = urllib.parse.urlparse(base).hostname or ""
    if not base.startswith("https://") and host not in ("127.0.0.1", "localhost"):
        raise SystemExit("Use an https:// address for a remote server.")

    client = Client(base)
    server_info = client.check_version()
    username = args.username or input("Username: ").strip()
    password = ask_password("Password: ")
    try:
        print(f"{DIM}Signing in to {base} ...{RESET}", flush=True)
        info = client.login(username, password)
        print(f"{DIM}Password accepted.{RESET}", flush=True)
        info = finish_sign_in(client, info, input)
    except ApiError as err:
        raise SystemExit(f"Login failed: {err}")
    finally:
        password = None
    if info.get("must_change"):
        client.logout()
        raise SystemExit("This account must change its password first. Do that in the web app, then run this again.")

    # Signed in, so the download is allowed. Asked before anything is replaced; a yes stops here so the new file runs next time.
    if offer_update(client, server_info["version"], server_info["client_sha256"], input):
        client.logout()
        return

    session = Session(client, show_images=not args.no_image)
    session.load_catalog()
    if args.persona:
        matches = [p for p in session.personas if p.lower() == args.persona.lower()]
        if not matches:
            client.logout()
            raise SystemExit(f"No persona called {args.persona!r} on this server.")
        session.apply_persona(matches[0])
    print(f"Logged in as {session.username}. Playing as {session.user_name}.\n")

    try:
        wanted = args.character
        character = None
        while True:
            if wanted:
                character = session.resolve(wanted)
                if character is None:
                    raise SystemExit(f"No character or group called {wanted!r} on this server.")
                wanted = None
            elif character is None:
                character = session.menu()
            if character is None:
                break
            action, target = session.chat(character)
            if action == "exit":
                break
            # "open" moves straight to the character picked in the chat; "switch" goes back to the list.
            character = target if action == "open" else None
    except ApiError as err:
        if err.status == 401:
            print(f"{RED}The session ended. Run the client again to log in.{RESET}")
        else:
            print(f"{RED}! {err}{RESET}")
    except (KeyboardInterrupt, EOFError):
        print()
    finally:
        client.logout()
    print("Bye.")


if __name__ == "__main__":
    main()
