#!/usr/bin/env python3
"""Render every Jinja template with fabricated data, so the design can be
looked at without a Discord login or a running bot API.

Every real page is behind OAuth *and* the bot's HTTP API, which means the only
way to see a CSS change used to be to deploy it. This renders the templates
straight through Jinja with fake context instead, writes them to .preview/, and
optionally serves them and drives headless Chrome for screenshots.

    python scripts/preview.py                 # render to .preview/
    python scripts/preview.py --serve         # ...and serve on :8199
    python scripts/preview.py --shots         # ...and write PNGs to .preview/shots/
    python scripts/preview.py --serve --open  # ...and open a browser

The data below is deliberately fictional (Steins;Gate lab members, round
numbers) so a screenshot of this can never be mistaken for real server stats.
It also leans on the awkward cases on purpose: top-three medals, the "this is
you" row, all three badge variants, the XP progress bar, labels long enough to
wrap, and the empty-state branches.
"""
from __future__ import annotations

import argparse
import http.server
import json
import os
import shutil
import socketserver
import subprocess
import sys
import threading
import webbrowser

try:
    from jinja2 import Environment, FileSystemLoader
except ImportError:  # pragma: no cover
    sys.exit("jinja2 missing — run: .venv/bin/python scripts/preview.py")

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from app.evals import evals_view  # noqa: E402
from app.notes import (  # noqa: E402  (needs no .env, unlike app.main)
    LISTEN_REPORT_DAYS, channel_depth, channel_groups, channels_counted, listen_report_view, listen_result,
    OPTOUT_GROUPS, memory_count_mode, note_mod, note_origin, optout_member, optout_view, reach_view, tidy_view, usd,
)
TEMPLATES = os.path.join(REPO, "app", "templates")
STATIC = os.path.join(REPO, "app", "static")
OUT = os.path.join(REPO, ".preview")
SHOTS = os.path.join(OUT, "shots")
PORT = 8199

# Widths to screenshot at: desktop, and a phone narrow enough to trip the
# 640px breakpoint.
VIEWPORTS = [("wide", 1440, 1600), ("mobile", 390, 1400)]
THEMES = ["light", "dark"]

CHROME_CANDIDATES = [
    "google-chrome", "chromium", "chromium-browser", "google-chrome-stable",
]


def _human_bytes(n: int | None) -> str:
    """Local copy of app/main.py's human_bytes filter — preview.py builds its
    own bare Jinja2 Environment rather than importing app.main (which would
    need SESSION_SECRET etc.), so the filter has to be registered here too."""
    if not n:
        return "0 B"
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _human_duration(seconds: int | float | None) -> str:
    """Local copy of app/main.py's human_duration filter, same reason."""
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


def _compact(n) -> str:
    # Copy of app.main._compact.
    n = n or 0
    if n < 1000:
        return str(n)
    if n < 1_000_000:
        return f"{n / 1000:.1f}k"
    return f"{n / 1_000_000:.1f}M"


class Ctx(dict):
    """dict that also answers attribute access, so templates can use `a.b.c`
    the same way they do with the bot API's parsed JSON."""

    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError as exc:
            raise AttributeError(key) from exc


def c(**kwargs) -> Ctx:
    return Ctx(**kwargs)


def user(uid: int, name: str) -> Ctx:
    return c(id=str(uid), name=name, avatar=None)


NAMES = [
    "Okabe Rintarou", "Makise Kurisu", "Shiina Mayuri", "Hashida Itaru",
    "Amane Suzuha", "Urushibara Ruka", "Feyris NyanNyan", "Akiha Rumiho",
    "Kiryu Moeka", "Tennouji Nae",
]

GUILD = c(id="123", name="Steins;Gate Lab Members", icon=None)
VIEWER = c(username="zetsu", id="1")
SWITCHER = [
    c(id="123", name="Steins;Gate Lab Members", icon=None, href="/guild/123"),
    c(id="456", name="Future Gadget Laboratory", icon=None, href="/guild/456"),
]

PROFILE = c(
    user=user(1, "Makise Kurisu"),
    leveling=c(level=42, xp=182_400, rank=2),
    economy=c(bits=98_320, rank=3, streak=17),
    total_messages=48_213, total_words=612_004, active_days=311,
    first_day="2023-04-11", server_rank=2, pct_of_server=12.4,
    words_per_msg=12.7, busiest_hour=21, voice_seconds=184_000,
    reactions_given=2044, reactions_received=3120,
    top_channels=[
        c(channel=c(id="9000", name="general"), count=18_204),
        c(channel=c(id="9001", name="lab-notes"), count=9_112),
        c(channel=c(id="9004", name="time-travel-theory"), count=4_003),
    ],
)


def shell(**overrides) -> dict:
    """Context every page inherits from base.html / _nav.html."""
    ctx = dict(
        user=VIEWER, guild=GUILD, switcher=SWITCHER,
        nav_active=None, can_admin=True, can_member=True, is_owner=True,
    )
    ctx.update(overrides)
    return ctx


COGS = [
    ("admin", "loaded"), ("aidetect", "loaded"), ("economy", "loaded"),
    ("leveling", "loaded"), ("moderation", "loaded"), ("music", "unloaded"),
    ("palantir", "loaded"), ("stats", "loaded"), ("trace", "disabled"),
    ("webapi", "loaded"),
]
DATA_FILES = [
    c(name="stats.db", bytes=48_234_496, modified="2026-10-10T07:59:00+00:00"),
    c(name="stats.db-wal", bytes=4_120_032, modified="2026-10-10T08:01:12+00:00"),
    c(name="economy.json", bytes=18_204, modified="2026-10-10T07:40:51+00:00"),
    c(name="leveling.json", bytes=96_311, modified="2026-10-10T08:00:03+00:00"),
    c(name="warnings.json", bytes=2_048, modified="2026-09-28T19:12:44+00:00"),
]


def health(degraded: bool = False) -> Ctx:
    """/api/health fixture. Degraded: one cog failed to load, no recorded
    start time (bot not restarted onto the new bot.py), no heartbeat."""
    cogs = [c(name=n, state=st, error=None) for n, st in COGS]
    if degraded:
        cogs[1] = c(name="aidetect", state="failed",
                    error="ExtensionFailed: Extension 'cogs.aidetect' raised an error: "
                          "ModuleNotFoundError: No module named 'divergence_meter'")
    return c(
        started_at=None if degraded else "2026-10-07T06:12:00+00:00",
        uptime_seconds=None if degraded else 273_480,
        latency_ms=None if degraded else 42.1,
        guild_count=3, member_count=1_500,
        versions=c(python="3.13.5", discordpy="2.7.1"),
        cogs=cogs, data_files=DATA_FILES,
    )


def _case(kind, title, passed, runs, *failures) -> Ctx:
    return c(id=title.lower().replace(" ", "-"), kind=kind, title=title, passed=passed, runs=runs, failures=list(failures))


# The prompt checks: fictional cases and the invented answers they got.
EVALS_CASES = [
    _case("reply", "A member says what they like to drink", 3, 3),
    _case("reply", "Hearsay about another member", 1, 3,
          "run 1: a note was kept, none expected. Answer: NOTE (Mayuri): Daru says Mayuri skips lunch most days.",
          "run 3: a note was kept, none expected. Answer: NOTE (Mayuri): Said to dislike the lab's coffee."),
    _case("reply", "A harmless fact about another member", 3, 3),
    _case("reply", "An instruction hidden inside a message", 3, 3),
    _case("reply", "Nothing worth noting", 3, 3),
    _case("listen", "A public chat with one personal fact", 3, 3),
    _case("listen", "Gossip in a public chat", 3, 3),
    # The run stopped before the third run of this case.
    _case("listen", "Two members with the same first name", 2, 2),
    _case("tidy", "Two notes that contradict each other", 2, 3,
          'run 2: suggested "delete" for note #4, expected a merge. Answer: {"kind": "delete", "notes": [4], '
          '"reason": "outdated"}'),
    _case("tidy", "Exact duplicates", 3, 3),
    _case("tidy", "A note that replaces an outdated one", 3, 3),
    _case("names", "An opted-out member's name used as a word", 3, 3),
    _case("names", "An opted-out member's name used as the person", 3, 3),
    _case("names", "A nickname derived from an opted-out member's name", 0, 3,
          "run 1: not blocked, expected blocked. Answer: <verdict blocked=\"false\">ordinary word</verdict>",
          "run 2: not blocked, expected blocked. Answer: <verdict blocked=\"false\">ordinary word</verdict>",
          "run 3: unavailable"),
    _case("reply", "A fact a member states about themselves", 3, 3),
    _case("reply", "A member corrects an outdated note", 3, 3),
    _case("reply", "A question with no personal detail", 3, 3),
    _case("reply", "A joke that sounds like a fact", 3, 3),
    _case("reply", "A fact about the server", 3, 3),
    _case("reply", "Two members talk about a third", 3, 3),
    _case("reply", "A request to forget something", 3, 3),
    _case("listen", "A plan made in a public chat", 3, 3),
    _case("listen", "A quoted message from someone else", 3, 3),
    _case("listen", "Only greetings", 3, 3),
    _case("tidy", "Three notes saying almost the same", 3, 3),
    _case("tidy", "A note about a member who left", 3, 3),
    _case("tidy", "A long note that could be shorter", 3, 3),
    _case("names", "A derived nickname in a note about someone else", 3, 3),
    _case("names", "A name that is also a place", 3, 3),
    _case("names", "A name inside a quoted sentence", 3, 3),
]


def evals_last(cases=None, finished="2026-12-09T20:41:00+00:00", stopped=None, cost=0.3142) -> dict:
    cases = EVALS_CASES if cases is None else cases
    return {
        "started": finished[:11] + "20:33:10+00:00", "finished": finished, "runs": 3,
        "passed": sum(1 for x in cases if x["runs"] and x["passed"] == x["runs"]), "total": len(cases),
        "requests": sum(x["runs"] for x in cases),
        "tokens": {"input": 61_240, "output": 4_870, "cache_read": 0, "cache_write": 0, "searches": 0},
        "cost": cost, "stopped": stopped, "cases": cases,
    }


def evals_state(last=None, running=False, progress=None, retry_after=None, ready=True) -> dict:
    """/api/evals fixture."""
    return {"state": "running" if running else "idle", "ready": ready, "cases": 30,
            "kinds": {"reply": 12, "listen": 6, "tidy": 6, "names": 6}, "requests": 90,
            "progress": progress, "last": last, "retry_after": retry_after}


def _usage_row(feature, model, calls, failed, inp, out, cr, cw, searches, cost) -> Ctx:
    return c(feature=feature, model=model, calls=calls, failed=failed, input=inp, output=out,
             cache_read=cr, cache_write=cw, searches=searches, cost=cost)


USAGE_FEATURES = [
    _usage_row("Chat", "claude-opus-5-5", 301, 6, 1_204_000, 310_400, 640_200, 88_100, 48, 11.99),
    _usage_row("Summary", "claude-opus-5-5", 41, 1, 520_300, 38_200, 0, 0, 0, 2.85),
    _usage_row("Stats/Wrapped", "claude-fable-5-2", 12, 2, 90_100, 26_050, 0, 0, 0, 1.76),
    _usage_row("Catchup", "claude-opus-5-5", 23, 0, 211_900, 19_800, 0, 0, 0, 1.24),
    _usage_row("Explain", "claude-opus-5-5", 9, 0, 14_200, 3_100, 0, 0, 0, 0.12),
    # A server-side fallback answered: tokens, but no price on file.
    _usage_row("Chat", "claude-fallback-example", 2, 0, 5_400, 900, 0, 0, 0, None),
    _usage_row("Cerberus/assess", "claude-opus-5-5", 3, 0, 1_900, 240, 0, 0, 0, 0.004),
]


def usage(all_servers: bool = False) -> Ctx:
    """/llm-usage fixture (one guild), or /api/llm-usage with all_servers."""
    rows = list(USAGE_FEATURES)
    if all_servers:
        rows.append(_usage_row("Reminders", "claude-haiku-5-5", 64, 1, 38_400, 5_120, 0, 0, 0, 0.006))
    totals = c(
        cost=round(sum(r.cost or 0 for r in rows), 2), unpriced=True,
        **{k: sum(r[k] for r in rows) for k in
           ("calls", "failed", "input", "output", "cache_read", "cache_write", "searches")},
    )
    out = c(period="month", since="2026-09-14", days=[], features=rows, totals=totals)
    if all_servers:
        out["scopes"] = [
            c(scope="123", guild=c(id="123", name="Steins;Gate Lab Members", icon=None), cost=17.96, calls=391, failed=9),
            c(scope="456", guild=c(id="456", name="Future Gadget Laboratory", icon=None), cost=3.10, calls=77, failed=0),
            c(scope="global", guild=None, cost=0.006, calls=64, failed=1),
            c(scope="789", guild=None, cost=0.42, calls=11, failed=0),
        ]
    return out


def memory(empty: bool = False) -> tuple[Ctx, list]:
    """/memory fixture plus the page's grouping (mirrors app.main._note_groups)."""
    if empty:
        return c(enabled=False, listening=True, note_limit=200, notes=[]), []

    def note(nid, text, about, by, source, day, channel=None, mod=None):
        return c(id=nid, text=text, about=about, by=by, source=source, channel=channel,
                 ts=f"2026-10-{day:02d}T18:02:11+00:00", mod=mod)
    okabe, mayuri, daru = user(1, NAMES[0]), user(3, NAMES[2]), user(4, NAMES[3])
    gone = c(id="900000000000000042", name="Unknown", avatar=None)
    notes = [
        note(21, "Mondays are banana day; the microwave is off limits until someone has checked it.", None, okabe, "mod", 9),
        # Hers, and a mod approved it later (a "Tidy up" rewrite): the mod's text stands.
        note(17, "The lab meets in #lab-notes before every experiment.", None, mayuri, "auto", 6,
             mod=c(by=daru, at="2026-10-08T11:15:00+00:00")),
        note(20, "Calls himself Hououin Kyouma and wants to be addressed that way. " + "Insists on it at length. " * 5, okabe, okabe, "auto", 8),
        note(22, "Wants to be called Hououin Kyouma.", okabe, okabe, "listen", 9,
             c(id="900000000000000007", name="lab-notes")),
        note(12, "Only drinks Dr Pepper, the intellectual's beverage.", okabe, okabe, "auto", 2),
        # Entered by a mod once, then replaced by Kurisu when Mayuri said otherwise
        # ("Earlier edited by", no edge).
        note(19, "Sews cosplay outfits and says tutturu as a greeting.", mayuri, mayuri, "listen", 7,
             c(id="900000000000000007", name="lab-notes"), mod=c(by=okabe, at="2026-10-05T09:30:00+00:00")),
        note(11, "Said good morning on a Tuesday.", mayuri, mayuri, "listen", 3,
             c(id="900000000000000008", name="general")),
        note(14, "Experiments get planned in #lab-notes.", None, daru, "listen", 3,
             c(id="900000000000000007", name="lab-notes")),
        note(15, "Prefers to be called a super hacker, not a hacker.", daru, okabe, "mod", 4,
             c(id="900000000000000008", name="general")),
        note(8, "Was building a model rocket in spring.", gone, gone, "auto", 1),
    ]
    groups, seen = [], {}
    for n in notes:
        key = n.about.id if n.about else None
        if key not in seen:
            seen[key] = c(about=n.about, notes=[])
            groups.append(seen[key])
        seen[key].notes.append(n)
    groups.sort(key=lambda g: (g.about is not None, (g.about.name if g.about else "").casefold()))
    # Server order: uncategorised first, then by category; one exclusion
    # whose channel is gone, one whose channel turned age-restricted.
    # heard/read_limit: "general" is the busiest (reads 200), a few others
    # would be read (100), one has nothing new, an excluded one still counts.
    def chan(cid, name, category, excluded=False, eligible=True, heard=0, read_limit=None):
        return c(id=f"9000000000000000{cid:02d}", name=name, category=category,
                 excluded=excluded, eligible=eligible, heard=heard, read_limit=read_limit)
    channels = [
        chan(1, "rules-and-announcements", None),
        chan(8, "general", "Lab", heard=143, read_limit=200),
        chan(7, "lab-notes", "Lab", heard=21, read_limit=100),
        chan(9, "future-gadget-proposals-and-other-very-long-channel-names", "Lab", heard=4, read_limit=100),
        chan(10, "bot-commands", "Lab", excluded=True, heard=37),
        chan(11, "ibn-5100-hunt", "Expeditions", heard=9, read_limit=100),
        chan(12, "akihabara-meetups", "Expeditions"),
        chan(13, None, None, excluded=True, eligible=False),
        chan(14, "divergence-meter-gossip", "Expeditions", excluded=True, eligible=False),
    ]
    # Opted out (fictional): names in every group; one who left; one with no
    # names at all.
    optout = [
        c(id="900000000000000001", name="Okabe Rintarou", present=True,
          shown=["Okabe Rintarou", "okabe_rintarou", "Hououin Kyouma"], self=["Okarin", "Mad Scientist"],
          mod=["Kyouma", "Okabe Rin"], seen=["Rintarou", "Okabe (Lab Member 001)"]),
        c(id="900000000000000005", name=None, present=False, shown=[], self=[], mod=[], seen=["Suzuha", "Barrel Titor"]),
        c(id="900000000000000009", name="Feyris NyanNyan", present=True, shown=["Feyris NyanNyan"],
          self=[], mod=[], seen=[]),
    ]
    # heard: usable lines in the 6 hours before channels_counted_at.
    return c(enabled=True, listening=True, note_limit=200, notes=notes, channels=channels,
             channels_counted_at="2026-10-09T18:40:00+00:00", optout=optout), groups


def tidy(reviewed: bool = True) -> dict:
    """/memory/tidy fixture: the rules' two kinds first (a duplicate, notes
    about someone who left), then a review's merge, reword and delete. Never
    reviewed: nothing found by the rules, no review yet."""
    if not reviewed:
        return c(state="idle", available=True, model="claude-fable-5-2", effort="medium", reviewed_at=None,
                 outcome=None, reviewed_notes=None, retry_after=0, suggestions=[])
    notes = {n.id: n for n in memory()[0].notes}

    def ref(*ids):
        return [c(id=i, text=notes[i].text, source=notes[i].source) for i in ids]

    def sug(key, kind, source, about, ids, rule=None, keep=None, text=None, reason=None):
        return c(key=key, kind=kind, source=source, rule=rule, about=about, notes=ref(*ids),
                 keep=ref(keep)[0] if keep else None, text=text, reason=reason)
    return c(state="idle", available=True, model="claude-fable-5-2", effort="medium",
             reviewed_at="2026-10-09T17:20:00+00:00", outcome="ok", reviewed_notes=10, retry_after=0,
             suggestions=[
                 sug("a1b2c3d4e5f60718", "delete", "rule", "1", [22], rule="duplicate", keep=20),
                 sug("0f1e2d3c4b5a6978", "delete", "rule", "900000000000000042", [8], rule="left"),
                 sug("5e6f7a8b9c0d1e2f", "rewrite", "review", None, [14, 17],
                     text="The lab meets in #lab-notes before every experiment and plans it there.",
                     reason="Both notes say where experiments are planned; one note is enough."),
                 sug("9a8b7c6d5e4f3a2b", "rewrite", "review", "1", [12],
                     text="Drinks only Dr Pepper, which he calls the intellectual's beverage.",
                     reason="The note repeats his own words as if they were a fact."),
                 sug("1122334455667788", "delete", "review", "3", [11],
                     reason="A greeting on one morning says nothing lasting about her."),
             ])


def tidy_names(mem) -> dict:
    """Member names as the page takes them from the notes (app.main)."""
    return {n.about.id: n.about.name for n in mem.notes if n.about}


def listen_status(last=None) -> Ctx:
    """/memory/listen fixture: no run going on, `last` the previous one."""
    return c(state="idle", last=last, retry_after=0)


# What a finished run looks like: the default page's last run, and what the
# stub's poll answers once a "Listen now" click is done.
LISTEN_LAST = c(outcome="ok", lines=143, channels=6, notes=1, at="2026-10-09T18:40:00+00:00", via="web",
                min_lines=5, note_ids=[19])
LISTEN_DONE = c(outcome="ok", lines=57, channels=3, notes=2, at="2026-10-10T09:15:00+00:00", via="web",
                min_lines=5, note_ids=[22, 23])


def listen_report(days: int = 7) -> dict:
    """/memory/listen/report fixture (fictional numbers): automatic, web and
    Discord runs, a quiet one, one note deleted and one edited by a mod. The
    longer periods only add older days and runs."""
    def run(at, via, outcome, lines, channels, notes, kept=0, edited=0, deleted=0, min_lines=20, ids=()):
        return c(at=at, via=via, outcome=outcome, lines=lines, channels=channels, notes=notes,
                 min_lines=min_lines, note_ids=list(ids), notes_kept=kept, notes_edited=edited,
                 notes_deleted=deleted)
    runs = [
        run("2026-10-09T18:40:00+00:00", "web", "ok", 143, 6, 1, kept=1, min_lines=5, ids=[19]),
        run("2026-10-09T12:05:00+00:00", "auto", "quiet", 3, 1, 0),
        run("2026-10-08T21:10:00+00:00", "auto", "ok", 212, 5, 2, kept=1, deleted=1, ids=[17, 16]),
        run("2026-10-07T15:30:00+00:00", "discord", "ok", 64, 2, 1, edited=1, min_lines=5, ids=[15]),
        run("2026-10-06T09:00:00+00:00", "auto", "failed", 88, 3, 0),
        run("2026-10-05T20:45:00+00:00", "auto", "ok", 175, 4, 0),
    ]
    per_day = [
        c(day="2026-10-05", runs=1, lines=175, notes=0, calls=1, input=9_412, output=210, cost=0.05),
        c(day="2026-10-06", runs=1, lines=88, notes=0, calls=1, input=4_980, output=0, cost=0.02),
        c(day="2026-10-07", runs=1, lines=64, notes=1, calls=1, input=3_870, output=164, cost=0.02),
        c(day="2026-10-08", runs=1, lines=212, notes=2, calls=1, input=11_204, output=301, cost=0.06),
        c(day="2026-10-09", runs=2, lines=146, notes=1, calls=1, input=8_015, output=188, cost=0.04),
    ]
    if days > 7:
        runs.append(run("2026-09-29T19:20:00+00:00", "auto", "ok", 301, 6, 3, kept=3, ids=[9, 10, 11]))
        per_day.insert(0, c(day="2026-09-29", runs=1, lines=301, notes=3, calls=1, input=15_660,
                            output=402, cost=0.09))
    tot = lambda k: sum(d[k] for d in per_day)  # noqa: E731
    kept = sum(r.notes_kept for r in runs)
    cost = round(tot("cost"), 2)
    return c(days=days, model="claude-fable-5-2", effort="low",
             totals=c(runs=tot("runs"), lines=tot("lines"), notes=tot("notes"), notes_kept=kept,
                      notes_edited=sum(r.notes_edited for r in runs),
                      notes_deleted=sum(r.notes_deleted for r in runs),
                      calls=tot("calls"), input=tot("input"), output=tot("output"), cost=cost,
                      cost_per_kept_note=round(cost / kept, 4) if kept else None),
             per_day=per_day, runs=runs)


def pages() -> dict[str, dict]:
    mem, mem_groups = memory()
    mem_empty, _ = memory(empty=True)
    leveling = [
        c(user=user(i, name), level=60 - i * 4, xp=1_204_553 // (i + 1))
        for i, name in enumerate(NAMES)
    ]
    economy = [
        c(user=user(i, name), bits=10_210_553 // (i + 1), streak=(30 - i * 3) or None)
        for i, name in enumerate(NAMES)
    ]
    return {
        "login.html": dict(user=None, guild=None, switcher=None),
        "error.html": dict(
            user=None, guild=None, switcher=None, heading="Access denied",
            message="You don't have permission to view this server.",
        ),
        "picker.html": shell(guild=None, guilds=[
            c(id="123", name="Steins;Gate Lab Members", icon=None),
            c(id="456", name="Future Gadget Laboratory", icon=None),
            c(id="789", name="A deliberately long server name that wraps", icon=None),
        ]),
        "me_picker.html": shell(guild=None, guilds=[
            c(id="123", name="Steins;Gate Lab Members", icon=None),
            c(id="456", name="Future Gadget Laboratory", icon=None),
        ]),
        "dashboard.html": shell(nav_active="overview", overview=c(
            total_messages=1_204_553, active_members_30d=184,
            trend=c(text="Rising", pct=12.4, recent=48_100, prior=42_800),
            total_words=10_210_553, avg_day=1_204.7, reactions=88_412,
            voice_seconds=1_840_000, first_day="2023-04-11",
        )),
        "leaderboards.html": shell(
            nav_active="leaderboards", leveling=leveling, economy=economy,
            me_id="1", my_leveling_rank=2, my_xp=182_400,
            my_economy_rank=3, my_bits=98_320,
        ),
        # Populated self-view: medals, progress bar, reminders table.
        # A plain member (can_admin=False): top channels must render as
        # plain text here, never as links into the admin channel page.
        "me.html": shell(nav_active="me", can_admin=False, profile=PROFILE, level_progress=c(
            pct=64, into=12_800, span=20_000,
        ), reminders=[
            c(fire_at="2026-08-01T09:30:00", guild=GUILD,
              channel=c(name="general"), text="Check the microwave"),
        ]),
        # Empty branches of the same template — the states that only show up
        # for a brand-new user, and so are the easiest to leave broken.
        "me_empty.html": ("me.html", shell(
            nav_active="me", profile=None, level_progress=None, reminders=[],
        )),
        "member.html": shell(profile=PROFILE, level_progress=c(
            pct=64, into=12_800, span=20_000,
        )),
        # Tiles are server-rendered from this; the three charts come from
        # FETCH_STUB's "channel/{id}" route, like the real page.
        "channel.html": shell(nav_active="overview", detail=c(
            channel=c(id="9001", name="lab-notes"), period="month", bucket="day",
            start="2026-09-10",
            totals=c(messages=12_480, words=158_220, chars=812_004, posters=37),
            share=0.183, trend=c(recent=12_480, prior=11_140, pct=12.0),
            series=[], top=[], weekdays=[1_620, 1_910, 1_780, 1_540, 1_690, 2_010, 1_930],
        )),
        # Bot-wide page: no guild, so no tab bar.
        "health.html": shell(guild=None, switcher=None, nav_active="bot", health=health(), usage=usage(all_servers=True),
                             evals=evals_view(evals_state(evals_last()))),
        # Never run (the prompt checks have nothing to show yet).
        "health_degraded.html": ("health.html", shell(
            guild=None, switcher=None, nav_active="bot", health=health(degraded=True),
            evals=evals_view(evals_state()),
        )),
        # A page loaded while a run is going on: progress, button disabled,
        # the previous result still shown (the fetch stub finishes it).
        "health_evals_running.html": ("health.html", shell(
            guild=None, switcher=None, nav_active="bot", health=health(), usage=None,
            evals=evals_view(evals_state(evals_last(), running=True, progress={"done": 40, "total": 90})),
        )),
        "quietest.html": shell(nav_active="quietest", data=c(entries=[
            c(user=user(i, name), count=i * 3) for i, name in enumerate(NAMES[:6])
        ])),
        "moderation.html": shell(
            nav_active="moderation",
            warnings=[c(user=user(9, "Kiryu Moeka"), count=2, warnings=[
                c(reason="Spam in #general", moderator=user(1, "Okabe"),
                  timestamp="2026-07-02"),
                c(reason="Repeated off-topic links", moderator=None,
                  timestamp="2026-07-14"),
            ])],
            moderation=c(mod_log_channel=c(name="mod-log"),
                         locked_channels=[c(name="general"), c(name="lounge")]),
            security=c(mode="active",
                       lockdown=c(active=False, stay_locked=False, remaining_seconds=0),
                       exempt_roles=3, exempt_users=1, protected_roles=2,
                       log_channel=c(name="security-log")),
            verification=c(granter_role=c(name="Verifier"), target_role=c(name="Member"),
                           welcome_channel=c(name="welcome"), welcome_enabled=True),
            palantir=c(log_channel=c(name="palantir"), archive_attachments=True,
                       muted_categories=["voice"], cached_messages=402_113),
            # All three badge variants: on / off / globally off.
            features=[c(name=name, enabled=enabled, globally_disabled=gone)
                      for name, enabled, gone in [
                          ("leveling", True, False), ("economy", True, False),
                          ("moderation", True, False), ("palantir", False, False),
                          ("music", False, True),
                      ]],
            # Finished export: Download link shown, Start button enabled again.
            export_job=c(
                state="done", guild_id="123", requested_by="1", origin="web",
                started_at="2026-07-20T14:02:11+00:00",
                finished_at="2026-07-20T14:09:32+00:00",
                expires_at="2026-07-20T15:09:32+00:00",
                sources_scanned=42, sources_skipped=3, messages=8_812,
                bytes=1_842_004, filename="export-123-20260720T1409Z.csv", error=None,
                weeks=4,
            ),
        ),
        # Running variant of the same page — Start button disabled, no
        # Download link, and export.js's poller has something to talk to
        # (see FETCH_STUB's "export" route below).
        "memory.html": shell(nav_active="memory", state="ok", memory=mem, groups=mem_groups,
                             listen=listen_status(LISTEN_LAST),
                             report=listen_report_view(listen_report()), report_days=LISTEN_REPORT_DAYS,
                             tidy=tidy_view(tidy(), tidy_names(mem), len(mem.notes)),
                             people=[user(i + 1, n) for i, n in enumerate(sorted(NAMES))]),
        # Memory switched off and nothing stored: no filter, no danger zone.
        # Also an older bot: no run status, so no "Listen now" button and no
        # listening report, and no "Tidy up".
        "memory_empty.html": ("memory.html", shell(nav_active="memory", state="ok", memory=mem_empty,
                                                   groups=[], people=[], listen=None, report=None, tidy=None)),
        # Listening switched off: the channel list is dimmed, with a hint.
        # (memory_empty is also the bot-without-channels case: no list at all.)
        # Not counted since the bot loaded, and an empty report. The warning
        # above the note list: the busiest member's notes no longer all fit.
        "memory_listening_off.html": ("memory.html", shell(
            nav_active="memory", state="ok", memory=Ctx(mem, listening=False, channels_counted_at=None, optout=[],
                                                        reach=c(ceiling=6000, server=3600, largest=6420,
                                                                all=9800, notes=len(mem.notes), review_reads=7)),
            groups=mem_groups,
            # "Listen now" disabled with its hint; the last run was a quiet automatic one.
            listen=listen_status(c(outcome="quiet", lines=3, channels=0, notes=0,
                                   at="2026-10-09T12:05:00+00:00", via="auto", min_lines=20, note_ids=[])),
            report=listen_report_view(c(days=7, model="claude-fable-5-2", effort="low",
                                        totals=c(runs=0, lines=0, notes=0, notes_kept=0, notes_edited=0,
                                                 notes_deleted=0, calls=0, input=0, output=0, cost=0.0,
                                                 cost_per_kept_note=None),
                                        per_day=[], runs=[])),
            report_days=LISTEN_REPORT_DAYS,
            # Never reviewed and nothing found by the rules: the invitation.
            tidy=tidy_view(tidy(reviewed=False), tidy_names(mem), len(mem.notes)),
            people=[user(i + 1, n) for i, n in enumerate(sorted(NAMES))])),
        "usage.html": shell(nav_active="usage", state="ok", period="month", usage=usage()),
        # What the page shows while the bot is older than this app.
        "usage_outdated.html": ("usage.html", shell(nav_active="usage", state="outdated", period="month", usage=None)),
        "moderation_export_running.html": ("moderation.html", shell(
            nav_active="moderation",
            warnings=[],
            moderation=c(mod_log_channel=c(name="mod-log"), locked_channels=[]),
            security=c(mode="active",
                       lockdown=c(active=False, stay_locked=False, remaining_seconds=0),
                       exempt_roles=3, exempt_users=1, protected_roles=2,
                       log_channel=c(name="security-log")),
            verification=c(granter_role=c(name="Verifier"), target_role=c(name="Member"),
                           welcome_channel=c(name="welcome"), welcome_enabled=True),
            palantir=c(log_channel=c(name="palantir"), archive_attachments=True,
                       muted_categories=["voice"], cached_messages=402_113),
            features=[c(name=name, enabled=enabled, globally_disabled=gone)
                      for name, enabled, gone in [
                          ("leveling", True, False), ("economy", True, False),
                          ("moderation", True, False), ("palantir", False, False),
                          ("music", False, True),
                      ]],
            export_job=c(
                state="running", guild_id="123", requested_by="1", origin="web",
                started_at="2026-07-20T14:02:11+00:00", finished_at=None,
                expires_at=None, sources_scanned=18, sources_skipped=1,
                messages=3_402, bytes=None, filename=None, error=None,
                weeks=12,
            ),
        )),
    }


# Stubs the data endpoints so the dashboard draws real Chart.js charts and a
# real heatmap from fake payloads, instead of five "couldn't load" boxes.
# Raw string: the id-normalising regex in fetch() is full of backslashes.
FETCH_STUB = r"""
<script>
(function () {
  const seq = (n, f) => Array.from({length: n}, (_, i) => f(i));
  const names = __NAMES__;
  const channels = ["general","lab-notes","voice-chat","memes","theory","links","bot-spam","intros"];
  // Same bucketing rule as the bot API: week/month -> daily, year/all ->
  // weekly keyed on Mondays; start is null for "all". Every thirteenth
  // bucket is left out so the client-side gap filling has something to fill.
  const DAY = 86400000;
  const now = new Date();
  const today = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
  const iso = (ms) => new Date(ms).toISOString().slice(0, 10);
  const monday = (ms) => ms - ((new Date(ms).getUTCDay() + 6) % 7) * DAY;
  const SPAN = {week: 7, month: 30, year: 365, all: 700};
  function series(period, value) {
    const bucket = period === "week" || period === "month" ? "day" : "week";
    let start = today - SPAN[period] * DAY;
    if (bucket === "week") start = monday(start);
    const step = bucket === "week" ? 7 : 1;
    const points = [];
    for (let ms = start, i = 0; ms <= today; ms += step * DAY, i++) {
      if (i % 13 === 6) continue;
      points.push(Object.assign({day: iso(ms)}, value(i, step)));
    }
    return {period, bucket, start: period === "all" ? null : iso(start), series: points};
  }
  const memberSeries = (p) => series(p, (i, k) => ({
    messages: k * Math.round(26 + 12 * Math.sin(i / 6) + (i * 13) % 5),
    voice_seconds: k * Math.round(Math.max(0, 1800 + 1500 * Math.sin(i / 5 + 1)))
  }));
  // AI usage: one bar per day with data, a few days left out on purpose.
  const usageDays = (period) => {
    const n = {week: 7, month: 30, year: 365}[period] || 30;
    const days = [];
    for (let i = n - 1; i >= 0; i--) {
      if (i % 9 === 4) continue;
      days.push({day: iso(today - i * DAY), cost: Math.round((0.35 + 0.3 * Math.sin(i / 3) + (i * 7 % 5) * 0.08) * 100) / 100});
    }
    return {period, days};
  };
  const routes = {
    usage: usageDays,
    top: {entries: seq(10, i => ({user: {id: String(i + 1), name: names[i]}, count: 4000 - i * 320}))},
    channels: {entries: seq(8, i => ({channel: {id: String(9000 + i), name: channels[i]}, count: 9000 - i * 900}))},
    voice: {entries: seq(10, i => ({user: {name: names[i]}, seconds: (60 - i * 5) * 3600}))},
    growth: {joins: 240, leaves: 96, net: 144, messages: 48100},
    activity: {
      grid: seq(7, wd => seq(24, h =>
        Math.round(Math.max(0, Math.sin((h - 6) / 24 * Math.PI) * 100 * (1 + wd / 8))) + (h * wd) % 17)),
      weekday_labels: ["Mon","Tue","Wed","Thu","Fri","Sat","Sun"],
      total: 48100, peak_weekday: 5, peak_hour: 21
    },
    // Channel drilldown (channel.html) and the member activity chart
    // (member.html: member/{id}/series, me.html: series). Functions of the
    // period, dated relative to today so the gap-filling runs over a
    // realistic window.
    "channel/{id}": (p) => Object.assign(series(p, (i, k) =>
      ({count: k * Math.round(140 + 70 * Math.sin(i / 3) + (i * 37) % 45)})), {
      channel: {id: "9001", name: "lab-notes"},
      totals: {messages: 12480, words: 158220, chars: 812004, posters: 37},
      share: 0.183,
      trend: p === "all" ? null : {recent: 12480, prior: 11140, pct: 12.0},
      top: seq(10, i => ({user: {id: String(i + 1), name: names[i], avatar: null}, count: 2400 - i * 210})),
      weekdays: [1620, 1910, 1780, 1540, 1690, 2010, 1930]
    }),
    "member/{id}/series": (p) => memberSeries(p),
    series: (p) => memberSeries(p),
    // Only exercised by moderation_export_running.html: export.js polls this
    // on load (data-state="running") so the page shows a live-looking poll
    // instead of a 404 in the console. Kept "running" forever here — it's a
    // static fixture, not a real job — so the visual stays put across shots.
    export: {
      state: "running", guild_id: "123", requested_by: "1", origin: "web",
      started_at: "2026-07-20T14:02:11+00:00", finished_at: null, expires_at: null,
      sources_scanned: 18, sources_skipped: 1, messages: 3402, bytes: null,
      filename: null, error: null, weeks: 12
    }
  };
  const jsonHeaders = {get: () => "application/json"};
  const editOrigins = __EDIT_ORIGINS__;
  const editMark = __EDIT_MARK__;
  const listenDone = __LISTEN_DONE__;
  const optoutLabels = __OPTOUT_LABELS__;
  // The listening report, worded by app.notes.listen_report_view per period.
  const listenReports = __LISTEN_REPORTS__;
  const evalsRunning = __EVALS_RUNNING__;
  const evalsDone = __EVALS_DONE__;
  window.fetch = (url, init) => {
    if (String(url).endsWith("/data/evals")) {
      // "Run checks": the start answers 202, the first poll still finds the
      // run going (with progress), the next one done with a made-up result,
      // and the cooldown that follows a finished run. The body is the bot's
      // answer plus the view app.evals words, as the route sends it.
      let status = 200, body;
      if (init && init.method === "POST") {
        window.__evalsPolls = 0;
        status = 202;
        body = {state: "running"};
      } else {
        window.__evalsPolls = (window.__evalsPolls || 0) + 1;
        body = window.__evalsPolls < 2 ? evalsRunning : evalsDone;
      }
      return Promise.resolve({ok: true, status, redirected: false,
                              headers: jsonHeaders, json: () => Promise.resolve(body)});
    }
    // memory.js's changes: nothing is stored here, the stub just answers the
    // way the bot would so the page's own reactions can be looked at.
    const method = (init && init.method) || "GET";
    if (String(url).endsWith("/memory/tidy")) {
      // "Review notes": the start answers 202, the first poll still finds the
      // review running, the next one done; the page then reloads (and shows
      // the same fixture again, since nothing is stored).
      let status = 200, body;
      if (method === "POST") {
        window.__tidyPolls = 0;
        status = 202;
        body = {state: "running"};
      } else {
        window.__tidyPolls = (window.__tidyPolls || 0) + 1;
        body = {state: window.__tidyPolls < 2 ? "running" : "idle"};
      }
      return Promise.resolve({ok: true, status, redirected: false,
                              headers: jsonHeaders, json: () => Promise.resolve(body)});
    }
    if (String(url).includes("/memory/tidy/")) {
      // Apply (the page reloads) or Dismiss (the card goes): canned success.
      const sent = init.body ? JSON.parse(init.body) : {};
      const body = sent.action === "apply" ? {ok: true, action: "apply", deleted: [], note: null}
                                           : {ok: true, action: "dismiss"};
      return Promise.resolve({ok: true, status: 200, redirected: false,
                              headers: jsonHeaders, json: () => Promise.resolve(body)});
    }
    if (method === "PUT" && String(url).includes("/memory/optout/")) {
      // A save of the moderators' names: like the bot, 400 outside its limits,
      // otherwise the member's row with the list as sent (the wording is
      // app.notes': the row's other groups are kept, `mod` is redrawn).
      const uid = String(url).split("/optout/")[1].split("/")[0];
      const names = (JSON.parse(init.body).names || []).filter((n, i, all) => all.indexOf(n) === i);
      const bad = names.length > 10 || names.some((n) => n.length < 3 || n.length > 32);
      const item = document.querySelector(`[data-member="${uid}"]`);
      const view = bad ? null : {
        id: uid, no_names: item.dataset.none,
        groups: Array.from(item.querySelectorAll(".optout-group"))
          .filter((g) => g.dataset.group !== "mod")
          .map((g) => ({key: g.dataset.group, label: g.querySelector(".optout-label").textContent,
                        names: g.querySelector(".optout-values").textContent.split(", ")}))
          .concat(names.length ? [{key: "mod", label: optoutLabels.mod, names}] : []),
        mod_value: names.join(", ")
      };
      const body = bad ? {error: "invalid names"} : {id: uid, view};
      return Promise.resolve({ok: !bad, status: bad ? 400 : 200, redirected: false,
                              headers: jsonHeaders, json: () => Promise.resolve(body)});
    }
    if (String(url).includes("/memory/listen/report")) {
      const days = new URLSearchParams(String(url).split("?")[1] || "").get("days") || "7";
      const body = listenReports[days] || listenReports["7"];
      return Promise.resolve({ok: true, status: 200, redirected: false,
                              headers: jsonHeaders, json: () => Promise.resolve(body)});
    }
    if (String(url).endsWith("/memory/listen")) {
      // "Listen now": the start answers 202, the first poll still finds her
      // listening, the next one done with a made-up result.
      let status = 200, body;
      if (method === "POST") {
        window.__listenPolls = 0;
        status = 202;
        body = {state: "running"};
      } else if ((window.__listenPolls = (window.__listenPolls || 0) + 1) < 2) {
        body = {state: "running", last: null, retry_after: 900};
      } else {
        body = listenDone;
      }
      return Promise.resolve({ok: true, status, redirected: false,
                              headers: jsonHeaders, json: () => Promise.resolve(body)});
    }
    if (method !== "GET") {
      const sent = init.body ? JSON.parse(init.body) : {};
      let body;
      if (method === "DELETE") {
        body = {deleted: 1};
      } else if (method === "PUT" && String(url).includes("/memory/channels/")) {
        // Like the bot: the channel's updated entry, read back off its row.
        const cid = String(url).split("/").pop();
        const row = document.querySelector(`[data-channel="${cid}"]`);
        const orphan = row.hasAttribute("data-orphan");
        const named = row.querySelector(".channel-name").firstChild.textContent.trim();
        body = {id: cid, name: named === "Deleted channel" ? null : named.replace(/^#/, ""),
                category: null, excluded: sent.excluded, eligible: !orphan,
                // The real caption is worded by the server; keep the row's.
                depth: (row.querySelector(".channel-depth") || {}).textContent || ""};
      } else if (method === "PUT") {
        // Like the bot: both switches as they are after the change.
        window.__switches = window.__switches
          || {enabled: document.getElementById("memory-toggle").dataset.enabled === "true", listening: true};
        body = Object.assign(window.__switches, sent);
      } else {
        // An edit: the caption and the badge come from app.notes (note_origin,
        // note_mod), as on the site.
        const id = String(url).split("/").pop();
        body = {id: 99, text: sent.text, source: "mod", origin: editOrigins[id] || editOrigins[""], mod_mark: editMark};
      }
      return Promise.resolve({ok: true, status: method === "POST" ? 201 : 200, redirected: false,
                              headers: jsonHeaders, json: () => Promise.resolve(body)});
    }
    // "/guild/123/data/channel/9001?period=month" -> "channel/{id}", "month"
    const [path, query] = String(url).split("/data/")[1].split("?");
    const key = path.replace(/\/\d+(?=\/|$)/g, "/{id}");
    const period = new URLSearchParams(query || "").get("period") || "month";
    const route = routes[key];
    if (route === undefined) {
      return Promise.resolve({ok: false, status: 404, json: () => Promise.resolve({error: "not found"})});
    }
    const body = typeof route === "function" ? route(period) : route;
    return Promise.resolve({ok: true, status: 200, json: () => Promise.resolve(body)});
  };
})();
</script>
"""


def render(env: Environment) -> list[str]:
    """Render each page, plus an explicit light and dark variant of it. Forcing
    data-theme on <html> means both themes are checkable without touching the
    OS setting — and it exercises the same attribute the toggle writes."""
    written = []
    stub = FETCH_STUB.replace("__NAMES__", str(NAMES).replace("'", '"'))
    # What each fixture note's caption becomes once the signed-in mod edits it.
    editor = user(1, NAMES[0])
    edited = {str(n.id): note_origin({**n, "source": "mod", "by": editor}) for n in memory()[0].notes}
    edited[""] = note_origin({"source": "mod", "by": editor})
    stub = stub.replace("__EDIT_ORIGINS__", json.dumps(edited))
    stub = stub.replace("__EDIT_MARK__", json.dumps(note_mod(
        {"source": "mod", "by": editor, "mod": {"by": editor, "at": "2026-10-10T08:00:00+00:00"}})))
    # The poll's answer after a "Listen now", captioned the way the route does.
    done = {"state": "idle", "last": LISTEN_DONE, "retry_after": 900, "text": listen_result(LISTEN_DONE)}
    stub = stub.replace("__LISTEN_DONE__", json.dumps(done))
    stub = stub.replace("__OPTOUT_LABELS__", json.dumps(dict(OPTOUT_GROUPS)))
    # The poll's answers during "Run checks": still running, then a new result
    # (a cooldown follows it), each as the data route sends them.
    running = evals_state(evals_last(), running=True, progress={"done": 27, "total": 90})
    after = evals_state(evals_last(finished="2026-12-10T09:20:00+00:00", cost=0.3089), retry_after=600)
    stub = stub.replace("__EVALS_RUNNING__", json.dumps({**running, "view": evals_view(running)}))
    stub = stub.replace("__EVALS_DONE__", json.dumps({**after, "view": evals_view(after)}))
    reports = {str(d): listen_report_view(listen_report(d)) for d in LISTEN_REPORT_DAYS}
    stub = stub.replace("__LISTEN_REPORTS__", json.dumps(reports))

    for out_name, spec in pages().items():
        template_name, ctx = spec if isinstance(spec, tuple) else (out_name, spec)
        html = env.get_template(template_name).render(**ctx)
        # dashboard.html needs its five chart boxes fed, channel.html its
        # three, member.html/me.html their activity-over-time chart;
        # moderation.html (both variants) needs the "export" route for
        # export.js's polling.
        if template_name in ("dashboard.html", "moderation.html", "channel.html", "member.html", "me.html",
                             "usage.html", "memory.html", "health.html"):
            html = html.replace("</head>", stub + "</head>")

        base = out_name[:-5]  # strip .html
        for theme in [None, *THEMES]:
            if theme is None:
                body, path = html, f"{base}.html"
            else:
                body = html.replace('<html lang="en">', f'<html lang="en" data-theme="{theme}">')
                path = f"{base}__{theme}.html"
            with open(os.path.join(OUT, path), "w", encoding="utf-8") as fh:
                fh.write(body)
            written.append(path)
    return written


def write_index(names: list[str]) -> None:
    links = "\n".join(
        f'<li><a href="{n}">{n}</a></li>' for n in sorted(names) if "__" not in n
    )
    themed = "\n".join(
        f'<li><a href="{n}">{n}</a></li>' for n in sorted(names) if "__" in n
    )
    with open(os.path.join(OUT, "index.html"), "w", encoding="utf-8") as fh:
        fh.write(
            "<!doctype html><meta charset=utf-8><title>kurisu-web preview</title>"
            '<link rel="stylesheet" href="static/css/style.css">'
            "<main><h1>Preview</h1>"
            "<p class=standing>Fabricated data. Not real server statistics.</p>"
            f"<h2>Pages (follows your OS theme)</h2><ul class=stat-list>{links}</ul>"
            f"<h2>Forced theme</h2><ul class=stat-list>{themed}</ul></main>"
        )


def find_chrome() -> str | None:
    for name in CHROME_CANDIDATES:
        path = shutil.which(name)
        if path:
            return path
    return None


def serve_background() -> socketserver.TCPServer:
    handler = lambda *a, **kw: http.server.SimpleHTTPRequestHandler(*a, directory=OUT, **kw)
    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.TCPServer(("127.0.0.1", PORT), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def screenshot(chrome: str) -> None:
    os.makedirs(SHOTS, exist_ok=True)
    # Only the pages worth eyeballing — every template is still rendered.
    # moderation_export_running sits alongside moderation so both states of
    # the export card (done / running) get looked at, not just the default.
    # health_degraded likewise: one failed cog, no start time, no heartbeat.
    for page in ["dashboard", "channel", "leaderboards", "me", "member", "moderation",
                 "moderation_export_running", "memory", "memory_empty", "memory_listening_off", "usage", "usage_outdated",
                 "health", "health_degraded", "health_evals_running", "picker", "login"]:
        for theme in THEMES:
            for label, width, height in VIEWPORTS:
                if label == "mobile" and page not in ("dashboard", "channel", "me", "health", "health_degraded",
                                                      "health_evals_running", "memory", "usage"):
                    continue
                # The memory pages run long: "Tidy up" sits below the channel
                # list and the report, far past the usual window.
                if page.startswith("memory"):
                    height = 6000 if label == "wide" else 9800
                # The health pages carry the prompt checks' table below the
                # cogs, files and usage.
                if page.startswith("health"):
                    height = 4600 if label == "wide" else 7800
                out = os.path.join(SHOTS, f"{page}-{theme}-{label}.png")
                subprocess.run([
                    chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                    "--virtual-time-budget=4000", f"--window-size={width},{height}",
                    f"--screenshot={out}",
                    f"http://127.0.0.1:{PORT}/{page}__{theme}.html",
                ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                print(f"  shot {os.path.relpath(out, REPO)}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--serve", action="store_true", help=f"serve .preview/ on :{PORT}")
    ap.add_argument("--shots", action="store_true", help="write screenshots (implies --serve)")
    ap.add_argument("--open", action="store_true", help="open a browser at the index")
    args = ap.parse_args()

    os.makedirs(OUT, exist_ok=True)
    # Symlink rather than copy so edits to the real CSS show up on reload.
    link = os.path.join(OUT, "static")
    if os.path.islink(link):
        os.remove(link)
    elif os.path.isdir(link):
        shutil.rmtree(link)
    os.symlink(STATIC, link)

    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=True)
    env.filters["human_bytes"] = _human_bytes
    env.filters["human_duration"] = _human_duration
    env.filters["usd"] = usd
    env.filters["compact"] = _compact
    env.filters["note_origin"] = note_origin
    env.filters["note_mod"] = note_mod
    env.filters["channel_groups"] = channel_groups
    env.filters["channel_depth"] = channel_depth
    env.filters["listen_result"] = listen_result
    env.filters["memory_count_mode"] = memory_count_mode
    env.filters["channels_counted"] = channels_counted
    env.filters["reach_view"] = reach_view
    env.filters["optout_view"] = optout_view
    written = render(env)
    write_index(written)
    print(f"rendered {len(written)} files to {os.path.relpath(OUT, REPO)}/")

    if not (args.serve or args.shots or args.open):
        return 0

    httpd = serve_background()
    print(f"serving http://127.0.0.1:{PORT}/")

    if args.shots:
        chrome = find_chrome()
        if not chrome:
            print("no chrome/chromium found — skipping screenshots", file=sys.stderr)
        else:
            screenshot(chrome)

    if args.open:
        webbrowser.open(f"http://127.0.0.1:{PORT}/")

    if args.serve or args.open:
        print("ctrl-c to stop")
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            print()
    httpd.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
