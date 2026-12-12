import asyncio
import signal
import time
import traceback
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from rich.text import Text
from textual import events, on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import (
    Button,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    Log,
    Static,
    TabbedContent,
    TabPane,
)

from . import clipboard, results
from .estimate import Estimate, duration
from .explanations import CHECK, FIX
from .findings import describe, describe_harmless, find_warnings, split_harmless
from .paths import Timing, find_timing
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
from .session import Session
from .stages import POSITIONS, STAGES, Stage, slug
from .text import styled
from .violations import find_violations

LEVEL_STYLES = {"WARNING": "yellow", "ERROR": "bold red", "CRITICAL": "bold red"}
# Only for what's worth noticing, so not for stages that are done.
STATUS_STYLES = {"running": "bold", "not finished": "yellow", "outdated": "yellow"}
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
        self._details: list[str | Callable[[], str]] = []
        self._key: object = []

    def compose(self) -> ComposeResult:
        yield Static("Nothing yet.", classes="summary", markup=False)
        yield DataTable(cursor_type="row")
        with VerticalScroll():
            yield Static(classes="details", markup=False)

    def on_mount(self) -> None:
        self.query_one(DataTable).add_columns(*self._columns)
        self.query_one(DataTable).display = self.query_one(VerticalScroll).display = False

    @property
    def cursor(self) -> int:
        return self.query_one(DataTable).cursor_row

    def show(
        self,
        summary: str,
        rows: list[tuple[Text | str, ...]],
        details: list[str] | list[Callable[[], str]],
        key: object = None,
        cursor: int = 0,
    ) -> None:
        """Details can be functions, which are called when the item is selected. Then there has to be
        a key, that changes whenever they would return something else."""
        if len(rows) > self.MAX_ROWS:
            summary += f"\nOnly the first {self.MAX_ROWS} are shown."
        self.query_one(".summary", Static).update(summary)
        self.query_one(".summary").display = bool(summary)
        if key is None:
            key = details
        if key == self._key:
            return  # keep the cursor where it is
        self._key, self._details = key, details
        table = self.query_one(DataTable)
        table.clear()
        self.query_one(".details", Static).update("")
        # An empty table only raises the question what's missing.
        table.display = self.query_one(VerticalScroll).display = bool(rows)
        for row in rows[: self.MAX_ROWS]:
            table.add_row(*(Text(cell) if isinstance(cell, str) else cell for cell in row))
        if cursor:
            table.move_cursor(row=cursor)

    @on(DataTable.RowHighlighted)
    def show_details(self, event: DataTable.RowHighlighted) -> None:
        event.stop()
        if 0 <= event.cursor_row < len(self._details):
            details = self._details[event.cursor_row]
            self.query_one(".details", Static).update(
                styled(details if isinstance(details, str) else details())
            )
            self.query_one(VerticalScroll).scroll_home(animate=False)


class MessageList(VerticalScroll):
    """A RichLog would do, but its text can't be selected."""

    DEFAULT_CSS = "MessageList Static { width: 1fr; height: auto; }"

    def __init__(self, id: str):
        super().__init__(id=id)
        self.lines: list[Text] = []

    def compose(self) -> ComposeResult:
        yield Static(markup=False)

    def write(self, line: Text) -> None:
        self.lines.append(line)
        self.query_one(Static).update(Text("\n").join(self.lines))
        self.scroll_end(animate=False)

    def clear(self) -> None:
        self.lines = []
        self.query_one(Static).update("")


class SettingsForm(ModalScreen[dict[str, str] | None]):
    """Returns the settings that were changed, or None if it was cancelled."""

    CSS = """
    SettingsForm { align: center middle; }
    #form { width: 90; max-width: 95%; height: auto; max-height: 90%; padding: 1 2;
            background: $surface; border: solid $primary; }
    #form VerticalScroll { height: auto; max-height: 100%; }
    #form .hint { color: $text-muted; margin-bottom: 1; }
    #form Input { height: 1; border: none; background: $boost; }
    #form Input:focus { background: $primary-muted; }
    #form Horizontal { height: auto; margin-top: 1; }
    #form Button { margin-right: 2; }
    """
    BINDINGS = [
        ("escape", "cancel", "Cancel"),
        # With priority, because the box around the fields uses them to scroll.
        Binding("up", "app.focus_previous", "Previous", priority=True),
        Binding("down", "app.focus_next", "Next", priority=True),
    ]
    AUTO_FOCUS = "Input, #run"

    def __init__(self, stage: Stage, values: dict[str, str], note: str):
        super().__init__()
        self._stage, self._values, self._note = stage, values, note

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="form", can_focus=False):
            yield Label(f"{self._stage.name}: settings\n{self._note}\n", markup=False)
            for setting in self._stage.settings:
                yield Label(setting.name)
                yield Input(self._values[setting.name], name=setting.name, select_on_focus=False)
                yield Label(setting.hint, classes="hint", markup=False)
            yield Label(
                "Up and down: move. Enter: run. Escape: cancel.\n"
                "Empty a field to go back to your config file."
            )
            with Horizontal():
                yield Button("Run this stage", variant="primary", id="run")
                yield Button("Cancel", id="cancel")

    def on_input_submitted(self) -> None:
        self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "run":
            self._submit()
        else:
            self.dismiss(None)

    def _submit(self) -> None:
        values = {field.name or "": field.value.strip() for field in self.query(Input)}
        self.dismiss({name: v for name, v in values.items() if v != self._values[name]})

    def action_cancel(self) -> None:
        self.dismiss(None)


class AsicHelper(App[None]):
    TITLE = "asic-helper"
    CSS = """
    #status { height: auto; padding: 0 1; background: $panel; }
    #steps { width: 49; border-right: solid $panel; }
    TabbedContent { width: 1fr; }
    #results { padding: 1; width: 1fr; }
    """
    BINDINGS = [
        ("r", "run_flow", "Run all"),
        ("n", "next_stage", "Next stage"),
        ("e", "edit_stage", "Change a stage"),
        ("c", "run_rest", "Run the rest"),
        ("s", "stop_flow", "Stop"),
        ("y", "copy_tab", "Copy"),
        # With priority, because lists and logs use these keys to scroll sideways.
        Binding("left", "next_tab(-1)", "Previous tab", key_display="←", show=False, priority=True),
        Binding("right", "next_tab(1)", "Next tab", key_display="→", show=False, priority=True),
        Binding("1", "show_tab('messages-tab')", "Messages", show=False),
        Binding("2", "show_tab('log-tab')", "Step log", show=False),
        Binding("3", "show_tab('results-tab')", "Results", show=False),
        Binding("4", "show_tab('warnings-tab')", "Warnings", show=False),
        Binding("5", "show_tab('violations-tab')", "Violations", show=False),
        Binding("6", "show_tab('stages-tab')", "Stages", show=False),
        Binding("7", "show_tab('timing-tab')", "Timing", show=False),
        ("q", "quit", "Quit"),
    ]

    def __init__(self, request: Request):
        super().__init__()
        self.request = request
        self.flow: Flow | None = None  # the current or last one
        self.session: Session | None = None  # the run it belongs to, which can have had more flows
        self.running = False
        self._stop_requested = False
        self._quit_requested = False
        self._expected: Estimate | None = None
        self._stages: tuple[int, int] | None = None  # first and last, if not running everything
        self._steps_started = 0
        self._all_done = False
        self._began = 0.0
        self._current_step = ""
        self._step_dirs: list[Path] = []  # by row
        self._filter = MessageFilter()
        self._errors: list[str] = []
        self._tail: LogTail | None = None

    def compose(self) -> ComposeResult:
        yield Header(icon="")
        yield Static(id="status", markup=False)
        with Horizontal():
            yield DataTable(id="steps", cursor_type="row")
            with TabbedContent():
                with TabPane("Messages", id="messages-tab"):
                    yield MessageList(id="messages")
                with TabPane("Step log", id="log-tab"):
                    yield Log(id="log")
                with TabPane("Results", id="results-tab"), VerticalScroll():
                    yield Static("No results yet.", id="results", markup=False)
                with TabPane("Warnings", id="warnings-tab"):
                    yield Browser(["Verdict", "Code", "Times", "Meaning"], id="warnings")
                with TabPane("Violations", id="violations-tab"):
                    yield Browser(["Layer", "At (um)", "What"], id="violations")
                with TabPane("Stages", id="stages-tab"):
                    yield Browser(["Stage", "Status"], id="stages")
                with TabPane("Timing", id="timing-tab"):
                    yield Browser(["Slack (ns)", "Failing", "Paths from"], id="timing")
        yield Footer(show_command_palette=False)

    def on_mount(self) -> None:
        self.sub_title = str(self.request.config)
        table = self.query_one("#steps", DataTable)
        table.add_column("Step", width=32, key="step")
        table.add_column("Time", width=8, key="time")
        table.focus()
        if run := self.request.existing_run:
            self.session = Session(self.request, run.name)
            self.load_steps()
            self.show_results()
            self.set_status(f"{run.name}: {self.what_next()}")
            self.call_after_refresh(self.show_stage)
        else:
            self.set_status("Press r to run the whole flow, or n to stop after each stage.")
        self.set_interval(0.5, self.refresh_live)
        # The flow is in its own process group, so it would outlive a closed terminal.
        for sig in (signal.SIGTERM, signal.SIGHUP):
            asyncio.get_running_loop().add_signal_handler(sig, self.shut_down)

    # Running

    def action_run_flow(self) -> None:
        if self.refuse_if_running():
            return
        try:
            flow, expected = self.request.plan()
        except PlanError as e:
            self.notify(str(e), severity="error", markup=False)
            return
        # Only this flow overwrites, not a stage that's done again later.
        request = replace(self.request, overwrite=False)
        self.session = Session(request, flow.run_dir.name, fresh=not self.request.from_step)
        self.begin(flow, expected, None)

    def action_next_stage(self) -> None:
        if self.refuse_if_running():
            return
        if self.session is None:
            tag = self.request.tag or datetime.now().strftime("RUN_%Y-%m-%d_%H-%M-%S")
            self.session = Session(self.request, tag, fresh=True)
            if self.request.overwrite:
                self.run_stages(0, 0)
                return
        stage = self.session.next_stage()
        if stage is None:
            self.notify("All stages are done. Select one and press e to do it again.")
        else:
            self.run_stages(stage, stage)

    def action_run_rest(self) -> None:
        if self.refuse_if_running():
            return
        stage = self.session.next_stage() if self.session else 0
        if self.session is None:
            self.action_run_flow()
        elif stage is None:
            self.notify("All stages are done. Select one and press e to do it again.")
        else:
            self.run_stages(stage, len(STAGES) - 1)

    def action_edit_stage(self) -> None:
        if self.refuse_if_running():
            return
        if self.session is None or not results.load_config(self.session.run_dir):
            self.notify("Press n first, to run the first stage.")
            return
        if self.query_one(TabbedContent).active != "stages-tab":
            self.action_show_tab("stages-tab")  # so it's clear which stage it's about
            self.notify("Select a stage, and press e again.")
            return
        index = self.query_one("#stages", Browser).cursor
        stage, ready = STAGES[index], self.session.next_stage()
        if ready is not None and index > ready:
            self.notify(f"{STAGES[ready].name} has to be done first.", severity="warning")
            return
        later = [s.name for i, s in enumerate(STAGES) if i > index and self.session.done(s)]
        note = f"After this, these have to be done again: {', '.join(later)}." if later else ""

        def run(changes: dict[str, str] | None) -> None:
            if changes is not None:
                self.run_stages(index, index, changes)

        self.push_screen(SettingsForm(stage, self.session.values(stage), note), run)

    def run_stages(self, first: int, last: int, changes: dict[str, str] | None = None) -> None:
        assert self.session
        try:
            flow, expected = self.session.start(first, last, changes)
        except PlanError as e:
            self.notify(str(e), severity="error", markup=False)
            return
        self.begin(flow, expected, (first, last))
        if changes:
            flow.log("Changed " + ", ".join(f"{k} to {v or 'default'}" for k, v in changes.items()))

    def refuse_if_running(self) -> bool:
        if self.running:
            self.notify("The flow is already running.", severity="warning")
        return self.running

    def begin(self, flow: Flow, expected: Estimate | None, stages: tuple[int, int] | None) -> None:
        self.flow, self._expected, self._stages = flow, expected, stages
        self.running = True
        self._stop_requested = self._quit_requested = False
        self._began = time.monotonic()
        self._current_step = "Starting LibreLane"
        self._steps_started = 0
        self._filter = MessageFilter()
        self.load_steps(before=STAGES[stages[0]].first if stages else None)
        self.query_one(MessageList).clear()
        self._errors = []
        if not stages or stages[0] == 0:
            self.query_one("#results", Static).update("No results yet.")
            for browser in self.query(Browser):
                browser.show("Nothing yet.", [], [])
        self.refresh_live()
        self.refresh_stages()
        if expected:
            flow.log(f"Estimate {duration(expected.seconds)}, based on run {expected.based_on}")
        self.follow_flow(flow)

    def load_steps(self, before: str | None = None) -> None:
        """List the steps that are already done. With `before`, only those before that step."""
        table = self.query_one("#steps", DataTable)
        table.clear()
        self.query_one("#log", Log).clear()
        self._step_dirs, self._tail = [], None
        for step in self.session.steps() if self.session else []:
            if before and POSITIONS.get(step.slug, 0) >= POSITIONS[slug(before)]:
                break
            took = "-" if step.seconds is None else f"{step.seconds:.1f}s"
            self._step_dirs.append(step.path)
            table.add_row(step.name, Text(took, justify="right"))
        table.move_cursor(row=table.row_count - 1)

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
            self._steps_started += 1
            if any(event.step == stage.first for stage in STAGES):
                self.refresh_stages()
            self._step_dirs.append(event.dir)
            table.add_row(event.step, Text("...", justify="right"))
            if following:  # unless the user went back to look at an earlier step
                table.move_cursor(row=table.row_count - 1)
        elif isinstance(event, StepFinished):
            self.set_step_time(f"{event.seconds:.1f}s")
        elif important:
            text = Text(event.text, style=LEVEL_STYLES.get(event.level, ""))
            self.query_one(MessageList).write(text)
            if event.level in ("ERROR", "CRITICAL"):
                self._errors.append(event.text)

    def flow_ended(self, flow: Flow, error: str) -> None:
        assert self.session
        self.running = False
        self.refresh_bindings()
        self.refresh_log()
        took = duration(time.monotonic() - self._began)
        dropped = self.session.ended(any_steps=self._steps_started > 0)
        stage_done = self._stages is not None and self.session.done(STAGES[self._stages[1]])
        if error:
            self.set_status(f"Couldn't start: {error}")
        elif self._stop_requested:
            self.mark_unfinished_step("stopped", "yellow")
            self.set_status(f"Stopped after {took}. {self.what_next()}")
        elif flow.returncode == 0 or stage_done:
            if self._expected:
                took += f" (estimate was {duration(self._expected.seconds)})"
            errors = "" if flow.returncode == 0 else ", WITH ERRORS,"
            if self._stages and self.session.next_stage() is not None:
                name = STAGES[self._stages[1]].name
                self.set_status(f"{name} done{errors} in {took}. {self.what_next()}")
            else:
                self.set_status(f"Finished{errors} in {took}: {flow.run_dir}")
        else:
            self.mark_unfinished_step("failed", "bold red")
            self.set_status(f"FAILED (exit code {flow.returncode}) after {took}: {flow.run_dir}")

        if self._steps_started:
            self.show_results(with_errors=flow.returncode != 0)
            if self._stages and self._stages[1] < len(STAGES) - 1:
                self.show_stage(self._stages[1])
            elif not self._stop_requested:
                self.action_show_tab("results-tab")
        else:
            self.load_steps()
            if self._step_dirs:
                self.show_results()
            self.action_show_tab("messages-tab")
            if dropped:
                # The first and last messages only say that there were errors.
                reasons = [e for e in self._errors if "is invalid" in e] or self._errors[:1]
                self.set_status(
                    f"LibreLane didn't accept that: {'; '.join(reasons)}\n"
                    "The settings are back as they were, and nothing was done."
                )

    def what_next(self) -> str:
        """Without the keys, as the footer has those."""
        assert self.session
        stage = self.session.next_stage()
        return "All stages are done." if stage is None else f"Next is {STAGES[stage].name}."

    def show_results(self, with_errors: bool = False) -> None:
        assert self.session
        errors = results.error_summary(self.session.run_dir) if with_errors else ""
        summary = results.summary(self.session.run_dir)
        self.query_one("#results", Static).update(styled(f"{errors}\n\n{summary}".lstrip("\n")))
        self.refresh_browsers()

    def show_stage(self, index: int | None = None) -> None:
        """Go to the stage that was done last, if there's no index."""
        assert self.session
        if index is None:
            ready = self.session.next_stage()
            index = max(0, (len(STAGES) if ready is None else ready) - 1)
        self.refresh_stages(index)
        self.action_show_tab("stages-tab")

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

    def refresh_stages(self, cursor: int | None = None) -> None:
        if not self.session:
            return
        session, browser = self.session, self.query_one("#stages", Browser)
        self._all_done = session.next_stage() is None
        self.refresh_bindings()
        statuses = [session.status(i) for i in range(len(STAGES))]
        if self.running:
            # Not the next stage: when one is done again, its old result still counts at first.
            current = next((i for i, s in enumerate(STAGES) if self._current_step in s.steps), None)
            if current is None:
                current = self._stages[0] if self._stages else 0
            statuses[current] = "running"
        if cursor is None:
            cursor = browser.cursor
        changed = ", ".join(f"{name}={value}" for name, value in session.overrides.items())
        browser.show(
            f"Not from your config file: {changed}" if changed else "",
            [
                (stage.name, Text(status, style=STATUS_STYLES.get(status, "")))
                for stage, status in zip(STAGES, statuses)
            ],
            [lambda i=i: session.describe(i) for i in range(len(STAGES))],
            key=(statuses, [step.number for step in session.steps()], self.running, cursor),
            cursor=cursor,
        )

    @work(exclusive=True, group="timing")
    async def refresh_timing(self) -> None:
        """In the background, because the reports are large."""
        if not self.session:
            return

        def load(run_dir: Path) -> tuple[Timing, str]:
            timing = find_timing(run_dir)
            return timing, timing.describe(timing.groups[0]) if timing.groups else ""

        timing, first = await asyncio.to_thread(load, self.session.run_dir)
        details = [lambda g=group: timing.describe(g) for group in timing.groups]
        self.query_one("#timing", Browser).show(
            timing.summary(),
            [
                (
                    Text(f"{g.slack:.2f}", style="bold red" if g.slack < 0 else "", justify="right"),
                    Text(str(g.failing), justify="right"),
                    g.name,
                )
                for g in timing.groups
            ],
            details,
            key=(timing.analysis, first, [(g.name, g.slack) for g in timing.groups]),
        )

    def refresh_browsers(self) -> None:
        if not self.session:
            return
        self.refresh_timing()
        self.refresh_stages()
        run_dir = self.session.run_dir
        attention, harmless = split_harmless(find_warnings(run_dir))
        rows: list[tuple[Text | str, ...]] = [
            (
                Text(f.verdict, style=VERDICT_STYLES.get(f.verdict, "")),
                f.shown_code,
                Text(f.count_text, justify="right"),
                f.title,
            )
            for f in attention
        ]
        details = [describe(f) for f in attention]
        if harmless:
            s = "s" * (len(harmless) != 1)
            rows.append(("", "", "", f"{len(harmless)} harmless warning{s}"))
            details.append(describe_harmless(harmless))
        self.query_one("#warnings", Browser).show(
            "" if attention else "Nothing here needs attention." if harmless else "No warnings.",
            rows,
            details,
        )
        violations = find_violations(run_dir)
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

    @on(DataTable.RowSelected, "#stages DataTable")
    def edit_selected_stage(self) -> None:
        self.action_edit_stage()

    @on(DataTable.RowSelected, "#steps")
    def open_step_log(self) -> None:
        self.action_show_tab("log-tab")

    def action_show_tab(self, tab: str) -> None:
        # The arrow keys should work on the list that goes with the tab. But first, take the focus out
        # of the old tab, because Textual goes back to a tab when something in it gets the focus.
        self.screen_stack[0].set_focus(self.query_one("#steps"))
        self.query_one(TabbedContent).active = tab
        if browsers := self.query_one(f"#{tab}").query(Browser):
            browsers.first().query_one(DataTable).focus()

    def on_text_selected(self, event: events.TextSelected) -> None:
        # This comes after every click, also if it didn't select anything.
        if (self.screen.get_selected_text() or "").strip():
            self.notify("Press Ctrl+C to copy the selected text.", timeout=3)

    def action_copy_tab(self) -> None:
        tab = self.query_one(TabbedContent).active
        if tab == "messages-tab":
            text = "\n".join(line.plain for line in self.query_one(MessageList).lines)
        elif tab == "log-tab":
            text = "\n".join(self.query_one("#log", Log).lines)
        elif tab == "results-tab":
            text = str(self.query_one("#results", Static).content)
        else:
            text = str(self.query_one(f"#{tab} .details", Static).content)
        if text.strip():
            self.copy_to_clipboard(text)
        else:
            self.notify("There's nothing to copy here yet.")

    def copy_to_clipboard(self, text: str) -> None:
        """Textual also calls this, for Ctrl+C. It only asks the terminal, and not all of them listen."""
        if not text.strip():
            return  # don't lose what's on the clipboard
        self._clipboard = text
        self.copy_in_background(text)

    @work(thread=True)
    def copy_in_background(self, text: str) -> None:
        lines = text.count("\n") + 1
        what = "1 line" if lines == 1 else f"{lines} lines"
        if clipboard.copy(text):
            self.call_from_thread(self.notify, f"Copied {what}.", timeout=3)
        else:
            self.call_from_thread(super().copy_to_clipboard, text)
            hint = f"Asked the terminal to copy {what}."
            if program := clipboard.missing_program():
                hint += f" If you can't paste it, install {program}."
            self.call_from_thread(self.notify, hint, timeout=6)

    def action_next_tab(self, step: int) -> None:
        tabs = [pane.id for pane in self.query(TabPane)]
        current = tabs.index(self.query_one(TabbedContent).active)
        self.action_show_tab(tabs[(current + step) % len(tabs)])

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        # Not behind the settings form or the command palette, which need these keys themselves.
        ours = {
            "next_tab", "show_tab", "run_flow", "next_stage", "edit_stage", "run_rest", "stop_flow",
            "copy_tab",
        }  # fmt: skip
        if len(self.screen_stack) > 1:
            return action not in ours
        # The footer only shows keys that do something now.
        if action == "stop_flow":
            return self.running
        if action in {"run_flow", "next_stage", "edit_stage", "run_rest"} and self.running:
            return False
        if action in {"next_stage", "run_rest"}:
            return not self._all_done
        if action == "edit_stage":
            return self.session is not None
        return True

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        if self.running and event.pane.query(Browser):
            self.refresh_browsers()


def run_tui(request: Request) -> int:
    if not request.existing_run:
        request.plan()  # complain about bad arguments before taking over the screen
    app = AsicHelper(request)
    try:
        app.run()
    finally:
        if app.flow:
            app.flow.stop()  # in case the app crashed
    return app.return_code or 0
