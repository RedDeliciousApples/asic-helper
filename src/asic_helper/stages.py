"""The stages that LibreLane's Classic flow can be paused between, and what there is to adjust."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Setting:
    name: str
    hint: str


@dataclass(frozen=True)
class Stage:
    name: str
    about: str
    look_at: str
    steps: tuple[str, ...]
    settings: tuple[Setting, ...]
    # Label, metric and format. Some aren't LibreLane's metrics: see figures.py.
    figures: tuple[tuple[str, str, str], ...]

    @property
    def first(self) -> str:
        return self.steps[0]

    @property
    def last(self) -> str:
        return self.steps[-1]


_SLACK = (
    ("Worst setup slack", "timing__setup__ws", "{:.3f} ns"),
    ("Worst hold slack", "timing__hold__ws", "{:.3f} ns"),
)
_UTILIZATION = ("Utilization", "design__instance__utilization", "{:.1%}")

STAGES = (
    Stage(
        "Synthesis",
        "Turns the RTL into standard cells.",
        "Don't worry about a very negative setup slack yet. Nets that go to many cells, like resets and "
        "enables, don't have buffers until the end of Placement, and can look tens of ns too slow. See "
        "what the worst path is below. Hold doesn't matter yet either.",
        (
            "Verilator.Lint",
            "Checker.LintTimingConstructs",
            "Checker.LintErrors",
            "Checker.LintWarnings",
            "Yosys.JsonHeader",
            "Yosys.Synthesis",
            "Checker.YosysUnmappedCells",
            "Checker.YosysSynthChecks",
            "Checker.NetlistAssignStatements",
            "OpenROAD.CheckSDCFiles",
            "OpenROAD.CheckMacroInstances",
            "OpenROAD.STAPrePNR",
        ),
        (
            Setting("SYNTH_STRATEGY", "AREA 0 to 3 for a small design, DELAY 0 to 4 for a fast one"),
            Setting("MAX_FANOUT_CONSTRAINT", "How many inputs one output may drive"),
        ),
        (
            ("Cells", "design__instance__count", "{:.0f}"),
            ("Cell area", "design__instance__area", "{:.0f} um^2"),
            ("Setup slack before repair", "timing__setup__ws", "{:.3f} ns"),
        ),
    ),
    Stage(
        "Floorplan",
        "Sets the size of the chip, and makes the rows that the cells go in.",
        "Utilization is how much of the core is filled with cells. Later stages add buffers, so "
        "leave room. Too high and it can't be routed, too low and the wires get long.",
        (
            "OpenROAD.Floorplan",
            "OpenROAD.DumpRCValues",
            "Odb.CheckMacroAntennaProperties",
            "Odb.SetPowerConnections",
            "Odb.ManualMacroPlacement",
            "OpenROAD.CutRows",
        ),
        (
            Setting("FP_SIZING", "relative: from the utilization. absolute: from DIE_AREA"),
            Setting("FP_CORE_UTIL", "% of the core to fill with cells, if relative"),
            Setting("FP_ASPECT_RATIO", "Height / width of the core, if relative"),
            Setting("DIE_AREA", "left bottom right top, in um, if absolute. Change CORE_AREA too"),
            Setting("CORE_AREA", "The same for the area with cells, if absolute"),
        ),
        (
            ("Die (um)", "design__die__bbox", "{}"),
            ("Core (um)", "design__core__bbox", "{}"),
            ("Core area", "design__core__area", "{:.0f} um^2"),
            _UTILIZATION,
        ),
    ),
    Stage(
        "Power grid",
        "Adds the straps that bring power and ground to the rows.",
        "More and wider straps lower the voltage drop, but take up room for signals. Each row should "
        "have straps of both power and ground nearby. The voltage drop is calculated at the end.",
        (
            "OpenROAD.TapEndcapInsertion",
            "Odb.AddPDNObstructions",
            "OpenROAD.GeneratePDN",
            "Odb.RemovePDNObstructions",
            "Odb.AddRoutingObstructions",
        ),
        (
            Setting("PDN_VPITCH", "um between sets of vertical straps"),
            Setting("PDN_HPITCH", "um between sets of horizontal straps"),
            Setting("PDN_VWIDTH", "Width of vertical straps in um"),
            Setting("PDN_HWIDTH", "Width of horizontal straps in um"),
            Setting("PDN_VSPACING", "um between the straps in a vertical set"),
            Setting("PDN_HSPACING", "um between the straps in a horizontal set"),
            Setting("PDN_VOFFSET", "um from the edge of the core to the first vertical set"),
            Setting("PDN_HOFFSET", "um from the edge of the core to the first horizontal set"),
            Setting("PDN_CORE_RING", "true for a ring of power and ground around the core"),
            Setting("PDN_MULTILAYER", "false for only vertical straps, for a block in a larger chip"),
        ),
        (("Power grid violations", "design__power_grid_violation__count", "{:.0f}"), _UTILIZATION),
    ),
    Stage(
        "Placement",
        "Places the cells and pins, and adds buffers for slew and capacitance.",
        "Dark areas in the map are full of cells and hard to route. The slack is from before nets with "
        "many inputs get their buffers, so it can still look terrible. The first slack to take seriously "
        "is the one after the Clock tree stage.",
        (
            "OpenROAD.GlobalPlacementSkipIO",
            "OpenROAD.IOPlacement",
            "Odb.CustomIOPlacement",
            "Odb.ApplyDEFTemplate",
            "OpenROAD.GlobalPlacement",
            "Odb.WriteVerilogHeader",
            "Checker.PowerGridViolations",
            "OpenROAD.STAMidPNR",
            "OpenROAD.RepairDesignPostGPL",
            "Odb.ManualGlobalPlacement",
            "OpenROAD.DetailedPlacement",
        ),
        (
            Setting("PL_TARGET_DENSITY_PCT", "% to fill where there are cells. Lower spreads them out"),
            Setting("GPL_CELL_PADDING", "Room to keep next to each cell, in placement sites"),
            Setting("PL_TIMING_DRIVEN", "true to place cells on slow paths closer together"),
            Setting("PL_ROUTABILITY_DRIVEN", "true to avoid places that are hard to route"),
            Setting("DESIGN_REPAIR_MAX_SLEW_PCT", "% margin when repairing slew"),
            Setting("DESIGN_REPAIR_MAX_CAP_PCT", "% margin when repairing capacitance"),
            Setting("DESIGN_REPAIR_MAX_WIRE_LENGTH", "um after which wires get a buffer. 0: no limit"),
        ),
        (
            ("Cells", "design__instance__count", "{:.0f}"),
            _UTILIZATION,
            ("Setup slack before repair", "timing__setup__ws", "{:.3f} ns"),
        ),
    ),
    Stage(
        "Clock tree",
        "Splits the clock with a tree of buffers (CTS), and then fixes setup and hold.",
        "The slacks are still estimates, and usually get worse with the real wires. So they need some "
        "room above 0, and more for a large design. The margins below set how much the repair aims for. "
        "More hold margin costs many buffers, so watch the utilization. The Timing tab shows the worst "
        "paths.\n"
        "Skew is how much earlier the clock arrives at one flip-flop than at another. A lot of it gives "
        "hold violations. The margins don't change it, only the CTS settings do.",
        (
            "OpenROAD.CTS",
            "OpenROAD.STAMidPNR-1",
            "OpenROAD.ResizerTimingPostCTS",
            "OpenROAD.STAMidPNR-2",
        ),
        (
            Setting("CTS_SINK_CLUSTERING_SIZE", "Most flip-flops per buffer. Empty: automatic"),
            Setting("CTS_SINK_CLUSTERING_MAX_DIAMETER", "um that they may be apart. Empty: automatic"),
            Setting("CTS_DISTANCE_BETWEEN_BUFFERS", "um between buffers. 0: automatic"),
            Setting("CTS_CLK_MAX_WIRE_LENGTH", "Longest clock wire in um. 0: automatic"),
            Setting("CTS_ROOT_BUFFER", "Cell at the root of the tree"),
            Setting("PL_RESIZER_HOLD_SLACK_MARGIN", "ns of extra slack when fixing hold"),
            Setting("PL_RESIZER_SETUP_SLACK_MARGIN", "ns of extra slack when fixing setup"),
        ),
        (
            ("Skew (setup)", "clock__skew__worst_setup", "{:.3f} ns"),
            ("Skew (hold)", "clock__skew__worst_hold", "{:.3f} ns"),
            ("Setup slack", "timing__setup__ws", "{:.3f} ns"),
            ("  in corner", "asic_helper:corner", "{}"),
            ("Hold slack, all corners", "asic_helper:hold_slack", "{:.3f} ns"),
            ("Hold buffers", "asic_helper:hold_buffers", "{:.0f}"),
            _UTILIZATION,
        ),
    ),
    Stage(
        "Routing",
        "Draws the wires, and repairs antenna violations.",
        "There should be no violations. If there are, the X marks in the map show where, and the "
        "Violations tab has the details. It's normal that this takes the longest.",
        (
            "OpenROAD.GlobalRouting",
            "OpenROAD.CheckAntennas",
            "OpenROAD.RepairDesignPostGRT",
            "Odb.DiodesOnPorts",
            "Odb.HeuristicDiodeInsertion",
            "OpenROAD.RepairAntennas",
            "OpenROAD.ResizerTimingPostGRT",
            "OpenROAD.STAMidPNR-3",
            "OpenROAD.DetailedRouting",
            "Odb.RemoveRoutingObstructions",
            "OpenROAD.CheckAntennas-1",
            "Checker.TrDRC",
            "Odb.ReportDisconnectedPins",
            "Checker.DisconnectedPins",
            "Odb.ReportWireLength",
            "Checker.WireLength",
        ),
        (
            Setting("GRT_ADJUSTMENT", "Part of the routing room to leave free, from 0 to 1"),
            Setting("RUN_POST_GRT_DESIGN_REPAIR", "true to repair slew and capacitance again"),
            Setting("RUN_POST_GRT_RESIZER_TIMING", "true to fix setup and hold again"),
            Setting("RUN_ANTENNA_REPAIR", "true to repair antennas before drawing the wires"),
            Setting("GRT_ANTENNA_REPAIR_ITERS", "How many times to try that"),
            Setting("GRT_ANTENNA_REPAIR_MARGIN", "% below the limit to aim for"),
            Setting("DRT_ANTENNA_REPAIR_ITERS", "How many times to repair antennas afterwards"),
            Setting("DRT_OPT_ITERS", "Most passes to clean up shorts and spacing"),
        ),
        (
            ("Routing DRC errors", "route__drc_errors", "{:.0f}"),
            ("Antenna violations", "route__antenna_violation__count", "{:.0f}"),
            ("Wire length", "route__wirelength", "{:.0f} um"),
            ("Vias", "route__vias", "{:.0f}"),
        ),
    ),
    Stage(
        "Finish",
        "Fills the gaps, extracts the real wires, writes the GDS and checks everything.",
        "These are the numbers that count. The Results tab has more of them. If the setup slack is "
        "negative, the Timing tab shows which paths are too slow, and where to look.",
        (
            "OpenROAD.FillInsertion",
            "Odb.CellFrequencyTables",
            "OpenROAD.RCX",
            "OpenROAD.STAPostPNR",
            "OpenROAD.IRDropReport",
            "Magic.StreamOut",
            "KLayout.StreamOut",
            "KLayout.Render",
            "Magic.WriteLEF",
            "Odb.CheckDesignAntennaProperties",
            "KLayout.XOR",
            "Checker.XOR",
            "Magic.DRC",
            "KLayout.DRC",
            "Checker.MagicDRC",
            "Checker.KLayoutDRC",
            "Magic.SpiceExtraction",
            "Checker.IllegalOverlap",
            "Netgen.LVS",
            "Checker.LVS",
            "Yosys.EQY",
            "Checker.SetupViolations",
            "Checker.HoldViolations",
            "Checker.MaxSlewViolations",
            "Checker.MaxCapViolations",
            "Misc.ReportManufacturability",
        ),
        (),
        (
            *_SLACK,
            ("Magic DRC errors", "magic__drc_error__count", "{:.0f}"),
            ("KLayout DRC errors", "klayout__drc_error__count", "{:.0f}"),
            ("LVS errors", "design__lvs_error__count", "{:.0f}"),
            ("Worst voltage drop", "ir__drop__worst", "{:.6f} V"),
        ),
    ),
)


def slug(step: str) -> str:
    """OpenROAD.CTS -> openroad-cts, as in the name of the step's directory."""
    return step.lower().replace(".", "-")


# Where each step is in the flow.
POSITIONS = {slug(step): i for i, step in enumerate(s for stage in STAGES for s in stage.steps)}
STEP_NAMES = {slug(step): step for stage in STAGES for step in stage.steps}
