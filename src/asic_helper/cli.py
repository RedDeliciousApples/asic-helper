import argparse
import shutil
import signal
import sys
import time
from pathlib import Path

from . import results
from .estimate import duration
from .explanations import EXPLANATIONS
from .findings import describe, explain, find_warnings, split_harmless, wrap
from .paths import find_timing
from .plan import PlanError, Request
from .runner import LibreLaneNotFound, MessageFilter, StepFinished, StepStarted
from .text import plain
from .violations import find_violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="asic-helper", description="Run and inspect the LibreLane flow."
    )
    commands = parser.add_subparsers(dest="command", required=True)

    flow_args = argparse.ArgumentParser(add_help=False)
    flow_args.add_argument("config", type=Path, help="the design's config.json, or its directory")
    flow_args.add_argument("--tag", help="name of the run (default: RUN_<timestamp>)")
    flow_args.add_argument("--from", dest="from_step", metavar="STEP",
                           help="start at this step, continuing the run named by --tag")
    flow_args.add_argument("--to", dest="to_step", metavar="STEP",
                           help="stop after this step, e.g. Yosys.Synthesis")
    flow_args.add_argument("-c", "--set", action="append", default=[], metavar="KEY=VALUE",
                           help="override a config variable for this run (repeatable)")
    flow_args.add_argument("--overwrite", action="store_true",
                           help="delete the run named by --tag first, if it exists")

    run = commands.add_parser("run", parents=[flow_args], help="run the flow on a design")
    run.add_argument("-v", "--verbose", action="store_true",
                     help="show all of LibreLane's messages as they come")
    commands.add_parser("tui", parents=[flow_args], help="run the flow from a full-screen interface")
    report = commands.add_parser("report", help="summarize an existing run")
    report.add_argument("run_dir", type=Path)
    explain_parser = commands.add_parser("explain", help="explain warnings")
    explain_parser.add_argument("what", nargs="?", metavar="RUN_DIR or CODE",
                                help="a run, or a code like RSZ-0020 (default: list the known codes)")

    violations = commands.add_parser("violations", help="show a run's DRC and antenna violations")
    violations.add_argument("run_dir", type=Path)
    violations.add_argument("-n", "--details", type=int, metavar="N",
                            help="show everything about number N in the list")

    timing = commands.add_parser("timing", help="show a run's slowest paths, and where to look")
    timing.add_argument("run_dir", type=Path)
    timing.add_argument("-n", "--details", type=int, metavar="N",
                        help="show everything about number N in the list")

    args = parser.parse_args(argv)
    if args.command == "report":
        if not results.load_metrics(args.run_dir):
            return fail(f"no finished steps in {args.run_dir}")
        show(f"\n{results.summary(args.run_dir)}")
        return 0

    if args.command == "explain":
        return print_explanations(args.what)
    if args.command == "violations":
        return print_violations(args.run_dir, args.details)
    if args.command == "timing":
        return print_timing(args.run_dir, args.details)

    request = Request(
        args.config, args.tag, args.from_step, args.to_step, args.set, args.overwrite
    )
    try:
        if args.command == "tui":
            from .tui import run_tui  # slow to import, so only when it's needed

            return run_tui(request)
        return run_flow(request, args.verbose)
    except (PlanError, LibreLaneNotFound) as e:
        return fail(str(e))


def run_flow(request: Request, verbose: bool) -> int:
    flow, expected = request.plan()
    print(f"Config    {flow.config}\nRun       {flow.run_dir}")
    if expected:
        print(f"Estimate  {duration(expected.seconds)}, based on run {expected.based_on}\n")
    else:
        print("Estimate  none, no earlier run of this design covers these steps\n")

    # The flow isn't in our process group, so make sure it never outlives us.
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, signal.default_int_handler)

    if expected:
        flow.log(f"Estimate {duration(expected.seconds)}, based on run {expected.based_on}")
    began = time.monotonic()
    steps = 0
    messages = MessageFilter()
    try:
        for event in flow.run():
            important = messages.wants(event)
            if isinstance(event, StepStarted):
                steps += 1
                if sys.stdout.isatty():
                    print(f"  ...     {event.step}", end="", flush=True)
            elif isinstance(event, StepFinished):
                clear_line()
                print(f"{event.seconds:6.1f}s   {event.step}", flush=True)
            elif important or verbose:
                clear_line()
                print(f"{event.level.lower():>7}   {event.text}", flush=True)
    except KeyboardInterrupt:
        # A second Ctrl-C must not cut the cleanup short.
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, signal.SIG_IGN)
        clear_line()
        print("Stopping...", flush=True)
        flow.stop()
        print(f"Stopped. Finished steps are kept in {flow.run_dir}")
        return 130

    took = duration(time.monotonic() - began)
    if expected and flow.returncode == 0:
        took += f" (estimate was {duration(expected.seconds)})"
    outcome = "finished" if flow.returncode == 0 else f"FAILED (exit code {flow.returncode})"
    print(f"\nLibreLane {outcome} after {steps} steps, {took}\nLog: {flow.log_path}")
    if steps:
        if flow.returncode != 0 and (errors := results.error_summary(flow.run_dir)):
            print(f"\n{errors}")
        show(f"\n{results.summary(flow.run_dir)}")
        attention, harmless = split_harmless(find_warnings(flow.run_dir))
        if attention:
            print("\nWarnings that may need attention:\n")
            for finding in attention:
                print(f"  {finding.verdict:18}{finding.shown_code:10}{finding.title}")
        if attention or harmless:
            print(f"\n{len(harmless)} other warnings are harmless. To learn what they all mean:")
            print(f"  asic-helper explain {flow.run_dir}")
        if results.load_metrics(flow.run_dir).get("timing__setup_vio__count"):
            print(f"To see which paths are too slow: asic-helper timing {flow.run_dir}")
        if find_violations(flow.run_dir).all:
            print(f"To see where the violations are: asic-helper violations {flow.run_dir}")
    return flow.returncode or 0


def print_explanations(what: str | None) -> int:
    width = min(shutil.get_terminal_size().columns, 100)
    if what is None:
        for code, explanation in EXPLANATIONS.items():
            print(f"{code:14}{explanation.title}")
    elif Path(what).is_dir():
        run_dir = Path(what)
        if not (run_dir / "flow.log").is_file():
            return fail(f"{run_dir} is not a run directory")
        findings = find_warnings(run_dir)
        for finding in findings:
            code = f"{finding.shown_code}: " if finding.shown_code else ""
            print(f"{'─' * width}\n{code}{finding.title} ({finding.verdict})\n")
            show(f"{describe(finding, width)}\n")
        if not findings:
            print("This run has no warnings.")
    elif explanation := EXPLANATIONS.get(what.upper().replace(" ", "-")):
        show(f"{explanation.title} ({explanation.verdict})\n\n{explain(explanation, width)}")
    else:
        return fail(f"{what} is not a run directory, or a code there's an explanation for")
    return 0


def print_violations(run_dir: Path, number: int | None) -> int:
    if not (run_dir / "flow.log").is_file():
        return fail(f"{run_dir} is not a run directory")
    violations = find_violations(run_dir)
    if number is not None:
        if not 1 <= number <= len(violations.all):
            return fail(f"there is no number {number}, the list has {len(violations.all)}")
        width = min(shutil.get_terminal_size().columns, 100)
        violation = violations.all[number - 1]
        show(f"{violation.title}\n\n{wrap(violations.describe(violation), width)}")
        return 0
    print(violations.summary())
    if violations.all:
        print(f"\n{'':6}{'Layer':8}{'At (um)':20}What")
        for i, v in enumerate(violations.all, 1):
            print(f"{i:4}  {v.layer:8}{v.location:20}{v.title}")
        print(f"\nFor more about one: asic-helper violations {run_dir} -n NUMBER")
    return 0


def print_timing(run_dir: Path, number: int | None) -> int:
    if not (run_dir / "flow.log").is_file():
        return fail(f"{run_dir} is not a run directory")
    timing = find_timing(run_dir)
    if number is not None:
        if not 1 <= number <= len(timing.groups):
            return fail(f"there is no number {number}, the list has {len(timing.groups)}")
        width = min(shutil.get_terminal_size().columns, 100)
        show(wrap(timing.describe(timing.groups[number - 1]), width))
        return 0
    print(timing.summary())
    if timing.groups:
        print(f"\n{'':6}{'Slack':>9}  {'Failing':>7}  Paths from")
        for i, group in enumerate(timing.groups, 1):
            print(f"{i:4}  {group.slack:6.2f} ns  {group.failing:7}  {group.name}")
        print(f"\nFor more about one: asic-helper timing {run_dir} -n NUMBER")
    return 0


def show(text: str) -> None:
    print(plain(text, color=sys.stdout.isatty()))


def clear_line() -> None:
    if sys.stdout.isatty():
        print("\r\x1b[K", end="")


def fail(message: str) -> int:
    print(f"asic-helper: {message}", file=sys.stderr)
    return 1
