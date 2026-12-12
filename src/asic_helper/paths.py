"""Groups the slowest paths by where they start, and works out where their time goes."""

import re
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from .history import StepDir, current_steps
from .results import load_config
from .rtl import find_signal
from .text import heading
from .timing import HIGH_FANOUT

_ANALYSES = {
    "openroad-staprepnr": "after synthesis",
    "openroad-stamidpnr": "after placement",
    "openroad-stamidpnr-1": "after the clock tree",
    "openroad-stamidpnr-2": "after fixing setup and hold",
    "openroad-stamidpnr-3": "after global routing",
    "openroad-stapostpnr": "at the end, with the real wires",
}
_BEFORE_REPAIR = ("openroad-staprepnr", "openroad-stamidpnr")

_END = re.compile(r"^Endpoint: (\S+) \((.*)", re.M)
_SLACK = re.compile(r"^\s*(-?[\d.]+)\s+slack", re.M)
_ARRIVAL = re.compile(r"^\s*(-?[\d.]+)\s+data arrival time$", re.M)
_NET = re.compile(r"^\s+(\S+) \(net\)$", re.M)
_NUMBERS = r"^[ \t]*(?:(\d+)[ \t]+[\d.]+[ \t]+)?(?:[\d.]+[ \t]+)?-?[\d.]+[ \t]+(-?[\d.]+) [v^] "
_PIN = re.compile(_NUMBERS + r"(\S+) \((\S+)\)$", re.M)
# Names that the tools made up, so they say nothing about the RTL.
_MADE_UP = re.compile(r"^(_\d+_|net\d+|clknet_.*|hold\d+.*)$")
_HOLD = re.compile(r"^hold\d+$")
_ADDED_BUFFER = re.compile(
    r"^(max_length|wire|max_cap|max_slew|load_slew|fanout|rebuffer|place|split|input|output|clkload)\d+$"
)


@dataclass(frozen=True)
class Hop:
    """A cell on a path, with the wire to it."""

    instance: str
    cell: str
    net: str
    fanout: int
    delay: float
    time: float  # when its output changes

    @property
    def kind(self) -> str:
        if _HOLD.match(self.instance):
            return "hold buffers"
        if _ADDED_BUFFER.match(self.instance):
            return "buffers for long wires and many inputs"
        return "logic"


@dataclass
class TimedPath:
    start: str  # instance or port
    end: str
    from_port: bool
    to_port: bool
    slack: float
    source: str  # name of the signal, if the netlist still has it
    text: str = field(repr=False)

    @property
    def name(self) -> str:
        """Without the bit, so a bus is one group."""
        return re.sub(r"(\[\d+\])+$", "", self.source)


@dataclass
class Group:
    """All reported paths from one register or port."""

    name: str
    paths: list[TimedPath]  # worst first

    @property
    def slack(self) -> float:
        return self.paths[0].slack

    @property
    def failing(self) -> int:
        return sum(path.slack < 0 for path in self.paths)


@dataclass
class Timing:
    run_dir: Path
    analysis: str = ""  # slug of the step
    corner: str = ""
    groups: list[Group] = field(default_factory=list)

    def summary(self) -> str:
        if not self.groups:
            return "No timing report yet."
        where = _ANALYSES[self.analysis] + (f", in corner {self.corner}" if self.corner else "")
        failing = [group for group in self.groups if group.failing]
        count = sum(group.failing for group in failing)
        if failing:
            places = f"{len(failing)} places" if len(failing) != 1 else "one place"
            verdict = f"{count} setup path{'s fail' if count != 1 else ' fails'}, from {places}."
        else:
            verdict = "All setup paths meet timing."
        text = f"{verdict} This is {where}."
        if self.analysis in _BEFORE_REPAIR:
            text += "\nNets with many inputs don't have buffers yet, so don't act on this before the clock tree."
        return text

    def describe(self, group: Group) -> str:
        path = group.paths[0]
        config = load_config(self.run_dir)
        hops, launch = read_hops(path)
        end = self._end_name(path)
        parts = [
            f"{group.name} -> {end}\n"
            f"Slack {path.slack:.2f} ns. " + self._verdict(group),
            f"{heading('Where the time goes')}\n" + self._breakdown(path, hops, launch),
        ]
        if path.slack < self.enough and self.analysis not in _BEFORE_REPAIR:
            parts.append(f"{heading('What to try')}\n" + "\n".join(f"- {a}" for a in advice(path, hops, launch)))
        if history := self._history(group.name):
            parts.append(f"{heading('These paths in earlier stages')}\n{history}")
        if not path.from_port:
            files = [str(f) for f in config.get("VERILOG_FILES") or []]
            lines = find_signal(files, config.get("DESIGN_NAME") or "", group.name)
            if lines:
                by_file: dict[Path, list[str]] = {}
                for line in lines:
                    by_file.setdefault(line.file, []).append(f"  {line.number:5}  {line.text}")
                text = "\n".join(f"{file}\n" + "\n".join(found) for file, found in by_file.items())
                if any(file.stat().st_mtime > self._synthesized() for file in by_file):
                    text = "This file changed after the run, so the run had different RTL.\n" + text
                parts.append(f"{heading(group.name.split('.')[-1] + ' in the RTL')}\n{text}")
        parts.append(f"{heading('The path, cell by cell')}\n" + _table(hops))
        return "\n\n".join(parts)

    @property
    def enough(self) -> float:
        """ns of slack that's no reason to change anything. Estimates need more, as they get worse."""
        return 0.5 if self.analysis == "openroad-stapostpnr" else 2.0

    def _verdict(self, group: Group) -> str:
        if group.failing:
            return f"{group.failing} of the {len(group.paths)} reported paths from {group.name} fail."
        if group.slack >= self.enough:
            return "It passes, so there's nothing to change."
        return "It passes, but only just."

    def _synthesized(self) -> float:
        """When the RTL was read."""
        log = next(self.run_dir.glob("[0-9]*-yosys-synthesis/state_in.json"), None)
        return log.stat().st_mtime if log else float("inf")

    def _end_name(self, path: TimedPath) -> str:
        if path.to_port:
            return f"output {path.end}"
        name = _outputs(self.run_dir, path.end)
        return name if name and not _MADE_UP.match(name) else path.end

    def _breakdown(self, path: TimedPath, hops: list[Hop], launch: float) -> str:
        total = hops[-1].time - launch if hops else 0
        parts = Counter()
        for hop in hops:
            parts[hop.kind] += hop.delay
        counts = Counter(hop.kind for hop in hops)
        first = "until the clock gets to the register"
        if path.from_port:
            first = "before the input arrives, from the .sdc"
        lines = [f"{launch:6.2f} ns  {first}"]
        for kind in ("logic", "buffers for long wires and many inputs", "hold buffers"):
            if parts[kind]:
                cells = f"{counts[kind]} cell{'s' * (counts[kind] != 1)}"
                lines.append(f"{parts[kind]:6.2f} ns  {kind}, {cells} ({parts[kind] / total:.0%})")
        return "\n".join(lines)

    def _history(self, name: str) -> str:
        lines = []
        for step in _analyses(self.run_dir):
            if step.slug in _BEFORE_REPAIR:
                continue
            _, groups = _load(step)
            group = next((g for g in groups if g.name == name), None)
            slack = f"{group.slack:6.2f} ns" if group else "not among the worst"
            lines.append(f"{_ANALYSES[step.slug] + ':':34}{slack}")
        return "\n".join(lines) if len(lines) > 1 else ""


def find_timing(run_dir: Path) -> Timing:
    """From the latest analysis. Worst group first."""
    steps = _analyses(run_dir)
    if not steps:
        return Timing(run_dir)
    corner, groups = _load(steps[-1])
    return Timing(run_dir, steps[-1].slug, corner, groups)


def _analyses(run_dir: Path) -> list[StepDir]:
    return [s for s in current_steps(run_dir) if s.slug in _ANALYSES and _reports(s.path) and s.state]


def _reports(step_dir: Path) -> list[Path]:
    return [*step_dir.glob("max.rpt"), *step_dir.glob("*/max.rpt")]


def _load(step: StepDir) -> tuple[str, list[Group]]:
    return _load_cached(step.path, step.state.stat().st_mtime if step.state else 0.0)


@lru_cache(maxsize=12)
def _load_cached(step_dir: Path, _modified: float) -> tuple[str, list[Group]]:
    """The corner with the worst path, and its groups."""
    worst: tuple[float, str, list[TimedPath]] | None = None
    for report in _reports(step_dir):
        # They're large, and the worst path is always the first one of a group of endpoints.
        paths = read_report(report)
        if paths and (worst is None or paths[0].slack < worst[0]):
            corner = report.parent.name if report.parent != step_dir else _corner_in(report)
            worst = (paths[0].slack, corner, paths)
    if worst is None:
        return "", []
    by_name: dict[str, list[TimedPath]] = {}
    for path in worst[2]:
        by_name.setdefault(path.name, []).append(path)
    return worst[1], [Group(name, paths) for name, paths in by_name.items()]


def _corner_in(report: Path) -> str:
    with report.open(errors="replace") as lines:
        for _, line in zip(range(10), lines):
            if match := re.match(r"=+ (\S+) Corner =+", line):
                return match[1]
    return ""


def read_report(report: Path) -> list[TimedPath]:
    """Worst first."""
    paths = []
    for text in report.read_text(errors="replace").split("Startpoint: ")[1:]:
        start, _, rest = text.partition(" ")
        end, slack = _END.search(text), _SLACK.search(text)
        if not end or not slack:
            continue
        from_port = rest.startswith("(input port")
        source = start
        if not from_port:
            # The first named net after the register. The clock's nets come before it.
            data = text.find(f" {start}/", text.find("Description"))
            names = _NET.finditer(text, data) if data >= 0 else iter(())
            stop = text.find("data arrival time")
            for net in names:
                if net.start() > stop:
                    break
                if not _MADE_UP.match(net[1]):
                    source = net[1]
                    break
        paths.append(
            TimedPath(
                start, end[1], from_port, end[2].startswith("output port"), float(slack[1]),
                source.replace("\\", ""), text,
            )  # fmt: skip
        )
    return sorted(paths, key=lambda path: path.slack)


def read_hops(path: TimedPath) -> tuple[list[Hop], float]:
    """The cells from the start to the end, and when the signal starts there."""
    data = path.text[: path.text.find("data arrival time")]
    hops: list[Hop] = []
    launch = previous = 0.0
    started = False
    for match in _PIN.finditer(data):
        fanout, time, pin, cell = match[1], float(match[2]), match[3], match[4]
        instance = pin.rsplit("/", 1)[0]
        if not started:
            if instance == path.start:
                started, launch, previous = True, time, time
            continue
        if fanout is None or cell == "out":
            continue  # an input. The time to it counts for the cell that it's on
        net = _NET.match(data, match.end() + 1)
        name = net[1].replace("\\", "") if net else ""
        short = cell.split("__")[-1]
        hops.append(Hop(instance, short, name, int(fanout), time - previous, time))
        previous = time
    arrival = _ARRIVAL.search(path.text)
    if hops and arrival:  # the wire to the end
        last = hops[-1]
        rest = float(arrival[1]) - last.time
        hops[-1] = Hop(last.instance, last.cell, last.net, last.fanout, last.delay + rest, float(arrival[1]))
    return hops, launch


def advice(path: TimedPath, hops: list[Hop], launch: float) -> list[str]:
    total = max(hops[-1].time - launch, 0.001) if hops else 1
    time = Counter()
    for hop in hops:
        time[hop.kind] += hop.delay
    logic = [hop for hop in hops if hop.kind == "logic"]
    found = []

    spread = _spread(hops)
    if spread and not path.from_port:
        found.append(
            f"{spread:.1f} ns goes to spreading {path.source} and what's decoded from it to many cells, "
            "before the rest starts. That's typical for selecting from a wide array with an index. Look "
            "whether the selected value, or the index, is known a cycle earlier, or is already in "
            "another register. Then use that instead of selecting in this cycle."
        )
    if path.from_port and path.to_port:
        found.append(
            "It goes from an input to an output without a register. Both external delays in the .sdc "
            "count, so check that they're realistic, or put a register on one side."
        )
    elif path.from_port or path.to_port:
        found.append("It's at a port, so check that the external delay in the .sdc is realistic.")
    if len(logic) >= 12:
        found.append(
            f"There are {len(logic)} logic cells in a row. Look for an adder, a comparison or a chain of "
            "conditions in the RTL below, and put a register between them, or do a part of it earlier."
        )
    if time["hold buffers"] / total > 0.05:
        found.append(
            f"{time['hold buffers']:.1f} ns is in buffers that were added to fix hold on other paths through "
            "the same signal. A lower PL_RESIZER_HOLD_SLACK_MARGIN needs fewer, if hold has room."
        )
    if time["buffers for long wires and many inputs"] / total > 0.25 and not spread:
        found.append("Much of it is buffers for distance, so see whether the cells could be closer together.")
    if path.slack < 0 or not found:
        found.append(
            "To let the tools try harder: SYNTH_STRATEGY for speed (DELAY 0 to 4), a higher "
            "PL_RESIZER_SETUP_SLACK_MARGIN, and RUN_POST_GRT_RESIZER_TIMING."
        )
    return found


def _spread(hops: list[Hop]) -> float | None:
    """If a signal goes to many cells at the start of the path: how long that takes."""
    # Up to the last cell in the first half that's a buffer or drives many inputs.
    half = hops[0].time - hops[0].delay + (hops[-1].time - hops[0].time) / 2 if hops else 0
    last, inputs = 0, 0
    for i, hop in enumerate(hops, 1):
        if hop.time > half:
            break
        if hop.fanout >= 8 and hop.kind != "hold buffers":
            last, inputs = i, inputs + hop.fanout
    if inputs < HIGH_FANOUT:
        return None
    return sum(hop.delay for hop in hops[:last])


def _table(hops: list[Hop]) -> str:
    lines = [f"{'at':>6} {'takes':>6} {'inputs':>6}  cell"]
    for hop in hops:
        note = "" if _MADE_UP.match(hop.net) else f"  {hop.net}"
        mark = {"logic": " ", "hold buffers": "h"}.get(hop.kind, "b")
        lines.append(f"{hop.time:6.2f} {hop.delay:6.2f} {hop.fanout:6} {mark} {hop.cell}{note}")
    lines.append("b: buffer for distance or many inputs, h: hold buffer")
    return "\n".join(lines)


def _outputs(run_dir: Path, instance: str) -> str:
    """The net at the output of a register, from the newest netlist."""
    for step in reversed(current_steps(run_dir)):
        if netlist := next(step.path.glob("*.nl.v"), None):
            return _register_outputs(netlist, netlist.stat().st_mtime).get(instance, "")
    return ""


@lru_cache(maxsize=2)
def _register_outputs(netlist: Path, _modified: float) -> dict[str, str]:
    outputs = {}
    for cell in re.finditer(r"^ \S+ (\S+) \((.*?)\);", netlist.read_text(errors="replace"), re.S | re.M):
        if output := re.search(r"\.Q\(\\?(.+?) ?\)(?:,|$)", cell[2], re.M):
            outputs[cell[1].lstrip("\\")] = output[1].strip()
    return outputs
