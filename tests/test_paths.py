import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from asic_helper.cli import main
from asic_helper.paths import find_timing, read_hops
from asic_helper.rtl import find_signal

TOP = """// module commented_out (
module top (input logic clk);
    dma_top #(.N(4), .M($clog2(8))) dma (.clk(clk));
endmodule
"""
DMA = """module dma_top #(parameter int N = 1, parameter int M = 1) (input logic clk);
    logic [1:0] current;
    dma_regs #(
        .N (N)
    ) regs (
        .clk     (clk),
        .chosen  (current)
    );
endmodule

module dma_regs #(parameter int N = 1) (
    input logic       clk,
    input logic [1:0] chosen
);
    logic [1:0] channel;  // channel = 5 in a comment
    logic [31:0] sources [4];
    logic [31:0] source, other;
    assign source = sources[channel];
    assign other = sources[chosen];
    always_ff @(posedge clk) channel <= channel + 2'd1;
endmodule

module unrelated (input logic clk);
    logic channel;
    assign channel = clk;
endmodule
"""
HEAD = """
Fanout         Cap        Slew       Delay        Time   Description
---------------------------------------------------------------------
"""


def path(start, end, hops, slack, launch=2.0):
    """Each hop is (instance, cell, fanout, delay, net)."""
    from_port, to_port = not start.startswith("_"), not end.startswith("_")
    kind = "input port" if from_port else "rising edge-triggered flip-flop"
    end_kind = "output port" if to_port else "rising edge-triggered flip-flop"
    lines = [
        f"Startpoint: {start} ({kind} clocked by clk)",
        f"Endpoint: {end} ({end_kind} clocked by clk)",
        "Path Group: clk",
        HEAD,
        "                                  0.000000    0.000000   clock clk (rise edge)",
    ]
    time = launch
    if from_port:
        lines.append(f"     1    0.0100    0.1500    0.000000    {time:.6f} ^ {start} (in)")
        lines.append(f"                                          {start} (net)")
    else:
        lines.append("     5    0.1000    0.2000    0.400000    0.400000 ^ clkbuf_0_clk/X (x__clkbuf_16)")
        lines.append("                                          clknet_0_clk (net)")
        lines.append(f"                0.1240    0.000100    {time:.6f} ^ {start}/CLK (x__dfrtp_4)")
    for instance, cell, fanout, delay, net in hops:
        time += delay
        lines.append(f"     {fanout}    0.0500    0.2000    {delay:.6f}    {time:.6f} v {instance}/X (x__{cell})")
        lines.append(f"                                          {net} (net)")
        lines.append(f"                0.2000    0.000000    {time:.6f} v next/A (x__next)")
    lines.append(f"                                          {time:.6f}   data arrival time")
    lines.append("")
    lines.append("     5    0.1000    0.2000    9.000000    9.400000 ^ capture/X (x__clkbuf_16)")
    lines.append(f"                                         -{time:.6f}   data arrival time")
    lines.append(f"                                          {slack:.6f}   slack (X)")
    return "\n".join(lines) + "\n\n"


def check_path(slack, bit=0):
    return path("_1_", "_2_", [
        ("_1_", "dfrtp_4", 6, 1.0, f"dma.regs.channel[{bit}]"),
        ("max_length9", "buf_6", 30, 1.5, "net9"),
        ("_3_", "nor2_4", 30, 1.5, "_33_"),
        *[(f"_{i}_", "nand2_2", 2, 1.0, f"_{i}0_") for i in range(10, 22)],
        ("hold7", "dlygate4sd3_1", 1, 1.2, "net7"),
    ], slack)  # fmt: skip


def write_timing(run_dir: Path, slack=-0.71):
    rtl = run_dir.parent.parent / "rtl"
    rtl.mkdir(parents=True, exist_ok=True)
    (rtl / "top.sv").write_text(TOP)
    (rtl / "dma.sv").write_text(DMA)
    port = path("data_in", "data_out", [("_8_", "buf_1", 1, 3.0, "_80_")], 1.5, launch=4.0)
    netlist = " x__dfrtp_2 _2_ (.CLK(clk),\n    .D(_7_),\n    .Q(\\dma.regs.result[1] ));\n"
    files = [str(rtl / "top.sv"), str(rtl / "dma.sv")]
    for name, text in {
        "flow.log": "",
        "resolved.json": json.dumps({"DESIGN_NAME": "top", "VERILOG_FILES": files}),
        "06-yosys-synthesis/state_in.json": "{}",
        "38-openroad-stamidpnr-2/max.rpt": "==== max_ss Corner ====\n" + check_path(3.2),
        "38-openroad-stamidpnr-2/state_out.json": "{}",
        "53-openroad-fillinsertion/top.nl.v": netlist,
        "56-openroad-stapostpnr/tt/max.rpt": check_path(6.0),
        # Not in order, as there can be more than one group of endpoints.
        "56-openroad-stapostpnr/max_ss/max.rpt": port + check_path(slack) + check_path(0.5, bit=1),
        "56-openroad-stapostpnr/state_out.json": "{}",
    }.items():
        file = run_dir / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)


class PathsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run_dir = Path(tmp.name).resolve() / "runs" / "t"
        write_timing(self.run_dir)

    def test_groups(self):
        timing = find_timing(self.run_dir)
        self.assertEqual(timing.corner, "max_ss")
        # The bits of a register are one group.
        groups = [(g.name, g.slack, g.failing, len(g.paths)) for g in timing.groups]
        self.assertEqual(groups, [("dma.regs.channel", -0.71, 1, 2), ("data_in", 1.5, 0, 1)])
        self.assertIn("1 setup path fails, from one place", timing.summary())

    def test_hops(self):
        worst = find_timing(self.run_dir).groups[0].paths[0]
        hops, launch = read_hops(worst)
        self.assertEqual(launch, 2.0)  # when the clock gets there. The clock's own cells don't count
        self.assertEqual(len(hops), 16)
        self.assertAlmostEqual(sum(h.delay for h in hops), 1 + 1.5 + 1.5 + 12 + 1.2)
        self.assertEqual(sum(h.kind == "logic" for h in hops), 14)
        self.assertEqual([h.instance for h in hops if h.kind == "hold buffers"], ["hold7"])

    def test_description(self):
        timing = find_timing(self.run_dir)
        text = timing.describe(timing.groups[0])
        self.assertIn("dma.regs.channel -> dma.regs.result[1]", text)
        self.assertIn("4.0 ns goes to spreading dma.regs.channel[0]", text)
        self.assertIn("14 logic cells in a row", text)
        self.assertIn("1.2 ns is in buffers that were added to fix hold", text)
        self.assertRegex(text, r"after fixing setup and hold: +3\.20 ns\n.*real wires: +-0\.71 ns")
        self.assertIn("assign source = sources[channel];", text)
        # No advice for what already passes with room to spare.
        self.assertIn("nothing to change", timing.describe(timing.groups[1]))
        self.assertNotIn("What to try", timing.describe(timing.groups[1]))

    def test_input_to_output(self):
        path_ = path("data_in", "data_out", [("_8_", "buf_1", 1, 13.0, "_80_")], -0.2, launch=4.0)
        report = self.run_dir / "56-openroad-stapostpnr" / "max_ss" / "max.rpt"
        report.write_text(path_)
        (self.run_dir / "56-openroad-stapostpnr" / "state_out.json").write_text("{} ")
        os.utime(self.run_dir / "56-openroad-stapostpnr" / "state_out.json", (4e9, 4e9))
        timing = find_timing(self.run_dir)
        self.assertIn("without a register", timing.describe(timing.groups[0]))

    def test_rtl_that_changed(self):
        timing = find_timing(self.run_dir)
        self.assertNotIn("changed after the run", timing.describe(timing.groups[0]))
        rtl = self.run_dir.parent.parent / "rtl" / "dma.sv"
        os.utime(rtl, (4e9, 4e9))
        self.assertIn("changed after the run", timing.describe(timing.groups[0]))

    def test_no_reports(self):
        timing = find_timing(self.run_dir / "nothing")
        self.assertEqual(timing.groups, [])
        self.assertIn("No timing report", timing.summary())

    def test_command(self):
        def run(*args):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = main(["timing", str(self.run_dir), *args])
            return code, out.getvalue()

        code, out = run()
        self.assertEqual(code, 0)
        self.assertRegex(out, r"1 +-0\.71 ns +1 +dma\.regs\.channel\n")
        self.assertIn("What to try", run("-n", "1")[1])
        self.assertEqual(run("-n", "3")[0], 1)


class RtlTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.files = []
        for name, text in {"top.sv": TOP, "dma.sv": DMA}.items():
            (Path(tmp.name) / name).write_text(text)
            self.files.append(str(Path(tmp.name) / name))

    def find(self, name, **kwargs):
        return [(line.number, line.text) for line in find_signal(self.files, "top", name, **kwargs)]

    def test_in_the_right_module(self):
        self.assertEqual(self.find("dma.regs.channel"), [
            (18, "assign source = sources[channel];"),
            (20, "always_ff @(posedge clk) channel <= channel + 2'd1;"),
        ])  # fmt: skip

    def test_follows_connections(self):
        self.assertEqual(self.find("dma.current"), [(19, "assign other = sources[chosen];")])

    def test_unknown_instance_looks_everywhere(self):
        self.assertEqual([number for number, _ in self.find("what.channel")], [18, 20, 25])

    def test_missing_files(self):
        self.assertEqual(find_signal(["/nope.sv"], "top", "a.b"), [])
