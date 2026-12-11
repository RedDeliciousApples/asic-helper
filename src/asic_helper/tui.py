import asyncio
import signal
import time
import traceback
from pathlib import Path

from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import DataTable, Footer, Header, Log, RichLog, Static, TabbedContent, TabPane

from . import results
from .estimate import Estimate, duration
from .explanations import CHECK, FIX
from .findings import describe, find_warnings
from .plan import PlanError, Request
from .runner import (
    LOG_DIR,
    Event,
    Flow,
    LibreLaneNotFound,
    MessageFilter,
    StepFinished,
    StepStarted,
    log_line,
)
from .violations import find_violations

LEVEL_STYLES = {"WARNING": "yellow", "ERROR": "bold red", "CRITICAL": "bold red"}
VERDICT_STYLES = {FIX: "bold red", CHECK: "yellow"}
MAX_LOG_BYTES = 500_000  # of a step's log when it's opened; detailed routing's can be huge


class LogTail:
    """Reads what's been added to a step's logs since the last read."""

    def __init__(self, step_dir: Path):
        self._dir = step_dir
        self._offsets: dict[Path, int] = {}

    def read(self) -> str:
        chunks = []
        for path in sorted(self._dir.glob("*.log")):
            size = path.stat().st_size
            if path not in self._offsets:
                self._offsets[path] = max(0, size - MAX_LOG_BYTES)
                chunks.append(f"── {path.name} ──\n")
            if size > self._offsets[path]:
                with path.open("rb") as file:
                    file.seek(self._offsets[path])
                    data = file.read()
                self._offsets[path] += len(data)
                chunks.append(data.decode(errors="replace"))
        return "".join(chunks)


class Browser(Vertical):
    """A list, with the details of the selected item below it."""

    DEFAULT_CSS = """
    Browser DataTable { height: 1fr; }
    Browser .summary { padding: 0 1; }
    Browser VerticalScroll { height: 2fr; border-top: solid $panel; }
    Browser .details { padding: 1; width: 1fr; }
    """
    MAX_ROWS = 1000

    def __init__(self, columns: list[str], id: str):
        super().__init__(id=id)
        self._columns = columns
        self._details: list[str] = []

    def compose(self) -> ComposeResult:
        yield Static("Nothing yet.", classes="summary", markup=False)
        yield DataTable(cursor_type="row")
        with VerticalScroll():
            yield Static(classes="details", markup=False)

    def on_mount(self) -> None:
        self.query_one(DataTable).add_columns(*self._columns)

    def show(self, summary: str, rows: list[tuple[Text | str, ...]], details: list[str]) -> None:
        if len(rows) > self.MAX_ROWS:
            summary += f"\nOnly the first {self.MAX_ROWS} are shown."
        self.query_one(".summary", Static).update(summary)
        if details == self._details:
            return  # keep the cursor where it is
        self._details = details
        table = self.query_one(DataTable)
        table.clear()
        self.query_one(".details", Static).update("")
        for row in rows[: self.MAX_ROWS]:
            table.add_row(*(Text(cell) if isinstance(cell, str) else cell for cell in row))

    @on(DataTable.RowHighlighted)
    def show_details(self, event: DataTable.RowHighlighted) -> None:
        event.stop()
        if 0 <= event.cursor_row < len(self._details):
            self.query_one(".details", Static).update(self._details[event.cursor_row])
            self.query_one(VerticalScroll).scroll_home(animate=False)


class AsicHelper(App[None]):
    TITLE = "asic-helper"
    CSS = """
    #status { height: auto; padding: 0 1; background: $panel; }
    #steps { width: 49; border-right: solid $panel; }
    TabbedContent { width: 1fr; }
    #results { padding: 1; width: 1fr; }
    """
    BINDINGS = [
        ("r", "run_flow", "Run"),
        ("s", "stop_flow", "Stop"),
        # With priority, because lists and logs use these keys to scroll sideways.
        Binding("left", "next_tab(-1)", "Previous tab", key_display="←", priority=True),
        Binding("right", "next_tab(1)", "Next tab", key_display="→", priority=True),
        Binding("1", "show_tab('messages-tab')", "Messages", show=False),
        Binding("2", "show_tab('log-tab')", "Step log", show=False),
        Binding("3", "show_tab('results-tab')", "Results", show=False),
        Binding("4", "show_tab('warnings-tab')", "Warnings", show=False),
        Binding("5", "show_tab('violations-tab')", "Violations", show=False),
        ("q", "quit", "Quit"),
    ]

    def __init__(self, request: Request):
        super().__init__()
        self.request = request
        self.flow: Flow | None = None  # the current or last run
        self.running = False
        self._stop_requested = False
        self._quit_requested = False
        self._expected: Estimate | None = None
        self._began = 0.0
        self._current_step = ""
        self._step_dirs: list[Path] = []  # by row
        self._filter = MessageFilter()
        self._tail: LogTail | None = None

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static(id="status", markup=False)
        with Horizontal():
            yield DataTable(id="steps", cursor_type="row")
            with TabbedContent():
                with TabPane("Messages", id="messages-tab"):
                    yield RichLog(id="messages", wrap=True)
                with TabPane("Step log", id="log-tab"):
                    yield Log(id="log")
                with TabPane("Results", id="results-tab"), VerticalScroll():
                    yield Static("No results yet.", id="results", markup=False)
                with TabPane("Warnings", id="warnings-tab"):
                    yield Browser(["Verdict", "Code", "Times", "Meaning"], id="warnings")
                with TabPane("Violations", id="violations-tab"):
                    yield Browser(["Layer", "At (um)", "What"], id="violations")
        yield Footer()

    def on_mount(self) -> None:
        self.sub_title = str(self.request.config)
        table = self.query_one("#steps", DataTable)
        table.add_column("Step", width=32, key="step")
        table.add_column("Time", width=8, key="time")
        table.focus()
        self.set_status("Press r to run the flow.")
        self.set_interval(0.5, self.refresh_live)
        # The flow is in its own process group, so it would outlive a closed terminal.
        for sig in (signal.SIGTERM, signal.SIGHUP):
            asyncio.get_running_loop().add_signal_handler(sig, self.shut_down)

    # Running

    def action_run_flow(self) -> None:
        if self.running:
            self.notify("The flow is already running.", severity="warning")
            return
        try:
            flow, self._expected = self.request.plan()
        except PlanError as e:
            self.notify(str(e), severity="error", markup=False)
            return

        self.flow = flow
        self.running = True
        self._stop_requested = self._quit_requested = False
        self._began = time.monotonic()
        self._current_step = "Starting LibreLane"
        self._filter = MessageFilter()
        self._step_dirs = []
        self._tail = None
        self.query_one("#steps", DataTable).clear()
        self.query_one("#messages", RichLog).clear()
        self.query_one("#log", Log).clear()
        self.query_one("#results", Static).update("No results yet.")
        for browser in self.query(Browser):
            browser.show("Nothing yet.", [], [])
        self.refresh_live()
        if self._expected:
            flow.log(
                f"Estimate {duration(self._expected.seconds)}, based on run {self._expected.based_on}"
            )
        self.follow_flow(flow)

    @work(thread=True)
    def follow_flow(self, flow: Flow) -> None:
        error = ""
        try:
            for event in flow.run():
                self.call_from_thread(self.handle_flow_event, event)
        except LibreLaneNotFound as e:
            error = str(e)
        self.call_from_thread(self.flow_ended, flow, error)

    def handle_flow_event(self, event: Event) -> None:
        table = self.query_one("#steps", DataTable)
        important = self._filter.wants(event)
        if isinstance(event, StepStarted):
            following = table.cursor_row >= table.row_count - 1
            self._current_step = event.step
            self._step_dirs.append(event.dir)
            table.add_row(event.step, Text("...", justify="right"))
            if following:  # unless the user went back to look at an earlier step
                table.move_cursor(row=table.row_count - 1)
        elif isinstance(event, StepFinished):
            self.set_step_time(f"{event.seconds:.1f}s")
        elif important:
            text = Text(event.text, style=LEVEL_STYLES.get(event.level, ""))
            self.query_one("#messages", RichLog).write(text)

    def flow_ended(self, flow: Flow, error: str) -> None:
        self.running = False
        self.refresh_log()
        took = duration(time.monotonic() - self._began)
        if error:
            self.set_status(f"Couldn't start: {error}")
        elif self._stop_requested:
            self.mark_unfinished_step("stopped", "yellow")
            self.set_status(f"Stopped after {took}. Finished steps are kept in {flow.run_dir}")
        elif flow.returncode == 0:
            if self._expected:
                took += f" (estimate was {duration(self._expected.seconds)})"
            self.set_status(f"Finished in {took}: {flow.run_dir}")
        else:
            self.mark_unfinished_step("failed", "bold red")
            self.set_status(f"FAILED (exit code {flow.returncode}) after {took}: {flow.run_dir}")

        if self._step_dirs:
            errors = results.error_summary(flow.run_dir) if flow.returncode != 0 else ""
            summary = results.summary(flow.run_dir)
            self.query_one("#results", Static).update(f"{errors}\n\n{summary}".lstrip("\n"))
            self.refresh_browsers()
            if not self._stop_requested:
                self.action_show_tab("results-tab")

    def action_stop_flow(self) -> None:
        if self.running and self.flow and not self._stop_requested:
            self._stop_requested = True
            self.refresh_live()
            self.run_worker(self.flow.stop, thread=True)

    async def action_quit(self) -> None:
        if self.running and not self._quit_requested:
            self._quit_requested = True
            self.notify("The flow is still running. Press q again to stop it and quit.")
            return
        self.shut_down()

    def shut_down(self) -> None:
        self.action_stop_flow()
        self.run_worker(self.exit_when_stopped())

    async def exit_when_stopped(self) -> None:
        # Leaving earlier would strand the thread that follows the flow.
        while self.running:
            await asyncio.sleep(0.05)
        self.exit()

    def _handle_exception(self, error: Exception) -> None:
        """Textual calls this for a crash. It prints the traceback, but doesn't save it."""
        config = self.request.config
        design = config if config.is_dir() else config.parent
        path = self.flow.log_path if self.flow else design / LOG_DIR / "tui.log"
        log_line(path, "The TUI crashed\n" + "".join(traceback.format_exception(error)))
        super()._handle_exception(error)

    # Display

    def refresh_live(self) -> None:
        self.refresh_log()
        if not self.running:
            return
        if self._stop_requested:
            self.set_status("Stopping...")
            return
        elapsed = duration(time.monotonic() - self._began)
        if self._expected:
            elapsed += f" of about {duration(self._expected.seconds)}"
        self.set_status(f"{self._current_step}  |  {elapsed}")

    def refresh_log(self) -> None:
        if self._tail and (text := self._tail.read()):
            self.query_one("#log", Log).write(text)

    def set_status(self, text: str) -> None:
        self.query_one("#status", Static).update(text)

    def set_step_time(self, text: str, style: str = "") -> None:
        table = self.query_one("#steps", DataTable)
        if table.row_count:
            cell = Text(text, style=style, justify="right")
            table.update_cell_at((table.row_count - 1, 1), cell)

    def mark_unfinished_step(self, text: str, style: str) -> None:
        # LibreLane saves some errors for the end, so the last step isn't always the one that failed.
        if self._step_dirs and not (self._step_dirs[-1] / "state_out.json").exists():
            self.set_step_time(text, style)

    def refresh_browsers(self) -> None:
        if not self.flow:
            return
        findings = find_warnings(self.flow.run_dir)
        self.query_one("#warnings", Browser).show(
            "The most serious ones are first." if findings else "No warnings.",
            [
                (
                    Text(f.verdict, style=VERDICT_STYLES.get(f.verdict, "")),
                    f.code or "-",
                    Text(f.count_text, justify="right"),
                    f.title,
                )
                for f in findings
            ],
            [describe(f) for f in findings],
        )
        violations = find_violations(self.flow.run_dir)
        self.query_one("#violations", Browser).show(
            violations.summary(),
            [(v.layer, v.location, v.title) for v in violations.all],
            [violations.describe(v) for v in violations.all],
        )

    @on(DataTable.RowHighlighted, "#steps")
    def show_step_log(self, event: DataTable.RowHighlighted) -> None:
        if 0 <= event.cursor_row < len(self._step_dirs):
            self.query_one("#log", Log).clear()
            self._tail = LogTail(self._step_dirs[event.cursor_row])
            self.refresh_log()

    @on(DataTable.RowSelected, "#steps")
    def open_step_log(self) -> None:
        self.action_show_tab("log-tab")

    def action_show_tab(self, tab: str) -> None:
        self.query_one(TabbedContent).active = tab
        # So the arrow keys work on the list that goes with the tab.
        browsers = self.query_one(f"#{tab}").query(Browser)
        (browsers.first().query_one(DataTable) if browsers else self.query_one("#steps")).focus()

    def action_next_tab(self, step: int) -> None:
        tabs = [pane.id for pane in self.query(TabPane)]
        current = tabs.index(self.query_one(TabbedContent).active)
        self.action_show_tab(tabs[(current + step) % len(tabs)])

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        # The command palette has a text field, which needs the arrow keys itself.
        return not (action == "next_tab" and len(self.screen_stack) > 1)

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        if self.running and event.pane.query(Browser):
            self.refresh_browsers()


def run_tui(request: Request) -> int:
    request.plan()  # complain about bad arguments before taking over the screen
    app = AsicHelper(request)
    try:
        app.run()
    finally:
        if app.flow:
            app.flow.stop()  # in case the app crashed
    return app.return_code or 0
