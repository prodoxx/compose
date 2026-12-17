import subprocess, sys, time
from pathlib import Path
import fc_core, fc_tasks

KEPT = ("passed", "already_green", "hand_done")  # the results a submit takes (fc_stack.HELD_STATUSES)

def pending(proj, tid):
    """The text of the AI review comments waiting to be fixed on a task ("" when none): results/<id>.review.md, written by the review watcher."""
    f = proj / "results" / f"{tid}.review.md"
    return f.read_text() if f.exists() else ""

def add(proj, tid, text):
    """Append `text` to the task's review file. A result a submit takes is kept first as results/<id>.passed.json: the fix writes its own
    results to <id>.json, and a fix the watcher gives up on puts the kept one back (abandon)."""
    r = Path(proj) / "results"
    if fc_tasks.result_status(Path(proj), tid) in KEPT:
        fc_core.atomic_write(r / f"{tid}.passed.json", (r / f"{tid}.json").read_text())
    with open(r / f"{tid}.review.md", "a") as f:
        f.write(text)

def stands(proj, tid, why):
    """`why` (task_finished's reason a task needs no more work) unless it only says the result passed or was done by hand: a pending review reopens a finished layer, never a Done or Canceled one."""
    return None if why and why.startswith("its result") and pending(proj, tid) else why

def changed_nothing(wt, base):
    """Whether the checkout holds no change against `base` (the branch tip the fix started from), new files included."""
    both = fc_core.sh(["git", "diff", "--name-only", base], wt, check=False).stdout + fc_core.sh(["git", "ls-files", "--others", "--exclude-standard"], wt, check=False).stdout
    return not both.strip()

def hand(repo, proj, tids):
    """Start the implementers of the tasks `tids` again from their own branch tips, with the comments in their briefs, in ONE
    `compose run --only <ids> --redo`: with a run live on the project it hands them to that run's queue, else it is the run (two such
    commands with no run live would each start one, racing). (It is not queued here: fc_run ranks above fc_implement, which reads this
    module.) Its output goes to results/reviewfix-<ids>.log."""
    (proj / "results").mkdir(exist_ok=True)
    cmd = [sys.executable, str(Path(__file__).resolve().with_name("compose.py")), "run", "--repo", str(repo), "--project", proj.name, "--only", ",".join(tids), "--redo"]
    with open(proj / "results" / f"reviewfix-{'-'.join(tids)}.log", "ab") as log:
        subprocess.Popen(cmd, start_new_session=True, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    fc_core.say(f"{','.join(tids)} review  fix started from its branch tip")

def done(proj, tid):
    """Archive the comments a passed fix answered, so the next review round starts from a clean file."""
    f = proj / "results" / f"{tid}.review.md"
    if f.exists():
        f.rename(f.with_name(f"{tid}.review.{int(time.time())}.md"))
    (proj / "results" / f"{tid}.passed.json").unlink(missing_ok=True)

def abandon(proj, tid):
    """Archive the comments of a fix the watcher escalated (review.<epoch>.escalated.md), so no later run reopens the task for them, and
    unless the fix passed put the task's kept result back in <id>.json, the fix's own result moved to <id>.review-result.json."""
    r = Path(proj) / "results"
    f, kept = r / f"{tid}.review.md", r / f"{tid}.passed.json"
    if f.exists():
        f.rename(f.with_name(f"{tid}.review.{int(time.time())}.escalated.md"))
    if kept.exists() and fc_tasks.result_status(Path(proj), tid) not in KEPT:
        if (r / f"{tid}.json").exists():
            (r / f"{tid}.json").replace(r / f"{tid}.review-result.json")
        kept.replace(r / f"{tid}.json")
    kept.unlink(missing_ok=True)
