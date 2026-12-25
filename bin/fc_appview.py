"""What the Mac app draws of a project, in plain words: the stage a feature is at."""
import fc_status

STEPS = ("shape", "plan", "design", "build", "review", "verify", "ship")


def stage(rows, run, verify, waiting, stories, team):
    """Which step the feature is at, its index in STEPS, the line under it, and whether it stands still until the product owner
    answers. The first rule that matches wins. `rows` are the board's, `verify`, `waiting` and `stories` are what fleet's state
    builds; `run` is part of the fleet view's call, and no rule reads it."""
    working = {t["role"] for t in team if t["status"] == "working"}
    started = any(r["attempts"] > 0 or fc_status.built(r) for r in rows)
    if not rows and not stories:
        step, note = "shape", "Shaping"
    elif not started and "designer" in working:
        step, note = "design", "Designing"
    elif not started:
        step, note = "plan", f"Planned · {len(rows)} tasks" if rows else "Planning"
    elif verify is not None and verify["passed"]:
        step, note = "ship", "Verified · ready to ship"
    elif "verify" in working or verify is not None:
        step, note = "verify", "Verifying" if "verify" in working else "Verify failed"
    elif all(map(fc_status.built, rows)):
        step, note = "review", f"Built · {len(rows)} tasks in review"
    elif stories:
        done = sum(s["tasks"]["total"] > 0 and s["tasks"]["built"] == s["tasks"]["total"] for s in stories)
        step, note = "build", f"Building · {done} of {len(stories)} stories done"
    else:
        step, note = "build", f"Building · {sum(map(fc_status.built, rows))} of {len(rows)} tasks"
    return {"step": step, "index": STEPS.index(step), "note": note, "waits": any(i.get("stops") for i in waiting)}
