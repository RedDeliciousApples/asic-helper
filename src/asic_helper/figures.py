"""Numbers of a stage that LibreLane's metrics don't have, or have wrong."""

import re
from pathlib import Path

from .history import Attempt
from .layout import read_layout

_HOLD_BUFFER = re.compile(r"(^|/)hold\d+$")
# The last line of the table that OpenROAD prints while it fixes hold:
# final |       2 |      31 |            0 |   +22.2% |   0.300 |   0.000 | _27375_/D
_HOLD_RESULT = re.compile(r"^\s*final \|(?:[^|]*\|){4}\s*(-?[\d.]+) \|\s*-?[\d.]+ \| \S+$")


def figure(attempt: Attempt, metric: str) -> float | str | None:
    """None if it isn't there."""
    if metric == "asic_helper:corner":
        corners = attempt.config.get("PNR_CORNERS") or attempt.config.get("DEFAULT_CORNER")
        return ", ".join(corners) if isinstance(corners, list) else corners
    if metric == "asic_helper:hold_buffers":
        # OpenROAD's own count starts again at some point when there are thousands.
        layout = attempt.file("*.def")
        return layout and sum(bool(_HOLD_BUFFER.search(c[0])) for c in read_layout(layout).cells)
    if metric == "asic_helper:hold_slack":
        log = attempt.file("openroad-resizertimingpostcts.log")
        return log and hold_slack(log)
    value = attempt.metrics.get(metric)
    # OpenROAD gives 1e30 or so if there are no paths.
    return None if isinstance(value, (int, float)) and abs(value) > 1e20 else value


def hold_slack(log: Path) -> float | None:
    """The worst hold slack in all corners after the repair. The metric has only one corner, and
    it's usually the slow one, while hold is worst in the fast one."""
    slack, in_hold = None, False
    for line in log.read_text(errors="replace").splitlines():
        if line.startswith("+ repair_timing"):
            in_hold = " -hold " in line
        elif in_hold and (match := _HOLD_RESULT.match(line)):
            slack = float(match[1])
    return slack
