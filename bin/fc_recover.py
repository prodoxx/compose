"""A result a project lost when it moved machines, rebuilt from what survives the move: the task's branch in git and its state on Linear.
`results/<id>.json` is the only record of a pass, so without it `status` shows a built task as pending and `run` and `resume` build it
again. A code task whose branch exists, is not merged, and is In Review on Linear (as of the last sync) is built: it gets a `passed`
result with the branch below it in the git chain as its `base`. Nothing is written to Linear and nothing claims the task was done by
hand (`compose done` does both)."""
import argparse, json, re, sys
from pathlib import Path
import fc_core, fc_tasks, fc_worktree, fc_status

CMDS = ("status", "run", "resume", "stack", "verify", "watch")  # the commands that read results of every task: they restore first

def own_base(repo, head, branch, tips):
    """The nearest other task branch under `branch` (`tips`: {tip commit: branch name} of the project's unmerged task branches), else "HEAD".
    The history above the trunk lists a layer's commits before the ones under it, so the first tip met is the layer right below."""
    log = fc_core.sh(["git", "rev-list", "--topo-order", branch, f"^{head}"], repo, check=False).stdout.split()
    own = log[0] if log else None
    return next((tips[c] for c in log if c != own and c in tips), "HEAD")

def restore(repo, proj):
    """Write the result file of each runnable task that has none, an unmerged branch, and In Review on Linear. Returns the task ids.
    A live run is left alone: it writes its own results."""
    if not (proj / "results" / "tasks.json").exists() or fc_tasks.run_alive(proj):
        return []
    todo = [m for m in fc_tasks.runnable(fc_tasks.load_tasks(proj))
            if (m.get("linear_state") or "").lower() == "in review" and not (proj / "results" / f"{m['id']}.json").exists()]
    if not todo:
        return []
    head = fc_status.project_head(repo, proj)
    facts = fc_status.branch_facts(repo, proj, head)
    prefix = facts["prefix"]
    live = sorted(b for b in facts["have"] if b not in facts["merged"] and re.fullmatch(rf"{re.escape(prefix)}\d+", b))
    if not head or not any(fc_worktree.task_branch(repo, proj, m["id"]) in live for m in todo):
        return []
    tips = {}
    for b in live:
        tips.setdefault(fc_core.sh(["git", "rev-parse", b], repo).stdout.strip(), b)
    restored = []
    for m in todo:
        branch, res = fc_worktree.task_branch(repo, proj, m["id"]), proj / "results" / f"{m['id']}.json"
        if branch not in live or res.exists():
            continue
        base = own_base(repo, head, branch, {t: b for t, b in tips.items() if b != branch})
        fc_core.atomic_write(res, json.dumps({"status": "passed", "attempts": 0, "seconds": 0.0, "cost": 0.0, "branch": branch, "base": base,
                                              "recovered": "result file lost: branch kept and In Review on Linear"}, indent=2))
        restored.append(m["id"])
    return restored

def restore_cli(a):
    """`restore` for the project (`status`: each project of the repository) a command names; never stops the command, and leaves `a` as it was."""
    try:
        ns = argparse.Namespace(repo=a.repo, project=getattr(a, "project", None))
        if a.cmd == "status":
            projs = [(wt, p) for wt, p in fc_core.all_projects(Path(a.repo).resolve()).values() if not ns.project or p.name == ns.project]
        else:
            proj = fc_core.project_dir(ns)
            projs = [(Path(ns.repo), proj)]
        for wt, proj in projs:
            if ids := restore(wt, proj):
                print(f"{proj.name}: restored the result of {len(ids)} built task(s) from their branches and Linear (In Review): {', '.join(ids)}", file=sys.stderr)  # not stdout: status --digest and watch print one line each
    except (SystemExit, Exception):  # noqa: BLE001  a project that cannot be read is the command's to say
        pass
