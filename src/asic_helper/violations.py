"""Finds a run's DRC and antenna violations.

The router, Magic and KLayout each check the layout, and report the same problem in many small
pieces. Here, reports that are close together on a layer become one Spot.
"""

import re
import xml.etree.ElementTree as ElementTree
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from .explanations import ANTENNA, DRC_KINDS, Explanation
from .history import current_steps
from .results import load_config
from .text import heading

NEARBY = 0.5  # um, between reports that belong to the same spot

Box = tuple[float, float, float, float]  # left, bottom, right, top, in um


@dataclass(frozen=True)
class Report:
    """One violation, as a tool reported it."""

    tool: str
    rule: str
    description: str
    layer: str
    box: Box
    nets: tuple[str, ...] = ()
    cell: str = ""  # if it's inside another cell, the box is relative to that cell

    @property
    def kind(self) -> str:
        text = f"{self.rule} {self.description}".lower()
        return next((kind for kind, words in _KINDS if any(w in text for w in words)), "other")


# In this order, because a description can mention more than one.
_KINDS = [
    ("short", ["short"]),
    ("enclosure", ["enclos", "overlap of", "must be enclosed"]),
    ("area", ["area"]),
    ("spacing", ["spacing", "space", "notch"]),
    ("width", ["width"]),
    ("grid", ["offgrid", "off grid", "off-grid"]),
]


@dataclass
class Spot:
    """A place in the layout with DRC violations."""

    layer: str
    box: Box
    reports: list[Report]

    @property
    def kind(self) -> str:
        """The most serious one: a short usually causes the others."""
        kinds = {report.kind for report in self.reports}
        return next(kind for kind in DRC_KINDS if kind in kinds)

    @property
    def nets(self) -> list[str]:
        return list(dict.fromkeys(net for report in self.reports for net in report.nets))

    @property
    def title(self) -> str:
        if self.kind == "short":
            nets = dict.fromkeys(n for r in self.reports if r.kind == "short" for n in r.nets)
            if len(nets) > 1:
                return f"Short: {_some(list(nets), 3)}"
        return self.explanation.title

    @property
    def location(self) -> str:
        left, bottom, right, top = self.box
        where = f"{(left + right) / 2:.2f}, {(bottom + top) / 2:.2f}"
        return f"{where} in {self.reports[0].cell}" if self.reports[0].cell else where

    @property
    def explanation(self) -> Explanation:
        return DRC_KINDS[self.kind]

    def evidence(self) -> str:
        left, bottom, right, top = self.box
        size = f"{right - left:.2f} x {top - bottom:.2f} um"
        lines = [f"On {self.layer} at {self.location} um, {size} in size."]
        if self.nets:
            lines.append(f"Nets: {_some(self.nets, 10)}")
        counts = Counter((r.tool, r.rule, r.description) for r in self.reports)
        for (tool, rule, description), count in counts.items():
            text = rule if description in ("", rule) else description
            lines.append(f"  * {tool}, {count} time{'s' * (count != 1)}: {text}")
        return "\n".join(lines)


@dataclass
class Antenna:
    """A pin with too much metal connected to it while the chip is being made."""

    net: str
    pin: str
    cell: str
    layer: str
    area: str  # what the ratio is about: gate area, side area...
    ratio: float
    limit: float
    position: tuple[float, float] | None = None

    explanation = ANTENNA

    @property
    def title(self) -> str:
        return f"Antenna: {self.net}, {self.ratio / self.limit:.1f}x the limit"

    @property
    def location(self) -> str:
        return f"{self.position[0]:.2f}, {self.position[1]:.2f}" if self.position else "-"

    def evidence(self) -> str:
        lines = [
            f"Net {self.net} on {self.layer}, at pin {self.pin} of a {self.cell}.",
            f"The metal is {self.ratio:.0f} times as large as the gate ({self.area.lower()}), "
            f"and the limit is {self.limit:.0f}.",
        ]
        if self.position:
            lines.append(f"The cell is at {self.location} um.")
        return "\n".join(lines)


@dataclass
class Violations:
    spots: list[Spot] = field(default_factory=list)
    antennas: list[Antenna] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)  # reports by check, if it was done
    drc_note: str = ""  # settings of this run that explain the violations
    antenna_note: str = ""

    @property
    def all(self) -> list[Spot | Antenna]:
        return [*self.spots, *self.antennas]

    def summary(self) -> str:
        if not self.counts:
            return "The layout hasn't been checked yet."
        if not self.all:
            missing = [check for check in ("Magic", "KLayout", "Antennas") if check not in self.counts]
            later = f" Not checked yet: {', '.join(missing)}." if missing else ""
            return f"No violations.{later}"
        parts = []
        if self.spots:
            tools = [f"{name} {self.counts[name]}" for name in ("Router", "Magic", "KLayout")
                     if self.counts.get(name)]  # fmt: skip
            places = f"{len(self.spots)} place{'s' * (len(self.spots) != 1)}"
            parts.append(f"DRC violations in {places}. The tools count them in pieces: {', '.join(tools)}.")
        if self.antennas:
            pins, nets = len({a.pin for a in self.antennas}), len({a.net for a in self.antennas})
            parts.append(
                f"Antenna violations at {pins} pin{'s' * (pins != 1)}, on {nets} net{'s' * (nets != 1)}."
            )
        return "\n".join(parts)

    def describe(self, violation: Spot | Antenna) -> str:
        explanation = violation.explanation
        note = self.antenna_note if isinstance(violation, Antenna) else self.drc_note
        parts = [violation.evidence()]
        if note:
            parts.append(f"{heading('In this run')}\n{note}")
        parts.append(f"{heading('What it means')}\n{explanation.meaning}")
        parts.append(f"{heading('What to do')}\n{explanation.action}")
        if explanation.settings:
            parts.append(f"{heading('Settings')}\n" + "\n".join(explanation.settings))
        return "\n\n".join(parts)


def find_violations(run_dir: Path) -> Violations:
    result = Violations()
    routing = _latest_step(run_dir, "openroad-detailedrouting")
    if routing is None:
        return result  # before this, there are no wires to check

    # If the run was continued, only checks of the latest routing count.
    reports: list[Report] = []
    for tool, step, pattern, parse in [
        ("Router", "openroad-detailedrouting", "*.drc", _parse_router),
        ("Magic", "magic-drc", "reports/*.rpt", _parse_magic),
        ("KLayout", "klayout-drc", "reports/*klayout*[lx][ym][rl]*", _parse_klayout),
    ]:
        step_dir = _latest_step(run_dir, step, after=_number(routing) - 1)
        if step_dir and (files := sorted(step_dir.glob(pattern))):
            found = list(parse(files[0]))
            result.counts[tool] = len(found)
            reports += found
    result.spots = find_spots(reports)

    antennas = _latest_step(run_dir, "openroad-checkantennas", after=_number(routing))
    if antennas and (file := antennas / "reports" / "antenna.rpt").is_file():
        result.antennas = sorted(_parse_antennas(file), key=lambda a: a.limit / a.ratio)
        result.counts["Antennas"] = len(result.antennas)
        _locate_pins(result.antennas, routing)

    config = load_config(run_dir)
    passes = config.get("DRT_OPT_ITERS")
    if result.spots and passes is not None and passes < 64:
        result.drc_note = (
            f"DRT_OPT_ITERS is {passes}, so the router stopped after that many clean-up passes. The "
            "default is 64. Change that first."
        )
    off = []
    if config.get("RUN_ANTENNA_REPAIR") is False:
        off.append("RUN_ANTENNA_REPAIR is false")
    if config.get("DRT_ANTENNA_REPAIR_ITERS") == 0:
        off.append("DRT_ANTENNA_REPAIR_ITERS is 0")
    if result.antennas and off:
        result.antenna_note = (
            f"{' and '.join(off)}, which turns off "
            f"{'all' if len(off) == 2 else 'part of the'} antenna repair. Change that first."
        )
    return result


def find_spots(reports: list[Report]) -> list[Spot]:
    """Shorts first, and then the ones with the most reports."""
    by_layer: dict[tuple[str, str], list[Report]] = {}
    for report in reports:
        by_layer.setdefault((report.layer, report.cell), []).append(report)

    spots = []
    for (layer, _), group in by_layer.items():
        # From left to right. Only spots that still reach this far can get another report.
        active: list[Spot] = []
        for report in sorted(group, key=lambda r: r.box[0]):
            left = report.box[0]
            spots += [s for s in active if s.box[2] + NEARBY < left]
            active = [s for s in active if s.box[2] + NEARBY >= left]
            merged = Spot(layer, report.box, [report])
            # Merging makes the box larger, which can bring it close to yet another one.
            while touching := [s for s in active if _near(s.box, merged.box)]:
                active = [s for s in active if not _near(s.box, merged.box)]
                for spot in touching:
                    merged = Spot(
                        layer, _around(spot.box, merged.box), spot.reports + merged.reports
                    )
            active.append(merged)
        spots += active
    order = list(DRC_KINDS)
    return sorted(spots, key=lambda s: (order.index(s.kind), -len(s.reports), s.box))


def _near(a: Box, b: Box) -> bool:
    return (
        a[0] <= b[2] + NEARBY
        and b[0] <= a[2] + NEARBY
        and a[1] <= b[3] + NEARBY
        and b[1] <= a[3] + NEARBY
    )


def _around(a: Box, b: Box) -> Box:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _number(step_dir: Path) -> int:
    return int(step_dir.name.split("-")[0])


def _latest_step(run_dir: Path, step: str, after: int = 0) -> Path | None:
    """A step that's in the flow more than once has a suffix: openroad-checkantennas-1."""
    pattern = re.compile(rf"\d+-{step}(-\d+)?")
    dirs = [s.path for s in current_steps(run_dir) if pattern.fullmatch(s.path.name)]
    return max((d for d in dirs if _number(d) > after), key=_number, default=None)


def _some(names: list[str], limit: int) -> str:
    more = f" and {len(names) - limit} more" if len(names) > limit else ""
    return ", ".join(names[:limit]) + more


def _layer_of(rule: str) -> str:
    """met1.2 -> met1. KLayout's rules call it m1."""
    layer = rule.split(".")[0]
    return re.sub(r"^m(\d)$", r"met\1", layer)


_ROUTER_BOX = re.compile(r"bbox = \((\S+), (\S+)\) - \((\S+), (\S+)\) on Layer (\S+)")


def _parse_router(file: Path) -> Iterator[Report]:
    rule, nets = "", ()
    for line in file.read_text(errors="replace").splitlines():
        line = line.strip()
        if line.startswith("violation type:"):
            rule, nets = line.split(":", 1)[1].strip(), ()
        elif line.startswith("srcs:"):
            # net:a, or other things like the pin of a cell
            nets = tuple(source.removeprefix("net:") for source in line.split()[1:])
        elif match := _ROUTER_BOX.match(line):
            left, bottom, right, top = (float(match[i]) for i in range(1, 5))
            yield Report("Router", rule, "", match[5], (left, bottom, right, top), nets)


_MAGIC_BOX = re.compile(r"^\s*" + r"\s+".join([r"(-?[\d.]+)um"] * 4) + r"\s*$")


def _parse_magic(file: Path) -> Iterator[Report]:
    description = ""
    for line in file.read_text(errors="replace").splitlines():
        if match := _MAGIC_BOX.match(line):
            named = re.search(r"\(([\w-]+\.\w+)[^()]*\)$", description)
            rule = named[1] if named else description
            layer = _layer_of(rule) if named else "unknown"
            left, bottom, right, top = (float(g) for g in match.groups())
            yield Report("Magic", rule, description, layer, (left, bottom, right, top))
        elif line.strip() and not line.startswith(("---", "[INFO]")):
            description = line.strip()


_POINT = re.compile(r"(-?[\d.]+),(-?[\d.]+)")


def _parse_klayout(file: Path) -> Iterator[Report]:
    root = ElementTree.parse(file).getroot()
    top = root.findtext("top-cell") or ""
    descriptions = {c.findtext("name"): c.findtext("description") for c in root.iter("category")}
    for item in root.iter("item"):
        rule = (item.findtext("category") or "").strip("'")
        points = [
            (float(x), float(y))
            for value in item.iter("value")
            if not (value.text or "").startswith("text:")
            for x, y in _POINT.findall(value.text or "")
        ]
        if not points:
            continue
        xs, ys = zip(*points)
        cell = item.findtext("cell") or ""
        yield Report(
            "KLayout",
            rule,
            descriptions.get(rule) or "",
            _layer_of(rule),
            (min(xs), min(ys), max(xs), max(ys)),
            cell="" if cell == top else cell,
        )


def _parse_antennas(file: Path) -> Iterator[Antenna]:
    net = pin = cell = layer = ""
    ratio = 0.0
    for line in file.read_text(errors="replace").splitlines():
        line = line.strip()
        if line.startswith("Net:"):
            net = line.split(None, 1)[1]
        elif match := re.match(r"Pin:\s+(\S+)\s+\((.+)\)", line):
            pin, cell = match.groups()
        elif line.startswith("Layer:"):
            layer = line.split(None, 1)[1]
        elif match := re.match(r"(?:Partial|Cumulative) area ratio:\s+([\d.]+)", line):
            ratio = float(match[1])
        elif match := re.match(r"Required ratio:\s+([\d.]+) \((.+?)\) \(VIOLATED\)", line):
            yield Antenna(net, pin, cell, layer, match[2], ratio, float(match[1]))


def _locate_pins(antennas: list[Antenna], routing: Path) -> None:
    """The report doesn't say where the cells are, but the layout (DEF) does."""
    wanted = {a.pin.rsplit("/", 1)[0] for a in antennas}
    layout = next(routing.glob("*.def"), None)
    if not wanted or not layout:
        return
    units, positions = 1000.0, {}
    component = re.compile(r"\s*- (\S+) \S+ .*?\+ (?:PLACED|FIXED) \( (-?\d+) (-?\d+) \)")
    with layout.open(errors="replace") as lines:
        for line in lines:
            if line.startswith("UNITS DISTANCE MICRONS"):
                units = float(line.split()[3])
            elif (match := component.match(line)) and match[1] in wanted:
                positions[match[1]] = (int(match[2]) / units, int(match[3]) / units)
            elif line.startswith("END COMPONENTS"):
                break
    for antenna in antennas:
        antenna.position = positions.get(antenna.pin.rsplit("/", 1)[0])
