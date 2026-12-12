import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from asic_helper.cli import main
from asic_helper.violations import Report, find_spots, find_violations

ROUTER = """violation type: Short
\tsrcs: net:a net:b[3]
\tbbox = (25.0000, 88.1600) - (25.1400, 88.3000) on Layer met1
violation type: Metal Spacing
\tsrcs: net:a
\tbbox = (25.3000, 88.1600) - (25.4000, 88.3000) on Layer met1
"""
MAGIC = """mac
----------------------------------------
Metal1 spacing < 28 (met1.2)
----------------------------------------
 25.185um 88.135um 25.200um 88.165um
 25.200um 88.135um 25.260um 88.165um
----------------------------------------
Metal2 overlap of Via1 < 11 in one direction (met2.5 - met2.4)
----------------------------------------
 60.000um 50.000um 60.100um 50.100um
----------------------------------------
[INFO] COUNT: 3
"""
KLAYOUT = """<?xml version="1.0" encoding="utf-8"?>
<report-database>
 <top-cell>mac</top-cell>
 <categories><category><name>m1.2</name>
  <description>m1.2 : min. m1 spacing : 0.14um</description></category></categories>
 <items><item><category>'m1.2'</category><cell>mac</cell><values>
  <value>edge-pair: (25.11,88.4;25.02,88.4)/(25.02,88.305;25.095,88.305)</value>
 </values></item></items>
</report-database>
"""
ANTENNA = """Net: n0
  Pin:   _1_/A (sky130_fd_sc_hd__and2_1)
    Layer: met1
      Partial area ratio:    3.22
      Required ratio:  400.00 (Side area)
      Cumulative area ratio:    3.22
      Required ratio:    0.00 (Cumulative side area)

Net: n1
  Pin:   _2_/B (sky130_fd_sc_hd__or2_1)
    Layer: met1
      Partial area ratio:   99.00
      Required ratio:    0.00 (Gate area)
      Partial area ratio:  600.00
      Required ratio:  400.00 (Side area) (VIOLATED)
      Cumulative area ratio:  600.00
      Required ratio:    0.00 (Cumulative side area)
"""
LAYOUT = """UNITS DISTANCE MICRONS 1000 ;
COMPONENTS 2 ;
    - _1_ sky130_fd_sc_hd__and2_1 + PLACED ( 1000 2000 ) N ;
    - _2_ sky130_fd_sc_hd__or2_1 + SOURCE TIMING + PLACED ( 12340 56000 ) FS ;
END COMPONENTS
"""


def write_violations(run_dir: Path):
    for name, text in {
        "flow.log": "",
        "resolved.json": json.dumps({"DRT_OPT_ITERS": 1, "RUN_ANTENNA_REPAIR": False}),
        "40-openroad-checkantennas/reports/antenna.rpt": ANTENNA.replace("n1", "before_routing"),
        "44-openroad-detailedrouting/mac.drc": ROUTER,
        "44-openroad-detailedrouting/mac.def": LAYOUT,
        "46-openroad-checkantennas-1/reports/antenna.rpt": ANTENNA,
        "64-magic-drc/reports/drc.magic.rpt": MAGIC,
        "65-klayout-drc/reports/drc.klayout.lyrdb": KLAYOUT,
    }.items():
        path = run_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


class ViolationsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run_dir = Path(tmp.name) / "t"
        write_violations(self.run_dir)

    def test_reports_of_all_tools_are_merged(self):
        violations = find_violations(self.run_dir)
        counts = {"Router": 2, "Magic": 3, "KLayout": 1, "Antennas": 1}
        self.assertEqual(violations.counts, counts)
        short, enclosure = violations.spots
        self.assertEqual((short.kind, short.layer, len(short.reports)), ("short", "met1", 5))
        self.assertEqual(short.title, "Short: a, b[3]")
        self.assertEqual(short.box, (25.0, 88.135, 25.4, 88.4))
        self.assertEqual((enclosure.kind, enclosure.layer), ("enclosure", "met2"))
        self.assertIn("DRT_OPT_ITERS is 1", violations.describe(short))

    def test_antennas(self):
        violations = find_violations(self.run_dir)
        [antenna] = violations.antennas
        self.assertEqual((antenna.net, antenna.pin, antenna.ratio), ("n1", "_2_/B", 600))
        self.assertEqual(antenna.location, "12.34, 56.00")
        self.assertIn("RUN_ANTENNA_REPAIR is false", violations.describe(antenna))

    def test_checks_of_an_earlier_routing_do_not_count(self):
        again = self.run_dir / "70-openroad-detailedrouting"
        again.mkdir()
        (again / "mac.drc").touch()
        violations = find_violations(self.run_dir)
        self.assertEqual(violations.counts, {"Router": 0})
        self.assertEqual(violations.all, [])

    def test_not_routed_yet(self):
        violations = find_violations(self.run_dir / "nothing")
        self.assertIn("hasn't been checked", violations.summary())

    def test_spots(self):
        def report(left, right, layer="met1", cell="", bottom=0.0):
            return Report("x", "x", "", layer, (left, bottom, right, bottom + 1), cell=cell)

        # The third one connects the first two.
        self.assertEqual(
            len(find_spots([report(0, 1), report(0, 1, bottom=2), report(0.5, 1.5, bottom=1)])), 1
        )
        self.assertEqual(len(find_spots([report(0, 9), report(1, 2), report(8, 8.5)])), 1)
        apart = [report(0, 1), report(2, 3), report(0, 1, "met2"), report(0, 1, cell="inv")]
        self.assertEqual(len(find_spots(apart)), 4)

    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main(["violations", str(self.run_dir), *args])
        return code, out.getvalue()

    def test_command(self):
        code, out = self.run_cli()
        self.assertEqual(code, 0)
        self.assertRegex(out, r"1  met1 +25\.20, 88\.27 +Short: a, b\[3\]\n")
        self.assertRegex(out, r"3  met1 +12\.34, 56\.00 +Antenna: n1, 1\.5x the limit\n")
        self.assertIn("What to do", self.run_cli("-n", "3")[1])
        self.assertEqual(self.run_cli("-n", "4")[0], 1)
