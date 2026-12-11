"""Estimates how long a run will take, from the step times LibreLane saved in earlier runs."""

from dataclasses import dataclass
from pathlib import Path

from .stages import slug

# The last step of LibreLane's Classic and Chip flows. A run that got here did the whole flow.
LAST_STEP = "Misc.ReportManufacturability"
STARTUP = 3.0  # seconds before the first step and after the last, which LibreLane doesn't record


@dataclass
class Estimate:
    seconds: float
    based_on: str  # tag of the earlier run


def estimate(runs_dir: Path, from_step: str | None, to_step: str | None) -> Estimate | None:
    """Add up the steps this run will do, as timed in the latest run that did all of them."""
    first = slug(from_step) if from_step else None
    last = slug(to_step or LAST_STEP)

    best, best_time = None, 0.0
    for run_dir in runs_dir.glob("*/"):
        times = _step_times(run_dir)
        if last not in times or (first and first not in times):
            continue
        order = list(times)
        start = order.index(first) if first else 0
        steps = order[start : order.index(last) + 1]
        finished = times[last][1]
        if steps and finished > best_time:
            seconds = STARTUP + sum(times[step][0] for step in steps)
            best = Estimate(seconds, run_dir.name)
            best_time = finished
    return best


def duration(seconds: float) -> str:
    minutes, secs = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02}m{secs:02}s" if hours else f"{minutes}m{secs:02}s"


def _step_times(run_dir: Path) -> dict[str, tuple[float, float]]:
    """(seconds, when it finished) for each finished step, in flow order.

    If a step was done again by continuing the run, the last time counts.
    """
    times = {}
    files = run_dir.glob("[0-9]*-*/runtime.txt")
    for file in sorted(files, key=lambda f: int(f.parent.name.split("-")[0])):
        try:
            hours, minutes, seconds = file.read_text().strip().split(":")
            duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
        except ValueError:
            continue  # cut off while being written
        times[file.parent.name.split("-", 1)[1]] = (duration, file.stat().st_mtime)
    return times
