"""Wording for Kurisu's notes on the memory page. Kept free of the app's
configuration so scripts/preview.py can import it."""

from datetime import datetime, timezone


def note_origin(note: dict) -> str:
    """Where a note comes from, as the caption under it. A note with a
    `channel` was overheard there; a mod's edit makes it "entered by" but
    keeps the channel. The channel's name is missing once it is deleted, the
    date for a note whose stored time is unusable."""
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
    return f"{text} · {ts[:10]}" if isinstance(ts, str) and ts else text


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


def channel_depth(channel: dict) -> str:
    """The caption under a channel in the listening list: what she counted
    there since her last run and how far back the next run would read (the
    busiest channel reads further). Empty for an older bot that sends
    neither, and for an exclusion whose channel is gone."""
    if "heard" not in channel or not channel.get("eligible", True):
        return ""
    heard = channel.get("heard") or 0
    counted = f"{heard} new since her last run" if heard else "Nothing new since her last run"
    if channel.get("excluded"):
        return counted
    limit = channel.get("read_limit")
    if limit is None:
        return counted
    busiest = " (busiest channel)" if limit > 100 else ""
    return f"{counted} · next run reads the newest {limit}{busiest}"


# How a run came about, as the caption says it.
_LISTEN_VIA = {"auto": "automatic", "discord": "from Discord", "web": "from the dashboard"}
# The fewest usable lines a manual run sends on (the bot's
# LISTEN_MANUAL_MIN_LINES); an automatic run waits for more.
LISTEN_MANUAL_MIN_LINES = 5


def _count(n, word: str) -> str:
    n = n if isinstance(n, int) else 0
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _utc_minute(at) -> str:
    """An ISO 8601 time as "YYYY-MM-DD HH:MM UTC", the way the other pages
    show times. Empty if the bot sent nothing usable."""
    if not isinstance(at, str) or not at:
        return ""
    try:
        when = datetime.fromisoformat(at)
    except ValueError:
        return ""
    if when.tzinfo is not None:
        when = when.astimezone(timezone.utc)
    return when.strftime("%Y-%m-%d %H:%M UTC")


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
        if last.get("via") == "auto":
            return f"{head}: too little to read ({found})."
        return f"{head}: too little to read ({found}; she needs {LISTEN_MANUAL_MIN_LINES})."
    if outcome == "failed":
        return f"{head}: the request didn't go through; nothing was kept."
    if outcome == "off":
        return f"{head}: listening was off."
    if outcome == "disabled":
        return f"{head}: memory was off."
    return f"{head}."
