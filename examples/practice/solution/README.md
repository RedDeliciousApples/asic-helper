# Solution

**Spoilers.** Try it yourself first: see the [exercise](../README.md).

In the original, the worst setup slack after the Finish stage was -1.72 ns, with 54 failing paths. They
started at two registers, `profile` and `length`. With these changes it's +3.55 ns.

## 1. `profile`: too much after selecting

`profile` selects a gain, which is multiplied with the sample. The product is then compared with the limit,
which `profile` also selects, and added to the total. All of that is in one cycle.

- **Do it earlier.** `profile` doesn't change during a measurement, so the gain and the limit can be copied
  into registers at the start. Nothing has to be selected for each sample.
- **Pipeline it.** The product goes into a register, `points`. The comparison and the addition are in the
  next cycle. `valid` and the last-sample flag are delayed with it, as `valid2` and `last2`. Samples can
  still come every cycle, and `done` is a cycle later.

## 2. `length`: a harder question than needed

`count == length - 1` is a 32-bit subtraction and a comparison, and the result then chooses what to add to
the total. Pipelining alone isn't enough: the slack was still -0.38 ns.

- **Ask an easier question.** `remaining` counts down, so the last sample is when it's 1. That's only a
  comparison with a constant, and the result goes into a register.

## 3. The start: a problem that the fix made

With `remaining <= start_length - 1` and the selection of the gain at the start, the worst path began at the
`start` input, at -0.25 ns. An input already arrives 4 ns into the cycle, and `start` goes to many cells.

- **Give it a cycle.** The inputs go into registers first. `busy` is a cycle later.
- **Leave out the subtraction.** Only registering the inputs made it -0.57 ns. Loading `length` itself and
  comparing with 1 instead of 0 removes the subtraction at the start.

## Try it

```sh
examples/practice/check.sh solution/scorer.sv
```

To run it through the flow, copy it over `src/scorer.sv` and use a new `--tag`.
