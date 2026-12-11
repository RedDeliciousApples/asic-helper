"""Runs the real flow on the counter example, to notice when LibreLane changes its output."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path

from asic_helper import results
from asic_helper.estimate import estimate
from asic_helper.runner import Flow, StepFinished, StepStarted

COUNTER = Path(__file__).parent.parent / "examples" / "counter"


@unittest.skipUnless(os.environ.get("REAL_FLOW") == "1", "takes a minute, set REAL_FLOW=1 to run")
class RealFlowTest(unittest.TestCase):
    def test_counter(self):
        with tempfile.TemporaryDirectory() as tmp:
            design = Path(tmp).resolve() / "counter"
            shutil.copytree(COUNTER, design, ignore=shutil.ignore_patterns("runs"))
            flow = Flow(design / "config.json", "t")
            self.addCleanup(flow.stop)
            events = list(flow.run())
            self.assertEqual(flow.returncode, 0)

            started = [e for e in events if isinstance(e, StepStarted)]
            finished = [e.step for e in events if isinstance(e, StepFinished)]
            self.assertEqual([e.step for e in started], finished)
            # Every step in the run directory was reported. Steps inside other steps may be too.
            on_disk = set(flow.run_dir.glob("[0-9]*-*/"))
            self.assertGreater(len(on_disk), 50)
            self.assertEqual(on_disk - {e.dir for e in started}, set())

            metrics = results.load_metrics(flow.run_dir)
            self.assertEqual({name: metrics.get(m) for name, m in results.CHECKS},
                             {name: 0 for name, _ in results.CHECKS})
            self.assertTrue(results.find_gds(flow.run_dir))
            self.assertEqual(results.error_summary(flow.run_dir), "")
            self.assertIsNotNone(estimate(flow.run_dir.parent, None, None))
