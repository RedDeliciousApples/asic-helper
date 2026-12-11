"""Which steps of a run still count.

A run directory keeps everything that was ever done in it. When a stage is done again, the new steps
get higher numbers, and the old ones and everything after them in the flow are outdated.
"""

import json
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from .stages import POSITIONS, STEP_NAMES, Stage, slug


@dataclass(frozen=True)
class StepDir:
    number: int
    slug: str
    path: Path

    @property
    def name(self) -> str:
        return STEP_NAMES.get(self.slug, self.slug)

    @cached_property
    def seconds(self) -> float | None:
        """None if the step didn't finish."""
        try:
            hours, minutes, seconds = (self.path / "runtime.txt").read_text().strip().split(":")
            return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
        except (OSError, ValueError):
            return None

    @property
    def state(self) -> Path | None:
        """The result of the step. Checks that fail don't have one."""
        path = self.path / "state_out.json"
        return path if path.is_file() else None


def all_steps(run_dir: Path) -> list[StepDir]:
    steps = []
    for path in run_dir.glob("[0-9]*-*/"):
        number, _, name = path.name.partition("-")
        if number.isdigit():
            steps.append(StepDir(int(number), name, path))
    return sorted(steps, key=lambda step: step.number)


def current_steps(run_dir: Path) -> list[StepDir]:
    current: list[StepDir] = []
    for step in all_steps(run_dir):
        position = POSITIONS.get(step.slug)
        if position is None:  # from another flow, so all we can see is whether it's done again
            for i, earlier in enumerate(current):
                if earlier.slug == step.slug:
                    del current[i:]
                    break
        else:
            current = [s for s in current if POSITIONS.get(s.slug, -1) < position]
        current.append(step)
    return current


@dataclass
class Attempt:
    """One time that a stage was done."""

    steps: list[StepDir]
    complete: bool
    current: bool

    @property
    def seconds(self) -> float:
        return sum(step.seconds or 0 for step in self.steps)

    @cached_property
    def metrics(self) -> dict:
        for step in reversed(self.steps):
            if step.state:
                return json.loads(step.state.read_text()).get("metrics", {})
        return {}

    @cached_property
    def config(self) -> dict:
        """The settings its steps used."""
        config = {}
        for step in self.steps:
            try:
                config.update(json.loads((step.path / "config.json").read_text()))
            except (OSError, ValueError):
                pass
        return config

    def file(self, pattern: str) -> Path | None:
        """The newest one."""
        for step in reversed(self.steps):
            if found := next(step.path.glob(pattern), None):
                return found
        return None


def attempts(run_dir: Path, stage: Stage) -> list[Attempt]:
    slugs = {slug(step) for step in stage.steps}
    everything = all_steps(run_dir)
    current = {step.number for step in current_steps(run_dir)}

    groups: list[list[StepDir]] = []
    previous = None
    for step in everything:
        if step.slug in slugs:
            continues = (
                previous is not None
                and previous.slug in slugs
                and POSITIONS[previous.slug] < POSITIONS[step.slug]
            )
            if continues:
                groups[-1].append(step)
            else:
                groups.append([step])
        previous = step

    last_number = everything[-1].number if everything else 0
    return [
        Attempt(
            steps,
            # A failed check has no result, but if something came after it, the flow went on.
            complete=steps[-1].slug == slug(stage.last)
            and (steps[-1].state is not None or steps[-1].number < last_number),
            current=steps[-1].number in current,
        )
        for steps in groups
    ]
