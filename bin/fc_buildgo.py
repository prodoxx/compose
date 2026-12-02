"""The go to build: while the product owner is present, `compose run` and `compose resume` start implementers only on their own go.
A design approval, "looks good", "u can continue", or a command an agent suggested is no go; the go is a decision recorded with their
words (`compose decide --new "build go for <feature>: ..." --quote "<their words>"`, fc_decide.BUILD_GO). Away, yolo, and night are the
product owner's own choice not to be asked, and a project the factory dispatched is building a delivery plan they already started."""
import json, sys
from pathlib import Path
import fc_core, fc_tasks, fc_factorystate

def lifted(repo, proj):
    """Why no go is needed for this project, or None when one is: `away`, `yolo`, or `night` is on (the posture file), or the factory
    dispatched the project's story."""
    if y := fc_tasks.yolo_state(proj):
        return y["mode"]
    state = fc_factorystate.load_state(repo)
    if any(isinstance(r, dict) and r.get("project") == proj.name for r in state["dispatched"].values()):
        return "factory"
    return None

def feature_of(proj):
    try:
        return json.loads((proj / "linear.json").read_text()).get("feature") or proj.name
    except (OSError, ValueError, AttributeError):
        return proj.name

def refusal(proj):
    feature = feature_of(proj)
    return (f"STOP  nothing was started: the product owner has not given the go to build {feature}. Ask once, as one short question with your "
            f"recommendation, and record their answer in their words: compose decide --project {proj.name} --new \"build go for {feature}: "
            f"<what they said, in short>\" --quote \"<their words>\". A design approval, \"looks good\", \"continue\", or running a command you "
            "suggested is not the go. Away or yolo starts it without one.")

def require(a):
    """Exit with `refusal` unless a go is recorded for the project or away, yolo, night, or the factory is on. Called by the CLI before
    `run` or `resume` detaches, so a prompt that forgot the rule cannot start a build."""
    ns = type("A", (), {"repo": a.repo, "project": getattr(a, "project", None)})()
    proj = fc_core.project_dir(ns)
    if fc_tasks.build_go(proj) or lifted(Path(ns.repo), proj):
        return
    sys.exit(refusal(proj))
