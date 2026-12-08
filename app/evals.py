"""Wording for the "Prompt checks" section of the bot health page. Kept free
of the app's configuration so scripts/preview.py can import it.

The bot's `GET /api/evals` answers `state`, `ready`, `cases`, `kinds`,
`requests` (an upper bound for the default 3 runs of every case), `progress`
({done, total} while running), `last` (the last result) and `retry_after`.
`evals_view` words all of it: the template renders it on page load, the data
route sends it as JSON, and evals.js redraws from that with textContent only.
Everything in `last` that came from a model (a case's failures) is untrusted
text, so it only ever travels as a plain string."""

import math

from app.notes import _count, _int, _list, _utc_minute, _wait, usd

# The kinds of checks, as the bot names them. The POST route forwards only
# these; how many cases each has is the bot's to say.
EVALS_KINDS = ("reply", "listen", "tidy", "names")
# Runs of each case a request may ask for (the bot refuses anything else).
EVALS_RUNS = (1, 5)

_KIND_LABEL = {"reply": "Reply", "listen": "Listen", "tidy": "Tidy", "names": "Names"}

EVALS_INTRO = (
    "These checks send invented situations to Claude with the prompts the bot is using now: a member "
    "talks to her, a chat is overheard, notes are tidied up, a name is checked. The bot's own code then "
    "judges what it would have stored or blocked. No server data is used and no note is stored."
)
EVALS_NO_KEY = "Checks need an API key for Claude, and the bot has none."
EVALS_RUNNING = "Claude is answering the cases."
# From this many requests on, a run takes a long time: the bot sends a few at
# a time and each can take tens of seconds, so 90 are roughly 10 to 15 minutes.
# Below it, "a few minutes"; no more precision than that.
_LONG_RUN = 60
EVALS_NEVER = "The checks have not been run yet. The first run shows its result here."

# A model's answer inside a failure is cut by the bot; this is only a guard
# against a bot that doesn't.
_FAILURE_MAX = 1000


def evals_body_ok(body) -> str | None:
    """What the POST route checks before asking the bot: `runs` an int in
    EVALS_RUNS (a bool is not one) and `kinds` a list of known kinds. Returns
    the bot's own error wording ("invalid runs", "invalid kinds") for a body
    that is wrong, None for one that is fine. Missing keys are fine: the bot
    has defaults."""
    if not isinstance(body, dict):
        return "invalid json"
    if "runs" in body:
        runs = body["runs"]
        if not isinstance(runs, int) or isinstance(runs, bool) or not EVALS_RUNS[0] <= runs <= EVALS_RUNS[1]:
            return "invalid runs"
    if "kinds" in body:
        kinds = body["kinds"]
        if not isinstance(kinds, list) or not all(isinstance(k, str) and k in EVALS_KINDS for k in kinds):
            return "invalid kinds"
    return None


def _number(value) -> float | None:
    """A usable amount of money from the bot, or None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return value


def _requests(state: dict) -> int:
    return _int(state.get("requests"))


def _duration(requests: int) -> str:
    """How long a run can take, from the number of requests it sends. Empty
    when the bot didn't say how many."""
    if not requests:
        return ""
    return "can take 10 minutes or more" if requests >= _LONG_RUN else "can take a few minutes"


def _case_view(case, runs_each: int) -> dict | None:
    if not isinstance(case, dict):
        return None
    passed, runs = _int(case.get("passed")), _int(case.get("runs"))
    kind = case.get("kind")
    kind = kind if isinstance(kind, str) else ""
    title = case.get("title")
    failures = [f[:_FAILURE_MAX] + ("…" if len(f) > _FAILURE_MAX else "")
                for f in _list(case.get("failures")) if isinstance(f, str) and f.strip()]
    if runs == 0:
        look, result = "none", "Not run"
    elif passed >= runs and 0 < runs < runs_each:
        # Everything it ran passed, but it ran fewer times than asked: the bot
        # doesn't count it as passed, so it isn't shown as one.
        look, result = "short", f"{passed}/{runs}"
    elif passed >= runs:
        look, result = "ok", f"{passed}/{runs}"
    else:
        look, result = "failed", f"{passed}/{runs}"
    return {
        "kind": _KIND_LABEL.get(kind, kind or "—"),
        "title": title if isinstance(title, str) and title else str(case.get("id") or "—"),
        "result": result,
        "look": look,
        "badge": {"ok": "badge-good", "failed": "badge-critical", "none": "badge-neutral", "short": "badge-neutral"}[look],
        # A case that made fewer runs than the run asked for says so.
        "note": f"{runs} of {runs_each} runs made" if 0 < runs < runs_each else "",
        "failures": failures,
        "failures_label": _count(len(failures), "failure") if failures else "",
    }


def _last_view(last) -> dict | None:
    """The last result: a summary line, why it stopped, and the cases with the
    failed ones first (the bot's order otherwise)."""
    if not isinstance(last, dict):
        return None
    runs_each = _int(last.get("runs"))
    when = _utc_minute(last.get("finished")) or _utc_minute(last.get("started"))
    head = "Last run" + (f" {when}" if when else "")
    total = _int(last.get("total"))
    parts = [f"{head}: {_int(last.get('passed')):,} of {_count(total, 'case')} passed"
             + (f" ({_count(runs_each, 'run')} each)." if runs_each else ".")]
    tokens = last.get("tokens") if isinstance(last.get("tokens"), dict) else {}
    parts.append(f"{_count(last.get('requests'), 'request')} sent, {_int(tokens.get('input')):,} tokens in "
                 f"and {_int(tokens.get('output')):,} out.")
    cost = _number(last.get("cost"))
    parts.append("Cost unknown." if cost is None else f"Estimated cost {usd(cost)}.")
    stopped = last.get("stopped")
    cases = [v for v in (_case_view(c, runs_each) for c in _list(last.get("cases"))) if v]
    order = {"failed": 0, "short": 1, "ok": 2, "none": 3}
    cases.sort(key=lambda c: order[c["look"]])
    finished = last.get("finished") or last.get("started")
    return {
        "summary": " ".join(parts),
        # The bot's own words, shown as they are.
        "stopped": f"Stopped early: {stopped}." if isinstance(stopped, str) and stopped.strip() else "",
        "cases": cases,
        # Tells the page whether a run that just ended left a new result.
        "stamp": finished if isinstance(finished, str) else "",
    }


def evals_view(state) -> dict | None:
    """The "Prompt checks" section as the health page shows it, every string
    worded here. None when the bot's answer isn't an object."""
    if not isinstance(state, dict):
        return None
    running = state.get("state") == "running"
    ready = state.get("ready") is True
    retry = 0 if running else _int(state.get("retry_after"))
    requests, cases = _requests(state), _int(state.get("cases"))
    if requests:
        spend = f"at most {requests:,} requests to Claude"
        armed = f"Send up to {requests:,} requests?"
    else:
        spend = "a request to Claude for every run of every case"
        armed = "Run the checks? It costs money."
    each = f" (3 runs of each of {_count(cases, 'case')})" if requests and cases else ""
    duration = _duration(requests)
    progress = state.get("progress") if isinstance(state.get("progress"), dict) else None
    if not running:
        status = "" if ready else EVALS_NO_KEY
    elif progress and _int(progress.get("total")):
        status = f"{_int(progress.get('done')):,} of {_int(progress.get('total')):,} case runs done."
    else:
        status = EVALS_RUNNING + (f" This {duration}." if duration else "")
    last = _last_view(state.get("last"))
    return {
        "state": "running" if running else "idle",
        "ready": ready,
        "blocked": not ready or running or retry > 0,
        "retry_after": retry,
        "intro": EVALS_INTRO,
        "cost": f"A run costs real money: it sends {spend}{each}" + (f" and {duration}." if duration else "."),
        # What the page says once a run has started or is going on.
        "started": "The checks have started." + (f" This {duration}." if duration else ""),
        "label": "Run checks",
        "running_label": "Running…",
        "armed": armed,
        "status": status,
        "cooldown": f"The next run is possible in {_wait(retry)}." if retry > 0 and ready else "",
        "never": EVALS_NEVER,
        "last": last,
    }
