# Practice: make it meet timing

`src/scorer.sv` works, but it's too slow for its 50 MHz clock in the slow corner. Find out why, and change
the RTL until all setup paths pass. There's more than one thing to find, and a fix can reveal the next.

```sh
./check.sh                                                 # simulate it: seconds
uv run asic-helper tui examples/practice --tag try1        # run the flow: about 5 minutes
uv run asic-helper timing examples/practice/runs/try1      # or look at the paths here
```

## Rules

- Only change `src/scorer.sv`. The ports stay the same.
- It has to calculate the same, and samples can still come every cycle. `./check.sh` checks that.
- `busy` and `done` may come up to 16 cycles later than now, so you can use extra cycles.
- The clock, the constraints and the settings stay as they are. They could hide the problem.

You're done when `./check.sh` says PASS, and the Timing tab says that all setup paths meet timing after the
Finish stage. Over 3 ns of slack is possible. Slew and cap violations aren't part of this.

Use a new `--tag` for each try, so you can see what each change did.

The [solution](solution/README.md) has what was wrong, and one way to fix it.
