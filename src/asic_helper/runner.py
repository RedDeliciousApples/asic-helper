"""Starts LibreLane and turns its output into events.

Nothing here prints, so any front end (the CLI now, a TUI later) can use it.
"""

import os
import re
import shlex
import shutil
import signal
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path


class LibreLaneNotFound(Exception):
    pass


@dataclass
class StepStarted:
    step: str
    dir: Path  # where the step puts its logs and results


@dataclass
class StepFinished:
    """The step is over. It may have failed: see Flow.returncode."""

    step: str
    seconds: float


@dataclass
class Message:
    """Any other line of output. `level` is empty for lines before LibreLane's first log message,
    which come from nix, or from LibreLane rejecting its arguments."""

    level: str
    text: str


Event = StepStarted | StepFinished | Message

# "[12:52:05] INFO     Starting…          sequential.py:339". The time is left out if it's the same
# as the previous line's, and the source location is only on the first line of a message.
_LOG_LINE = re.compile(
    r"^(?:\[[\d:]+\])?\s*(VERBOSE|INFO|WARNING|ERROR|CRITICAL)\s+(.*?)(?:\s+\w+\.py:\d+)?$"
)
_RULE = re.compile(r"^─.*─$")
# When a flow repeats a step, the ID gets a suffix: OpenROAD.STAMidPNR-1.
_STEP_START = re.compile(r"^Running '([\w.-]+)' at '(.+)'")
# What LibreLane says between steps, or after the last one. Without this, a step's time would
# include everything up to the next step that isn't skipped.
_STEP_OVER = re.compile(r"^(Skipping step|Gating variable for step|Saving views to) ")


class MessageFilter:
    """Picks the messages worth showing. It has to see every event, in order."""

    def __init__(self) -> None:
        self._started = False
        self._in_recap = False

    def wants(self, event: Event) -> bool:
        if isinstance(event, StepStarted):
            self._started = True
        if not isinstance(event, Message):
            return False
        # Tools repeat the same warnings a lot, so wait for the recap LibreLane prints at the end.
        if event.text.startswith("The following warnings were generated"):
            self._in_recap = True
        match event.level:
            case "ERROR" | "CRITICAL":
                return True
            case "WARNING":
                return self._in_recap or not self._started
            case "":  # the only clue when LibreLane fails to start, except for nix's warnings
                return not event.text.startswith("warning: ")
        return False


def librelane_command(args: list[str]) -> list[str]:
    """Use librelane from PATH if it's there, otherwise through its nix shell."""
    if shutil.which("librelane"):
        return ["librelane", *args]

    root = Path(os.environ.get("LIBRELANE_ROOT", "~/librelane")).expanduser()
    shell_nix = root / "shell.nix"
    if not shutil.which("nix-shell") or not shell_nix.is_file():
        raise LibreLaneNotFound(
            f"librelane is not on PATH, and it can't be started with nix-shell and {shell_nix}. "
            "Set LIBRELANE_ROOT to your LibreLane checkout."
        )
    return ["nix-shell", str(shell_nix), "--run", shlex.join(["librelane", *args])]


class Flow:
    """One LibreLane run."""

    def __init__(self, config: Path, tag: str, extra_args: list[str] | None = None):
        self.config = config.resolve()
        self.run_dir = self.config.parent / "runs" / tag
        self.returncode: int | None = None
        self._process: subprocess.Popen[str] | None = None
        self._stopping = False
        self._args = [
            "--hide-progress-bar",
            "--log-level", "VERBOSE",
            "--run-tag", tag,
            *(extra_args or []),
            str(self.config),
        ]  # fmt: skip

    def run(self) -> Iterator[Event]:
        self._process = subprocess.Popen(
            librelane_command(self._args),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            # LibreLane wraps its log to the terminal width, which would split lines we parse.
            env={**os.environ, "COLUMNS": "1000", "NO_COLOR": "1"},
            # Its own process group, so stop() reaches the tools LibreLane launches too.
            start_new_session=True,
        )
        assert self._process.stdout is not None
        if self._stopping:  # stop() was called from another thread before there was a process
            self.stop()

        step, started, level = None, 0.0, ""
        with self._process.stdout as output:
            for line in output:
                line = line.rstrip()
                if not line or _RULE.match(line):
                    continue
                if match := _LOG_LINE.match(line):
                    level, text = match.groups()
                else:
                    text = line.strip()  # continues the previous message, so it keeps its level
                if start := _STEP_START.match(text):
                    now = time.monotonic()
                    if step:
                        yield StepFinished(step, now - started)
                    step, started = start[1], now
                    yield StepStarted(step, Path(start[2]).resolve())
                    continue
                if step and _STEP_OVER.match(text):
                    yield StepFinished(step, time.monotonic() - started)
                    step = None
                yield Message(level, text)

        self.returncode = self._process.wait()
        if step:
            yield StepFinished(step, time.monotonic() - started)

    def stop(self, grace: float = 3.0) -> None:
        """Interrupt the run, then kill whatever is left of it (OpenROAD ignores interrupts)."""
        self._stopping = True
        if self._process is None or self.returncode is not None:
            return
        for sig in (signal.SIGINT, signal.SIGKILL):
            try:
                os.killpg(self._process.pid, sig)
            except ProcessLookupError:
                break
            try:
                self._process.wait(grace)
            except subprocess.TimeoutExpired:
                pass
        self.returncode = self._process.wait()
