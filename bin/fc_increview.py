"""An incremental review (#577): verify remembers the tip its review read and the findings still open there, so the next review reads only
the diff since that tip. results/reviewed.json is {tip, merge_base, open: [finding, ...], at}; it is written when a review ends with no
tool error and no unjudged claim, so a run that did not read everything never counts as having read it."""

import json, time
from pathlib import Path
import fc_core
import fc_review
import fc_worktree

CONTEXT = 10  # lines of the code around each changed hunk the delta carries: a reviewer judges a change by what is next to it

def reviewed_file(proj):
    return Path(proj) / "results" / "reviewed.json"

def read_record(proj):
    """The recorded {tip, merge_base, open}, or None when there is none or it is damaged."""
    try:
        rec = json.loads(reviewed_file(proj).read_text())
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) and rec.get("tip") and rec.get("merge_base") and isinstance(rec.get("open"), list) else None

def git(repo, *args):
    return fc_core.sh(["git", *args], repo, check=False)

def merge_base(repo, cfg):
    return git(repo, "merge-base", fc_worktree.review_base(repo, cfg) or "main", "HEAD").stdout.strip()

def since(repo, proj, cfg, full):
    """(the tip the last review read, "") when the next review may read only the diff from it; else (None, why it reads the whole stack).
    The tip must still be in the stack and the stack must stand on the same fork point of the review base: a rebased or rewritten stack
    has other commits under the same work, and a moved base changes what the whole diff holds."""
    rec = read_record(proj)
    if full:
        return None, "--full-review asked for it"
    if not rec:
        return None, "no earlier review is recorded"
    if (now := merge_base(repo, cfg)) != rec["merge_base"]:
        return None, f"the stack's fork point from its review base moved ({rec['merge_base'][:9]} to {now[:9] or 'none'})"
    if git(repo, "merge-base", "--is-ancestor", rec["tip"], "HEAD").returncode:
        return None, f"the reviewed tip {rec['tip'][:9]} is not in the stack any more (rebased or rewritten)"
    return rec["tip"], ""

def flat(path):
    return str(path or "").removeprefix("./")

def describe(r):
    """The range a review read, for its log line and results/verify.json."""
    size = f"{r['chars']} characters of diff in {r['files']} file(s)" if r.get("files") is not None else f"{r['chars']} characters of diff"
    return f"incremental from {r['from'][:9]}: {size}" if r["mode"] == "incremental" else f"whole stack ({r['why']}): {size}"

def review(repo, proj, cfg, full, tests_pass, inputs, plan_for):
    """The review of what changed since the last reviewed tip, or of the whole stack when that cannot be told (see `since`), with
    rv["range"] saying which. `inputs(diff=None)` gives (diff, plan, docs, protected) as fc_verify.review_inputs does, `plan_for(files)` a
    pack's plan. Findings the last review left open stay open: one in a file the delta did not touch is carried (shown as `carried`, it
    still gates and goes to a fixer), one in a touched file is put to the reviewers again, who judge it against the new code, and
    one dismissed since is dropped. Code outside the delta is not read again: `compose verify --full-review` reads it all."""
    dismissed = fc_review.read_dismissed(proj)
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    tip, why = since(repo, proj, cfg, full)
    carried, again, note = [], [], ""
    if tip:
        diff = git(repo, "diff", f"-U{CONTEXT}", f"{tip}..{head}").stdout
        files = {flat(f) for f in git(repo, "diff", "--name-only", "--no-renames", f"{tip}..{head}").stdout.splitlines()}
        gone = {d["id"] for d in dismissed}
        live = [i for i in read_record(proj)["open"] if fc_review.finding_id(i) not in gone]
        carried, again = [i for i in live if flat(i.get("file")) not in files], [i for i in live if flat(i.get("file")) in files]
        r = {"mode": "incremental", "from": tip, "to": head, "chars": len(diff), "files": len(files), "carried": len(carried), "again": len(again)}
        note = (f"INCREMENTAL REVIEW: the diff below is only what changed since the last reviewed commit {tip[:9]}, with {CONTEXT} lines of context; "
                "the rest of the stack was reviewed then, and code that is not in the diff is not a finding.\n"
                + ("FINDINGS OPEN BEFORE THIS CHANGE IN FILES IT TOUCHES (report one again only when the changed code still has it):\n"
                   + "\n".join(f"- {i.get('file')}{':' + str(i['line']) if i.get('line') else ''}: {' '.join(str(i.get('note', '')).split())[:300]}" for i in again) + "\n" if again else "")
                + "\n")
    else:
        diff, r = None, {"mode": "whole", "why": why}
    if tip and not diff.strip():  # the reviewed tip is the stack top: nothing to read, no call to pay for
        rv = {"pass": True, "issues": [], "confirmed": [], "malformed": 0}
    else:
        diff, plan, docs, _ = inputs(diff)
        rv = fc_review.review_packs(cfg, diff, note + plan, docs, tests_pass, dismissed, lambda files: note + plan_for(files))
        r.update(chars=len(diff), **({} if tip else {"to": head}))
    carried = [{**i, "carried": True, "confirmed": True} for i in carried]
    rv["issues"], rv["confirmed"] = rv["issues"] + carried, rv["confirmed"] + carried
    rv["pass"] = rv["pass"] and not any(i.get("severity") == "high" for i in carried)
    rv["range"] = {**r, "text": describe(r)}
    return rv

def record(proj, repo, cfg, rv):
    """Keep the tip `rv` read and the findings open at it, unless the review ended in a tool error or left a claim unjudged."""
    if rv.get("error") or any(i.get("unjudged") or i.get("judge_error") for i in rv["issues"]) or not rv.get("range", {}).get("to"):
        return False
    reviewed_file(proj).parent.mkdir(parents=True, exist_ok=True)
    fc_core.atomic_write(reviewed_file(proj), json.dumps({"tip": rv["range"]["to"], "merge_base": merge_base(repo, cfg), "open": rv["confirmed"],
                                                          "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}, indent=2))
    return True
