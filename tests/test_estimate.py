import os
import tempfile
import unittest
from pathlib import Path

from asic_helper.estimate import STARTUP, duration, estimate


class EstimateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.runs = Path(tmp.name)
        last = "misc-reportmanufacturability"
        self.add_run("old", 100, ["yosys-synthesis", "openroad-cts", last], [1, 2, 3])
        # CTS was done twice, by continuing the run.
        self.add_run(
            "new", 200, ["yosys-synthesis", "openroad-cts", "openroad-cts", last], [10, 99, 20, 3600]
        )
        self.add_run("partial", 300, ["yosys-synthesis"], [5])

    def add_run(self, tag, mtime, steps, seconds):
        for i, (step, s) in enumerate(zip(steps, seconds), 1):
            file = self.runs / tag / f"{i:02}-{step}" / "runtime.txt"
            file.parent.mkdir(parents=True)
            file.write_text(f"{s // 3600:02}:{s % 3600 // 60:02}:{s % 60:02}.500")
            os.utime(file, (mtime, mtime))

    def check(self, from_step, to_step, seconds, tag):
        result = estimate(self.runs, from_step, to_step)
        self.assertEqual((result.seconds, result.based_on), (seconds + STARTUP, tag))

    def test_estimates(self):
        self.check(None, None, 3631.5, "new")  # the partial run is newer, but not a full run
        self.check("OpenROAD.CTS", None, 3621, "new")
        self.check(None, "OpenROAD.CTS", 31, "new")
        self.check(None, "Yosys.Synthesis", 5.5, "partial")

    def test_no_history(self):
        self.assertIsNone(estimate(self.runs, None, "OpenROAD.GlobalRouting"))
        self.assertIsNone(estimate(self.runs / "missing", None, None))

    def test_duration(self):
        self.assertEqual(duration(59.6), "1m00s")
        self.assertEqual(duration(3725), "1h02m05s")
