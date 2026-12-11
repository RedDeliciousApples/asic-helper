import argparse
import signal
import sys
import time
from datetime import datetime
from pathlib import Path

from . import results
from .estimate import estimate
from .runner import Flow, LibreLaneNotFound, Message, StepFinished, StepStarted


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="asic-helper", description="Run and inspect the LibreLane flow."
    )
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="run the flow on a design")
    run.add_argument("config", type=Path, help="the design's config.json, or its directory")
    run.add_argument("--tag", help="name of the run (default: RUN_<timestamp>)")
    run.add_argument("--from", dest="from_step", metavar="STEP",
                     help="start at this step, continuing the run named by --tag")
    run.add_argument("--to", dest="to_step", metavar="STEP",
                     help="stop after this step, e.g. Yosys.Synthesis")
    run.add_argument("-c", "--set", action="append", default=[], metavar="KEY=VALUE",
                     help="override a config variable for this run (repeatable)")
    run.add_argument("--overwrite", action="store_true",
                     help="delete the run named by --tag first, if it exists")
    run.add_argument("-v", "--verbose", action="store_true",
                     help="show all of LibreLane's messages as they come")

    report = commands.add_parser("report", help="summarize an existing run")
    report.add_argument("run_dir", type=Path)

    args = parser.parse_args(argv)
    if args.command == "report":
        if not results.load_metrics(args.run_dir):
            return fail(f"no finished steps in {args.run_dir}")
        print_summary(args.run_dir)
        return 0
    return run_flow(args)


def run_flow(args: argparse.Namespace) -> int:
    config = args.config / "config.json" if args.config.is_dir() else args.config
    if not config.is_file():
        return fail(f"{config} does not exist")
    if args.from_step and not args.tag:
        return fail("--from needs --tag, to know which run to continue")
    if args.from_step and args.overwrite:
        return fail("--from continues a run, so it can't be used with --overwrite")

    extra = []
    if args.from_step:
        extra += ["--from", args.from_step]
    if args.to_step:
        extra += ["--to", args.to_step]
    if args.overwrite:
        extra += ["--overwrite"]
    for override in args.set:
        extra += ["-c", override]

    flow = Flow(config, args.tag or datetime.now().strftime("RUN_%Y-%m-%d_%H-%M-%S"), extra)
    if args.from_step and not flow.run_dir.is_dir():
        return fail(f"there is no run to continue at {flow.run_dir}")
    if flow.run_dir.exists() and not (args.from_step or args.overwrite):
        return fail(f"{flow.run_dir} already exists: use --from, --overwrite or another --tag")

    # Before starting, because --overwrite may delete the run this is based on.
    expected = estimate(flow.run_dir.parent, args.from_step, args.to_step)
    print(f"Config    {flow.config}\nRun       {flow.run_dir}")
    if expected:
        print(f"Estimate  {duration(expected.seconds)}, based on run {expected.based_on}\n")
    else:
        print("Estimate  none, no earlier run of this design covers these steps\n")

    # The flow isn't in our process group, so make sure it never outlives us.
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, signal.default_int_handler)

    began = time.monotonic()
    steps = 0
    in_recap = False
    try:
        for event in flow.run():
            match event:
                case StepStarted(step):
                    steps += 1
                    if sys.stdout.isatty():
                        print(f"  ...     {step}", end="", flush=True)
                case StepFinished(step, seconds):
                    clear_line()
                    print(f"{seconds:6.1f}s   {step}", flush=True)
                case Message(level, text):
                    # Tools repeat the same warnings a lot, so wait for the recap LibreLane prints
                    # at the end. Lines without a level are the only clue when it fails to start.
                    if text.startswith("The following warnings were generated"):
                        in_recap = True
                    if (
                        args.verbose
                        or level in ("ERROR", "CRITICAL")
                        or (level == "WARNING" and (in_recap or steps == 0))
                        or (not level and not text.startswith("warning: "))
                    ):
                        clear_line()
                        print(f"{level.lower():>7}   {text}", flush=True)
    except LibreLaneNotFound as e:
        return fail(str(e))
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
    print(f"\nLibreLane {outcome} after {steps} steps, {took}")
    if steps and flow.returncode != 0:
        for log, lines in results.tool_errors(flow.run_dir).items():
            print(f"\n{log}")
            for line in lines[:10]:
                print(f"  {line}")
            if len(lines) > 10:
                print(f"  ... and {len(lines) - 10} more")
    if steps:
        print_summary(flow.run_dir)
    return flow.returncode or 0


def print_summary(run_dir: Path) -> None:
    metrics = results.load_metrics(run_dir)
    print()
    for label, metric in results.CHECKS:
        value = metrics.get(metric)
        if value is None:
            status = "not checked"
        elif value == 0:
            status = "ok"
        else:
            corners = results.failing_corners(metrics, metric)
            status = f"{value}  <-- {', '.join(corners)}".rstrip()
        print(f"  {label:22}{status}")

    print()
    for label, metric, fmt in [
        ("Worst setup slack", "timing__setup__ws", "{:.3f} ns"),
        ("Worst hold slack", "timing__hold__ws", "{:.3f} ns"),
        ("Die area", "design__die__area", "{:.0f} um^2"),
        ("Std cell area", "design__instance__area__stdcell", "{:.0f} um^2"),
        ("Total power", "power__total", "{:.3g} W"),
    ]:
        if (value := metrics.get(metric)) is not None:
            print(f"  {label:22}{fmt.format(value)}")
    if gds := results.find_gds(run_dir):
        print(f"  {'GDS':22}{gds}")


def duration(seconds: float) -> str:
    minutes, secs = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02}m{secs:02}s" if hours else f"{minutes}m{secs:02}s"


def clear_line() -> None:
    if sys.stdout.isatty():
        print("\r\x1b[K", end="")


def fail(message: str) -> int:
    print(f"asic-helper: {message}", file=sys.stderr)
    return 1
