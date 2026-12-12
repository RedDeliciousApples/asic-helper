import tempfile
import unittest
from pathlib import Path

from asic_helper.timing import explain_before_repair, worst_path


def report(*paths):
    """Each path is (net, fanout, delay, arrival, slack)."""
    return "".join(
        f"""
Startpoint: from_{net} (rising edge-triggered flip-flop clocked by clk)
Endpoint: to_{net} (recovery check against rising-edge clock clk)
Path Group: asynchronous

Fanout         Cap        Slew       Delay        Time   Description
---------------------------------------------------------------------
                      0.150000    0.000000    0.000000   clock clk (rise edge)
                      0.150000    0.000000    0.000000 ^ from_{net}/CLK (dfrtp_2)
    {fanout}    9.974822   72.021088   {delay:.6f}   {delay:.6f} ^ from_{net}/Q (dfrtp_2)
                                                         {net} (net)
                     72.021088    0.000000   {delay:.6f} ^ middle/A (buf_1)
     2    0.010000    0.100000    0.500000   {arrival:.6f} v middle/X (buf_1)
                                                         other (net)
                     72.021088    0.000000   {arrival:.6f} ^ to_{net}/RESET_B (dfrtp_2)
                                             {arrival:.6f}   data arrival time

                      0.150000   20.000000   20.000000   clock clk (rise edge)
                                            -{arrival:.6f}   data arrival time
---------------------------------------------------------------------
                                            {slack:.6f}   slack ({"MET" if slack >= 0 else "VIOLATED"})
"""
        for net, fanout, delay, arrival, slack in paths
    )


class TimingTest(unittest.TestCase):
    def worst(self, **corners):
        with tempfile.TemporaryDirectory() as tmp:
            for corner, text in corners.items():
                (Path(tmp) / corner).mkdir()
                (Path(tmp) / corner / "max.rpt").write_text(text)
            return worst_path(Path(tmp))

    def test_worst_path_of_all_groups_and_corners(self):
        path = self.worst(
            tt=report(("a", 9, 1, 2, 5)),
            ss=report(("b", 9, 3, 4, 1), ("reset", 3047, 54, 55, -66)),
        )
        self.assertEqual((path.start, path.end, path.slack), ("from_reset", "to_reset", -66))
        self.assertEqual((path.net, path.fanout, path.delay), ("reset", 3047, 54))
        self.assertEqual((path.cell, path.arrival), ("dfrtp_2", 55))

    def test_no_reports(self):
        self.assertIsNone(self.worst())

    def test_advice(self):
        def advice(*path):
            return explain_before_repair(self.worst(ss=report(path)))

        self.assertIn("usually goes away", advice("reset", 3047, 54, 55, -66))
        self.assertIn("drives 3047 inputs (reset)", advice("reset", 3047, 54, 55, -66))
        reset = self.worst(ss=report(("reset", 3047, 54, 55, -66)))
        self.assertIn("Set it to true", explain_before_repair(reset, repaired=False))
        self.assertIn("look at the logic", advice("slow", 4, 2, 40, -20))
        self.assertIn("look at the logic", advice("wide_but_fast", 80, 1, 40, -20))
        self.assertIn("no setup violations", advice("fine", 80, 2, 5, 10))
