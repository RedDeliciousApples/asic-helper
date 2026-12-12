import json
import os
import unittest
from pathlib import Path

from asic_helper.history import attempts, current_steps
from asic_helper.layout import draw, read_layout
from asic_helper.plan import PlanError, Request, clean_value, format_value
from asic_helper.session import Session
from asic_helper.stages import STAGES
from fake import FakeDesign
from fake_staged_layout import LAYOUT

SYNTHESIS, FLOORPLAN, POWER, PLACEMENT, CLOCK, ROUTING, FINISH = range(7)


class SessionTest(FakeDesign, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.use_staged_librelane()
        self.session = Session(Request(self.design, overrides=["GRT_ADJUSTMENT=0.2"]), "t")

    def run_stages(self, first, last, changes=None, session=None):
        session = session or self.session
        flow, _ = session.start(first, last, changes)
        steps = [e for e in flow.run() if type(e).__name__ == "StepStarted"]
        session.ended(any_steps=bool(steps))
        return flow

    def statuses(self):
        return [self.session.status(i) for i in range(len(STAGES))]

    def basis(self):
        """The steps that the newest result is based on."""
        return json.loads(current_steps(self.session.run_dir)[-1].state.read_text())["steps"]

    def test_stage_by_stage(self):
        self.assertEqual(self.session.next_stage(), SYNTHESIS)
        with self.assertRaises(PlanError):
            self.session.start(POWER, POWER)
        for stage in (SYNTHESIS, FLOORPLAN):
            self.assertEqual(self.run_stages(stage, stage).returncode, 0)
        self.assertEqual(self.statuses(), ["done", "done", "next", "-", "-", "-", "-"])
        self.run_stages(POWER, FINISH)
        self.assertEqual(set(self.statuses()), {"done"})
        self.assertIsNone(self.session.next_stage())

    def test_redo_starts_from_before_the_stage_and_outdates_the_rest(self):
        self.run_stages(SYNTHESIS, CLOCK)
        before = self.basis()
        self.run_stages(POWER, POWER, {"PDN_VPITCH": "50"})
        self.assertEqual(
            self.statuses(), ["done", "done", "done", "next", "outdated", "-", "-"]
        )
        basis = self.basis()
        kept = len(STAGES[SYNTHESIS].steps) + len(STAGES[FLOORPLAN].steps)
        self.assertEqual(basis[:kept], before[:kept])
        self.assertEqual(len(basis), kept + len(STAGES[POWER].steps))
        self.assertFalse(set(basis[kept:]) & set(before))

        # The change, and what came from the command line, also apply to later stages.
        self.run_stages(PLACEMENT, PLACEMENT)
        last_call = (self.design / "calls").read_text().splitlines()[-1]
        self.assertIn("-c GRT_ADJUSTMENT=0.2 -c PDN_VPITCH=50", last_call)

        old, new = attempts(self.session.run_dir, STAGES[POWER])
        self.assertEqual((old.current, new.current), (False, True))
        text = self.session.describe(POWER)
        self.assertRegex(text, r"Result\n +try 1 +latest")
        self.assertRegex(text, r"PDN_VPITCH +1 +50\n")

    def test_redo_the_first_stage(self):
        self.run_stages(SYNTHESIS, FLOORPLAN)
        self.run_stages(SYNTHESIS, SYNTHESIS)
        self.assertEqual(self.statuses()[:2], ["done", "next"])
        self.assertEqual(len(self.basis()), len(STAGES[SYNTHESIS].steps))

    def test_reopen(self):
        self.run_stages(SYNTHESIS, SYNTHESIS)
        self.run_stages(FLOORPLAN, FLOORPLAN, {"FP_CORE_UTIL": "30"})
        again = Session(Request(self.design, tag="t"), "t")
        self.assertEqual(again.next_stage(), POWER)
        self.assertEqual(again.overrides, {"GRT_ADJUSTMENT": "0.2", "FP_CORE_UTIL": "30"})
        self.assertEqual(again.values(STAGES[FLOORPLAN])["FP_CORE_UTIL"], "30")
        # An empty value goes back to the config file.
        self.run_stages(FLOORPLAN, FLOORPLAN, {"FP_CORE_UTIL": ""}, again)
        self.assertEqual(again.overrides, {"GRT_ADJUSTMENT": "0.2"})

    def test_lists(self):
        self.run_stages(SYNTHESIS, SYNTHESIS)
        for text in ["0 0 750 750", "[0, 0, 750,750]", "0, 0, 750, 750", "[0 0 750 750]"]:
            with self.subTest(text):
                flow = self.run_stages(FLOORPLAN, FLOORPLAN, {"DIE_AREA": text})
                self.assertEqual(flow.returncode, 0)
        self.assertEqual(format_value([0, 0, 750.5, 750]), "0 0 750.5 750")
        self.assertEqual(format_value(True), "true")
        self.assertEqual(clean_value('["a b", "c"]'), "a b, c")
        self.assertEqual(clean_value("[0, 0, 750, 750]"), "0 0 750 750")
        for same in ["DELAY 1", "", "1.5", "data[3]", "[[1, 2], [3, 4]]"]:
            self.assertEqual(clean_value(same), same)

    def test_refused_settings_are_dropped(self):
        self.run_stages(SYNTHESIS, SYNTHESIS)
        self.assertEqual(self.run_stages(FLOORPLAN, FLOORPLAN, {"FP_CORE_UTIL": "bad"}).returncode, 1)
        self.assertNotIn("FP_CORE_UTIL", self.session.overrides)
        self.assertEqual(self.run_stages(FLOORPLAN, FLOORPLAN).returncode, 0)

    def test_failed_stage_is_done_again_from_its_start(self):
        os.environ["FAIL_AT"] = "OpenROAD.GeneratePDN"
        self.assertEqual(self.run_stages(SYNTHESIS, POWER).returncode, 2)
        self.assertEqual(self.statuses()[:4], ["done", "done", "not finished", "-"])
        del os.environ["FAIL_AT"]
        self.run_stages(POWER, POWER)
        self.assertEqual(self.statuses()[:4], ["done", "done", "done", "next"])
        expected = sum(len(STAGES[i].steps) for i in (SYNTHESIS, FLOORPLAN, POWER))
        self.assertEqual(len(self.basis()), expected)

    def test_overwrite_only_happens_once(self):
        self.run_stages(SYNTHESIS, FLOORPLAN)
        session = Session(Request(self.design, tag="t", overwrite=True), "t", fresh=True)
        self.assertEqual(session.overrides, {})
        self.run_stages(SYNTHESIS, SYNTHESIS, session=session)
        self.run_stages(SYNTHESIS, SYNTHESIS, session=session)
        calls = (self.design / "calls").read_text().splitlines()
        self.assertEqual([("--overwrite" in call) for call in calls], [False, True, False])


class LayoutTest(FakeDesign, unittest.TestCase):
    def test_draw(self):
        path = Path(self.design / "a.def")
        path.write_text(LAYOUT)
        layout = read_layout(path)
        self.assertEqual(layout.core, (10, 10, 90, 90))
        picture = draw(layout, straps=True).splitlines()
        self.assertEqual(len(picture), 23)
        self.assertEqual({len(line) for line in picture[:-1]}, {42})
        self.assertEqual(picture[12].count("─"), 32)  # 10 to 90 um, with one crossing
        self.assertEqual(picture[12].count("┼"), 1)
        self.assertEqual(sum("│" in line[1:-1] for line in picture[1:-2]), 16)
        filler = LAYOUT.replace("END COMPONENTS", "    - f x__fill_8 + PLACED ( 10000 10000 ) N ;\nEND COMPONENTS")
        path.with_name("b.def").write_text(filler)
        grid = draw(read_layout(path.with_name("b.def")), {"x__fill_8": (50, 50)}).rsplit("\n", 1)[0]
        self.assertNotIn("█", grid)
        full = draw(layout, {"big": (20, 20)}, clock=True, marks=[(1, 1)])
        self.assertIn("C", full.splitlines()[10])
        self.assertIn("█", full)
        self.assertEqual(full.splitlines()[20][1], "X")
