"""What `compose report` records besides the reports themselves: the refusals (a report compose would not send, so the watch can say
a teammate tried and why it failed) and the test writer's auto-collect, which runs once the turn that reported `test ready` has ended."""
import json, re, shutil, subprocess, sys, time
from pathlib import Path
import fc_core, fc_herdr, fc_fleet, fc_ask


def reports_dir(proj):
    d = proj / "results" / "crew"
    d.mkdir(parents=True, exist_ok=True)
    return d

def crew_reports(proj, name):
    """Every report `name` sent, oldest first."""
    f = reports_dir(proj) / f"{name}.status"
    return [json.loads(l) for l in f.read_text().splitlines() if l.strip()] if f.exists() else []

def crew_closed(proj, name, why):
    """Mark the teammate's record closed, saying when and why."""
    f = reports_dir(proj) / f"{name}.json"
    c = json.loads(f.read_text())
    c["closed"] = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "why": why}
    fc_core.atomic_write(f, json.dumps(c, indent=2))

def write_refusal(proj, name, state, message, why):
    """The record of a report compose did not send: the watch turns it into an `event crew=<name> report=refused` so the team lead
    learns a teammate tried, and why it failed, instead of waiting on a report that never arrived. A needs-user line refused for its
    length is not recorded: the reporter reads how to shorten it and reports again, so it wakes no one as urgent."""
    if str(why).startswith(fc_ask.TOO_LONG):
        return
    with open(reports_dir(proj) / f"{name}.refused", "a") as f:
        f.write(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "state": state, "message": message, "why": why}) + "\n")

def refuse(proj, name, state, message, why):
    """Record the refusal, then exit with it: the reporter reads the reason on stderr, its watcher in the event."""
    write_refusal(proj, name, state, message, why)
    sys.exit(f"REPORT REFUSED ({name} {state}): {why}")

def crew_refusals(proj, name):
    f = reports_dir(proj) / f"{name}.refused"
    return [json.loads(l) for l in f.read_text().splitlines() if l.strip()] if f.exists() else []

def test_writer_id(proj, name):
    """The task id a `<slug>-tests-NNN` teammate writes the test for, else None."""
    m = re.search(r"-tests-(\d{3,})$", name)
    return m.group(1) if m and name == fc_herdr.agent_name(proj.name, f"tests-{m.group(1)}") else None

def collect_after_turn(proj, name, tid):
    """A test writer's `test ready` is collected by compose itself once the turn that reported it has ended: a detached process (its
    own session, started from the writer's pane, whose hangup cannot reach it) waits for the agent to settle, then runs
    `testcrews --collect --only NNN`, which puts the test on the project branch, frees the writer's slot, writes its `done`, and
    wakes the team lead. A collect that fails reports `blocked` as the writer, with the log to read. Outside herdr there is no turn
    to wait for: the team lead runs the collect."""
    if not (reports_dir(proj) / f"{name}.json").exists() or not fc_fleet.inside():
        return
    wt, log = fc_herdr.project_worktree(proj), proj / "results" / "collect.log"
    compose = shutil.which("compose") or str(fc_core.CLI_CHECKOUT / "bin" / "compose")
    wait = "import sys; sys.path.insert(0, sys.argv[1]); import fc_fleet; fc_fleet.wait(sys.argv[2], timeout=900)"  # the host's own wait: herdr, the Herdr app or Rex
    script = ('"$1" -c "$7" "$8" "$2" >/dev/null 2>&1; '
              'if ! "$0" testcrews --collect --only "$3" --repo "$4" --project "$5" >>"$6" 2>&1; then '
              '"$0" report --repo "$4" --project "$5" --as "$2" blocked "auto-collect of tests-$3 failed; read $6, fix, then compose testcrews --collect --only $3" >>"$6" 2>&1; fi')
    subprocess.Popen(["sh", "-c", script, compose, sys.executable, name, tid, str(wt), proj.name, str(log), wait, str(Path(__file__).parent)],
                     start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"tests-{tid} is collected onto the project branch when this turn ends (log: {log})")

HANDOFF_MAX = 4000  # characters: a team lead's handoff is read in full after every compaction and restart, so each one is paid on every later turn (#634)

def handoff_warnings(name, gap, path):
    """What a team lead's report says about its handoff at `path`: `gap` (fc_crew.handoff_gap at `done`, else falsy), and its length at any report."""
    if gap:
        yield f"{name} {gap}; write it before `done`, or the next story is handed to this session, not a fresh team lead"
    try:
        size = len(Path(path).read_text())
    except OSError:
        return
    if size > HANDOFF_MAX:
        yield (f"{name}'s handoff is {size} characters, over {HANDOFF_MAX}: it is read in full after every compaction and restart, and paid again on every "
               "later turn. Rewrite it with one line per open item and no history; what is in Linear, the tasks and results/ stays out of it")
