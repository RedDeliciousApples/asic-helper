import asyncio
import os
import time
import unittest
import unittest.mock

from textual.widgets import DataTable, Static, TabbedContent

from asic_helper.plan import Request
from asic_helper.runner import Flow
from asic_helper.tui import AsicHelper, MessageList
from fake import FakeDesign
from test_paths import write_timing
from test_violations import write_violations


class TuiTest(FakeDesign, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        # Don't wait 3 seconds for the tool that ignores interrupts.
        patch = unittest.mock.patch.object(Flow.stop, "__defaults__", (0.2,))
        patch.start()
        self.addCleanup(patch.stop)

    def app(self):
        return AsicHelper(Request(self.design, tag="t"))

    async def wait_for(self, pilot, condition):
        deadline = time.monotonic() + 10
        while not condition():
            self.assertLess(time.monotonic(), deadline, "timed out")
            await pilot.pause(0.02)
        await pilot.pause()

    def text(self, app, selector):
        widget = app.query_one(selector)
        if isinstance(widget, Static):
            return str(widget.content)
        if isinstance(widget, MessageList):
            return "\n".join(line.plain for line in widget.lines)
        return "\n".join(widget.lines)

    def steps(self, app):
        table = app.query_one("#steps", DataTable)
        return [tuple(str(cell) for cell in table.get_row_at(i)) for i in range(table.row_count)]

    async def test_successful_run(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("r")
            await self.wait_for(pilot, lambda: app.flow and not app.running)
            names = [name for name, _ in self.steps(app)]
            self.assertEqual(names, ["Verilator.Lint", "OpenROAD.CTS", "Checker.LVS-1"])
            self.assertTrue(all(took.endswith("s") for _, took in self.steps(app)))
            self.assertIn("Finished", self.text(app, "#status"))
            self.assertEqual(app.query_one(TabbedContent).active, "results-tab")
            self.assertIn("2  <-- ss", self.text(app, "#results"))
            self.assertNotIn("noisy", self.text(app, "#messages"))
            self.assertIn("* ss", self.text(app, "#messages"))

            # Going up to a step and pressing enter opens its log.
            await pilot.press("up", "enter")
            await pilot.pause()
            self.assertEqual(app.query_one(TabbedContent).active, "log-tab")
            self.assertIn("cts says hello", self.text(app, "#log"))
            self.assertNotIn("lint says hello", self.text(app, "#log"))

            # This tag is taken now, so running again is refused and changes nothing.
            await pilot.press("r")
            await pilot.pause()
            self.assertFalse(app.running)
            self.assertEqual(len(self.steps(app)), 3)

    async def test_warnings_are_explained(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("r")
            await self.wait_for(pilot, lambda: app.flow and not app.running)
            await pilot.press("4")
            await pilot.pause()
            # The most serious one is first.
            self.assertIn("* ss", self.text(app, "#warnings .details"))
            self.assertIn("longer clock period", self.text(app, "#warnings .details"))
            await pilot.press("down")
            await pilot.pause()
            self.assertIn("something [new]", self.text(app, "#warnings .details"))
            self.assertIn("no explanation for this one yet", self.text(app, "#warnings .details"))
            await pilot.press("down")
            await pilot.pause()
            self.assertIn("VGND and VPWR", self.text(app, "#warnings .details"))

    async def test_timing(self):
        self.use_staged_librelane()
        write_timing(self.design / "runs" / "t")
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            table = app.query_one("#timing DataTable")
            await self.wait_for(pilot, lambda: table.row_count == 2)
            self.assertIn("1 setup path fails", self.text(app, "#timing .summary"))
            self.assertEqual(str(table.get_row_at(0)[2]), "dma.regs.channel")
            await pilot.press("7")
            await pilot.pause()
            self.assertIn("Slack -0.71 ns", self.text(app, "#timing .details"))
            await pilot.press("down")
            await pilot.pause()
            self.assertIn("nothing to change", self.text(app, "#timing .details"))

    async def test_violations_can_be_browsed(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("5")
            self.assertIn("Nothing yet", self.text(app, "#violations .summary"))
            await pilot.press("r")
            await self.wait_for(pilot, lambda: app.flow and not app.running)
            # The fake flow has no routing, so add it, and look again.
            write_violations(self.design / "runs" / "t")
            app.refresh_browsers()
            await pilot.press("5")
            await pilot.pause()
            self.assertIn("DRC violations in 2 places", self.text(app, "#violations .summary"))
            self.assertIn("Nets: a, b[3]", self.text(app, "#violations .details"))
            await pilot.press("down", "down")
            await pilot.pause()
            self.assertIn("Net n1 on met1", self.text(app, "#violations .details"))

    async def test_everything_fits_on_the_screen(self):
        app = self.app()
        async with app.run_test(size=(100, 30)) as pilot:
            tabs = {"1": "#messages", "2": "#log", "3": "#results", "4": "#warnings", "5": "#violations",
                    "6": "#stages", "7": "#timing"}
            for key, selector in tabs.items():
                await pilot.press(key)
                await pilot.pause()
                region = app.query_one(selector).region
                self.assertGreater(region.width, 0)
                self.assertLessEqual(region.right, 100, selector)

    async def test_arrow_keys_switch_tabs(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            tabs = app.query_one(TabbedContent)
            seen = []
            for _ in range(7):
                await pilot.press("right")
                await pilot.pause()
                seen.append(tabs.active)
            order = ["log", "results", "warnings", "violations", "stages", "timing"]
            order.append("messages")
            self.assertEqual(seen, [f"{name}-tab" for name in order])
            await pilot.press("left")
            await pilot.pause()
            self.assertEqual(tabs.active, "timing-tab")
            # Also when a log has the focus.
            await pilot.press("2")
            await pilot.pause()
            await pilot.click("#log")
            await pilot.pause()
            self.assertEqual(app.focused.id, "log")
            await pilot.press("right")
            await pilot.pause()
            self.assertEqual(tabs.active, "results-tab")

            # In the command palette, they move the text cursor.
            await pilot.press("ctrl+p")
            await pilot.pause()
            await pilot.press("a", "b", "left", "c")
            await pilot.pause()
            self.assertEqual(app.screen.query_one("Input").value, "acb")
            self.assertEqual(tabs.active, "results-tab")

    async def test_failed_run(self):
        os.environ["FAKE_MODE"] = "fail"
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("r")
            await self.wait_for(pilot, lambda: app.flow and not app.running)
            self.assertEqual(self.steps(app), [("Verilator.Lint", "failed")])
            self.assertIn("FAILED (exit code 2)", self.text(app, "#status"))
            self.assertIn("no such signal", self.text(app, "#results"))

    async def test_error_saved_for_the_end_is_not_blamed_on_the_last_step(self):
        os.environ["FAKE_MODE"] = "fail-late"
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("r")
            await self.wait_for(pilot, lambda: app.flow and not app.running)
            self.assertIn("FAILED", self.text(app, "#status"))
            self.assertNotIn("failed", [took for _, took in self.steps(app)])

    async def test_crash_is_logged(self):
        app = self.app()
        with self.assertRaises(ZeroDivisionError):
            async with app.run_test() as pilot:
                app.call_later(lambda: 1 / 0)
                await pilot.pause()
        log = (self.design / "asic-helper-logs" / "tui.log").read_text()
        self.assertIn("ZeroDivisionError", log)

    async def ended(self, app, pilot):
        """Wait for a flow that was just started. The last one may have been a while ago."""
        calls = self.design / "calls"
        self.flows = getattr(self, "flows", 0) + 1
        await self.wait_for(
            pilot,
            lambda: calls.exists()
            and len(calls.read_text().splitlines()) == self.flows
            and not app.running,
        )

    def stages(self, app):
        table = app.query_one("#stages DataTable")
        return [str(table.get_row_at(i)[1]) for i in range(table.row_count)]

    async def test_interactive(self):
        self.use_staged_librelane()
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("e")  # nothing to change yet
            self.assertEqual(len(app.screen_stack), 1)
            for _ in range(3):
                await pilot.press("n")
                await self.ended(app, pilot)
            self.assertEqual(self.stages(app)[:4], ["done", "done", "done", "next"])
            self.assertEqual(app.query_one(TabbedContent).active, "stages-tab")
            self.assertIn("Power grid done", self.text(app, "#status"))
            self.assertIn("power and ground straps", self.text(app, "#stages .details"))
            self.assertEqual(len(self.steps(app)), 23)

            # The stage that was just done is selected. Keys go to the form, not the app.
            await pilot.press("e")
            await pilot.pause()
            fields = {field.name: field for field in app.screen.query("Input")}
            self.assertEqual(app.focused, fields["PDN_VPITCH"])
            await pilot.press("end", "2", "left", "right", "3", "enter")
            await self.ended(app, pilot)
            self.assertIn("PDN_VPITCH=123", (self.design / "calls").read_text())
            self.assertIn("Not from your config file: PDN_VPITCH=123", self.text(app, "#stages .summary"))
            self.assertRegex(self.text(app, "#stages .details"), r"PDN_VPITCH +1 +123\n")
            self.assertEqual(len(self.steps(app)), 23)  # the outdated ones aren't listed

            # Something LibreLane refuses.
            await pilot.press("e")
            await pilot.pause()
            await pilot.press("end", *["backspace"] * 3, "b", "a", "d", "enter")
            await self.ended(app, pilot)
            self.assertEqual(app.query_one(TabbedContent).active, "messages-tab")
            self.assertIn("invalid", self.text(app, "#messages"))
            self.assertIn("didn't accept that: Value provided is invalid", self.text(app, "#status"))
            self.assertEqual(app.session.overrides, {"PDN_VPITCH": "123"})
            self.assertEqual(len(self.steps(app)), 23)

            # Up and down go through the fields.
            await pilot.press("6", "e")
            await pilot.pause()
            await pilot.press("down", "down")
            self.assertEqual(app.focused.name, "PDN_VWIDTH")
            await pilot.press("up")
            self.assertEqual(app.focused.name, "PDN_HPITCH")
            await pilot.press("up", "up")
            self.assertEqual(app.focused.id, "cancel")
            await pilot.press("escape")
            await pilot.pause()

            # Cancelling does nothing.
            calls = (self.design / "calls").read_text()
            await pilot.press("6", "e")
            await pilot.pause()
            await pilot.press("9", "escape")
            await pilot.pause()
            self.assertEqual(len(app.screen_stack), 1)
            self.assertEqual((self.design / "calls").read_text(), calls)

            await pilot.press("c")
            await self.ended(app, pilot)
            self.assertEqual(set(self.stages(app)), {"done"})
            self.assertIn("Finished", self.text(app, "#status"))

    async def test_the_stage_that_is_done_again_is_shown_as_running(self):
        self.use_staged_librelane()
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            for _ in range(3):
                await pilot.press("n")
                await self.ended(app, pilot)
            seen = []
            refresh = app.refresh_stages

            def spy(*args):
                refresh(*args)
                if app.running:
                    seen.append(self.stages(app))

            with unittest.mock.patch.object(app, "refresh_stages", spy):
                app.run_stages(2, 2)
                await self.ended(app, pilot)
            self.assertTrue(seen)
            for statuses in seen:
                self.assertEqual([i for i, s in enumerate(statuses) if s == "running"], [2])

    async def test_footer_only_has_keys_that_do_something(self):
        def keys():
            return {b.binding.key for b in app.screen.active_bindings.values() if b.binding.show}

        self.use_staged_librelane()
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            self.assertEqual(keys() & set("rnecs"), set("rnc"))
            await pilot.press("n")
            await self.ended(app, pilot)
            self.assertEqual(keys() & set("rnecs"), set("rnec"))
            await pilot.press("c")
            await self.ended(app, pilot)
            self.assertEqual(keys() & set("rnecs"), set("re"))
            app.running = True
            app.refresh_bindings()
            await pilot.pause()
            self.assertEqual(keys() & set("rnecs"), set("s"))
            app.running = False

    async def test_flow_ends_behind_the_command_palette(self):
        self.use_staged_librelane()
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("n", "ctrl+p")
            await self.ended(app, pilot)
            await pilot.press("escape")
            await pilot.pause()
            self.assertEqual(self.stages(app)[:2], ["done", "next"])

    async def test_copy(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("r")
            await self.wait_for(pilot, lambda: app.flow and not app.running)
            for key, text in [("1", "* ss"), ("3", "Setup violations"), ("4", "longer clock period")]:
                await pilot.press(key, "y")
                await self.wait_for(pilot, lambda: text in self.clipboard())
            await pilot.press("1", "2", "up", "y")
            await self.wait_for(pilot, lambda: "cts says hello" in self.clipboard())

            # Select with the mouse, and press Ctrl+C.
            await pilot.press("3")
            await pilot.pause()
            await pilot.mouse_down("#results", offset=(3, 3))
            await pilot.hover("#results", offset=(19, 3))
            await pilot.mouse_up("#results", offset=(19, 3))
            await pilot.press("ctrl+c")
            await self.wait_for(pilot, lambda: self.clipboard().startswith("Setup violations"))
            self.assertEqual(self.clipboard().count("\n"), 0)

            # The same for messages. A click alone doesn't select or copy anything.
            await pilot.press("1")
            await pilot.pause()
            await pilot.mouse_down("#messages", offset=(0, 1))
            await pilot.hover("#messages", offset=(5, 1))
            await pilot.mouse_up("#messages", offset=(5, 1))
            await pilot.press("ctrl+c")
            await self.wait_for(pilot, lambda: self.clipboard() == "Setup ")
            with unittest.mock.patch.object(app, "notify") as notify:
                await pilot.click("#messages", offset=(3, 1))
                await pilot.pause()
                app.copy_to_clipboard("")
                await pilot.pause(0.1)
                notify.assert_not_called()
            self.assertEqual(self.clipboard(), "Setup ")

            # Without a program for it, ask the terminal.
            with unittest.mock.patch("asic_helper.clipboard.copy_command", return_value=None):
                with unittest.mock.patch.object(app._driver, "write") as write:
                    await pilot.press("y")
                    await self.wait_for(
                        pilot, lambda: any("]52;c;" in str(c) for c in write.call_args_list)
                    )

    async def test_open_an_existing_run(self):
        self.use_staged_librelane()
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("n")
            await self.ended(app, pilot)
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            self.assertIn("t: Next is Floorplan", self.text(app, "#status"))
            self.assertEqual(self.stages(app)[:2], ["done", "next"])
            self.assertEqual(len(self.steps(app)), 12)
            await pilot.press("n")
            await self.ended(app, pilot)
            self.assertEqual(self.stages(app)[:3], ["done", "done", "next"])

    async def start_hanging_run(self, app, pilot):
        os.environ["FAKE_MODE"] = "hang"
        await pilot.press("r")
        await self.wait_for(pilot, (self.design / "child_pid").exists)

    async def test_stop_while_running(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await self.start_hanging_run(app, pilot)
            with (self.design / "runs/t/02-openroad-cts/openroad-cts.log").open("a") as log:
                log.write("more output\n")
            await self.wait_for(pilot, lambda: "more output" in self.text(app, "#log"))
            await pilot.press("s")
            await self.wait_for(pilot, lambda: not app.running)
            self.assertEqual(self.steps(app)[-1], ("OpenROAD.CTS", "stopped"))
            self.assertIn("Stopping LibreLane", app.flow.log_path.read_text())
            self.assertFalse(self.child_is_running())

    async def test_quit_while_running_asks_first_and_stops_the_flow(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await self.start_hanging_run(app, pilot)
            await pilot.press("q")
            await pilot.pause()
            self.assertTrue(app.running)
            await pilot.press("q")
            await asyncio.wait_for(asyncio.to_thread(self.wait_until_child_is_gone), 10)
            await self.wait_for(pilot, lambda: not app.running)
        self.assertFalse(self.child_is_running())

    def wait_until_child_is_gone(self):
        while self.child_is_running():
            time.sleep(0.05)
