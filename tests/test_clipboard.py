import os
import unittest
from unittest import mock

from asic_helper.clipboard import copy_command, missing_program


class ClipboardTest(unittest.TestCase):
    def check(self, programs, env, command, missing):
        which = {name: f"/bin/{name}" for name in programs}.get
        with mock.patch("shutil.which", which), mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual((copy_command() or [None])[0], command)
            self.assertEqual(missing_program(), missing)

    def test_programs(self):
        x11, wayland = {"DISPLAY": ":0"}, {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}
        self.check(["clip.exe", "wl-copy", "xclip"], wayland, "clip.exe", "")  # WSL
        self.check(["pbcopy"], {}, "pbcopy", "")
        self.check(["wl-copy", "xclip"], wayland, "wl-copy", "")
        self.check(["xclip"], wayland, "xclip", "")  # works through XWayland
        self.check(["wl-copy", "xclip"], x11, "xclip", "")
        self.check([], wayland, None, "wl-clipboard")
        self.check([], x11, None, "xclip")
        self.check(["xclip"], {}, None, "")  # over SSH, so only the terminal can do it
