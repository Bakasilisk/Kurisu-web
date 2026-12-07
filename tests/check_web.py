"""Offline check of the memory, usage and listening routes: `.venv/bin/python tests/check_web.py`.

The bot API is a fake, the session cookie is signed with a test secret, and
the working directory is a temp folder, so no .env is read and nothing real
is contacted. Exits 1 if a check fails."""
import os, sys, json, base64, tempfile
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(tempfile.mkdtemp())  # no .env here: nothing real is loaded
os.environ.update(SESSION_SECRET="test-secret", WEBAPI_KEY="k", BOT_API_BASE="http://127.0.0.1:1")
sys.path.insert(0, REPO)
import itsdangerous
from fastapi.testclient import TestClient
from app import main
from app.botapi import BotAPIError
fails = 0; n = 0
def ok(c, label):
    global fails, n
    n += 1
    if not c: fails += 1; print("FAIL:", label)

calls = []
class FakeBot:
    mode = "ok"
    extra = {}
    def _gate(self):
        if self.mode != "ok": raise BotAPIError(self.mode)
    async def guilds(self): return [{"id": "500", "name": "Lab", "icon": None}]
    async def top(self, gid, period="all", limit=None): return {"entries": [{"user": {"id": "7", "name": "Rin", "avatar": None}, "count": 3}]}
    async def health(self): return {"started_at": None, "uptime_seconds": None, "latency_ms": None, "guild_count": 1, "member_count": 2, "versions": {"python": "3", "discordpy": "2"}, "cogs": [], "data_files": []}
    async def memory(self, gid, uid):
        calls.append(("memory", gid, uid)); self._gate()
        return {**self.extra, "enabled": True, "note_limit": 200, "notes": [{"id": 1, "text": "<script>alert(1)</script> & tea", "about": None, "by": {"id": "7", "name": "<b>Rin</b>", "avatar": None}, "source": "auto", "ts": "2026-12-06T18:02:11+00:00"}]}
    async def llm_usage(self, gid, uid, period="month"):
        calls.append(("usage", gid, uid, period)); self._gate()
        z = dict(calls=1, failed=0, input=10, output=5, cache_read=0, cache_write=0, searches=0)
        return {"period": period, "since": "2026-12-07", "days": [{"day": "2026-12-07", "cost": 0.5, **z}], "features": [{"feature": "Chat", "model": "m", "cost": None, **z}], "totals": {"cost": 0.5, "unpriced": True, **z}}
    async def llm_usage_all(self, uid, period="month"):
        calls.append(("usage_all", uid)); self._gate()
        r = await self.llm_usage("x", uid, period); r["scopes"] = [{"scope": "global", "guild": None, "cost": 0.1, "calls": 1, "failed": 0}]; return r
    async def memory_set(self, gid, uid, switches): calls.append(("set", gid, uid, switches)); self._gate(); return 200, dict(switches)
    async def note_add(self, gid, uid, text, about): calls.append(("add", gid, uid, text, about)); self._gate(); return 201, {"id": 2}
    async def note_edit(self, gid, uid, nid, text): calls.append(("edit", gid, uid, nid, text)); self._gate(); return 404, {"error": "unknown note"}
    async def note_delete(self, gid, uid, nid): calls.append(("delete", gid, uid, nid)); self._gate(); return 200, {"deleted": 1}
    async def notes_delete(self, gid, uid, *, about=None, everything=False): calls.append(("bulk", gid, uid, about, everything)); self._gate(); return 200, {"deleted": 3}
    # listening: status and report can fail on their own (an older bot)
    listen_mode = "ok"
    status = {"state": "idle", "last": None, "retry_after": 0}
    start = (202, {"state": "running"})
    report = {"model": "claude-fable-5-2", "effort": "medium", "days": 7, "per_day": [], "runs": [],
              "totals": {"runs": 0, "lines": 0, "notes": 0, "notes_kept": 0, "notes_edited": 0, "notes_deleted": 0, "calls": 0, "input": 0, "output": 0, "cost": 0.0, "cost_per_kept_note": None}}
    def _listen_gate(self):
        self._gate()
        if self.listen_mode != "ok": raise BotAPIError(self.listen_mode)
    async def listen_status(self, gid, uid): calls.append(("status", gid, uid)); self._listen_gate(); return dict(self.status)
    async def listen_report(self, gid, uid, days): calls.append(("report", gid, uid, days)); self._listen_gate(); return {**self.report, "days": days}
    async def listen_start(self, gid, uid): calls.append(("start", gid, uid)); self._gate(); return self.start
    async def listen_channel_set(self, gid, uid, cid, excluded):
        calls.append(("channel", gid, uid, cid, excluded)); self._gate()
        return 200, {"id": cid, "name": "lab", "category": None, "excluded": excluded, "eligible": True, "heard": 12, "read_limit": 200}
    # tidy up: the GET can fail on its own (an older bot)
    tidy_mode = "ok"
    tidy_state = {"state": "idle", "available": True, "model": "claude-fable-5-2", "effort": "medium", "reviewed_at": None,
                  "outcome": None, "reviewed_notes": None, "retry_after": 0, "suggestions": []}
    tidy_started = (202, {"state": "running"})
    tidy_done = (200, {"ok": True, "action": "dismiss"})
    async def tidy(self, gid, uid):
        calls.append(("tidy", gid, uid)); self._gate()
        if self.tidy_mode != "ok": raise BotAPIError(self.tidy_mode)
        return json.loads(json.dumps(self.tidy_state))
    async def tidy_start(self, gid, uid): calls.append(("tidy_start", gid, uid)); self._gate(); return self.tidy_started
    async def tidy_action(self, gid, uid, key, action): calls.append(("tidy_action", gid, uid, key, action)); self._gate(); return self.tidy_done

signer = itsdangerous.TimestampSigner("test-secret")
def cookie(session): return signer.sign(base64.b64encode(json.dumps(session).encode())).decode()
ADMIN = {"user": {"id": "42", "username": "mod", "avatar": None}, "accessible_guild_ids": ["500"], "member_guild_ids": ["500"], "is_owner": False}
MEMBER = {**ADMIN, "user": {"id": "43", "username": "pleb", "avatar": None}, "accessible_guild_ids": []}
OWNER = {**ADMIN, "user": {"id": "1", "username": "boss", "avatar": None}, "is_owner": True}
F = {"X-Requested-With": "fetch"}
writes = [("PUT", "/guild/500/data/memory", {"enabled": False}), ("POST", "/guild/500/data/memory/notes", {"text": "t", "about": "7"}),
          ("PATCH", "/guild/500/data/memory/notes/5", {"text": "t"}), ("DELETE", "/guild/500/data/memory/notes/5", None),
          ("DELETE", "/guild/500/data/memory/notes?about=7", None), ("DELETE", "/guild/500/data/memory/notes?all=confirm", None),
          ("PUT", "/guild/500/data/memory/channels/80", {"excluded": True}), ("POST", "/guild/500/data/memory/listen", None),
          ("POST", "/guild/500/data/memory/tidy", None), ("POST", "/guild/500/data/memory/tidy/0123456789abcdef", {"action": "apply"})]
reads = ["/guild/500/memory", "/guild/500/usage", "/guild/500/data/usage", "/guild/500/data/memory/listen", "/guild/500/data/memory/listen/report",
         "/guild/500/data/memory/tidy"]

with TestClient(main.app, base_url="https://testserver", follow_redirects=False) as client:
    bot = FakeBot(); main.app.state.bot_api = bot
    def req(method, path, session=None, headers=None, body=None):
        client.cookies.clear()
        if session is not None: client.cookies.set("session", cookie(session))
        return client.request(method, path, headers=headers or {}, json=body)
    # logged out / member / other guild: nothing reaches the bot
    for path in reads:
        r = req("GET", path); ok(r.status_code in (302, 307) and r.headers["location"] == "/login", f"anon {path}: {r.status_code}")
        ok(req("GET", path, MEMBER).status_code == 403, f"member {path}")
        ok(req("GET", path.replace("500", "600"), ADMIN).status_code == 403, f"other guild {path}")
    for method, path, body in writes:
        r = req(method, path, None, F, body); ok(r.status_code in (302, 307), f"anon {method} {path}: {r.status_code}")
        ok(req(method, path, MEMBER, F, body).status_code == 403, f"member {method} {path}")
        ok(req(method, path.replace("500", "600"), ADMIN, F, body).status_code == 403, f"other guild {method} {path}")
        ok(req(method, path, ADMIN, None, body).status_code == 400, f"no header {method} {path}")
    ok(calls == [], f"refused requests never reached the bot: {calls}")
    # admin: pages render, uid from the session
    r = req("GET", "/guild/500/memory", ADMIN)
    ok(r.status_code == 200 and ("memory", "500", "42") in calls, "memory page")
    ok("<script>alert(1)" not in r.text and "&lt;script&gt;alert(1)&lt;/script&gt; &amp; tea" in r.text and "<b>Rin</b>" not in r.text, "note text and names escaped")
    ok('href="/guild/500/memory"' in r.text and 'href="/guild/500/usage"' in r.text, "tabs shown to admin")
    r = req("GET", "/guild/500/usage?period=year", ADMIN)
    ok(r.status_code == 200 and calls[-1] == ("usage", "500", "42", "year") and "no price" in r.text and "$0.50" in r.text, "usage page")
    req("GET", "/guild/500/usage?period=bogus", ADMIN); ok(calls[-1][3] == "month", "bad period falls back")
    r = req("GET", "/guild/500/data/usage?period=week", ADMIN)
    ok(r.status_code == 200 and set(r.json()) == {"period", "days"}, "data usage shape")
    # a uid in the URL or body cannot replace the session's
    calls.clear()
    req("GET", "/guild/500/memory?requested_by=1&uid=1", ADMIN); ok(calls[-1][2] == "42", "query uid ignored")
    req("POST", "/guild/500/data/memory/notes?requested_by=1", ADMIN, F, {"text": "t", "about": None, "requested_by": "1"})
    ok(calls[-1] == ("add", "500", "42", "t", None), f"body uid ignored: {calls[-1]}")
    # writes pass arguments and bot status through
    r = req("PUT", "/guild/500/data/memory", ADMIN, F, {"enabled": False}); ok(r.status_code == 200 and r.json() == {"enabled": False} and calls[-1] == ("set", "500", "42", {"enabled": False}), "toggle")
    r = req("PUT", "/guild/500/data/memory", ADMIN, F, {"listening": False, "requested_by": "1", "junk": 1}); ok(r.status_code == 200 and calls[-1] == ("set", "500", "42", {"listening": False}), "listening switch: only known keys forwarded, user from session")
    r = req("GET", "/guild/500/memory", ADMIN); ok("listen-toggle" not in r.text and "memory-toggle" in r.text, "older bot without listening: no second switch")
    FakeBot.extra = {"listening": False}
    r = req("GET", "/guild/500/memory", ADMIN); ok('id="listen-toggle" data-enabled="false"' in r.text and 'id="memory-toggle" data-enabled="true"' in r.text, "listening switch rendered with its state")
    FakeBot.extra = {"listening": True}; real_memory = FakeBot.memory
    async def off_memory(self, gid, uid): d = await real_memory(self, gid, uid); d["enabled"] = False; d["notes"][0]["ts"] = None; return d
    FakeBot.memory = off_memory
    r = req("GET", "/guild/500/memory", ADMIN); ok(r.status_code == 200 and 'id="memory-toggle" data-enabled="false"' in r.text and 'id="listen-toggle" data-enabled="true"' in r.text and "Kurisu, from a message by &lt;b&gt;Rin&lt;/b&gt;</p>" in r.text, "memory off, listening on: states for the script; note without a date still renders, name escaped")
    FakeBot.memory = real_memory
    # --- listening: button, channel list, report
    r = req("GET", "/guild/500/memory", ADMIN); t = r.text
    ok(r.status_code == 200 and 'id="listen-now"' in t and 'data-state="idle"' in t and 'id="listen-report"' in t and "No runs in this period." in t and "Last 7 days · claude-fable-5-2, effort medium" in t, "listening on: button and report shown")
    ok(("status", "500", "42") in calls and ("report", "500", "42", 7) in calls, "status and report asked with the session's user")
    ok('id="listen-channels"' not in t or 'class="channel-item"' not in t, "bot without a channel list: no rows")
    FakeBot.status = {"state": "running", "last": {"outcome": "quiet", "lines": 3, "channels": 1, "notes": 0, "at": "2026-12-07T10:00:00+00:00", "via": "web", "min_lines": 5, "note_ids": []}, "retry_after": 600}
    FakeBot.extra = {"listening": True, "channels_counted_at": "2020-01-02T03:04:00+00:00", "channels": [
        {"id": "80", "name": "<i>lab</i>", "category": "Science", "excluded": False, "eligible": True, "heard": 150, "read_limit": 200},
        {"id": "81", "name": "games", "category": "Science", "excluded": True, "eligible": True, "heard": 0, "read_limit": None},
        {"id": "82", "name": "lobby", "category": None, "excluded": False, "eligible": True, "heard": 1, "read_limit": 100},
        {"id": "999", "name": None, "category": None, "excluded": True, "eligible": False, "heard": 0, "read_limit": None}]}
    FakeBot.report = {**FakeBot.report, "per_day": [{"day": "2026-12-07", "runs": 2, "lines": 1234, "notes": 3, "calls": 2, "input": 20000, "output": 900, "cost": 0.004}],
        "runs": [{"at": "2026-12-07T10:00:00+00:00", "via": "web", "outcome": "ok", "lines": 1200, "channels": 4, "notes": 3, "min_lines": 5, "note_ids": [1, 2, 3], "notes_kept": 1, "notes_edited": 1, "notes_deleted": 1},
                 {"at": "2026-12-07T04:00:00+00:00", "via": "auto", "outcome": "quiet", "lines": 34, "channels": 2, "notes": 0, "min_lines": 20, "note_ids": [], "notes_kept": 0, "notes_edited": 0, "notes_deleted": 0}],
        "totals": {"runs": 2, "lines": 1234, "notes": 3, "notes_kept": 1, "notes_edited": 1, "notes_deleted": 1, "calls": 2, "input": 20000, "output": 900, "cost": 0.004, "cost_per_kept_note": 0.004}}
    r = req("GET", "/guild/500/memory", ADMIN); t = r.text
    ok('data-state="running"' in t and "Last run 2026-12-07 10:00 UTC (from the dashboard): too little to read (3 usable lines; she needs 5)." in t, "running state and the last run's caption")
    ok(t.count('class="channel-item"') == 4 and 'data-channel="80" data-excluded="false"' in t and 'data-channel="81" data-excluded="true"' in t and 'data-channel="999" data-excluded="true" data-orphan' in t and "<i>lab</i>" not in t and "&lt;i&gt;lab&lt;/i&gt;" in t, "channel rows with their state; names escaped")
    ok('data-counted="window"' in t and "Counted 2020-01-02 03:04 UTC." in t and "150 lines in the last 6 hours · next run reads the newest 200 (busiest channel)" in t and "1 line in the last 6 hours · next run reads the newest 100" in t and "No lines in the last 6 hours" in t, "what she counted and how far the next run reads")
    ok("No runs in this period." not in t.split('id="report-content"')[0].split('id="report-empty"')[1][:60] and "&lt;$0.01" in t and "1,234" in t and "3 (1 kept, 1 edited, 1 deleted)" in t and "34 lines, needs 20" in t and "Too little to read" in t and "1,200 lines in 4 channels" in t, "report: tiles, days and runs worded")
    FakeBot.listen_mode = "unavailable"
    r = req("GET", "/guild/500/memory", ADMIN); ok(r.status_code == 200 and 'id="listen-now"' not in r.text and 'id="listen-report"' not in r.text and 'id="listen-toggle"' in r.text and r.text.count('class="channel-item"') == 4, "bot without status/report: page renders without button and report")
    FakeBot.listen_mode = "outdated"
    ok(req("GET", "/guild/500/memory", ADMIN).status_code == 200 and req("GET", "/guild/500/data/memory/listen", ADMIN).status_code == 503 and req("GET", "/guild/500/data/memory/listen/report", ADMIN).json() == {"error": "outdated"}, "outdated bot: page fine, data routes 503")
    FakeBot.listen_mode = "forbidden"; ok(req("GET", "/guild/500/data/memory/listen", ADMIN).status_code == 403 and req("GET", "/guild/500/data/memory/listen/report", ADMIN).status_code == 403, "bot 403 on listening data -> 403")
    FakeBot.listen_mode = "boom"; ok(req("GET", "/guild/500/data/memory/listen", ADMIN).status_code == 502 and req("GET", "/guild/500/data/memory/listen/report", ADMIN).status_code == 502, "other errors on listening data -> 502")
    FakeBot.listen_mode = "ok"; FakeBot.extra = {}; calls.clear()
    r = req("GET", "/guild/500/memory", ADMIN); ok('id="listen-now"' not in r.text and 'id="listen-report"' not in r.text and not [c for c in calls if c[0] in ("status", "report")], "bot without the listening switch: neither asked nor shown")
    # data routes
    r = req("GET", "/guild/500/data/memory/listen?requested_by=1", ADMIN); d = r.json()
    ok(r.status_code == 200 and calls[-1] == ("status", "500", "42") and d["state"] == "running" and d["retry_after"] == 600 and d["text"].startswith("Last run 2026-12-07 10:00 UTC (from the dashboard): too little"), f"status passes through with the caption {d}")
    FakeBot.status = {"state": "idle", "last": None, "retry_after": 0}
    ok(req("GET", "/guild/500/data/memory/listen", ADMIN).json() == {"state": "idle", "last": None, "retry_after": 0}, "status without a run: no caption")
    for q, want in (("", 7), ("?days=14", 14), ("?days=30", 30), ("?days=8", 7), ("?days=x", 7), ("?days=-14", 7), ("?days=9999999999999999999999", 7)):
        r = req("GET", "/guild/500/data/memory/listen/report" + q, ADMIN); ok(r.status_code == 200 and calls[-1] == ("report", "500", "42", want) and r.json()["days"] == want, f"report days '{q}' -> {want}")
    d = r.json(); ok(set(d) == {"days", "head", "tiles", "per_day", "runs", "empty", "fates_note"} and len(d["tiles"]) == 5 and d["runs"][0] == {"when": "2026-12-07 10:00 UTC", "via": "Dashboard", "outcome": "Done", "read": "1,200 lines in 4 channels", "notes": "3 (1 kept, 1 edited, 1 deleted)"}, f"report sent worded {d['runs'][0]}")
    r = req("POST", "/guild/500/data/memory/listen", ADMIN, F, {"requested_by": "1"}); ok(r.status_code == 202 and r.json() == {"state": "running"} and calls[-1] == ("start", "500", "42"), "listen now: 202 passed through, user from the session")
    FakeBot.start = (409, {"error": "early", "retry_after": 300}); r = req("POST", "/guild/500/data/memory/listen", ADMIN, F); ok(r.status_code == 409 and r.json() == {"error": "early", "retry_after": 300}, "listen now: the bot's refusal passes through"); FakeBot.start = (202, {"state": "running"})
    r = req("PUT", "/guild/500/data/memory/channels/80", ADMIN, F, {"excluded": True, "counted": "window", "requested_by": "1"}); d = r.json()
    ok(r.status_code == 200 and calls[-1] == ("channel", "500", "42", "80", True) and d["excluded"] is True and d["depth"] == "12 lines in the last 6 hours", f"exclude a channel: answer carries the caption {d}")
    r = req("PUT", "/guild/500/data/memory/channels/80", ADMIN, F, {"excluded": False, "counted": "nonsense"}); ok(r.json()["depth"] == "12 new since her last run · next run reads the newest 200 (busiest channel)" and calls[-1][4] is False, "include: unknown count mode falls back")
    r = req("PUT", "/guild/500/data/memory/channels/80", ADMIN, F, {"junk": 1}); ok(calls[-1] == ("channel", "500", "42", "80", None), "a missing excluded is the bot's to refuse")
    calls.clear()
    for cid in ("abc", "80x", "-1", "8.0", "%2e%2e"):
        ok(req("PUT", f"/guild/500/data/memory/channels/{cid}", ADMIN, F, {"excluded": True}).status_code in (400, 404), f"channel id '{cid}' refused")
    ok(calls == [] and req("PUT", "/guild/600/data/memory/channels/abc", ADMIN, F, {"excluded": True}).status_code == 403, "bad channel ids never reach the bot; access is still checked first")
    FakeBot.extra = {}
    r = req("POST", "/guild/500/data/memory/notes", ADMIN, F, {"text": "hi", "about": "7"}); ok(r.status_code == 201 and calls[-1] == ("add", "500", "42", "hi", "7"), "add")
    r = req("PATCH", "/guild/500/data/memory/notes/5", ADMIN, F, {"text": "x"}); ok(r.status_code == 404 and r.json() == {"error": "unknown note"} and calls[-1] == ("edit", "500", "42", 5, "x"), "edit passes 404 through")
    r = req("DELETE", "/guild/500/data/memory/notes/5", ADMIN, F); ok(r.status_code == 200 and calls[-1] == ("delete", "500", "42", 5), "delete")
    r = req("DELETE", "/guild/500/data/memory/notes?about=7", ADMIN, F); ok(calls[-1] == ("bulk", "500", "42", "7", False), "bulk about")
    r = req("DELETE", "/guild/500/data/memory/notes?all=confirm", ADMIN, F); ok(calls[-1] == ("bulk", "500", "42", None, True), "bulk all")
    calls.clear()
    for q in ("", "?all=yes", "?all=confirm&about=7", "?about=abc", "?about=7%2F..%2Fx"):
        ok(req("DELETE", "/guild/500/data/memory/notes" + q, ADMIN, F).status_code == 400, f"bulk bad '{q}'")
    ok(req("PATCH", "/guild/500/data/memory/notes/abc", ADMIN, F, {"text": "x"}).status_code == 422, "non-integer note id")
    r = req("POST", "/guild/500/data/memory/notes", ADMIN, {**F, "Content-Type": "application/json"}); ok(True, "")
    ok(calls == [("add", "500", "42", None, None)] or calls == [], f"malformed never reached the bot except empty add: {calls}")
    # --- tidy up: section, states, data routes
    from html.parser import HTMLParser
    class Tidy(HTMLParser):
        """What memory.js reads off the section: #tidy's data-*, each card's
        data-key / data-armed, the button's disabled, the cooldown part."""
        def __init__(self, page):
            super().__init__(); self.el = {}; self.cards = []; self._in = None; self.feed(page)
        def handle_starttag(self, tag, attrs):
            a = dict(attrs)
            if a.get("id"): self.el[a["id"]] = {**a, "text": ""}; self._in = a["id"]
            if "tidy-card" in (a.get("class") or "").split(): self.cards.append((a.get("data-key"), a.get("data-armed")))
        def handle_endtag(self, tag): self._in = None
        def handle_data(self, data):
            if self._in: self.el[self._in]["text"] += data
        def section(self):
            d = self.el.get("tidy") or {}
            return d.get("data-state"), d.get("data-ready"), d.get("data-retry-after")
        def disabled(self): return "disabled" in self.el.get("tidy-start", {})
        def cooldown(self): return (self.el.get("tidy-cooldown") or {}).get("text")
    calls.clear()
    r = req("GET", "/guild/500/memory", ADMIN); t = r.text
    v = Tidy(t); ok(v.section() == ("idle", "true", "0") and not v.disabled() and v.cooldown() is None and v.cards == [], f"tidy: the attributes memory.js reads, idle {v.section()}")
    ok(r.status_code == 200 and ("tidy", "500", "42") in calls and 'id="tidy"' in t and "Not reviewed yet." in t and "Nothing to tidy up so far. A review lets Claude look" in t and 'id="tidy-empty">' in t
       and "A review sends this server&#39;s notes to Claude once (claude-fable-5-2, effort medium). It costs a few cents and changes nothing by itself." in t, "tidy: never reviewed, nothing found: the invitation")
    ok(t.index('id="tidy"') < t.index('id="note-add"') and 'id="tidy-start">Review notes</button>' in t, "tidy: above the add form, button enabled")
    X = "<img src=x onerror=alert(1)>"
    real_memory = FakeBot.memory
    async def tidy_memory(self, gid, uid):
        d = await real_memory(self, gid, uid)
        d["notes"] += [{"id": 7, "text": "Likes tea.", "about": {"id": "7", "name": "Rin"}, "by": None, "source": "auto", "ts": None},
                       {"id": 9, "text": "x", "about": {"id": "9", "name": "Unknown"}, "by": None, "source": "auto", "ts": None}]
        return d
    FakeBot.memory = tidy_memory
    S = lambda key, kind, source, about, notes, **k: {"key": key, "kind": kind, "source": source, "rule": None, "about": about, "notes": notes, "keep": None, "text": None, "reason": None, **k}
    NT = lambda i, text="Likes tea.": {"id": i, "text": text, "source": "auto"}
    FakeBot.tidy_state = {**FakeBot.tidy_state, "outcome": "ok", "reviewed_at": "2026-12-07T14:03:00+00:00", "reviewed_notes": 42, "suggestions": [
        S("a" * 16, "delete", "rule", "7", [NT(8), NT(10)], rule="duplicate", keep=NT(7)),
        S("b" * 16, "delete", "rule", "9", [NT(9, "x")], rule="left"),
        S("c" * 16, "rewrite", "review", None, [NT(1, X), NT(2)], text="Tea " + X, reason="Why " + X),
        S("d" * 16, "rewrite", "review", "7", [NT(7)], text="Likes green tea.", reason="Clearer."),
        S("e" * 16, "delete", "review", "8", [NT(11)], reason="Old news."),
        S("nothex", "delete", "rule", None, [NT(3)], rule="left"), "junk"]}
    r = req("GET", "/guild/500/memory", ADMIN); t = r.text; FakeBot.memory = real_memory
    cards = t.split('class="tidy-card"')[1:]
    v = Tidy(t)
    ok(v.cards == [("a" * 16, "Delete 2 notes?"), ("b" * 16, "Delete this note?"), ("c" * 16, "Replace 2 notes?"), ("d" * 16, ""), ("e" * 16, "Delete this note?")] and v.section() == ("idle", "true", "0"), f"tidy cards: data-key and armed label as memory.js reads them {v.cards}")
    ok(r.status_code == 200 and len(cards) == 5 and "nothex" not in t and 'id="tidy-empty" hidden>' in t and "Last review: 2026-12-07 14:03 UTC, 42 notes read." in t, f"tidy: five cards in the bot's order, a bad key dropped, empty line hidden ({len(cards)})")
    ok('data-armed="Delete 2 notes?"' in cards[0] and ">Delete</span>" in cards[0] and "Same as #7</span>" in cards[0] and "Says" not in cards[0] and "They say the same as note #7, which stays." in cards[0] and '<a href="/guild/500/member/7">Rin</a>' in cards[0] and ">Rule</span>" in cards[0] and "button-danger button-sm\" data-tidy-apply" in cards[0], "tidy card: rule duplicate")
    ok('data-armed="Delete this note?"' in cards[1] and "About Unknown member <span class=\"caption\">ID 9</span>" in cards[1] and "This member is no longer on the server." in cards[1], "tidy card: rule left, unnamed member")
    ok(">Merge</span>" in cards[2] and 'data-armed="Replace 2 notes?"' in cards[2] and "About the server" in cards[2] and ">Becomes</span>" in cards[2] and "Claude&#39;s review" in cards[2] and "button-quiet button-sm\" data-tidy-apply" in cards[2], "tidy card: merge")
    ok(X not in t and "&lt;img src=x onerror=alert(1)&gt;" in cards[2] and "Tea &lt;img" in cards[2] and "Why &lt;img" in cards[2], "tidy card: note text, new text and reason escaped")
    ok(">Reword</span>" in cards[3] and 'data-armed=""' in cards[3] and "Clearer." in cards[3], "tidy card: a single note reworded doesn't arm")
    ok(">Delete</span>" in cards[4] and "Old news." in cards[4] and "About Unknown member <span class=\"caption\">ID 8</span>" in cards[4], "tidy card: review delete; a member without notes here is unnamed")
    FakeBot.tidy_state = {**FakeBot.tidy_state, "suggestions": []}
    t = req("GET", "/guild/500/memory", ADMIN).text; ok('id="tidy-empty">Nothing to tidy up.</p>' in t, "tidy: nothing to tidy up after a review")
    for change, want, attrs, status, cooldown, label in (
            (dict(state="running"), "Reviewing…</button>", ("running", "true", "0"), "Last review: 2026-12-07 14:03 UTC, 42 notes read.", None, "running"),
            (dict(retry_after=600), "Review notes</button>", ("idle", "true", "600"), "Last review: 2026-12-07 14:03 UTC, 42 notes read.", "The next one is possible in about 10 minutes.", "cooldown"),
            (dict(available=False), "Reviews need an API key for Claude, and the bot has none.", ("idle", "false", "0"), "Last review: 2026-12-07 14:03 UTC, 42 notes read.", None, "no API key"),
            (dict(outcome="failed", retry_after=60), "Review notes</button>", ("idle", "true", "60"), "The last review failed.", "The next one is possible in about 1 minute.", "failed")):
        FakeBot.tidy_state = {**FakeBot.tidy_state, **change}
        t = req("GET", "/guild/500/memory", ADMIN).text; v = Tidy(t)
        ok(v.disabled() and want in t and v.section() == attrs and v.el["tidy-status"]["text"].strip() == status and v.cooldown() == cooldown,
           f"tidy button disabled: {label} {v.section()} {v.el['tidy-status']['text'].strip()!r} {v.cooldown()!r}")
        FakeBot.tidy_state = {**FakeBot.tidy_state, "state": "idle", "retry_after": 0, "available": True, "outcome": "ok"}
    async def no_notes(self, gid, uid): d = await real_memory(self, gid, uid); d["notes"] = []; return d
    FakeBot.memory = no_notes
    t = req("GET", "/guild/500/memory", ADMIN).text; FakeBot.memory = real_memory
    v = Tidy(t); ok(v.disabled() and v.section() == ("idle", "false", "0") and "There are no notes, so there is nothing to review." in t, "tidy: zero notes, nothing to review")
    # each of the page's extra calls fails on its own, with all of them made
    FakeBot.extra = {"listening": True}; FakeBot.tidy_mode = "outdated"; calls.clear()
    r = req("GET", "/guild/500/memory", ADMIN)
    ok(r.status_code == 200 and {c[0] for c in calls} >= {"tidy", "status", "report"} and 'id="listen-now"' in r.text and 'id="listen-report"' in r.text and 'id="tidy"' not in r.text, "tidy fails, listening succeeds: button and report kept, no tidy section")
    FakeBot.tidy_mode = "ok"; FakeBot.listen_mode = "unavailable"; calls.clear()
    r = req("GET", "/guild/500/memory", ADMIN)
    ok(r.status_code == 200 and {c[0] for c in calls} >= {"tidy", "status", "report"} and 'id="listen-now"' not in r.text and 'id="listen-report"' not in r.text and 'id="tidy"' in r.text and 'id="listen-toggle"' in r.text, "listening fails, tidy succeeds: the tidy section kept")
    FakeBot.listen_mode = "ok"; FakeBot.extra = {}
    for mode in ("outdated", "unavailable", "forbidden", "boom"):
        FakeBot.tidy_mode = mode
        r = req("GET", "/guild/500/memory", ADMIN); ok(r.status_code == 200 and 'id="tidy"' not in r.text and 'id="memory-toggle"' in r.text and 'id="note-add"' in r.text, f"tidy call fails ({mode}): page without the section")
    FakeBot.tidy_mode = "outdated"; ok(req("GET", "/guild/500/data/memory/tidy", ADMIN).json() == {"error": "outdated"}, "tidy poll: older bot 503")
    FakeBot.tidy_mode = "forbidden"; ok(req("GET", "/guild/500/data/memory/tidy", ADMIN).status_code == 403, "tidy poll: bot 403 -> 403")
    FakeBot.tidy_mode = "boom"; ok(req("GET", "/guild/500/data/memory/tidy", ADMIN).status_code == 502, "tidy poll: other errors 502")
    FakeBot.tidy_mode = "ok"; FakeBot.tidy_state = {**FakeBot.tidy_state, "state": "running"}
    r = req("GET", "/guild/500/data/memory/tidy?requested_by=1", ADMIN); d = r.json()
    ok(r.status_code == 200 and calls[-1] == ("tidy", "500", "42") and d["state"] == "running" and d["blocked"] is True and set(d) >= {"status", "hint", "empty", "suggestions"}, f"tidy poll: the view as JSON, user from the session {sorted(d)}")
    FakeBot.tidy_state = {**FakeBot.tidy_state, "state": "idle"}
    r = req("POST", "/guild/500/data/memory/tidy", ADMIN, F, {"requested_by": "1"}); ok(r.status_code == 202 and r.json() == {"state": "running"} and calls[-1] == ("tidy_start", "500", "42"), "tidy start: 202 passed through, user from the session")
    for answer in ((409, {"error": "early", "retry_after": 300}), (409, {"error": "busy"}), (409, {"error": "empty"}), (409, {"error": "unavailable"})):
        FakeBot.tidy_started = answer; r = req("POST", "/guild/500/data/memory/tidy", ADMIN, F); ok((r.status_code, r.json()) == answer, f"tidy start: {answer[1]['error']} passed through")
    FakeBot.tidy_started = (202, {"state": "running"})
    K = "0123456789abcdef"
    r = req("POST", f"/guild/500/data/memory/tidy/{K}", ADMIN, F, {"action": "apply", "requested_by": "1", "key": "f" * 16, "text": "x"})
    ok(r.status_code == 200 and calls[-1] == ("tidy_action", "500", "42", K, "apply"), f"tidy action: only `action` forwarded, user and key from the session and URL {calls[-1]}")
    r = req("POST", f"/guild/500/data/memory/tidy/{K}", ADMIN, F, {}); ok(calls[-1] == ("tidy_action", "500", "42", K, None), "tidy action: a missing action is the bot's to refuse")
    for answer in ((404, {"error": "unknown suggestion"}), (409, {"error": "stale"}), (400, {"error": "bad action"}), (200, {"ok": True, "action": "apply", "deleted": [31], "note": None})):
        FakeBot.tidy_done = answer; r = req("POST", f"/guild/500/data/memory/tidy/{K}", ADMIN, F, {"action": "dismiss"}); ok((r.status_code, r.json()) == answer, f"tidy action: {answer} passed through")
    calls.clear()
    for key in ("abc", "0123456789abcdeg", "0123456789abcdef0", "0123456789abcde", "%2e%2e", "0123456789abcde%2F"):
        # (a trailing "/" gets Starlette's slash redirect, 307, before any route)
        ok(req("POST", f"/guild/500/data/memory/tidy/{key}", ADMIN, F, {"action": "apply"}).status_code in (400, 404, 405, 307), f"tidy key '{key}' refused")
    ok(calls == [] and req("POST", "/guild/600/data/memory/tidy/abc", ADMIN, F, {"action": "apply"}).status_code == 403 and req("POST", "/guild/500/data/memory/tidy/abc", None, F).status_code in (302, 307), "bad tidy keys never reach the bot; access is still checked first")
    FakeBot.tidy_state = {**FakeBot.tidy_state, "outcome": None, "reviewed_at": None, "reviewed_notes": None}
    # bot says no / is old / chat off
    bot.mode = "forbidden"
    ok(req("GET", "/guild/500/memory", ADMIN).status_code == 403 and req("GET", "/guild/500/usage", ADMIN).status_code == 403, "bot 403 -> 403 page")
    ok(req("GET", "/guild/500/data/usage", ADMIN).status_code == 403, "bot 403 -> data 403")
    bot.mode = "outdated"
    r = req("GET", "/guild/500/memory", ADMIN); ok(r.status_code == 200 and "needs updating" in r.text and "note-add" not in r.text, "outdated memory page")
    r = req("GET", "/guild/500/usage", ADMIN); ok(r.status_code == 200 and "needs updating" in r.text, "outdated usage page")
    r = req("PUT", "/guild/500/data/memory", ADMIN, F, {"enabled": True}); ok(r.status_code == 503 and r.json() == {"error": "outdated"}, "outdated write 503")
    ok(req("POST", "/guild/500/data/memory/listen", ADMIN, F).status_code == 503 and req("PUT", "/guild/500/data/memory/channels/80", ADMIN, F, {"excluded": True}).status_code == 503, "outdated listening writes 503")
    ok(req("POST", "/guild/500/data/memory/tidy", ADMIN, F).json() == {"error": "outdated"} and req("POST", "/guild/500/data/memory/tidy/0123456789abcdef", ADMIN, F, {"action": "apply"}).status_code == 503, "outdated tidy writes 503")
    bot.mode = "unavailable"
    r = req("GET", "/guild/500/memory", ADMIN); ok(r.status_code == 200 and "isn't running" in r.text, "chat off")
    bot.mode = "boom"
    ok(req("GET", "/guild/500/memory", ADMIN).status_code == 502 and req("DELETE", "/guild/500/data/memory/notes/5", ADMIN, F).status_code == 502, "other errors 502")
    # /bot
    bot.mode = "ok"; calls.clear()
    ok(req("GET", "/bot", ADMIN).status_code == 403 and calls == [], "non-owner /bot 403, bot not asked")
    r = req("GET", "/bot", OWNER); ok(r.status_code == 200 and ("usage_all", "1") in calls and "No server (reminders)" in r.text, "owner sees all usage")
    bot.mode = "outdated"
    r = req("GET", "/bot", OWNER); ok(r.status_code == 200 and "may need updating" in r.text, "/bot survives an old bot")
real_edit = FakeBot.note_edit
async def good_edit(self, gid, uid, nid, text): return 200, {"id": nid, "text": text, "source": "mod", "by": {"id": uid, "name": "Mod"}, "channel": {"id": "9", "name": "general"}, "ts": "2026-12-07T10:00:00+00:00"}
FakeBot.note_edit = good_edit
r = req("PATCH", "/guild/500/data/memory/notes/5", ADMIN, F, {"text": "t"}); ok(r.status_code == 200 and r.json()["origin"] == "Entered by Mod, originally overheard in #general · 2026-12-07", f"edit answer carries the caption {r.text[:120]}")
FakeBot.note_edit = real_edit
r = req("PATCH", "/guild/500/data/memory/notes/5", ADMIN, F, {"text": "t"}); ok(r.status_code != 200 and "origin" not in r.json(), f"refused edit passes through unchanged {r.status_code}")
from app.notes import note_origin as NO
U = {"name": "Rin"}
ok(NO({"source": "auto", "by": U, "ts": "2026-12-06T18:02:11+00:00"}) == "Kurisu, from a message by Rin · 2026-12-06", "origin: from a question")
ok(NO({"source": "listen", "by": U, "channel": {"id": "1", "name": "general"}, "ts": "2026-12-06T1"}) == "Kurisu, overheard in #general, from a message by Rin · 2026-12-06", "origin: overheard")
ok(NO({"source": "listen", "by": U, "channel": {"id": "1", "name": None}, "ts": None}) == "Kurisu, overheard, from a message by Rin", "origin: channel gone, no date")
ok(NO({"source": "mod", "by": U, "channel": {"id": "1", "name": "general"}, "ts": "2026-12-07T1"}) == "Entered by Rin, originally overheard in #general · 2026-12-07" and NO({"source": "mod", "by": U, "channel": None}) == "Entered by Rin" and NO({"source": "mod"}) == "Entered by Unknown", "origin: mod, with and without channel")
# --- wording helpers (app.notes)
from app import notes as N
CH = lambda **k: {"id": "1", "name": "a", "category": None, "excluded": False, "eligible": True, **k}
g = N.channel_groups([CH(category="A"), CH(category="A"), CH(), CH(category="A"), CH(eligible=False), CH(category="B", eligible=False)])
ok([(x["category"], x["orphan"], len(x["channels"])) for x in g] == [("A", False, 2), (None, False, 1), ("A", False, 1), (None, True, 2)] and N.channel_groups([]) == [] and N.channel_groups(None) == [], "channel groups: runs by category in server order, stale exclusions last")
ok(N.memory_count_mode({}) == "since_run" and N.memory_count_mode(None) == "since_run" and N.memory_count_mode({"channels_counted_at": None}) == "uncounted" and N.memory_count_mode({"channels_counted_at": "2026-12-07T10:00:00+00:00"}) == "window", "count mode from the bot's answer")
from datetime import datetime, timezone
today = datetime.now(timezone.utc).replace(hour=3, minute=4).isoformat()
ok(N.channels_counted({}) == "" and N.channels_counted({"channels_counted_at": None}).startswith("Not counted yet") and N.channels_counted({"channels_counted_at": "garbage"}).startswith("Not counted yet") and N.channels_counted({"channels_counted_at": today}) == "Counted 03:04 UTC." and N.channels_counted({"channels_counted_at": "2020-01-02T05:04:00+02:00"}) == "Counted 2020-01-02 03:04 UTC.", "counted caption: today short, other days dated, in UTC")
D = N.channel_depth
ok(D({"name": "a"}) == "" and D(CH(heard=5, eligible=False), "window") == "" and D(CH(heard=0, read_limit=None)) == "Nothing new since her last run" and D(CH(heard=7, read_limit=100)) == "7 new since her last run · next run reads the newest 100", "depth: older bot, stale exclusion, since-run wording")
ok(D(CH(heard=1, read_limit=200), "window") == "1 line in the last 6 hours · next run reads the newest 200 (busiest channel)" and D(CH(heard=0, read_limit=None), "window") == "No lines in the last 6 hours" and D(CH(heard=9, read_limit=100, excluded=True), "window") == "9 lines in the last 6 hours", "depth: window wording; an excluded channel has no next read")
ok(D(CH(heard=0, read_limit=None), "uncounted") == "" and D(CH(heard=0, read_limit=100), "uncounted") == "Next run reads the newest 100", "depth: not counted yet")
L = N.listen_result
AT = "2026-12-07T10:00:00+00:00"
ok(L(None) == "" and L("x") == "" and L({}) == "Last run." and L({"at": AT, "via": "auto", "outcome": "ok", "lines": 1, "channels": 1, "notes": 1}) == "Last run 2026-12-07 10:00 UTC (automatic): read 1 line in 1 channel, kept 1 note." and L({"at": "bad", "via": "discord", "outcome": "ok", "lines": 1200, "channels": 3, "notes": 0}) == "Last run (from Discord): read 1,200 lines in 3 channels, kept 0 notes.", "last run: ok wording")
ok(L({"outcome": "quiet", "lines": 0, "min_lines": 20}) == "Last run: too little to read (no usable lines; she needs 20)." and L({"outcome": "quiet", "lines": 4}) == "Last run: too little to read (4 usable lines)." and L({"outcome": "quiet", "lines": 4, "min_lines": True}).endswith("(4 usable lines).") and "didn't go through" in L({"outcome": "failed"}) and L({"outcome": "off"}) == "Last run: listening was off." and L({"outcome": "disabled"}) == "Last run: memory was off." and L({"outcome": "new-thing", "via": "x"}) == "Last run.", "last run: other outcomes")
ok([N.usd(x) for x in (None, 0, 0.004, 0.01, 1234.5)] == ["—", "$0.00", "<$0.01", "$0.01", "$1,234.50"], "usd")
V = N.listen_report_view
e = V({})
ok(e["days"] == 7 and e["head"] == "Last 7 days" and e["empty"] == "No runs in this period." and e["runs"] == [] and e["per_day"] == [] and [t["value"] for t in e["tiles"]] == ["0", "0", "0", "—", "—"] and e["tiles"][3]["caption"] == "No known price for this model" and e["tiles"][4]["caption"] == "No note kept", f"empty / malformed report still renders {e['tiles']}")
junk = V({"days": "x", "totals": "no", "per_day": "no", "runs": [1, None, {"at": 5, "via": None, "outcome": None, "lines": "9", "notes": True}], "model": "m"})
ok(junk["head"] == "Last 7 days · m" and junk["runs"] == [{"when": "—", "via": "—", "outcome": "—", "read": "0 lines in 0 channels", "notes": "—"}] and junk["empty"] == "", f"junk from the bot can't break the view {junk['runs']}")
full = V({"days": 14, "model": "m", "effort": "low", "totals": {"runs": 3, "lines": 5000, "notes": 4, "notes_kept": 2, "notes_edited": 1, "notes_deleted": 1, "calls": 1, "input": 12345, "output": 67, "cost": 1.5, "cost_per_kept_note": 0.75},
          "per_day": [{"day": "2026-12-07", "runs": 1, "lines": 5000, "notes": 4, "cost": None}],
          "runs": [{"at": AT, "via": "discord", "outcome": "off"}, {"at": AT, "via": "auto", "outcome": "quiet", "lines": 0, "min_lines": 20}, {"at": AT, "via": "auto", "outcome": "failed", "lines": 30, "channels": 2}, {"at": AT, "via": "auto", "outcome": "ok", "lines": 30, "channels": 1, "notes": 2}]})
ok(full["head"] == "Last 14 days · m, effort low" and [(t["value"], t["caption"]) for t in full["tiles"]] == [("3", "1 model call"), ("5,000", "12,345 tokens in, 67 out"), ("2", "of 4 taken · 1 edited · 1 deleted"), ("$1.50", "At list prices, in US dollars"), ("$0.75", "Total cost over the notes still kept")] and full["per_day"] == [{"day": "2026-12-07", "runs": "1", "lines": "5,000", "notes": "4", "cost": "—"}], f"report tiles and days {full['tiles']}")
ok([(r["via"], r["outcome"], r["read"], r["notes"]) for r in full["runs"]] == [("Discord", "Listening was off", "—", "—"), ("Automatic", "Too little to read", "No lines, needs 20", "—"), ("Automatic", "Failed", "30 lines in 2 channels", "—"), ("Automatic", "Done", "30 lines in 1 channel", "2")], f"report runs {full['runs']}")
T = N.tidy_view
e = T(None, None)
ok(e["state"] == "idle" and e["suggestions"] == [] and e["blocked"] is False and e["status"] == "Not reviewed yet." and e["hint"] == "A review sends this server's notes to Claude once. It costs a few cents and changes nothing by itself.", f"tidy view: nothing from the bot still renders {e}")
junk = T({"state": "running", "available": False, "suggestions": [None, 1, {"key": "a" * 16, "kind": "rewrite", "notes": [{"id": 1}]}, {"key": "a" * 16, "kind": "move", "notes": [{"id": 1}]},
          {"key": "a" * 16, "kind": "delete", "notes": []}, {"key": "a" * 16, "kind": "delete", "notes": "x"}, {"key": 5, "kind": "delete", "notes": [{"id": 1}]},
          {"key": "a" * 16, "kind": "delete", "source": "rule", "rule": "duplicate", "about": None, "notes": [{"id": "x", "text": None}, "y"], "keep": "z"}]}, {})
ok(junk["blocked"] and not junk["ready"] and len(junk["suggestions"]) == 1 and junk["suggestions"][0]["notes"] == [{"id": 0, "text": ""}] and junk["suggestions"][0]["reason"] == "Says the same as another note, which stays." and junk["suggestions"][0]["result"] is None and junk["empty"] == "Nothing to tidy up.", f"tidy view: junk from the bot can't break it {junk['suggestions']}")
sv = T({"outcome": "failed", "retry_after": 60}, {})
ok(sv["status"] == "The last review failed." and sv["cooldown"] == "The next one is possible in about 1 minute." and T({}, {})["cooldown"] == "", "tidy view: the cooldown apart from the caption, so the page can drop it")
ok([N.tidy_status({"retry_after": s, "outcome": "ok"}) for s in (1, 3600, 7300)] == ["Last review. The next one is possible in about 1 minute.", "Last review. The next one is possible in about an hour.", "Last review. The next one is possible in about 2 hours."] and N.tidy_status({"outcome": "ok", "reviewed_at": "2026-01-02T03:04:00+02:00", "reviewed_notes": 1}) == "Last review: 2026-01-02 01:04 UTC, 1 note read.", "tidy status: cooldown and time in UTC")
ok(N.tidy_key_ok("0123456789ABCDEF") and not N.tidy_key_ok("0123456789abcdef\n") and not N.tidy_key_ok(None), "tidy key shape")
print(f"{n - fails}/{n} ok")
sys.exit(1 if fails else 0)
