"""Reads the metrics LibreLane leaves in a run directory."""

import json
import re
from pathlib import Path

from .history import current_steps
from .text import heading

# (label, metric). Each metric counts violations, so anything but 0 is a problem.
CHECKS = [
    ("Setup violations", "timing__setup_vio__count"),
    ("Hold violations", "timing__hold_vio__count"),
    ("Max slew violations", "design__max_slew_violation__count"),
    ("Max cap violations", "design__max_cap_violation__count"),
    ("Antenna violations", "route__antenna_violation__count"),
    ("Routing DRC errors", "route__drc_errors"),
    ("Magic DRC errors", "magic__drc_error__count"),
    ("KLayout DRC errors", "klayout__drc_error__count"),
    ("LVS errors", "design__lvs_error__count"),
]

# How Verilator, Yosys, and OpenROAD start their error messages.
_TOOL_ERROR = re.compile(r"^(%Error|ERROR:|\[ERROR|.*: ERROR:)")

FIGURES = [
    ("Worst setup slack", "timing__setup__ws", "{:.3f} ns"),
    ("Worst hold slack", "timing__hold__ws", "{:.3f} ns"),
    ("Die area", "design__die__area", "{:.0f} um^2"),
    ("Std cell area", "design__instance__area__stdcell", "{:.0f} um^2"),
    ("Total power", "power__total", "{:.3g} W"),
]


def load_metrics(run_dir: Path) -> dict:
    """Metrics as of the last step that finished, so this works for partial runs too."""
    states = list(run_dir.glob("[0-9]*-*/state_out.json"))
    if not states:
        return {}
    latest = max(states, key=lambda p: int(p.parent.name.split("-")[0]))
    return json.loads(latest.read_text()).get("metrics", {})


def load_config(run_dir: Path) -> dict:
    """The run's configuration, with defaults filled in. Empty if there isn't one."""
    try:
        return json.loads((run_dir / "resolved.json").read_text())
    except (OSError, ValueError):
        return {}


def failing_corners(metrics: dict, metric: str) -> list[str]:
    """The timing corners a violation count is nonzero in. Empty if it isn't a timing check."""
    prefix = f"{metric}__corner:"
    return [k.removeprefix(prefix) for k, v in metrics.items() if k.startswith(prefix) and v]


def find_gds(run_dir: Path) -> Path | None:
    # If an earlier stage is done again, the old one stays there.
    if not any(step.slug.endswith("-streamout") for step in current_steps(run_dir)):
        return None
    return next(iter(sorted((run_dir / "final" / "gds").glob("*.gds"))), None)


def tool_errors(run_dir: Path) -> dict[Path, list[str]]:
    """The error lines in each tool's log. LibreLane often only reports how many there were."""
    errors = {}
    for log in [log for step in current_steps(run_dir) for log in sorted(step.path.glob("*.log"))]:
        lines = log.read_text(errors="replace").splitlines()
        if found := [line for line in lines if _TOOL_ERROR.match(line)]:
            errors[log] = found
    return errors


def verdict(metrics: dict) -> str:
    """The answer in one line."""
    failing = [label for label, metric in CHECKS if metrics.get(metric)]
    if any(metric not in metrics for _, metric in CHECKS):
        return "Not finished. These numbers can still change."
    if failing:
        return f"Needs work: {', '.join(label[0].lower() + label[1:] if label[1].islower() else label for label in failing)}."
    slacks = [(name, metrics.get(f"timing__{name}__ws")) for name in ("setup", "hold")]
    room = " and ".join(f"{slack:.2f} ns of {name} slack" for name, slack in slacks if slack is not None)
    return "All checks pass" + (f", with {room} to spare." if room else ".")


def summary(run_dir: Path) -> str:
    metrics = load_metrics(run_dir)
    lines = [heading(verdict(metrics)), ""]
    for label, metric in CHECKS:
        value = metrics.get(metric)
        if value is None:
            status = "not checked"
        elif value == 0:
            status = "ok"
        else:
            corners = ", ".join(failing_corners(metrics, metric))
            status = f"{value}  <-- {corners}".rstrip()
        lines.append(f"  {label:22}{status}")
    lines.append("")
    for label, metric, fmt in FIGURES:
        if (value := metrics.get(metric)) is not None:
            lines.append(f"  {label:22}{fmt.format(value)}")
    if gds := find_gds(run_dir):
        lines.append(f"  {'GDS':22}{gds}")
    return "\n".join(lines)


def error_summary(run_dir: Path, limit: int = 10) -> str:
    """The first errors in each log, or an empty string if there are none."""
    blocks = []
    for log, found in tool_errors(run_dir).items():
        lines = [str(log), *(f"  {line}" for line in found[:limit])]
        if len(found) > limit:
            lines.append(f"  ... and {len(found) - limit} more")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)
