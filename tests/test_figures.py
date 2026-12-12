import json
import tempfile
import unittest
from pathlib import Path

from asic_helper.figures import figure
from asic_helper.history import Attempt, StepDir
from asic_helper.layout import draw, read_layout
from asic_helper.plan import Request
from asic_helper.session import Session
from asic_helper.stages import STAGES, slug
from fake_staged_layout import LAYOUT

REPAIR_LOG = """+ repair_timing -verbose -setup -setup_margin 1.5
    final |       0 |      15 |       13 |      0 |     1 |    +0.1% |    1.265 |        0.0 |      1 | _28181_/D
+ repair_timing -verbose -hold -setup_margin 1.5 -hold_margin 0.3
Iteration | Resized | Buffers | Cloned Gates |   Area   |   WNS   |   TNS   | Endpoint
        0 |       0 |       0 |            0 |    +0.0% |  -0.977 | -239.965 | _28071_/D
    final |       2 |      31 |            0 |   +22.2% |   {hold:.3f} |   0.000 | _27375_/D
"""


class FiguresTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.design = Path(tmp.name).resolve()
        (self.design / "config.json").write_text("{}")

    def make_run(self, tag, setup, hold, end=None):
        """A run up to the clock tree, or to the end with these (setup, hold) slacks."""
        for number, step in enumerate((s for stage in STAGES for s in stage.steps), 10):
            stage = next(i for i, s in enumerate(STAGES) if step in s.steps)
            if stage > 4 and not end:
                break
            path = self.design / "runs" / tag / f"{number}-{slug(step)}"
            path.mkdir(parents=True)
            slacks = end if stage > 4 else (setup, 0.8)  # the metric has the slow corner
            metrics = {"timing__setup__ws": slacks[0], "timing__hold__ws": slacks[1],
                       "design__instance__count__hold_buffer": 31}  # fmt: skip
            (path / "state_out.json").write_text(json.dumps({"metrics": metrics}))
            (path / "config.json").write_text(json.dumps({"DEFAULT_CORNER": "max_ss"}))
            if step == "OpenROAD.ResizerTimingPostCTS":
                (path / "openroad-resizertimingpostcts.log").write_text(REPAIR_LOG.format(hold=hold))
                cells = "".join(
                    f"    - hold{i} buf + SOURCE TIMING + PLACED ( {i} 0 ) N ;\n" for i in range(40)
                )
                (path / "a.def").write_text(LAYOUT.replace("END COMPONENTS", cells + "END COMPONENTS"))

    def test_hold_comes_from_the_log_and_the_layout(self):
        self.make_run("t", 1.26, 0.3)
        attempt = Session(Request(self.design), "t").done(STAGES[4])
        self.assertEqual(figure(attempt, "asic_helper:hold_slack"), 0.3)
        self.assertEqual(figure(attempt, "asic_helper:hold_buffers"), 40)
        self.assertEqual(figure(attempt, "asic_helper:corner"), "max_ss")

    def test_not_there(self):
        attempt = Attempt([StepDir(1, "openroad-cts", self.design)], True, True)
        for metric in ("asic_helper:hold_slack", "asic_helper:hold_buffers", "asic_helper:corner", "x"):
            self.assertIsNone(figure(attempt, metric))

    def test_comparison_with_the_end_of_an_earlier_run(self):
        self.make_run("new", 1.26, 0.3)
        session = Session(Request(self.design), "new")
        self.assertNotIn("HOW MUCH", session.describe(4))
        self.make_run("old", 0.09, 0.1, end=(-1.37, -0.07))
        text = session.describe(4)
        self.assertIn("In run old:\nSetup: from 0.09 ns after this stage to -1.37 ns at the end.", text)
        self.assertIn("The same change now would give -0.20 ns.", text)
        self.assertIn("The same change now would give 0.13 ns.", text)
        self.assertNotIn("would give", Session(Request(self.design), "old").describe(4))

    def test_last_level_of_the_clock_tree_is_not_drawn(self):
        path = self.design / "a.def"
        leaves = "".join(f"    - clkbuf_leaf_{i}_clk b + PLACED ( {i}000 20000 ) N ;\n" for i in range(50))
        path.write_text(LAYOUT.replace("END COMPONENTS", leaves + "END COMPONENTS"))
        picture = draw(read_layout(path), clock=True)
        grid, legend = picture.rsplit("\n", 1)
        self.assertEqual(grid.count("C"), 1)
        self.assertIn("not shown: 50", legend)
