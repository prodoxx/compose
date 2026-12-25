"""What the Mac app draws of a project, in plain words: the stage a feature is at."""
import fc_status

STEPS = ("shape", "plan", "design", "build", "review", "verify", "ship")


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
