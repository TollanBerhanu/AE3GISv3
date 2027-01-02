"""What is different for each student in an exercise (pure).

Its author names a value, ``{"name": "port", "kind": "number", "min": 8000, "max": 8999}``,
and writes ``{{port}}`` where it goes: in the instructions, in goals (titles, accepted
answers, checks, hints, solutions) and in the lab setup's commands. Each student then has
an exercise of their own, so an answer passed on is the wrong one.

A value follows from a secret of this server, the topology, the person and the name. So it is
the same for a student whenever they look and every time they start over, the same in every
exercise of a topology that has the name, and nobody can work it out.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from typing import Any

Json = dict[str, Any]

NAME = r"[A-Za-z][A-Za-z0-9_-]{0,31}"
PLACE = re.compile(r"\{\{(" + NAME + r")\}\}")
# Nothing that looks like something else when it is read out or typed over.
CODE_LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"


def _value(spec: Json, n: int) -> str:
    if spec["kind"] == "number":
        return str(spec["min"] + n % (spec["max"] - spec["min"] + 1))
    if spec["kind"] == "pick":
        return spec["options"][n % len(spec["options"])]
    out = ""
    for _ in range(spec["length"]):
        n, i = divmod(n, len(CODE_LETTERS))
        out += CODE_LETTERS[i]
    return out


def values_for(specs: list[Json], *, secret: str, topology_id: str, person: str) -> dict[str, str]:
    """One person's values, by name."""
    out = {}
    for spec in specs:
        seed = "\0".join([topology_id, person, spec["name"]])
        digest = hmac.new(secret.encode(), seed.encode(), hashlib.sha256).digest()
        out[spec["name"]] = _value(spec, int.from_bytes(digest))
    return out


def still_fits(spec: Json, value: str) -> bool:
    """Whether a value somebody already has goes on being one after its author changed
    what it is. Another range or other options don't matter: theirs is in their lab. But a
    number has to stay a number, and one for a port a port."""
    if spec["kind"] != "number":
        return True
    if not value.isdigit():
        return False
    is_port = spec["min"] >= 1 and spec["max"] <= 65535
    return not is_port or 1 <= int(value) <= 65535


def fill(what: Any, values: dict[str, str]) -> Any:
    """A copy with every ``{{name}}`` replaced; names that aren't values stay as written."""
    if isinstance(what, str):
        return PLACE.sub(lambda m: values.get(m[1], m[0]), what)
    if isinstance(what, list):
        return [fill(x, values) for x in what]
    if isinstance(what, dict):
        return {k: fill(v, values) for k, v in what.items()}
    return what


def fill_goal(goal: Json, values: dict[str, str]) -> Json:
    goal = fill(goal, values)
    check = goal.get("check") or {}
    if isinstance(check.get("port"), str) and check["port"].isdigit():
        check["port"] = int(check["port"])
    # A value that is one of the other choices too: still one thing to pick.
    if goal.get("choices"):
        goal["choices"] = list(dict.fromkeys(goal["choices"]))
    return goal


def names_in(what: Any) -> set[str]:
    """The ``{{name}}`` written anywhere in it."""
    if isinstance(what, str):
        return set(PLACE.findall(what))
    if isinstance(what, dict):
        what = list(what.values())
    return set().union(*map(names_in, what)) if isinstance(what, list) else set()


def problem(specs: list[Json], *, title: str, parts: list[Any], ports: list[Any]) -> str | None:
    """What is wrong with how an exercise uses its values, or None. Without any, ``{{…}}``
    is ordinary text, except as a port."""
    known = {s["name"]: s for s in specs}
    if len(known) < len(specs):
        return "two values have the same name"
    if specs and (named := names_in(title) & known.keys()):
        return f"the title is the same for everyone: leave {{{{{min(named)}}}}} out of it"
    used = names_in(parts) if specs else set()
    for port in ports:
        if not isinstance(port, str):
            continue
        name = PLACE.fullmatch(port)[1]
        spec = known.get(name)
        if spec and (spec["kind"] != "number" or spec["min"] < 1 or spec["max"] > 65535):
            return f"{{{{{name}}}}} is a port: make it a number from 1 to 65535"
        used.add(name)
    if unknown := used - known.keys():
        return f"{{{{{min(unknown)}}}}} isn't one of the exercise's values"
    return None
