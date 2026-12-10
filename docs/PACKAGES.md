# Installing Miso Chat from a .deb or .rpm

There are two packages on each release page. They are separate: you can install either or both.

- `miso-chat` is the server. It runs as a systemd service and you open it in a browser. This is the one for a home server or a computer that stays on.
- `miso-chat-desktop` is the desktop app. It runs its own server on your computer and opens it in a window.

The server package is architecture independent, so one file covers amd64 and arm64. The desktop package is for amd64.

## Server package

### What you need

- Debian 12 or newer, Ubuntu 24.04 or newer, or a current Fedora. The server needs Python 3.11 or newer, so Ubuntu 22.04 is too old unless you install a newer Python and set `MISO_PYTHON` (below).
- Network access while installing. The package installs the Python libraries from PyPI into `/opt/miso-chat/venv` after it is unpacked.
- A Gemini API key. Get one at https://aistudio.google.com/apikey.

### Install

Debian and Ubuntu:

    sudo apt install ./miso-chat_VERSION_all.deb

Fedora:

    sudo dnf install ./miso-chat-VERSION-1.noarch.rpm

ffmpeg (video backgrounds and theme music) and Tesseract (drafting a character from a screenshot) are recommended packages. `apt` installs them with the server and `dnf` does too, unless you turn weak dependencies off. On Fedora, ffmpeg comes from RPM Fusion; the package only suggests it. The server runs without either of them and says so when you use a feature that needs one.

### Start

1. Put your key in the settings file:

        sudo editor /etc/miso-chat/miso-chat.env

   Set `GEMINI_API_KEY=` to your key.
2. Start it, and have it start at boot:

        sudo systemctl enable --now miso-chat

3. The first start creates the `admin` account with a random one-time password, written once to the log:

        sudo journalctl -u miso-chat | grep 'one-time password'

4. Open http://127.0.0.1:8000, sign in as `admin` and change the password. Create the other accounts from the admin page. This install ships with no characters: create one or import a character zip from the admin page.

The server listens on 127.0.0.1 only. To reach it from other devices, set `MISO_BIND=0.0.0.0` in the settings file and restart. Read the next section first.

### The secure cookie

The settings file starts with `MISO_COOKIE_SECURE=0`, so the login cookie is sent over plain http. That is what lets you sign in at http://127.0.0.1:8000 or on a home network, but anyone who can watch that traffic can read the cookie and take over the session. Turn it on as soon as the site is reachable over the internet or an untrusted network.

1. Put the server behind a reverse proxy that serves https. With Caddy on the same computer, this is the whole file (`/etc/caddy/Caddyfile`):

        chat.example.com {
            reverse_proxy 127.0.0.1:8000
        }

   Caddy fetches and renews the certificate itself. You need a domain name pointing at this computer and ports 80 and 443 open to it.
2. Set `MISO_COOKIE_SECURE=1` in `/etc/miso-chat/miso-chat.env`.
3. Run `sudo systemctl restart miso-chat` and open https://chat.example.com.

With the cookie on, a browser sends it only over https. If you switch it on and still use plain http, you sign in and are sent straight back to the sign-in page. Use https, or switch it back to 0.

A proxy on the same computer needs nothing else. For a proxy on a different computer or container, set `MISO_TRUSTED_PROXIES` to its address or network, so failed sign-ins are counted per visitor and not against the proxy's address.

### Where things are

- `/etc/miso-chat/miso-chat.env`: settings. Readable by root only, because it holds your key. An upgrade keeps your copy.
- `/var/lib/miso-chat`: everything the server writes: the database, accounts, chats, character folders, provider keys and a `.env` holding the key that seals two-factor secrets. Back this folder up. The admin page's data backup works too.
- `/opt/miso-chat`: the code and the Python environment. Do not edit it; an upgrade replaces it.

### Everyday commands

    sudo systemctl status miso-chat
    sudo journalctl -u miso-chat -f
    sudo systemctl restart miso-chat
    sudo miso-chat-unlock USERNAME        # clear a sign-in lock when no admin can sign in

### Update

Install the newer package the same way as the first. Your settings and data are kept, the Python libraries are brought up to date, and the service is restarted if it was running. Read the release notes first: the terminal client has to match the server's major and minor version.

### If the Python environment fails

The install still completes, but the service cannot start until the libraries are in place. The usual cause is no network. Fix it and run:

    sudo /usr/lib/miso-chat/setup-venv

To use a different Python, for example 3.12 on a system whose default is older:

    sudo MISO_PYTHON=python3.12 /usr/lib/miso-chat/setup-venv

### Remove

    sudo apt remove miso-chat        # or: sudo dnf remove miso-chat

This removes the code and the Python environment and keeps your settings and data. `apt purge` also removes the settings file. The data in `/var/lib/miso-chat` and the `miso-chat` user are never deleted for you. To wipe them as well:

    sudo rm -rf /var/lib/miso-chat
    sudo userdel miso-chat

## Desktop package

Debian and Ubuntu:

    sudo apt install ./miso-chat-desktop_VERSION_amd64.deb

Fedora:

    sudo dnf install ./miso-chat-desktop-VERSION.x86_64.rpm

Start `Miso Chat` from the application menu, or run `miso-chat-desktop`. It keeps its data in your home folder. Updates: install the newer package the same way. The AppImage on the release page is the one that can update itself in place.
