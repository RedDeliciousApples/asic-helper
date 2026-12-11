"""Reads the metrics LibreLane leaves in a run directory."""

import json
import re
from pathlib import Path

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


def load_metrics(run_dir: Path) -> dict:
    """Metrics as of the last step that finished, so this works for partial runs too."""
    states = list(run_dir.glob("[0-9]*-*/state_out.json"))
    if not states:
        return {}
    latest = max(states, key=lambda p: int(p.parent.name.split("-")[0]))
    return json.loads(latest.read_text()).get("metrics", {})


def failing_corners(metrics: dict, metric: str) -> list[str]:
    """The timing corners a violation count is nonzero in. Empty if it isn't a timing check."""
    prefix = f"{metric}__corner:"
    return [k.removeprefix(prefix) for k, v in metrics.items() if k.startswith(prefix) and v]


def find_gds(run_dir: Path) -> Path | None:
    return next(iter(sorted((run_dir / "final" / "gds").glob("*.gds"))), None)


def tool_errors(run_dir: Path) -> dict[Path, list[str]]:
    """The error lines in each tool's log. LibreLane often only reports how many there were."""
    errors = {}
    for log in sorted(run_dir.glob("[0-9]*-*/*.log")):
        lines = log.read_text(errors="replace").splitlines()
        if found := [line for line in lines if _TOOL_ERROR.match(line)]:
            errors[log] = found
    return errors
