"""Checks what the user asked to run, before anything starts."""

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .estimate import Estimate, estimate
from .runner import Flow


class PlanError(Exception):
    pass


def format_value(value: object) -> str:
    """As LibreLane wants it after -c. Lists are without brackets there: 0 0 100 100."""
    if value is None:
        return ""
    if isinstance(value, list) and not any(isinstance(item, (list, dict)) for item in value):
        items = [format_value(item) for item in value]
        return (", " if any(" " in item for item in items) else " ").join(items)
    return value if isinstance(value, str) else json.dumps(value)


def clean_value(text: str) -> str:
    """Someone may well write a list as in the config file: [0, 0, 100, 100]."""
    text = text.strip()
    if text[:1] + text[-1:] not in ("[]", "()") or any(c in text[1:-1] for c in "[](){}"):
        return text
    items = [item.strip().strip("\"'") for item in re.split(r"[,\s]\s*", text[1:-1].strip())]
    if '"' in text:  # strings can have spaces
        items = [item.strip().strip("\"'") for item in text[1:-1].split(",")]
    return format_value([item for item in items if item])


@dataclass
class Request:
    """What to run, as given on the command line."""

    config: Path  # or the directory it's in
    tag: str | None = None
    from_step: str | None = None
    to_step: str | None = None
    overrides: list[str] = field(default_factory=list)
    overwrite: bool = False

    @property
    def config_file(self) -> Path:
        return self.config / "config.json" if self.config.is_dir() else self.config

    @property
    def existing_run(self) -> Path | None:
        """The run named by the tag, if it's there and isn't going to be overwritten."""
        if not self.tag or self.overwrite:
            return None
        run_dir = self.config_file.resolve().parent / "runs" / self.tag
        return run_dir if run_dir.is_dir() else None

    def plan(self) -> tuple[Flow, Estimate | None]:
        """Raises PlanError if this can't be run."""
        config = self.config_file
        if not config.is_file():
            raise PlanError(f"{config} does not exist")
        if self.from_step and not self.tag:
            raise PlanError("--from needs --tag, to know which run to continue")
        if self.from_step and self.overwrite:
            raise PlanError("--from continues a run, so it can't be used with --overwrite")

        args = []
        if self.from_step:
            args += ["--from", self.from_step]
        if self.to_step:
            args += ["--to", self.to_step]
        if self.overwrite:
            args += ["--overwrite"]
        for override in self.overrides:
            name, equals, value = override.partition("=")
            args += ["-c", f"{name}{equals}{clean_value(value)}"]

        tag = self.tag or datetime.now().strftime("RUN_%Y-%m-%d_%H-%M-%S")
        flow = Flow(config, tag, args)
        if self.from_step and not flow.run_dir.is_dir():
            raise PlanError(f"there is no run to continue at {flow.run_dir}")
        if flow.run_dir.exists() and not (self.from_step or self.overwrite):
            raise PlanError(
                f"{flow.run_dir} already exists: use --from, --overwrite or another --tag"
            )
        # Now rather than later, because --overwrite may delete the run this is based on.
        return flow, estimate(flow.run_dir.parent, self.from_step, self.to_step)
