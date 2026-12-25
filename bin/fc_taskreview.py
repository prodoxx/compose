"""compose review: the diff review of one task's change, or of a commit range, outside the full verify."""

import json, re, sys, time
from pathlib import Path
import fc_core, fc_tasks, fc_worktree, fc_models, fc_layers, fc_ledger, fc_proof, fc_review, fc_verify, fc_designmatch


def resolve(repo, ref):
    """The commit `ref` names, or None."""
    p = fc_core.sh(["git", "rev-parse", "--verify", "-q", f"{ref}^{{commit}}"], repo, check=False)
    return p.stdout.strip() if p.returncode == 0 else None

def task_range(repo, proj, cfg, tid):
    """(base, tip) of task `tid`: its branch, and the branch it was built on (results/NNN.json `base`, the highest layer below it)
    while that still exists, else the review base."""
    tip = fc_worktree.task_branch(repo, proj, tid)
    if not resolve(repo, tip):
        sys.exit(f"review: task {tid} has no branch {tip}; review a change that is merged with --range <base>..<tip>")
    f = proj / "results" / f"{tid}.json"
    built_on = (json.loads(f.read_text()).get("base") if f.exists() else None) or "HEAD"
    base = built_on if built_on != "HEAD" and resolve(repo, built_on) else fc_worktree.review_base(repo, cfg)
    if not base:
        sys.exit(f"review: no base branch for task {tid}; pass --range <base>..<tip>")
    return base, tip

def given_range(repo, text):
    """(base, tip) of a `<base>..<tip>` argument whose two ends are commits."""
    base, _, tip = text.partition("..")
    if not (base and tip) or tip.startswith(".") or not (resolve(repo, base) and resolve(repo, tip)):
        sys.exit(f"review: --range wants <base>..<tip>, two commits that exist here; got {text!r}")
    return base, tip

def review_event(proj, meta, sha, rv):
    """The ledger event of one review, for `meta`'s task or (None) the feature: pass, fail on a confirmed high, error when only a
    confirm call failed."""
    result = "pass" if rv["pass"] else "fail" if any(i["severity"] == "high" for i in rv["confirmed"]) else "error"
    run, ids = (fc_ledger.run_id(proj, meta["id"]), fc_ledger.criterion_ids(meta)) if meta else ("", [])
    return fc_ledger.event(run, sha, [meta["id"]] if meta else [], ids, "review", "review", result, None,
                           f"{len(rv['confirmed'])} confirmed of {len(rv['issues'])} raised" + (f", {len(rv['dismissed'])} dismissed by the team lead" if rv.get("dismissed") else ""))

def frames(a, proj):
    """{id: finding} of the frames `--dismiss-node` names in the Figma nodes of the one task `--only` names: each is an element of the node
    as compose read it, and never the node itself, which would leave the task with no design to compare."""
    metas = [m for m in fc_tasks.load_tasks(proj) if m["id"] in fc_core.task_ids(a.only)]
    if len(metas) != 1 or not metas[0].get("figma_nodes"):
        sys.exit("review --dismiss-node needs --only <id>, one task with figma_nodes: the same frame may be another task's to build")
    els = [el for _, doc in fc_designmatch.task_docs(proj, metas[0]) for el in fc_designmatch.elements(doc)]
    known, out = {el["id"]: el for el in els}, {}
    for node in (x.strip().replace("-", ":") for x in a.dismiss_node.split(",") if x.strip()):
        if node not in known or known[node]["parent"] is None:
            sys.exit(f"review: {node} is " + ("the whole node of" if node in known else "no element of the Figma nodes of") + f" task {metas[0]['id']}; its frames are\n"
                     + "\n".join(f"  {el['id']} {fc_designmatch.label(el)}" for el in els if el["depth"] == 1))
        finding = fc_review.node_finding(metas[0]["id"], node, fc_designmatch.label(known[node]))
        out[fc_review.finding_id(finding)] = finding
    return out

def cmd_dismiss(a, proj, repo):
    """`review --dismiss <id>[,<id>] --reason "<why>"`: the team lead's word that a confirmed finding is false, or that an acceptance
    criterion verify left neither MET nor proven by a test (its row prints an id) is met, or that the unproven story criterion
    `<story>:AC<n>` counts as proven, kept by the id of its words as they are now, so an edit voids it. It is kept in the
    project's dismissed.json with its reason, written on the feature issue's evidence ledger, and left out of every later review and
    verify (fc_review.llm_review), so it stops failing the stack and no fix round chases it."""
    reason = " ".join((a.reason or "").split())
    if not reason:
        sys.exit("review --dismiss needs --reason <why the finding is false, or the criterion met>: the reason is kept with the dismissal, on the ledger and in the project's dismissed.json")
    top = None  # the stack top, when a story criterion is dismissed
    if getattr(a, "dismiss_node", None):
        if a.dismiss:
            sys.exit("review takes --dismiss or --dismiss-node, not both")
        known = frames(a, proj)
        ids = list(known)
    else:
        known = fc_review.last_confirmed(proj)
        ids = [x.strip() for x in a.dismiss.split(",") if x.strip()]
        if any(":AC" in i for i in ids):
            top = fc_layers.stack_top(repo, proj)
            known.update({f"{r['story']}:{r['ac']}": {"file": f"{r['story']} {r['ac']}", "severity": "high", "note": r["text"], "phase": "acceptance", "criterion": r["id"]}
                          for r in fc_proof.unproven(repo, proj, top)})
    found = {i: [i] if i in known else [k for k in known if len(i) >= 4 and k.startswith(i) and ":AC" not in k] for i in ids}
    bad = [i for i, ks in found.items() if len(ks) != 1]
    if bad:
        listing = "\n".join(f"  {k} [{f.get('severity')}] {f.get('file')}: {' '.join(str(f.get('note', '')).split())[:100]}" for k, f in known.items())
        sys.exit(f"review: {', '.join(bad)} names no one confirmed finding of the last verify or review, nor an unproven criterion, of {proj.name}" + (f"; the confirmed ones are\n{listing}" if listing else "; there are none"))
    path = proj / "linear.json"
    feature = json.loads(path.read_text()).get("feature") if path.exists() else None
    sha = fc_core.sh(["git", "rev-parse", "HEAD"], repo, check=False).stdout.strip()
    events = []
    for i in ids:
        finding = known[found[i][0]]
        record = fc_review.keep_dismissal(proj, finding, reason)
        fc_core.say(f"review dismissed {record['id']} {finding.get('file')}{':' + str(finding['line']) if finding.get('line') else ''} [{finding.get('severity')}]: {reason}")
        task = [finding["task"]] if finding.get("task") else []  # an acceptance criterion's dismissal names its task
        events.append(fc_ledger.event("", sha, task, [], finding.get("phase") or ("acceptance" if task else "review"), "dismiss", "dismissed", None, f"{record['id']} {finding.get('file')}: {reason}"))
    if top:
        fc_proof.refresh(repo, proj, top)  # what status and the next roll-up read
    if feature and fc_ledger.record(proj, feature, events) is False:
        fc_core.say("review FAIL  the dismissal is kept in dismissed.json but not saved in the evidence ledger: " + ", ".join(e["event_id"] for e in events))
        sys.exit(1)
    print("the next verify and review leave a finding with that id out and tell the confirm step it was judged false; remove its entry from "
          f"{fc_review.dismissed_file(proj)} to undo it")

def cmd_review(a):
    proj = fc_core.project_dir(a); repo = Path(a.repo).resolve()
    if getattr(a, "dismiss", None) or getattr(a, "dismiss_node", None):
        return cmd_dismiss(a, proj, repo)
    only = fc_core.task_ids(a.only)
    if not only and not a.range:
        sys.exit("review needs --only <ids> (each task's own change) or --range <base>..<tip>")
    cfg_path = proj / "verify.json"
    cfg = json.loads(cfg_path.read_text()) if cfg_path.exists() else {}
    tasks = fc_tasks.load_tasks(proj, required=bool(only))
    metas = {m["id"]: m for m in tasks}
    if [x for x in only if x not in metas]:
        sys.exit(f"review: no task {', '.join(x for x in only if x not in metas)} in the last sync; `compose tasks --project {proj.name}` lists them")
    ranged = given_range(repo, a.range) if a.range else None
    # One review of the range (the tasks named only brief it), else one review per task over its own change.
    scopes = [(ranged, [metas[x] for x in only])] if ranged else [(task_range(repo, proj, cfg, x), [metas[x]]) for x in only]
    path = proj / "linear.json"
    feature = json.loads(path.read_text()).get("feature") if path.exists() else None
    (proj / "results").mkdir(exist_ok=True)
    ok = True
    for (base, tip), group in scopes:
        t0 = time.time()
        name = ",".join(m["id"] for m in group) or "the range"
        spec = f"{base}..{tip}" if ranged else f"{base}...{tip}"
        diff = fc_core.sh(["git", "diff", spec], repo, check=False).stdout
        if not diff.strip():
            sys.exit(f"review: {name} has no change in {spec}; a task already merged into {base} is reviewed with --range <base>..<tip>")
        diff, plan, docs, _ = fc_verify.review_inputs(repo, proj, cfg, group, diff)
        fc_core.say(f"review start {name}  {spec}")
        try:
            rv = fc_review.llm_review(cfg, diff, plan, docs, False, fc_review.read_dismissed(proj))
        except fc_models.PaymentRequired as e:
            sys.exit(f"review stopped on PAYMENT REQUIRED ({e}); nothing was recorded for {name}")
        rv["seconds"] = round(time.time() - t0, 1)
        sha = resolve(repo, tip)
        fc_core.atomic_write(proj / "results" / (f"review-{group[0]['id']}.json" if not ranged else f"review-range-{resolve(repo, base)[:7]}-{sha[:7]}.json"),
                             json.dumps({"scope": spec, "tip": sha, "tasks": [m["id"] for m in group], "review": rv, "cost": fc_core.LEDGER.snapshot()}, indent=2))
        ok &= rv["pass"]
        fc_core.say(f"review {'ok  ' if rv['pass'] else 'FAIL' if any(i['severity'] == 'high' for i in rv['confirmed']) else 'TOOL ERROR'} {fc_core.fmt(rv['seconds']):>8}  "
                    f"{name}: {len(rv['confirmed'])} confirmed of {len(rv['issues'])} raised"
                    + (f", {rv['malformed']} malformed dropped" if rv.get("malformed") else ""))
        if rv.get("error"):
            print(f"           {rv['error']}")
        for i in rv["confirmed"]:
            print(f"           confirmed {fc_verify.issue_line(i)}\n             id {fc_review.finding_id(i)}\n             Evidence: {i.get('evidence', '')}"
                  + (f"\n             Must read: {i['fix'] or '(remove the line)'}" if "fix" in i else ""))
        for i in fc_review.departures(rv["confirmed"]):
            print(f"           {fc_review.departure_line(i)}")
        for d in rv.get("dismissed", []):
            print(f"           dismissed {d['id']} {d['file']}: {d['reason']}")
        if rv["confirmed"]:
            print(f"           a false finding is dismissed with its id and a reason, and is left out of every later review: compose review --project {proj.name} --dismiss <id> --reason \"<why it is false>\"")
        # The review lands on each reviewed task's issue, else the feature's.
        for m in group:
            fc_ledger.record_task(repo, proj, m, [review_event(proj, m, sha, rv)])
        if not group:
            fc_ledger.record(proj, feature, [review_event(proj, None, sha, rv)])
    for issue in list(dict.fromkeys(i for i, _ in fc_ledger.UNSAVED)):
        fc_ledger.add_row(proj, issue, [])
    lost = fc_ledger.unsaved()
    if lost:
        ok = False
        fc_core.say("review FAIL  evidence not saved: " + ", ".join(r["event_id"] for r in lost))
    fc_core.say(fc_core.LEDGER.line())
    sys.exit(0 if ok else 1)
