"""When a recording's blocks start and stop: stages (pure).

Blocks run in order. A block either starts *after* the previous one or *with*
it; blocks joined by "with" form a **stage**. A stage begins when the previous
stage is released, and each of its blocks starts ``offset_s`` after that. A
stage is released once every block in it has started and every *finite* block
in it has ended: a block that runs until the recording ends never holds the
next stage back (so "poll the PLC until the end → wait 2 min → scan" works).

Run modes: ``done`` (until the command exits), ``for`` (at most ``seconds``),
``until_end`` (until the recording ends). The recording's activity is over
once the last stage is released, or at ``duration_s`` / the hard cap.

``Timeline`` is driven by the recording loop: ``due(now)`` names blocks to
start, the loop reports ``started``/``ended``, ``deadline`` says when a ``for``
block must be cut, ``over`` when to stop.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Start = Literal["after", "with"]
Run = Literal["done", "for", "until_end"]

FINITE_RUNS = ("done", "for")


@dataclass(frozen=True)
class BlockTiming:
    id: str
    start: Start = "after"
    offset_s: float = 0.0
    run: Run = "done"
    seconds: float | None = None

    @property
    def finite(self) -> bool:
        return self.run in FINITE_RUNS


@dataclass
class _State:
    started: float | None = None
    ended: float | None = None
    status: str | None = None


def stages(blocks: list[BlockTiming]) -> list[list[BlockTiming]]:
    """Blocks grouped into stages (a "with" block joins the previous stage)."""
    out: list[list[BlockTiming]] = []
    for b in blocks:
        if out and b.start == "with":
            out[-1].append(b)
        else:
            out.append([b])
    return out


class TimelineError(ValueError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


def validate(blocks: list[BlockTiming], duration_s: float | None) -> None:
    """Timing a recording can play: runs fit their kinds (checked by the
    caller) and the activity ends somewhere."""
    for b in blocks:
        if b.offset_s < 0:
            raise TimelineError(f"Block {b.id!r} starts before its stage", "bad_timing")
        if b.run == "for" and not (b.seconds and b.seconds > 0):
            raise TimelineError(f"Block {b.id!r} runs 'for' no time", "bad_timing")
    if duration_s is None and not any(b.finite for b in blocks):
        raise TimelineError(
            "Every block runs until the recording ends, so it never would: "
            "give the recording a duration or add a finite block",
            "no_end",
        )


@dataclass
class Timeline:
    blocks: list[BlockTiming]
    t0: float
    duration_s: float | None = None
    max_s: float | None = None
    _stages: list[list[BlockTiming]] = field(init=False)
    _state: dict[str, _State] = field(init=False)
    _stage_start: list[float | None] = field(init=False)

    def __post_init__(self) -> None:
        self._stages = stages(self.blocks)
        self._state = {b.id: _State() for b in self.blocks}
        self._stage_start = [None] * len(self._stages)
        if self._stages:
            self._stage_start[0] = self.t0

    # ── reports from the loop ──
    def started(self, block_id: str, at: float) -> None:
        self._state[block_id].started = at

    def ended(self, block_id: str, at: float, status: str = "ok") -> None:
        st = self._state[block_id]
        if st.started is None:
            st.started = at
        st.ended = at
        st.status = status

    # ── queries ──
    def is_started(self, block_id: str) -> bool:
        return self._state[block_id].started is not None

    def is_ended(self, block_id: str) -> bool:
        return self._state[block_id].ended is not None

    def _released(self, i: int) -> float | None:
        """When stage ``i`` was released (None while it is not)."""
        times: list[float] = []
        for b in self._stages[i]:
            st = self._state[b.id]
            if st.started is None:
                return None
            if b.finite:
                if st.ended is None:
                    return None
                times.append(st.ended)
            else:
                times.append(st.started)
        return max(times) if times else self._stage_start[i]

    def _advance(self) -> None:
        for i in range(1, len(self._stages)):
            if self._stage_start[i] is None:
                released = self._released(i - 1)
                if released is None:
                    return
                self._stage_start[i] = released

    def start_at(self, block_id: str) -> float | None:
        """When the block is (or was) due, once its stage has begun."""
        self._advance()
        for i, stage in enumerate(self._stages):
            for b in stage:
                if b.id == block_id:
                    begun = self._stage_start[i]
                    return None if begun is None else begun + b.offset_s
        raise KeyError(block_id)

    def due(self, now: float) -> list[str]:
        """Blocks to start now (their stage has begun and their offset passed)."""
        if self.over(now):
            return []
        self._advance()
        out = []
        for i, stage in enumerate(self._stages):
            begun = self._stage_start[i]
            if begun is None:
                break
            for b in stage:
                if self._state[b.id].started is None and now >= begun + b.offset_s:
                    out.append(b.id)
        return out

    def deadline(self, block_id: str) -> float | None:
        """When a running ``for`` block must be cut."""
        b = next(x for x in self.blocks if x.id == block_id)
        st = self._state[block_id]
        if b.run != "for" or st.started is None or b.seconds is None:
            return None
        return st.started + b.seconds

    def activity_over(self) -> bool:
        """Every stage released (every finite block done)."""
        self._advance()
        return bool(self._stages) and self._released(len(self._stages) - 1) is not None

    def why_over(self, now: float) -> str | None:
        if self.max_s is not None and now >= self.t0 + self.max_s:
            return "limit:time"
        if self.duration_s is not None:
            # With a duration the recording lasts exactly that long.
            return "duration" if now >= self.t0 + self.duration_s else None
        return "completed" if self.activity_over() else None

    def over(self, now: float) -> bool:
        return self.why_over(now) is not None

    def next_wakeup(self, now: float) -> float | None:
        """The next moment something is due (a block's start or a cut)."""
        self._advance()
        times: list[float] = []
        for i, stage in enumerate(self._stages):
            begun = self._stage_start[i]
            if begun is None:
                break
            for b in stage:
                if self._state[b.id].started is None:
                    times.append(begun + b.offset_s)
                elif self._state[b.id].ended is None and (d := self.deadline(b.id)) is not None:
                    times.append(d)
        if self.duration_s is not None:
            times.append(self.t0 + self.duration_s)
        if self.max_s is not None:
            times.append(self.t0 + self.max_s)
        future = [t for t in times if t > now]
        return min(future) if future else None

    def running(self) -> list[str]:
        return [
            b.id
            for b in self.blocks
            if self._state[b.id].started is not None and self._state[b.id].ended is None
        ]

    def never_started(self) -> list[str]:
        return [b.id for b in self.blocks if self._state[b.id].started is None]
