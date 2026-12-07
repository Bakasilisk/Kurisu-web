"""Wording for Kurisu's notes on the memory page. Kept free of the app's
configuration so scripts/preview.py can import it."""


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
