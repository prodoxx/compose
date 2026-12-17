"""The `## Evidence` tables on GitHub, for a project whose evidence target is `github` (fc_evidence.target: verify.json `evidence`,
else the workspace's). The rows stay in the project's results/evidence.jsonl (fc_ledger); each of the stack's pull requests keeps
one comment, marked with MARK, that compose rewrites with the tables of its layer: each task's (what counts for it), and on the
top layer's PR the whole feature's. The PRs open ready for review; `ready` marks the ones compose opened as drafts before that."""
import json, os, subprocess
from pathlib import Path

import fc_core, fc_evidence, fc_ledger, fc_tasks

MARK = "<!-- compose:evidence -->"

def gh(args, cwd, payload=None):
    """A gh call that never stops to ask; `payload` goes to its stdin as JSON (`gh api --input -`)."""
    return subprocess.run(["gh", *args], cwd=cwd, capture_output=True, text=True,
                          input=None if payload is None else json.dumps(payload), stdin=subprocess.DEVNULL if payload is None else None,
                          env={**os.environ, "GH_PROMPT_DISABLED": "1"})

def placements(proj):
    """[(PR number, layer branch, task ids, top)] for the stack's submitted layers, bottom first: layers.json names each layer's
    tasks, results/prs.json its PR. A layer with no PR is left out; `top` marks the highest layer that has one."""
    proj = Path(proj)
    read = lambda f: json.loads(f.read_text()) if f.exists() else {}
    layers, prs = read(proj / "layers.json"), read(proj / "results" / "prs.json")
    out = [(prs[b], b, [t for t in tasks if t not in ("groundwork", "learnings")], False) for b, tasks in layers.items() if b in prs]
    if out:
        out[-1] = (*out[-1][:3], True)
    return out

def comments(repo, n):
    """Every comment on PR `n` as {id, body}, all pages; raises when gh cannot read them."""
    p = gh(["api", "--paginate", f"repos/{{owner}}/{{repo}}/issues/{n}/comments", "--jq", ".[] | {id: .id, body: .body} | @json"], repo)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout).strip()[-200:])
    return [json.loads(line) for line in p.stdout.splitlines() if line.strip()]

def pr_table(proj, repo, tasks, top):
    """The PR's evidence comment: a table per task of the layer, of what counts for it (fc_ledger.counted), and on the top layer
    the feature's newest rows."""
    feature = _feature(proj)
    metas = {m["id"]: m for m in fc_tasks.code_tasks(fc_tasks.load_tasks(proj))}
    sections = []
    for tid in tasks:
        meta = metas.get(tid)
        if not meta or not meta.get("linear"):
            continue
        counted = fc_ledger.counted(repo, proj, meta, fc_evidence.task_rows(proj, meta["linear"], feature, tid))
        sections.append(fc_evidence.table(counted, f"### Task {tid} ({meta['linear']}): {meta.get('title') or ''}".rstrip(": ")))
    if top and feature:
        sections.append(fc_evidence.table(fc_evidence.rows(proj, feature), "### The whole feature"))
    return f"{MARK}\n## Evidence\n\nWritten by compose from its evidence ledger after each verify; a hand edit is lost.\n\n" + \
        ("\n".join(sections) if sections else "No evidence recorded for this layer yet.\n")

def _feature(proj):
    """The feature issue of the project's linear.json, or None."""
    f = Path(proj) / "linear.json"
    try:
        return json.loads(f.read_text()).get("feature") if f.exists() else None
    except ValueError:
        return None

def publish(repo, proj):
    """Write each PR's evidence comment, adding it on a PR that has none and rewriting it in place when it changed. True when
    every PR has its current tables; each failure is said in one line, and the next publish writes it."""
    if not fc_evidence.on_github(proj):
        return True
    places = placements(proj)
    if not places:
        fc_core.say("evidence github: no submitted layer yet; the tables go on the PRs once the stack is submitted")
        return False
    ok = True
    for n, b, tasks, top in places:
        try:
            text = pr_table(proj, repo, tasks, top)
            mine = next((c for c in comments(repo, n) if (c["body"] or "").startswith(MARK)), None)
            if mine is None:
                p = gh(["api", f"repos/{{owner}}/{{repo}}/issues/{n}/comments", "--input", "-"], repo, {"body": text})
            elif mine["body"] != text:
                p = gh(["api", "-X", "PATCH", f"repos/{{owner}}/{{repo}}/issues/comments/{mine['id']}", "--input", "-"], repo, {"body": text})
            else:
                p = None
            if p is not None and p.returncode:
                raise RuntimeError((p.stderr or p.stdout).strip()[-200:])
            fc_core.say(f"evidence github: PR #{n} ({b}) table {'unchanged' if p is None else 'written'}")
        except Exception as e:
            ok = False
            fc_core.say(f"evidence github: PR #{n} ({b}) table not written ({str(e)[:200]})")
    return ok

def ready(repo, proj):
    """Mark each open draft PR of the stack ready for review, once per project: the drafts compose opened before PRs opened ready.
    results/ready-sweep.json records a sweep that read every PR, and later submits skip it, so a PR a person set back to draft stays one.
    True when none is left a draft."""
    done = Path(proj) / "results" / "ready-sweep.json"
    if done.exists():
        return True
    ok = True
    for n, b, _, _ in placements(proj):
        v = gh(["pr", "view", str(n), "--json", "isDraft,state"], repo)
        try:
            info = json.loads(v.stdout) if v.returncode == 0 else None
        except ValueError:
            info = None
        if info is None:
            ok = False
            fc_core.say(f"pr     #{n} ({b}) not read: {(v.stderr or v.stdout).strip()[-200:]}")
            continue
        if info.get("state") != "OPEN" or not info.get("isDraft"):
            continue
        p = gh(["pr", "ready", str(n)], repo)
        if p.returncode:
            ok = False
            fc_core.say(f"pr     #{n} ({b}) not marked ready: {(p.stderr or p.stdout).strip()[-200:]}")
        else:
            fc_core.say(f"pr     #{n} ({b}) ready for review")
    if ok and placements(proj):
        fc_core.atomic_write(done, json.dumps({"swept": True}))
    return ok
