# asic-helper

A terminal front end for the [LibreLane](https://github.com/librelane/librelane) RTL-to-GDSII flow.
The goal is an interactive TUI for floorplanning, power distribution, CTS, and fixing DRC and antenna
violations. For now it runs the flow, shows its progress, and summarizes the results.

## Usage

Needs Python 3.10+, [uv](https://docs.astral.sh/uv/), and LibreLane 3. If `librelane` isn't on `PATH`,
it's started with `nix-shell` from `~/librelane`, or from `$LIBRELANE_ROOT` if that's set.

```sh
uv run asic-helper tui examples/dma_fifo                  # full-screen interface
uv run asic-helper run examples/dma_fifo                  # the same flow, as plain output
uv run asic-helper report examples/dma_fifo/runs/<tag>    # show a run's summary again
```

In the TUI, `r` runs the flow and `s` stops it. Select a step with the arrow keys and press enter to see
its log, also while it's running. `1`, `2` and `3` switch between messages, the log, and results.
`tui` takes the same options as `run`.

A design is a directory with a LibreLane `config.json`, which points to the RTL and the `.sdc`.
Results go to `runs/<tag>/` next to the config, including LibreLane's and the tools' logs. Everything
LibreLane printed, and what asic-helper did, is in `asic-helper-logs/<tag>.log`. That's also where to
look if LibreLane didn't start or the TUI crashed.

To stop partway, look around, and continue:

```sh
uv run asic-helper run examples/dma_fifo --tag try1 --to OpenROAD.GeneratePDN
uv run asic-helper run examples/dma_fifo --tag try1 --from OpenROAD.GlobalPlacementSkipIO
```

To try a setting without editing the config: `--set FP_CORE_UTIL=50`.

Before it starts, a run shows how long it should take. That's the sum of its steps' times in the
latest run in `runs/` that did all of them, so it also works with `--from` and `--to`. It doesn't
account for changes to the RTL or config since then, and there's no estimate for a design's first run.

The exit code is LibreLane's. By default LibreLane only fails on timing violations in the typical
corner, so a run can exit with 0 and still have violations. The summary shows them for all corners.

## Examples

All four get through the flow on sky130A at 50 MHz with no violations.

| Design | What it's good for |
| --- | --- |
| `counter` | Fastest run. The die is tiny, so the config sets its size and a tighter power grid. |
| `uart_tx` | Small state machine. |
| `mac` | Multiply-accumulate with little setup slack (about 0.5 ns). Raise the clock to see violations. |
| `dma_fifo` | 512 flops of storage, so it has the biggest clock tree. |

The clock period is in both `config.json` and `constraints.sdc`. The `.sdc` is the one timing is
checked against, so `--set CLOCK_PERIOD=...` isn't enough to change it.

## Code

- `plan.py` checks what the user asked to run.
- `runner.py` starts LibreLane and yields events.
- `results.py` reads metrics and errors from a run directory.
- `estimate.py` predicts how long a run will take.
- `cli.py` is the command line, and `tui.py` is the full-screen interface.

## Tests

```sh
uv run python -m unittest discover tests              # seconds, uses a fake LibreLane
REAL_FLOW=1 uv run python -m unittest discover tests  # also runs the counter through the real flow
```
