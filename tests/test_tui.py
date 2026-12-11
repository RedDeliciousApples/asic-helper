import asyncio
import os
import time
import unittest

from textual.widgets import DataTable, RichLog, Static, TabbedContent

from asic_helper.plan import Request
from asic_helper.tui import AsicHelper
from fake import FakeDesign
from test_violations import write_violations


class TuiTest(FakeDesign, unittest.IsolatedAsyncioTestCase):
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
        if isinstance(widget, RichLog):
            return "\n".join(line.text for line in widget.lines)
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
            self.assertIn("DRC violations: 2", self.text(app, "#violations .summary"))
            self.assertIn("Nets: a, b[3]", self.text(app, "#violations .details"))
            await pilot.press("down", "down")
            await pilot.pause()
            self.assertIn("Net n1 on met1", self.text(app, "#violations .details"))

    async def test_everything_fits_on_the_screen(self):
        app = self.app()
        async with app.run_test(size=(100, 30)) as pilot:
            tabs = {"1": "#messages", "2": "#log", "3": "#results", "4": "#warnings", "5": "#violations"}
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
            for _ in range(5):
                await pilot.press("right")
                await pilot.pause()
                seen.append(tabs.active)
            order = ["log-tab", "results-tab", "warnings-tab", "violations-tab", "messages-tab"]
            self.assertEqual(seen, order)
            await pilot.press("left")
            await pilot.pause()
            self.assertEqual(tabs.active, "violations-tab")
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
