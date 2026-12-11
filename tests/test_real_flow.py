"""Runs the real flow on two examples, to notice when LibreLane or the tools change their output."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from asic_helper import results
from asic_helper.estimate import estimate
from asic_helper.explanations import ANTENNA, DRC_KINDS, EXPLANATIONS
from asic_helper.findings import find_warnings
from asic_helper.runner import Flow, StepFinished, StepStarted
from asic_helper.violations import find_violations

EXAMPLES = Path(__file__).parent.parent / "examples"


@unittest.skipUnless(os.environ.get("REAL_FLOW") == "1", "takes minutes, set REAL_FLOW=1 to run")
class RealFlowTest(unittest.TestCase):
    def flow(self, tmp, example):
        designs = Path(tmp).resolve() / "examples"
        shutil.copytree(
            EXAMPLES, designs, ignore=shutil.ignore_patterns("runs", "asic-helper-logs")
        )
        flow = Flow(designs / example / "config.json", "t")
        self.addCleanup(flow.stop)
        return flow

    def test_violations(self):
        with tempfile.TemporaryDirectory() as tmp:
            flow = self.flow(tmp, "broken_mac")
            list(flow.run())
            self.assertEqual(flow.returncode, 2)
            violations = find_violations(flow.run_dir)
            metrics = results.load_metrics(flow.run_dir)
            # We find as many as LibreLane counts.
            self.assertEqual(violations.counts["Router"], metrics["route__drc_errors"])
            self.assertEqual(violations.counts["Magic"], metrics["magic__drc_error__count"])
            self.assertEqual(violations.counts["KLayout"], metrics["klayout__drc_error__count"])
            nets = {a.net for a in violations.antennas}
            self.assertEqual(len(nets), metrics["route__antenna_violation__count"])
            self.assertTrue(all(violations.counts.values()), violations.counts)
            self.assertTrue(all(a.position for a in violations.antennas))
            self.assertEqual(violations.spots[0].kind, "short")
            self.assertEqual([s.evidence() for s in violations.spots if s.kind == "other"], [])
            self.assertEqual([f.text for f in find_warnings(flow.run_dir) if not f.explanation], [])

    def test_counter(self):
        with tempfile.TemporaryDirectory() as tmp:
            flow = self.flow(tmp, "counter")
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

            # Its warnings are all explained, and the settings we recommend exist.
            findings = find_warnings(flow.run_dir)
            self.assertIn("RSZ-0020", [f.code for f in findings])
            self.assertEqual([f.text for f in findings if not f.explanation], [])
            config = json.loads((flow.run_dir / "resolved.json").read_text())
            explanations = [*EXPLANATIONS.values(), *DRC_KINDS.values(), ANTENNA]
            settings = {s for e in explanations for s in e.settings}
            self.assertEqual(settings - config.keys(), set())

            self.assertIsNotNone(estimate(flow.run_dir.parent, None, None))
