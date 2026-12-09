# Running Miso Chat in Docker

The published image is `ghcr.io/wyn-cmd/miso-chat`. It holds the server, Tesseract (for drafting a character from a screenshot or scan) and ffmpeg (for video backgrounds and theme music). It runs on amd64 and arm64.

Everything the server writes goes to one volume mounted at `/state`: the database, accounts, chats, character folders, provider keys and the `.env` the server writes for itself. The image holds code only.

## What you need

- Docker Engine or Docker Desktop with Compose v2 (`docker compose version` should work). The https option needs Compose 2.23 or newer.
- A Gemini API key. Get one at https://aistudio.google.com/apikey.

## Quick start

Make a folder for the install and download the compose file into it:

    mkdir miso-chat && cd miso-chat
    curl -fsSLO https://raw.githubusercontent.com/wyn-cmd/miso-chat/main/docker-compose.yml

Create a file called `.env` in the same folder with your key:

    GEMINI_API_KEY=your-key-here

Start it:

    docker compose up -d

The first start creates the `admin` account with a random one-time password and prints it once in the log:

    docker compose logs miso-chat

Open http://127.0.0.1:8000, sign in as `admin` with that password and change it straight away. Create the other accounts from the admin page. Like the normal install, this one ships with no characters: create one or import a character zip from the admin page.

By default the port is open to this computer only. To reach it from other devices on your network, add `MISO_BIND=0.0.0.0` to `.env` and run `docker compose up -d` again. Read the next section first: over plain http the login cookie is not protected.

Without Compose, the same thing is:

    docker volume create miso-state
    docker run -d --name miso-chat --restart unless-stopped \
      -p 127.0.0.1:8000:8000 -e GEMINI_API_KEY=your-key-here \
      -v miso-state:/state ghcr.io/wyn-cmd/miso-chat:latest

## The secure cookie

The image starts with `MISO_COOKIE_SECURE=0`, so the login cookie is sent over plain http. That is what lets you sign in at http://127.0.0.1:8000 or on your home network, but anyone who can watch that traffic can read the cookie and take over the session. Turn the secure cookie on as soon as the site is reachable over the internet or an untrusted network.

With it on, the cookie is marked Secure and named `__Host-rp_session`. The browser sends it only over https, to the exact host that set it. If you switch it on and still reach the site over plain http, the browser may refuse the cookie, so you sign in and are sent straight back to the sign-in page. Use https, or switch it back to 0.

### Option A: Caddy in the same compose project

This gives you https with a certificate Caddy fetches and renews by itself. You need a domain name pointing at this computer, and ports 80 and 443 reachable from the internet.

1. Add the name to `.env`:

        MISO_DOMAIN=chat.example.com

2. Download the extra compose file into the same folder:

        curl -fsSLO https://raw.githubusercontent.com/wyn-cmd/miso-chat/main/docker-compose.https.yml

3. Start both files together:

        docker compose -f docker-compose.yml -f docker-compose.https.yml up -d

4. Open https://chat.example.com. The second file turns the secure cookie on and tells the server to trust Caddy for the visitor's address, so you do not set `MISO_COOKIE_SECURE` yourself.

From then on, run every `docker compose` command with both `-f` options, or set `COMPOSE_FILE=docker-compose.yml:docker-compose.https.yml` in `.env` (use `;` instead of `:` on Windows).

The file fixes the network at 172.28.0.0/24. If that range clashes with something on your machine, change it in both places in `docker-compose.https.yml`.

### Option B: a proxy or tunnel you already run

1. Set `MISO_COOKIE_SECURE=1` in `.env`.
2. Set `MISO_TRUSTED_PROXIES` in `.env` to the address or network the proxy connects from, for example `172.18.0.0/16`. Run `docker network inspect` on the network you share to find it.
3. Run `docker compose up -d` so the container is recreated with the new values.

The proxy must add the visitor's address to the end of the `X-Forwarded-For` header, which Caddy, nginx (`proxy_add_x_forwarded_for`) and Traefik all do. Leave `MISO_BIND` at its default so the plain-http port stays closed to everything except this computer.

Why the trusted proxy matters: the server locks an account after repeated failed sign-ins from one address. Behind a proxy that is not listed, every visitor appears to come from the proxy, so a few failed attempts by one person could lock out everybody.

## Your data

Data lives in the `miso-state` volume. The data backup on the admin page works inside the container as usual. A full backup holds only the state volume, because the code is in the image. To copy the whole volume to a file on the host:

    docker run --rm -v miso-chat_miso-state:/state -v "$PWD":/backup alpine \
      tar czf /backup/miso-state-backup.tar.gz -C /state .

The volume is named `miso-chat_miso-state` when the folder is called `miso-chat`; `docker volume ls` shows the exact name. Keep the `.env` inside the volume safe: it holds `MISO_SECRET_KEY`, which the two-factor secrets are sealed with. A backup restored without it cannot open them.

To use a folder on the host instead of a volume, change `miso-state:/state` in `docker-compose.yml` to `./state:/state` and give the container's user (uid 10001) the folder:

    mkdir state && sudo chown 10001:10001 state

On Fedora, RHEL and other systems with SELinux, write the mount as `./state:/state:z` so the container is allowed to use the folder. Without `:z` the server cannot write to it.

## Updating

    docker compose pull
    docker compose up -d

Your data stays in the volume. To stay on one release, replace `latest` in `docker-compose.yml` with a version such as `1.8.0`. Read the release notes before a minor version change: the terminal client has to match the server's major.minor.

## Settings

Set these in `.env` beside the compose file.

- `GEMINI_API_KEY`: required.
- `MISO_PORT`: the port on the host. Default 8000.
- `MISO_BIND`: the host address the port listens on. Default 127.0.0.1; use 0.0.0.0 for the whole network.
- `MISO_COOKIE_SECURE`: 0 or 1. Default 0 in this image. See above.
- `MISO_TRUSTED_PROXIES`: comma-separated addresses or networks of your reverse proxy. Default empty.
- `MISO_SECRET_KEY`: optional. Uncomment its line in `docker-compose.yml` to choose your own; otherwise the server makes one on first start and keeps it in the volume.

DeepSeek, a local server and the other providers are set up on the admin page, as in the normal install. A local model server running on the host is reached at `host.docker.internal` on Docker Desktop. On Linux, add `extra_hosts: ["host.docker.internal:host-gateway"]` to the service.

## Other commands

Clear a sign-in lock when no admin can sign in:

    docker compose exec miso-chat python unlock_account.py USERNAME

Read the log:

    docker compose logs -f miso-chat

## Building the image yourself

From a clone of the repository:

    docker build -t miso-chat .

Then put `miso-chat` in place of the `ghcr.io` name in `docker-compose.yml`.

## Troubleshooting

- `docker compose up` stops with "Set GEMINI_API_KEY in a .env file": the `.env` file is missing or is not beside `docker-compose.yml`. With plain `docker run`, the same mistake shows as `GEMINI_API_KEY is not set` in the log.
- You sign in and are sent back to the sign-in page: the secure cookie is on and you are on plain http. Use https, or set `MISO_COOKIE_SECURE=0`.
- The admin password was not shown: it prints only on the very first start, when the database is empty. Read `docker compose logs miso-chat` from the top. If it is gone, use `unlock_account.py`, or remove the volume to start fresh (that deletes every chat).
- Permission errors on `/state` with a host folder: run the `chown 10001:10001` step above.
