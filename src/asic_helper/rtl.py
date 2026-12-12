"""Finds where a register is in the RTL, from its name in the netlist.

Synthesis flattens the design, so `dma.regs.check_channel` is the signal check_channel in the instance
regs, in the instance dma, in the top module. This only looks for patterns, it doesn't really parse
SystemVerilog. If it can't follow the instances, it looks for the signal in all files.
"""

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

_MODULE = re.compile(r"^\s*module\s+(?:automatic\s+)?(\w+).*?^\s*endmodule\b", re.S | re.M)
_COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)


@dataclass(frozen=True)
class Line:
    file: Path
    number: int
    text: str


@dataclass(frozen=True)
class _Module:
    file: Path
    first_line: int
    text: str  # with comments as spaces, so that line numbers stay right
    original: str


@lru_cache(maxsize=2)
def _modules(files: tuple[str, ...]) -> dict[str, _Module]:
    modules = {}
    for file in files:
        try:
            original = Path(file).read_text(errors="replace")
        except OSError:
            continue
        text = _COMMENT.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), original)
        for match in _MODULE.finditer(text):
            first = text.count("\n", 0, match.start()) + 1
            span = slice(match.start(), match.end())
            modules[match[1]] = _Module(Path(file), first, text[span], original[span])
    return modules


def find_signal(files: list[str], top: str, name: str, limit: int = 10) -> list[Line]:
    """Lines that use the signal, also where it goes to another module. At most `limit` per module."""
    modules = _modules(tuple(files))
    *instances, signal = name.split(".")
    module = modules.get(top)
    for instance in instances:
        module = module and modules.get(_module_of(module.text, instance, modules) or "")
    if not module:
        return [line for m in modules.values() for line in _lines(m, signal, limit)]

    found, todo, seen = [], [(module, signal)], set()
    while todo:
        module, signal = todo.pop(0)
        if (module.file, module.first_line, signal) in seen:
            continue
        seen.add((module.file, module.first_line, signal))
        found += _lines(module, signal, limit)
        todo += _connections(module, signal, modules)
    return found


def _lines(module: _Module, signal: str, limit: int) -> list[Line]:
    name = rf"(?<![\w.]){re.escape(signal)}\b"
    word = re.compile(name)
    # Where it gets its value, and where it selects something, is most interesting.
    telling = re.compile(rf"{name}\s*(\[[^\]]*\]\s*)*<?=(?!=)|\[\s*{name}")
    wiring = re.compile(rf"^\s*(input|output|logic|reg|wire)\b|^\s*\.\w+\s*\(\s*{name}\s*\)")
    ranked = []
    pairs = zip(module.text.split("\n"), module.original.split("\n"))
    for offset, (text, original) in enumerate(pairs):
        if word.search(text) and not wiring.search(text):
            line = Line(module.file, module.first_line + offset, original.strip())
            ranked.append((not telling.search(text), line.number, line))
    return sorted((line for *_, line in sorted(ranked, key=lambda r: r[:2])[:limit]),
                  key=lambda line: line.number)  # fmt: skip


def _connections(module: _Module, signal: str, modules: dict[str, _Module]) -> list[tuple[_Module, str]]:
    """Modules inside this one that it's connected to, with its name there."""
    found = []
    for match in re.finditer(r"^\s*(\w+)\b[^;]*;", module.text, re.M):
        if match[1] in modules:
            for port in re.finditer(rf"\.(\w+)\s*\(\s*{re.escape(signal)}\s*\)", match[0]):
                found.append((modules[match[1]], port[1]))
    return found


def _module_of(text: str, instance: str, modules: dict[str, _Module]) -> str | None:
    """`dma_regs #(...) regs (` -> dma_regs"""
    for match in re.finditer(rf"\b{re.escape(instance)}\s*\(", text):
        before = text[: match.start()].rstrip()
        if before.endswith(")"):  # go back over the parameters
            depth = 0
            for i in range(len(before) - 1, -1, -1):
                depth += (before[i] == ")") - (before[i] == "(")
                if depth == 0:
                    before = before[:i].rstrip().removesuffix("#")
                    break
        word = re.search(r"(\w+)\s*$", before)
        if word and word[1] in modules:
            return word[1]
    return None
