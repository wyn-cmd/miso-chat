# Changelog

Notable changes to Miso Chat, newest first. Version numbers follow MAJOR.MINOR.PATCH. The current version is in `VERSION`.

## 1.9.1 - 2026-12-21

This release polishes all four product website themes with live release version syncing, raises the character tag limit to 20 while hiding already-added tag suggestions, and improves web UI rendering efficiency.

### Added
- Live GitHub latest-release syncing in docs/site.js with a 15-minute sessionStorage cache and 4-second timeout so the site badge, download button, and package install commands stay current without manual edits.
- Shared normalizeTag() helper in web/static/common.js for consistent tag normalization across the wizard and editor.
- Reduced-transparency fallback in web/static/plexiglass.css for users who prefer less backdrop blur.

### Changed
- Polished all four themes (Moonlit, Lantern, Plexiglass, and Hyacinth) in both dark and light modes on docs/site.css to align with the 1.9.0 web themes and meet WCAG AA text contrast.
- Added keyboard navigation, clipboard failure feedback, image swap transitions, dynamic theme-color updates, and async image decoding on the product website.
- Raised the allowed character tag count from 8 to 20 across web/profiles.py, web/draft.py, web/static/create.js, web/static/editor.js, web/static/create.html, web/static/app.html, and web/static/locales/en.js.
- Filtered already-added tags out of the character creation and editing suggestion lists using cached normalized suggestions.
- Switched ProfileWriter._queue in web/profiles.py to collections.deque with a dedup set and simplified tag_counts() to collections.Counter.
- Moved progress and token meter bar updates in web/static/style.css and web/static/app.js from width transitions to GPU-friendly scaleX(--fill) transforms.
- Replaced inline admin panel styles in web/static/admin.js with reusable CSS classes in web/static/style.css.
- Added content-visibility auto to chat log lines, async decoding to avatar icons, interactive-widget resizes-content to the viewport meta tag, and defer to secondary scripts in web/static/app.html.
- Skipped the 300ms visual viewport polling interval when the browser supports virtualKeyboard or 100dvh, keeping the fallback for older Safari versions.
- Bumped VERSION, client/miso_remote.py, and docs/index.html to 1.9.1.

### Removed
- Removed unused note metadata from docs/site.js, the redundant eyebrow label and inline styles from docs/index.html, and dead header placement helpers from web/static/app.js.

### Known issues
- The 1.8.2 known issues still apply.

## 1.9.0 - 2026-12-20

This release refreshes the Moonlit, Lantern, and Plexiglass web themes and cuts background token usage on helper calls and cache-anchored solo chats.

### Changed
- Refreshed Moonlit in web/static/moon.css with quieter hairlines, readable dark and light contrast, themed scrollbars and selection, active sidebar plates, and restored bubble-opacity support.
- Refreshed Lantern in web/static/lantern.css while keeping Young Serif typography, sharp ledger corners, the ruled chat layout, and the amber lamp palette.
- Refreshed Plexiglass in web/static/plexiglass.css while keeping frosted glass panes, glowing orbs, asymmetric bubbles, and the actions sheet.
- Forwarded max_output_tokens through OpenAI-compatible backends via read_max_tokens in llm_backends.py.
- Disabled thinking and added output token caps on decision, director, dream, story bible, document import, off-screen, tension, and non-cached summary calls in rp_core.py.
- Added cycle-memoized stage-2 quenching on cache-anchored solo chats so older carry-over messages compress once per save cycle without breaking the cached prefix.
- Bumped VERSION, client/miso_remote.py, and docs/index.html to 1.9.0.

### Known issues
- The 1.8.2 known issues still apply.

## 1.8.5 - 2026-12-15

This release updates the GitHub Pages product site version and package examples to match the latest release, and bumps the server and terminal client to 1.8.5.

### Changed
- Updated the version badge and Debian and Fedora package install commands on docs/index.html to 1.8.5.
- Bumped VERSION and client/miso_remote.py to 1.8.5.

### Known issues
- The 1.8.2 known issues still apply.

## 1.8.4 - 2026-12-15

This release adds group chat member bonds and per-member voice isolation, tracks model quota cooldowns, splits lazy-loaded UI modules out of app.js, and refreshes the product page look previews.

### Added
- Group chat member bonds in web/bonds.py and SQLite group_bonds storage so each ordered pair of members tracks warmth and trust independently.
- Admin settings for group_relations_enabled and group_voice_enabled to toggle group bonds and keep each member's recent lines and Mind Palace distinct.
- Group bonds panel in the chat settings sheet and read-only group relations endpoint under character life routes.
- Model quota cooldown tracking in llm_backends.py so quota-blocked models pause until reset instead of failing repeatedly.
- Lazy-loaded web/static/bible.js, web/static/panels.js, and web/static/worlds.js modules.
- Interactive dark and light look preview screenshots in docs/screenshots/looks/ on the product page.

### Changed
- Extracted story bible, document import, check-ins, dreams, relationship admin, and worlds editors from web/static/app.js into lazy-loaded scripts.
- Terminal client client/miso_remote.py shows the last 4 messages when opening a group chat instead of 2.
- Product page docs/index.html and docs/site.css updated with the interactive look switcher.

### Fixed
- Guarded group proposal handling so solo-only proposals are not triggered across multiple group speakers.

### Known issues
- The 1.8.2 known issues still apply.

## 1.8.3 - 2026-12-14

This release aligns the web interface themes with the product page, fixes CSP-blocked look loading on initial paint, and updates the Plexiglass screenshots.

### Added
- External look-init.js loader script in all HTML pages so the saved theme stylesheet loads synchronously under script-src 'self'.
- Dark midnight mode and four-orb radial backdrop for the Plexiglass theme alongside its bright light mode.
- Support for the Chat bubble opacity slider in Plexiglass chat bubbles.

### Changed
- Plexiglass top bar, sidebar and composer now use translucent frosted glass over the ambient background instead of solid fills, with custom dropdown carets preserved on selects and high-contrast primary action pills.
- Moonlit radii and display tracking now match the product page, and Lantern light-mode lamp glow intensity is balanced to match.
- Refreshed the six Plexiglass desktop and phone screenshots in docs/screenshots/.

### Removed
- Inline look-loader script blocks in the HTML heads that were blocked by the server CSP.
- Forced light-mode lock on Plexiglass in theme-init.js and common.js.

### Fixed
- Primary button selector specificity in moon.css, lantern.css and plexiglass.css so buttons on /login, #sendBtn, icon buttons, and character cards style consistently.
- Muddy nested blur on Settings panels and missing focus rings on Plexiglass form inputs.

### Known issues
- The 1.8.2 known issues still apply.

## 1.8.2 - 2026-12-11

This release hardens uploads, backups and admin routes while making SQLite, streaming chat, quenching and the browser pages faster.

### Added
- Streaming chunked AES-GCM backup format (MISOBK2) that writes and reads backups on disk instead of holding multi-gigabyte copies in memory.
- Lightweight /healthz endpoint for container and proxy health checks.
- Secondary and partial indexes across the SQLite tables plus periodic cleanup of expired sessions.
- AbortController support in browser fetch and SSE helpers so voice hang-ups and fast chat switches cancel in-flight streams.

### Changed
- SQLite now defaults to WAL mode with per-thread connection reuse and foreign keys enabled, and batched queries replace per-user loops in admin tier and settings reads.
- Chat turn streaming now uses an async queue generator instead of blocking a worker thread per open stream, and GZip middleware skips SSE and binary media routes.
- OpenAI-compatible and OpenRouter clients now reuse pooled HTTP connections, and quench word and anchor checks update incrementally per message.
- Completed chat turns update message indices, turn tools and the context marker in place instead of wiping and re-fetching the whole log.
- Startup page fetches, history and branch reads, and mood and attitude reads run in parallel, home search is debounced and pre-indexed, hidden tabs pause unread polling, and English skips the DOM translation walk.
- Dockerfile now creates the miso user before copying code, checks /healthz and sets a 15-second graceful shutdown timeout, .dockerignore uses an allowlist, and web/requirements.txt references ../requirements.txt.

### Removed
- None.

### Fixed
- Scene image generation now validates the character name with _resolve_profile and enforces user caps on vision and scene endpoints.
- Backup restore now blocks Windows backslash paths, drive prefixes and traversal outside the target folder.
- Raw upload endpoints now stream with strict byte ceilings instead of buffering unbounded request bodies, and character renames evict the old cached slot.
- Admin webhook validation now rejects private, loopback and link-local hosts and disables redirects, and opencode model probing uses only the saved executable path.
- Non-atomic JSON, history, provider and memory writes now use unique temporary files so concurrent writes cannot collide or truncate files.
- Claude Code backend no longer sends the system prompt twice, drains stderr on a thread to avoid pipe deadlocks and terminates subprocesses on early stream close.
- Memory bank fallback saves no longer abort from a shadowed tail variable, OpenRouter and opencode provider prefixes are recognized consistently, chat search sorts by time before slicing, and local model listing uses a 10-second timeout.
- Desktop shell now waits for the backend process to exit on quit, validates exact URL origins and http or https schemes, line-buffers stderr errors and binds its loopback socket directly before handing it to uvicorn.
- Fixed timer, audio context, object URL and blocked-video gesture listener leaks in the browser scripts and capped inline markdown recursion depth.

### Known issues
- The 1.8.1 known issues still apply.

## 1.8.1 - 2026-12-10

The web routes are split into one module each, and the server can be installed from a deb or an rpm package.

### Added
- A module per API area under web/routes, with make_app installing each router from one shared context.
- A shared index reader and writer for novels, private groups and personas in web/jsonindex.py.
- Server packages, a build script and a packages workflow for a deb and an rpm on each release page.
- docs/PACKAGES.md with the install steps for both packages.

### Changed
- app.py now holds the app setup and shared helpers, and the route modules hold the endpoints.
- The signed in user, the admin page and the settings rows keep the same behaviour.
- Three module descriptions in Python files are comments now.

### Removed
- None.

### Fixed
- A comment in the minigame route no longer uses a long dash.

### Known issues
- The server packages have not been built or installed on this machine yet.
- The 1.8.0 known issues still apply.

## 1.8.0 - 2026-12-09

A server image, compose files and a GitHub workflow for publishing the image to ghcr.io. It also carries the 1.7.2, 1.7.3 and 1.7.4 changes, which were not published in those releases.

### Added
- A Dockerfile and two compose files for running the server in a container. State lives in /state, and the container runs as uid 10001.
- An https compose file that adds Caddy and turns the secure login cookie on.
- docs/DOCKER.md and a Docker section in README.md.
- A docker workflow that checks the image on a tag push, then publishes amd64 and arm64 to ghcr.io/wyn-cmd/miso-chat.
- MISO_STATE_DIR moves .env, the character folders and the settings files out of the code folder. MISO_TRUSTED_PROXIES names the proxies whose X-Forwarded-For the server trusts.
- A test for how the server picks the visitor address with and without a trusted proxy.

### Changed
- The 1.7.2 decision model and character birthdays, the 1.7.3 writer model and memory graph, and the 1.7.4 character-creation fixes are part of this release.

### Fixed
- Terminal client: /character-create can create a character with a colour, start one from scratch, and run inside a chat.

### Known issues
- The image has not been checked against real Docker or a public certificate. Confirm the recorded visitor address on real Docker too.
- The first package published to ghcr.io is private. Make it public in the package settings before telling users to pull it.
- The 1.7.2, 1.7.3 and 1.7.4 known issues still apply.

## 1.7.4 - 2026-11-20

Fixed:
- Terminal client: /character-create could not create any character. The server needs a hex colour and the wizard did not send one.
- The wizard's review screen has a Colour row (11). It starts from the card's own Colour line, or #808080, and is sent when the character is created.
- Terminal client: a character can be made from scratch with no file (option 4 in /character-create). The card, context, author's note and summary take several typed lines. Type \n for a new line, and an empty line ends the field. The wizard's fields take the arrow keys, Home and End, Backspace and Delete, and paste, as the chat does. The web wizard already had this under Start from scratch.
- Terminal client: /character-create works inside a chat. It was sent to the character as a message. A character made there opens straight away, and /help inside a chat lists the command.

Known issues:
- The wizard's draft option (1) needs a model key and is not checked end to end in this release.

## 1.7.3 - 2026-11-19

Added:
- Writer model (admin setting): runs the character profile and character-draft writers on a chosen model, such as opencode/beam-free. Empty keeps the Gemini list.
- Memory graph on the dream page: the character's memory bank facts, automatic palace entries, events and the links dreams wrote between them. Read only.
- opencode: a persistent local server is reused across calls and restarted if it stops, with the CLI as fallback. A model out of quota moves to the next free opencode model.
- opencode: background work (memory save, dreams, profile) runs on the chat's opencode model first, then other opencode models, before the Gemini chain.
- Terminal client: the time and request count line prints after the reply closes.

Changed:
- Automatic Mind Palace entries: 12 by default (was 10), and the limit can be set from 2 to 20 (was 1 to 10).
- The decision call runs on its own thread with a 35-second timeout (was 45). A model that does not answer counts as down, and the chat uses the keyword rules.
- An opencode reply attempt may wait up to 330 seconds without output before it is given up.
- The token bar shows the daily budget only.
- A failed memory save that writes the placeholder memory.md is logged as a warning.

Fixed:
- An emotion tag is always taken off the front of a reply, so no [[...]] shows, even when its word is not one of the character's emoticons.
- A partial emotion tag no longer shows in the web chat while a reply streams.
- The terminal client's prompt box face updates when the decision model sends an emotion.

Known issues:
- opencode streaming has not been checked against a live opencode server, because the free models were out of quota. If opencode sends whole replies only, chats on opencode show the reply at the end, as before.
- Group chats: the terminal prompt box shows no face for a group.
- The web chat stays busy until a decided emotion arrives.

## 1.7.2 - 2026-11-18

Added:
- Decision model (admin setting): picks each reply's emotion and the affection, trust and mood affinity steps, with a fallback to the keyword rules.
- Character birthdays and star signs, with a candle, confetti and a note on the birthday.
- Terminal client: emoticon in the prompt box, live update, and an ask-first self-update.
- opencode connector: runs the free opencode models through the local CLI with no sign-in. The prompt goes in an attached file, so long chats work on Windows too; failed models report the reason.

Changed:
- The emotion is decided after the reply and sent as its own event.
- /api/version reports the terminal client's SHA-256.

Known issues:
- Group chats show no face in the terminal prompt box.
- Decision calls have no timeout and are not counted against limits.

## 1.7.1 - 2026-11-15

Built on 1.7.0, keeping the DeepSeek prompt stable across the turns that used to break it: a regenerate, a Mind Palace budget drop, a tension change, and a band crossing. The terminal client is 1.7.1. The server adds no tables or columns.

### Added
- None.

### Changed
- **A regenerate sends the turn's own prompt**: `/redo`, `/regenerate` and the Regenerate button now re-send the system text, the palace, the notes and the history exactly as the replaced turn sent them, so the provider's cache still covers the whole prompt and only the new reply is billed. Before, the palace and the memory policy were rebuilt for the redo, which changed the system text and lost the cache for the entire history.
- **A DeepSeek chat no longer sends the energy and affinity bands**: the mood block keeps the emotion and its tone, and drops the band words. The bands sat in the cached system prompt, so every band crossing rewrote it and the provider billed the whole history behind it at the cache-miss rate. In a 100-message simulation this saves about 18,700 cache-miss tokens, taking the hit share from 88.5% to 93.0% and the peak-rate bill down by about 19%. Every other model keeps the bands, and the settings page still shows them.
- **The Mind Palace constants always reach the prompt**: the constants are taken from every entry that matched, not from what the entry budget kept, so a constant can no longer be pushed out on the turns a matched entry outranks it. That churn changed the system prompt and cost the history.
- **Open tensions sit at the end of the system prompt**, after the running summary and the author's note, instead of after the palace. A tension change now costs only what follows it.
- A regenerate no longer scores the message it is redoing against the memory policy a second time.

### Removed
- None.

### Fixed
- A chat whose Mind Palace budget dropped a constant entry no longer rewrites its system prompt from turn to turn.

### Known issues
- The DeepSeek cost estimate on the stats page is still an estimate from published rates, and this release's saving has not been checked against a DeepSeek bill.
- A tension change that arrives on its own, from a hand resolve in the chat page or a save whose model wrote no summary, still costs the history behind it. The tension block is the last thing in the system prompt, so there is nothing in front of it left to save.
- A DeepSeek chat's mood block is shorter than the one every other model gets, so the same character reads slightly less mood detail there.
- The 1.7.0 known issues still apply.

## 1.7.0 - 2026-11-15

Built on 1.6.3, which was never published, so this release carries its changes and 1.6.2's too. It moves the DeepSeek memory save onto the model that already holds the chat's prompt cache, and takes the rest of the background work off the DeepSeek key. The terminal client is 1.7.0. The server adds no tables or columns.

### Added
- None.

### Changed
- **A memory save runs on the chat's own model**: in a solo DeepSeek chat the save now goes to the model that answered last, because the prompt it just sent is still cached there. The save reuses that prefix instead of paying the cache-miss rate for the whole anchored history on deepseek-flash. A save over a 34,000-token history costs about $0.003 on deepseek-v4-pro at peak rates, or about $0.0005 when the chat itself runs on flash, against about $0.010 before.
- **Background work is back on the Gemini chain**: dreams, tension passes, the story bible, document imports, the off-screen director and the Mind Palace check in a DeepSeek or OpenRouter chat run on the fixed Gemini chain again, not on deepseek-flash. None of them sends a prompt the chat has just sent, so a DeepSeek call paid the miss rate for tokens no cache held.
- A save before a model switch runs where the history is already cached. Between two DeepSeek models it runs on the old model and reuses its cache; a switch into or out of DeepSeek keeps the compact plain save on the Gemini chain, which spends no DeepSeek cache-miss tokens.
- A chat that has history but no recorded model now saves before it moves to DeepSeek, so a chat from before 1.6.2 no longer sends its whole history to a cold cache.
- A memory save that falls back to a Gemini model sends the compact plain save, not the anchored history as text.

### Removed
- The deepseek-flash preference for background work, added in 1.6.2.
- The hold on a DeepSeek chat's dreams until the off-peak price window, which no longer applies now that a dream does not spend DeepSeek tokens.

### Fixed
- A DeepSeek switch from a chat with no recorded model no longer pays for the whole history at the cache-miss rate.

### Known issues
- The DeepSeek cost estimate on the stats page is still an estimate from published rates, and this release's saving has not been checked against a DeepSeek bill. The cache-hit and cache-miss columns come from the provider's own usage fields.
- A DeepSeek chat's memory save, dreams and other background work now count against the Gemini per-user caps, because they run on the Gemini chain. A DeepSeek account with a used-up Gemini cap has its background work stopped.
- A switch between two DeepSeek models spends one DeepSeek request on the save, on the model the chat is leaving.
- The 1.6.3 known issues still apply.

## 1.6.3 - 2026-11-13

Built on 1.6.2, adding OpenRouter as a model provider with free models only and a pool of keys, a memory save when a chat switches models, and a new model picker order. 1.6.2 was never published, so this release carries its changes too. The terminal client is 1.6.3. The server adds no tables or columns.

### Added
- **OpenRouter provider**: an admin switch and key box under Model providers. Every OpenRouter model that costs nothing for both prompt and reply, and returns text only, appears in the picker as `openrouter:<id>`. The list is fetched from OpenRouter and refreshed every 15 minutes, so new free models appear without an update.
- **OpenRouter key pool**: the key box takes one key per line. When a key reaches its daily limit the next key takes over, and the first key is tried again after the limit resets at midnight UTC. A per-minute limit parks a key for a minute, and a rejected or out-of-credit key for an hour.
- **Save before a model switch**: when a solo chat's first model differs from the one it used on its last message, the chat is saved before the next message goes out. The prompt on DeepSeek then starts from the summary and the last four messages, not the whole history. The save runs on the Gemini chain as plain text.
- **OpenRouter in tiers**: OpenRouter is a provider tick on the Tiers page, on by default for the free tier.

### Changed
- The model picker and fallback order is Gemini 3.8 Flash, Gemini 3.5 Flash Lite, Gemma 4 31B, then Gemini 3.1 Flash Lite. Memory saves use the same order.
- Memory saves, dreams and other background work in an OpenRouter chat run on the Gemini chain, not on the free model.
- A reasoning level is sent to an OpenRouter model only when thinking is on.

### Fixed
- None.

### Known issues
- Free OpenRouter models have low request limits and the provider may log prompts. Using several free keys to pass a daily limit may break OpenRouter's terms; check them first.
- OpenRouter replies, streaming and reasoning output have not been tried against a live key in this release.
- A chat from before this release has no recorded model, so a switch made before its first message on 1.6.3 does not trigger a save.
- Gemini and Gemma chats keep their sliding window after a save, so the saving is on a switch to DeepSeek.
- The 1.6.2 known issues still apply.

## 1.6.2 - 2026-11-13

Built on 1.6.1, adding DeepSeek prompt caching for solo and group chats, DeepSeek-specific request limits, a regenerate command in the terminal client, and the emotion pictures and agentic mode work. The terminal client is 1.6.2. The server adds no tables or columns; the new settings take their defaults until an admin changes them.

### Added
- **Agentic mode**: a switch on a character's edit page that lets it use tools. It is the home for tool-based features, with the emotion pictures as the first of them.
- **Emotion pictures**: with agentic mode and emotions on, the model sets one emotion per reply through a tool, and the chat shows that emotion's picture beside the speaker's name. The creator uploads a picture for each of seven emotions on the character's edit page; an emotion without a picture shows a small emoticon instead.
- **Emotions in group chats**: each member's reply carries its own emotion, so a member with emotion pictures shows the matching one beside its name, and a member with only a picture shows that picture with an emoticon.
- **Emotions in novels**: the narrator tags each spoken line from a cast member with emotion pictures, and the chat draws that line with the member's face and name inline, leaving the narration as prose.
- **Regenerate in the terminal client**: `/redo` or `/regenerate` writes a new reply to the last message, and the old reply is kept as an alternative.
- **DeepSeek admin settings**: three new limits, for DeepSeek calls per user per day (500), for all users per day (1000) and per minute (120).
- **Budget estimate on the context marker**: on a DeepSeek chat the marker adds a line with the next prompt's budget tokens, counting cached tokens at a tenth.
- **Relationship in the terminal client**: `/relationship` shows the level, affection, trust and relationship type with the open character, using the same figures as the settings page.

### Changed
- A solo chat on DeepSeek keeps its history from the last memory save, so the prompt stays the same between saves and the provider can reuse it.
- A solo chat on DeepSeek saves its memory every 30 turns, and each refresh reads the last 60 messages.
- The group director on DeepSeek reads the same history from the last save point, so its two picks share it.
- On DeepSeek, a cached prompt token counts a tenth against the token budget; the input, cached and output counts on the stats page are unchanged.
- The rolling window length setting is hidden on a DeepSeek model; the stored value is kept and applies again when the model changes.
- Accounts on a DeepSeek model get 10 requests a second and 900 a minute; other accounts keep 30 and 600.
- DeepSeek calls have their own minute budget of 120, separate from the 25 shared by Gemini and the other providers.
- DeepSeek calls are counted against their own daily caps, per user and for all users; Gemini caps count only Gemini and the other providers.
- An admin's per-account daily cap applies to each provider separately.
- The mind palace's constant entries and the open tensions of a solo chat sit in the cached system prompt, not in each turn's notes.
- The request count on the usage line shows the figure for the account's current provider.

### Fixed
- A DeepSeek group director no longer shifts its history window on every pick, so the provider's cache can reuse most of it.

### Known issues
- The DeepSeek cache figures come from a simulation; they have not been checked against live DeepSeek billing or the provider's cache.
- The 0.1 weight for cached tokens in the budget differs from the published rates in the stats page's cost estimate, which still uses those rates.
- Memory saves, dreams and check-ins still count DeepSeek calls against the Gemini per-user cap of 100, so a heavy DeepSeek user can stop background work.
- A DeepSeek account that falls back to Gemini has those calls counted against the Gemini limits.
- The desktop installers for 1.6.2 are built from the release tag by the build workflow, not from this folder.

## 1.6.1 - 2026-11-05

Built on 1.6.0, adding prepaid credits, voice calls and the Plexiglass look, mini-games, a desktop package for Windows, macOS and Linux, and backgrounds and theme music for novels and group chats. The terminal client is 1.6.1. The server adds two tables, one column and one setting on first start.

### Added
- **Novel backgrounds and theme music**: a novel can have a background picture behind its chat and up to three theme tracks, chosen on its edit page. The background is picked at random from the novel's own pictures like a character's, and the music plays while the novel is open.
- **Group chat theme music**: a group chat keeps up to three tracks too, set on its edit page, and plays them while it is open. Groups had backgrounds already; this gives them the same music a character has.
- **Desktop MSI and updates**: the Windows build also makes an MSI for a native install, and the packaged app checks this repository's releases for a newer stable version, downloads it in the background and installs it on restart or close. Beta versions are never offered. A published release now builds Windows, macOS and Linux packages and attaches them, with the update files, to that release.
- **Desktop app**: a small Electron shell starts the local server and shows it in its own window, packaged for Windows, macOS and Linux with PyInstaller and electron-builder. A GitHub workflow builds all three on three runners, because the server bundle cannot be cross-compiled. The desktop app keeps its database, its sealing key and its character folders in the per-user application folder instead of the project folder, and closing the window stops the server.
- **Mini-games**: a dice button beside the settings button opens a near-fullscreen picker of small games to play with the open character. Three games ship built in: Memory Match, Word Guess and Dice Duel. Games run in a sandboxed frame, so a game file is just a script with no access to the account, the page or the network.
- **Games in the chat**: each finished game is capped by play limits, moves the character's mood and relationship numbers when those systems are on, and writes one narrator line into the chat. A game can also ask the character for a short in-character line mid-game, which is recorded in the chat as the character speaking.
- **Game progress**: a game can save its state per character, so closing and reopening resumes where you left off.
- **Game API and template**: an admin section turns the feature on or off, switches individual games on, and imports a new game file. The header line names the game; the code never runs on the server. A downloadable template documents the whole API.

### Changed
- The mood and relationship level of the open character show in the game picker while a game runs.

### Fixed
- Coloured message bubbles in the light theme now use dark text on pale tints. The label and text follow the washed bubble background, which is very light for pale speaker colours, instead of the raw colour, and both repaint when the theme or the bubble-opacity slider changes.

## 1.6.1-beta-1 - 2026-11-02

A beta built on 1.6.0-beta-5, adding a voice call mode for talking to a character and replacing the Dusk look with Plexiglass. The terminal client is 1.6.1-beta-1. The server creates no new tables on first start.

### Added
- **Voice calls**: a Call button beside the settings button opens a hands-free voice call with a solo character. The browser records speech, the server transcribes it through the configured speech server, the character answers in the normal chat with a call-only instruction, and the reply is read back with only the lines inside quotation marks.
- **Call overlay**: live transcript of both sides, a mute button, an end button, an Escape shortcut, and a timer.
- **Call speed bars**: three bars beside the call timer show the turnaround from the end of speech to the first reply clip. More than two seconds drops to two bars, more than five seconds drops to one bar in red.
- **Chat actions sheet (Plexiglass)**: one "..." button at the right edge of the chat bar opens a bottom sheet with Tree, Undo, Roll, Select and the name badge toggle, so the bar stays clear.

### Changed
- **Plexiglass look**: the fourth look is now Plexiglass instead of Dusk. Surfaces are translucent frosted panes with a warp of rounded glass highlights instead of solid borders, and a saved Dusk choice moves to it.
- Character names on messages are a size smaller and the name badge pill is tighter, so long names fit on one line in every look.
- Calls read the reply as it streams: speech starts on the first complete quoted line, and the rest follows while the model is still writing.
- The silence window that ends a voice turn is shorter, and the speech server conversion no longer probes the file first, so a turn reaches the model sooner.
- Voice activity detection in the browser only sends a recording when real speech was heard, so silence and clicks are dropped instead of being transcribed.
- The speech server is no longer sent narration: only the spoken lines reach text-to-speech.

### Fixed
- Call recordings are converted with ffmpeg to 16 kHz mono WAV before transcription, with a size and length guard.

## 1.6.0-beta-5 - 2026-10-30

A beta built on 1.6.0-beta-4, adding optional server speech for reading replies aloud, a switch that turns background music off entirely and a custom dropdown caret for every look. The terminal client is 1.6.0-beta-5. The server creates no new tables on first start.

### Added
- **Server speech**: a local speech server (llama.cpp with an audio model, or an OpenAI-compatible speech endpoint) can read replies aloud with a character's voice or an account's voice profile. Character authors set a default voice, a language and an optional reference clip; the voice and language work without a clip, a Preview voice button plays the result, and accounts keep their own profiles and choose one per character. The admin form can ask the server for its model ids and offer them in the Model box. Speech runs only on the server: with it off, replies stay silent, and quoted-dialogue-only reading is a switch.
- **Disable background music**: a switch in Settings, Voice & audio, under Background music turns theme music off entirely, stops whatever is playing and greys out the volume and fade controls. The choice is kept in the browser.

### Changed
- Dropdown menus take each look's own paper, ink and accent, with a caret drawn from the text colour, instead of the browser's grey arrow or menu. This covers the plain Hyacinth look and Moonlit, Lantern and Dusk.
- A message's controls share one row: Edit, Branch, the speaker and the timestamp sit together, so a reply with speech takes two fewer lines.

### Fixed
- Speech audio can play in the browser: the page policy now allows blob media, which the player uses for the WAV the server returns.
- Long replies are read to the end: text over about 1,200 characters is split at sentence breaks and the audio is joined, so the speech model no longer fails on a full reply.

## 1.6.0-beta-4 - 2026-10-30

A beta built on 1.6.0, adding prepaid credits, a sign-in and upload hardening pass and a rate-limit fix. The terminal client is 1.6.0-beta-4. The server adds two tables, one column and one setting on first start.

### Added
- **Prepaid credits (MCC)**: each account has a token balance. When a tier's daily, weekly or monthly request quota is used up, the next request draws one credit from the balance instead of stopping, until the balance is empty.
- **Balance page** at `/balance`: shows the tier and balance and sends a top-up request for a token count and a price in MCC. It opens from Settings and carries the usual top bar.
- **Admin credit requests**: pending top-ups are reviewed on the balance page and approved or rejected there. An "approve automatically" switch skips the review, and each approval credits the account once.
- **Audit log**: a hash-chained record of sign-ins, locks, admin actions and credit changes, kept in the database.
- **Upload scanning hook**: ClamAV is used when it is installed, before a portrait, background, music track or imported zip is stored.

### Changed
- **Passwords**: a new password needs at least 12 characters and includes a letter and a digit. Common passwords, repeated characters and the username are refused.
- **Request rate limit**: 30 requests a second or 600 a minute per account and address. A burst gets a short cooldown with `Retry-After`, not a permanent block, and icon and background requests are exempt.
- **Request checks**: state-changing requests must come from the same origin, and sign-in bodies and page JSON have a size limit.

### Fixed
- Character icons and backgrounds were re-downloaded on every page load because a security header overrode their cache header; they now cache for five minutes.
- The rate limiter could permanently block an account and its sign-in when a character grid loaded quickly. The permanent block is gone and an admin no longer has to unlock it.
- A credit top-up returned a bad request when the balance page sent one, and an approved request could be credited twice. Both are fixed.

## 1.6.0 - 2026-10-30

A release built on 1.5.2, carrying the off-screen life, author's notes, dream bubble viewer, reasoning levels, relationship speed, the Story Bible, document import, a character wizard, Mind Palace checks, core memory, theme music and the Lantern look. The terminal client is 1.6.0.

### Added
- **Lantern look**: an editorial reading room, a warm soot ground with an amber lamp, squared corners, a serif chat and ruled lines instead of bubbles, washi paper in the light theme.

### Removed
- **Soft Shadows look**: the reading view is gone. A browser with it saved falls back to Moonlit, and any character whose background was one of its default images falls back to the look's own default set.

### Added
- **Character wizard** at `/create/character`: nine steps with slide transitions and help text. Drafts are kept in the browser per account, so a half-finished character survives a reload. The leave warning appears only when text has not yet been saved.
- **Mind Palace check**: a dialog from the Mind Palace window that lists orphaned entries (no hit in the last 200 messages and none in 14 days), over-firing entries (keys in at least half of the last 50 messages) and possible dead references (capitalised names that appear nowhere else in the lore). Entries can be marked core memory, turned off or deleted.
- **Core memory**: a core entry is exempt from the Mind Palace check's orphan flag and from automatic forgetting.
- **Theme music** for characters: up to three tracks, played in the character's chat and while its card is open.
- **Theme music** for accounts: up to three tracks, played while the account's profile page is open.
- Theme music fades in on start, fades out before a switch, and fades out when the reader leaves. A button in the corner mutes it, and the choice is remembered in the browser.
- Uploaded tracks that are already a browser format at 160 kbps or lower are kept as they are. Other tracks are converted to Opus at 160 kbps, with an AAC copy at 192 kbps for Safari.

### Changed
- The wizard's draft autosave waits 500 ms after the last change, up from 400 ms.
- The character editor no longer contains the creation-only draft and import controls. Creating a character happens in the wizard.
- The relationship line on character cards and in the chat shows only the descriptors, for example "Easy company · Open · Fond", without the words "trust" and "affection".
- The (i) button on gallery cards is a true circle with the letter centred.

### Known issues
- Theme music is not played in group chats or novels.
- Closing the browser tab stops the music at once, without a fade.
- The Mind Palace check's dead-reference flag is a guess from capital letters and can flag names that are not references.

## 1.6.0-beta-3 - 2026-10-29

A beta built on 1.6.0-beta-2. The terminal client is 1.6.0-beta-3.

### Added
- **Story Bible** (click a character's icon or name in the chat): a wiki page of the story so far, with an overview, the characters met, places visited, items acquired, open questions and key events. It is read-only and rebuilt from everything the character remembers -- the memory bank, pinned facts, Mind Palace entries, the running summary, story threads and recorded events -- plus the first and last 30 messages of the chat.
- **Rebuild with dreams**: an account switch on the bible page. When it is on, the bible is rebuilt after every dream, from the memories the dream just tidied. With no dreams scheduled for the character, or the switch off, the page's Regenerate button rebuilds the bible by hand. A dream-night rebuild counts against the server's dream cap; a manual rebuild counts as the reader's own requests.
- **Build memory from a document** (Memory panel and the bible page): upload a backstory, novel excerpt or setting document (text, Markdown, Word, PDF, or a picture to OCR) and the server mines it once into candidate Mind Palace entries and short memory-bank facts for review. Nothing is saved until entries are picked on the page; picked palace entries join Mind Palace as the reader's own entries, never scored or dream-dropped, and picked facts become memory bank lines under their section.

## 1.6.0-beta-2 - 2026-10-29

A refinement beta built on 1.6.0-beta-1. The terminal client is 1.6.0-beta-2.

### Added
- **Relationship speed sliders** (character editor): trust and affection are set with sliders from 1.00 to 6.00 in steps of 0.01, with an exact number field beside each slider.
- **Auto-save**: an existing character's relationship speed saves as the slider is moved, with a short debounce, without needing the character form's Save button. A new character keeps the values until it is created.
- **Relationship type tag**: the character's relationship type is now the first tag on the home card and in the character card pop-up.
- **Relationship filters** (home page): filter characters by relationship type, trust category or affection category, alone or together with the existing tag filter.

### Changed
- The default trust speed is 3.00 and the default affection speed is 2.00. A character with no saved relationship file therefore reads Open and Fond, which is Easy company.
- The relationship type for Cautious and Devoted is now Tsundere, and the type for Heart of gold and Fond is now Heart of gold.
- Relationship values are stored to two decimal places. Older whole-number files are read as their decimal value.

## 1.6.0-beta-1 - 2026-10-29

A first beta of off-screen life, author's notes and a settings tidy-up, built on 1.5.2. The terminal client is 1.6.0-beta-1. The server's data layout adds two columns and one table, which are created on first start.

### Added
- **Off-screen life** (Settings, Story & memory, Off-screen life; a quick switch in Character): a daily director writes one or two short moments about what a character did between sessions, and sometimes a twist card. The newest moments join the prompt near the end. Nothing runs until an admin turns it on for the server and the chat turns it on too. Write now asks for a pass on demand. The calls count against the server's off-screen daily cap, not the user's requests or tokens. Characters only.
- **Author's note** (character editor): an optional `author_note.md`, up to 4,000 characters, sent near the end of every prompt and kept separate from the card, so an admin can steer pacing or tone without rewriting the character. It travels in the character export and import zips.
- **See what it dreamed** (Dreams panel): the last dream's work shown as draggable bubbles, one per learned, corrected, forgotten, linked or dropped memory, event, change of outlook or note. Click a bubble to read the full line.
- **Check-in and dream frequency**: a character can send check-ins and dream every 1, 2, 3 or 7 days. The server's dream interval acts as a floor, so a character set to 2 days still waits when the server is on 3.
- **Admin settings** for the off-screen switch and the server's daily off-screen call cap, next to the dream limit.
- **Reasoning levels** (Model & thinking): when thinking is on, a level picker appears beside the switch. Free and lite get low, standard gets low or medium, and pro gets low, medium or high. DeepSeek stays on low unless the account is pro or has no tier. Gemini models use their own low, medium and high thinking levels; DeepSeek sends the same level as its reasoning effort.
- **Relationship speed** (character editor): a creator sets trust and affection speed on a scale of 1 to 6, where 2 is the normal rate, 1 is half and 6 is five times. Positive changes are scaled; unkindness and trust decay are not. Users see only the category, never the number: Cautious, Open, Trusting or Heart of gold for trust; Fond, Attached, Devoted or Soulmate for affection. The pair gives one of sixteen relationship types, such as Hard to get for Cautious and Fond or Destined lover for Open and Soulmate, shown in Settings, Relationship and on the character card.

### Changed
- **Settings**: a Memory panel now holds the memory bank, pinned facts, memory retention, Mind Palace and dreams. Pinned facts no longer has its own card. Quench long chats moved to Chat history. Story & memory links Worlds, Memory and Off-screen life, and the Relationship card now holds both mood and relationship.
- **Mood and affection** move more slowly: an exchange adds about a third as much affinity, fading starts after seven days apart and costs half a point a day, and a cuddle, a rest or a sleep in the chat restores a little energy.
- **Relationship** scores cool down over nine exchanges instead of three, and trust starts to ease after five exchanges without a bonding event.
- **Chat scrolling** follows new text only while the reader is at the bottom, so scrolling back through history is not interrupted. The reply reveal repaints a few times a second rather than on every frame.
- **Animated backgrounds** can now be up to 100 MB. An animated GIF, WebP or APNG from a character, group or account background is stored exactly as uploaded and served with its own type, so it keeps moving. Still pictures stay at 10 MB and are still downsized to PNG. Nothing is re-encoded, so the loop is kept exactly as uploaded.
- Markdown emphasis, date formatting and card art cost less on long chats and home pages. Card art cycles only while a card is on screen.
- The model picker keeps a saved model that the current tier no longer lists, instead of resetting.
- A new message refreshes the sidebar only when this chat's place there can change.

### Fixed
- Escape no longer closes the settings sheet while a dialog is open.
- A dream record now keeps items for the bubble view, including dropped palace entries, events, changes of outlook and the note.
- The character export and import zips carry the author's note.

### Known issues
- Beta: the off-screen director can write generic moments on chats with little history.
- Off-screen passes spend model calls outside any user's budget, so set the server cap to what you are willing to spend.
- Groups and novels have no off-screen life.

## 1.5.2 - 2026-10-28

A read-aloud, search and settings cleanup release, built on 1.5.1. The server's endpoints and data layout are the same as 1.5.1, and the terminal client is 1.5.2 with the same code.

### Added
- **Read aloud** (chat and Settings, Voice & audio): a speaker button under each character reply reads it with the browser's speech synthesis. The browser remembers a voice, rate, pitch and volume, and a different voice for each character or group. Auto-read is off by default.
- **Voice & audio settings**: the panel lists the voices installed in the browser, keeps a saved voice when it is unavailable, and shows a status line when speech is unsupported or has no voices. Test and stop buttons are included.
- **Scenario library** (Settings, Scenarios): each account keeps its own opening messages for chats, with three to start from. A new chat can offer one chosen scenario, one at random, or none; the opening appears in the chat window with a Start button and is only sent when pressed.
- **Global search** (sidebar): searches characters, worlds, Mind Palace entries and saved chats. A result opens the chat or the settings panel that owns the match.
- **Peak and off-peak pricing** for the DeepSeek cost estimate. Each call is priced by the hour its answer finished, at the published peak rates in peak hours (01:00-04:00 and 06:00-10:00 UTC, Monday to Friday) and at the off-peak rates, half of them, the rest of the time. The stats table adds a Peak tokens column.

### Changed
- **Default creativity** is now 0.95 for both one-to-one chats and groups. Per-character and per-group settings still override it, and the Default button clears them.
- **Settings** now has one Story & memory card for Worlds, Mind Palace and Dreams, in place of three separate cards. Each subpanel returns to Story & memory.
- **Command help** now lists the commands that work in the web chat and notes that `/verbose`, `/exit`, `/quit` and `/quit-clear` are terminal-only. `/exit` no longer claims to close the web chat.
- The settings grid keeps its 12 cards in four rows of three on desktop after the new Voice & audio card and the Story & memory merge.
- The DeepSeek rate table holds the published peak and off-peak rates for both currencies; the old table was stale and priced every hour at one rate. An older single-tier `deepseek_prices` override is read as the peak tier, with the off-peak tier at half of it. Chinese public holidays are treated as weekdays, so calls then can be priced high.

### Removed
- The separate Worlds, Mind Palace and Dreams cards from the settings grid. Their panels are still available under Story & memory.

### Fixed
- `/help` and other command notices no longer disappear when the command reloads the chat history.
- `/undo` now reloads the chat and then shows its command notice.
- The engine initialises the event memory switch again; a comment had swallowed the line that set it, so an engine created outside the web app had no switch to read.
- The tests folder holds automated tests for the token and request limits, window math, clipping, quenching and the sanitisation scans.

### Known issues
- Read aloud depends on the voices installed in the browser or operating system. The server does not send audio, and a browser with no voices shows a status message instead.

## 1.5.1 - 2026-10-27

A look, icon and speed release, built on 1.5.0. The server's endpoints and data layout are the same as 1.5.0, and the terminal client is 1.5.1 with the same code.

### Added
- **Scenario library** (Settings, Scenarios): each account keeps its own opening messages for chats, with three to start from. A new chat can offer one chosen scenario, one at random, or none; the opening appears in the chat window with a Start button and is only sent when pressed.
- **Dusk look** (Settings, Appearance, Theme): a slate ground with warm bone text and a periwinkle accent, with a light variant for the day.
- **Video backgrounds**: an MP4 or MOV background for a character or account is converted to WebM and MP4 with no audio, and a poster frame is kept for the first paint and for reduced motion. The page offers both files, so a phone that cannot play VP9 uses the MP4. The blur and dimming are applied once, on the server. This needs ffmpeg and ffprobe on the server; without them a video upload is refused with a message.
- **GIF backgrounds**: a character, group or account background can be a GIF, up to 10 MB. An animated one is stored as uploaded and keeps moving; a still one is saved as PNG like any other picture.
- **Account profile pictures and backgrounds**: each account can set a picture and a background, from its profile page.
- **Animated GIF pictures** stay animated. They are stored as uploaded and served as image/gif, so a browser shows every frame.
- **Background circles**: a character with no pictures shows drifting circles behind the chat. Each home card without pictures has its own set. Each circle has its own pace and start point. When mood and attitude are on, the circles warm with affection and turn greener with energy.
- **App icon**: a panda in the Moonlit colours, used for the browser tab, the home-screen icon and the page header.

### Changed
- Picture backgrounds are saved as PNG. Pictures saved before this release stay JPEG and are still read.
- The colour look (sepia, saturation and dimming) is applied once, when a picture or video is saved. The page applies only the contrast step.
- In light mode, card and chat pictures and videos are shown with no shade over them.
- Background videos play only while they are on screen and the tab is visible. They pause otherwise, and profile videos pause with the tab. A browser that refuses to start one at first, which an iPhone in Low Power Mode does even for a muted video, is asked again on the first touch or click.
- A background video saved before this release has no MP4 copy yet. Its MP4 is made from the stored WebM the first time a browser asks for it, and kept from then on.
- The header background is solid, not blurred.
- The Classic look's background glow is a fixed layer behind the page, so it is not repainted on every scroll.
- Scripts and styles from `/static/` are sent gzip-compressed. Chat replies are not compressed, so they still stream as they are written.
- The character list is kept until a character, group or persona file changes, so the pages do not reread every folder on each request.
- The keyboard-fit check runs only while the message box has focus.
- Video backgrounds, picture backgrounds and profile backgrounds are not re-processed. A background saved before this release keeps its old file: its colour look and blur are not applied, so it shows as it is. Upload it again to get the new look.
- The manifest's theme colours match the Moonlit ground.

### Removed
- The Spore look. A browser that had chosen Spore now gets Moonlit.
- The three Spore default background pictures.
- The Spore screenshots from `docs/screenshots`.

### Known issues
- A long chat reply re-renders the whole message on each frame while it streams. This is unchanged from 1.5.0.

## 1.5.0 - 2026-10-26

A feature and visual release. It adds worlds for stories, novels, narrative tension and a second reading look. It keeps long chats cheaper to run without losing the thread, through clipping and quenching that work with the provider's prompt cache. It also hardens sign-in for internet-facing use. The server's endpoints and data layout are the same as 1.4.1, so chats, characters, accounts and the switches from 1.4.1 carry over. Everyone is signed out once, because the login cookie has a new name, and the terminal client must be the 1.5.0 file.

### Added
- **Worlds** (Settings, Worlds): up to 20 per account, each with a summary and seven sections: locations, magic systems, rules, civilisations, factions, technology and other details. A chat or novel uses its own world, the account default, or none.
- **Token counts for worlds**: each entry and section shows its estimated tokens while you write. A save over a limit is refused with a message that names the entry or section.
- **World formatting**: bullets and `[NEW]` tags are removed on save, and numbers are kept, so numbered rules stay citable.
- **Novels**: a narrator tells a story for a cast of solo characters, in one world or none. Each novel has its own chat, memory and tensions, visible only to its owner.
- **Narrative tensions**: open story threads stay in the prompt until the story resolves them. A chat chooses whether they are read on the nightly dream, on each memory save, or not at all.
- **Maker page**: creates novels and group chats, with a quick form for a new world.
- **Soft Shadows look**: a reading view that sets the chat as a written page. Every control stays where it was.
- **Clipping** (Settings, Chat history, on by default): older messages are cut to about 550 characters, at a word break where one is near.
- **Next-prompt marker**: shows the estimated prompt size, the part the provider can reuse from its cache, the new part, and the tokens saved by quenching and clipping.
- **Password checks**: common passwords, passwords equal to the username, and runs of one or two characters are refused wherever a password is set or changed.

### Changed
- Moonlit is the default look. Soft Shadows, Spore (1.5.0) and Hyacinth (1.4.1) are the other choices under Settings, Appearance, Theme. The reading look was called Folio while it was in testing; its saved choices still apply.
- The default backgrounds are a set per look (`moon`, `folio`, `spore` and `classic`) in place of the old default images.
- The chat window is at least the size set under Chat history (25 messages for a 1:1 chat, 40 for a group) and up to nine messages more. Its start moves in ten-message steps, which line up with the clip boundary, so the same history stays cached for ten turns at a time.
- The running summary covers each message as it is clipped, and reads each one to 550 characters. Before, it covered only messages that had left the window, and read them to 300 characters.
- Quenching's second stage works only on messages older than the clip boundary, and its result is kept until those messages change. It is on by default in group chats for an account that has never set it. An explicit off applies everywhere.
- The memory bank refreshes every 20 messages, up from 18.
- A group runs at most two extra replies a turn after the director's picks, down from four. A group with one member skips the director, since the choice is forced.
- Group replies no longer repeat the user's line, which is already the newest message each member reads. Each member's card, note and examples now come in the message after the shared history, and every member shares one system text, so the history can be reused across members. This changes how members are prompted, so check a few group replies after updating.
- The director reads each member as one line of its card, and no longer reads the memory snippet. It reads the last 20 messages for the first pick and the last 8 for the next speaker, and the recalled material comes after the history.
- Sign-in cookies are named `__Host-rp_session` when served over HTTPS, so no other subdomain can set or replace them. A sign-in request that does not say whether to remember the device gets a session cookie, not a 30-day one. The sign-in page's own checkbox is unchanged.
- The terminal client is 1.5.0.

### Security
- A fresh install no longer creates `admin` with the password `admin`. It generates a random one-time password and prints it once to the server log. Sign in with it and change it.
- Sign-in hardening for internet-facing use. Throttle records for quiet names and addresses are removed after 30 days, and each table is capped at 50,000 rows, so random names cannot grow the database. At most four password checks run at once. A request body is limited as it arrives, not only when it declares its length. A password change no longer blocks the server while the current password is checked.
- Over HTTPS the server sends a one-year Strict-Transport-Security header, X-Frame-Options DENY, and a Permissions-Policy that turns off camera, microphone, geolocation and payment, which the app does not use.

### Fixed
- Signing out with no session cookie, such as an expired one, returns a normal response rather than a server error.
- Clipped messages are covered by the running summary and the episodes. Before, a message was not summarised until it had left the window, so its detail was missing from the summary while it stayed in the window.
- A group member's reply no longer repeats the user's message.
- Worlds: an entry or section over its limit is refused with a message, not cut silently.
- Unused prompt text and a helper were removed from the server code.

### Notes
- The theme choice, the highlight colour and the light or dark setting are kept per browser, not per account.
- Known: at 1440 px the gallery fits four 242 px columns, which leaves about 96 px for the text inside each card, so long headlines wrap one word per line and the cards grow tall. The grid width is the app's existing rule, and 1.4.1 has the same effect.
- Prompt-cache hits depend on the provider. The app counts what the provider reports, so the stats page shows the real cached share.

## 1.4.1 - 2026-10-25

A feature release on the 1.4 line. It adds mood and relationship state, a memory graph written by dreams, group Mind Palace entries and group auto-reply, example messages on the character card, deleting messages from a chat, and two opt-in ways to spend fewer tokens. Every new switch starts off. Back up before updating, and take the 1.4.1 terminal client. See UPDATE.txt.

### Added
- Mood. A solo chat can now carry energy, affinity and an emotion that moves between calm, warm, tired and lonely, with margins on the way back so it does not flicker. Energy only falls once one unbroken stretch of talk passes the lite allowance, and it returns only in silence, so free and lite accounts are never left exhausted. Off by default (admin switch), and off means the block is not drawn and no model call is made.
- Relationship. Affection and trust run from 0 to 100 across five levels, from stranger to married. They move on bonding events with a three-exchange cooldown and a cap of six a turn, and ease back after a long stretch without one, counted in exchanges rather than in time. Married comes only from a proposal at partner level. Off by default (admin switch).
- Bars instead of bare numbers. Mood and relationship are drawn as progress bars with the value beside them, and the same bars carry the Memory retention report.
- Admin editing of those values. An admin can set energy, affinity and the emotion, and affection and trust, by hand from the chat's settings, for their own account's row. Any other account gets 403 from the server, not just a hidden control.
- Event memory graph. The nightly dream now also writes dated events, each with an actor, what happened, the belief it left and its consequence, plus a small set of evolving lines that change as the chat does. Later turns recall the events whose words overlap the newest messages. Capped at 200 events and 12 evolving lines. Off by default (admin switch).
- Group Mind Palace. A group chat now has its own palace per account, and matched entries reach every member's reply and the director.
- Group auto-reply. After the director picks the first speakers, each reply may draw one more speaker, up to four extra replies a turn, and no member gives more than two in a row. Always on for group chats; there is no per-group switch.
- Example messages. The character editor has a section for up to 12 exchanges showing how the character speaks, each with a sample user line and the character's reply. The block sits directly after the card in the system prompt, is never sent as chat history, and is capped at 6000 characters so it cannot crowd the card. It is carried in character export and import, and a SillyTavern card's example dialogue is read into the section instead of staying in the card text.
- Deleting messages. A trash button beside Regenerate removes the last message, and Select turns on pick mode, which puts a checkbox on every message and a bar with All, None, Delete N and Cancel. Deleting shifts the running summary and the episodes back to the first removed message, so later messages are reread under the right position. Up to 500 messages at a time. Undo still removes a whole turn.
- Near-lossless token quenching, a per-account preference in Settings, Account, off by default. Two stages: the existing safe-word and whitespace stripping runs first, then an entropy pass removes the least informative sentences from the older part of the history only. The newest four messages, every message the account wrote, and every sentence carrying a figure, a proper noun or a quotation are left whole. A removal is accepted only while at least 92 percent of the window's distinct content words survive and no more than 35 percent of its characters are gone, so the pass stops before the text degrades. The context marker reports how much it saved. Near-lossless, not lossless: wording is bounded, meaning is not proven.
- Learned memory retention, an admin switch, off by default. Memories the character wrote for itself, meaning automatic Mind Palace entries and episodes, are scored by what happened afterwards: a correction counts against them, appreciation and continued conversation count for them. A memory that keeps failing to help decays faster than one that keeps helping. Rows drop after two retrievals below the floor, or when never retrieved within 24 turns. Entries the user wrote are never scored, weighted or dropped, and a learned score can only demote a memory, never outrank something the user wrote. The settings page shows the top items as bars.

### Changed
- The history window now starts on multiples of eight messages instead of sliding one message at a time, so the prefix repeats for several turns and the provider's prompt cache can reuse it. The window is therefore 25 to 32 messages, not exactly 25.
- The prompt is ordered from least to most often changed: character card, example messages, instructions, reply length, persona, context, pinned facts, memory bank, summary. Mood, relationship, palace, episode and event notes are sent with the newest user message and are never saved to the chat.
- Group chats can carry their own Mind Palace entries, and the terminal client's /memory-palace help now says so.
- The terminal client is 1.4.1. The server still accepts clients with the same major and minor version, so a 1.4.0 client keeps working.

### Fixed
- Deleting a reply now drops that exchange's saved alternatives, which would otherwise describe a chat that no longer exists, and a chat that begins on a reply is sent as a window that starts with the user's turn.

## 1.4.0 - 2026-10-24

The first release of 1.4. It brings together the three betas and the features added since. Upgrading from 1.3.1 needs a backup first, and the terminal client must be the 1.4.0 file. See UPDATE.txt.

### Added
- Memory that stays. The memory bank is updated by changes (added, corrected and removed lines) rather than rewritten, so a refresh cannot silently drop facts it did not mention. Pinned facts have their own card in Settings and are never changed by a refresh.
- Episodic memory. Earlier moments of a chat, cut into short episodes when they leave the recent window, come back when their keys or, failing that, their meaning comes up again. Each character can switch it off in its Mind Palace, and an admin can switch it off for the whole server.
- Automatic Mind Palace entries. A character can add up to three suggested entries every few turns, keeping the one that comes up most, up to a limit that replaces entries when full, and can correct its own automatic entries. Off by default, and the entries are marked as automatic.
- Autonomous dreaming. In a character's quiet hours it tidies its memory bank, links facts, and drops automatic palace entries that repeat or contradict others. Off by default. Admins set the server's cap on dream model calls per day and how many days apart dreams run. Dream calls are not counted against any user's requests or tokens.
- Scheduled check-ins. A character can message its user once a day, at a set time or at a random time in a range, marked as a check-in. A red count shows missed ones on the sidebar and home cards.
- Budget alerts. An amber warning at 80% of a daily, weekly or monthly token window and a red one at 100%, shown in the chat and optionally posted to an admin webhook.
- Chat export as EPUB and PDF, next to Markdown, text and JSON.
- Importing SillyTavern-style character cards (JSON, or PNG with the card inside, in the v1, v2 and v3 layouts) into the new-character form. The picture and the lorebook are carried over.
- Group chat pictures and backgrounds, set by the owner of a private group. Group chats can be renamed and their members and notes changed without losing either.
- Admin switches for episodic memory and dreaming, and a Mind Palace setting for automatic entries.

### Changed
- Mind Palace whole-word keys match common English endings: plurals, past and -ing forms, -er nouns and the spelling changes they need (cat and cats, love and loved, stop and stopped, city and cities). Irregular forms can be written as alternatives in one key, such as `mouse|mice`.
- Terminal client messages have two blank lines between them, and the character's picture is drawn larger, up to 164 columns and 66 rows.
- The terminal client is 1.4.0. The server still accepts clients with the same major and minor version.

### Fixed
- The terminal prompt no longer flickers while typing. Each keystroke redraws the prompt box in one write, with the cursor hidden during the redraw.
- A memory update that removes a duplicate fact keeps the fact. A removal now removes one line at a time.

## 1.4.0-beta-3 - 2026-10-23

A third beta of 1.4. It is not a release, and it still needs a live test with a model key.

### Added
- Budget alerts. When a daily, weekly or monthly token window reaches 80% of its limit, the top bar's token meter turns amber and a warning appears above the chat: "You have 20% of your daily token budget left", with the tokens left and when it resets. At 100% the warning turns red and says new messages are blocked until the window resets. The warning can be closed until the page is reloaded.
- Budget alert webhook. The admin Limits page has an optional webhook address. When an account reaches 80% or 100% of a window, the server posts a JSON message to it, once per window per level. The body has a text field and a content field, so Slack-style and Discord-style receivers can both read it.
- Chat export as EPUB and PDF, from Settings, Export, next to Markdown, text and JSON. Both are built on the server. The EPUB holds the chat as one chapter, and the PDF is A4 with the text flowed across pages.
- Pinned facts have their own card in Settings. They are sent with every reply, after the memory bank and before the running summary, so the character never forgets them, and they work for group chats too. Because they sit before the summary, they stay in the cached part of the prompt. Editing them rebuilds the cache from that point.
- Scheduled check-ins. In Settings, Check-in, each character can send the user one message a day. It is off by default. A check-in is either at a set time or at a random time within a range, in the time zone saved with the schedule. It asks how the user is and picks up from the earlier chat, and it is saved in the chat marked as a check-in. Missed check-ins show as a red count on the character's sidebar button and home card. Opening the chat marks them read. If the server is not running at the chosen time, that day's check-in is skipped. The schedule runs inside the server, with no cron job.
- Group chats can have a background. The owner of a private group sets one from the group's dialog, and it replaces the old one. Shared group chats show a background when one has been added to their folder.

### Changed
- Message spacing in the terminal client: each message is followed by two blank lines instead of one, so messages stand apart.
- The terminal client's character picture is drawn larger: the chafa box is capped at 164 columns and 66 rows.
- Terminal client is 1.4.0-beta-3. The server still accepts it because the major.minor is still 1.4.

### Fixed
- The terminal prompt no longer flickers while typing. Each keystroke redraws the prompt box in a single write, with the cursor hidden during the redraw, instead of clearing the box and drawing it in two steps.

## 1.4.0-beta-2 - 2026-10-22

A second beta of 1.4. It is not a release, and it still needs a live test with a model key.

### Added
- Account profile page, opened from Settings, Account, View profile. It holds an About you field and a profile background, which is checked and downsized on upload. Backgrounds are never read by OCR and are never used as the profile picture.
- Creator handles on character cards link to the creator's profile. Admin accounts have no profile, so their handle stays plain text.
- Token usage pop-up now shows each window as a progress bar and percentage, with the limit it is measured against.
- Admin Users and Tiers tables show tokens used against each limit, plus the daily and weekly percentages per tier.
- Admin stats split token use into cached input, uncached input and output, with the model time spent, and add a DeepSeek cost estimate per model in USD or CNY. Rates are published DeepSeek rates per million tokens, mapped onto this server's model ids, and leave out off-peak discounts, so the figure is an estimate.
- Chats can be exported as JSON, from Settings, Export, as well as Markdown and text. The JSON holds the character, the export time and every message.
- Terminal client: /characters switches chats from inside a chat, /autofill puts a server-drafted message in the prompt for editing, /usage shows requests and every token window, /message-length sets the reply length, /memory-palace adds a Mind Palace entry, and /settings-usage-bar picks daily, weekly or monthly for the prompt bar (daily by default).
- The terminal client shows one * per password character typed, and falls back to a hidden prompt when input is piped.

### Changed
- The token bar on desktop sits beside the requests counter under the prompt.
- The terminal client has a prompt fixed at the bottom of the window, in the manner of a coding agent: the chat scrolls above it, and the status line under it shows the model, the clock, a bar for the token budget closest to its limit, and an estimate of the next prompt that follows what is typed. A chat opens with the character's picture and the last two messages.
- The terminal prompt is a rounded box: the character name in the top border, the accent ❯ and typed line inside, and the status row in the bottom border. Messages in the chat are drawn as a coloured ● with the speaker's name beside it, with no box borders.
- The terminal's token bar follows the daily window unless /settings-usage-bar picks another, and uses █ for filled cells and ░ for empty ones so the bar is one height.
- Terminal client pictures are drawn larger: the chafa box is capped at 140 columns and 56 rows, and leaves 8 rows for the heading, the last messages and the prompt, so a picture fills most of the window above the prompt with more definition.
- Terminal client is 1.4.0-beta-2. The server still accepts it because the major.minor is still 1.4.

## 1.4.0-beta - 2026-10-21

A beta of the next minor version. It is not a release, and it still needs a live test with a model key.

### Added
- Token tiers: free (1M a month), lite (10M), standard (20M) and pro (100M). Admins have no tier and no cap. An admin Tiers panel sets the monthly cap, the allowed providers and the blocked models for each tier.
- Daily and weekly token limits on top of the monthly cap. Daily defaults to 10% of the monthly limit and weekly to 20%. Admins set these percentages per tier on the Tiers panel, and set a day, week or month limit for any account on the Users panel. A blank box uses the tier figure.
- A token bar under the prompt on desktop and in the top bar on phones. It shows what is left in whichever window is closest to its limit, per account.
- A Token usage pop-up under Settings, Account, with a progress bar and percentage for each of the daily, weekly and monthly limits.
- Stars and favourites for characters, from the home page, search and the chat sidebar. A Favourites filter on the home page.
- Character totals: stars and user-sent messages, shown to every account. The top 10% of characters with at least one message are labelled "popular". Group chats count once for each member character.
- Personas that each account creates for itself: a name, a colour, a free-text description and an optional picture. Only that account sees them.
- Profile pictures in the home page sidebar, with the colour face as the fallback.
- A back button at the top of the sidebar. On phones it closes the drawer, and on desktop it collapses the sidebar.
- Terminal client flag --no-image, which skips the character picture when a chat opens. /portrait still works.
- Account profile pages at /u/<username>, with a description, a profile picture, a background and the characters that account made. The creator handle on a character card opens that page; admin has no profile and its handle is not a link.
- Account settings now edit the profile and set whether other accounts may see the characters this account has liked. Liked characters are private until the account turns sharing on.

### Changed
- The desktop sidebar is 336px wide, up from 240px.
- On desktop, the requests counter sits in the same row as the token bar, under the prompt.
- The font, text size and Memory controls are only in Settings. They have left the desktop chat bar.
- The phone sidebar is the full screen width, with larger character pictures.

### Removed
- Unused styles for .bg-preview and .phone-only, and the leftover placeholder in the chat layout code.

## 1.3.1 - 2026-10-20

The first full release of the 1.3.1 line. It includes everything in 1.3.1-beta and the changes from its beta follow-ups, plus the clean-up below. It keeps the 1.3 protocol, so terminal clients from 1.3.0 still connect.

### Added

- Character backgrounds (up to 10 per character), random picks on chat open and timed cycling on cards.

- Face icons for characters with no picture, in the character's colour.

- Appearance sliders for background brightness and chat bubble opacity, kept per account.

- Settings as a grid of category cards.

- An optional private list of default word substitutions in `rp_core.py`. The published build ships the list empty; put your own in `substitutions.json`. Existing installs keep their own file.

### Changed

- Chat look and creativity sit under Appearance and Character. Persona is a card of its own.

- On phones the Undo button sits beside the Tree button.

- The terminal client's `CLIENT_VERSION` now matches the server version (1.3.1).

### Removed

- `safe_save.py`. It was a standalone script that nothing in the app imported. Memory banks are saved by the app's own writers, which were not changed.

- Unused internal helpers (`resolve_folder`, `caching_for`, `timestamp_now`, `_load_json_file`, and two `rp_core.py` methods that were never called). No route, response or screen changed.

### Upgrading

Follow `UPDATE.txt`. Keep `.env` safe: it holds `MISO_SECRET_KEY`, and two-factor secrets cannot be read without it.

## 1.3.1-beta-3 - 2026-10-20

A beta follow-up to 1.3.1-beta. It keeps the 1.3 protocol, so terminal clients from 1.3.0 still connect.

### Changed

- An optional private list of default word substitutions in `rp_core.py`; the published build ships it empty.

## 1.3.1-beta - 2026-10-20

A beta that adds character backgrounds, face icons, appearance sliders and a settings grid. It keeps the 1.3 protocol, so terminal clients from 1.3.0 still connect.

### Added

- Up to 10 backgrounds per character. The character editor adds and removes them one at a time. Export and import carry all of them.

- A chat picks one of a character's backgrounds at random each time it opens.

- Home cards and the character info card cycle through the backgrounds at random. Each change waits 5 to 8 seconds, then fades to the next picture. Reduced-motion settings keep one still picture.

- Shared default backgrounds in `web/static/defaults/`, for characters with no backgrounds of their own. They cycle the same way.

- A character with no picture shows a face in its colour, instead of the first letter of its name. The character editor shows the same face as its preview.

- Appearance has a background brightness slider (darker or lighter) and a chat bubble opacity slider. Each account keeps its own settings.

- Settings is a grid of cards, one for each category. Admins also see an Admin card.

- README screenshots, using made-up characters with generated art and chats.

### Changed

- Chat look and creativity sit under Appearance and Character. Persona is a card of its own.

- On phones the Undo button sits beside the Tree button.

- The single-upload background route is replaced by a route that adds one background at a time. Existing `background.jpg` files still show.

### Upgrading

Follow `UPDATE.txt`. Keep `.env` safe: it holds `MISO_SECRET_KEY`, and two-factor secrets cannot be read without it.

## 1.3.0 - 2026-10-20

This release adds two-factor sign-in, encrypted backups made from the admin page, a closer match to SillyTavern for the Mind Palace, and the character changes below. It also includes everything from 1.3.0-beta and 1.3.0-beta-2: the terminal client, character pictures in the terminal, the version check and the sign-in protection.

### Added

- Two-factor sign-in with an authenticator app, using the 6-digit code that changes every 30 seconds. Any account can turn it on in Settings. Once it is on, each sign-in asks for the code after the password.

- Admins can require two-factor sign-in on any account. An account that is required but has not yet set up two-factor sign-in goes to a set-up page straight after its password. The page shows a QR code and the key to add to the app, then asks for a code from the app. Until that code is accepted, nothing else in the app is available. The set-up page stays open for 15 minutes.

- An "enable 2FA" button on the admin's own row of the users table, which opens the same set-up window as Settings. Other admins' rows do not show the button.

- Admins can reset two-factor sign-in on an account that has lost its phone. The account then sets up a new code at its next sign-in, and all its sessions end.

- Two-factor sign-in in the terminal client. The first sign-in with it required shows the key once, grouped in fours, because a terminal cannot show the QR code.

- Encrypted backups, made from the Backups section of the admin page. Only admins with two-factor sign-in on can make one. The first admin sets a backup password of at least 12 characters, which is stored only as a check value. A backup is one encrypted `.mbk` file. A data backup holds the data folder (accounts, chats, memory, characters and groups), the server settings and `.env`. A full backup also holds the server code. Backups are never scheduled. Another admin who downloads a backup cannot read it without the password.

- `restore_backup.py` restores a backup into an empty folder: `python restore_backup.py BACKUP_FILE TARGET_FOLDER`.

- Mind Palace (database searching) is closer to SillyTavern World Info. An entry can have secondary keys, combined with AND or NOT logic (and any, and all, not any, not all). An entry can be always on, can be switched off, and has its own scan depth (1 to 30 messages) and insertion order. A character has a budget of 500 to 12,000 characters, 3,000 by default, and entries can optionally trigger other entries (recursion). A character can have up to 60 entries, and up to 24 are matched in one turn.

- Any signed-in account can create a character. The account that creates it becomes that character's creator.

- Creators can edit their own characters, upload a background and edit the character's starting Mind Palace.

- The new-character form has a background picture option. The picture is uploaded when the character is created.

- Mind Palace in Settings. Each account has its own entries for each character. The first time an account chats with a character, it receives a copy of that character's starting palace. Changes apply from the next message.

- Admins can read another account's Mind Palace for a character from the character editor. They cannot change it.

- Search results show 50 characters per page, with Previous and Next buttons when there are more.

- The character info card (the i icon) uses the character's background picture, with a gradient that is darker at the bottom so the text stays readable.

### Changed

- A correct password no longer resets the wrong-code count. Lock counts clear only when a sign-in is finished.

- Requiring two-factor sign-in on an account that has not finished setting it up ends that account's current sessions, so the account must finish the set-up page first.

- The Mind Palace editor saves the recursion setting, the budget and each entry's options.

- Characters are ordered by recommendation. Characters that share tags with the ones an account chats with come first, then the most used across all accounts, then by name. The search page and the home page use the same order.

- The chat sidebar lists only the characters an account has chatted with. A character appears once it has at least one saved message, on the main chat or on a branch. A new account's sidebar starts empty. Groups are listed as before.

- The sidebar refreshes after each message, so a first message adds its character straight away. A new account with no open character no longer shows an empty chat window.

- Only admins can change characters made as admin. Characters from before creator tracking count as admin's. Admins cannot change a character a user created.

- Only admins can set the sandbox option or keep a creator name from an imported zip. Any other account that imports a character becomes its creator.

- Group chats still read the character's starting Mind Palace, which is shared by everyone in the group.

### Security

- Two-factor secrets are encrypted at rest with AES-GCM, under a key kept in `MISO_SECRET_KEY`. The server creates that key in `.env` on first start. Each secret is bound to its account. A code that has already been used is refused, so a copied code cannot be replayed.

- Backups are encrypted with AES-GCM under a key derived from the backup password with scrypt.

- The sign-in lockout, the per-address block, the secure cookie and the 10-character minimum password from 1.3.0-beta-2 are unchanged.

### Upgrading

Follow `UPDATE.txt`. Keep `.env` safe: it holds `MISO_SECRET_KEY`, and two-factor secrets cannot be read without it.

## 1.3.0-beta-2 - 2026-10-20

### Security

- Sign-in lockout per username, kept in the database. It counts failures whether or not the account exists, so a refusal never shows which names are real. 10 failures lock for 15 minutes; 5 more lock for 30 minutes, then 1, 2 and 4 hours. 35 failures with no successful sign-in lock the account until an admin unlocks it. A locked name is refused before its password is checked. Each address is counted separately too: 15 consecutive wrong guesses from one address block that address for that account until an admin unlocks it. Other addresses are not affected. The admin page shows locks and can clear them, and `unlock_account.py` clears one from the server.

- Password minimum is 10 characters, up from 8. Existing passwords still work; the minimum applies when a password is set.

- Password hashes use scrypt at cost 2^16, up from 2^14. Old hashes still sign in and are upgraded at the next sign-in.

- The session cookie is marked Secure by default. Plain-http setups must set `MISO_COOKIE_SECURE=0`.

- The terminal client refuses a redirect to a non-https address.

## 1.3.0-beta - 2026-10-20

This beta adds a terminal client for Miso Chat, with character pictures drawn in the terminal. It is for testing on a server before the 1.3.0 release.

### Added

- A terminal client, `client/miso_remote.py`. It logs in to a running server and chats with characters and groups from a terminal. It uses only the Python standard library. Italic and bold text show where marked, and each character's reply sits in a box in that character's colour.

- Character pictures in the terminal client. The client downloads a character's picture, draws it with chafa in colour braille, and keeps the drawing in a cache. `/portrait` shows it again during a chat. Pictures need chafa on the computer that runs the client.

- The server reports its version at `/api/version`. The terminal client checks it before login and connects only when the major and minor version match, so 1.3.0 and 1.3.4 work together. Older servers that do not report a version are refused.

- A download link for the terminal client, in the sidebar under Account and in Settings.

### Upgrading

Follow `UPDATE.txt`. The zip adds the `client/` folder, which the download link needs. No data changes are needed.

## 1.2.1 - 2026-10-20

This release adds group chats and a branch tree view, and changes how chat backgrounds and message bubbles look.

### Added

- Group chats. Any account can create one from the chat sidebar, with two to eight characters. A group is private to the account that made it: other accounts cannot see or change it. An account can have up to 20 groups.

- A director picks the speakers for each group turn. It reads the message, the chat history, the summary, the memory and the member notes, then returns the speakers in order. Each chosen member replies in that order. If the director cannot be used, one random member replies and the note in the chat says why.

- Per-member notes for each group. Notes are private to the account. The director and the noted member both read them.

- A branch tree view, opened from the Tree button in the chat. Each account sees the tree for its own chats. Admins can open any account's tree, read-only.

### Changed

- The chat background covers the whole page, behind the sidebar and the header, not only the chat column. Dark mode darkens it. Light mode shows the image as uploaded.

- In dark mode the sidebar is nearly opaque, so the background does not show through it.

- Your messages shrink to fit short text and stay on the right. Character messages sit on the left at the same width.

- The director uses the same model as the group members, the model picked in the account's settings.

- New background uploads keep their original colours. Backgrounds uploaded before this release stay as they are until you upload them again.

### Upgrading

Follow `UPDATE.txt`. No data changes are needed. Group and note data is written under each account's folder in `data/`, which the update does not touch.

## 1.2.0 - 2026-10-19

This release adds a home page, chat branches, character import and export, drafting a character from a file, and the Mind Palace.

### Added

- A home page with character cards, a search box, a tag filter and recommendations based on the tags of the characters you chat with.

- Chat branches. Each saved message has a Branch button that copies the chat up to that message into a new branch. You can switch between branches and delete one. A chat can have up to 12 branches, and groups work the same way.

- Character import and export as zip files. The export can include this account's chat history and memory.

- Chat backgrounds. An admin uploads one per character. It is darkened and shown on the character's home card and behind its chat.

- Creators. A new character is credited to the account that created it. Existing characters are credited to admin.

- Drafting a character from a text, Markdown, Word, PDF or screenshot file. Text is read directly. Pictures and scanned pages are read with Tesseract OCR. The draft fills the new-character form for you to check. Pictures never become the profile or background picture.

- The Mind Palace. Keyword entries join the prompt only when one of their keys appears in the recent chat.

- Admin switches for the memory bank and the Mind Palace, both on by default.

- A reply length setting. Admins set the range, and each account picks a target inside it.

- Squircle avatars, with a circle option in the chat Settings.

- A dice button on Auto-fill that shows a random face each time.

### Changed

- The chat window and message bubbles are more transparent, and the bubbles have a shadow.

- The top bar on every page stays on one row, including on phones.

- requirements.txt adds pymupdf and python-docx.

### Upgrading

Run `pip install -r requirements.txt`. Tesseract is needed only for drafting from screenshots and scanned pages. The README has install steps for Windows and Linux.

## 1.1.1 - 2026-10-19

A small release. Apart from the wiki removal, nothing changes what the app does.

### Removed

- Wiki lookup: the `[WIKI_SEARCH]` tag, the `wiki.md` file and `scrape_wiki.py`.

### Changed

- The README's word substitutions section has its examples again.

- Dead code is gone: an unused colour check in the character editor and an unused model list in the engine.

- The terminal client uses the chat helpers in `rp_core.py` rather than its own copies, so the two can't drift apart.

## 1.1.0 - 2026-10-19

This release is mostly about the chat itself: replies can be regenerated and compared, saved messages can be fixed, and the memory is easier to see and shape.

### Added

- Regenerate a reply, up to 30 times per message, and swipe between the saved versions. The original reply is kept too, so a message can have 31 versions.

- Edit any saved message from the web app. Editing does not call the model.

- A Memory panel that shows what the character remembers. You can edit it, pin facts so the automatic refresh leaves them alone, and refresh from the chat. Refresh is the only button in the panel that calls the model.

- A running summary. When the memory refresh runs, messages that have left the rolling window are folded into a short summary that goes into the prompt. You can read and correct it in the Memory panel.

- A rolling window slider in Settings, from 1 to 100 messages. The default is 25 for one-to-one chats and 40 for groups.

- A creativity slider for each character, from 0 to 1.5, in Settings. The defaults are 0.85 for one-to-one chats and 0.7 for groups. The Default button clears your setting.

- Export a chat as Markdown or plain text from Settings.

- Character sandboxes: a private folder per account and character that the model can reach through a few file tools. It stays off until a `sandbox.json` with `{"enabled": true}` is added to the character folder. Admins can browse sandboxes, read-only.

- A light theme. The toggle is in the header, and in the top-right corner of the login page. Dark is still the default.

- A new logo, used for the favicon, the app icons and the header.

### Changed

- The interface uses a darker, blue-violet palette with rounded cards, a blurred header and gradient buttons.

- Inter and JetBrains Mono are bundled with the app, so the page no longer loads fonts from another server.

- The default highlight colour is cyan (blue in light mode). A colour picked in Settings still overrides it.

- In dark mode, sidebar characters are dark cards with a light outline.

- The Send button is now an up arrow.

- On phones, Roll is no longer in the header. The Memory button moves into the Settings sheet on phones. Desktop keeps Roll and Memory in the chat bar.

## 1.0.0 - 2026-10-15

The first public version, merged from pull request #1. It had the web app and the terminal chat, with Gemini as the main backend and optional DeepSeek, local OpenAI-style server and Claude Code backends. It had per-account chat history, memory and persona choice, the admin page with usage caps, token budgets, providers, character cards and icons, and a stats page. It also added auto-fill and roll with a reworked phone chat header, word substitutions, manual peer sync on a local network, and wiki lookup from a character's `wiki.md`.

This version has no git tag. Its state is the merge commit of pull request #1.

