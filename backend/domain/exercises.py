"""Exercises: goals a student meets in their lab, and how a try is read (pure).

A goal is one of four kinds: ``check`` (the server looks at the lab: can one
node reach another, or does a command on a node succeed or print something),
``answer`` (what the student types matches an accepted answer), ``choice`` (what
they pick from ``choices`` is exactly what is in ``answers``) or ``written``
(a person reads it). Its check, accepted answers, hint, explanation and
solution are the instructor's; ``services.exercises`` decides what a student
sees of them, and when.

A try keeps one small dict per goal id (its *progress*)::

    {"key": fingerprint of the goal when this was recorded,
     "met_at": iso, "met_by": "check" | "answer" | "instructor",
     "tries": int, "outcome": "unmet" | "error", "reason": code, "checked_at": iso,
     "hint_at": iso, "answer": str, "answered_at": iso,
     "comment": str, "reviewed_at": iso,
     "held": "yes" | "no" | "error", "held_reason": code, "held_at": iso}

A goal stays met once it is met. One with ``hold`` is checked again at Submit
(``held``): "no" means it was met earlier but isn't true any more, so it no
longer counts (``lost``); "error", that it could not be looked at again, so it
still does.

An exercise with ``results_at_submit`` tells a student nothing before Submit: a
question can be answered again until then, right or wrong, and every lab goal is
looked at once, at Submit, as the lab is then (``fresh`` in
``services.exercises.record_checks``), so ``hold`` changes nothing there.

``key`` covers what decides the goal (its kind, check and accepted answers), so
rewording a goal keeps what was met, changing how it is checked asks for a new
check, and changing what is accepted compares the given answer again.
"""

from __future__ import annotations

import hashlib
import json
import re
import shlex
from collections.abc import Iterable
from datetime import datetime
from typing import Any

Json = dict[str, Any]

# What a check that could not run says to a student. It never names the device
# or the command: that would tell what is checked, and where.
REASONS: dict[str, str] = {
    "missing": "your lab doesn't have a device it needs. Reset the lesson to its latest "
    "version, then deploy it again",
    "down": "a device it needs isn't running",
    "changed": "the lab stopped or changed while it was being checked",
    "timeout": "the check took too long",
    "no_command": "the device lacks a command the check needs",
    "tools": "the network tools could not be started",
    "failed": "the check itself failed",
}

# When a goal is to be checked again at Submit and there is no lab to look at.
REASONS["no_lab"] = "your lab isn't deployed"

# Exit codes of a command that never really ran (not executable, not found), and
# of one that was killed from outside.
NOT_RUN = (126, 127)
KILLED = (-1, 137, 143)


def normalize(text: str) -> str:
    """How answers are compared: ignoring case and extra spaces."""
    return " ".join((text or "").split()).casefold()


def accepts(answers: list[str], given: str) -> bool:
    wanted = {normalize(a) for a in answers} - {""}
    return normalize(given) in wanted


# Kinds whose answer the server compares by itself.
COMPARED = ("answer", "choice")


def picks_many(goal: Json) -> bool:
    """Whether several choices are right (or were, for a submitted try's goal)."""
    return bool(goal.get("pick_many")) or len(goal.get("answers") or []) > 1


def picked(goal: Json, text: str) -> list[str] | None:
    """The goal's choices named in ``text``, one per line, in the goal's order;
    None if it names anything else, or several where one is right."""
    named = {normalize(line) for line in text.splitlines()} - {""}
    found = [c for c in goal.get("choices") or [] if normalize(c) in named]
    if len(found) != len(named) or (len(found) > 1 and not picks_many(goal)):
        return None
    return found


def right(goal: Json, text: str) -> bool:
    """Whether this answers a goal the server compares by itself."""
    answers = goal.get("answers") or []
    if goal.get("kind") != "choice":
        return accepts(answers, text)
    return {normalize(x) for x in text.splitlines()} - {""} == {normalize(a) for a in answers}


def goal_key(goal: Json) -> str:
    """Fingerprint of what decides the goal (not its wording, hint or explanation)."""
    kind = goal.get("kind")
    what: Any = None
    if kind == "check":
        what = goal.get("check")
    elif kind in COMPARED:
        what = sorted({normalize(a) for a in goal.get("answers") or []})
    blob = json.dumps([kind, what], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def needs_lab(goals: list[Json], setup: Json | None) -> bool:
    return any(g.get("kind") == "check" for g in goals) or has_setup(setup)


def has_setup(setup: Json | None) -> bool:
    return bool((setup or {}).get("steps") or (setup or {}).get("traffic"))


def kept_steps(setup: Json | None) -> list[Json]:
    """The setup's commands that go on in the lab."""
    return [s for s in (setup or {}).get("steps") or [] if s.get("keep")]


def nodes_of(check: Json) -> list[str]:
    """The devices a check needs up."""
    return [check["node"], check["to"]] if check.get("type") == "reach" else [check["node"]]


# ── the reachability check ──────────────────────────────────────────────

# Runs in the source node's network namespace, with the tools image's own
# Python and ping: nothing of the node's is used, so it works on any image and
# shows up in none of its process lists.
REACH_SCRIPT = """
import socket, subprocess, sys, time
ip, port, ok = sys.argv[1], int(sys.argv[2]), False
for i in range(3):
    if i:
        time.sleep(0.5)
    if port:
        try:
            socket.create_connection((ip, port), 2).close()
            ok = True
        except OSError:
            pass
    else:
        ok = subprocess.run(["ping", "-c", "1", "-W", "1", ip],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    if ok:
        break
print("reach:yes" if ok else "reach:no")
""".strip()


def reach_argv(ip: str, port: int | None) -> list[str]:
    return ["python3", "-c", REACH_SCRIPT, ip, str(port or 0)]


def reached(output: str) -> bool | None:
    """The script's verdict, or None when it never got to one."""
    if "reach:yes" in output:
        return True
    if "reach:no" in output:
        return False
    return None


# ── what the live lab view leaves out ───────────────────────────────────

# The live view gets the first 160 characters of a process's command line
# (``ae3gis_collect.CMDLINE_MAX``), the ``sh -lc`` around it included.
CUT_FROM = 140
_OPERATORS = "();<>|&\n"
# Words before a program that aren't in its command line once it runs.
_LEADING = {"nohup", "setsid", "exec", "time", "do", "then", "else", "while", "until", "if", "!"}
_ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=")
# Where the shell fills something in (``$HOST``, a glob): a program's command line
# is known up to there. ``OPEN`` ends such a trace.
_FILLED_IN = re.compile(r"[$`*?~{\[]")
OPEN = "\0"
# A program in a folder the shell fills in (``~/scan.py``): its name is known.
_FILLED_IN_FOLDER = re.compile(r"[^\s/]*[$`*?~{\[]\S*/(?=[^\s/])")


def _flat(text: str) -> str:
    return " ".join(text.split())


def traces(command: str) -> set[str]:
    """The command lines a command can show up with: as written (a shell running
    it), and each program in it as the shell starts it, without quotes,
    redirections and ``&`` (what a shell leaves behind, or replaces itself with)."""
    out = {_flat(command)}

    def add(program: list[str]) -> None:
        line = _flat(" ".join(program))
        if folder := _FILLED_IN_FOLDER.match(line):
            line = line[folder.end() :]
        known = _FILLED_IN.split(line, maxsplit=1)[0]
        if known:
            out.add(line if known == line else known + OPEN)

    words: list[str] = []
    fd: int | None = None  # where a word may be a redirection's number (``2>``)
    target = False  # the next word is a redirection's file
    lex = shlex.shlex(command, posix=True, punctuation_chars=_OPERATORS)
    lex.whitespace, lex.commenters, lex.whitespace_split = " \t\r", "", True
    try:
        tokens = [*lex, "\n"]
    except ValueError:  # quotes that don't pair up: only as written
        return out - {""}
    for token in tokens:
        if token and set(token) <= set(_OPERATORS):
            if "<" in token or ">" in token:
                if words and words[-1].isdigit():
                    fd = len(words) - 1
                target = True
                continue
            add(words)
            if fd is not None:
                add(words[:fd] + words[fd + 1 :])
            words, fd, target = [], None, False
        elif target:
            target = False
        elif words or not (token in _LEADING or _ASSIGNMENT.match(token)):
            words.append(token)
    return out - {""}


def _bare(line: str) -> str:
    """A command line with its program's name only, not where it is."""
    program, space, rest = line.partition(" ")
    return program.rsplit("/", 1)[-1] + space + rest


def _as_script(line: str) -> list[str]:
    """What was typed, if this is a script the kernel started through the
    interpreter in its first line: ``python3 /usr/bin/scan.py -x`` → ``scan.py -x``."""
    words = line.split(" ")
    at = 2 if len(words) > 2 and words[1].startswith("-") else 1
    return [_bare(" ".join(words[at:]))] if len(words) > at and "/" in words[at] else []


def hides(hidden: frozenset[str], args: str) -> bool:
    """Whether a process's command line, cut or not, is one of these ``traces``."""
    line, cut = _flat(args), len(args) >= CUT_FROM

    def one_of(line: str, traces: Iterable[str]) -> bool:
        for trace in traces:
            known = trace.removesuffix(OPEN)
            if line == trace or (cut and known.startswith(line)):
                return True
            if known != trace and f"{line} ".startswith(known):
                return True
        return False

    return one_of(line, hidden) or any(
        one_of(typed, map(_bare, hidden)) for typed in [_bare(line), *_as_script(line)]
    )


# ── reading a try ──────────────────────────────────────────────────────

HELD = ("held", "held_reason", "held_at")
STALE = ("met_at", "met_by", "outcome", "reason", "checked_at", *HELD)


def current(goal: Json, progress: Json | None) -> Json:
    """A goal's progress as it counts for the goal as it is now: what an older
    check found no longer does, and an answer is compared again with what is
    accepted now. What the instructor marked met for it stays."""
    p = dict(progress or {})
    key = goal.get("key") or goal_key(goal)
    if p.get("key") == key:
        return p
    before = {k: p.pop(k) for k in STALE if k in p}
    # A submitted try's goals hold no accepted answers: nothing left to compare.
    if goal.get("kind") not in COMPARED or not p.get("answer") or "answers" not in goal:
        return p
    if goal["kind"] == "choice" and picked(goal, p["answer"]) is None:
        return p  # picked among other choices than these
    p["key"] = key
    if before.get("met_by") == "instructor":
        p.update(met_at=before["met_at"], met_by="instructor")
    elif right(goal, p["answer"]):
        p.update(met_at=before.get("met_at") or p.get("answered_at"), met_by="answer")
    else:
        p["outcome"] = "unmet"
    return p


def lost(goal: Json, progress: Json | None) -> bool:
    """Met earlier, but not true any more when it was checked again. What the
    instructor marked met stays met."""
    p = current(goal, progress)
    return bool(
        goal.get("hold")
        and p.get("met_at")
        and p.get("held") == "no"
        and p.get("met_by") != "instructor"
    )


def met(goal: Json, progress: Json | None) -> bool:
    return bool(current(goal, progress).get("met_at")) and not lost(goal, progress)


def to_read(goal: Json, progress: Json | None, *, handed_in: bool) -> bool:
    """A written answer the instructor hasn't looked at since it was written. One is
    saved as it is typed, so it only waits for them once the try was handed in."""
    p = current(goal, progress)
    return (
        handed_in
        and goal["kind"] == "written"
        and bool(p.get("answer"))
        and not p.get("met_at")
        and (p.get("reviewed_at") or "") < (p.get("answered_at") or "")
    )


def reviewed(progress: Json) -> bool:
    """Whether the instructor looked at the goal since it was last answered."""
    return bool(progress.get("reviewed_at")) and (
        progress["reviewed_at"] >= (progress.get("answered_at") or "")
    )


def unseen(progress: Json) -> bool:
    """Whether the instructor looked at the goal since the student last read what
    they said (``seen_at``: the review they read)."""
    return (progress.get("reviewed_at") or "") > (progress.get("seen_at") or "")


def at_submit(goals: list[Json], progress: Json, *, hidden: bool = False) -> list[Json]:
    """The goals Submit looks at in the lab first: those not met, and the met ones
    that have to hold; all of them when results are ``hidden`` until then."""
    out = []
    for g in goals:
        if g.get("kind") != "check":
            continue
        p = progress.get(g["id"])
        again = (hidden or g.get("hold")) and current(g, p).get("met_by") != "instructor"
        if again or not met(g, p):
            out.append(g)
    return out


def settled(goal: Json, progress: Json | None, *, hidden: bool = False) -> bool:
    """Whether Submit's look leaves nothing to tell the student about the goal.
    With ``hidden`` results, only that it couldn't be looked at."""
    if hidden:
        return current(goal, progress).get("outcome") != "error"
    return met(goal, progress) and current(goal, progress).get("held") != "error"


def snapshot(goals: list[Json]) -> list[Json]:
    """What a submitted try keeps of its goals, so a later edit doesn't change
    what it was about. Nothing secret: titles, kinds and what there was to pick."""
    return [
        {
            "id": g["id"],
            "title": g["title"],
            "kind": g["kind"],
            "key": goal_key(g),
            "hold": bool(g.get("hold")),
            **(
                {"choices": g["choices"], "pick_many": picks_many(g)}
                if g["kind"] == "choice"
                else {}
            ),
        }
        for g in goals
    ]


def parse(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


Pauses = list[tuple[datetime, datetime]]


def read_pauses(stored: list | None) -> Pauses:
    """A try's ``pauses`` ([[from, to], ...] in iso)."""
    return [(datetime.fromisoformat(a), datetime.fromisoformat(b)) for a, b in stored or []]


def paused_s(start: datetime, end: datetime, pauses: Pauses = ()) -> float:
    """How long the class stood still between two moments."""
    return sum(max(0.0, (min(end, b) - max(start, a)).total_seconds()) for a, b in pauses)


def worked_s(start: datetime, end: datetime, pauses: Pauses = ()) -> float:
    """Seconds between two moments that count: pauses of the class don't."""
    return max(0.0, (end - start).total_seconds() - paused_s(start, end, pauses))


def goal_times(
    started: datetime | None, goals: list[tuple[str, datetime | None]], pauses: Pauses = ()
) -> dict:
    """Seconds each goal took: from the goal met before it (the first: from the
    start). ``goals``: (id, when it was met or handed in)."""
    out: dict[str, int] = {}
    last = started
    if last is None:
        return out
    for gid, at in sorted(((g, a) for g, a in goals if a is not None), key=lambda x: x[1]):
        out[gid] = round(worked_s(last, at, pauses))
        last = max(last, at)
    return out


def over_by(
    started: datetime | None, ended: datetime, limit_min: int | None, pauses: Pauses = ()
) -> int:
    """Seconds past the time limit (0: within it, or there is none)."""
    if started is None or not limit_min:
        return 0
    return max(0, round(worked_s(started, ended, pauses) - limit_min * 60))
