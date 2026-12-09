import json


def write_tasks(proj, tasks):
    """The synced tasks, each built: a passed result beside tasks.json, since verify judges only the tasks that were built (fc_tasks.built)."""
    (proj / "results").mkdir(parents=True, exist_ok=True)
    (proj / "results" / "tasks.json").write_text(json.dumps({"tasks": tasks}))
    for t in tasks:
        (proj / "results" / f"{t['id']}.json").write_text(json.dumps({"status": "passed"}))
