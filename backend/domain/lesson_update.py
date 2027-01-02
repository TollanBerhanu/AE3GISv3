"""What a lesson changed since a student's copy of it was taken: words, or the lab.

A copy keeps a fingerprint of the lesson it came from, one digest per part: the lab
(devices, links and their settings) and each piece of text (the name, the description,
the tutorials, the scenarios, and whatever else the editor adds that no lab is built
from). Comparing it with the lesson's now says what there is to take: new words can be
put into the copy while its lab runs; a changed lab means starting again from the
lesson.

What only draws the lab is neither: where things stand, how they were laid out. Nor is
what differs because the editor tidied a file up as it saved it (ids for links, empty
lists, 20 for 20.0), or an untouched lab would read as a new one.

Changing what goes into a digest makes every copy read as behind.
"""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

from domain.topology import containers, sites, subnets

Json = dict[str, Any]

# The parts of a topology's data that describe the lab itself.
DESIGN_KEYS = ("sites", "siteConnections", "layout")
# What a copy has of its own, whatever the lesson does: the design, how it is looked
# at, and the traffic flows its student set up.
OWN_KEYS = (*DESIGN_KEYS, "view", "traffic")
# Text a student can change in their copy: theirs stays once they did.
STUDENTS_TEXT = ("name", "description")
# Comes along, but is no news: students don't see it.
UNSEEN_KEYS = ("datasets",)
DRAWING = ("position", "layout", "purdueLevel")


def _plain(value: Any) -> Any:
    """A value as it counts: nothing empty in it, and whole numbers whole."""
    if isinstance(value, dict):
        kept = {k: _plain(v) for k, v in value.items()}
        return {k: v for k, v in kept.items() if v not in (None, "", [], {})}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return int(value) if isinstance(value, float) and value.is_integer() else value


def _digest(value: Any) -> str:
    text = json.dumps(_plain(value), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _without(item: Json, *keys: str) -> Json:
    return {k: v for k, v in item.items() if k not in keys}


def _links(value: Any) -> list[Json]:
    links = value if isinstance(value, list) else []
    return [_without(link, "id") for link in links if isinstance(link, dict)]


def lab_digest(data: Json | None) -> str:
    """The devices, links and settings a lab is built from."""
    data = data or {}
    return _digest(
        {
            "sites": [
                {
                    **_without(site, *DRAWING),
                    "subnetConnections": _links(site.get("subnetConnections")),
                    "subnets": [
                        {
                            **_without(subnet, *DRAWING),
                            "connections": _links(subnet.get("connections")),
                            "containers": [_without(c, *DRAWING) for c in containers(subnet)],
                        }
                        for subnet in subnets(site)
                    ],
                }
                for site in sites(data)
            ],
            "siteConnections": _links(data.get("siteConnections")),
        }
    )


def fingerprint(name: str, data: Json | None) -> Json:
    """``{"lab": digest, "text": {part: digest}}`` of a topology."""
    text = _plain({**_without(data or {}, *OWN_KEYS, *UNSEEN_KEYS), "name": name})
    return {"lab": lab_digest(data), "text": {k: _digest(v) for k, v in text.items()}}


def changes(before: Json | None, now: Json) -> Json | None:
    """What a copy taken at ``before`` can take from a lesson that is ``now``: None,
    or ``{"kind": "text" | "lab", "parts": [the text that changed], "id"}``. The id
    stays the same until the lesson changes again. ``before`` without a lab (a copy
    from before fingerprints) counts as a changed lab."""
    was, text = before or {}, now["text"]
    old = was.get("text") or {}
    parts = sorted(k for k in text.keys() | old.keys() if text.get(k) != old.get(k))
    kind = "lab" if was.get("lab") != now["lab"] else "text" if parts else None
    return {"kind": kind, "parts": parts, "id": _digest([kind, now])} if kind else None


def with_text(
    name: str, data: Json | None, before: Json | None, lesson_name: str, lesson: Json | None
) -> tuple[str, Json]:
    """A copy's name and data with the lesson's words in them. Its own parts stay, and so
    do the name and the description if they aren't the lesson's old ones any more."""
    data, lesson = data or {}, lesson or {}
    mine = fingerprint(name, data)["text"]
    old = (before or {}).get("text") or {}
    kept = [k for k in STUDENTS_TEXT if mine.get(k) != old.get(k)]
    out = copy.deepcopy(_without(lesson, *OWN_KEYS, *kept))
    out.update({k: data[k] for k in (*OWN_KEYS, *kept) if k in data})
    return (name if "name" in kept else lesson_name), out
