"""What the Mac app draws of a project, in plain words: the stage a feature is at, who is on it, who asks what, and the product."""
from pathlib import Path
import fc_accept, fc_core, fc_host, fc_shed, fc_spend, fc_status, fc_waiting

STEPS = ("shape", "plan", "design", "build", "review", "verify", "ship")
ROLES = ("lead", "planner", "designer", "tests", "builder", "verify", "other")
STATUSES = ("needs_you", "stuck", "working", "paused", "done", "idle")


def _builder(row):
    """The team status of the implementer on a task: `working`, `paused` or `stuck`; None when nobody is on it."""
    word = row["state"].split(" ")[0]  # without what `status` adds after it: `merged (hand)`
    return {"running": "working", "paused": "paused"}.get(word) or ("stuck" if word in fc_status.FAILED_STATES else None)


def _started(row):
    """Whether work on a task has begun. `attempts` counts finished turns, so it is 0 for the whole first turn, and stays 0 when that turn is paused."""
    return row["attempts"] > 0 or fc_status.built(row) or _builder(row) is not None


def _verify_runs(in_flight):
    """Whether a `compose verify` process is alive, from the lines of fleet's `in_flight` (`verify since 10:41  3m`)."""
    return any(line.startswith("verify") for line in in_flight)


def stage(rows, run, verify, waiting, stories, team, in_flight=()):
    """Which step the feature is at, its index in STEPS, the line under it, and whether it stands still until the product owner
    answers. The first rule that matches wins. `rows` are the board's, `verify`, `waiting` and `stories` are what fleet's state
    builds, `in_flight` the runs and verifies alive now; `run` is part of the fleet view's call, and no rule reads it."""
    working = {t["role"] for t in team if t["status"] in ("working", "paused")}  # a pause never moves the stage back
    started = any(map(_started, rows))
    tasks = f"{len(rows)} task" + ("" if len(rows) == 1 else "s")
    if not rows and not stories:
        step, note = "shape", "Shaping"
    elif not started and "designer" in working:
        step, note = "design", "Designing"
    elif not started:
        step, note = "plan", f"Planned · {tasks}" if rows else "Planning"
    elif "verify" in working or _verify_runs(in_flight):
        step, note = "verify", "Verifying"
    elif not all(map(fc_status.built, rows)):  # before the last verify: results/verify.json outlives the board it judged
        if stories:
            done = sum(s["tasks"]["total"] > 0 and s["tasks"]["built"] == s["tasks"]["total"] for s in stories)
            step, note = "build", f"Building · {done} of {len(stories)} {'story' if len(stories) == 1 else 'stories'} done"
        else:
            step, note = "build", f"Building · {sum(map(fc_status.built, rows))} of {tasks}"
    elif verify is None:
        step, note = "review", f"Built · {tasks} in review"
    elif verify["passed"]:
        step, note = "ship", "Verified · ready to ship"
    else:
        step, note = "verify", "Verify failed"
    return {"step": step, "index": STEPS.index(step), "note": note, "waits": any(i.get("stops") for i in waiting)}


def verify_stages(proj, vd):
    """Each stage the last round of verify.json ran, in the order the app draws them: `passed`, `failed`, or `unsure` for criteria
    judged doubtful that fail no verify, and so all of them in a verify that passed. An empty list or None is a stage that did not
    run, and so is a judge with no criteria to judge; one that errored has no criteria and did run. The layer check follows the
    rounds, so it is read from `vd`."""
    rounds = vd.get("rounds") or []
    last, out = rounds[-1] if rounds else {}, []
    def add(name, failed, bad=0, total=0, doubt=False):
        out.append({"name": name, "result": "failed" if failed else "unsure" if doubt else "passed", "bad": bad, "total": total})
    for name, rows in (("checks", last.get("checks") or last.get("scoped")), ("browser", last.get("e2e"))):  # a fix round runs only `scoped`
        if rows:
            bad = sum(bool(r.get("exit") and not r.get("dismissed")) for r in rows)  # as fc_status.verify_why counts
            add(name, bad, bad, len(rows))
    if review := last.get("review"):
        add("review", not review.get("pass"), len(review.get("confirmed") or []))
    reports = [r for r in (last.get("acceptance"), last.get("story_acceptance")) if r]
    total, doubt = sum(len(r.get("criteria") or []) for r in reports), any(not r.get("pass") and bool(r.get("criteria") or r.get("error")) for r in reports)
    if total or doubt:
        bad = 0  # a verify that passed was failed by nothing, whatever the stories' `hand` and `auto` labels say now
        if vd.get("passed") is not True:
            cfg = {"acceptance_gate": last["acceptance_gate"]} if "acceptance_gate" in last else fc_core.project_config(proj)  # a round of an older compose records none
            bad = len(fc_accept.gated(cfg, proj, last))
        add("criteria", bad, bad, total, doubt)
    if design := last.get("design"):
        add("design", not design.get("pass"), len(design.get("failed") or []))
    if layers := vd.get("layers"):
        add("layers", True, len(layers))
    return out


def team(proj, rows, in_flight=()):
    """Who is on the project and what each is doing: one entry per teammate not closed, plus the implementers and a running
    verify, which have no crew record and so come from the board's `rows` and from `in_flight`. A task nobody works on is not
    here. Those who need the product owner come first. A record that cannot be read is skipped. A session the shed holds stopped
    is `paused`, not `working`. One who asked or is blocked is `needs_you` when that reaches the product owner, else `stuck`: it waits
    on the team lead."""
    out, stopped = [], fc_shed.stopped_in(proj)
    panes = {r["pane"] for r in stopped if r.get("pane")}
    # an implementer's record names no task, only its clone: <proj>/worktrees/<task id> (fc_implement.run_task)
    shed = {Path(r["cwd"]).name for r in stopped if r["kind"] == "implementer" and r.get("cwd")}
    for path in sorted((proj / "results" / "crew").glob("*.json")):  # not crew_dir: a read makes no folder
        try:
            record = fc_waiting._crew_record(proj, path.stem)
        except ValueError:
            continue
        if not record or record.get("closed"):
            continue
        try:
            last = fc_waiting._last_line(path.with_suffix(".status"))
        except (OSError, ValueError):
            last = None
        if last and not isinstance(last.get("state"), str):
            last = None
        role = fc_spend.role(record)
        status = {"needs-user": "stuck", "blocked": "stuck", "done": "done"}.get(last.get("state"), "working") if last else "idle"
        # a start held at a question is asked of the product owner by its own item, whoever the teammate reports to
        if status == "stuck" and (fc_waiting.holds(proj, path.stem, None) if last.get("asked") else fc_waiting.reaches_owner(proj, path.stem, record)):
            status = "needs_you"
        if status == "working" and record.get("pane") in panes:
            status = "paused"
        last = last or {}
        out.append(_member(role, path.stem, status, str(last.get("message") or "")[:80], since=last.get("at"), session=record.get("pane")))
    if _verify_runs(in_flight) and not any(t["role"] == "verify" for t in out):
        out.append(_member("verify", "", "working", "Verifying"))
    out += _builders(proj, rows, shed)
    return sorted(out, key=_rank)


def _rank(member):
    """Where a team entry stands: those who need the product owner first, then by role."""
    return STATUSES.index(member["status"]), ROLES.index(member["role"])

def _shed(proj):
    """The ids of the tasks whose implementer the shed holds stopped. An implementer's record names no task, only its clone:
    <proj>/worktrees/<task id> (fc_implement.run_task)."""
    return {Path(r["cwd"]).name for r in fc_shed.stopped_in(proj) if r["kind"] == "implementer" and r.get("cwd")}

def _builders(proj, rows, shed=frozenset()):
    """The implementers of `rows` as team entries: one for the running and one for the paused of each machine, one for each failed. `machine` is the id
    of the machine (fc_machines), None for this Mac. The whole board and each story group them alike. A running one whose task is in `shed` is paused."""
    out = []
    builders = ["paused" if _builder(r) == "working" and r["id"] in shed else _builder(r) for r in rows]
    for status, doing in (("working", "building"), ("paused", "paused")):
        by_machine = {}
        for r, b in zip(rows, builders):
            if b == status:
                by_machine.setdefault(r.get("machine"), []).append(r)
        out += [{**_member("builder", "", status, f"{len(on)} {doing}", count=len(on), tasks=[_task(proj, r) for r in on]), "machine": m} for m, on in by_machine.items()]
    return out + [{**_member("builder", r["id"], "stuck", f"{r['id']} {r['state'].replace('_', ' ')}, attempt {r['attempts']}", tasks=[_task(proj, r)]), "machine": r.get("machine")}
                  for r in rows if _builder(r) == "stuck"]

def on_stories(proj, stories, rows, team, items, parents):
    """The stories with `team`, who is on each in the shape of the project's `team`, and `waits`, whether an open item that stops
    work is about it or one of its tasks. Only what compose records places anyone: an implementer by the parent of its row's issue,
    a test writer by the task its name ends in. A lead, a planner or a designer is on no story, for their status line is free text;
    an item about the feature marks none. `items` are the open ones as stored, `parents` is {issue id: parent's id}."""
    asked, out = [i["issue"] for i in items if i.get("stops") and isinstance(i.get("issue"), str)], []
    shed = _shed(proj)
    for story in stories:
        mine = [r for r in rows if parents.get(r["linear"]) == story["id"]]
        writers = {fc_host.agent_name(proj.name, f"tests-{r['id']}") for r in mine}
        on = _builders(proj, mine, shed) + [t for t in team if t["name"] in writers and t["status"] not in ("done", "idle")]
        out.append({**story, "team": sorted(on, key=_rank),
                    "waits": any(i == story["id"] or parents.get(i) == story["id"] for i in asked)})
    return out

def _member(role, name, status, doing, count=1, since=None, session=None, tasks=()):
    """One entry of `team`, with every key the app decodes."""
    return {"role": role, "name": name, "count": count, "status": status, "doing": doing, "since": since, "session": session, "tasks": list(tasks)}

def _task(proj, row):
    """One implementer of a `builder` entry. `attempts` counts finished turns, so a running row is on the next one,
    also when the shed holds it and its entry reads paused: it was cut mid-turn."""
    return {"id": row["id"], "issue": row.get("linear") or "", "title": row["title"], "attempt": row["attempts"] + (_builder(row) == "working"),
            "since": row.get("started_at"), "agent": fc_host.agent_name(proj.name, row["id"])}

def _agent_record(proj, agent):
    """The crew record of the teammate the host lists as `agent`; None when there is none that can be read."""
    for f in sorted((proj / "results" / "crew").glob("*.json")):
        try:
            record = fc_waiting._crew_record(proj, f.stem)
        except ValueError:
            continue
        if record and (record.get("agent") or f.stem) == agent:
            return record
    return None

def asked_by(proj, item):
    """The role of the teammate whose report, or the question it stopped at, raised a waiting item; "" for any other item, or when its crew record is gone or unreadable."""
    key = str(item.get("key") or "")
    if not key.startswith(("report:", "agent:")):
        return ""
    try:
        name = key.split(":", 2)[1]
        record = _agent_record(proj, name) if key.startswith("agent:") else fc_waiting._crew_record(proj, name)
    except ValueError:
        return ""
    role = fc_spend.role(record) if record else ""
    return "builder" if role == "other" else role  # the app names the manager for `other`

def options(item, questions):
    """What the product owner can pick for a waiting item, the recommended one first. `questions` is `{id: question}` as
    `fc_ask.open_questions` returns it; only an old card has lettered options, so most asks offer just their recommendation."""
    if item.get("kind") == "go":
        return ["Go", "Not yet"]
    if item.get("kind") == "confirm":  # a decision made for them: confirming takes no words, changing it is typed
        return ["Confirm"]
    recommendation = item.get("recommendation") or ""
    q = next((questions[i] for i in item.get("ids") or [] if i in questions), None)
    if q and q["options"]:
        picks = sorted(q["options"].items())  # letter -> (text, what it affects)
        # an old card's recommendation reads "B. <text>"
        picks.sort(key=lambda o: not (q["recommendation"] == f"{o[0]}. {o[1][0]}" or recommendation == o[1][0]))
        return list(dict.fromkeys(text for _, (text, _) in picks))
    return [recommendation] if recommendation else []
