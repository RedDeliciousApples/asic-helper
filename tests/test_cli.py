import contextlib
import io
import unittest
import unittest.mock

from asic_helper.cli import main
from fake import FakeDesign


class CliTest(FakeDesign, unittest.TestCase):
    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main([str(a) for a in args])
        return code, out.getvalue()

    def run_design(self, *args):
        return self.run_cli("run", self.design, "--tag", "t", *args)

    def test_successful_run(self):
        code, out = self.run_design()
        self.assertEqual(code, 0)
        self.assertRegex(out, r"s   Verilator\.Lint\n")
        self.assertRegex(out, r"s   Checker\.LVS-1\n")  # repeated steps have a suffix
        self.assertIn("finished after 3 steps", out)
        # Warnings only come from the recap, with their continuation lines.
        self.assertNotIn("noisy", out)
        self.assertIn("warning   * ss\n", out)
        self.assertNotIn("flow.py", out)
        # Metrics come from step 10, not step 2.
        self.assertRegex(out, r"LVS errors +ok")
        self.assertRegex(out, r"Setup violations +2  <-- ss\n")
        self.assertRegex(out, r"Magic DRC errors +not checked")

    def test_verbose_shows_all_warnings(self):
        self.assertIn("noisy", self.run_design("-v")[1])

    def test_failed_run_shows_tool_errors(self):
        with unittest.mock.patch.dict("os.environ", FAKE_MODE="fail"):
            code, out = self.run_design()
        self.assertEqual(code, 2)
        self.assertIn("FAILED (exit code 2)", out)
        self.assertIn("%Error: top.sv:3: no such signal", out)

    def test_options_reach_librelane(self):
        self.run_design("--to", "OpenROAD.CTS", "-c", "A=1", "--set", "B=2", "--overwrite")
        args = (self.design / "args").read_text()
        self.assertIn("--run-tag t --to OpenROAD.CTS --overwrite -c A=1 -c B=2", args)

    def test_estimate_is_shown(self):
        self.assertIn("Estimate  none", self.run_design()[1])
        self.add_finished_steps("old", {"verilator-lint": 20, "openroad-cts": 45})
        _, out = self.run_design("--to", "OpenROAD.CTS", "--overwrite")
        self.assertIn("Estimate  1m08s, based on run old", out)

    def test_bad_requests_start_nothing(self):
        (self.design / "runs" / "t").mkdir(parents=True)
        for args, message in [
            (["run", self.design / "nope"], "does not exist"),
            (["run", self.design, "--tag", "t"], "already exists"),
            (["run", self.design, "--from", "OpenROAD.CTS"], "needs --tag"),
            (["run", self.design, "--tag", "x", "--from", "OpenROAD.CTS"], "no run to continue"),
            (["run", self.design, "--tag", "t", "--from", "A.B", "--overwrite"], "can't be used"),
            (["report", self.design / "runs" / "t"], "no finished steps"),
        ]:
            with self.subTest(message):
                code, out = self.run_cli(*args)
                self.assertEqual(code, 1)
                self.assertIn(message, out)
        self.assertFalse((self.design / "args").exists())

    def test_log_has_everything_and_survives_overwrite(self):
        self.run_design("--to", "OpenROAD.CTS")
        self.run_design("--overwrite")
        log = (self.design / "asic-helper-logs" / "t.log").read_text()
        self.assertIn("--run-tag t --to OpenROAD.CTS", log)
        self.assertEqual(log.count("noisy tool warning"), 2)  # not just what's shown
        self.assertEqual(log.count("exited with code 0"), 2)

    def test_log_when_librelane_is_missing(self):
        with unittest.mock.patch("shutil.which", return_value=None):
            code, _ = self.run_design()
        self.assertEqual(code, 1)
        log = (self.design / "asic-helper-logs" / "t.log").read_text()
        self.assertIn("librelane is not on PATH", log)

    def test_explain(self):
        _, out = self.run_design()
        self.assertRegex(out, r"needs fixing +Setup violations")
        code, out = self.run_cli("explain", self.design / "runs" / "t")
        self.assertEqual(code, 0)
        self.assertIn("[RSZ-0020] found 2 floating nets.", out)
        self.assertIn("What it means", out)
        self.assertIn("CUTCLASS", self.run_cli("explain", "drt-0349")[1])
        self.assertIn("EST-0026", self.run_cli("explain")[1])
        for bad in ["XYZ-9999", self.design]:
            self.assertEqual(self.run_cli("explain", bad)[0], 1)

    def test_report(self):
        self.run_design()
        code, out = self.run_cli("report", self.design / "runs" / "t")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"Setup violations +2  <-- ss\n")
