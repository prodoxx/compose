"""The evidence ledger on GitHub, for a project whose evidence target is `github` (fc_evidence.target: verify.json `evidence`,
else the workspace's). fc_ledger keeps the rows in results/evidence.jsonl; this posts them on the stack's pull requests: a task's
rows on the PR of the layer that holds the task, the feature's on the top layer's PR. Each batch is one comment, its rows in a
fenced `evidence` block as on Linear, and each PR keeps one comment, marked with MARK, that compose rewrites with its
`## Evidence` tables. The PRs stay drafts while verification is pending (a verify submits them as drafts, fc_ship) and are
marked ready for review once a verify passes and every row is on its PR (`ready`)."""
import json, os, subprocess
from pathlib import Path

import fc_core, fc_evidence, fc_ledger, fc_tasks

MARK = "<!-- compose:evidence -->"
CHUNK = 80  # rows per comment: GitHub takes at most 65536 characters, and a row is under 500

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
    out = [(prs[b], b, [t for t in tasks if t != "groundwork"], False) for b, tasks in layers.items() if b in prs]
    if out:
        out[-1] = (*out[-1][:3], True)
    return out

def comments(repo, n):
    """Every comment on PR `n` as {id, body}, all pages; raises when gh cannot read them."""
    p = gh(["api", "--paginate", f"repos/{{owner}}/{{repo}}/issues/{n}/comments", "--jq", ".[] | {id: .id, body: .body} | @json"], repo)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout).strip()[-200:])
    return [json.loads(line) for line in p.stdout.splitlines() if line.strip()]

def comment_text(rows):
    """One batch of rows as a PR comment: the summary line Linear's comment starts with, the rows folded under it."""
    head = fc_ledger.comment_text(rows)
    first, _, rest = head.partition("\n\n")
    return f"<details><summary>{first} ({len(rows)} row{'s' * (len(rows) != 1)})</summary>\n\n{rest}\n\n</details>"

def pr_rows(proj, repo, tasks, top):
    """(every row that belongs on the PR, its `## Evidence` table): each task's issue rows, and on the top layer the feature's.
    The table shows what counts for each task (fc_ledger.counted) and the feature's newest rows."""
    feature = _feature(proj)
    metas = {m["id"]: m for m in fc_tasks.code_tasks(fc_tasks.load_tasks(proj))}
    every, sections = [], []
    for tid in tasks:
        meta = metas.get(tid)
        if not meta or not meta.get("linear"):
            continue
        every += fc_evidence.rows(proj, meta["linear"])
        counted = fc_ledger.counted(repo, proj, meta, fc_evidence.task_rows(proj, meta["linear"], feature, tid))
        sections.append(fc_evidence.table(counted, f"### Task {tid} ({meta['linear']}): {meta.get('title') or ''}".rstrip(": ")))
    if top and feature:
        own = fc_evidence.rows(proj, feature)
        every += own
        sections.append(fc_evidence.table(own, "### The whole feature"))
    seen, out = set(), []
    for r in every:
        if r["event_id"] not in seen:
            seen.add(r["event_id"])
            out.append({k: v for k, v in r.items() if k in fc_ledger.KEYS})
    text = f"{MARK}\n## Evidence\n\nWritten by compose from its evidence ledger after each verify; a hand edit is lost.\n\n" + \
        ("\n".join(sections) if sections else "No evidence recorded for this layer yet.\n")
    return out, text

def _feature(proj):
    """The feature issue of the project's linear.json, or None."""
    f = Path(proj) / "linear.json"
    try:
        return json.loads(f.read_text()).get("feature") if f.exists() else None
    except ValueError:
        return None

def publish(repo, proj):
    """Post every row not on its PR yet and rewrite each PR's evidence table. True when every PR took all of its rows; each
    failure is said in one line and leaves the rows in evidence.jsonl for the next publish. A row already in a PR's comments is
    never posted again, so a publish that died half way repeats nothing."""
    if not fc_evidence.on_github(proj):
        return True
    places = placements(proj)
    if not places:
        fc_core.say("evidence github: no submitted layer yet; rows stay in results/evidence.jsonl until the stack is submitted")
        return False
    ok = True
    for n, b, tasks, top in places:
        try:
            rows, text = pr_rows(proj, repo, tasks, top)
            have = comments(repo, n)
            posted = {r["event_id"] for c in have for r in fc_evidence.parse_comment(c["body"] or "")}
            new = [r for r in rows if r["event_id"] not in posted]
            for i in range(0, len(new), CHUNK):
                p = gh(["api", f"repos/{{owner}}/{{repo}}/issues/{n}/comments", "--input", "-"], repo, {"body": comment_text(new[i:i + CHUNK])})
                if p.returncode:
                    raise RuntimeError((p.stderr or p.stdout).strip()[-200:])
            mine = next((c for c in have if (c["body"] or "").startswith(MARK)), None)
            if mine is None:
                p = gh(["api", f"repos/{{owner}}/{{repo}}/issues/{n}/comments", "--input", "-"], repo, {"body": text})
            elif mine["body"] != text:
                p = gh(["api", "-X", "PATCH", f"repos/{{owner}}/{{repo}}/issues/comments/{mine['id']}", "--input", "-"], repo, {"body": text})
            else:
                p = None
            if p is not None and p.returncode:
                raise RuntimeError((p.stderr or p.stdout).strip()[-200:])
            fc_core.say(f"evidence github: PR #{n} ({b}) {len(new)} new row{'s' * (len(new) != 1)}, table {'unchanged' if p is None else 'written'}")
        except Exception as e:
            ok = False
            fc_core.say(f"evidence github: PR #{n} ({b}) not updated ({str(e)[:200]}); its rows stay in results/evidence.jsonl")
    return ok

def ready(repo, proj):
    """Mark each open draft PR of the stack ready for review; True when none is left a draft."""
    ok = True
    for n, b, _, _ in placements(proj):
        v = gh(["pr", "view", str(n), "--json", "isDraft,state"], repo)
        try:
            info = json.loads(v.stdout) if v.returncode == 0 else None
        except ValueError:
            info = None
        if info is None:
            ok = False
            fc_core.say(f"evidence github: PR #{n} ({b}) not read: {(v.stderr or v.stdout).strip()[-200:]}")
            continue
        if info.get("state") != "OPEN" or not info.get("isDraft"):
            continue
        p = gh(["pr", "ready", str(n)], repo)
        if p.returncode:
            ok = False
            fc_core.say(f"evidence github: PR #{n} ({b}) not marked ready: {(p.stderr or p.stdout).strip()[-200:]}")
        else:
            fc_core.say(f"evidence github: PR #{n} ({b}) ready for review")
    return ok
