# asic-helper

A terminal front end for the [LibreLane](https://github.com/librelane/librelane) RTL-to-GDSII flow.
It runs the flow in one go or stage by stage, so you can look at the floorplan, power grid, placement or
clock tree, change settings, and do only that stage again. It also explains warnings, and shows where DRC
and antenna violations are.

## Usage

Needs Python 3.10+, [uv](https://docs.astral.sh/uv/), and LibreLane 3. If `librelane` isn't on `PATH`,
it's started with `nix-shell` from `~/librelane`, or from `$LIBRELANE_ROOT` if that's set.

```sh
uv run asic-helper tui examples/dma_fifo                  # full-screen interface
uv run asic-helper run examples/dma_fifo                  # the same flow, as plain output
uv run asic-helper report examples/dma_fifo/runs/<tag>    # show a run's summary again
```

In the TUI, `r` runs the whole flow and `s` stops it. Select a step with the arrow keys and press enter to see
its log, also while it's running. The left and right arrow keys, or `1` to `7`, switch
between messages, the log, results, warnings, violations, stages
and timing.
To copy text, select it with the mouse and press Ctrl+C, or press `y` to copy
everything in the tab. On Linux, this needs `wl-clipboard` (Wayland) or `xclip` (X11), unless the
terminal supports copying by apps. To select the way your terminal does, hold Shift.
`tui` takes the same options as `run`.

A design is a directory with a LibreLane `config.json`, which points to the RTL and the `.sdc`.
Results go to `runs/<tag>/` next to the config, including LibreLane's and the tools' logs. Everything
LibreLane printed, and what asic-helper did, is in `asic-helper-logs/<tag>.log`. That's also where to
look if LibreLane didn't start or the TUI crashed.

To stop partway and continue without the TUI:

```sh
uv run asic-helper run examples/dma_fifo --tag try1 --to OpenROAD.GeneratePDN
uv run asic-helper run examples/dma_fifo --tag try1 --from OpenROAD.GlobalPlacementSkipIO
```

To try a setting without editing the config: `--set FP_CORE_UTIL=50`.

Before it starts, a run shows how long it should take. That's the sum of its steps' times in the
latest run in `runs/` that did all of them, so it also works with `--from` and `--to`. It doesn't
account for changes to the RTL or config since then, and there's no estimate for a design's first run.

## Stage by stage

In the TUI, `n` runs the next stage and then pauses: synthesis, floorplan, power grid, placement, clock
tree, routing, finish. The Stages tab shows the numbers that matter for it, what to look at, a map of the
layout, and its settings.

- `e` or enter: change the settings of the selected stage, and do it again. It starts from the result of
  the stage before. The numbers of the last tries are shown next to each other, with what was different.
- `n`: the next stage. After a stage is done again, the later ones are outdated, so they're next.
- `c`: run the rest without pausing.

Changed settings stay with the run, in `runs/<tag>/asic-helper.json`. Your config file isn't changed, so
copy the ones you want to keep. `r` starts a new run without them.

To open a run you did earlier: `uv run asic-helper tui <design> --tag <tag>`. This works for runs of
LibreLane's Classic flow.

## Warnings, explained

```sh
uv run asic-helper explain examples/dma_fifo/runs/<tag>  # every warning in a run
uv run asic-helper explain DRT-0349                      # one code
uv run asic-helper explain                               # the codes it knows
```

This shows each warning as the tool gave it, what it means, whether it matters, and what to do about
it. The TUI has the same in its Warnings tab (`4`). For some it also looks at the run: whether floating
nets are only power and ground, and which lint warnings are about your own RTL.

## Violations

```sh
uv run asic-helper violations examples/broken_mac/runs/<tag>       # where they are
uv run asic-helper violations examples/broken_mac/runs/<tag> -n 1  # everything about the first one
```

The router, Magic and KLayout all check the layout, and report one problem in many small pieces. This
merges what's close together on a layer into one place, with its location, the nets and what each tool
says. Antenna violations are listed by pin. The TUI has the same in its Violations tab (`5`).

## Timing

```sh
uv run asic-helper timing <design>/runs/<tag>       # where the slowest paths start
uv run asic-helper timing <design>/runs/<tag> -n 1  # where the time goes, what to try, and the RTL
```

The timing reports have thousands of paths, but they often start at a few registers. This groups them
by that, from the corner with the worst setup slack. For each group it shows where the time of the worst
path goes, how the group did in earlier stages, and the lines in the RTL that use the register. The TUI
has the same in its Timing tab (`7`). Hold isn't included.

## Exit code

The exit code is LibreLane's. By default LibreLane only fails on timing violations in the typical
corner, so a run can exit with 0 and still have violations. The summary shows them for all corners.

## Examples

The first four get through the flow on sky130A at 50 MHz with no violations.

| Design | What it's good for |
| --- | --- |
| `counter` | Fastest run. The die is tiny, so the config sets its size and a tighter power grid. |
| `uart_tx` | Small state machine. |
| `mac` | Multiply-accumulate with little setup slack (about 0.5 ns). Raise the clock to see violations. |
| `dma_fifo` | 512 flops of storage, so it has the biggest clock tree. |
| `broken_mac` | `mac` with a config that makes it fail: shorts, spacing and antenna violations. |
| `practice` | An exercise: too slow for its clock, until you fix the RTL. See its README. |

The clock period is in both `config.json` and `constraints.sdc`. The `.sdc` is the one timing is
checked against, so `--set CLOCK_PERIOD=...` isn't enough to change it.

## Code

- `plan.py` checks what the user asked to run.
- `runner.py` starts LibreLane and yields events.
- `results.py` reads metrics and errors from a run directory.
- `findings.py` finds a run's warnings, and `explanations.py` says what they mean.
- `session.py` runs a flow stage by stage. `stages.py` has the stages and their settings, `history.py`
  works out which steps still count after doing one again, and `layout.py` draws the map.
- `paths.py` groups the slowest paths and says where to look, and `rtl.py` finds a register in the RTL.
  `timing.py` looks at the worst path before nets have their buffers.
- `violations.py` finds DRC and antenna violations.
- `estimate.py` predicts how long a run will take.
- `cli.py` is the command line, and `tui.py` is the full-screen interface.

## Tests

```sh
uv run python tests/run.py       # fast, about a second: everything but the TUI
uv run python tests/run.py all   # also the TUI, about half a minute
uv run python tests/run.py real  # also the actual LibreLane, about 4 minutes
```

The first two use a fake LibreLane. Use `real` after updating LibreLane, or changing how it's run.
