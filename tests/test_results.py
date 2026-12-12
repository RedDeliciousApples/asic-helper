import unittest

from asic_helper.results import CHECKS, verdict


class VerdictTest(unittest.TestCase):
    def setUp(self):
        self.metrics = {metric: 0 for _, metric in CHECKS}

    def test_clean(self):
        self.assertEqual(verdict(self.metrics), "All checks pass.")
        self.metrics.update({"timing__setup__ws": 1.812, "timing__hold__ws": 0.106})
        self.assertEqual(
            verdict(self.metrics),
            "All checks pass, with 1.81 ns of setup slack and 0.11 ns of hold slack to spare.",
        )

    def test_failing(self):
        self.metrics.update({"timing__setup_vio__count": 2, "design__lvs_error__count": 1})
        self.assertEqual(verdict(self.metrics), "Needs work: setup violations, LVS errors.")

    def test_not_finished(self):
        del self.metrics["design__lvs_error__count"]
        self.metrics["timing__hold_vio__count"] = 1000
        self.assertIn("Not finished", verdict(self.metrics))
