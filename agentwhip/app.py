"""The terminal dashboard (Textual)."""
from __future__ import annotations

from rich.text import Text
from textual.app import App, ComposeResult
from textual.containers import Horizontal
from textual.widgets import DataTable, Footer, Header, RichLog, Static

from .manager import FAILED, IDLE, STUCK, WORKING, Manager

STATUS_STYLE = {IDLE: "dim", WORKING: "green", STUCK: "bold red", FAILED: "bold white on red", "retired": "dim strike"}
EVENT_STYLE = {
    "KILL": "bold red", "CRASH": "bold red", "REPLACE": "bold cyan", "WHIP": "bold yellow",
    "DONE": "green", "SPAWN": "blue", "GIVEUP": "bold magenta", "ERROR": "bold white on red",
    "INFO": "dim", "CULL": "bold magenta", "RESTORE": "bold cyan", "PROPOSE": "bold yellow", "SAVE": "cyan",
    "REVIEW": "bold green",
    "CREDIT": "bold yellow",
    "AUDIT": "bold magenta",
    "SWARM": "bold green",
}
COLUMNS = [
    ("agent", "Agent", 12), ("role", "Role", 11), ("status", "Status", 8),
    ("task", "Task", 34), ("progress", "Progress", 16), ("time", "Time", 7),
    ("speed", "Speed", 9), ("share", "Budget", 7), ("whip", "Whip", 9),
    ("match", "On-task", 8), ("kills", "Kills", 5),
]


def _bar(frac: float, width: int = 10) -> str:
    full = int(round(frac * width))
    return "█" * full + "░" * (width - full) + f" {frac:4.0%}"


def _clock(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


class WhipApp(App):
    TITLE = "AgentWhip"
    CSS = """
    #summary { height: 1; padding: 0 1; background: $boost; }
    #agents { height: auto; max-height: 60%; }
    #bottom { height: 1fr; }
    #output { width: 2fr; border: round $primary; padding: 0 1; }
    #events { width: 3fr; border: round $warning; }
    """
    BINDINGS = [
        ("w", "whip", "Whip"),
        ("c", "calm", "Calm"),
        ("x", "incinerate", "Incinerate"),
        ("a", "toggle_auto", "Auto-incinerate on/off"),
        ("k", "cull", "Cull proposed"),
        ("u", "uncull", "Undo cull"),
        ("q", "quit", "Quit"),
    ]

    def __init__(self, manager: Manager, demo: bool = False, culler=None):
        super().__init__()
        self.manager = manager
        self.culler = culler
        self.sub_title = "demo mode (mock agents)" if demo else "live"
        self._events_shown = 0

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static(id="summary")
        yield DataTable(id="agents", cursor_type="row", zebra_stripes=True)
        with Horizontal(id="bottom"):
            yield Static(id="output")
            yield RichLog(id="events", wrap=True)
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        for key, label, width in COLUMNS:
            table.add_column(label, key=key, width=width)
        for agent in self.manager.agents:
            table.add_row(*[""] * len(COLUMNS), key=agent.spec.name)
        self.query_one("#events").border_title = "Event log (kills, replacements, whips)"
        table.focus()
        self.set_interval(0.25, self.step)
        self.step()

    def on_unmount(self) -> None:
        self.manager.shutdown()

    # ------------------------------------------------------------ actions
    def _selected(self):
        row = self.query_one(DataTable).cursor_row
        agents = self.manager.agents
        return agents[row] if 0 <= row < len(agents) else None

    def action_whip(self) -> None:
        if agent := self._selected():
            self.manager.whip(agent)
            self.render_view()

    def action_calm(self) -> None:
        if agent := self._selected():
            self.manager.calm(agent)
            self.render_view()

    def action_incinerate(self) -> None:
        if agent := self._selected():
            self.manager.incinerate(agent, "ordered by operator")
            self.render_view()

    def action_cull(self) -> None:
        if self.culler:
            self.culler.confirm()
        else:
            self.manager.log("INFO", None, "culling is off: add a [cull] section to the config")
        self.render_view()

    def action_uncull(self) -> None:
        if self.culler:
            self.culler.undo()
        self.render_view()

    def action_toggle_auto(self) -> None:
        m = self.manager
        m.auto = not m.auto
        m.log("INFO", None, f"auto-incinerate turned {'ON' if m.auto else 'OFF'}")
        self.render_view()

    # ------------------------------------------------------------- render
    def step(self) -> None:
        self.manager.tick()
        table = self.query_one(DataTable)
        for agent in self.manager.agents[table.row_count:]:    # agents spawned while running
            table.add_row(*[""] * len(COLUMNS), key=agent.spec.name)
        self.render_view()

    def render_view(self) -> None:
        m = self.manager
        now = m.clock()
        table = self.query_one(DataTable)
        for a in m.agents:
            busy = a.task is not None
            tput = a.throughput(now) if busy else 0.0
            whip = ""
            if a.whip_level:
                whip = f"x{2 ** a.whip_level} {max(0, a.whip_until - now):.0f}s"
            cells = {
                "agent": Text(a.label, style="bold"),
                "role": a.spec.role,
                "status": Text(a.status, style=STATUS_STYLE[a.status]),
                "task": a.task.spec.title if busy else Text("-", style="dim"),
                "progress": _bar(a.task.progress) if busy else "",
                "time": _clock(now - a.task.started_at) if busy else "",
                "speed": f"{tput:5.1f} u/s" if busy else "",
                "share": f"{a.share:4.0%}" if busy else "",
                "whip": Text(whip, style="bold yellow"),
                "match": "" if a.relevance is None or not busy else Text(
                    f"{a.relevance:4.0%}",
                    style="red" if a.relevance < a.th.min_relevance else "green",
                ),
                "kills": str(a.kills) if a.kills else "",
            }
            for key, value in cells.items():
                table.update_cell(a.spec.name, key, value)

        auto = "[b green]ON[/]" if m.auto else "[b red]OFF[/]"
        running = sum(1 for a in m.agents if a.handle)
        self.query_one("#summary", Static).update(
            f"Auto-incinerate: {auto}   Budget: {m.cfg.budget.total_rate:.0f} u/s shared by "
            f"{running} running   Kills: {m.kill_count}   Replacements: {m.replace_count}"
        )

        out = self.query_one("#output", Static)
        agent = self._selected()
        if agent:
            out.border_title = f"Output: {agent.label} ({agent.spec.role})"
            rows = max(1, out.size.height - 2)
            out.update(Text("\n".join(list(agent.lines)[-rows:]), no_wrap=True, overflow="ellipsis"))

        log = self.query_one("#events", RichLog)
        for ev in m.events[self._events_shown:]:
            line = Text(f"{ev.time} ")
            line.append(f"{ev.kind:<8}", style=EVENT_STYLE.get(ev.kind, ""))
            line.append(f"{ev.agent:<11}", style="bold")
            line.append(ev.message)
            log.write(line)
        self._events_shown = len(m.events)
