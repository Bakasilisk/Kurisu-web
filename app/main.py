import asyncio
import json
import logging
import os

# Simple .env loader, no python-dotenv dependency — mirrors Kurisu bot.py's
# own inline parser. Must run before any `app.*` import below, since those
# modules read their config (e.g. DISCORD_CLIENT_ID) from os.environ at
# import time as module-level constants.
if os.path.exists(".env"):
    with open(".env") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                try:
                    key, val = line.split("=", 1)
                    os.environ.setdefault(key.strip(), val.strip())
                except ValueError:
                    pass

from contextlib import asynccontextmanager  # noqa: E402

import httpx  # noqa: E402
from fastapi import FastAPI, HTTPException, Request, Response  # noqa: E402
from fastapi.responses import JSONResponse, RedirectResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from fastapi.templating import Jinja2Templates  # noqa: E402
from starlette.exceptions import HTTPException as StarletteHTTPException  # noqa: E402
from starlette.middleware.sessions import SessionMiddleware  # noqa: E402

from app import auth, authz  # noqa: E402
from app.botapi import BotAPIClient, BotAPIError  # noqa: E402
from app.evals import evals_body_ok, evals_view  # noqa: E402
from app.notes import (  # noqa: E402
    COUNT_MODES, LISTEN_REPORT_DAYS, channel_depth, channel_groups, channels_counted, digits_ok, listen_report_view,
    listen_result, memory_count_mode, note_mod, note_origin, optout_member, optout_names_ok, optout_view, reach_view,
    tidy_key_ok, tidy_view, usd,
)

logger = logging.getLogger("kurisu-web")

PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "http://127.0.0.1:8081")
SESSION_SECRET = os.environ.get("SESSION_SECRET", "")
REDIRECT_PATH = "/auth/callback"

if not SESSION_SECRET:
    raise RuntimeError("SESSION_SECRET must be set (see .env.example)")


def _redirect_uri() -> str:
    # Always derived from PUBLIC_BASE_URL, never read from DISCORD_REDIRECT_URI
    # (that env var is documentation for what to register in Discord's portal —
    # it must equal this same computed value).
    return PUBLIC_BASE_URL.rstrip("/") + REDIRECT_PATH


def _total_xp_for_level(level: int) -> int:  # mirrors Kurisu cogs/leveling.py curve
    return 25 * level * (level + 1)


def _human_bytes(n: int | None) -> str:
    """KB/MB rendering for the export card's server-rendered "done" state.
    export.js re-derives the same thing client-side for polled updates —
    small enough that duplicating it beats a round-trip for formatting."""
    if not n:
        return "0 B"
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _human_duration(seconds: int | float | None) -> str:
    """Uptime for the bot health page: "3d 4h", "4h 12m", "12m", "45s".
    Two units at most — the page is a glance, not a stopwatch. None (the bot
    hasn't been restarted onto a bot.py that records its start time) -> "—"."""
    if seconds is None:
        return "—"
    s = int(seconds)
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {m}m"
    if m:
        return f"{m}m"
    return f"{s}s"


def _compact(n: int | None) -> str:
    """Token counts: 950, 12.3k, 2.1M."""
    n = n or 0
    if n < 1000:
        return str(n)
    if n < 1_000_000:
        return f"{n / 1000:.1f}k"
    return f"{n / 1_000_000:.1f}M"


def _level_progress(xp: int, level: int) -> dict:
    start = _total_xp_for_level(level)
    nxt = _total_xp_for_level(level + 1)
    span = nxt - start
    into = max(0, xp - start)
    return {"into": into, "span": span, "next_xp": nxt,
            "pct": round(100 * into / span, 1) if span else 0.0}


@asynccontextmanager
async def lifespan(app: FastAPI):
    client = httpx.AsyncClient()
    app.state.bot_api = BotAPIClient(client)
    yield
    await client.aclose()


# Starlette's default is 14 days. Admin guild rights are snapshotted into the
# session at login (authz.login_guild_sets), so this bounds how long a demoted
# admin keeps dashboard access — and how long a stolen cookie stays valid,
# since logout only clears the client's copy.
#
# The cap only holds because Starlette re-signs the cookie with a fresh Max-Age
# whenever the session is modified, and nothing writes to a logged-in session
# except the login flow (/login, /auth/callback), which clears it first. Any
# future session write elsewhere would make the cap refreshable again.
SESSION_MAX_AGE = 60 * 60 * 24

app = FastAPI(lifespan=lifespan)
app.add_middleware(
    SessionMiddleware, secret_key=SESSION_SECRET, max_age=SESSION_MAX_AGE,
    https_only=True, same_site="lax",
)

BASE_DIR = os.path.dirname(__file__)
app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))
templates.env.filters["human_bytes"] = _human_bytes
templates.env.filters["human_duration"] = _human_duration
templates.env.filters["usd"] = usd  # app.notes: the listening report uses it too
templates.env.filters["compact"] = _compact
templates.env.filters["note_origin"] = note_origin
templates.env.filters["note_mod"] = note_mod
templates.env.filters["channel_groups"] = channel_groups
templates.env.filters["channel_depth"] = channel_depth
templates.env.filters["listen_result"] = listen_result
templates.env.filters["memory_count_mode"] = memory_count_mode
templates.env.filters["channels_counted"] = channels_counted
templates.env.filters["reach_view"] = reach_view
templates.env.filters["optout_view"] = optout_view

_ERROR_TEXT = {
    403: ("You don't have access to this server",
          "Ask a server admin if you think you should."),
    404: ("Not found", "That page or member doesn't exist."),
    410: ("No export available",
          "No finished export — it may have expired or the bot restarted."),
    502: ("The bot is unreachable right now",
          "It may be restarting — try again in a moment."),
}


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    # Every */data/* route (the dashboard's, the channel page's, the member
    # series, the export poller) is fetched by JS and must always get JSON
    # back — an HTML error page here would break every chart for anyone
    # whose access lapsed mid-session.
    if "/data/" in request.url.path:
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    # exc.detail is internal wording ("forbidden") — fine as an API payload,
    # too terse to show a signed-in user, so map it to a friendly pair.
    heading, message = _ERROR_TEXT.get(
        exc.status_code, ("Something went wrong", exc.detail)
    )
    return templates.TemplateResponse(
        request, "error.html",
        _page_ctx(request, heading=heading, message=message),
        status_code=exc.status_code,
    )


def _require_access(request: Request, gid: str) -> RedirectResponse | None:
    """Redirect to /login if not signed in; 403 if signed in but this guild
    isn't in the cached accessible set; None (proceed) otherwise."""
    if request.session.get("user") is None:
        return RedirectResponse("/login")
    if not authz.check_guild_access(request, gid):
        raise HTTPException(status_code=403, detail="forbidden")
    return None


def _require_member(request: Request, gid: str) -> RedirectResponse | None:
    """Self-view (harmless economy/leveling) gate: redirect to /login if not
    signed in; 403 if signed in but not a member of this guild; None otherwise.
    Unlike _require_access this needs no admin rights — any member qualifies."""
    if request.session.get("user") is None:
        return RedirectResponse("/login")
    if not authz.check_member_access(request, gid):
        raise HTTPException(status_code=403, detail="forbidden")
    return None


async def _guild_nav(bot_api, request: Request, gid: str) -> tuple[dict, list[dict]]:
    """Current guild + the switcher list, from ONE guilds() call. Replaces
    _guild_meta, which fetched this same list and discarded all but one entry.

    Each switcher entry also carries an `href`: /guild/{id} when the user has
    admin access to that guild, else /me/{id}. Without this, a switcher built
    from the plain guild list can't tell which tree to land a click in —
    picking wrong would link a member-only user into an admin route they'd
    get a 403 on, which the nav must never do (see plan's hard constraints)."""
    guilds = await bot_api.guilds()
    current = next((g for g in guilds if g["id"] == gid), {"id": gid, "name": "Unknown", "icon": None})
    admin_ids = set(request.session.get("accessible_guild_ids", []))
    member_ids = set(request.session.get("member_guild_ids", []))
    allowed = admin_ids | member_ids
    switcher = []
    for g in guilds:
        if g["id"] in allowed:
            entry = dict(g)
            entry["href"] = f"/guild/{g['id']}" if g["id"] in admin_ids else f"/me/{g['id']}"
            switcher.append(entry)
    return current, switcher


def _page_ctx(request: Request, *, gid: str | None = None, guild: dict | None = None,
              nav_active: str | None = None, switcher=(), **extra) -> dict:
    """Shared template context: session user, current guild, active tab, and
    which tabs this user may see. Both flags reuse authz's session-cached sets,
    so this adds no bot-API round-trip."""
    try:
        user = request.session.get("user")
        # Only decides whether the topbar shows the "Bot health" link; the
        # /bot route does its own check via authz.is_owner.
        is_owner = bool(request.session.get("is_owner"))
    except Exception:
        # Defensive: request.session raises if SessionMiddleware isn't
        # installed on the request's scope for some reason — this mirrors
        # the same guard the exception handler used to have inline, since
        # that handler is now one of this helper's callers.
        user = None
        is_owner = False
    ctx = {
        "user": user,
        "is_owner": is_owner,
        "guild": guild,
        "nav_active": nav_active,
        "switcher": switcher,
        "can_admin": authz.check_guild_access(request, gid) if gid else False,
        "can_member": authz.check_member_access(request, gid) if gid else False,
    }
    ctx.update(extra)
    return ctx


@app.get("/")
async def index(request: Request):
    user = request.session.get("user")
    if user is None:
        return templates.TemplateResponse(request, "login.html", _page_ctx(request))
    allowed_ids = set(request.session.get("accessible_guild_ids", []))
    bot_guilds = await request.app.state.bot_api.guilds()
    guilds = [g for g in bot_guilds if g["id"] in allowed_ids]
    # A user with no admin dashboards but at least one shared server lands on
    # their own economy/leveling self-view rather than an empty admin picker.
    if not guilds and request.session.get("member_guild_ids"):
        return RedirectResponse("/me")
    return templates.TemplateResponse(request, "picker.html", _page_ctx(request, guilds=guilds))


@app.get("/login")
async def login(request: Request):
    state = auth.new_state()
    # Clear first: writing into an existing session would re-sign it with a
    # fresh SESSION_MAX_AGE, carrying its stale cached rights along.
    request.session.clear()
    request.session["oauth_state"] = state
    return RedirectResponse(auth.build_authorize_url(state, _redirect_uri()))


def _login_error(request: Request, message: str, status_code: int = 400) -> Response:
    return templates.TemplateResponse(
        request, "error.html", _page_ctx(request, message=message), status_code=status_code
    )


@app.get("/auth/callback")
async def auth_callback(request: Request, code: str | None = None, state: str | None = None):
    expected = request.session.pop("oauth_state", None)
    # Clear before the state check: a failed or bookmarked callback ends with
    # an empty session (cookie deleted), and success rebuilds every key below
    # from scratch rather than layering onto stale ones.
    request.session.clear()
    if not code or not state or state != expected:
        # Usually a stale/lost session cookie (e.g. serving over plain HTTP with
        # https_only cookies, or a bookmarked callback URL) rather than a real error.
        return _login_error(
            request,
            "Your login session expired or was lost before completing. Please try again.",
        )
    # The Discord OAuth exchange and the bot-API lookup can each fail for reasons
    # outside our control (bad client credentials, redirect_uri mismatch, the bot
    # API being down). Surface a readable reason instead of a bare 500.
    try:
        token = await auth.exchange_code(code, _redirect_uri())
        access_token = token["access_token"]
        user = await auth.fetch_user(access_token)
        user_guilds = await auth.fetch_user_guilds(access_token)
    except httpx.HTTPStatusError as e:
        logger.warning("Discord OAuth exchange failed: %s", e)
        return _login_error(
            request,
            "Discord rejected the sign-in. This usually means the app's OAuth "
            "credentials or redirect URL are misconfigured.",
            status_code=502,
        )
    except httpx.HTTPError as e:
        logger.warning("Could not reach Discord during login: %s", e)
        return _login_error(request, "Couldn't reach Discord. Please try again.", status_code=502)
    try:
        accessible, member, is_owner = await authz.login_guild_sets(request.app.state.bot_api, user, user_guilds)
    except BotAPIError as e:
        logger.warning("Bot API unavailable during login: %s", e)
        return _login_error(
            request,
            "The bot's data service is unavailable, so your servers couldn't be "
            "loaded. Please try again shortly.",
            status_code=502,
        )
    request.session["user"] = {"id": user["id"], "username": user.get("username"), "avatar": user.get("avatar")}
    request.session["accessible_guild_ids"] = [g["id"] for g in accessible]
    request.session["member_guild_ids"] = [g["id"] for g in member]
    request.session["is_owner"] = is_owner
    return RedirectResponse("/")


@app.get("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/")


@app.get("/me")
async def my_stats(request: Request):
    """Self-view entry point. Auto-picks the single shared guild; shows a picker
    only when the user shares more than one server with the bot."""
    if request.session.get("user") is None:
        return RedirectResponse("/login")
    # The bot owner may open the self-view on every bot guild, so let them pick
    # from all of them (accessible == every bot guild for the owner), not just
    # the servers they personally belong to.
    if request.session.get("is_owner"):
        member_ids = request.session.get("accessible_guild_ids", [])
    else:
        member_ids = request.session.get("member_guild_ids", [])
    if not member_ids:
        # Logged in but shares no server with the bot — empty-state page.
        # Self-scoping: the user id comes from the signed session, NEVER from
        # the path/query — see my_stats_guild's "Self-scoping" comment below.
        uid = request.session["user"]["id"]
        try:
            reminders = (await request.app.state.bot_api.user_reminders(uid)).get("reminders", [])
        except BotAPIError:
            # The empty-state page must still render when the bot API is
            # down — the reminders card is just hidden (None, not []).
            reminders = None
        return templates.TemplateResponse(
            request, "me.html", _page_ctx(request, nav_active="me", reminders=reminders)
        )
    if len(member_ids) == 1:
        return RedirectResponse(f"/me/{member_ids[0]}")
    bot_guilds = await request.app.state.bot_api.guilds()
    member_set = set(member_ids)
    guilds = [g for g in bot_guilds if g["id"] in member_set]
    return templates.TemplateResponse(
        request, "me_picker.html", _page_ctx(request, guilds=guilds)
    )


@app.get("/me/{gid}")
async def my_stats_guild(request: Request, gid: str):
    redirect = _require_member(request, gid)
    if redirect:
        return redirect
    bot_api = request.app.state.bot_api
    # Self-scoping: the user id comes from the signed session, NEVER from the
    # path/query — a member can only ever read their own record, which is the
    # frontend-side enforcement the API's harmless tier assumes. The same uid
    # also feeds user_reminders below, whose self tier requires exactly this
    # session-derived (never path/query-derived) sourcing.
    uid = request.session["user"]["id"]
    try:
        profile = await bot_api.member(gid, uid)
        reminders = (await bot_api.user_reminders(uid)).get("reminders", [])
    except BotAPIError:
        raise HTTPException(status_code=502, detail="bot API unavailable")
    guild, switcher = await _guild_nav(bot_api, request, gid)
    level_progress = _level_progress(profile["leveling"]["xp"], profile["leveling"]["level"])
    return templates.TemplateResponse(
        request, "me.html",
        _page_ctx(
            request, gid=gid, guild=guild, nav_active="me", switcher=switcher,
            profile=profile, level_progress=level_progress, reminders=reminders,
        ),
    )


@app.get("/me/{gid}/data/series")
async def my_series(request: Request, gid: str, period: str = "year"):
    """The self-view's activity-over-time chart. Same self-scoping as
    my_stats_guild: the uid is the signed session's own, never a path or
    query value — there is deliberately no {uid} in this route."""
    redirect = _require_member(request, gid)
    if redirect:
        return redirect
    uid = request.session["user"]["id"]
    try:
        return JSONResponse(await request.app.state.bot_api.member_series(gid, uid, period))
    except BotAPIError:
        raise HTTPException(status_code=502, detail="bot API unavailable")


LEADERBOARD_LIMIT = 50


@app.get("/me/{gid}/leaderboards")
async def leaderboards(request: Request, gid: str):
    """Member-visible guild leaderboards from the API's harmless /leveling and
    /economy endpoints. Same member gate as the self-view — no admin rights."""
    redirect = _require_member(request, gid)
    if redirect:
        return redirect
    bot_api = request.app.state.bot_api
    uid = request.session["user"]["id"]
    try:
        leveling = await bot_api.leveling(gid, LEADERBOARD_LIMIT)
        economy = await bot_api.economy(gid, LEADERBOARD_LIMIT)
        # Self-scoped lookup so the "your standing" banner works even when the
        # member falls outside the top-LEADERBOARD_LIMIT list above.
        me = await bot_api.member(gid, uid)
    except BotAPIError:
        raise HTTPException(status_code=502, detail="bot API unavailable")
    guild, switcher = await _guild_nav(bot_api, request, gid)
    return templates.TemplateResponse(
        request, "leaderboards.html",
        _page_ctx(
            request, gid=gid, guild=guild, nav_active="leaderboards", switcher=switcher,
            leveling=leveling.get("entries", []),
            economy=economy.get("entries", []),
            me_id=uid,
            my_leveling_rank=me["leveling"]["rank"],
            my_economy_rank=me["economy"]["rank"],
            my_xp=me["leveling"]["xp"],
            my_bits=me["economy"]["bits"],
        ),
    )


@app.get("/guild/{gid}")
async def guild_dashboard(request: Request, gid: str):
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    bot_api = request.app.state.bot_api
    try:
        overview = await bot_api.overview(gid)
    except BotAPIError:
        raise HTTPException(status_code=502, detail="bot API unavailable")
    guild, switcher = await _guild_nav(bot_api, request, gid)
    return templates.TemplateResponse(
        request, "dashboard.html",
        _page_ctx(request, gid=gid, guild=guild, nav_active="overview", switcher=switcher, overview=overview),
    )


@app.get("/guild/{gid}/data/top")
async def data_top(request: Request, gid: str, period: str = "all", limit: int | None = None):
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    return JSONResponse(await request.app.state.bot_api.top(gid, period, limit))


@app.get("/guild/{gid}/data/channels")
async def data_channels(request: Request, gid: str, period: str = "all", limit: int | None = None):
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    return JSONResponse(await request.app.state.bot_api.channels(gid, period, limit))


@app.get("/guild/{gid}/data/activity")
async def data_activity(request: Request, gid: str, period: str = "month"):
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    return JSONResponse(await request.app.state.bot_api.activity(gid, period))


@app.get("/guild/{gid}/data/voice")
async def data_voice(request: Request, gid: str, period: str = "all", limit: int | None = None):
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    return JSONResponse(await request.app.state.bot_api.voice(gid, period, limit))


@app.get("/guild/{gid}/data/growth")
async def data_growth(request: Request, gid: str, period: str = "month"):
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    return JSONResponse(await request.app.state.bot_api.growth(gid, period))


@app.get("/guild/{gid}/data/quietest")
async def data_quietest(request: Request, gid: str, limit: int | None = None):
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    return JSONResponse(await request.app.state.bot_api.quietest(gid, limit))


@app.get("/guild/{gid}/member/{uid}")
async def member_profile(request: Request, gid: str, uid: str):
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    bot_api = request.app.state.bot_api
    try:
        profile = await bot_api.member(gid, uid)
    except BotAPIError:
        raise HTTPException(status_code=404, detail="member not found")
    guild, switcher = await _guild_nav(bot_api, request, gid)
    level_progress = _level_progress(profile["leveling"]["xp"], profile["leveling"]["level"])
    return templates.TemplateResponse(
        request, "member.html",
        _page_ctx(
            request, gid=gid, guild=guild, nav_active="member", switcher=switcher,
            profile=profile, level_progress=level_progress,
        ),
    )


@app.get("/guild/{gid}/data/member/{uid}/series")
async def data_member_series(request: Request, gid: str, uid: str, period: str = "year"):
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    try:
        return JSONResponse(await request.app.state.bot_api.member_series(gid, uid, period))
    except BotAPIError:
        raise HTTPException(status_code=502, detail="bot API unavailable")


@app.get("/guild/{gid}/channel/{cid}")
async def channel_page(request: Request, gid: str, cid: str):
    """One channel's drilldown. The tiles are server-rendered from the
    default 30-day window; the three charts below refetch through
    /data/channel/{cid} when the period select changes."""
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    bot_api = request.app.state.bot_api
    try:
        detail = await bot_api.channel_detail(gid, cid)
    except BotAPIError as e:
        # Unlike member_profile's blanket 404: here the bot distinguishes
        # "no such channel" (404) from everything else, so a bot outage
        # reads as an outage rather than as a missing channel.
        if str(e) == "not_found":
            raise HTTPException(status_code=404, detail="channel not found")
        raise HTTPException(status_code=502, detail="bot API unavailable")
    guild, switcher = await _guild_nav(bot_api, request, gid)
    return templates.TemplateResponse(
        request, "channel.html",
        _page_ctx(request, gid=gid, guild=guild, nav_active="overview", switcher=switcher, detail=detail),
    )


@app.get("/guild/{gid}/data/channel/{cid}")
async def data_channel(request: Request, gid: str, cid: str, period: str = "month", limit: int | None = None):
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    try:
        return JSONResponse(await request.app.state.bot_api.channel_detail(gid, cid, period, limit))
    except BotAPIError:
        raise HTTPException(status_code=502, detail="bot API unavailable")


@app.get("/bot")
async def bot_health(request: Request):
    """Bot-wide health (uptime, latency, cog load state, data file sizes).
    The bot API's owner tier is enforced here, not by the bot: no session ->
    login, signed in but not the bot owner -> 403. Lives at /bot rather than
    /health, which proxies and monitors treat as an unauthenticated liveness
    probe."""
    if request.session.get("user") is None:
        return RedirectResponse("/login")
    if not authz.is_owner(request):
        raise HTTPException(status_code=403, detail="forbidden")
    bot_api = request.app.state.bot_api
    try:
        health = await bot_api.health()
    except BotAPIError:
        raise HTTPException(status_code=502, detail="bot API unavailable")
    # Fetched apart from health, like the export status on the moderation
    # page: a bot too old to have the endpoint must not blank this page. The
    # bot checks the owner itself too, from the session's user id.
    try:
        usage = await bot_api.llm_usage_all(request.session["user"]["id"], "month")
    except BotAPIError as e:
        usage = None
        logger.info("bot health: no LLM usage (%s)", e)
    # The "Prompt checks" section, left out the same way when the bot has no
    # such endpoint (older bot: 404 or 503).
    try:
        evals = evals_view(await bot_api.evals())
    except BotAPIError as e:
        evals = None
        logger.info("bot health: no prompt checks (%s)", e)
    return templates.TemplateResponse(
        request, "health.html", _page_ctx(request, nav_active="bot", health=health, usage=usage, evals=evals)
    )


# --- Prompt checks (the bot health page's last section) -----------------------
# Owner tier like /bot itself: the bot trusts this app to enforce it, so both
# routes run the same check as bot_health, before anything else. The POST also
# carries the X-Requested-With check that stands in for a CSRF token (see the
# export start route), and costs the bot real money, so it forwards only what
# it has validated. Everything but the status line is the bot's JSON.

def _evals_gate(request: Request) -> RedirectResponse | None:
    if request.session.get("user") is None:
        return RedirectResponse("/login")
    if not authz.is_owner(request):
        raise HTTPException(status_code=403, detail="forbidden")
    return None


def _evals_failure(e: BotAPIError) -> JSONResponse:
    """A bot without the checks (404 -> "outdated", 503 -> "unavailable") is a
    503 the page words; anything else is a 502."""
    reason = str(e)
    if reason in _MANAGER_STATES:
        return JSONResponse({"error": reason}, status_code=503)
    raise HTTPException(status_code=502, detail="bot API unavailable")


@app.get("/data/evals")
async def data_evals_status(request: Request):
    redirect = _evals_gate(request)
    if redirect:
        return redirect
    try:
        state = await request.app.state.bot_api.evals()
    except BotAPIError as e:
        return _evals_failure(e)
    # The bot's answer plus the section as the page words it (app.evals).
    return JSONResponse({**state, "view": evals_view(state)})


@app.post("/data/evals")
async def data_evals_start(request: Request):
    redirect = _evals_gate(request)
    if redirect:
        return redirect
    if request.headers.get("x-requested-with") != "fetch":
        raise HTTPException(status_code=400, detail="bad request")
    raw = (await request.body()).strip()
    try:
        body = json.loads(raw) if raw else {}
    except ValueError:
        body = None
    bad = evals_body_ok(body)
    if bad:
        return JSONResponse({"error": bad}, status_code=400)
    # Only `runs` and `kinds` go on, as validated; the bot has defaults.
    send = {k: body[k] for k in ("runs", "kinds") if k in body}
    try:
        status, payload = await request.app.state.bot_api.evals_start(send)
    except BotAPIError as e:
        return _evals_failure(e)
    logger.info("evals start | user=%s status=%s", request.session["user"]["id"], status)
    return JSONResponse(payload, status_code=status)


@app.get("/guild/{gid}/quietest")
async def quietest_page(request: Request, gid: str):
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    bot_api = request.app.state.bot_api
    data = await bot_api.quietest(gid, limit=25)
    guild, switcher = await _guild_nav(bot_api, request, gid)
    return templates.TemplateResponse(
        request, "quietest.html",
        _page_ctx(request, gid=gid, guild=guild, nav_active="quietest", switcher=switcher, data=data),
    )


@app.get("/guild/{gid}/moderation")
async def moderation_page(request: Request, gid: str):
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    bot_api = request.app.state.bot_api
    try:
        warnings, security, verification, palantir, moderation, features = await asyncio.gather(
            bot_api.warnings(gid, limit=100),
            bot_api.security(gid),
            bot_api.verification(gid),
            bot_api.palantir(gid),
            bot_api.moderation(gid),
            bot_api.features(gid),
        )
    except BotAPIError:
        raise HTTPException(status_code=502, detail="bot API unavailable")
    # Fetched separately from the gather above: an export-status hiccup (the
    # bot's Export cog not loaded, say) must not blank the rest of the
    # moderation page — the card just renders its own "unavailable" state.
    try:
        export_job = await bot_api.export_status(gid)
    except BotAPIError:
        export_job = {"state": "unavailable"}
    guild, switcher = await _guild_nav(bot_api, request, gid)
    return templates.TemplateResponse(
        request, "moderation.html",
        _page_ctx(
            request, gid=gid, guild=guild, nav_active="moderation", switcher=switcher,
            warnings=warnings.get("entries", []),
            security=security,
            verification=verification,
            palantir=palantir,
            moderation=moderation,
            features=features.get("cogs", []),
            export_job=export_job,
        ),
    )


# --- Manager pages: AI usage and Kurisu's notes -----------------------------
# Both sit behind _require_access like every admin page, and on top of that
# the bot re-checks the acting user's Manage Server right live on each call.
# The user id handed to the bot always comes from the signed session.

USAGE_PERIODS = ("week", "month", "year")
# Why a manager page has no data: the bot is too old to know the endpoint, or
# the part of it that answers isn't loaded.
_MANAGER_STATES = {"outdated": "outdated", "unavailable": "unavailable"}


def _manager_failure(e: BotAPIError) -> str:
    """Map a BotAPIError from a manager-tier call to a page state, or raise
    the HTTP error the user should see."""
    reason = str(e)
    if reason == "forbidden":
        raise HTTPException(status_code=403, detail="forbidden")
    if reason in _MANAGER_STATES:
        return _MANAGER_STATES[reason]
    if reason == "not_found":
        # The bot knows the endpoint but not the guild: it has left the
        # server since this session was created.
        raise HTTPException(status_code=404, detail="not found")
    raise HTTPException(status_code=502, detail="bot API unavailable")


@app.get("/guild/{gid}/usage")
async def usage_page(request: Request, gid: str, period: str = "month"):
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    if period not in USAGE_PERIODS:
        period = "month"
    bot_api = request.app.state.bot_api
    usage, state = None, "ok"
    try:
        usage = await bot_api.llm_usage(gid, request.session["user"]["id"], period)
    except BotAPIError as e:
        state = _manager_failure(e)
    try:
        guild, switcher = await _guild_nav(bot_api, request, gid)
    except BotAPIError:
        raise HTTPException(status_code=502, detail="bot API unavailable")
    return templates.TemplateResponse(
        request, "usage.html",
        _page_ctx(request, gid=gid, guild=guild, nav_active="usage", switcher=switcher,
                  usage=usage, state=state, period=period),
    )


@app.get("/guild/{gid}/data/usage")
async def data_usage(request: Request, gid: str, period: str = "month"):
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    if period not in USAGE_PERIODS:
        period = "month"
    try:
        usage = await request.app.state.bot_api.llm_usage(gid, request.session["user"]["id"], period)
    except BotAPIError as e:
        if str(e) == "forbidden":
            raise HTTPException(status_code=403, detail="forbidden")
        raise HTTPException(status_code=502, detail="bot API unavailable")
    return JSONResponse({"period": usage.get("period"), "days": usage.get("days", [])})


@app.get("/guild/{gid}/memory")
async def memory_page(request: Request, gid: str):
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    bot_api = request.app.state.bot_api
    memory, state = None, "ok"
    try:
        memory = await bot_api.memory(gid, request.session["user"]["id"])
    except BotAPIError as e:
        state = _manager_failure(e)
    # Who a new note can be about: the server's most active members, by name.
    # Only a convenience for the form (anyone else goes in by user ID), so a
    # failure here just leaves the list empty.
    people = []
    if memory is not None:
        try:
            top = await bot_api.top(gid, "all", limit=100)
            people = [e["user"] for e in top.get("entries", []) if e["user"].get("name") != "Unknown"]
        except (BotAPIError, KeyError, TypeError):
            people = []
    # The "Listen now" button and the listening report: only where the
    # listening switch is shown and the bot can say how its runs are going.
    # The "Tidy up" section: wherever the bot has it. Any failure (an older
    # bot answers 503 or 404) just leaves the part out.
    listen = report = tidy = None
    if memory is not None:
        uid = request.session["user"]["id"]
        asks = {"tidy": bot_api.tidy(gid, uid)}
        if memory.get("listening") is not None:
            asks["listen"] = bot_api.listen_status(gid, uid)
            asks["report"] = bot_api.listen_report(gid, uid, LISTEN_REPORT_DAYS[0])
        answers = dict(zip(asks, await asyncio.gather(*asks.values(), return_exceptions=True)))
        for result in answers.values():
            if isinstance(result, BaseException) and not isinstance(result, BotAPIError):
                raise result
        answers = {k: None if isinstance(v, BotAPIError) else v for k, v in answers.items()}
        listen = answers.get("listen")
        report = listen_report_view(answers["report"]) if answers.get("report") is not None else None
        if answers["tidy"] is not None:
            # Names as the note groups show them: from the notes' `about`.
            names = {n["about"]["id"]: n["about"].get("name")
                     for n in memory.get("notes") or [] if isinstance(n.get("about"), dict)}
            tidy = tidy_view(answers["tidy"], names, len(memory.get("notes") or []))
    try:
        guild, switcher = await _guild_nav(bot_api, request, gid)
    except BotAPIError:
        raise HTTPException(status_code=502, detail="bot API unavailable")
    if memory is not None:
        memory.setdefault("notes", [])
    groups = _note_groups(memory["notes"]) if memory else []
    return templates.TemplateResponse(
        request, "memory.html",
        _page_ctx(request, gid=gid, guild=guild, nav_active="memory", switcher=switcher,
                  memory=memory, state=state, groups=groups, listen=listen, report=report,
                  report_days=LISTEN_REPORT_DAYS, tidy=tidy,
                  people=sorted(people, key=lambda u: u["name"].casefold())),
    )


def _note_groups(notes: list[dict]) -> list[dict]:
    """Notes grouped by who they are about: the server first, then members by
    name. Each group keeps the bot's order (newest first)."""
    groups: dict[str | None, dict] = {}
    for note in notes:
        about = note.get("about")
        key = about["id"] if about else None
        group = groups.setdefault(key, {"about": about, "notes": []})
        group["notes"].append(note)
    return sorted(
        groups.values(),
        key=lambda g: (g["about"] is not None, (g["about"] or {}).get("name", "").casefold()),
    )


async def _memory_write(request: Request, gid: str, action: str, call):
    """Shared shell of the routes that change notes: admin session, the
    X-Requested-With check that stands in for a CSRF token (see the export
    start route), then `call(bot_api, uid, body)` with the session's user id.
    The bot's status and JSON go back to the browser as they are."""
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    if request.headers.get("x-requested-with") != "fetch":
        raise HTTPException(status_code=400, detail="bad request")
    uid = request.session["user"]["id"]
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    try:
        status, payload = await call(request.app.state.bot_api, uid, body)
    except BotAPIError as e:
        reason = str(e)
        if reason in _MANAGER_STATES:
            return JSONResponse({"error": reason}, status_code=503)
        raise HTTPException(status_code=502, detail="bot API unavailable")
    # Ids only, never note text.
    logger.info("memory %s | guild=%s user=%s status=%s", action, gid, uid, status)
    return JSONResponse(payload, status_code=status)


@app.put("/guild/{gid}/data/memory")
async def data_memory_set(request: Request, gid: str):
    return await _memory_write(
        request, gid, "toggle",
        # Only the two known switches go on; requested_by is never the body's.
        lambda api, uid, body: api.memory_set(
            gid, uid, {k: body[k] for k in ("enabled", "listening") if k in body}
        ),
    )


@app.put("/guild/{gid}/data/memory/channels/{cid}")
async def data_listen_channel_set(request: Request, gid: str, cid: str):
    # A snowflake as a string (they exceed 2^53); anything else never leaves
    # this app, as in data_notes_delete.
    if not cid.isdigit():
        redirect = _require_access(request, gid)
        if redirect:
            return redirect
        raise HTTPException(status_code=400, detail="bad request")

    async def set_channel(api, uid, body):
        # Only `excluded` goes on; the bot checks it is a bool.
        status, payload = await api.listen_channel_set(gid, uid, cid, body.get("excluded"))
        if status == 200 and isinstance(payload, dict):
            # The caption under the row, worded in one place (app.notes).
            # The bot's answer doesn't say how it counted `heard`; the page
            # does (`counted`, its memory_count_mode), for the wording only.
            mode = body.get("counted") if body.get("counted") in COUNT_MODES else "since_run"
            payload = {**payload, "depth": channel_depth(payload, mode)}
        return status, payload

    return await _memory_write(request, gid, f"channel={cid}", set_channel)


@app.put("/guild/{gid}/data/memory/optout/{uid}/names")
async def data_optout_names_set(request: Request, gid: str, uid: str):
    # A user id, ASCII digits only; anything else never leaves this app (404,
    # after the access check).
    if not digits_ok(uid):
        redirect = _require_access(request, gid)
        if redirect:
            return redirect
        raise HTTPException(status_code=404, detail="not found")

    async def set_names(api, user, body):
        # Only `names` goes on, and only a list of strings; how many and how
        # long is the bot's to refuse. The log line names the member's id,
        # never the names.
        names = body.get("names")
        if not optout_names_ok(names):
            return 400, {"error": "invalid names"}
        status, payload = await api.optout_names_set(gid, user, uid, names)
        if status == 200 and isinstance(payload, dict):
            # The row as the page draws it, worded in one place (app.notes).
            payload = {**payload, "view": optout_member(payload)}
        return status, payload

    return await _memory_write(request, gid, f"optout names member={uid}", set_names)


@app.post("/guild/{gid}/data/memory/listen")
async def data_listen_start(request: Request, gid: str):
    # The bot runs it in the background and answers 202; the page then polls
    # the GET below. Its 409s (disabled/off/busy/early) pass through.
    return await _memory_write(
        request, gid, "listen now",
        lambda api, uid, body: api.listen_start(gid, uid),
    )


@app.get("/guild/{gid}/data/memory/listen")
async def data_listen_status(request: Request, gid: str):
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    try:
        status = await request.app.state.bot_api.listen_status(gid, request.session["user"]["id"])
    except BotAPIError as e:
        reason = str(e)
        if reason == "forbidden":
            raise HTTPException(status_code=403, detail="forbidden")
        if reason in _MANAGER_STATES:
            return JSONResponse({"error": reason}, status_code=503)
        raise HTTPException(status_code=502, detail="bot API unavailable")
    if status.get("last"):
        # The last run's caption, worded in one place (app.notes).
        status = {**status, "text": listen_result(status["last"])}
    return JSONResponse(status)


@app.get("/guild/{gid}/data/memory/listen/report")
async def data_listen_report(request: Request, gid: str, days: str = ""):
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    # One of the page's choices; anything else is the first, as `period`
    # falls back elsewhere.
    n = int(days) if days.isdigit() and int(days) in LISTEN_REPORT_DAYS else LISTEN_REPORT_DAYS[0]
    try:
        report = await request.app.state.bot_api.listen_report(gid, request.session["user"]["id"], n)
    except BotAPIError as e:
        reason = str(e)
        if reason == "forbidden":
            raise HTTPException(status_code=403, detail="forbidden")
        if reason in _MANAGER_STATES:
            return JSONResponse({"error": reason}, status_code=503)
        raise HTTPException(status_code=502, detail="bot API unavailable")
    # Sent worded (app.notes.listen_report_view), as the page renders it.
    return JSONResponse(listen_report_view(report))


@app.get("/guild/{gid}/data/memory/tidy")
async def data_tidy_status(request: Request, gid: str):
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    try:
        state = await request.app.state.bot_api.tidy(gid, request.session["user"]["id"])
    except BotAPIError as e:
        reason = str(e)
        if reason == "forbidden":
            raise HTTPException(status_code=403, detail="forbidden")
        if reason in _MANAGER_STATES:
            return JSONResponse({"error": reason}, status_code=503)
        raise HTTPException(status_code=502, detail="bot API unavailable")
    # Sent worded (app.notes.tidy_view). The page only polls this for `state`
    # while a review runs and then reloads, so it isn't worth asking the bot
    # for the notes every 3s: members here are unnamed, and there is no note
    # count (nothing about an empty server is said).
    return JSONResponse(tidy_view(state, {}))


@app.post("/guild/{gid}/data/memory/tidy")
async def data_tidy_start(request: Request, gid: str):
    # The bot runs the review in the background and answers 202; the page
    # then polls the GET above. Its 409s (busy/early/empty/unavailable) pass
    # through.
    return await _memory_write(
        request, gid, "tidy review",
        lambda api, uid, body: api.tidy_start(gid, uid),
    )


@app.post("/guild/{gid}/data/memory/tidy/{key}")
async def data_tidy_action(request: Request, gid: str, key: str):
    # The bot's 16 hex characters; anything else never leaves this app, as in
    # data_listen_channel_set.
    if not tidy_key_ok(key):
        redirect = _require_access(request, gid)
        if redirect:
            return redirect
        raise HTTPException(status_code=400, detail="bad request")
    return await _memory_write(
        # Only `action` goes on; the bot checks it is "apply" or "dismiss".
        # The log line names the key, never the body.
        request, gid, f"tidy key={key}",
        lambda api, uid, body: api.tidy_action(gid, uid, key, body.get("action")),
    )


@app.post("/guild/{gid}/data/memory/notes")
async def data_note_add(request: Request, gid: str):
    return await _memory_write(
        request, gid, "add",
        lambda api, uid, body: api.note_add(gid, uid, body.get("text"), body.get("about")),
    )


@app.patch("/guild/{gid}/data/memory/notes/{nid}")
async def data_note_edit(request: Request, gid: str, nid: int):
    async def edit(api, uid, body):
        status, payload = await api.note_edit(gid, uid, nid, body.get("text"))
        if status == 200 and isinstance(payload, dict):
            # The caption the page shows under the note and the moderator
            # badge on its row, worded in one place.
            payload = {**payload, "origin": note_origin(payload), "mod_mark": note_mod(payload)}
        return status, payload

    return await _memory_write(request, gid, f"edit note={nid}", edit)


@app.delete("/guild/{gid}/data/memory/notes/{nid}")
async def data_note_delete(request: Request, gid: str, nid: int):
    return await _memory_write(
        request, gid, f"delete note={nid}",
        lambda api, uid, body: api.note_delete(gid, uid, nid),
    )


@app.delete("/guild/{gid}/data/memory/notes")
async def data_notes_delete(request: Request, gid: str, about: str | None = None, all: str | None = None):
    # Exactly one selector, and "all" only with the typed word: checked here
    # as well as in the bot, so a malformed request never leaves this app.
    if (about is None) == (all is None) or (all is not None and all != "confirm") or (
        about is not None and not about.isdigit()
    ):
        redirect = _require_access(request, gid)
        if redirect:
            return redirect
        raise HTTPException(status_code=400, detail="bad request")
    return await _memory_write(
        request, gid, "delete all" if all else f"delete about={about}",
        lambda api, uid, body: api.notes_delete(gid, uid, about=about, everything=all is not None),
    )


@app.get("/guild/{gid}/data/export")
async def data_export_status(request: Request, gid: str):
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    bot_api = request.app.state.bot_api
    try:
        job = await bot_api.export_status(gid)
    except BotAPIError as e:
        if str(e) == "unavailable":
            return JSONResponse({"state": "unavailable"})
        raise HTTPException(status_code=502, detail="bot API unavailable")
    return JSONResponse(job)


@app.post("/guild/{gid}/data/export")
async def data_export_start(request: Request, gid: str):
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    # CSRF guard: this is the app's first POST route, so there's no prior
    # idiom to match here (every other mutation-shaped thing is a GET that
    # merely reads). A custom header forces a CORS preflight this app never
    # answers, so a bare cross-site <form> or fetch() can't attach it — that
    # stands in for a token, on top of the session cookie already being
    # SameSite=Lax + Secure.
    if request.headers.get("x-requested-with") != "fetch":
        raise HTTPException(status_code=400, detail="bad request")
    # Self-scoping, same rule as everywhere else in this file: the requester
    # id is always the signed session's own, never taken from the body. The
    # only client-supplied value in the body is `weeks` — read best-effort
    # and forwarded unvalidated, same division of labor as period/limit on
    # the GET /data/ routes; the bot clamps it to 1-12.
    uid = request.session["user"]["id"]
    try:
        body = await request.json()
    except Exception:
        body = {}
    weeks = body.get("weeks") if isinstance(body, dict) else None
    bot_api = request.app.state.bot_api
    try:
        status, payload = await bot_api.export_start(gid, uid, weeks)
    except BotAPIError as e:
        if str(e) == "unavailable":
            return JSONResponse({"state": "unavailable"}, status_code=503)
        raise HTTPException(status_code=502, detail="bot API unavailable")
    logger.info("export start | guild=%s user=%s status=%s", gid, uid, status)
    return JSONResponse(payload, status_code=status)


@app.get("/guild/{gid}/export.csv")
async def export_csv(request: Request, gid: str):
    redirect = _require_access(request, gid)
    if redirect:
        return redirect
    # Self-scoping: the downloader id is the signed session's own, never taken
    # from the path/query — the bot re-checks that user's Manage Server right
    # live, since the session's cached rights can be up to a day stale.
    uid = request.session["user"]["id"]
    bot_api = request.app.state.bot_api
    try:
        data, content_disposition = await bot_api.export_download(gid, uid)
    except BotAPIError as e:
        if str(e) == "not_found":
            raise HTTPException(
                status_code=410,
                detail="No finished export — it may have expired or the bot restarted.",
            )
        if str(e) == "forbidden":
            raise HTTPException(
                status_code=403,
                detail="You no longer have permission to download this export.",
            )
        raise HTTPException(status_code=502, detail="bot API unavailable")
    logger.info("export download | guild=%s user=%s", gid, uid)
    return Response(
        content=data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": content_disposition or 'attachment; filename="export.csv"'},
    )
