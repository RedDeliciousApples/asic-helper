"""Finds the warnings and errors of a run, and what's known about them."""

import re
import textwrap
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .explanations import CHECK, EXPLANATIONS, FIX, HARMLESS, Explanation
from .history import current_steps
from .results import load_config
from .text import heading

_CODE = re.compile(r"^\[([A-Z]+-\d+)\] ")
_STEP = re.compile(r"^Running '([\w.-]+)' at '(.+)'")
_MARKUP = re.compile(r"\[/?repr\.\w+\]")
_LINT = re.compile(r"^%Warning-(\w+): ([^:]+):")

# Messages from LibreLane itself don't have a code, so they get one here.
_UNCODED = [
    (re.compile(r"^\d+ Lint warnings found"), "LINT"),
    (re.compile(r"^\d+ Routing DRC errors found"), "ROUTING-DRC"),
    (re.compile(r"^\d+ (Magic|KLayout) DRC errors found"), "DRC"),
    (re.compile(r"^\d+ LVS errors found"), "LVS"),
    (re.compile(r"^Setup violations found"), "SETUP"),
    (re.compile(r"^Hold violations found"), "HOLD"),
    (re.compile(r"^Max Slew violations found", re.I), "MAX-SLEW"),
    (re.compile(r"^Max Cap violations found", re.I), "MAX-CAP"),
    (re.compile(r"^Threshold for Threshold-surpassing long wires"), "WIRE-LENGTH"),
    (re.compile(r"^'VSRC_LOC_FILES' was not given"), "VSRC"),
    (re.compile(r"without antenna (gate|diffusion) information"), "ANTENNA-PINS"),
]
_ORDER = [FIX, CHECK, "not explained yet", HARMLESS]
_MAX_PRINTED = 1000  # OpenROAD stops printing a message after this many


@dataclass
class Finding:
    """All warnings of one kind."""

    code: str  # empty if it has none, and isn't a message we know
    text: str  # the first one
    steps: list[str]
    step_dir: Path  # of the first step
    count: int = 0
    details: list[str] = field(default_factory=list)  # lines that belong to it
    note: str = ""  # what we found out about it in this run
    verdict: str = "not explained yet"
    settled: bool = False  # the note already says that there's nothing to do

    @property
    def explanation(self) -> Explanation | None:
        return EXPLANATIONS.get(self.code)

    @property
    def title(self) -> str:
        return self.explanation.title if self.explanation else self.text

    @property
    def shown_code(self) -> str:
        """Only codes that the tools use. LibreLane's own messages don't have one."""
        return self.code if re.fullmatch(r"[A-Z]+-\d{4}", self.code) else ""

    @property
    def count_text(self) -> str:
        return f"{_MAX_PRINTED}+" if self.count > _MAX_PRINTED else str(self.count)


def find_warnings(run_dir: Path) -> list[Finding]:
    """The most serious ones first."""
    # flow.log has everything in order, with the steps, but not which lines are warnings.
    flagged = set()
    for name in ("warning.log", "error.log"):
        flagged.update(_read_lines(run_dir / name))
    if not flagged:
        return []

    by_step: dict[str, dict[str, Finding]] = {}
    current = {step.path.name for step in current_steps(run_dir)}
    step, step_dir, last = "", run_dir, None
    for line in _read_lines(run_dir / "flow.log"):
        if start := _STEP.match(line):
            step, last = start[1], None
            step_dir = _locate(run_dir, start[2])
            # If the run was continued from an earlier step, only its latest attempt counts.
            by_step[_without_number(step_dir.relative_to(run_dir))] = {}
            continue
        outdated = step_dir != run_dir and step_dir.relative_to(run_dir).parts[0] not in current
        if line not in flagged or outdated:
            last = None
            continue
        if last and line.startswith(("* ", " ")):
            last.details.append(line.strip("* "))
            continue
        code = _code_of(line)
        found = by_step.setdefault(_without_number(step_dir.relative_to(run_dir)), {})
        last = found.setdefault(code or re.sub(r"\d+", "#", line), Finding(code, line, [step], step_dir))
        last.count += 1

    merged: dict[str, Finding] = {}
    for found in by_step.values():
        for key, finding in found.items():
            if first := merged.get(key):
                first.steps += finding.steps
                first.count += finding.count
                first.details += finding.details
            else:
                merged[key] = finding
    findings = list(merged.values())
    for finding in findings:
        if finding.explanation:
            finding.verdict = finding.explanation.verdict
        if finding.code == "RSZ-0020":
            _look_up_floating_nets(finding, run_dir)
        elif finding.code == "LINT":
            _count_lint(finding, run_dir)
    return sorted(findings, key=lambda f: _ORDER.index(f.verdict))


def describe(finding: Finding, width: int = 0) -> str:
    """The warning as it was given, and then the explanation. Not wrapped if width is 0."""
    times = f"{finding.count_text} time{'s' * (finding.count != 1)}"
    where = f"From {', '.join(finding.steps)}, {times}:"
    parts = [f"{where}\n{finding.text}" + "".join(f"\n  * {d}" for d in finding.details)]
    if finding.note:
        parts.append(f"{heading('In this run')}\n{finding.note}")
    if not finding.explanation:
        parts.append(f"There's no explanation for this one yet. The log is in\n{finding.step_dir}")
    elif finding.settled:
        # The note says all there is to it, so general advice would only contradict it.
        parts.append(f"{heading('What it means')}\n{finding.explanation.meaning}")
    else:
        parts.append(explain(finding.explanation))
    return wrap("\n\n".join(parts), width)


def explain(explanation: Explanation, width: int = 0) -> str:
    parts = [
        f"{heading('What it means')}\n{explanation.meaning}",
        f"{heading('What to do')}\n{explanation.action}",
    ]
    if explanation.settings:
        parts.append(f"{heading('Settings')}\n" + "\n".join(explanation.settings))
    return wrap("\n\n".join(parts), width)


def split_harmless(findings: list[Finding]) -> tuple[list[Finding], list[Finding]]:
    """Those that may need attention, and the rest."""
    attention = [f for f in findings if f.verdict != HARMLESS]
    return attention, [f for f in findings if f.verdict == HARMLESS]


def describe_harmless(findings: list[Finding]) -> str:
    texts = [f"{heading(f.title)}\n{_without_headings(describe(f))}" for f in findings]
    return "\n\n\n".join(texts)


def _without_headings(text: str) -> str:
    """Only the paragraphs, as there are several of these below each other."""
    return re.sub(r"^## .*\n", "", text, flags=re.M)


def wrap(text: str, width: int) -> str:
    if not width:
        return text
    return "\n".join(
        # Tables and code stay as they are.
        line if line.startswith(" ") or len(line) <= width
        else textwrap.fill(line, width, break_long_words=False, break_on_hyphens=False)
        for line in text.split("\n")
    )  # fmt: skip


def _read_lines(path: Path) -> list[str]:
    if not path.is_file():
        return []
    lines = _MARKUP.sub("", path.read_text(errors="replace")).splitlines()
    return [line.rstrip() for line in lines if line.strip()]


def _code_of(line: str) -> str:
    if match := _CODE.match(line):
        return match[1]
    return next((code for pattern, code in _UNCODED if pattern.search(line)), "")


def _locate(run_dir: Path, logged: str) -> Path:
    """The path was relative to wherever LibreLane was started, so only use what's in the run."""
    parts = Path(logged).parts
    for i in range(len(parts) - 1, 0, -1):
        if parts[i - 1] == run_dir.name and (run_dir / Path(*parts[i:])).is_dir():
            return run_dir / Path(*parts[i:])
    return run_dir


def _without_number(step_dir: Path) -> str:
    """35-openroad-cts -> openroad-cts, which stays the same when a step is run again."""
    return re.sub(r"^\d+-", "", str(step_dir))


def _look_up_floating_nets(finding: Finding, run_dir: Path) -> None:
    nets = []
    for log in finding.step_dir.glob("*.log"):
        listing = False
        for line in log.read_text(errors="replace").splitlines():
            if line.startswith("[WARNING RSZ-0020]"):
                listing = True
            elif listing and line.startswith(" "):
                nets.append(line.strip())
            else:
                listing = False
    if not nets:
        return
    config = load_config(run_dir)
    supplies = {config.get("VDD_PIN"), config.get("GND_PIN")}
    supplies.update(config.get("VDD_NETS") or [], config.get("GND_NETS") or [])
    signals = [net for net in nets if net not in supplies]
    if signals:
        more = f" and {len(signals) - 10} more" if len(signals) > 10 else ""
        finding.verdict = FIX
        finding.note = f"These aren't power or ground nets: {', '.join(signals[:10])}{more}."
    else:
        finding.verdict = HARMLESS
        finding.note = f"The nets are {' and '.join(nets)}, which are power and ground, so this is fine."
        finding.settled = True


def _count_lint(finding: Finding, run_dir: Path) -> None:
    own, generated = Counter(), Counter()
    for log in run_dir.glob("[0-9]*-verilator-lint/verilator-lint.log"):
        own.clear()
        generated.clear()
        for line in log.read_text(errors="replace").splitlines():
            if match := _LINT.match(line):
                in_run = Path(match[2]).is_relative_to(run_dir.resolve())
                (generated if in_run else own)[match[1]] += 1
    if not own and not generated:
        return
    lines = []
    for counts, where in [(own, "in your RTL"), (generated, "in files LibreLane generated")]:
        for code, count in counts.most_common():
            known = EXPLANATIONS.get(code)
            lines.append(f"{count} {code} {where}" + (f": {known.title}" if known else ""))
    if not own:
        lines.append("None of them are about your files, so there's nothing to fix.")
        finding.verdict = HARMLESS
        finding.settled = True
    for code in dict.fromkeys([*own, *generated]):
        if known := EXPLANATIONS.get(code):
            lines.append(f"\n{code}: {known.meaning}\n{known.action}")
    finding.note = "\n".join(lines)
