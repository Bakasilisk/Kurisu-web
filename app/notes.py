"""Wording for Kurisu's notes on the memory page. Kept free of the app's
configuration so scripts/preview.py can import it."""

import re
from datetime import datetime, timezone


def note_origin(note: dict) -> str:
    """Where a note comes from, as the caption under it. A note with a
    `channel` was overheard there; a mod's edit makes it "entered by" but
    keeps the channel. The channel's name is missing once it is deleted, the
    date for a note whose stored time is unusable. A note of hers that a
    moderator adjusted since says when."""
    by = (note.get("by") or {}).get("name") or "Unknown"
    channel = note.get("channel")
    where = f" in #{channel['name']}" if channel and channel.get("name") else ""
    if note.get("source") == "mod":
        text = f"Entered by {by}" + (f", originally overheard{where}" if channel else "")
    elif channel:
        text = f"Kurisu, overheard{where}, from a message by {by}"
    else:
        text = f"Kurisu, from a message by {by}"
    ts = note.get("ts")
    text = f"{text} · {ts[:10]}" if isinstance(ts, str) and ts else text
    # The badge names the moderator (note_mod); the day goes here, where a
    # touch screen can read it too. A mod's own note already has its date.
    state = _mod_state(note) if note.get("source") != "mod" and isinstance(note.get("mod"), dict) else None
    if state and state["when"]:
        day = f"{state['when']:%Y-%m-%d}"
        text += f" · adjusted {day}" if state["stands"] else f" · replaced a moderator's edit from {day}"
    return text


def _name(user) -> str:
    """A moderator's name for note_mod; "a moderator" when the bot can't
    name them."""
    name = user.get("name") if isinstance(user, dict) else None
    return name if isinstance(name, str) and name and name != "Unknown" else "a moderator"


def _known(user) -> bool:
    """A user object the bot sent with something in it (an id or a name)."""
    return isinstance(user, dict) and bool(user.get("id") or user.get("name"))


def _mod_state(note) -> dict | None:
    """Who last entered, edited or approved a note's text as a moderator,
    when (None if unusable), and whether that text still stands. From the
    bot's `mod` (`by`, `at`), kept even after Kurisu replaced the text (then
    the note isn't the mod's and its `ts` is newer than `at`); for a note
    entered by a mod without one (an older bot, or a note from before the
    field), its `by` and `ts`. None for a note no mod touched, and for a
    `mod` with neither a usable `by` (id or name) nor a usable `at`."""
    if not isinstance(note, dict):
        return None
    mod = note.get("mod")
    own = note.get("source") == "mod"
    if isinstance(mod, dict) and (_known(mod.get("by")) or _parse_utc(mod.get("at"))):
        by, when = mod.get("by"), _parse_utc(mod.get("at"))
    elif own:
        by, when = note.get("by"), _parse_utc(note.get("ts"))
    else:
        return None
    ts = _parse_utc(note.get("ts"))
    stands = own or when is None or ts is None or when >= ts
    return {"name": _name(by), "when": when, "stands": stands}


def note_mod(note: dict) -> dict | None:
    """The moderator badge on a note's row, or None (see _mod_state): "Edited
    by Mayu" with a brand edge on the row (`edge`) while the mod's text
    stands, "Earlier edited by Mayu" without the edge once Kurisu replaced
    it; the tooltip ("Adjusted by Mayu on 2026-12-07.") has the date. The
    template uses it as a filter and the edit route adds it to the bot's
    answer as `mod_mark`, from which memory.js redraws badge and edge."""
    state = _mod_state(note)
    if state is None:
        return None
    name, when = state["name"], state["when"]
    on = f" on {when:%Y-%m-%d}" if when else ""
    if state["stands"]:
        return {"badge": f"Edited by {name}", "title": f"Adjusted by {name}{on}.", "edge": True}
    return {"badge": f"Earlier edited by {name}", "title": f"Adjusted by {name}{on}, replaced since.", "edge": False}


def channel_groups(channels: list[dict]) -> list[dict]:
    """The listening channel list, as the memory page shows it: runs of
    channels sharing a category, in the server's order (the bot sends them
    that way), then one group with the exclusions whose channel is deleted
    or no longer public (`eligible: false`, `orphan: True` on the group)."""
    groups: list[dict] = []
    orphans = []
    for ch in channels or []:
        if not ch.get("eligible", True):
            orphans.append(ch)
            continue
        category = ch.get("category")
        if not groups or groups[-1]["category"] != category:
            groups.append({"category": category, "orphan": False, "channels": []})
        groups[-1]["channels"].append(ch)
    if orphans:
        groups.append({"category": None, "orphan": True, "channels": orphans})
    return groups


# How the bot counted `heard` (memory_count_mode): "since_run" is an older
# bot's count of messages since her last run, "window" the usable lines in
# the 6 hours before `channels_counted_at`, "uncounted" a bot that hasn't
# counted since it (re)loaded.
COUNT_MODES = ("since_run", "window", "uncounted")


def memory_count_mode(memory) -> str:
    """Which of COUNT_MODES the memory answer's channel counts are in."""
    if not isinstance(memory, dict) or "channels_counted_at" not in memory:
        return "since_run"
    return "window" if memory.get("channels_counted_at") else "uncounted"


def channels_counted(memory) -> str:
    """The caption above the channel list: when she last counted the
    channels. Empty for an older bot, which counts differently."""
    mode = memory_count_mode(memory)
    if mode == "since_run":
        return ""
    if mode == "uncounted":
        return "Not counted yet — she reads the channels when a run is due."
    when = _parse_utc(memory.get("channels_counted_at"))
    if when is None:
        return "Not counted yet — she reads the channels when a run is due."
    if when.date() == datetime.now(timezone.utc).date():
        return f"Counted {when:%H:%M} UTC."
    return f"Counted {when:%Y-%m-%d %H:%M} UTC."


def channel_depth(channel: dict, mode: str = "since_run") -> str:
    """The caption under a channel in the listening list: what she counted
    there (see COUNT_MODES) and how far back the next run would read (the
    busiest channel reads further). Empty for an older bot that sends
    neither, and for an exclusion whose channel is gone."""
    if "heard" not in channel or not channel.get("eligible", True):
        return ""
    heard = channel.get("heard") or 0
    if mode == "window":
        counted = (f"{_count(heard, 'line')} in the last 6 hours" if heard
                   else "No lines in the last 6 hours")
    elif mode == "uncounted":
        counted = ""
    else:
        counted = f"{heard} new since her last run" if heard else "Nothing new since her last run"
    limit = None if channel.get("excluded") else channel.get("read_limit")
    if limit is None:
        return counted
    busiest = " (busiest channel)" if limit > 100 else ""
    reads = f"next run reads the newest {limit}{busiest}"
    return f"{counted} · {reads}" if counted else reads[0].upper() + reads[1:]


# How a run came about, as the caption says it.
_LISTEN_VIA = {"auto": "automatic", "discord": "from Discord", "web": "from the dashboard"}


def _count(n, word: str) -> str:
    n = n if isinstance(n, int) else 0
    return f"{n:,} {word}" if n == 1 else f"{n:,} {word}s"


def _parse_utc(at) -> datetime | None:
    """An ISO 8601 time from the bot, in UTC (a naive one is taken as UTC).
    None if the bot sent nothing usable."""
    if not isinstance(at, str) or not at:
        return None
    try:
        when = datetime.fromisoformat(at)
        if when.tzinfo is None:
            return when.replace(tzinfo=timezone.utc)
        # A time at the ends of the calendar can't be moved to UTC.
        return when.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def _utc_minute(at) -> str:
    """An ISO 8601 time as "YYYY-MM-DD HH:MM UTC", the way the other pages
    show times. Empty if the bot sent nothing usable."""
    when = _parse_utc(at)
    return when.strftime("%Y-%m-%d %H:%M UTC") if when else ""


def listen_result(last) -> str:
    """The caption about her last listening run, under the "Listen now"
    button and in the poll's answer once a run is over. Empty without one."""
    if not isinstance(last, dict):
        return ""
    when = _utc_minute(last.get("at"))
    via = _LISTEN_VIA.get(last.get("via"))
    head = "Last run" + (f" {when}" if when else "") + (f" ({via})" if via else "")
    outcome = last.get("outcome")
    lines = last.get("lines")
    if outcome == "ok":
        return (f"{head}: read {_count(lines, 'line')} in {_count(last.get('channels'), 'channel')}, "
                f"kept {_count(last.get('notes'), 'note')}.")
    if outcome == "quiet":
        found = "no usable lines" if not lines else _count(lines, "usable line")
        # The minimum comes from the bot (20 for an automatic run, 5 for a
        # manual one); an older bot doesn't say.
        need = last.get("min_lines")
        if isinstance(need, int) and not isinstance(need, bool):
            return f"{head}: too little to read ({found}; she needs {need})."
        return f"{head}: too little to read ({found})."
    if outcome == "failed":
        return f"{head}: the request didn't go through; nothing was kept."
    if outcome == "off":
        return f"{head}: listening was off."
    if outcome == "disabled":
        return f"{head}: memory was off."
    return f"{head}."


def usd(amount) -> str:
    """Estimated cost, as every page shows it: "$1.23", "<$0.01" for a
    non-zero amount that would round to nothing, "—" when there is no price.
    (app.main registers it as the `usd` filter.)"""
    if amount is None:
        return "—"
    if 0 < amount < 0.01:
        return "<$0.01"
    return f"${amount:,.2f}"


# The listening report's period choices; anything else falls back to the first.
LISTEN_REPORT_DAYS = (7, 14, 30)

# A run's outcome in the report's list.
_REPORT_OUTCOME = {
    "ok": "Done",
    "quiet": "Too little to read",
    "failed": "Failed",
    "off": "Listening was off",
    "disabled": "Memory was off",
}
_REPORT_VIA = {"auto": "Automatic", "discord": "Discord", "web": "Dashboard"}


def _int(n) -> int:
    return n if isinstance(n, int) and not isinstance(n, bool) else 0


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _fates(item: dict) -> str:
    """"2 kept, 1 deleted": what became of a run's (or a period's) notes."""
    parts = [f"{_int(item.get(f'notes_{fate}')):,} {fate}"
             for fate in ("kept", "edited", "deleted") if _int(item.get(f"notes_{fate}"))]
    return ", ".join(parts)


def _report_read(run: dict) -> str:
    outcome = run.get("outcome")
    if outcome in ("off", "disabled"):
        return "—"
    lines = _int(run.get("lines"))
    if outcome == "quiet":
        need = run.get("min_lines")
        found = _count(lines, "line") if lines else "No lines"
        return f"{found}, needs {need}" if isinstance(need, int) and not isinstance(need, bool) else found
    return f"{_count(lines, 'line')} in {_count(run.get('channels'), 'channel')}"


def _report_notes(run: dict) -> str:
    notes = _int(run.get("notes"))
    if not notes:
        return "—"
    fates = _fates(run)
    return f"{notes:,} ({fates})" if fates else f"{notes:,}"


def listen_report_view(report: dict) -> dict:
    """The listening report as the memory page shows it, every string worded
    here: the template renders it on page load, the report's data route
    sends it as JSON and memory.js redraws the section from it (textContent
    only) when the period changes."""
    days = _int(report.get("days")) or LISTEN_REPORT_DAYS[0]
    totals = report.get("totals")
    if not isinstance(totals, dict):
        totals = {}
    model = report.get("model") or ""
    effort = report.get("effort") or ""
    if model and effort:
        head = f"Last {days} days · {model}, effort {effort}"
    elif model:
        head = f"Last {days} days · {model}"
    else:
        head = f"Last {days} days"
    notes = _int(totals.get("notes"))
    kept = _int(totals.get("notes_kept"))
    fates = [f"{_int(totals.get(f'notes_{fate}')):,} {fate}" for fate in ("edited", "deleted")]
    cost = totals.get("cost")
    per_kept = totals.get("cost_per_kept_note")
    tiles = [
        {"label": "Runs", "value": f"{_int(totals.get('runs')):,}",
         "caption": _count(totals.get("calls"), "model call")},
        {"label": "Lines read", "value": f"{_int(totals.get('lines')):,}",
         "caption": f"{_int(totals.get('input')):,} tokens in, {_int(totals.get('output')):,} out"},
        {"label": "Notes kept", "value": f"{kept:,}",
         "caption": f"of {notes:,} taken · " + " · ".join(fates)},
        {"label": "Estimated cost", "value": usd(cost),
         "caption": "No known price for this model" if cost is None else "At list prices, in US dollars"},
        {"label": "Cost per kept note", "value": usd(per_kept),
         "caption": "No note kept" if per_kept is None and not kept else "Total cost over the notes still kept"},
    ]
    per_day = [
        {"day": d.get("day") or "", "runs": f"{_int(d.get('runs')):,}", "lines": f"{_int(d.get('lines')):,}",
         "notes": f"{_int(d.get('notes')):,}", "cost": usd(d.get("cost"))}
        for d in _list(report.get("per_day")) if isinstance(d, dict)
    ]
    runs = [
        {"when": _utc_minute(r.get("at")) or "—",
         "via": _REPORT_VIA.get(r.get("via"), r.get("via") or "—"),
         "outcome": _REPORT_OUTCOME.get(r.get("outcome"), r.get("outcome") or "—"),
         "read": _report_read(r), "notes": _report_notes(r)}
        for r in _list(report.get("runs")) if isinstance(r, dict)
    ]
    return {
        "days": days,
        "head": head,
        "tiles": tiles,
        "per_day": per_day,
        "runs": runs,
        "empty": "" if _int(totals.get("runs")) or runs else "No runs in this period.",
        "fates_note": "Kept: still there as an overheard note. Edited: a mod changed it. Deleted: gone.",
    }


# --- How much of the notes fits ------------------------------------------
# The bot's `reach` (in its memory answer): how many characters of notes fit
# into one request (`ceiling`), and how big the server's notes (`server`),
# the biggest one member's conversation can need (`largest`) and all of them
# (`all`) are. Past the ceiling the newest notes go along and the oldest are
# left out; nothing is deleted.
_REACH_KEYS = ("ceiling", "server", "largest", "all", "notes", "review_reads")


def _percent(part: int, whole: int) -> int:
    """part/whole as a whole percentage, half rounded up."""
    return (part * 200 + whole) // (whole * 2)


def reach_view(reach, tidy: bool = True) -> dict | None:
    """The line above the note list about how much of the notes fits into a
    conversation, or None when there is nothing to say: no `reach` (an older
    bot), unusable values, or everything comfortably fits. `severity` is
    "warning" once a conversation leaves notes out, "info" before. `tidy`
    says whether the page shows "Tidy up" with a review that can be started
    (not without an API key); without it the line neither mentions a review
    nor points there. `largest` is the server's notes plus one member's, the
    one whose notes take up the most room; a conversation with several
    members carries more, hence "come on top"."""
    if not isinstance(reach, dict):
        return None
    values = {k: reach.get(k) for k in _REACH_KEYS}
    if not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in values.values()):
        return None
    ceiling, server, largest = values["ceiling"], values["server"], values["largest"]
    if ceiling <= 0:
        return None
    sentences = []
    warning = False
    if server > ceiling:
        warning = True
        sentences.append("The notes about the server alone are more than fits into a conversation, "
                         "so she leaves the oldest of them out of every conversation.")
    else:
        if server * 2 >= ceiling:
            # Below the ceiling it never says 100%. What happens past it is
            # left to the next sentence when that already says so.
            pct = min(_percent(server, ceiling), 99) if server < ceiling else 100
            past = "" if largest > ceiling else " Past 100%, she no longer sees the oldest ones."
            sentences.append(f"The notes about the server go into every conversation and fill {pct}% "
                             f"of what fits; the notes about the members taking part come on top.{past}")
        if largest > ceiling:
            warning = True
            sentences.append("In conversations with the member whose notes take up the most room, "
                             "she already leaves the oldest notes out.")
    notes, reads = values["notes"], values["review_reads"]
    if tidy and values["all"] > ceiling and 0 < reads < notes:
        sentences.append(f"A review (\"Tidy up\") reads only the oldest {reads:,} of {notes:,} notes.")
    if not sentences:
        return None
    sentences.append("To make room, delete or merge notes; \"Tidy up\" above helps."
                     if tidy else "To make room, delete or merge notes.")
    return {"severity": "warning" if warning else "info", "text": " ".join(sentences)}


# --- Tidy up -------------------------------------------------------------
# Suggestions for cleaning up the notes: the bot's rules (computed on every
# read) and the last review by Claude. A suggestion's key is the bot's 16 hex
# characters; anything else never goes into a URL or on to the bot.
_TIDY_KEY = re.compile(r"[0-9a-fA-F]{16}")


def tidy_key_ok(key) -> bool:
    return isinstance(key, str) and _TIDY_KEY.fullmatch(key) is not None


def _wait(seconds: int) -> str:
    """How long a cooldown still runs, roughly: "about 5 minutes"."""
    minutes = max(1, -(-seconds // 60))
    if minutes < 60:
        return f"about {_count(minutes, 'minute')}"
    hours = round(minutes / 60)
    return "about an hour" if hours == 1 else f"about {hours} hours"


def tidy_status(state: dict) -> str:
    """The caption next to "Review notes": how the last review went, and when
    the next one is possible if that isn't now (tidy_last + tidy_cooldown,
    which the page renders apart so the second can go once it has run out)."""
    cooldown = tidy_cooldown(state)
    return f"{tidy_last(state)} {cooldown}" if cooldown else tidy_last(state)


def tidy_cooldown(state: dict) -> str:
    """When the next review is possible, if that isn't now. Empty otherwise."""
    retry = _int(state.get("retry_after"))
    return f"The next one is possible in {_wait(retry)}." if retry > 0 else ""


def tidy_last(state: dict) -> str:
    """How the last review went."""
    outcome = state.get("outcome")
    if outcome == "ok":
        when = _utc_minute(state.get("reviewed_at"))
        head = f"Last review: {when}" if when else "Last review"
        read = state.get("reviewed_notes")
        if isinstance(read, int) and not isinstance(read, bool):
            text = f"{head}, {_count(read, 'note')} read."
        else:
            text = f"{head}."
    elif outcome == "failed":
        text = "The last review failed."
    else:
        text = "Not reviewed yet."
    return text


def _tidy_note(note) -> dict | None:
    if not isinstance(note, dict):
        return None
    return {"id": _int(note.get("id")), "text": str(note.get("text") or "")}


def _tidy_reason(s: dict, notes: list, keep: dict | None) -> str:
    """One sentence on why: the review's own, or a fixed one for a rule."""
    if s.get("source") != "rule":
        return str(s.get("reason") or "")
    if s.get("rule") == "duplicate":
        stays = f"note #{keep['id']}" if keep else "another note"
        says = "Says" if len(notes) == 1 else "They say"
        return f"{says} the same as {stays}, which stays."
    if s.get("rule") == "left":
        return "This member is no longer on the server."
    return str(s.get("reason") or "")


def _tidy_suggestion(s, names: dict) -> dict | None:
    """One suggestion as its card shows it, or None if the bot's entry is
    unusable (and so can't be acted on either)."""
    if not isinstance(s, dict) or not tidy_key_ok(s.get("key")):
        return None
    kind = s.get("kind")
    notes = [n for n in map(_tidy_note, _list(s.get("notes"))) if n]
    if kind not in ("rewrite", "delete") or not notes:
        return None
    keep = _tidy_note(s.get("keep")) if s.get("rule") == "duplicate" else None
    if kind == "rewrite":
        if not isinstance(s.get("text"), str):
            return None
        label = "Merge" if len(notes) > 1 else "Reword"
        result = {"label": "Becomes", "text": s["text"]}
        # A single note reworded deletes nothing, so it doesn't ask twice.
        armed = f"Replace {len(notes)} notes?" if len(notes) > 1 else ""
    else:
        label = "Delete"
        result = {"label": f"Same as #{keep['id']}", "text": keep["text"]} if keep else None
        armed = "Delete this note?" if len(notes) == 1 else f"Delete {len(notes)} notes?"
    about = s.get("about")
    if about is None:
        who = None
    else:
        # As the note groups do it: a member the bot can't name is
        # "Unknown member" with the id, anyone else links to the profile.
        name = names.get(str(about))
        who = {"id": str(about), "name": name if name and name != "Unknown" else None}
    return {
        "key": s["key"],
        "kind": kind,
        "label": label,
        "badge": "badge-critical" if kind == "delete" else "badge-neutral",
        "about": who,
        "notes": notes,
        "result": result,
        "reason": _tidy_reason(s, notes, keep),
        "source": "Rule" if s.get("source") == "rule" else "Claude's review",
        "armed": armed,
    }


def tidy_view(state: dict, names: dict, notes_count: int | None = None) -> dict:
    """The "Tidy up" section as the memory page shows it, every string worded
    here: the template renders it on page load and the poll route sends it as
    JSON. `names` maps member ids to names as the bot's note list gives them
    ("Unknown" for someone it can't name); `notes_count` is how many notes
    the server has, if known (none: nothing to review)."""
    if not isinstance(state, dict):
        state = {}
    running = state.get("state") == "running"
    available = state.get("available") is not False
    retry = _int(state.get("retry_after"))
    ready = available and notes_count != 0
    model = state.get("model") or ""
    effort = state.get("effort") or ""
    if model and effort:
        using = f" ({model}, effort {effort})"
    elif model:
        using = f" ({model})"
    else:
        using = ""
    if not available:
        hint = "Reviews need an API key for Claude, and the bot has none."
    else:
        hint = (f"A review sends this server's notes to Claude once{using}. "
                "It costs a few cents and changes nothing by itself.")
    if notes_count == 0:
        empty = "There are no notes, so there is nothing to review."
    elif state.get("outcome") == "ok" or not available:
        empty = "Nothing to tidy up."
    else:
        empty = ("Nothing to tidy up so far. A review lets Claude look for notes that repeat, "
                 "contradict each other or are out of date.")
    suggestions = [v for v in (_tidy_suggestion(s, names or {}) for s in _list(state.get("suggestions"))) if v]
    return {
        "state": "running" if running else "idle",
        "ready": ready,
        "blocked": not ready or running or retry > 0,
        "retry_after": retry,
        "status": tidy_last(state),
        "cooldown": tidy_cooldown(state),
        "hint": hint,
        "running_hint": "Claude is reading the notes. This can take a few minutes.",
        "empty": empty,
        "suggestions": suggestions,
    }


# The "Opted out" section of the memory page: the members who opted out with
# /mynotes optout and the names the bot checks new notes against. The groups,
# in the order they are shown; "mod" is the one the page edits.
OPTOUT_GROUPS = (
    ("shown", "Shown now"),
    ("self", "Entered by the member"),
    ("seen", "Seen earlier"),
    ("mod", "Added by moderators"),
)

OPTOUT_CAPTION = (
    "Members who opted out with /mynotes optout stay out of other people's notes: she skips their messages in public channels, and no note about someone else or the server names them. What they tell her directly can still become a note about them. To tell, she checks "
    "each new note against the names below: the ones a member carries now, ones they entered themselves, "
    "ones seen earlier while they were opted out, and ones moderators add here. Some of these names were "
    "entered by the members themselves. The names are sent to Claude to check notes against."
)

OPTOUT_EMPTY = "Nobody has opted out."
OPTOUT_NO_NAMES = "No names recorded."
OPTOUT_FIELD_HINT = "Moderators can add up to 10 names per member, 3 to 32 characters each, separated by commas."
# This page's own cap on the field (ten names of 32 characters and their commas
# fit), so a runaway paste isn't sent; the bot's limits are what count.
OPTOUT_FIELD_MAX = 400

_DIGITS = re.compile(r"[0-9]{1,25}")


def digits_ok(value) -> bool:
    """A user id as the route takes it: ASCII digits only (str.isdigit also
    accepts other scripts' digits and superscripts)."""
    return isinstance(value, str) and _DIGITS.fullmatch(value) is not None


def _names(value) -> list[str]:
    return [n for n in _list(value) if isinstance(n, str) and n.strip()]


def optout_names_ok(names) -> bool:
    """What the route checks before asking the bot: a list of strings. How
    many, and how long, is the bot's to refuse."""
    return isinstance(names, list) and all(isinstance(n, str) for n in names)


def optout_member(entry) -> dict | None:
    """One opted-out member's row: who, the groups of names that have any,
    and the moderators' list as the field shows it (`mod_value`). Names stay
    raw: the template escapes them, memory.js sets them with textContent.
    None for an entry without a usable id."""
    if not isinstance(entry, dict):
        return None
    uid = entry.get("id")
    uid = str(uid) if isinstance(uid, int) and not isinstance(uid, bool) else uid
    if not digits_ok(uid):
        return None
    name = entry.get("name")
    name = name if isinstance(name, str) and name.strip() else None
    present = entry.get("present") is not False
    if name is None:
        # A member who left has no name to show; the id is all there is.
        title = "Unknown member" if present else "Left the server"
        status = f"ID {uid}" + ("" if present else ". Not on the server, so not checked until they return.")
    else:
        title = name
        status = "" if present else "Left the server. Not on the server, so not checked until they return."
    groups = []
    for key, label in OPTOUT_GROUPS:
        names = _names(entry.get(key))
        if names:
            groups.append({"key": key, "label": label, "names": names})
    return {
        "id": uid,
        "title": title,
        "present": present,
        "status": status,
        "groups": groups,
        "no_names": OPTOUT_NO_NAMES,
        "mod_value": ", ".join(_names(entry.get("mod"))),
    }


def optout_view(optout) -> dict | None:
    """The whole section, or None when the bot sent no list (an older bot):
    then the page leaves it out. The members keep the bot's order."""
    if not isinstance(optout, list):
        return None
    members = [m for m in (optout_member(e) for e in optout) if m]
    return {
        "caption": OPTOUT_CAPTION,
        "empty": "" if members else OPTOUT_EMPTY,
        "hint": OPTOUT_FIELD_HINT,
        "max": OPTOUT_FIELD_MAX,
        "members": members,
    }
