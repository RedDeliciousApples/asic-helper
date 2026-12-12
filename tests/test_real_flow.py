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
from asic_helper.figures import figure
from asic_helper.history import all_steps, current_steps
from asic_helper.layout import read_layout
from asic_helper.paths import find_timing, read_hops
from asic_helper.plan import Request
from asic_helper.runner import Flow, StepFinished, StepStarted
from asic_helper.session import Session
from asic_helper.stages import POSITIONS, STAGES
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

    def test_redo_the_power_grid(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = Session(Request(self.flow(tmp, "counter").config), "t")

            def run(first, last, changes=None):
                flow, _ = session.start(first, last, changes)
                self.addCleanup(flow.stop)
                list(flow.run())
                session.ended(any_steps=True)
                self.assertEqual(flow.returncode, 0)

            def straps():
                layout = session.done(STAGES[2]).file("*.def")
                return sum(layer == "met4" for _, layer, _, _ in read_layout(layout).straps)

            run(0, 2)
            before = straps()
            run(2, 2, {"PDN_VPITCH": "20", "PDN_VOFFSET": "5"})
            self.assertGreater(straps(), before)
            run(3, 4)
            self.assertEqual(session.next_stage(), 5)
            # The clock tree was built on the new grid.
            layout = read_layout(session.done(STAGES[4]).file("*.def"))
            self.assertEqual(sum(s[1] == "met4" for s in layout.straps), straps())
            self.assertTrue(any(name.startswith("clkbuf_") for name, *_ in layout.cells))

            # We know all steps, and which order they're in.
            self.assertEqual({s.slug for s in all_steps(session.run_dir)} - POSITIONS.keys(), set())
            positions = [POSITIONS[s.slug] for s in current_steps(session.run_dir)]
            self.assertEqual(positions, sorted(set(positions)))
            # Every number that a stage shows is there.
            for stage in STAGES[:5]:
                metrics = session.done(stage).metrics
                ours = [m for _, m, _ in stage.figures if m.startswith("asic_helper:")]
                missing = [m for _, m, _ in stage.figures if m not in metrics and m not in ours]
                self.assertEqual(missing, [])
                for metric in ours:
                    self.assertIsNotNone(figure(session.done(stage), metric), metric)

            # LibreLane takes every setting the way the form shows it, and it stays the same.
            before = results.load_config(session.run_dir)
            shown = {}
            for stage in STAGES:
                shown.update({k: v for k, v in session.values(stage).items() if v})
            run(1, 1, shown)
            after = results.load_config(session.run_dir)
            self.assertEqual({k: after[k] for k in shown}, {k: before[k] for k in shown})
            run(1, 1, {"DIE_AREA": "[0, 0, 120, 110]", "CORE_AREA": "[10, 10, 110, 100]"})
            layout = read_layout(session.done(STAGES[1]).file("*.def"))
            self.assertEqual(layout.die, (0, 0, 120, 110))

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
            figures = {m for stage in STAGES for _, m, _ in stage.figures if ":" not in m}
            self.assertEqual(figures - metrics.keys(), set())
            self.assertEqual({s.slug for s in all_steps(flow.run_dir)} - POSITIONS.keys(), set())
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
            settings |= {s.name for stage in STAGES for s in stage.settings}
            self.assertEqual(settings - config.keys(), set())

            # The slowest paths of a counter start at its bits, or at an input.
            timing = find_timing(flow.run_dir)
            self.assertEqual(timing.analysis, "openroad-stapostpnr")
            self.assertLessEqual({g.name for g in timing.groups}, {"count", "enable", "clear", "reset_n"})
            self.assertAlmostEqual(timing.groups[0].slack, metrics["timing__setup__ws"], places=3)
            count = next(g for g in timing.groups if g.name == "count")
            hops, launch = read_hops(count.paths[0])
            self.assertGreater(launch, 0)
            self.assertGreater(len(hops), 1)
            self.assertIn("count <= count + 8'd1;", timing.describe(count))

            self.assertIsNotNone(estimate(flow.run_dir.parent, None, None))
