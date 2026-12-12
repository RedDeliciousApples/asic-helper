"""What common warnings mean.

The OpenROAD and OpenSTA ones were checked against the source of the versions LibreLane 3.0.17
uses. Keep it that way: a wrong explanation is worse than none.
"""

from dataclasses import dataclass

HARMLESS = "usually harmless"
CHECK = "worth a look"
FIX = "needs fixing"


@dataclass(frozen=True)
class Explanation:
    title: str
    verdict: str
    meaning: str
    action: str
    settings: tuple[str, ...] = ()  # config variables that the action is about


_TIMING_CORNERS = (
    "A corner is a combination of transistor speed, temperature and voltage, plus wire "
    "resistance and capacitance. ss is slow, tt typical, ff fast. min, nom and max are the wires."
)

EXPLANATIONS = {
    # OpenROAD: detailed routing
    "DRT-0349": Explanation(
        "Via enclosure rule without a CUTCLASS",
        HARMLESS,
        "A via connects two metal layers through a hole, called a cut. The metal has to extend past "
        "the cut on all sides, so the connection survives if the layers are slightly misaligned. "
        "That margin is the enclosure. A CUTCLASS is a name for one size of cut, so a technology "
        "with several via sizes can give each its own rules. LEF58 means the rule format from "
        "version 5.8 of LEF, the file that describes the technology to the router.\n\n"
        "sky130's LEF has enclosure rules, but doesn't define cut classes. OpenROAD's detailed "
        "router only supports these rules with a class, so it skips them. mcon, via, via2, via3 "
        "and via4 are the cut layers, from the bottom up.",
        "Nothing, as long as the Magic and KLayout DRC errors are 0. The vias defined in the PDK "
        "already have their enclosure drawn in, and those two check the finished layout.",
    ),
    "DRT-0120": Explanation(
        "Net with many pins",
        CHECK,
        "One net connects to around a hundred pins or more. That's slow to route, and it's a lot "
        "for one driver to charge, so the signal may also be slow.",
        "Look at the max slew and max cap violations. If there are none, it's fine. Otherwise find "
        "out what the signal is, often an enable or a select for a wide register or memory, and "
        "consider duplicating the register that drives it.",
    ),
    # OpenROAD: global routing and antennas
    "GRT-0243": Explanation(
        "An antenna violation couldn't be fixed with diodes",
        CHECK,
        "While a chip is made, long wires collect charge from the plasma used for etching. If a "
        "wire only connects to a transistor gate at that point, the charge can damage the gate. "
        "That's an antenna violation. It's fixed by adding a diode that drains the charge, or a "
        "jumper: a short detour to a higher metal layer that splits the wire.\n\n"
        "Here, the tool had no more diodes to add for a violation. The repair runs several times, "
        "and a later pass may still fix it.",
        "Look at the antenna violations in the results. If they're 0, it got fixed. Otherwise try "
        "more repair passes, or a larger margin.",
        ("GRT_ANTENNA_REPAIR_ITERS", "GRT_ANTENNA_REPAIR_MARGIN"),
    ),
    "GRT-0281": Explanation(
        "Net with more than 1000 connections",
        CHECK,
        "A single net connects to over 1000 pins.",
        "It's expected for the clock before clock tree synthesis (CTS), which splits it up with a "
        "tree of buffers. If it's another signal, such as a reset or an enable, check its slew and "
        "cap violations.",
    ),
    "EST-0026": Explanation(
        "No estimated route to a pin",
        HARMLESS,
        "To estimate delays before the real wires exist, OpenROAD uses the rough paths from global "
        "routing. For this pin, the path had no point where the pin should connect, so the "
        "resistance and capacitance of that last bit of wire were left out. It's reported once per "
        "timing corner, so one pin can show up nine times.\n\n"
        "It's about the estimate, and doesn't mean the pin is unconnected in the final layout.",
        "Nothing, if the final results are good. They use parasitics extracted from the real wires "
        "after detailed routing, and LVS checks that everything is connected.",
    ),
    # OpenROAD: resizer
    "RSZ-0020": Explanation(
        "Nets that nothing drives",
        CHECK,
        "These nets go to inputs of cells, but no cell output or input port drives them. A real "
        "signal like that has an undefined value. Power and ground nets look the same to this "
        "check, because no cell drives them either.",
        "The step's log lists the nets below the warning. Ignore the power and ground nets. For any "
        "other, look in the RTL for a signal that's used but never assigned.",
    ),
    "RSZ-0065": Explanation(
        "Maximum wire length is shorter than needed for speed",
        HARMLESS,
        "Long wires are split with buffers. OpenROAD calculated the length from which a buffer makes "
        "a wire faster, and the maximum in your config is shorter. So it will add buffers that "
        "cost some delay and area.",
        "That's a fair trade if you set it to fix slew violations or antennas. If you need speed, "
        "raise it towards the length in the message.",
        ("DESIGN_REPAIR_MAX_WIRE_LENGTH", "GRT_DESIGN_REPAIR_MAX_WIRE_LENGTH"),
    ),
    # OpenROAD: the rest
    "IFP-0028": Explanation(
        "Core area moved to the cell grid",
        HARMLESS,
        "Standard cells sit in rows on a fixed grid. The lower left corner of the core area in your "
        "config isn't on it, so it was moved up and right to the next grid point.",
        "Nothing. To get rid of it, use the coordinates in the message.",
        ("CORE_AREA",),
    ),
    "ODB-0220": Explanation(
        "Message from the LEF reader",
        HARMLESS,
        "LEF files describe the technology and the outlines of the cells. OpenROAD passes on what "
        "its LEF reader says under this code, with the actual code in the text. LEFPARS-2008 means "
        "that the PDK's file has a NOWIREEXTENSIONATPIN statement, which newer LEF versions dropped.",
        "Nothing for LEFPARS-2008. It's about the PDK's files, not your design.",
    ),
    "ORD-0039": Explanation(
        "OpenROAD settings file ignored",
        HARMLESS,
        "OpenROAD can load personal settings from a file called .openroad. It doesn't when it runs a "
        "Python script, which LibreLane does for many small steps.",
        "Nothing.",
    ),
    "STA-1140": Explanation(
        "Timing library loaded more than once",
        HARMLESS,
        "A .lib file has the delays and power of every standard cell at one transistor speed, "
        "temperature and voltage. LibreLane checks nine corners: three of those, each with three "
        "kinds of wires. The cells are the same for all three kinds of wires, so each .lib gets "
        "loaded three times, and the second and third time give this warning.",
        "Nothing.",
    ),
    # LibreLane
    "LINT": Explanation(
        "Verilator has remarks about the RTL",
        CHECK,
        "Before synthesis, Verilator looks for code that's legal but suspicious, such as mismatched "
        "widths or unused signals.",
        "Read the ones about your own files in the log of the Verilator.Lint step. A width mismatch "
        "can be a real bug.",
        ("LINTER_DISABLE_WARNINGS",),
    ),
    "SETUP": Explanation(
        "Setup violations: some paths are too slow",
        FIX,
        "Data has to arrive at a flip-flop shortly before the clock edge that stores it. On these "
        "paths it arrives too late in at least one corner. Negative slack is how late.\n\n"
        + _TIMING_CORNERS
        + " Setup problems usually show up in ss first.",
        "See where the slow paths start in the Timing tab, or with: asic-helper timing RUN_DIR. It also "
        "shows where their time goes, and the RTL. Then do a part of it a cycle earlier, use a longer "
        "clock period, also in the .sdc, or put a register in the middle of the path. If "
        "only a little is missing, optimizing with more margin may be enough. If the paths start or "
        "end at a port, check that the input and output delays in the .sdc are realistic.",
        ("CLOCK_PERIOD", "PL_RESIZER_SETUP_SLACK_MARGIN", "RUN_POST_GRT_RESIZER_TIMING"),
    ),
    "HOLD": Explanation(
        "Hold violations: some paths are too fast",
        FIX,
        "Data has to stay the same until shortly after the clock edge that stores it. On these "
        "paths the next value arrives too early and can overwrite it. A slower clock doesn't help, "
        "so a chip with hold violations may not work at any speed.\n\n"
        + _TIMING_CORNERS
        + " Hold problems often show up in ff.",
        "The flow adds delay buffers for this. Raise the hold margin so it adds more. Before clock "
        "tree synthesis, hold numbers don't mean much, so only look at them after a full run.",
        ("PL_RESIZER_HOLD_SLACK_MARGIN", "RUN_POST_GRT_RESIZER_TIMING"),
    ),
    "MAX-SLEW": Explanation(
        "Max slew violations: some signals change too slowly",
        FIX,
        "Slew is how long a signal takes to go from 0 to 1 or back. Above the limit in the timing "
        "library, the calculated delays aren't reliable, and cells waste power. It's usually a "
        "small cell driving a long wire or many inputs.\n\n" + _TIMING_CORNERS,
        "Let the flow repair it with more margin, and turn on the second repair after global "
        "routing, when the wire lengths are better known.",
        (
            "DESIGN_REPAIR_MAX_SLEW_PCT",
            "RUN_POST_GRT_DESIGN_REPAIR",
            "GRT_DESIGN_REPAIR_MAX_SLEW_PCT",
        ),
    ),
    "MAX-CAP": Explanation(
        "Max cap violations: some cells drive too much",
        FIX,
        "Every wire and input that a cell drives adds capacitance it has to charge. These cells have "
        "more than the timing library allows, so their delays aren't reliable.\n\n"
        + _TIMING_CORNERS,
        "The same as for max slew: repair with more margin, and again after global routing.",
        (
            "DESIGN_REPAIR_MAX_CAP_PCT",
            "RUN_POST_GRT_DESIGN_REPAIR",
            "GRT_DESIGN_REPAIR_MAX_CAP_PCT",
        ),
    ),
    "ROUTING-DRC": Explanation(
        "The router left violations",
        FIX,
        "The detailed router draws the actual wires, and then removes shorts and spacing violations in "
        "several passes. These are what's left.",
        "Look at the places in the Violations tab, or with: asic-helper violations RUN_DIR. Fix these "
        "before the ones from Magic, KLayout and LVS, because they often cause those.",
        ("DRT_OPT_ITERS", "FP_CORE_UTIL", "PL_TARGET_DENSITY_PCT"),
    ),
    "DRC": Explanation(
        "The layout breaks manufacturing rules",
        FIX,
        "Design rules say what the factory can make reliably, such as how close wires may be. Magic and "
        "KLayout both check the finished layout. They count differently, so the numbers don't match: "
        "one problem can give dozens of Magic errors.",
        "Look at the places in the Violations tab, or with: asic-helper violations RUN_DIR. If the "
        "router also left violations, fix those first.",
    ),
    "LVS": Explanation(
        "The layout doesn't match the netlist",
        FIX,
        "LVS is layout versus schematic. It works out from the layout which cells are connected, and "
        "compares that with the netlist. A short makes two nets into one, so it shows up here too.",
        "If there are shorts in the Violations tab, fix those first. Otherwise, look in the report "
        "of the Netgen.LVS step for nets and pins that only one side has.",
    ),
    "WIRE-LENGTH": Explanation(
        "No limit set for long wires",
        HARMLESS,
        "LibreLane can warn about wires above some length. No length is set, so it didn't check.",
        "Nothing. Wires that are too long also show up as slew, cap or setup violations.",
        ("WIRE_LENGTH_THRESHOLD",),
    ),
    "VSRC": Explanation(
        "IR drop analysis doesn't know where power comes in",
        HARMLESS,
        "Power wires have resistance, so cells far from the supply get a slightly lower voltage. "
        "That's IR drop. To calculate it exactly, the tool needs to know where power enters the "
        "design. It doesn't, so it made an assumption.",
        "Nothing for a block that goes into a larger chip. For a whole chip, set the locations, "
        "otherwise the IR drop in the results may be too low.",
        ("VSRC_LOC_FILES",),
    ),
    "ANTENNA-PINS": Explanation(
        "Pins without antenna information",
        CHECK,
        "If this block goes into a larger chip, the antenna check there needs to know what's behind "
        "each pin: transistor gates, which need protection, or a driver, which drains charge. These "
        "pins have neither, usually because the block doesn't use the input, or the output is "
        "constant.",
        "Check that you know why these pins are unused. They're listed in report.yaml in the "
        "directory of the step.",
    ),
    # Verilator
    "TIMESCALEMOD": Explanation(
        "Some modules have a timescale and others don't",
        HARMLESS,
        "`timescale sets the unit of delays in simulation. If one file has it, Verilator wants all of "
        "them to. LibreLane also gives it an empty module for each standard cell, and those don't, "
        "so one `timescale in your RTL gives hundreds of warnings.",
        "Remove `timescale from the RTL, and keep it in testbenches. Synthesis ignores it. Or turn "
        "the warning off.",
        ("LINTER_DISABLE_WARNINGS",),
    ),
    "UNUSEDSIGNAL": Explanation(
        "Signal that's never used",
        CHECK,
        "Nothing reads this signal, or some of its bits. Synthesis removes the logic behind it.",
        "Fine if it's on purpose, like a bus signal you don't need. Otherwise it may be a typo, or a "
        "connection you forgot.",
    ),
    "WIDTHTRUNC": Explanation(
        "Value is cut off to fit",
        CHECK,
        "A value has more bits than the signal it's assigned to, or than an array index needs, so the "
        "upper bits are dropped.",
        "Check that the upper bits can't matter, and then make it explicit, as in 4'(value). This is "
        "a common cause of real bugs.",
    ),
    "WIDTHEXPAND": Explanation(
        "Value is extended to fit",
        CHECK,
        "One side has fewer bits than expected, so it's extended: with zeros, or with the sign bit if "
        "the value is signed.",
        "Check that it's extended the way you want, especially with signed values. Then make it "
        "explicit, as in 8'(value).",
    ),
}

_MORE_ROOM = (
    "Give the router more passes, or more room: a lower utilization makes the chip larger, and a lower "
    "density spreads out the cells. With a fixed DIE_AREA, make that larger instead. If the places are "
    "close together, see what's there. Many pins next to each other can be enough."
)
_ROUTER_SETTINGS = ("DRT_OPT_ITERS", "FP_CORE_UTIL", "PL_TARGET_DENSITY_PCT", "DIE_AREA")

# Violations in the layout, the most serious first.
DRC_KINDS = {
    "short": Explanation(
        "Short",
        FIX,
        "Wires of different nets touch, so they become one net and the circuit doesn't work. It's "
        "usually because the router didn't find enough room for both. The spacing violations around "
        "it, and some of the LVS errors, come from the same problem.",
        _MORE_ROOM,
        _ROUTER_SETTINGS,
    ),
    "spacing": Explanation(
        "Too close together",
        FIX,
        "Two shapes on the same layer are closer than the factory can reliably keep apart, so they "
        "might touch on the real chip. They can also be two parts of the same net.",
        _MORE_ROOM,
        _ROUTER_SETTINGS,
    ),
    "width": Explanation(
        "Too narrow",
        FIX,
        "A shape is narrower than the factory can reliably make, so it might be broken on the real "
        "chip. Where wires overlap slightly, the bit that sticks out can be too narrow as well.",
        "If the router left violations in the same place, fix those. Otherwise, see what the shape "
        "belongs to: the power grid has its own widths in the config, and a macro has to be fixed "
        "itself.",
        ("DRT_OPT_ITERS", "PDN_VWIDTH", "PDN_HWIDTH"),
    ),
    "enclosure": Explanation(
        "Not enough metal around a via or contact",
        FIX,
        "The metal has to extend past a via on all sides, so the connection survives if the layers are "
        "slightly misaligned. Here it doesn't extend far enough.",
        "If the router left violations in the same place, fix those. Otherwise, see whether the via "
        "belongs to a signal, the power grid or a macro.",
        ("DRT_OPT_ITERS",),
    ),
    "area": Explanation(
        "Area too small",
        FIX,
        "A piece of metal, or a hole in it, is so small that it may not come out right. It's often a "
        "short bit of wire between two vias.",
        "If the router left violations in the same place, fix those. The router normally makes such "
        "pieces larger by itself, if there's room.",
        _ROUTER_SETTINGS,
    ),
    "grid": Explanation(
        "Off the manufacturing grid",
        FIX,
        "The corners of all shapes have to be on a fine grid, 0.005 um on sky130. This one isn't.",
        "It usually comes from coordinates or sizes in the config, or from a macro. Round them to the "
        "grid.",
        ("DIE_AREA", "CORE_AREA", "PDN_VPITCH", "PDN_HPITCH"),
    ),
    "other": Explanation(
        "Other rule",
        FIX,
        "There's no explanation for this rule yet. Its description is above.",
        "Look up the rule in the documentation of the PDK. For sky130, that's the periphery rules at "
        "skywater-pdk.readthedocs.io.",
    ),
}

ANTENNA = Explanation(
    "Antenna violation",
    FIX,
    "While a chip is made, the wires collect charge from the plasma used for etching. The chip is built "
    "layer by layer, so a long wire can be connected to a transistor gate before the higher layers "
    "connect it to anything that drains the charge. Then it goes through the gate and can damage it. The "
    "more metal there is for the size of the gate, the worse it gets, so the rule limits that ratio.",
    "Let the flow repair it, with a diode next to the gate that drains the charge, or a jumper: a short "
    "detour to a higher layer that splits the wire. If repair is on and some are left, allow more passes "
    "or a larger margin, so it also fixes the ones just below the limit. A smaller chip has shorter "
    "wires.",
    (
        "RUN_ANTENNA_REPAIR",
        "GRT_ANTENNA_REPAIR_ITERS",
        "GRT_ANTENNA_REPAIR_MARGIN",
        "DRT_ANTENNA_REPAIR_ITERS",
        "RUN_HEURISTIC_DIODE_INSERTION",
    ),
)
