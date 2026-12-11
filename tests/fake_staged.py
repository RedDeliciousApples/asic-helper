"""A fake librelane that does the steps from --from to --to, like the real one, but instantly."""

import json
import os
import shutil
import sys
from pathlib import Path

from asic_helper.stages import POSITIONS, STAGES, slug
from fake_staged_layout import LAYOUT


def main():
    args = sys.argv[1:]
    design = Path(args[-1]).parent

    def values(option):
        return [args[i + 1] for i, arg in enumerate(args) if arg == option]

    with (design / "calls").open("a") as calls:
        calls.write(" ".join(args) + "\n")
    run_dir = design / "runs" / values("--run-tag")[0]
    config = {s.name: 1 for stage in STAGES for s in stage.settings}
    config.update(item.split("=", 1) for item in values("-c"))
    if "bad" in config.values() or any(str(v).startswith("[") for v in config.values()):
        print("[12:00:00] ERROR    Value provided is invalid: 'bad'      __main__.py:150")
        return 1
    if "--overwrite" in args:
        shutil.rmtree(run_dir, ignore_errors=True)
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "resolved.json").write_text(json.dumps(config))

    state = json.loads(Path(values("--with-initial-state")[0]).read_text()) if "--from" in args else {}
    steps = [step for stage in STAGES for step in stage.steps]
    first = POSITIONS[slug(values("--from")[0])] if "--from" in args else 0
    last = POSITIONS[slug(values("--to")[0])] if "--to" in args else len(steps) - 1
    number = max([int(d.name.split("-")[0]) for d in run_dir.glob("[0-9]*-*/")], default=0)
    for step in steps[first : last + 1]:
        number += 1
        path = run_dir / f"{number:02}-{slug(step)}"
        path.mkdir()
        print(f"[12:00:00] VERBOSE  Running '{step}' at '{path}'…      step.py:1141", flush=True)
        if step == os.environ.get("FAIL_AT"):
            print("           ERROR    It went wrong.                __main__.py:180")
            return 2
        (path / "state_in.json").write_text(json.dumps(state))
        # So tests can see which steps a result is based on.
        state = {"steps": [*state.get("steps", []), path.name],
                 "metrics": {"clock__skew__worst_setup": number}}  # fmt: skip
        (path / "state_out.json").write_text(json.dumps(state))
        (path / "config.json").write_text(json.dumps(config))
        (path / "runtime.txt").write_text("00:00:01.000")
        (path / "a.def").write_text(LAYOUT)
    return 0


sys.exit(main())
