"""Draws a layout (DEF file) with characters."""

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

HEIGHT = 20  # lines
MAX_WIDTH = 70

Point = tuple[float, float]


@dataclass
class Layout:
    """In um."""

    die: tuple[float, float, float, float] = (0, 0, 0, 0)
    core: tuple[float, float, float, float] | None = None
    cells: list[tuple[str, str, float, float]] = field(default_factory=list)  # name, type, x, y
    pins: list[Point] = field(default_factory=list)
    straps: list[tuple[str, str, Point, Point]] = field(default_factory=list)  # net, layer, ends


_COMPONENT = re.compile(r"\s*- (\S+) (\S+) .*?\+ (?:PLACED|FIXED) \( (-?\d+) (-?\d+) \)")
_PLACED = re.compile(r"\+ (?:PLACED|FIXED) \( (-?\d+) (-?\d+) \)")
_ROW = re.compile(r"ROW \S+ \S+ (-?\d+) (-?\d+) \S+ DO (\d+) BY \d+ STEP (\d+) \d+")
_STRAP = re.compile(
    r"(?:ROUTED|NEW) (\S+) ([1-9]\d*) \+ SHAPE (?:STRIPE|RING) "
    r"\( (-?\d+) (-?\d+) (?:\d+ )?\) \( (\S+) (\S+) (?:\d+ )?\)"
)
_FILLER = re.compile(r"_(fill|decap|fakediode)(_|$)")
_SIZE = re.compile(r"SIZE\s+([\d.]+)\s+BY\s+([\d.]+)")


@lru_cache(maxsize=8)
def _read(path: Path, _modified: float) -> Layout:
    layout, units, section, net = Layout(), 1000.0, "", ""
    rows: list[tuple[float, float, float]] = []
    with path.open(errors="replace") as lines:
        for line in lines:
            words = line.split(None, 2)
            if not words:
                continue
            if words[0] == "UNITS":
                units = float(line.split()[3])
            elif words[0] == "DIEAREA":
                numbers = [int(n) / units for n in re.findall(r"-?\d+", line)]
                xs, ys = numbers[::2], numbers[1::2]
                layout.die = (min(xs), min(ys), max(xs), max(ys))
            elif match := _ROW.match(line):
                x, y, count, step = (int(g) for g in match.groups())
                rows.append((x / units, y / units, (x + count * step) / units))
            elif words[0] in ("COMPONENTS", "PINS", "SPECIALNETS", "NETS"):
                section = words[0]
                if section == "NETS":
                    break  # the signal wires: a lot of data, and too fine to draw
            elif words[0] == "END":
                section = ""
            elif section == "COMPONENTS" and (match := _COMPONENT.match(line)):
                name, kind, x, y = match.groups()
                layout.cells.append((name, kind, int(x) / units, int(y) / units))
            elif section == "PINS":
                if words[0] == "-":
                    net = words[1]
                elif match := _PLACED.search(line):
                    layout.pins.append((int(match[1]) / units, int(match[2]) / units))
            elif section == "SPECIALNETS":
                if words[0] == "-":
                    net = words[1]
                if match := _STRAP.search(line):
                    layer, _, x1, y1, x2, y2 = match.groups()
                    x2, y2 = x1 if x2 == "*" else x2, y1 if y2 == "*" else y2
                    start = (int(x1) / units, int(y1) / units)
                    layout.straps.append((net, layer, start, (int(x2) / units, int(y2) / units)))
    if rows:
        bottom, top = min(r[1] for r in rows), max(r[1] for r in rows)
        pitch = (top - bottom) / (len({r[1] for r in rows}) - 1) if top > bottom else 0
        layout.core = (min(r[0] for r in rows), bottom, max(r[2] for r in rows), top + pitch)
    return layout


def read_layout(path: Path) -> Layout:
    return _read(path, path.stat().st_mtime)


@lru_cache(maxsize=4)
def read_cell_sizes(lefs: tuple[str, ...]) -> dict[str, tuple[float, float]]:
    """Width and height in um, by cell type."""
    sizes, macro = {}, ""
    for lef in lefs:
        try:
            lines = Path(lef).read_text(errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if line.startswith("MACRO "):
                macro = line.split()[1]
            elif macro and (match := _SIZE.match(line)):
                sizes[macro] = (float(match[1]), float(match[2]))
                macro = ""
    return sizes


def draw(
    layout: Layout,
    sizes: dict[str, tuple[float, float]] | None = None,
    straps: bool = False,
    clock: bool = False,
    marks: list[Point] | None = None,
) -> str:
    """With the sizes of the cells, it shows how full each part of the core is."""
    left, bottom, right, top = layout.die
    if right <= left or top <= bottom:
        return ""
    # Characters are about twice as high as they're wide.
    height = HEIGHT
    width = round(2 * height * (right - left) / (top - bottom))
    if width > MAX_WIDTH:
        height, width = max(4, round(height * MAX_WIDTH / width)), MAX_WIDTH
    width = max(width, 8)
    x_size, y_size = (right - left) / width, (top - bottom) / height

    def locate(x: float, y: float) -> tuple[int, int]:
        column = min(max(int((x - left) / x_size), 0), width - 1)
        row = min(max(int((y - bottom) / y_size), 0), height - 1)
        return height - 1 - row, column

    grid = [[" "] * width for _ in range(height)]
    legend = []
    if layout.core:
        first, last = locate(*layout.core[:2]), locate(*layout.core[2:])
        for row in range(last[0], first[0] + 1):
            for column in range(first[1], last[1] + 1):
                grid[row][column] = "·"
        legend.append("· core")
    if sizes:
        filled = [[0.0] * width for _ in range(height)]
        for _, kind, x, y in layout.cells:
            if _FILLER.search(kind):
                continue  # added at the end, so that everything is full
            cell_width, cell_height = sizes.get(kind, (0, 0))
            row, first_column = locate(x, y + cell_height / 2)
            _, last_column = locate(x + cell_width, y)
            for column in range(first_column, last_column + 1):
                start = left + column * x_size
                overlap = min(x + cell_width, start + x_size) - max(x, start)
                filled[row][column] += max(overlap, 0) * cell_height
        for row in range(height):
            for column in range(width):
                full = filled[row][column] / (x_size * y_size)
                if full > 0.1:
                    grid[row][column] = "░▒▓█"[min(int(full * 4), 3)]
        legend.append("░▒▓█ up to 25, 50, 75 and 100% full")
    if straps:
        for _, _, start, end in layout.straps:
            (row1, column1), (row2, column2) = locate(*start), locate(*end)
            vertical = abs(end[1] - start[1]) > abs(end[0] - start[0])
            for row in range(min(row1, row2), max(row1, row2) + 1):
                for column in range(min(column1, column2), max(column1, column2) + 1):
                    other = "─" if vertical else "│"
                    crossing = grid[row][column] in (other, "┼")
                    grid[row][column] = "┼" if crossing else "│" if vertical else "─"
        legend.append("│ ─ power and ground straps")
    if clock:
        buffers = [c for c in layout.cells if c[0].startswith("clkbuf_")]
        # There can be hundreds at the last level, which would cover everything.
        upper = [c for c in buffers if not c[0].startswith("clkbuf_leaf_")]
        for _, _, x, y in upper or buffers:
            row, column = locate(x, y)
            grid[row][column] = "C"
        hidden = len(buffers) - len(upper) if upper else 0
        legend.append("C clock buffer" + (f" (not shown: {hidden} at the last level)" if hidden else ""))
    for x, y in marks or []:
        row, column = locate(x, y)
        grid[row][column] = "X"
    if marks:
        legend.append("X violation")

    border = "─" * width
    lines = [f"┌{border}┐", *(f"│{''.join(row)}│" for row in grid), f"└{border}┘"]
    size = f"{right - left:.1f} x {top - bottom:.1f} um"
    return "\n".join([*lines, f"{size}. {', '.join(legend)}"])
