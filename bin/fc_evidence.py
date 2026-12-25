"""The evidence ledger's read side: the rows kept for an issue in the project's results/evidence.jsonl, and the `## Evidence`
table derived from them. fc_ledger writes the rows; they are never posted as comments. The table goes where the project's
evidence target (`target`) says: the Linear issue's description, or a comment on each of the stack's PRs (fc_ghevidence).
Rows an older compose posted as evidence comments on Linear are read into the file once per issue (`adopt`)."""
import contextlib
import datetime
import json
import os
import re
import threading
from pathlib import Path

import fc_config
import fc_core
import fc_linear

BLOCK = re.compile(r"```evidence\n(.*?)\n```", re.S)
COMMENTS = "query($id: String!, $after: String) { issue(id: $id) { comments(first: 100, after: $after) { pageInfo { hasNextPage endCursor } nodes { body createdAt } } } }"

def parse_comment(body):
    """The rows of every `evidence` block in a comment body."""
    out = []
    for block in BLOCK.findall(body):
        for line in block.splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict):
                out.append(r)
    return out

def target(proj):
    """Where the project's `## Evidence` tables are written, `linear` or `github` (fc_config.evidence_target)."""
    return fc_config.evidence_target(proj)

def on_github(proj):
    return target(proj) == "github"

_STORE_LOCK = threading.Lock()

def store_path(proj):
    """The project's evidence ledger: one JSON row per line, each with the `issue` it was recorded on and the time it was (`at`).
    Append only."""
    return Path(proj) / "results" / "evidence.jsonl"

def stored(proj):
    """Every row of the project's evidence.jsonl, in the order written; a line that does not read is skipped."""
    f = store_path(proj)
    out = []
    for line in (f.read_text().splitlines() if f.exists() else []):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict) and r.get("event_id"):
            out.append(r)
    return out

def store(proj, issue, rows):
    """Append the rows to the project's evidence.jsonl under `issue`. Each line is one write to a file opened for append, so two
    processes recording at once never interleave a line. An event recorded again is appended again: `rows` reads it once, at its
    latest time, so a check that failed, passed and failed at one commit reads as failed. A row
    that carries its own `at` (one adopted from a Linear comment) keeps it."""
    with _STORE_LOCK:
        at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        lines = [json.dumps({**r, "issue": issue, "at": r.get("at") or at}) + "\n" for r in rows]
        if not lines:
            return
        store_path(proj).parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(store_path(proj), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            for line in lines:
                os.write(fd, line.encode())
        finally:
            os.close(fd)

_MEMO = {}  # issue -> its comments, while a `remembered()` block is open
_REMEMBERING = [False]
_GATES = {}  # issue -> the lock its first reader holds while it reads: a sweep on threads still reads each issue once
_GATES_LOCK = threading.Lock()

@contextlib.contextmanager
def remembered():
    """Inside the block each issue's comments are read from Linear once, however many callers ask for them: a sweep over a stack's
    tasks asks for the feature issue's comments once per task (the same pages every time), and for a task's own twice (what was
    rerouted, then the evidence rows). Only for a sweep that writes no comment on an issue before it is done reading it: what it
    wrote is not read back from the memory, which ends with the block."""
    if _REMEMBERING[0]:
        yield
        return
    _REMEMBERING[0] = True
    try:
        yield
    finally:
        _REMEMBERING[0] = False
        _MEMO.clear()
        _GATES.clear()

def comments(issue):
    """Every comment of the issue (`body`, `createdAt`), all pages, oldest first; a missing issue raises. Remembered inside `remembered()`:
    of the threads of a sweep that ask for one issue at once (every task asks for the feature's), one reads it and the rest wait for
    what it read. A read that raised is remembered by no one: the next asker reads again."""
    if not _REMEMBERING[0]:
        return read_comments(issue)
    with _GATES_LOCK:
        gate = _GATES.setdefault(issue, threading.Lock())
    with gate:  # held for this one issue's read only: other issues are read beside it
        if issue not in _MEMO:
            nodes = read_comments(issue)
            if _REMEMBERING[0]:
                _MEMO[issue] = nodes
            return nodes
        return _MEMO[issue]

def read_comments(issue):
    """`comments`, read from Linear now."""
    nodes, cursor = [], None
    while True:
        data = fc_linear.linear_gql(COMMENTS, {"id": issue, "after": cursor})["issue"]
        if data is None:
            raise RuntimeError(f"no issue {issue}")
        nodes += data["comments"]["nodes"]
        if not data["comments"]["pageInfo"]["hasNextPage"]:
            break
        cursor = data["comments"]["pageInfo"]["endCursor"]
    return nodes

def adopted_path(proj):
    return Path(proj) / "results" / "evidence-adopted.json"

def adopt(proj, issue):
    """Read the evidence comments an older compose posted on the Linear issue into the project's ledger, once per issue, each row
    with its comment's time, so a project started before the ledger moved off Linear keeps the rows that count for it. Without a
    Linear key nothing is read and the issue is tried again later; a read that fails raises, as reading Linear always did."""
    with _STORE_LOCK:
        f = adopted_path(proj)
        done = set(json.loads(f.read_text())) if f.exists() else set()
    if issue in done or not fc_linear.linear_ready():
        return
    old = [{**r, "at": c["createdAt"]} for c in comments(issue) for r in parse_comment(c["body"])]
    if old:
        store(proj, issue, old)
    with _STORE_LOCK:
        done = set(json.loads(f.read_text())) if f.exists() else set()
        fc_core.atomic_write(f, json.dumps(sorted(done | {issue}), indent=2))

def rows(proj, issue, task_id=None, run_id=None, criterion_id=None):
    """Every evidence row of the issue in the project's ledger, once each at the latest time it was recorded, oldest first, filtered by task, run, or criterion."""
    if not issue or not proj:
        return []
    adopt(proj, issue)
    latest = {}
    for r in sorted((r for r in stored(proj) if r.get("issue") == issue), key=lambda r: r["at"]):
        latest.pop(r["event_id"], None)
        latest[r["event_id"]] = {k: v for k, v in r.items() if k != "issue"}
    return [r for r in latest.values() if (not task_id or not r.get("task_ids") or task_id in r["task_ids"])
           and (not run_id or r.get("run_id") == run_id)
           and (not criterion_id or not r.get("criterion_id") or criterion_id in r["criterion_id"])]

def task_rows(proj, issue, feature, task_id):
    """The task issue's rows and the feature issue's rows naming the task or no task, once each, oldest first."""
    out = rows(proj, issue, task_id=task_id)
    seen = {r["event_id"] for r in out}
    for r in out:
        r["shared"] = False
    if feature:
        for r in rows(proj, feature, task_id=task_id):
            if r["event_id"] not in seen:
                r["shared"] = True
                out.append(r)
    out.sort(key=lambda r: r["at"])
    return out

def table(rows, heading="## Evidence"):
    """The `## Evidence` section text (or one under `heading`): the verdict line and the 60 newest rows."""
    latest = {}
    for r in rows:
        if r["phase"] == "sufficiency":  # older compose code wrote them: a ledger that holds them still reads
            for c in r["criterion_id"]:
                latest[c] = r
    verdict = ", ".join(f'{c.split(":")[0]} {latest[c]["result"]}' for c in latest) or "not judged"
    lines = [heading, "", "Verdict: " + verdict, "",
             "| id | at (UTC) | source | phase | result | fails on base | criteria | detail |", "|---|---|---|---|---|---|---|---|"]
    for r in rows[::-1][:60]:
        fob = {True: "yes", False: "no", None: "-"}[r["fails_on_base"]]
        crits = ", ".join(c.split(":")[0] for c in r["criterion_id"]) or "all"
        detail = r["detail"].replace("|", "\\|")
        lines.append(f"| {r['event_id']} | {r['at'][:16].replace('T', ' ')} | {r['source']} | {r['phase']} | {r['result']} | {fob} | {crits} | {detail} |")
    return "\n".join(lines) + "\n"

def refresh(proj, issue, select=None):
    """Rewrite the issue description's `## Evidence` section from its rows, or from `select(issue)`, best effort. Nothing when
    the project's evidence goes to GitHub: there the table is a comment on each PR (fc_ghevidence)."""
    if not issue or on_github(proj) or not fc_linear.linear_ready():
        return None
    import fc_layout, fc_plan
    try:
        d = fc_linear.linear_gql("query($id: String!) { issue(id: $id) { id description labels { nodes { name } } } }", {"id": issue})["issue"]
        new = fc_plan.replace_section(d["description"] or "", "## Evidence", table(select(issue) if select else rows(proj, issue)))
        new = fc_layout.laid_out(new, [l["name"] for l in (d.get("labels") or {}).get("nodes") or []])
        if new != (d["description"] or ""):
            fc_linear.linear_gql("mutation($id: String!, $d: String!) { issueUpdate(id: $id, input: {description: $d}) { success } }",
                                 {"id": d["id"], "d": new})
    except Exception as e:
        fc_core.say(f"ledger {issue}: Evidence section not refreshed ({str(e)[:200]})")
