"""A class at work: who is here, and who looks as if they need their instructor (pure).

``attention`` reads one student the way an instructor walking through the room
would: an asked question first, then a lab that doesn't start, then an exercise that
isn't moving. It only says what it sees, so it is right more often than clever:
nobody is called stuck for being slow, only for trying in vain or standing still.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from domain import exercises

Json = dict[str, Any]

# The app in a student's browser asks for news every few seconds (less often in a
# tab they don't look at), and a sign of life is written down once a minute.
HERE_FOR = timedelta(seconds=150)
# Nobody waits for an answer this long: they left with their hand up.
HELP_FOR = timedelta(hours=2)
# An exercise nobody touched for this long isn't today's class.
TODAY = timedelta(hours=12)
MANY_TRIES = 3
QUIET_MIN = 10


def here(last_seen: datetime | None, now: datetime) -> bool:
    return last_seen is not None and now - last_seen <= HERE_FOR


def asks(help_at: datetime | None, now: datetime) -> datetime | None:
    """Since when they have been asking for help, if they still are."""
    return help_at if help_at is not None and now - help_at <= HELP_FOR else None


def last_moved(started: datetime, progress: Json) -> datetime:
    """When something last happened in a try: a check, an answer, a hint."""
    at = [
        exercises.parse(p.get(k))
        for p in (progress or {}).values()
        for k in ("met_at", "checked_at", "answered_at", "hint_at", "held_at")
    ]
    return max([started, *(a for a in at if a is not None)])


def minutes(seconds: float) -> str:
    return f"{max(1, round(seconds / 60))} min"


def attention(student: Json, now: datetime) -> Json | None:
    """Why this student may need their instructor: ``{"kind", "text"}``, or None.

    ``student``: ``here``, ``last_seen_at``, ``help_at``, ``lab`` (``status``) and
    ``exercise`` (``submitted_at``, ``over_by_s``, ``quiet_s`` and its ``goals`` with
    ``title``, ``met``, ``tries``, ``outcome``)."""

    def says(kind: str, text: str) -> Json:
        return {"kind": kind, "text": text}

    if student.get("help_at") is not None:
        waited = (now - student["help_at"]).total_seconds()
        ago = f", {minutes(waited)} ago" if waited >= 60 else ""
        return says("help", f"Asked for help{ago}")
    ex = student.get("exercise")
    working = ex is not None and ex.get("submitted_at") is None
    if not student.get("here"):
        seen = student.get("last_seen_at")
        if working and seen is not None:
            return says("away", f"Left {minutes((now - seen).total_seconds())} ago")
        return None
    if (student.get("lab") or {}).get("status") == "error":
        return says("lab", "Their lab has a problem")
    if not working:
        return None
    unmet = [g for g in ex["goals"] if not g["met"]]
    failed = next((g for g in unmet if g.get("outcome") == "error"), None)
    if failed is not None:
        return says("check", f"“{failed['title']}” couldn't be checked")
    hard = max(unmet, key=lambda g: g.get("tries") or 0, default=None)
    if hard is not None and (hard.get("tries") or 0) >= MANY_TRIES:
        return says("tries", f"{hard['tries']} tries at “{hard['title']}”")
    if ex.get("over_by_s"):
        return says("time", f"{minutes(ex['over_by_s'])} over time")
    if unmet and ex["quiet_s"] >= QUIET_MIN * 60:
        return says("quiet", f"Nothing new for {minutes(ex['quiet_s'])}")
    return None
