"""A run that's done stage by stage, where stages can be done again with other settings."""

import json
from dataclasses import replace
from pathlib import Path

from .estimate import Estimate, duration, estimate
from .figures import figure
from .history import Attempt, StepDir, attempts, current_steps
from .layout import draw, read_cell_sizes, read_layout
from .plan import PlanError, Request, clean_value, format_value
from .results import load_config
from .runner import Flow
from .stages import POSITIONS, STAGES, Stage, slug
from .text import heading
from .timing import explain_before_repair, worst_path
from .violations import Spot, find_violations

MAX_ATTEMPTS = 4  # to compare
MAX_RUNS = 3  # to show what changed until the end
SETTINGS_FILE = "asic-helper.json"


class Session:
    def __init__(self, request: Request, tag: str, fresh: bool = False):
        """Fresh: if there's already a run with this tag, it's about to be overwritten."""
        self.request = replace(request, tag=tag)
        self.config = request.config_file
        self.run_dir = self.config.resolve().parent / "runs" / tag
        items = [item.split("=", 1) for item in request.overrides if "=" in item]
        self.overrides = {name: clean_value(value) for name, value in items}
        # What was changed when this run was last open. The command line comes first.
        if not fresh:
            try:
                saved = json.loads((self.run_dir / SETTINGS_FILE).read_text())["overrides"]
                self.overrides = {**saved, **self.overrides}
            except (OSError, ValueError, KeyError):
                pass
        self._previous_overrides = dict(self.overrides)

    def steps(self) -> list[StepDir]:
        return current_steps(self.run_dir)

    def done(self, stage: Stage) -> Attempt | None:
        """The attempt that counts, if the stage is complete."""
        for attempt in attempts(self.run_dir, stage):
            if attempt.current and attempt.complete:
                return attempt
        return None

    def next_stage(self) -> int | None:
        """The first one that isn't complete, or None if they all are."""
        return next((i for i, stage in enumerate(STAGES) if not self.done(stage)), None)

    def start(
        self, first: int, last: int, changes: dict[str, str] | None = None
    ) -> tuple[Flow, Estimate | None]:
        """Run stages first to last. An empty change goes back to what's in the config file."""
        ready = 0 if self.request.overwrite else self.next_stage()
        if ready is not None and first > ready:
            raise PlanError(f"{STAGES[ready].name} has to be done before {STAGES[first].name}")
        self._previous_overrides = dict(self.overrides)
        for name, value in (changes or {}).items():
            if value:
                self.overrides[name] = clean_value(value)
            else:
                self.overrides.pop(name, None)

        overrides = [f"{name}={value}" for name, value in self.overrides.items()]
        from_step, to_step = STAGES[first].first, STAGES[last].last
        if self.request.overwrite or not self.run_dir.exists():
            request = replace(self.request, overrides=overrides, from_step=None, to_step=to_step)
            self.request = replace(self.request, overwrite=False)  # not again for the next stage
            return request.plan()

        args = ["--from", from_step, "--to", to_step]
        # LibreLane would continue from the newest state, which is wrong when going back.
        if state := self._state_before(STAGES[first]):
            args += ["--with-initial-state", str(state)]
        for override in overrides:
            args += ["-c", override]
        flow = Flow(self.config, self.run_dir.name, args)
        return flow, estimate(self.run_dir.parent, from_step, to_step)

    def _state_before(self, stage: Stage) -> Path | None:
        steps = self.steps()
        start = POSITIONS[slug(stage.first)]
        before = [s.state for s in steps if s.state and POSITIONS.get(s.slug, start) < start]
        if before:
            return before[-1]
        return next((s.path / "state_in.json" for s in steps), None)

    def ended(self, any_steps: bool) -> bool:
        """Call this after a flow. Returns whether the changed settings were dropped."""
        if not any_steps:
            dropped = self.overrides != self._previous_overrides
            self.overrides = self._previous_overrides
            return dropped
        text = json.dumps({"overrides": self.overrides}, indent=2)
        (self.run_dir / SETTINGS_FILE).write_text(text + "\n")
        return False

    def status(self, index: int) -> str:
        stage = STAGES[index]
        history = attempts(self.run_dir, stage)
        if self.done(stage):
            return "done"
        if history and history[-1].current:
            return "not finished"
        if index == self.next_stage():
            return "next"
        return "outdated" if history else "-"

    def values(self, stage: Stage) -> dict[str, str]:
        """The settings of the stage, as they'd be used now."""
        config = load_config(self.run_dir)
        return {
            s.name: self.overrides.get(s.name, format_value(config.get(s.name)))
            for s in stage.settings
        }

    def describe(self, index: int) -> str:
        stage = STAGES[index]
        parts = [stage.about]
        history = [a for a in attempts(self.run_dir, stage) if a.complete]
        if history:
            parts.append(self._compare(stage, history[-MAX_ATTEMPTS:]))
            parts.append(f"{heading('What to look at')}\n{stage.look_at}")
            if stage.name == "Clock tree" and (comparison := self._earlier_changes()):
                parts.append(f"{heading('How much it changed in finished runs')}\n{comparison}")
            if stage.name in ("Synthesis", "Placement"):
                timed = [p for step in history[-1].steps if (p := worst_path(step.path))]
                if timed:
                    repaired = load_config(self.run_dir).get("RUN_POST_GPL_DESIGN_REPAIR", True)
                    parts.append(f"{heading('Worst setup path')}\n{explain_before_repair(timed[-1], repaired)}")
            if picture := self._draw(stage, history[-1]):
                parts.append(picture)
        if stage.settings:
            values = self.values(stage)
            lines = []
            for setting in stage.settings:
                changed = " (changed)" if setting.name in self.overrides else ""
                value = values[setting.name] or "not set"
                lines.append(f"{setting.name} = {value}{changed}\n    {setting.hint}")
            parts.append(f"{heading('Settings')}\n" + "\n".join(lines))
        return "\n\n".join(parts)

    def _compare(self, stage: Stage, history: list[Attempt]) -> str:
        """The numbers of each attempt next to each other, and what was different."""
        rows = [(label, [_format(a, metric, fmt) for a in history])
                for label, metric, fmt in stage.figures]  # fmt: skip
        rows.append(("Time", [duration(a.seconds) for a in history]))
        if len(history) > 1:
            for setting in stage.settings:
                values = [format_value(a.config.get(setting.name)) or "not set" for a in history]
                if len(set(values)) > 1:
                    rows.append((setting.name, values))
        heads = [f"try {i}" for i in range(1, len(history))] + ["latest"]
        if len(history) > 1:
            rows.insert(0, ("", heads))
        first = max(len(label) for label, _ in rows) + 2
        widths = [max(len(values[i]) for _, values in rows) + 2 for i in range(len(history))]
        return f"{heading('Result')}\n" + "\n".join(
            (label.ljust(first) + "".join(v.ljust(w) for v, w in zip(values, widths))).rstrip()
            for label, values in rows
        )

    def _earlier_changes(self) -> str:
        """What happened to the slacks between the clock tree and the end, in the latest runs.

        This isn't a prediction. The paths that are worst now may not be the worst at the end, because
        some lose much more than others when the real wires are there.
        """
        clock, finish = next(s for s in STAGES if s.name == "Clock tree"), STAGES[-1]
        ended = []
        for run_dir in self.run_dir.parent.glob("*/"):
            pair = [a for s in (clock, finish) for a in attempts(run_dir, s) if a.current and a.complete]
            if len(pair) == 2:
                ended.append((pair[1].steps[-1].path.stat().st_mtime, run_dir.name, *pair))
        lines = []
        for _, name, before, after in sorted(ended, key=lambda e: e[0], reverse=True)[:MAX_RUNS]:
            for label, metric, end_metric in [
                ("setup", "timing__setup__ws", "timing__setup__ws"),
                ("hold", "asic_helper:hold_slack", "timing__hold__ws"),
            ]:
                start, end = figure(before, metric), figure(after, end_metric)
                if start is not None and end is not None:
                    lines.append(f"{name}, {label}: {start:.2f} ns here, {end:.2f} ns at the end")
        if not lines:
            return ""
        return "\n".join(
            [*lines, "It can be different this time. Other paths can become the worst with the real wires."]
        )

    def _draw(self, stage: Stage, attempt: Attempt) -> str:
        file = attempt.file("*.def")
        if not file:
            return ""
        layout = read_layout(file)
        if stage.name == "Floorplan":
            return draw(layout)
        if stage.name == "Power grid":
            return draw(layout, straps=True)
        sizes = read_cell_sizes(tuple(attempt.config.get("CELL_LEFS") or []))
        marks = []
        if stage.name == "Routing" and attempt.current:
            for violation in find_violations(self.run_dir).all:
                if isinstance(violation, Spot):
                    left, bottom, right, top = violation.box
                    marks.append(((left + right) / 2, (bottom + top) / 2))
                elif violation.position:
                    marks.append(violation.position)
        return draw(layout, sizes, clock=stage.name == "Clock tree", marks=marks)


def _format(attempt: Attempt, metric: str, fmt: str) -> str:
    value = figure(attempt, metric)
    return "-" if value is None else fmt.format(value)
