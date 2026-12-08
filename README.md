# kurisu-web

A stats dashboard frontend for the Kurisu Discord bot. FastAPI +
server-rendered Jinja2 templates + Chart.js (vendored locally, no CDN). Talks to the bot's
`cogs/webapi.py` HTTP API (read-only apart from the message export and the note management) over localhost + an `X-API-Key` header — it never touches
`stats.db` directly and never holds a Discord bot token.

Access control: Discord OAuth2 login (`identify guilds` scopes), with four tiers over the bot API's
`harmless`/`spicy`/`self`/`owner` classification, plus the bot's own `manager` tier, which it
enforces itself (see `../Kurisu/API.md`):

- **Admin dashboard** (`/guild/{id}…`) — the full stats/mod views. The bot owner sees every server
  the bot is in; anyone else sees only servers where they're the owner, an Administrator, or have
  Manage Server, intersected with the servers the bot is actually in. Includes a **Moderation &
  security** page (`/guild/{id}/moderation`) surfacing the spicy `/warnings`, `/security`,
  `/verification`, and `/palantir` endpoints, plus a Moderation-config section (mod-log channel +
  locked channels, from `/moderation`), a Features section (per-guild `.feature` cog on/off
  badges, from `/features`), and a **Message export** card — the only place message content moves
  through this app. It starts (`POST /guild/{id}/data/export`) and polls
  (`GET /guild/{id}/data/export`, every 3s while a job is running) a background job on the bot that
  scans every readable channel and thread over a window the user picks from a dropdown (1, 2, 4, 8,
  or 12 weeks, default 4 — the bot clamps the effective value to 1–12 and echoes it back in the job
  JSON); nothing is stored here, and a finished export downloads (`GET /guild/{id}/export.csv`) for
  60 minutes before the bot discards it. The dashboard's "busiest channels" chart links each
  channel to a **channel drilldown** (`/guild/{id}/channel/{cid}`, from the harmless
  `/channels/{cid}`): message, word and poster totals, share of the server and a trend for the
  last 30 days, plus messages over time, top posters and a weekday split for a selectable
  period (no hour heatmap — the bot's hourly buckets carry no channel). A member's profile adds
  an **activity-over-time** chart (messages and voice hours, daily or weekly buckets, from
  `/members/{uid}/series`), and their top channels link into the channel drilldown.
  Two more admin pages go through the bot API's enforced **manager** tier, where the bot
  re-checks the signed-in user's Manage Server right (or bot ownership) live on every call:
  **Memory** (`/guild/{id}/memory`) lists the notes Kurisu's chat keeps about the server and
  its members and lets an admin add, edit and delete them, switch the memory, and her
  listening in public channels, on or off, exclude single channels from listening, and
  start a listening run right away ("Listen now": reads the last 6 hours, at most every 15
  minutes; the page polls until it's done and shows the result of the last run), and
  read a listening report for the last 7, 14 or 30 days (runs, lines read, notes kept,
  edited or deleted, estimated cost per day and per kept note, the latest runs;
  `GET /guild/{id}/data/memory/listen/report?days=`), and tidy the notes up: the bot
  suggests merging, rewording or deleting notes, from its own rules (duplicates, members
  who left) and from a review by Claude that an admin starts with "Review notes"; each
  suggestion is applied or dismissed one by one, nothing happens by itself; above the
  note list it says when the notes no longer all fit into a conversation (she then leaves
  the oldest out, nothing is deleted), and a badge names the moderator who last entered,
  edited or approved a note, and an "Opted out" section lists the members who opted out
  with `/mynotes optout` and the names new notes are checked against (their own, ones seen
  earlier, ones moderators add; the names go to Claude for that check), with a field to edit
  the moderators' names
  (`PUT /guild/{id}/data/memory`, `PUT /guild/{id}/data/memory/channels/{cid}`,
  `PUT /guild/{id}/data/memory/optout/{uid}/names` (`names`: a list of strings),
  `POST /guild/{id}/data/memory/listen` and `POST /guild/{id}/data/memory/tidy`, each polled
  through its `GET`, `POST /guild/{id}/data/memory/tidy/{key}` (`action`: `apply` or `dismiss`),
  `POST`/`DELETE /guild/{id}/data/memory/notes`,
  `PATCH`/`DELETE /guild/{id}/data/memory/notes/{nid}`, all behind the same
  `X-Requested-With` check as the export start), and **AI usage** (`/guild/{id}/usage`) shows
  what the Claude-backed features used on the server: calls, tokens and an estimated cost per
  day and per feature, for a week, month or year. The bot owner's **Bot health** page adds
  the same table over all servers. A bot too old for these endpoints makes the pages say so
  instead of failing.
- **Member self-view** (`/me`) — any logged-in user can read *their own* full harmless profile
  (leveling + economy + activity stats) for any server they share with the bot, no admin rights
  needed. The viewed user id is always the session's own — a member can never read another
  member's data. `/me` auto-opens the single shared server, showing a picker only when there's
  more than one. The leveling card shows an XP progress bar toward the next level (computed
  server-side from the bot's level curve, no extra API call), and the page also renders the rest
  of the member profile the API already returns — total messages/words, active days, server rank,
  busiest hour, voice time, reactions, and top channels — reusing the admin member-profile layout.
  A "Your reminders" card lists the user's own pending reminders, from the self-tier
  `/api/users/{uid}/reminders` endpoint — same rule as the rest of `/me`: `uid` always comes from
  the session, never from user input, so a member can never read another member's reminders.
  Each self-view links to that server's **leaderboards** (`/me/{id}/leaderboards`) — the harmless
  `/leveling` (XP) and `/economy` (bits) rankings, with the viewer's own row highlighted, avatars
  and 🥇🥈🥉 medals on the top three, and a "your standing" banner showing the viewer's rank even
  when they fall outside the displayed top 50. Economy views (leaderboard and self-view) also show
  each member's payday streak. Same member gate; no admin rights needed. The self-view carries
  the same activity-over-time chart, through `/me/{id}/data/series`, which takes the user id
  from the session like everything else here; its top channels stay plain text unless the
  viewer also has admin access to that server.
- **Bot health** (`/bot`) — bot owner only, linked from the top bar for them alone: uptime,
  gateway latency, server and member counts, Python and discord.py versions, every cog's load
  state (loaded / failed with its error / disabled / not loaded) and the bot's data files by
  size and modification time, never their contents. Backed by the bot API's bot-wide `owner`
  tier (`/api/health`), which, like `self`, is enforced here: no session redirects to login,
  any other signed-in user gets a 403. Not at `/health`, which proxies and monitors take to be
  an unauthenticated liveness URL.
  It ends with **Prompt checks**, if the bot has them (`/api/evals`, same tier, also
  enforced here): a "Run checks" button (it arms on the first click, since a run sends up to
  about a hundred requests to Claude, costs money and can take 10 minutes or more) starts invented situations through the bot's
  live prompts, polls its progress and shows the last result, case by case with the reasons
  for a failure (`GET /data/evals`, and `POST /data/evals` with `runs` 1 to 5 and `kinds`, both
  optional, bot owner only, `X-Requested-With: fetch`). Left out for a bot that doesn't have it.

No anonymous/no-login tier: every data view still requires a Discord login.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
./scripts/fetch-vendor.sh   # vendors Chart.js into app/static/vendor/ (needs network once)
```

Fill in `.env`:

- `DISCORD_CLIENT_ID` / `DISCORD_CLIENT_SECRET` — from a Discord application's **OAuth2** tab
  (Developer Portal). Reuse the same application as the bot, or a separate one — either works,
  since this only uses OAuth2 client credentials, not a bot token.
- `PUBLIC_BASE_URL` — the public URL this site is served at (e.g.
  `https://kurisu.magicsociety.moe`). The OAuth redirect URI is always computed from this
  (`{PUBLIC_BASE_URL}/auth/callback`) — register that exact URL under the Discord application's
  **OAuth2 → Redirects**. `DISCORD_REDIRECT_URI` in `.env` is documentation of that same value,
  not read by the code.
- `SESSION_SECRET` — generate with `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
- `BOT_API_BASE` / `WEBAPI_KEY` — point at the bot's web API cog; `WEBAPI_KEY` must match one of
  the (comma-separated) keys in the bot's own `.env`.
- `WEB_BIND` — `host:port` this site binds to (read by `run.py`). Optional `WEB_FORWARDED_ALLOW_IPS`
  sets which proxy IPs' `X-Forwarded-*` headers are trusted (default `127.0.0.1`).

Session cookies are `Secure` (`https_only=True`), so the login flow requires real TLS — it won't
work end-to-end over a plain `http://` origin (e.g. local `http://127.0.0.1`) beyond checking that
pages render and redirects are constructed correctly.

## Tests

```bash
.venv/bin/python tests/check_web.py
```

An offline check of the memory, AI-usage, listening and tidy-up routes: access tiers, what is
passed on to the bot, how the page renders with an older bot, and the wording helpers in
`app/notes.py`. The bot API is a fake and no `.env` is read. It exits 1 and prints `FAIL: …`
lines if something is off. GitHub Actions runs it on every push and pull request
(`.github/workflows/tests.yml`, Python 3.13, `requirements.txt`).

## Run

```bash
python run.py
```

`run.py` binds the `host:port` from `WEB_BIND` in `.env` and always enables `--proxy-headers`
(trusting `WEB_FORWARDED_ALLOW_IPS`, default `127.0.0.1`) for running behind nginx — so the port
lives only in `.env`, not on the command line. The systemd unit below invokes it the same way.

## Deployment (nginx + systemd)

1. Copy `deploy/kurisu-web.service` to `/etc/systemd/system/kurisu-web.service`, fill in `youruser`
   and the two `/path/to/kurisu-web` placeholders, then:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now kurisu-web
   ```
2. Copy `deploy/nginx/kurisu.magicsociety.moe` to `/etc/nginx/sites-available/`, symlink it into
   `/etc/nginx/sites-enabled/`, then:
   ```bash
   sudo nginx -t && sudo systemctl reload nginx
   sudo certbot --nginx -d kurisu.magicsociety.moe
   ```
3. The bot API stays on `127.0.0.1:8080`, not exposed by nginx — `deploy/nginx/api.kurisu.magicsociety.moe`
   is a commented sample for exposing it later if `kurisu-web` ever moves to a different host.

## Notes

- No new dependency for `.env` loading — `app/main.py` uses the same inline `key=val` parser as
  the bot's `bot.py`.
- The activity heatmap is a hand-rendered HTML table (color-scaled client-side from the bot API's
  `grid` JSON), not a Chart.js chart — Chart.js's core bundle has no matrix/heatmap chart type.
- Chart/heatmap colors follow a validated categorical + sequential palette (see
  `app/static/css/style.css`'s `:root` tokens); `app/static/js/dashboard.js` reads them at render
  time so both light and dark OS themes are covered.
