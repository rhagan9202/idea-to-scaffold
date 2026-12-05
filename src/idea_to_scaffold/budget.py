"""The time one gate run may take: `gate.time_limit` (R18).

`gate.timeout` is how long one check may run. `gate.time_limit` is how long the whole run may: the containers, the
setups, every check, red on parent and the test-strength check, for one item. Each step gets what is left of it
(never more than its own limit), and once none is left the run stops with a failed check named `time_limit` that says
what didn't run and where the time went. With or without a limit, the run reports the seconds each step took.

    gate:
      time_limit: 900    # seconds; no limit when it isn't set

Pure but for the clock, which a test replaces.
"""
from __future__ import annotations

import math
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field

CHECK = "time_limit"  # the name of the check that fails when the run is out of time
EXIT_CODE = 124       # what a timed-out check reports (`checks.TIMED_OUT`)
LEAST = 1.0           # seconds a step is given when less than that is left: it starts, and is stopped


def parse(value: object) -> float | None:
    """`gate.time_limit` as written: a number of seconds above 0, else no limit."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        seconds = float(value)
    except OverflowError:  # an integer no float holds
        return None
    return seconds if math.isfinite(seconds) and seconds > 0 else None


def problem(value: object) -> str | None:
    """What is wrong with a `gate.time_limit`, or None."""
    if value is None or parse(value) is not None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return f"gate.time_limit must be a number of seconds, not {type(value).__name__}"
    try:
        shown = f"{float(value):g}"
    except OverflowError:
        shown = "a number that large"
    return f"gate.time_limit must be a number of seconds above 0, not {shown}"


@dataclass
class Budget:
    """The time a run has, and where it went. `limit` None is no limit."""
    limit: float | None = None
    clock: Callable[[], float] = time.monotonic
    steps: list[tuple[str, float]] = field(default_factory=list)
    started: float = field(init=False)

    def __post_init__(self) -> None:
        self.started = self.clock()

    def spent(self) -> float:
        return self.clock() - self.started

    def left(self) -> float | None:
        """Seconds left, never below 0; None when there is no limit."""
        return None if self.limit is None else max(0.0, self.limit - self.spent())

    def over(self) -> bool:
        return self.limit is not None and self.spent() >= self.limit

    def allow(self, own: float) -> float:
        """The seconds a step may take: its `own` limit, or what is left of the run's when that is less (at least
        `LEAST`, so a step that starts with no time left is started and stopped, and says so)."""
        left = self.left()
        return own if left is None else min(own, max(LEAST, left))

    @contextmanager
    def step(self, name: str) -> Iterator[None]:
        """Time a step, whatever it ends with."""
        began = self.clock()
        try:
            yield
        finally:
            self.steps.append((name, self.clock() - began))

    def report(self) -> dict[str, object]:
        """For the result: the limit, the seconds the run took so far, and each step's."""
        return {"limit": self.limit, "seconds": round(self.spent(), 1),
                "steps": [{"step": name, "seconds": round(seconds, 1)} for name, seconds in self.steps]}

    def breakdown(self) -> str:
        """Where the time went, longest first: `acceptance 412 s, services 95 s, setup 61 s`."""
        ranked = sorted(self.steps, key=lambda step: -step[1])
        return ", ".join(f"{name} {seconds:.0f} s" for name, seconds in ranked) or "no step ran"

    def exhausted(self, waiting: Sequence[str], stopped: str = "") -> dict[str, object]:
        """The check that fails a run that is out of time before `waiting` (the steps that didn't run), or while
        `stopped` ran (a step with no check of its own to say so)."""
        limit = self.limit if self.limit is not None else 0.0
        missed = " and ".join(part for part in (f"{stopped} was stopped" if stopped else "",
                                                f"{', '.join(waiting)} didn't run" if waiting else "") if part)
        missed = missed or "nothing was left to run"
        return {"name": CHECK, "command": "", "exit_code": EXIT_CODE, "passed": False, "timed_out": True,
                "output": f"[its] the gate's run reached its limit of {limit:g} s (gate.time_limit in package.yaml): "
                          f"{missed}. Where the time went: {self.breakdown()}"}

    def stopped(self, result: dict[str, object]) -> dict[str, object]:
        """`result`, when the check timed out because the run did (not on its own limit): it says so."""
        if not result.get("timed_out") or not self.over():
            return result
        limit = self.limit if self.limit is not None else 0.0
        lines = str(result.get("output") or "").split("\n")
        kept = lines[:-1] if lines[-1].startswith("[its] ") else lines
        note = (f"[its] {result.get('name')} was stopped: the gate's run reached its limit of {limit:g} s "
                f"(gate.time_limit in package.yaml). Where the time went: {self.breakdown()}")
        return {**result, "time_limit": True, "output": "\n".join([*(kept if any(kept) else []), note])}
