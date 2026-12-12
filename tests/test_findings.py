import tempfile
import unittest
from pathlib import Path

from asic_helper.explanations import CHECK, FIX, HARMLESS
from asic_helper.findings import describe, find_warnings


class FindingsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run_dir = Path(tmp.name).resolve() / "t"
        self.write("resolved.json", '{"VDD_PIN": "VPWR", "GND_PIN": "VGND", "VDD_NETS": null}')

    def write(self, name, *lines):
        path = self.run_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n")

    def write_flow(self, *steps):
        """Each step is (ID, directory, warnings...)."""
        flow, warnings = [], []
        for step, directory, *lines in steps:
            (self.run_dir / directory).mkdir(parents=True, exist_ok=True)
            flow += [f"Running '{step}' at 'x/runs/t/{directory}'…", "Just information.", *lines]
            warnings += lines
        self.write("flow.log", *flow)
        self.write("warning.log", *warnings)

    def test_no_logs(self):
        self.assertEqual(find_warnings(self.run_dir), [])

    def test_same_warning_is_counted_across_steps(self):
        sta = "[STA-1140] a.lib line 1, library a already exists."
        self.write_flow(("OpenROAD.CTS", "01-openroad-cts", sta, sta), ("A.B", "02-a-b", sta))
        [finding] = find_warnings(self.run_dir)
        self.assertEqual((finding.count, finding.steps), (3, ["OpenROAD.CTS", "A.B"]))
        self.assertEqual(finding.text, sta)

    def test_only_the_latest_attempt_at_a_step_counts(self):
        violation = ["Setup violations found in the following corners:", "* ss"]
        self.write_flow(
            ("Checker.SetupViolations", "05-checker-setupviolations", *violation),
            ("Checker.SetupViolations", "09-checker-setupviolations"),
        )
        self.assertEqual(find_warnings(self.run_dir), [])

    def test_floating_nets(self):
        self.write_flow(("A.B", "01-a-b", "[RSZ-0020] found 2 floating nets."))
        log = "01-a-b/a-b.log"
        self.write(log, "[WARNING RSZ-0020] found 2 floating nets.", " VGND", " VPWR", "+ next")
        [finding] = find_warnings(self.run_dir)
        self.assertEqual(finding.verdict, HARMLESS)
        self.write(log, "[WARNING RSZ-0020] found 2 floating nets.", " VGND", " enable", "+ next")
        [finding] = find_warnings(self.run_dir)
        self.assertEqual(finding.verdict, FIX)
        self.assertIn("enable", finding.note)
        self.assertNotIn("VGND", finding.note)

    def test_lint_warnings_in_own_and_generated_files(self):
        self.write_flow(("Checker.LintWarnings", "04-checker-lintwarnings", "2 Lint warnings found."))
        log = "01-verilator-lint/verilator-lint.log"
        generated = f"%Warning-TIMESCALEMOD: {self.run_dir}/tmp/a.bb.v:3:8: Timescale missing"
        self.write(log, generated)
        [finding] = find_warnings(self.run_dir)
        self.assertEqual(finding.verdict, HARMLESS)
        # It once said that it's harmless, and then to check your own files.
        self.assertIn("None of them are about your files", describe(finding))
        self.assertNotIn("What to do", describe(finding))
        self.write(log, generated, "%Warning-WIDTHTRUNC: /rtl/top.sv:1:2: Too wide")
        [finding] = find_warnings(self.run_dir)
        self.assertEqual(finding.verdict, CHECK)
        self.assertIn("1 WIDTHTRUNC in your RTL", finding.note)
        self.assertIn("1 TIMESCALEMOD in files LibreLane generated", finding.note)
