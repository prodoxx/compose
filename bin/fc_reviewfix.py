import subprocess, sys, time
from pathlib import Path
import fc_core

def pending(proj, tid):
    """The text of the AI review comments waiting to be fixed on a task ("" when none): results/<id>.review.md, written by the review watcher."""
    f = proj / "results" / f"{tid}.review.md"
    return f.read_text() if f.exists() else ""

def stands(proj, tid, why):
    """`why` (task_finished's reason a task needs no more work) unless it only says the result passed or was done by hand: a pending review reopens a finished layer, never a Done or Canceled one."""
    return None if why and why.startswith("its result") and pending(proj, tid) else why

def changed_nothing(wt, base):
    """Whether the checkout holds no change against `base` (the branch tip the fix started from), new files included."""
    both = fc_core.sh(["git", "diff", "--name-only", base], wt, check=False).stdout + fc_core.sh(["git", "ls-files", "--others", "--exclude-standard"], wt, check=False).stdout
    return not both.strip()

def hand(repo, proj, tid):
    """Start the task's implementer again from its own branch tip, with the comments in its brief, as `compose run --only <id> --redo` does.
    One detached command covers both cases: with a run live on the project it hands the task to that run's queue, else it is the run.
    (It is not queued here: fc_run ranks above fc_implement, which reads this module.) Its output goes to results/reviewfix-<id>.log."""
    (proj / "results").mkdir(exist_ok=True)
    cmd = [sys.executable, str(Path(__file__).resolve().with_name("compose.py")), "run", "--repo", str(repo), "--project", proj.name, "--only", tid, "--redo"]
    with open(proj / "results" / f"reviewfix-{tid}.log", "ab") as log:
        subprocess.Popen(cmd, start_new_session=True, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    fc_core.say(f"{tid} review  fix started from its branch tip")

def done(proj, tid):
    """Archive the comments a passed fix answered, so the next review round starts from a clean file."""
    f = proj / "results" / f"{tid}.review.md"
    if f.exists():
        f.rename(f.with_name(f"{tid}.review.{int(time.time())}.md"))
