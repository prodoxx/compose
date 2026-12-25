"""What the Mac app draws of a project, in plain words: the stage a feature is at and who is on it."""
import fc_status, fc_waiting

STEPS = ("shape", "plan", "design", "build", "review", "verify", "ship")
ROLES = ("lead", "planner", "designer", "tests", "builder", "verify", "other")
STATUSES = ("needs_you", "stuck", "working", "paused", "done", "idle")


def stage(rows, run, verify, waiting, stories, team):
    """Which step the feature is at, its index in STEPS, the line under it, and whether it stands still until the product owner
    answers. The first rule that matches wins. `rows` are the board's, `verify`, `waiting` and `stories` are what fleet's state
    builds; `run` is part of the fleet view's call, and no rule reads it."""
    working = {t["role"] for t in team if t["status"] == "working"}
    started = any(r["attempts"] > 0 or fc_status.built(r) for r in rows)
    tasks = f"{len(rows)} task" + ("" if len(rows) == 1 else "s")
    if not rows and not stories:
        step, note = "shape", "Shaping"
    elif not started and "designer" in working:
        step, note = "design", "Designing"
    elif not started:
        step, note = "plan", f"Planned · {tasks}" if rows else "Planning"
    elif not all(map(fc_status.built, rows)):  # before verify: results/verify.json outlives the board it judged
        if stories:
            done = sum(s["tasks"]["total"] > 0 and s["tasks"]["built"] == s["tasks"]["total"] for s in stories)
            step, note = "build", f"Building · {done} of {len(stories)} stories done"
        else:
            step, note = "build", f"Building · {sum(map(fc_status.built, rows))} of {len(rows)} tasks"
    elif "verify" in working:
        step, note = "verify", "Verifying"
    elif verify is None:
        step, note = "review", f"Built · {tasks} in review"
    elif verify["passed"]:
        step, note = "ship", "Verified · ready to ship"
    else:
        step, note = "verify", "Verify failed"
    return {"step": step, "index": STEPS.index(step), "note": note, "waits": any(i.get("stops") for i in waiting)}


def team(proj, rows):
    """Who is on the project and what each is doing: one entry per teammate not closed, plus the implementers, who have no crew
    record and so come from the board's `rows`. Those who need the product owner come first. A record that cannot be read is skipped."""
    out = []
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
        role = str(record.get("role") or "")
        role = "lead" if role == "orchestrator" else role if role in ("planner", "designer", "verify") else "tests" if "test" in role else "other"
        status = {"needs-user": "needs_you", "blocked": "needs_you", "done": "done"}.get(last.get("state"), "working") if last else "idle"
        last = last or {}
        out.append(_member(role, path.stem, status, str(last.get("message") or "")[:80], since=last.get("at"), session=record.get("pane")))
    state = lambda r: r["state"].split(" ")[0]
    building = sum(r["attempts"] > 0 and not fc_status.built(r) and state(r) not in fc_status.FAILED_STATES for r in rows)
    if building:
        out.append(_member("builder", "", "working", f"{building} building", count=building))
    out += [_member("builder", r["id"], "stuck", f"{r['id']} {r['state'].replace('_', ' ')}, attempt {r['attempts']}")
            for r in rows if state(r) in fc_status.FAILED_STATES]
    return sorted(out, key=lambda t: (STATUSES.index(t["status"]), ROLES.index(t["role"])))

def _member(role, name, status, doing, count=1, since=None, session=None):
    """One entry of `team`, with every key the app decodes."""
    return {"role": role, "name": name, "count": count, "status": status, "doing": doing, "since": since, "session": session}
