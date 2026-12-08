# kurisu-web — working notes

FastAPI + server-rendered Jinja2 + Chart.js (vendored, no CDN). Reads the bot's
HTTP API over localhost; never touches `stats.db` and never holds a bot token.
See `README.md` for setup, routes and the access-control tiers.

These are the things that aren't obvious from reading the code, and that are
easy to get wrong.

## Git workflow
- Never commit or push without showing me the diff first and getting explicit approval. This applies to subagents too: tell implementer agents to stop before committing and report back so I can review.
- Don't push straight to main unless I've asked for it.

## Looking at the site

Every page is behind Discord OAuth *and* a live bot API, so you cannot just
open one. Use the preview harness instead — it renders every page with
fabricated data, no login and no bot required:

```bash
.venv/bin/python scripts/preview.py --serve     # http://127.0.0.1:8199/
.venv/bin/python scripts/preview.py --shots     # PNGs in .preview/shots/
```

Each page is emitted three times: following the OS theme, and with
`data-theme="light"` / `"dark"` forced. Never conclude a page can only be
checked by deploying, and never ship a visual change without looking at it.

The fixture data is deliberately fictional. Keep it that way — a screenshot of
this must never be mistakable for real server statistics.

`moderation.html` has a running variant (`moderation_export_running.html`,
Start button disabled, no Download link) because the export card has two
states worth eyeballing and only one of them is the template's default
fixture — `--shots` covers both. `health.html` likewise has
`health_degraded.html` (a failed cog with its error, no recorded start time,
no heartbeat, prompt checks never run), since the null branches are what you'd
see right after a deploy, and `health_evals_running.html` (a page loaded in the
middle of a prompt-checks run).

The `-mobile` shots are not a true 390px render: headless Chrome won't make
a window narrower than 500px, runs the page's JS at that width, and then
crops. Chart.js sizes its canvases during that window, so every chart box
looks like it overflows the right edge — on the dashboard as much as anywhere
else. That's the harness, not the CSS. To check a chart page at real phone
width, load it in a `<iframe width=390>` on a wider window instead.

## Checks

`.venv/bin/python tests/check_web.py` runs the offline checks for the memory,
usage, listening and tidy-up routes and the health page's prompt checks (fake bot API, test session secret, no
`.env`: it `chdir`s into a fresh temp folder before importing `app.main`,
whose loader reads `.env` from the working directory). GitHub Actions runs
the same script on every push and pull request (`.github/workflows/tests.yml`,
Python 3.13, a plain `pip install -r requirements.txt`), so it must stay
self-contained: nothing outside the repo and `requirements.txt`. Starlette is
not pinned there (fastapi asks for `starlette>=0.46.0`), so the runner
installs the newest one while a venv keeps what it was built with: a check
that fails only on GitHub may be a Starlette release, not the change.
Run it before proposing a commit that touches those routes, `app/notes.py`
or `memory.html`, and extend it with the change: its `FakeBot` needs every
`BotAPIClient` method the page calls. It checks behaviour and wording, not
looks; the preview above is still how a visual change gets looked at.

## Message export

The moderation page's export card is `app/static/js/export.js`
(`initExport(gid)`), not `dashboard.js` — that's the Chart.js machinery for
the chart pages (overview, channel drilldown, and the activity-over-time
chart on the member and self-view profiles) and isn't loaded here. (Each of
those chart pages has exactly one `runBoxes` runner: one period select drives
one list of boxes, because `currentBoxes` is what the `themechange` re-render
walks.) The export card starts a background job on the bot
(`POST /guild/{id}/data/export`) and polls it (`GET`, every 3s while
running), then serves the finished CSV at `GET /guild/{id}/export.csv`.

`POST /guild/{id}/data/export` was the app's first non-GET route; the memory
page's routes (see below) and the health page's `POST /data/evals` (see
"Prompt checks") are the only others. It's guarded by a
`X-Requested-With: fetch` header check instead of a CSRF token: a custom
header forces a CORS preflight this app never answers, so a bare cross-site
`<form>` or blind `fetch()` can't attach it. That's on top of the session
cookie already being `SameSite=Lax` + `Secure`, not instead of it.

`GET /guild/{id}/export.csv` passes the signed session's user id (never one
from the URL) to the bot as `requested_by`; the bot re-checks that user's
Manage Server right **live** and 403s if it's gone, so a demoted admin can't
download message content on the strength of the login-time rights cached in
the session. Sessions are capped at 1 day (`SESSION_MAX_AGE`, vs Starlette's
14-day default) to bound how stale that cached snapshot can get everywhere
else, and how long a stolen cookie lives (logout only clears the client copy).
Starlette re-signs the cookie with a fresh `Max-Age` on any session write, so
`/login` and `/auth/callback` `clear()` the session before writing to it —
keep it that way, and don't write to a logged-in session anywhere else, or
the cap becomes refreshable.

The POST body now also carries an optional `weeks` field (from the dropdown
next to "Start export"), forwarded to the bot unvalidated — same
pass-through division of labor as `period`/`limit` elsewhere — the 1–12 bound
lives solely in the bot, which clamps and echoes the effective value back as
`weeks` in the job JSON.

## Memory and AI usage

`/guild/{id}/memory` and `/guild/{id}/usage` are the two pages on the bot
API's **manager** tier: besides `_require_access`, every call hands the bot
the session's user id as `requested_by` and the bot checks Manage Server (or
bot ownership) live. Use `BotAPIClient._manager_get` / `_manager_send` for
anything on that tier — they turn a bot 403 into `"forbidden"` (a 403 page)
and a 404 without the bot's JSON error body into `"outdated"`, which the
pages render as "the bot needs updating" rather than a 502. Deploy the bot
first.

The memory page's changes (`app/static/js/memory.js`, `initMemory(gid)`) all
go through `_memory_write` in `main.py`: admin session, the same
`X-Requested-With: fetch` check as the export start, user id from the session,
bot status and JSON passed through. Note text reaches the page only through
Jinja autoescape or `textContent`, and neither app logs it — ids only. Adds
and every delete reload the page (the server groups, orders and counts the
list); an edit and the two switches (memory, listening) update in place.
The listening switch is rendered only when the bot's answer carries
`listening`, so an older bot shows the page without it. The same goes for the
per-channel list below the switches: it exists only when the answer carries
`channels` (every channel she could listen in, in server order, plus
exclusions whose channel was deleted or stopped qualifying, `eligible:
false`). `app/notes.py` `channel_groups` (a template filter) groups it by
category and puts those orphans last, where they only offer "Remove
exclusion"; a row is redrawn in place from the bot's answer to
`PUT …/memory/channels/{cid}` (only `excluded` is forwarded), and an orphan
that comes back un-excluded is removed from the page. Each row's caption (`app/notes.py` `channel_depth`: what she
counted there, and how far back the next run reads — 200 for the busiest
channel, 100 for the rest) is worded only there: the template uses it as a
filter and the PUT route adds it to the bot's answer as `depth`, the same way
the note edit route adds `origin`. How `heard` is counted depends on the bot
(`memory_count_mode`): with `channels_counted_at` in the answer it is usable
lines in the 6 hours before that time ("window"; `channels_counted` captions
the list "Counted HH:MM UTC.", and a null time — not counted since the bot
loaded — drops the count from each row); without the key it is an older
bot's count since her last run. The bot's PUT answer doesn't say which, so
the list carries `data-counted` and `memory.js` sends it back as `counted`,
used for the wording only and never forwarded. Only the toggled row is redrawn, so
excluding the busiest channel moves its deeper read elsewhere only after a
reload. `drawSwitches()` also
dims that list, with a hint, while memory or listening is off — dimmed, not
disabled, so exclusions can be set up beforehand.

"Listen now" (below the listening switch) starts a run on the bot right away
(`POST …/memory/listen` through `_memory_write`). The bot answers 202 and
runs it in the background for up to ~3 minutes, so `memory.js` then polls
`GET …/memory/listen` every 3s until `state` is `idle`, as the export card
does; a page loaded mid-run (`data-state="running"`) polls too. The bot's
409s (`disabled`, `off`, `busy`, `early` with `retry_after`) pass through
and are worded in `memory.js`; `busy` starts polling as well. The button is
rendered only when the page load's `listen_status` call succeeded (an older
bot answers 503 or 404, and the button just isn't there), and
`drawSwitches()` disables it while memory or listening is off. The caption
about the last run is worded once, in `app/notes.py` `listen_result`
(absolute UTC time, like the rest of the site): the template uses it as a
filter and the GET route adds it to the bot's answer as `text`. A quiet run's
"she needs N" is the bot's `last.min_lines` (20 automatic, 5 manual); an
older bot doesn't send it and the caption leaves it out — there is no copy
of the bot's minimum here.

The **listening report** below the channel list shows her runs over 7, 14
or 30 days (`GET …/memory/listen/report?days=`, the bot's
`/memory/listen/report`): model and effort, tiles (runs, lines read, notes
kept with how many a mod edited or deleted, estimated cost, cost per kept
note), a per-day table and the latest runs. `app/notes.py`
`listen_report_view` words all of it, including money (`usd`, which is also
the app's `usd` filter, moved there from `main.py` so the preview shares it):
the page renders the view on load for 7 days, and the period select fetches
the data route, which answers with the same view as JSON, and `memory.js`
redraws the section from it with `textContent` (a failed fetch puts the
select back). The section is left out when the page load's report call
fails (older bot: 503 or a bare 404), as the "Listen now" button is. The template only
emits each switch's `data-enabled`; `drawSwitches()` in `memory.js` writes
badge, label and hint at load and after every change ("Paused" = listening
on, memory off). A note's caption ("Kurisu, overheard in #x, from a message
by …") is worded once, in `app/notes.py` `note_origin`: the template uses it
as a filter, the edit route adds it to the bot's answer as `origin`, and
`scripts/preview.py` imports it (the module needs no `.env`). A row whose
text a moderator last entered, edited or approved gets a `.badge-brand`
"Edited by <name>" (date in its `title`, and for a note of hers in the
caption too, "· adjusted 2026-12-07", since a touch screen has no tooltip) and a brand edge (`.note-item-mod`).
The bot keeps `mod` after Kurisu replaces the text (her `ts` is then newer
than `mod.at`): that row says "Earlier edited by <name>", "· replaced a
moderator's edit from …" in the caption, and has no edge (`edge` false).
`app/notes.py` `note_mod` decides and words it from the bot's `mod` (`by`,
`at`; one without a usable `by` or `at` is ignored), or for a `source: "mod"`
note without one (older bot) from `by`/`ts`; the edit route adds it as
`mod_mark` and `memory.js` redraws badge and edge from that. `_parse_utc`
returns None for any unusable time, including ones at the calendar's ends,
since it runs for every note. Destructive buttons arm on the first click
instead of opening a browser dialog.

**Tidy up** (above "Add a note") lists the bot's suggestions for cleaning up
the notes (`GET …/memory/tidy`): its own rules (`duplicate`, `left`), computed
on every read and listed first, then the last review by Claude, which "Review
notes" starts (`POST …/memory/tidy` through `_memory_write`; 202, then
`memory.js` polls the GET every 3s until `state` is `idle`, as "Listen now"
does, a page loaded mid-review too, and then reloads so the cards are
server-rendered). It reloads by itself only on the page that started the
review and only with nothing unsaved (an open note edit, text in the add form,
a typed confirm word); otherwise, and after `busy` or a page loaded mid-review,
it says "The review is done." with a "Show suggestions" button that reloads.
Its 409s (`busy`, `early` with `retry_after`, `empty`, `unavailable`) pass
through and are worded in `memory.js`. All of it speaks in `#tidy-message`
through `sayTidy()` and never touches the shared `target` (the poll keeps a
request open for minutes); `send()` and `succeeded()` take the speaker as an
optional last argument, and the poll passes one that stays quiet unless the
request failed. Each card is
applied or dismissed alone (`POST …/memory/tidy/{key}`: only `action` is
forwarded, and a key that isn't 16 hex characters never leaves this app).
Apply reloads, like adds and deletes; Dismiss removes the card in place and
shows the empty line once none are left; `stale` (409) says so and reloads, a
404 `unknown suggestion` drops the card, and any other refusal (a 404
`unknown guild` from a bot that left the server) keeps it with its buttons.
The caption renders the cooldown sentence (`tidy_cooldown`) in its own
`#tidy-cooldown`, which `memory.js` hides when the cooldown runs out and the
button comes back. Every string (badge, "Becomes" / "Same as #n", a rule's
reason, source, the armed label, the caption with the last review and the
cooldown, the hint with model and effort, the empty states) is worded once,
in `app/notes.py` `tidy_view`; the template renders it, the poll route sends
it as JSON (without member names or a note count: the page only reads
`state` and `retry_after` there), and the preview imports it. Apply asks again in place only
when it deletes a note (a merge or a delete; a single note reworded doesn't).
The section is left out when the page load's `tidy` call fails (older bot: a
bare 404, or 503), as the "Listen now" button is, and it doesn't depend on
the listening switch. Cards are `.tidy-card`, never `.note-group`, so the
note filter leaves them alone; the notes inside are `.note-item`s without
Edit/Delete buttons.

How much of the notes fits into one conversation is the line under "Notes
(N)", from the memory answer's `reach` (`ceiling`, `server`, `largest`,
`all`, `notes`, `review_reads`, in characters except the two counts):
`app/notes.py` `reach_view` (a filter) words it and returns None for an older
bot without `reach`, for unusable values and while the server's notes fill
under half and nothing is over; a `caption` while nothing is left out yet, a
`.form-message-warning` (amber, `--warning-text`: nothing failed) once a conversation leaves notes out (a review
reading only the oldest is "info"). `largest` is the server's notes plus the
one member's whose take up the most room, so the line says the other members'
notes "come on top" rather than promising more. Without the "Tidy up" section,
or when a review can't be started there (`tidy.ready` false: no API key), it
neither mentions a review nor points there. It is server-rendered only, so an
in-place edit leaves it as it was until the next load.

The preview's fetch stub answers non-GET requests with canned success, so the
page's reactions can be looked at there; nothing is stored. "Listen now"
answers 202, one poll still running, the next one done with a made-up result; the report's
period select gets `listen_report_view` output for each period. "Review notes" answers
202, one poll still running, the next one done (the page reloads to the same fixture);
Apply and Dismiss get canned success. The default page has one card of each kind (a
rule duplicate, a rule `left`, and a review's merge, reword and delete), and the
moderator badge on two mod notes, one of hers a mod approved later (#17, edge) and one
she replaced since (#19, "Earlier edited by", no edge). `memory_empty` (also
the older-bot case: no channel list, no "Listen now", no report, no "Tidy up", no "Opted out"), `memory_listening_off`
(the dimmed channel list, not counted yet, a disabled "Listen now", a quiet automatic run, an empty "Opted out",
an empty report, a never-reviewed "Tidy up" with nothing found, and the `reach` warning) and `usage_outdated` are the variants worth a look
besides the defaults. The memory pages are shot taller (6000px wide, 9800px mobile)
than the rest, since "Tidy up" sits below the channel list and the report. The note filter skips the channel groups
(`.note-group:not(.channel-group)`); channel rows are `.channel-item`, not
`.note-item`, so the note handlers never see them.

**Opted out** (below the channel list) lists the members who opted out with
`/mynotes optout`, from the memory answer's `optout` (a list; the section is
left out when the key is missing or not a list, and an empty list says nobody
opted out). Each row names the member (a member who left, `name` null, is
"Left the server" with their ID, a caption saying the bot ignores them until
they return), their names in labelled lines (shown now, entered by the member,
seen earlier, added by moderators; empty groups are left out) and a field with
the moderators' names, comma separated, with Save. The wording is in
`app/notes.py` (`optout_view` is the filter, `optout_member` words one row):
the section's caption says what opting out does, that some names were entered
by the members themselves and that the names are sent to Claude to check
notes against. `memory.js` splits and trims the field and sends
`PUT …/memory/optout/{uid}/names` through `_memory_write`; the route runs the
access check first, then answers 404 without asking the bot for a `uid` that
isn't ASCII digits (`digits_ok`, not `isdigit`), and 400 `invalid names`
without asking the bot for a body whose `names` isn't a list of strings.
Count and length (10, 3 to 32 characters) are the bot's to refuse: its 400
`invalid names` and 404 `unknown member` pass through and are worded in
`memory.js`. Only `names` is forwarded, and the bot's answer (the member's
entry) gets `view` added, the row as `optout_member` words it, from which
`memory.js` redraws the groups and sets the field to the bot's `mod` (it
cleans and deduplicates) with `textContent`/`value` only. The log line has the
member's ID, never a name. The rows are `.optout-item`, not `.note-item`, and
a typed but unsaved field counts as unsaved work for the Tidy up reload.
The preview's default page has three opted-out members (names in every
group; one who left; one with none), and a save there answers the way the bot
would: the other groups kept, the moderators' group from what was typed, a
400 past 10 names or outside 3 to 32 characters. "Left the server" follows
the bot's `present`, which is also false for everyone right after a bot
restart until its member list has loaded (the bot checks them all then).

The usage page's period select reloads the page (`?period=`), because the
tiles and table are server-rendered for the same period; its chart is still
loaded through the page's one `runBoxes` call.

`.note` is taken by the design docs' demo scaffolding
(`design/published/components/*.html`), so a note row is `.note-item`.

## Prompt checks

The last section of the owner-only health page (`/bot`) runs the bot's prompt
checks: invented situations sent to Claude with the live prompts and judged by
the bot's own code (`GET`/`POST /api/evals` on the bot, owner tier like
`/api/health`: no `requested_by`, so this app is the only gate). It costs real
money, so everything about it is careful. The section is left out when the page
load's `evals` call fails (older bot: 404 or 503), as the optional sections of
the memory page are. `app/evals.py` `evals_view` words all of it once (the
intro, what a run costs from the bot's `requests` and how long it can take:
"10 minutes or more" from 60 requests on, "a few minutes" below, nothing when
the bot sent no count; the armed label, the progress "12 of 90 case runs done.", the cooldown with `_wait` like the tidy
cooldown, the summary line with the bot's own `passed`/`total`, tokens and
`usd` or "Cost unknown.", the `stopped` reason, one row per case with the
failed ones first; a case that passed every run it made but made fewer than
the run asked for gets a neutral badge and "2 of 3 runs made", since the bot
doesn't count it as passed): the template renders it, `GET /data/evals` sends it as
`view` next to the bot's JSON, and the preview imports it. It never raises on
odd bot data (a page load runs it). The routes (`main.py`, after `bot_health`)
do exactly the health page's check first (no session: login, not the owner:
403, even a server admin); the POST then needs `X-Requested-With: fetch`, and
forwards only `runs` (an int 1 to 5, a bool is not one) and `kinds` (a list of
`reply`, `listen`, `tidy`, `names`) after `app.evals.evals_body_ok`; anything
else is a 400 here, with the bot's own wording, and never reaches the bot. The
bot's status and JSON (202, 400 `invalid runs`, 409 `busy`/`unavailable`/`early`
with `retry_after`) pass through; a bot without it is a 503 `outdated` or
`unavailable`. Both go through `_manager_get`/`_manager_send` (not `_get`),
since a body that isn't JSON must be an error rather than a crash.

`app/static/js/evals.js` (`initEvals()`) is the page's only script. "Run checks"
arms on the first click (the label becomes "Send up to N requests?" for four
seconds) and starts on the second, with an empty body: the bot's default of 3
runs, which is what the cost sentence states, so the page has no runs or kinds
control. It is disabled without an API key (`ready` false), while running and
during the cooldown (`retry_after`, hidden again when it runs out). After the
202 it polls the GET every 3s showing `view.status`; a page loaded mid-run polls
too, and `busy` starts polling. A failed poll (no answer, 502, 503) is retried
three times at the same spacing before it gives up, clears the stale progress and
says to reload. A POST whose answer is lost (no answer, 502) may still have
started the run, so the script asks the status once and polls if it is running;
an `early` also redraws the result from that GET (a tab that missed another
tab's run). When it turns idle the result is redrawn in
place from `view` (not a reload: it is read-only, so a reload would refresh
nothing but the scroll position), and a run that ends without a new result
(compared by the result's `finished`) says so. The failures are a model's own
words: autoescape in the template, `textContent` in the script, never
`innerHTML`. Their rows are `<details>` (`.eval-details`, described in
`design/published/components/table.html`). The 409/400/503 wording is in the
script, except the cooldown caption, which it asks the server for after an
`early`.

## Design workflow

`design/` is a drop zone, not something the app serves. Full conventions are in
`design/README.md`. The part that matters:

- **Check `design/incoming/` before starting design work.** Screenshots,
  exports and "make it look like this" references get dropped there for
  translation into `app/static/css/style.css` and `app/templates/`. Files stay
  after translation so there's a trail back to the original.
- `design/published/` mirrors the **Kurisu-web** design system, which moved
  from standalone Claude Design (project `eab088ba-…`, no longer writable
  with `DesignSync`) to a Design System artifact in Claude
  (`271239d9-5c9c-4152-b156-16f74c632cf0`). Its files sit under `project/`
  with the same names (`project/styles.css`, `project/components/*.html`,
  `project/foundations/*.html`); push changed ones with the artifact tools
  (`list_files`, then `publish_files` in patch mode, updating `lastChange`
  in `project/design-system.json`). It is published *from* this repo, not
  authored there — correct the local files first, then upload.

### The mirror invariant

`design/published/styles.css` is a **byte-for-byte copy** of
`app/static/css/style.css`, and `design/published/readme.md` says so. Changing
the app CSS means re-copying it and re-pushing, or the component previews stop
showing what the site actually renders:

```bash
cp app/static/css/style.css design/published/styles.css
diff app/static/css/style.css design/published/styles.css   # must be empty
```

The prose in `design/published/{components,foundations}/*.html` describes
specific values (radii, shadows, hover targets). If you change one, fix the
description in the same commit — stale design docs are worse than none.

## The chart token contract

`app/static/js/dashboard.js` reads CSS custom properties through
`getComputedStyle` at render time. Breaking this produces **no console error** —
just wrong colours, or an invisible heatmap.

- `--seq-0` … `--seq-5` must stay **6-digit hex literals**. `hexToRgb()` does
  `parseInt(hex.replace("#",""), 16)`, so `rgb()`, `oklch()`, `color-mix()`,
  3-digit shorthand and `light-dark()` all yield `NaN`.
- `--series-1`, `--series-6`, `--good`, `--critical` must stay plain colours,
  never gradients — Chart.js takes them directly as fill strings.
- `--text-secondary` and `--border` are the axis and grid colours.

Every *other* token is CSS-only and free to use `color-mix()` or a gradient.

This constraint is why the dark palette is **declared twice** in `style.css` —
once under `@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) }`
and once under `:root[data-theme="dark"]`, so an explicit toggle beats the OS.
`light-dark()` would remove the duplication but isn't resolved inside custom
properties; dropping the media query would leave the JS-free login page
light-only. Keep the two blocks in sync.

## Theming

`static/js/theme.js` wires the toggle, but the *boot* half is an inline
blocking `<script>` in `base.html`'s `<head>`. It has to stay inline and before
the stylesheet — deferred, the page paints in the OS theme and visibly flips.

Anything that reads a token at render time must listen for the `themechange`
event, because it won't re-read on its own. `dashboard.js` caches each box's
last payload and re-renders from cache on that event.

Bump the `?v=` on `style.css` in `base.html` when the CSS changes.

## Deploying

**This checkout is the server.** `kurisu-web.service` runs
`.venv/bin/python run.py` with `WorkingDirectory` pointing at this working
tree, so an edit here goes live the moment the service restarts — there is no
separate deploy target to copy to. The bot it reads over localhost is the
sibling checkout `../Kurisu`, running as `kurisu.service` on the same host.

If you are ever unsure whether the host you're on is the server, ask it:

```bash
systemctl show kurisu-web -p WorkingDirectory   # empty/absent => not the server
```

`scripts/finish-deploy.sh` is the whole flow, in this order: refuse to run on a
dirty tree → sync the venv to `requirements.txt` → restart the service →
**then** push to origin. So origin only ever receives a commit that has already
come back up here.

```bash
./scripts/finish-deploy.sh    # prompts for sudo to restart kurisu-web
```

It restarts but never pulls. Commits authored on another machine need a
`git pull origin main` first; commits authored here don't — the script pushes
them for you.

Safe to re-run; it asks before pruning merged branches, and prints a rollback
command if the restart fails.

## Shipping

Merge into `main` locally and push — no PRs. Fetch first; `origin/main` moves
independently. No Claude attribution in commit messages.
