"""Which watch lines wake a session and which only travel with the next wake (#542), and the count of wakes a session acted on.
A line is routine when it needs no action by itself: a progress ping, a load that cleared, a resumed session, a `quiet` or `silent` stall.
Routine lines are held until a line that needs action comes (they print in the same wake), or for the hold of their kind. A wake is recorded
when the watch ends with one; the Stop hook that ends the woken turn judges it: acted on means the turn ran a tool that is not a look."""
import json, os, re, time
from pathlib import Path
import fc_core, fc_herdr, fc_briefs, fc_compactlog

STALL_HOLD = 7200.0  # seconds a routine stall waits for a wake to travel with before it wakes alone: a project that really stalls is not left unseen for ever
ROUTINE_STALL = re.compile(r"event stall=(?:quiet|silent)\b")
WINDOW = 86400  # seconds `compose status` counts wakes over
WOKE_MARK = "compose watch woke you"  # the first line of a parked watch's wake (fc_watch.WOKE)
LOOK = re.compile(r"^\s*(?:\S*/)?compose\s+(?:status|waiting|decisions|fleet|cost|show|crew\s+read|watch\s+--now)\b")  # a command that only looks
LOOK_TOOLS = ("Read", "Grep", "Glob")

def is_info(e):
    """A line that wakes nobody alone: a session back from a load pause, a load warning or its end (the desktop was told), a `quiet` or `silent` stall
    (fc_stall asks nothing when the product owner is the one it waits on; what is left is held), or a teammate's `working` report, but not a ready one
    (fc_briefs.ready_message: a test writer's `test ready`, which the team lead collects, a design builder's `design ready`, which it reviews)."""
    if e.startswith(("event shed=resumed ", "event tell='load ", "event load=released ")) or ROUTINE_STALL.match(e):
        return True
    m = re.match(r"event crew=\S+ state=working message=(.*)$", e)
    return bool(m) and not fc_briefs.ready_message(m.group(1))

def hold(ev, quiet, info_hold):
    """Seconds the routine lines `ev` wait for a wake to travel with: STALL_HOLD when one is a stall, else `info_hold`, or None (until a wake
    that needs attention) for a quiet watch."""
    return STALL_HOLD if any(ROUTINE_STALL.match(e) for e in ev) else None if quiet else info_hold

URGENT = re.compile(r"event (?:stall=(?!quiet\b|silent\b)|halt=|owner=taken |sleep=(?:resumed|run-lost)|agent=\S+ status=blocked|crew=\S+ (?:state=(?:needs-user|blocked|contradiction|tool-bug|fallback)|report=refused) )|CRASHED")

ATTENTION = re.compile(r"event (?:crew=\S+ state=done |tell=|ready=|sleep=woke|load=|shed=|power=ac)|sign-in", re.I)

def is_quiet(a, proj, sources):
    """Whether this watch wakes only for what needs attention: the engineering manager's `--from orchestrator` watch, or any watch given
    `--attention`; `--all` turns it off. Then only an URGENT or ATTENTION line wakes it, and the progress lines before it (task states, a
    verify result, a run's end, working pings) are printed in the same wake, never alone."""
    if getattr(a, "all", False):
        return False
    return bool(getattr(a, "attention", False)) or (not os.environ.get("COMPOSE_ROLE") and fc_herdr.agent_name(proj.name, "orchestrator") in sources)


# ---------- wakes counted: the watch records one, the Stop hook of the woken turn judges it ----------
def log_path():
    return fc_compactlog.state_dir() / "wakes.jsonl"

def append(kind, **fields):
    """One record in the wake log (its own file: the compaction log is read as it is by `compose compactions`). One write on an O_APPEND descriptor,
    so a watch and the Stop hook never interleave a line. A count that cannot be written never stops a wake."""
    try:
        log_path().parent.mkdir(parents=True, exist_ok=True)
        line = (fc_core.scrub(json.dumps({"kind": kind, "at": time.time(), **fields})) + "\n").encode()
        fd = os.open(log_path(), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            os.write(fd, line)
        finally:
            os.close(fd)
    except OSError:
        pass

def read(since):
    """The wake log's records at or after `since` (epoch seconds)."""
    try:
        text = log_path().read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return [r for r in map(_row, text.split("\n")) if r.get("at", -1) >= since]

def record(session, project, lines):
    """One wake of this session's parked watch, with how many lines it carried."""
    append("wake", pane=fc_core.session_id(), session=session or "", project=project, lines=lines, role="lead" if os.environ.get("COMPOSE_ROLE") else "manager")

def _row(line):
    try:
        row = json.loads(line)
    except ValueError:
        return {}
    return row if isinstance(row, dict) else {}

def acted_on(row):
    """Whether this transcript record is an assistant's main-thread call of a tool that does something: not Read, Grep or Glob, and not a Bash
    command that starts with a `compose` look (status, waiting, decisions, fleet, cost, show, crew read, watch --now)."""
    content = (row.get("message") or {}).get("content") if isinstance(row.get("message"), dict) else None
    if row.get("type") != "assistant" or row.get("isSidechain") or not isinstance(content, list):
        return False
    for b in content:
        if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") not in LOOK_TOOLS:
            cmd = (b.get("input") or {}).get("command") if isinstance(b.get("input"), dict) else None
            if not (b.get("name") == "Bash" and isinstance(cmd, str) and LOOK.match(cmd)):
                return True
    return False

def judge(transcript, pane, session, role):
    """At a Stop: when the newest wake in the session's transcript (a record that is not the assistant's own and holds WOKE_MARK) was not judged
    yet, log whether the turn after it acted on it (acted_on). Returns that verdict, or None when there is no new wake to judge."""
    if not transcript:
        return None
    try:
        lines = Path(transcript).read_text(encoding="utf-8", errors="replace").split("\n")
    except OSError:
        return None
    at = next((i for i in range(len(lines) - 1, -1, -1) if WOKE_MARK in lines[i] and _row(lines[i]).get("type") not in (None, "assistant")), None)
    if at is None:
        return None
    first = _row(lines[at])
    key = first.get("uuid") or first.get("timestamp") or str(at)
    state = fc_compactlog.pane_state(pane or session)
    if state.get("wake_judged") == key:
        return None
    acted = any(acted_on(_row(l)) for l in lines[at + 1:])
    append("wake-judged", pane=pane or "", session=session or "", role=role, acted=acted)
    fc_compactlog.save_pane_state(pane or session, {**state, "wake_judged": key})
    return acted

def lines(names=None, now=None):
    """`compose status` lines: per session, its wakes of the last WINDOW seconds and how many were acted on; only sessions that woke for a project in
    `names` (None: every one). A wake the turn after it has not judged yet (the session ended, or it is still running) is said apart."""
    log = read((now or time.time()) - WINDOW)
    woke, judged = {}, {}
    for r in log:
        key = r.get("session") or r.get("pane") or "?"
        if r.get("kind") == "wake":
            woke.setdefault(key, []).append(r)
        elif r.get("kind") == "wake-judged":
            judged.setdefault(key, []).append(bool(r.get("acted")))
    out = []
    for key, ws in sorted(woke.items()):
        if names is not None and not any(w.get("project") in names for w in ws):
            continue
        j = judged.get(key, [])
        text = f"  wakes  {ws[-1].get('role') or 'manager'} {key[:8]}: {len(ws)} in 24h, {sum(j)} acted on, {len(j) - sum(j)} with no action"
        out.append(text + (f", {len(ws) - len(j)} not judged yet" if len(ws) > len(j) else ""))
    return out
