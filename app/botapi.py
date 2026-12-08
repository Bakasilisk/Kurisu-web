import os

import httpx

BOT_API_BASE = os.environ.get("BOT_API_BASE", "http://127.0.0.1:8080")
WEBAPI_KEY = os.environ.get("WEBAPI_KEY", "")


class BotAPIError(Exception):
    """Raised when the bot API call fails or returns a non-2xx status."""


def _params(**kwargs) -> dict:
    """Query params dict with unset (None) values dropped."""
    return {k: v for k, v in kwargs.items() if v is not None}


class BotAPIClient:
    """Thin wrapper around the bot's HTTP API — attaches X-API-Key, reuses one
    shared httpx.AsyncClient for the app's lifetime (created/closed in
    main.py's lifespan, not per-request). Mostly read-only, except the export
    endpoints (_post, export_start), which kick off a background job on the
    bot, and the note management (_manager_send)."""

    def __init__(self, client: httpx.AsyncClient, base_url: str = BOT_API_BASE, api_key: str = WEBAPI_KEY):
        self._client = client
        self._base_url = base_url.rstrip("/")
        self._headers = {"X-API-Key": api_key}

    async def _get(self, path: str, params: dict | None = None) -> dict:
        try:
            resp = await self._client.get(
                f"{self._base_url}{path}", params=params, headers=self._headers, timeout=10.0
            )
        except httpx.HTTPError as e:
            raise BotAPIError(str(e)) from e
        if resp.status_code == 404:
            raise BotAPIError("not_found")
        if resp.status_code == 401:
            raise BotAPIError("unauthorized")
        try:
            resp.raise_for_status()
        except httpx.HTTPStatusError as e:
            raise BotAPIError("unavailable" if resp.status_code == 503 else str(e)) from e
        return resp.json()

    async def _post(self, path: str, json: dict) -> tuple[int, dict]:
        """POST helper for the export endpoints. Unlike _get, the caller (a
        route handler) needs the status code too: 400/403/409 are expected,
        meaningful responses meant to be passed through to the browser, not
        failures to swallow into a BotAPIError."""
        try:
            resp = await self._client.post(
                f"{self._base_url}{path}", json=json, headers=self._headers, timeout=10.0
            )
        except httpx.HTTPError as e:
            raise BotAPIError(str(e)) from e
        if resp.status_code == 404:
            raise BotAPIError("not_found")
        if resp.status_code == 401:
            raise BotAPIError("unauthorized")
        if resp.status_code == 503:
            raise BotAPIError("unavailable")
        return resp.status_code, resp.json()

    async def _manager_get(self, path: str, params: dict) -> dict:
        """GET for the bot's manager-tier endpoints (notes, LLM usage), which
        re-check the acting user live. Unlike _get, a 403 is a real answer
        ("forbidden": the session's cached rights are stale), and a 404
        without the bot's JSON error body means the route itself is missing:
        the bot runs a version older than this app ("outdated")."""
        try:
            resp = await self._client.get(
                f"{self._base_url}{path}", params=params, headers=self._headers, timeout=10.0
            )
        except httpx.HTTPError as e:
            raise BotAPIError(str(e)) from e
        if resp.status_code == 200:
            try:
                payload = resp.json()
            except ValueError:
                payload = None
            if not isinstance(payload, dict):
                raise BotAPIError("bot API sent no JSON object")
            return payload
        raise BotAPIError(self._manager_error(resp))

    @staticmethod
    def _manager_error(resp: httpx.Response) -> str:
        if resp.status_code == 403:
            return "forbidden"
        if resp.status_code == 503:
            return "unavailable"
        if resp.status_code == 401:
            return "unauthorized"
        if resp.status_code == 404:
            try:
                known = isinstance(resp.json(), dict)
            except ValueError:
                known = False
            return "not_found" if known else "outdated"
        return f"bot API answered {resp.status_code}"

    async def _manager_send(self, method: str, path: str, *, params: dict | None = None,
                            json: dict | None = None) -> tuple[int, dict]:
        """A change to Kurisu's notes. Like _post, statuses the browser should
        see (400/403/404/409 with the bot's JSON error) are passed through;
        transport trouble, a missing route and 401/503 raise."""
        try:
            resp = await self._client.request(
                method, f"{self._base_url}{path}", params=params, json=json,
                headers=self._headers, timeout=10.0,
            )
        except httpx.HTTPError as e:
            raise BotAPIError(str(e)) from e
        try:
            payload = resp.json()
        except ValueError:
            payload = None
        if resp.status_code in (401, 503) or not isinstance(payload, dict):
            raise BotAPIError(self._manager_error(resp))
        return resp.status_code, payload

    async def llm_usage(self, gid: str, requested_by: str, period: str = "month") -> dict:
        return await self._manager_get(
            f"/api/guilds/{gid}/llm-usage", {"requested_by": requested_by, "period": period}
        )

    async def llm_usage_all(self, requested_by: str, period: str = "month") -> dict:
        return await self._manager_get("/api/llm-usage", {"requested_by": requested_by, "period": period})

    async def memory(self, gid: str, requested_by: str) -> dict:
        return await self._manager_get(f"/api/guilds/{gid}/memory", {"requested_by": requested_by})

    async def memory_set(self, gid: str, requested_by: str, switches: dict) -> tuple[int, dict]:
        """`switches` holds `enabled` and/or `listening`; the bot validates."""
        return await self._manager_send(
            "PUT", f"/api/guilds/{gid}/memory", json={**switches, "requested_by": requested_by}
        )

    async def listen_channel_set(self, gid: str, requested_by: str, cid: str, excluded) -> tuple[int, dict]:
        """Exclude a channel from listening, or include it again. The bot
        validates `excluded` and answers with the channel's updated entry."""
        return await self._manager_send(
            "PUT", f"/api/guilds/{gid}/memory/channels/{cid}",
            json={"requested_by": requested_by, "excluded": excluded},
        )

    async def optout_names_set(self, gid: str, requested_by: str, uid: str, names: list) -> tuple[int, dict]:
        """Replace the moderators' list of names for an opted-out member. The
        bot checks count and length (400 `invalid names`), answers 404
        `unknown member` for one who isn't opted out, and otherwise with the
        member's updated entry."""
        return await self._manager_send(
            "PUT", f"/api/guilds/{gid}/memory/optout/{uid}/names",
            json={"requested_by": requested_by, "names": names},
        )

    async def listen_start(self, gid: str, requested_by: str) -> tuple[int, dict]:
        """Start a listening run now. The bot answers 202 and runs it in the
        background (up to a few minutes); a 409 carries why not (`disabled`,
        `off`, `busy`, or `early` with `retry_after`) and is passed through."""
        return await self._manager_send(
            "POST", f"/api/guilds/{gid}/memory/listen", json={"requested_by": requested_by}
        )

    async def listen_status(self, gid: str, requested_by: str) -> dict:
        """Whether a run is going on, the last one's result and how long until
        a manual run is allowed again. "unavailable" (503) from a bot whose
        chat cog predates it, "outdated" from one without the route."""
        return await self._manager_get(f"/api/guilds/{gid}/memory/listen", {"requested_by": requested_by})

    async def listen_report(self, gid: str, requested_by: str, days: int) -> dict:
        """Her listening runs over the last `days` days (the bot takes 1-30):
        totals with cost, per day, and the latest runs with what became of
        their notes. "unavailable"/"outdated" from a bot without it."""
        return await self._manager_get(
            f"/api/guilds/{gid}/memory/listen/report", {"requested_by": requested_by, "days": days}
        )

    async def tidy(self, gid: str, requested_by: str) -> dict:
        """Suggestions for tidying up the notes: the bot's rules, computed on
        every read, and those of the last review by Claude, plus whether a
        review is running and how long until one may start again.
        "outdated" from a bot without it."""
        return await self._manager_get(f"/api/guilds/{gid}/memory/tidy", {"requested_by": requested_by})

    async def tidy_start(self, gid: str, requested_by: str) -> tuple[int, dict]:
        """Start a review by Claude. The bot answers 202 and runs it in the
        background (up to a few minutes); a 409 carries why not (`busy`,
        `early` with `retry_after`, `empty`, `unavailable`) and is passed
        through."""
        return await self._manager_send(
            "POST", f"/api/guilds/{gid}/memory/tidy", json={"requested_by": requested_by}
        )

    async def tidy_action(self, gid: str, requested_by: str, key: str, action) -> tuple[int, dict]:
        """Apply or dismiss one suggestion. The bot validates `action`; its
        404 (`unknown suggestion`) and 409 (`stale`: a note it names changed
        since) are passed through."""
        return await self._manager_send(
            "POST", f"/api/guilds/{gid}/memory/tidy/{key}",
            json={"requested_by": requested_by, "action": action},
        )

    async def note_add(self, gid: str, requested_by: str, text, about) -> tuple[int, dict]:
        return await self._manager_send(
            "POST", f"/api/guilds/{gid}/memory/notes",
            json={"requested_by": requested_by, "text": text, "about": about},
        )

    async def note_edit(self, gid: str, requested_by: str, nid: int, text) -> tuple[int, dict]:
        return await self._manager_send(
            "PATCH", f"/api/guilds/{gid}/memory/notes/{nid}", json={"requested_by": requested_by, "text": text}
        )

    async def note_delete(self, gid: str, requested_by: str, nid: int) -> tuple[int, dict]:
        return await self._manager_send(
            "DELETE", f"/api/guilds/{gid}/memory/notes/{nid}", params={"requested_by": requested_by}
        )

    async def notes_delete(self, gid: str, requested_by: str, *, about: str | None = None,
                           everything: bool = False) -> tuple[int, dict]:
        """Bulk delete: every note about one user, or (everything=True) all of
        the guild's notes."""
        params = {"requested_by": requested_by}
        if everything:
            params["all"] = "confirm"
        else:
            params["about"] = about
        return await self._manager_send("DELETE", f"/api/guilds/{gid}/memory/notes", params=params)

    async def meta(self) -> dict:
        return await self._get("/api/meta")

    async def health(self) -> dict:
        return await self._get("/api/health")

    async def evals(self) -> dict:
        """The prompt checks: whether a run is going on (with its progress),
        the last result and how long until another may start. Owner tier like
        health: no `requested_by`, the web app enforces the owner. Read like a
        manager call, so a non-JSON answer is an error and a bare 404 is
        "outdated" (a bot without it), a 503 "unavailable"."""
        return await self._manager_get("/api/evals", {})

    async def evals_start(self, body: dict) -> tuple[int, dict]:
        """Start a run of the checks (costs money). The bot answers 202 and
        runs it in the background; its 400s (`invalid runs`, `invalid kinds`,
        `no cases`) and 409s (`busy`, `unavailable`, `early` with
        `retry_after`) are passed through."""
        return await self._manager_send("POST", "/api/evals", json=body)

    async def guilds(self) -> list[dict]:
        return await self._get("/api/guilds")

    async def overview(self, gid: str) -> dict:
        return await self._get(f"/api/guilds/{gid}/overview")

    async def top(self, gid: str, period: str = "all", limit: int | None = None) -> dict:
        return await self._get(f"/api/guilds/{gid}/top", _params(period=period, limit=limit))

    async def channels(self, gid: str, period: str = "all", limit: int | None = None) -> dict:
        return await self._get(f"/api/guilds/{gid}/channels", _params(period=period, limit=limit))

    async def activity(self, gid: str, period: str = "month") -> dict:
        return await self._get(f"/api/guilds/{gid}/activity", {"period": period})

    async def voice(self, gid: str, period: str = "all", limit: int | None = None) -> dict:
        return await self._get(f"/api/guilds/{gid}/voice", _params(period=period, limit=limit))

    async def growth(self, gid: str, period: str = "month") -> dict:
        return await self._get(f"/api/guilds/{gid}/growth", {"period": period})

    async def channel_detail(self, gid: str, cid: str, period: str = "month", limit: int | None = None) -> dict:
        return await self._get(f"/api/guilds/{gid}/channels/{cid}", _params(period=period, limit=limit))

    async def member(self, gid: str, uid: str) -> dict:
        return await self._get(f"/api/guilds/{gid}/members/{uid}")

    async def member_series(self, gid: str, uid: str, period: str = "year") -> dict:
        return await self._get(f"/api/guilds/{gid}/members/{uid}/series", _params(period=period))

    async def quietest(self, gid: str, limit: int | None = None) -> dict:
        return await self._get(f"/api/guilds/{gid}/quietest", _params(limit=limit))

    async def leveling(self, gid: str, limit: int | None = None) -> dict:
        return await self._get(f"/api/guilds/{gid}/leveling", _params(limit=limit))

    async def economy(self, gid: str, limit: int | None = None) -> dict:
        return await self._get(f"/api/guilds/{gid}/economy", _params(limit=limit))

    async def warnings(self, gid: str, limit: int | None = None) -> dict:
        return await self._get(f"/api/guilds/{gid}/warnings", _params(limit=limit))

    async def security(self, gid: str) -> dict:
        return await self._get(f"/api/guilds/{gid}/security")

    async def verification(self, gid: str) -> dict:
        return await self._get(f"/api/guilds/{gid}/verification")

    async def palantir(self, gid: str) -> dict:
        return await self._get(f"/api/guilds/{gid}/palantir")

    async def moderation(self, gid: str) -> dict:
        return await self._get(f"/api/guilds/{gid}/moderation")

    async def features(self, gid: str) -> dict:
        return await self._get(f"/api/guilds/{gid}/features")

    async def user_reminders(self, uid: str) -> dict:
        return await self._get(f"/api/users/{uid}/reminders")

    async def export_status(self, gid: str) -> dict:
        return await self._get(f"/api/guilds/{gid}/export")

    async def export_start(self, gid: str, requested_by: str, weeks: int | None) -> tuple[int, dict]:
        return await self._post(
            f"/api/guilds/{gid}/export", {"requested_by": requested_by, "weeks": weeks}
        )

    async def export_download(self, gid: str, requested_by: str) -> tuple[bytes, str | None]:
        """Not streamed (unlike a proxy that might sit in front of a much
        bigger upstream): the payload is bot-side capped bytes on the same
        host, so a plain buffered GET is simpler than send(stream=True) +
        StreamingResponse/BackgroundTask.

        `requested_by` is the downloader's user id; the bot re-checks their
        Manage Server right live and answers 403 if it's gone, which this
        surfaces as BotAPIError("forbidden")."""
        try:
            resp = await self._client.get(
                f"{self._base_url}/api/guilds/{gid}/export/download",
                params={"requested_by": requested_by},
                headers=self._headers,
                timeout=httpx.Timeout(10.0, read=120.0),
            )
        except httpx.HTTPError as e:
            raise BotAPIError(str(e)) from e
        if resp.status_code == 404:
            raise BotAPIError("not_found")
        if resp.status_code == 401:
            raise BotAPIError("unauthorized")
        if resp.status_code == 403:
            raise BotAPIError("forbidden")
        if resp.status_code == 503:
            raise BotAPIError("unavailable")
        try:
            resp.raise_for_status()
        except httpx.HTTPStatusError as e:
            raise BotAPIError(str(e)) from e
        return resp.content, resp.headers.get("content-disposition")
