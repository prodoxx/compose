"""The evidence ledger's write side: evidence events, kept as JSON rows in the project's results/evidence.jsonl under the task or
feature issue they belong to (fc_evidence.store), and kept in memory while the file does not take them. Stages hand it events and
never write the ledger themselves; fc_evidence reads the rows back and derives the `## Evidence` table, which `record` puts on the
Linear issue (or fc_ghevidence on the stack's PRs). No row is ever posted as a comment."""

import hashlib, json, secrets, threading

import fc_core, fc_evidence, fc_tasks

KEYS = ("event_id", "run_id", "commit_sha", "task_ids", "criterion_id", "phase", "source", "result", "fails_on_base", "detail")
DETAIL = 160  # characters of an event's detail that are kept

def event(run_id, commit_sha, task_ids, criterion_id, phase, source, result, fails_on_base, detail):
    """One evidence event: a dict with the keys of KEYS in order and an event_id hashed from the rest."""
    d = {"run_id": run_id, "commit_sha": commit_sha, "task_ids": list(task_ids), "criterion_id": list(criterion_id), "phase": phase,
         "source": source, "result": result, "fails_on_base": fails_on_base,
         "detail": " ".join(fc_core.scrub(detail).split())[:DETAIL]}
    return {"event_id": hashlib.sha256(json.dumps(d, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12], **d}

def criterion_ids(meta):
    """`<task id>.<order>:<hash of the text>` for each criterion of the task, in order."""
    return [f"{meta['id']}.{n}:{hashlib.sha256(c.encode()).hexdigest()[:8]}"
            for n, c in enumerate(fc_tasks.parse_criteria(meta.get("body", "")), 1)]

def story_criterion_id(sid, n, text):
    """`<story id>.AC<n>:<hash of the text>`: an edited criterion gets a new id."""
    return f"{sid}.AC{n}:{hashlib.sha256(text.encode()).hexdigest()[:8]}"

def run_id(proj, tid, fresh=False):
    """The task's run id, kept in results/runs.json; a new one when it has none or `fresh` is true."""
    f = proj / "results" / "runs.json"
    with _LOCK:  # two tasks given an id at once each read and write the whole file
        runs = json.loads(f.read_text()) if f.exists() else {}
        if fresh or tid not in runs:
            runs[tid] = secrets.token_hex(6)
            (proj / "results").mkdir(exist_ok=True)
            fc_core.atomic_write(f, json.dumps(runs, indent=2))
        return runs[tid]

UNSAVED = []
_LOCK = threading.RLock()  # around every change of UNSAVED and runs.json: a verify's sweeps record one task's rows beside another's

def add_row(proj, issue, rows):
    """Keep the issue's unsaved rows and these in the project's ledger; False while anything stays unsaved, which only a file that
    cannot be written (a full or read-only disk) leaves: the rows wait in memory and the next call for the issue writes them first.
    No issue, nothing kept."""
    if not issue:
        return True
    batch = {}
    with _LOCK:
        for r in [t[1] for t in UNSAVED if t[0] == issue] + list(rows):
            batch.pop(r["event_id"], None)  # an event recorded again stands where it was recorded last
            batch[r["event_id"]] = r
    batch = list(batch.values())
    try:
        if batch:
            fc_evidence.store(proj, issue, batch)
    except OSError as e:
        with _LOCK:
            UNSAVED[:] = [t for t in UNSAVED if t[0] != issue] + [(issue, r) for r in batch]
        fc_core.say(f"ledger {issue}: evidence not saved, kept in memory: {', '.join(r['event_id'] for r in batch)} ({str(e)[:200]})")
        return False
    with _LOCK:
        UNSAVED[:] = [t for t in UNSAVED if t[0] != issue]
    return True

def unsaved():
    """The rows not saved yet, every issue, in order."""
    return [r for _, r in UNSAVED]

def record(proj, issue, events):
    """Keep the events on the issue, then refresh its `## Evidence` section; the write's result."""
    ok = add_row(proj, issue, events)
    if ok:
        fc_evidence.refresh(proj, issue)
    return ok

def run_events(proj, repo, meta, result):
    """The evidence events of one finished task's run result, in order."""
    if result["status"] == "held":
        return []
    sha = lambda ref: fc_core.sh(["git", "rev-parse", "--verify", "-q", ref + "^{commit}"], repo, check=False).stdout.strip()
    run, ids = run_id(proj, meta["id"]), criterion_ids(meta)
    ev = lambda s, phase, res, base, detail: event(run, s, [meta["id"]], ids, phase, "run", res, base, detail)
    if result["status"] == "already_green":
        return [ev(sha("HEAD"), "red", "pass", False, "test already passes before the change")]
    out = [ev(sha(result["base"]), "red", "fail_expected", True, "test fails before the change")] if "base" in result else []
    for e in result.get("log") or []:
        if "test_exit" in e:
            tampered = e.get("tampered") or []
            lines = [ln for ln in (e.get("test_output") or "").splitlines() if ln.strip()]
            detail = f"attempt {e['attempt']}: test exit {e['test_exit']}" + (f", tampered {', '.join(tampered)}" if tampered else "") + \
                (f": {lines[-1]}" if lines else "")
            out.append(ev("", "attempt", "fail" if e["test_exit"] or tampered else "pass", None, detail))
        elif e.get("error") and not e.get("rate_limited"):
            out.append(ev("", "attempt", "error", None, f"attempt {e['attempt']}: {e['error']}"))
    status = result["status"]
    final = "pass" if status == "passed" else "fail" if status == "failed" or status.startswith("rejected_") else "error"
    out.append(ev(sha(result["branch"]) if status == "passed" else "", "final", final, None, f"{status} after {result['attempts']} attempts"))
    return out

def counted(repo, proj, meta, rows):
    """Copies of the rows that count for the task: its run, its revision at the task branch tip, and its current criteria."""
    sha = lambda ref: fc_core.sh(["git", "rev-parse", "--verify", "-q", ref + "^{commit}"], repo, check=False).stdout.strip()
    f = proj / "results" / f"{meta['id']}.json"
    b = (json.loads(f.read_text()).get("branch") or "HEAD") if f.exists() else "HEAD"
    tip = sha(b) or sha("HEAD")
    same = lambda s, paths: bool(paths) and fc_core.sh(["git", "diff", "--quiet", s, tip, "--", *paths], repo, check=False).returncode == 0
    run, ids = run_id(proj, meta["id"]), criterion_ids(meta)
    out = []
    for r in rows:
        if r["task_ids"] and meta["id"] not in r["task_ids"]:
            continue
        if not r.get("shared") and r["run_id"] != run:
            continue
        if r["commit_sha"]:
            if r.get("fails_on_base"):
                if not same(r["commit_sha"], meta.get("protected") or []):
                    continue
            elif r["commit_sha"] != tip and not same(r["commit_sha"], meta.get("files") or []):
                continue
        kept = [c for c in r["criterion_id"] if c in ids]
        if r["criterion_id"] and not kept:
            continue
        out.append({**r, "criterion_id": kept})
    return out

def record_task(repo, proj, meta, events):
    """`record` for a task issue: write the events, then refresh its `## Evidence` section from the rows that count. No events,
    no Linear round trip: the section already shows the rows that count."""
    if not events:
        return True
    issue = meta.get("linear")
    path = proj / "linear.json"
    feature = json.loads(path.read_text()).get("feature") if path.exists() else None
    ok = add_row(proj, issue, events)
    if ok:
        fc_evidence.refresh(proj, issue, lambda i: counted(repo, proj, meta, fc_evidence.task_rows(proj, i, feature, meta["id"])))
    return ok

def checks_stand(proj, sha, cmds):
    """Record that a fix round's layer gate passed every check of `cmds` on the tree of `sha`, a row per check as verify writes them, so fc_proof
    reads the checks as standing there. No exit code: the gate also accepts a test that fails on the stack's base and that the stack does not touch."""
    path = proj / "linear.json"
    feature = json.loads(path.read_text()).get("feature") if path.exists() else None
    return record(proj, feature, [event("", sha, [], [], "checks", "verify", "pass", None, f"{c}: exit accepted by the layer gate on the top layer") for c in cmds])

def verify_record(proj, repo, report):
    """Record one verify round's evidence: checks, e2e, review on the feature issue, scoped, acceptance and design on each task issue in
    one batch; True when all saved. An acceptance row the round reused from an earlier verify is on its issue already and
    still counts (the task's files are unchanged since), so it is not written again."""
    path = proj / "linear.json"
    feature = json.loads(path.read_text()).get("feature") if path.exists() else None
    sha = fc_core.sh(["git", "rev-parse", "HEAD"], repo, check=False).stdout.strip()

    def result(e):
        if e.get("tool_error") or "JEV_GAVE_UP" in e.get("output", "") + e.get("stdout", "") + e.get("stderr", ""):
            return "error"
        return "pass" if e["exit"] == 0 else "dismissed" if e.get("dismissed") else "fail"

    ev = lambda phase, r, detail: event("", sha, [], [], phase, "verify", r, None, detail)
    checks = [ev("checks", result(c), f"{c['cmd']}: exit {c['exit']}") for c in report.get("checks", [])]
    e2e = [ev("e2e", result(c), f"{c['name']}: exit {c['exit']}") for c in report.get("e2e", [])]
    rv = report.get("review")
    if rv is None:
        review = [ev("review", "skipped", "review did not run")]
    else:
        review = [ev("review", "pass" if rv["pass"] else "fail", f"{len(rv['confirmed'])} confirmed of {len(rv['issues'])} raised"
                                                              + (f", {len(rv['dismissed'])} dismissed by the team lead" if rv.get("dismissed") else ""))] \
            + [ev("review", "dismissed", f"{d['id']} {d['file']}: {d['reason']}") for d in rv.get("dismissed", [])]
    acc = report.get("acceptance")
    rows = (acc or {}).get("criteria")
    oks = [record(proj, feature, checks or [ev("checks", "skipped", "no checks ran")]),
           record(proj, feature, e2e or [ev("e2e", "skipped", "no e2e cases ran")]),
           record(proj, feature, review)]
    if not rows:
        if acc is None:
            oks.append(record(proj, feature, [ev("acceptance", "skipped", "acceptance did not run")]))
        elif "error" in acc:
            oks.append(record(proj, feature, [ev("acceptance", "error", acc["error"])]))
        else:
            oks.append(record(proj, feature, [ev("acceptance", "skipped", acc.get("note", ""))]))
    for t in fc_tasks.code_tasks(fc_tasks.load_tasks(proj)):
        ids, rid = criterion_ids(t), run_id(proj, t["id"])
        texts = fc_tasks.parse_criteria(t.get("body", ""))
        tev = lambda cid, phase, r, detail: event(rid, sha, [t["id"]], cid, phase, "verify", r, None, detail)
        scoped = [tev(ids, "scoped", result(c), f"{c['cmd']}: exit {c['exit']}") for c in report.get("scoped", []) if c["cmd"] == t["test"]]
        acceptance = []
        for row in (rows or []):
            if row["task"] != t["id"] or row.get("reused"):
                continue
            r = "error" if row.get("judge_error") or row["choice"] is None else "pass" if row["choice"] == "MET" or row.get("proven_by") else "dismissed" if row.get("dismissed") else "fail" if row.get("confirmed") else "unclear"
            acceptance.append(tev([ids[texts.index(row["criterion"])]], "acceptance", r, f"{row['choice']}: p_met {row['p_met']}, p_not_met {row['p_not_met']}" + (f", proven by test event {row['proven_by']}" if row.get("proven_by") else "")))
        design = [tev([], "design", d["result"], d["detail"]) for d in (report.get("design") or {}).get("tasks", []) if d["task"] == t["id"] and not d.get("reused")]
        oks.append(record_task(repo, proj, t, scoped + acceptance + design))
    return all(oks)
