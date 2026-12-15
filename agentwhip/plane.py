"""Plane link: follows the work items of a Plane project and hands them to agents.

It is a dispatcher, not a worker. Every poll it reads the project's work items,
decides which agent should take each one, and puts the task on that agent's
queue. The Manager then runs, watches, whips and replaces the agents as usual.

Swarm behaviour: every idle agent gets a ready item at once, so independent
items run side by side (up to `max_parallel`). An item that depends on others
waits until they are done.

Dependencies come from two places, because Plane's public API has no relations
endpoint:
  * sub-items: a parent work item waits for all of its sub-items
  * a line in the description such as  "Depends on: #12, #15"  (sequence numbers)

Routing, first match wins:
  1. a label  agent:<Name>            -> that agent
  2. a label equal to an agent's role or one of its `handles`
  3. a role or `handles` word found in the item's title
  4. `default_agent` from the config

All network calls run on a background thread so the dashboard never freezes.
"""
from __future__ import annotations

import html
import json
import os
import queue
import re
import threading
import urllib.error
import urllib.parse
import urllib.request

from .config import PlaneConfig, TaskSpec
from .manager import FAILED, IDLE, Manager

PRIORITY = {"urgent": 0, "high": 1, "medium": 2, "low": 3, "none": 4}
DEPENDS = re.compile(r"depends on\s*:?\s*([^\n.]+)", re.IGNORECASE)
WAITING, DISPATCHED, DONE, DROPPED, UNROUTED = "waiting", "dispatched", "done", "dropped", "unrouted"


class PlaneError(Exception):
    def __init__(self, message: str, fatal: bool = False):
        super().__init__(message)
        self.fatal = fatal


# ---------------------------------------------------------------- clients

class PlaneClient:
    """The few Plane REST calls the link needs. Standard library only."""

    def __init__(self, cfg: PlaneConfig):
        self.key = os.environ.get(cfg.api_key_env, "")
        if not self.key:
            raise PlaneError(f"no Plane API key: set the {cfg.api_key_env} environment variable", fatal=True)
        self.root = (f"{cfg.base_url.rstrip('/')}/api/v1/workspaces/{urllib.parse.quote(cfg.workspace)}"
                     f"/projects/{urllib.parse.quote(cfg.project_id)}")

    def _call(self, method: str, path: str, body: dict | None = None, query: dict | None = None) -> dict:
        url = f"{self.root}/{path}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body else None,
                                     headers={"X-API-Key": self.key, "Content-Type": "application/json",
                                              "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise PlaneError("Plane rejected the API key (or it lacks access to this project)", fatal=True)
            if e.code == 404:
                raise PlaneError("Plane says not found: check workspace and project_id", fatal=True)
            raise PlaneError(f"Plane returned HTTP {e.code}")          # 429 and 5xx: try again next poll
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            raise PlaneError(f"could not reach Plane: {e}")

    def _all(self, path: str, query: dict | None = None) -> list[dict]:
        out, cursor = [], None
        while True:
            q = {"per_page": 100, **(query or {}), **({"cursor": cursor} if cursor else {})}
            page = self._call("GET", path, query=q)
            if isinstance(page, list):
                return page
            out += page.get("results", [])
            if not page.get("next_page_results") or not page.get("next_cursor"):
                return out
            cursor = page["next_cursor"]

    def states(self) -> list[dict]:
        return self._all("states/")

    def labels(self) -> list[dict]:
        return self._all("labels/")

    def work_items(self) -> list[dict]:
        return self._all("work-items/", {"expand": "state,labels"})

    def set_state(self, item_id: str, state_id: str) -> None:
        self._call("PATCH", f"work-items/{item_id}/", {"state": state_id})

    def comment(self, item_id: str, text: str) -> None:
        self._call("POST", f"work-items/{item_id}/comments/", {"comment_html": f"<p>{html.escape(text)}</p>"})


class FakePlane:
    """A pretend project held in memory, with the same methods. For the demo and tests."""

    def __init__(self):
        self._states = [{"id": "s-todo", "name": "Todo", "group": "unstarted"},
                        {"id": "s-doing", "name": "In Progress", "group": "started"},
                        {"id": "s-done", "name": "Done", "group": "completed"}]
        self._labels = [{"id": f"l-{n}", "name": n} for n in ("research", "editing", "assets", "agent:Forge")]
        rows = [  # seq, name, labels, description, parent seq
            (1, "Research top hooks in the niche", ["research"], "Find five hooks that hold attention.", None),
            (2, "Render dungeon corridor asset", ["assets"], "Stone corridor, torch light.", None),
            (3, "Create whip crack sound effect", ["assets"], "Short and sharp.", None),
            (4, "Edit episode 1", ["editing"], "Cut to the research findings.\nDepends on: #1, #2, #3", None),
            (5, "Fix caption timing script", ["agent:Forge"], "Captions drift after 30 seconds.", None),
            (6, "Launch episode 1", [], "Parent item: waits for its sub-items.", None),
            (7, "Write episode 1 title and hashtags", ["research"], "Three options each.", 6),
            (8, "Schedule episode 1 post", ["editing"], "Depends on: #4", 6),
            (9, "Water the office plants", [], "Nobody here can do this.", None),
        ]
        ids = {seq: f"wi-{seq}" for seq, *_ in rows}
        self.items = [{"id": ids[seq], "sequence_id": seq, "name": name, "description_stripped": desc,
                       "priority": "high" if seq in (1, 5) else "medium", "state": "s-todo",
                       "labels": [f"l-{l}" for l in labels], "parent": ids.get(parent)}
                      for seq, name, labels, desc, parent in rows]
        self.comments: list[tuple[str, str]] = []

    def states(self): return self._states
    def labels(self): return self._labels
    def work_items(self): return [dict(i) for i in self.items]

    def set_state(self, item_id, state_id):
        next(i for i in self.items if i["id"] == item_id)["state"] = state_id

    def comment(self, item_id, text):
        self.comments.append((item_id, text))


# ---------------------------------------------------------------- the link

class PlaneLink:
    def __init__(self, manager: Manager, cfg: PlaneConfig, client=None):
        self.m, self.cfg = manager, cfg
        self.status: dict[str, str] = {}       # work item id -> WAITING / DISPATCHED / ...
        self.items: dict[str, dict] = {}
        self.told: set[tuple[str, str]] = set()   # (item id, note) already commented, so nothing repeats
        self._seen_finished = 0
        self._inbox: queue.Queue = queue.Queue()   # snapshots and errors from the network thread
        self._outbox: queue.Queue = queue.Queue()  # state changes and comments to send
        self._next_poll = 0.0
        self._stopped = False
        self._states: dict[str, dict] = {}
        self._label_names: dict[str, str] = {}
        try:
            self.client = client or (FakePlane() if cfg.fake else PlaneClient(cfg))
        except PlaneError as e:
            self.client, self._stopped = None, True
            manager.log("ERROR", None, f"Plane link off: {e}")
            return
        self.sync = isinstance(self.client, FakePlane)   # the fake needs no thread, and tests stay deterministic
        if not self.sync:
            self._wake = threading.Event()
            threading.Thread(target=self._network_loop, daemon=True).start()
        manager.on_tick.append(self.tick)
        manager.log("INFO", None, f"Plane link on: polling every {cfg.poll_seconds:g}s, "
                                  f"up to {cfg.max_parallel} items at once")

    # ------------------------------------------------------- network side
    def _fetch(self) -> dict:
        if not self._states:
            self._states = {s["id"]: s for s in self.client.states()}
            self._label_names = {l["id"]: l["name"] for l in self.client.labels()}
        return {"items": self.client.work_items()}

    def _send(self, job: tuple) -> None:
        kind, item_id, value = job
        (self.client.set_state if kind == "state" else self.client.comment)(item_id, value)

    def _network_loop(self) -> None:
        while not self._stopped:
            try:
                while True:
                    try:
                        self._send(self._outbox.get_nowait())
                    except queue.Empty:
                        break
                self._inbox.put(self._fetch())
            except PlaneError as e:
                self._inbox.put({"error": str(e), "fatal": e.fatal})
                if e.fatal:
                    return
            self._wake.wait(self.cfg.poll_seconds)
            self._wake.clear()

    def _report(self, kind: str, item_id: str, value: str) -> None:
        if not self.cfg.report or not value:
            return
        if self.sync:
            self._send((kind, item_id, value))
        else:
            self._outbox.put((kind, item_id, value))
            self._wake.set()

    def _say(self, item: dict, note: str, text: str) -> None:
        """Comment on a work item once per kind of note."""
        if (item["id"], note) not in self.told:
            self.told.add((item["id"], note))
            self._report("comment", item["id"], text)

    # ------------------------------------------------------- reading items
    def _group(self, item: dict) -> str:
        s = item.get("state")
        s = s if isinstance(s, dict) else self._states.get(s, {})
        return s.get("group", "")

    def _labels(self, item: dict) -> list[str]:
        return [(l["name"] if isinstance(l, dict) else self._label_names.get(l, "")).strip().lower()
                for l in item.get("labels") or []]

    def _state_id(self, wanted: str, group: str) -> str:
        for s in self._states.values():
            if wanted and s["name"].lower() == wanted.lower():
                return s["id"]
        return next((s["id"] for s in self._states.values() if s.get("group") == group), "")

    def _deps(self, item: dict) -> list[dict]:
        by_seq = {i.get("sequence_id"): i for i in self.items.values()}
        deps = [i for i in self.items.values() if i.get("parent") == item["id"]]       # sub-items
        m = DEPENDS.search(item.get("description_stripped") or "")
        for n in re.findall(r"\d+", m.group(1)) if m else []:
            if int(n) in by_seq and by_seq[int(n)]["id"] != item["id"]:
                deps.append(by_seq[int(n)])
        return deps

    def _route(self, item: dict):
        """Return (agents that could take it, why). Empty list = nobody can."""
        agents = [a for a in self.m.agents if a.status not in (FAILED, "retired")]
        labels = self._labels(item)
        for l in labels:
            if l.startswith("agent:"):
                name = l.split(":", 1)[1].strip()
                return [a for a in agents if a.spec.name.lower() == name], f"label {l}"
        tags = lambda a: {a.spec.role.lower(), *(h.lower() for h in a.spec.handles)}
        by_label = [a for a in agents if tags(a) & set(labels)]
        if by_label:
            return by_label, "label " + ", ".join(sorted(set(labels) & set().union(*map(tags, by_label))))
        words = set(re.findall(r"[a-z]{4,}", item.get("name", "").lower()))
        stem = lambda w: w[:5]
        by_title = [a for a in agents
                    if {stem(w) for t in tags(a) for w in re.findall(r"[a-z]{4,}", t)} & {stem(w) for w in words}]
        if by_title:
            return by_title, "its title"
        if self.cfg.default_agent:
            return [a for a in agents if a.spec.name == self.cfg.default_agent], "the default agent"
        return [], ""

    # ------------------------------------------------------- every tick
    def tick(self, now: float) -> None:
        if self._stopped:
            return
        if self.sync:
            if now >= self._next_poll:
                self._next_poll = now + self.cfg.poll_seconds
                self._inbox.put(self._fetch())
        while not self._inbox.empty():
            msg = self._inbox.get()
            if "error" in msg:
                self.m.log("ERROR", None, f"Plane: {msg['error']}")
                self._stopped = msg["fatal"]
                continue
            self.items = {i["id"]: i for i in msg["items"]}

        # 1. results: tell Plane about every task that ended since the last tick
        for spec, ok, agent in self.m.finished[self._seen_finished:]:
            item = self.items.get(spec.ref)
            if not item or self.status.get(spec.ref) != DISPATCHED:
                continue
            if ok:
                self.status[spec.ref] = DONE
                self._report("state", spec.ref, self._state_id(self.cfg.done_state, "completed"))
                self._say(item, "done", f"Done by agent {agent.spec.name} ({agent.spec.role}).")
            else:
                self.status[spec.ref] = DROPPED
                self._say(item, "dropped", f"Agent {agent.spec.name} could not finish this and it was dropped. "
                                           "It needs a person, or move it back to be retried.")
        self._seen_finished = len(self.m.finished)

        # 2. new work: anything in a pick-up state that we have not handled yet
        for item in self.items.values():
            if item["id"] not in self.status and self._group(item) in self.cfg.pickup_groups:
                self.status[item["id"]] = WAITING

        # 3. dispatch: most urgent first, only ready items, only to idle agents
        running = sum(s == DISPATCHED for s in self.status.values())
        ready = sorted((self.items[i] for i, s in self.status.items() if s == WAITING and i in self.items),
                       key=lambda it: (PRIORITY.get(it.get("priority") or "none", 4), it.get("sequence_id") or 0))
        taken = set()
        for item in ready:
            if running >= self.cfg.max_parallel:
                break
            deps = self._deps(item)
            dead = [d for d in deps if self.status.get(d["id"]) in (DROPPED, UNROUTED) or self._group(d) == "cancelled"]
            if dead:
                self._say(item, "blocked", "Blocked: it depends on #" +
                          ", #".join(str(d.get("sequence_id")) for d in dead) + ", which did not get done.")
                continue
            if any(self.status.get(d["id"]) != DONE and self._group(d) != "completed" for d in deps):
                continue                                   # dependencies still running: wait
            candidates, why = self._route(item)
            if not candidates and any(d.get("parent") == item["id"] for d in deps):
                # A parent that only groups sub-items: it is finished when they are
                self.status[item["id"]] = DONE
                self.m.log("INFO", None, f"Plane #{item.get('sequence_id')} '{item['name']}': all sub-items done")
                self._report("state", item["id"], self._state_id(self.cfg.done_state, "completed"))
                self._say(item, "done", "All sub-items are done.")
                continue
            if not candidates:
                self.status[item["id"]] = UNROUTED
                self.m.log("INFO", None, f"Plane #{item.get('sequence_id')} '{item['name']}': no agent matches")
                self._say(item, "unrouted", "No agent matches this item. Add a label for an agent role, "
                                            "or a label agent:<Name>.")
                continue
            free = [a for a in candidates if a.status == IDLE and not a.handle and not a.queue and a not in taken]
            if not free:
                continue                                   # the right agents are busy: wait for one
            agent = min(free, key=lambda a: a.done_count)  # spread the work across the pool
            taken.add(agent)
            agent.queue.append(TaskSpec(title=item["name"], details=item.get("description_stripped") or "",
                                        ref=item["id"]))
            self.status[item["id"]] = DISPATCHED
            running += 1
            self.m.log("INFO", agent, f"Plane #{item.get('sequence_id')} '{item['name']}' assigned (matched {why})")
            self._report("state", item["id"], self._state_id(self.cfg.started_state, "started"))
            self._say(item, "picked", f"Picked up by agent {agent.spec.name} ({agent.spec.role}).")

    def summary(self) -> str:
        counts = {s: sum(v == s for v in self.status.values()) for s in (WAITING, DISPATCHED, DONE, DROPPED, UNROUTED)}
        return "Plane: " + ", ".join(f"{n} {s}" for s, n in counts.items())
