"""The go to build: while the product owner is present, `compose run` and `compose resume` start implementers only on their own go.
The go is for a Linear issue, a story or a feature (fc_buildgos): every task the command would start must sit under an issue they gave the go
for, so a go for one story never builds another. A design approval, "looks good", "u can continue", or a command an agent suggested is no go;
the go is a decision recorded with their words (`compose decide --issue <id> --new "build go for <id>: ..." --quote "<their words>"`).
Away, yolo, and night are the product owner's own choice not to be asked, and a project the factory dispatched is building a delivery plan
they already started."""
import json, sys
from pathlib import Path
import fc_core, fc_tasks, fc_linear, fc_factorystate, fc_buildgos

def lifted(repo, proj):
    """Why no go is needed for this project, or None when one is: `away`, `yolo`, or `night` is on (the posture file), or the factory
    dispatched the project's story."""
    if y := fc_tasks.yolo_state(proj):
        return y["mode"]
    state = fc_factorystate.load_state(repo)
    if any(isinstance(r, dict) and r.get("project") == proj.name for r in state["dispatched"].values()):
        return "factory"
    return None

def starting(proj, a):
    """The tasks `run` or `resume` would start, as the last sync lists them: the runnable ones (`--only` narrows them) that are not finished;
    for `resume`, the ones the halted or interrupted run still had to do."""
    tasks = fc_tasks.runnable(fc_tasks.load_tasks(proj))
    redo = bool(getattr(a, "redo", False))
    if a.cmd == "resume":
        saved = proj / "results" / "resume.json"
        try:
            state = json.loads(saved.read_text()) if saved.exists() else None
        except ValueError:
            state = None
        marker = None if state else fc_tasks.run_marker(proj)
        if state:
            ids, redo = (state.get("remaining") or []) if state.get("command") == "run" else [], bool((state.get("args") or {}).get("redo"))
        elif marker and not fc_tasks.pid_alive(marker.get("pid")):
            ids, redo = marker.get("tasks") or [], bool((marker.get("args") or {}).get("redo"))
        else:
            ids = []
        tasks = [m for m in tasks if m["id"] in set(ids)]
    elif getattr(a, "only", None):
        only = set(fc_core.task_ids(a.only))
        tasks = [m for m in tasks if m["id"] in only]
    return [m for m in tasks if not fc_tasks.task_finished(proj, m, redo)]

def units(proj, tasks, gos):
    """[(issue id the product owner is asked about, [task ids])] for the tasks no go covers: a task under a story is asked as its story, a task
    directly under the feature (or whose parents the sync did not name) as the task itself. A task is covered when a go sits on it, on a story
    or epic it sits under, or on the feature."""
    issues, feature = fc_buildgos.issues_of(proj), fc_buildgos.feature_of(proj)
    out = {}
    for m in tasks:
        ids = fc_buildgos.chain(issues, m["linear"], feature)
        if not fc_buildgos.covered_by(gos, ids):
            out.setdefault(ids[1] if ids[1] != feature else ids[0], []).append(m["id"])
    return list(out.items())

def line(issues, iid, tids, proj):
    cmd = f'compose decide --project {proj.name} --issue {iid} --new "build go for {iid}: <what they said, in short>" --quote "<their words>"'
    docs = fc_buildgos.tech_doc_gaps(issues, iid, fc_buildgos.feature_of(proj))
    wait = (f" Its tech doc is waiting for their approval ({', '.join(docs)}): ask for it in the same question, and record `the tech doc on <id> is approved` "
            "in the same command.") if docs else ""
    n = f' ({"task" if len(tids) == 1 else "tasks"} {", ".join(tids)})' if tids else ""
    return f'  {iid} "{fc_buildgos.title_of(issues, iid)}"{n}: {cmd}.{wait}'

def refusal(proj, missing):
    issues, feature = fc_buildgos.issues_of(proj), fc_buildgos.feature_of(proj)
    ask = [(feature, [])] if not missing else missing
    what = ", ".join(f'{i} "{fc_buildgos.title_of(issues, i)}"'.replace(' ""', "") for i, _ in ask)
    return (f"STOP  nothing was started: the product owner has not given the go to build {what}.\n"
            "Ask once, as one short question with your recommendation, naming exactly what would be built (the story or feature id and its title) and "
            "any tech doc still waiting for their approval, and record their answer in their words, one go per issue they named:\n"
            + "\n".join(line(issues, i, t, proj) for i, t in ask) + "\n"
            + (f'A go on the feature covers every story and task under it: compose decide --project {proj.name} --issue {feature} --new "build go for {feature}: '
               '<what they said, in short>" --quote "<their words>". ' if feature not in dict(ask) else "")
            + "A go on one story covers that story and its tasks only. A design approval, \"looks good\", \"continue\", or running a command you suggested "
              "is not the go. Away or yolo starts it without one.")

def require(a):
    """Exit with `refusal` unless every task `run` or `resume` would start is under an issue the product owner gave the go for, or away, yolo,
    night, or the factory is on. Called by the CLI before the command detaches, so a prompt that forgot the rule cannot start a build."""
    ns = type("A", (), {"repo": a.repo, "project": getattr(a, "project", None)})()
    proj = fc_core.project_dir(ns)
    if lifted(Path(ns.repo), proj):
        return
    try:  # a story added since the last sync is checked too: `run` reads Linear again before it starts
        fc_linear.refresh_tasks(proj, say_stale=False)
    except (SystemExit, Exception):  # noqa: BLE001  the stored tasks stand; `run` says what it cannot read
        pass
    gos = fc_buildgos.build_gos(proj)
    missing = units(proj, starting(proj, a), gos)
    if missing or not gos:
        sys.exit(refusal(proj, missing))
