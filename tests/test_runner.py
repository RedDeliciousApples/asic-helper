import os
import time
import unittest
import unittest.mock
from pathlib import Path

from asic_helper.runner import Flow, LibreLaneNotFound, StepStarted, librelane_command
from fake import FakeDesign


class RunnerTest(FakeDesign, unittest.TestCase):
    def test_stop_kills_tools_that_ignore_interrupts(self):
        os.environ["FAKE_MODE"] = "hang"
        flow = Flow(self.design / "config.json", "t")
        self.addCleanup(flow.stop, grace=0.2)
        for event in flow.run():
            if isinstance(event, StepStarted) and event.step == "OpenROAD.CTS":
                self.assertEqual(event.dir, self.design / "runs/t/02-openroad-cts")
                while not (self.design / "child_pid").exists():
                    pass
                break
        self.assertTrue(self.child_is_running())
        flow.stop(grace=0.2)
        deadline = time.monotonic() + 5
        while self.child_is_running() and time.monotonic() < deadline:
            time.sleep(0.01)  # a killed process can take a moment to disappear
        self.assertFalse(self.child_is_running())
        self.assertNotEqual(flow.returncode, 0)

    def test_stop_before_start(self):
        os.environ["FAKE_MODE"] = "hang"
        flow = Flow(self.design / "config.json", "t")
        flow.stop()
        list(flow.run())  # would hang if the stop was lost
        self.assertNotEqual(flow.returncode, 0)

    def test_nix_shell_fallback(self):
        (self.design / "shell.nix").touch()
        env = {"LIBRELANE_ROOT": str(self.design)}
        which = {"nix-shell": "/bin/nix-shell"}.get
        with (
            unittest.mock.patch.dict(os.environ, env),
            unittest.mock.patch("shutil.which", which),
        ):
            command = librelane_command(["-c", "DIE_AREA=[0, 0, 9, 9]"])
            self.assertEqual(command[:2], ["nix-shell", str(self.design / "shell.nix")])
            self.assertEqual(command[3], "librelane -c 'DIE_AREA=[0, 0, 9, 9]'")
            Path(self.design / "shell.nix").unlink()
            with self.assertRaises(LibreLaneNotFound):
                librelane_command([])
