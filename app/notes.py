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
