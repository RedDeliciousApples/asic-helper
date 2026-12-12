"""Reads the worst path from the reports of OpenSTA."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

# Synthesis limits fanout to about 10, except for nets that get a tree of buffers later.
HIGH_FANOUT = 50


@dataclass
class TimingPath:
    start: str = ""
    end: str = ""
    slack: float = 0.0
    arrival: float = 0.0  # when the data gets to the end, in ns
    cell: str = ""  # the slowest one on the path
    net: str = ""  # what it drives
    fanout: int = 0
    delay: float = 0.0


_START = re.compile(r"^Startpoint: (\S+)")
_END = re.compile(r"^Endpoint: (\S+)")
# Fanout, capacitance, slew, delay, time, pin and cell. Inputs don't have the first two.
_CELL = re.compile(
    r"^\s*(?:(\d+)\s+[\d.]+\s+)?(?:[\d.]+\s+)?(-?[\d.]+)\s+-?[\d.]+ [v^] (\S+) \((\S+)\)$"
)
_NET = re.compile(r"^\s+(\S+) \(net\)$")
_ARRIVAL = re.compile(r"^\s*([\d.]+)\s+data arrival time$")
_SLACK = re.compile(r"^\s*(-?[\d.]+)\s+slack")


def worst_path(step_dir: Path) -> TimingPath | None:
    """The worst setup path of all corners that the step looked at."""
    reports = [*step_dir.glob("max.rpt"), *step_dir.glob("*/max.rpt")]
    paths = [path for report in reports for path in read_paths(report)]
    return min(paths, key=lambda path: path.slack, default=None)


def read_paths(report: Path) -> Iterator[TimingPath]:
    path, last_is_slowest = TimingPath(), False
    with report.open(errors="replace") as lines:
        for line in lines:
            line = line.rstrip()
            if match := _START.match(line):
                path, last_is_slowest = TimingPath(start=match[1]), False
            elif match := _END.match(line):
                path.end = match[1]
            elif match := _CELL.match(line):
                # Outputs have a fanout. Inputs only have the delay of the wire.
                fanout, delay = int(match[1] or 0), float(match[2])
                last_is_slowest = bool(fanout) and delay > path.delay
                if last_is_slowest:
                    path.cell, path.delay, path.fanout, path.net = match[4], delay, fanout, ""
            elif (match := _NET.match(line)) and last_is_slowest:
                path.net, last_is_slowest = match[1], False
            elif (match := _ARRIVAL.match(line)) and not path.arrival:
                path.arrival = float(match[1])
            elif match := _SLACK.match(line):
                path.slack = float(match[1])
                yield path


def explain_before_repair(path: TimingPath, repaired: bool = True) -> str:
    """For the stages before high-fanout nets have buffers."""
    text = f"From {path.start} to {path.end}, with {path.slack:.2f} ns of slack.\n"
    if path.cell:
        net = f" ({path.net})" if path.net else ""
        text += (
            f"Of the {path.arrival:.1f} ns, {path.delay:.1f} ns is in one {path.cell}, which drives "
            f"{path.fanout} input{'s' * (path.fanout != 1)}{net}.\n"
        )
    if path.slack >= 0:
        return text + "There are no setup violations at this point."
    if path.fanout >= HIGH_FANOUT and path.delay > path.arrival / 4:
        if not repaired:
            return text + (
                "That net doesn't have buffers, and RUN_POST_GPL_DESIGN_REPAIR is false, so it won't get "
                "them at the end of Placement either. Set it to true."
            )
        return text + (
            "That net doesn't have buffers yet. The flow adds them at the end of Placement, so most of "
            "this usually goes away. Look at the slack after the Clock tree stage."
        )
    return text + (
        "It isn't because of one net with a lot of inputs. Repair and resizing can still improve it, "
        "but if it's far below zero, look at the logic on this path."
    )
