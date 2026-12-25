"""Which story criteria are unproven, and why: one rule over the evidence ledger, by each criterion's label (fc_routerec.story_proofs).
`hand` needs a met hand test verdict on the code as it stands; `auto` needs its tasks' checks, the full checks at the stack top and no
confirmed NOT_MET. A story with no labels is not held, only counted. fc_ac, which ranks below, reads the answer from results/proof.json."""
import functools
import json

import fc_ac, fc_core, fc_evidence, fc_ledger, fc_routerec, fc_tasks


def commit_of(repo, proj, top=None):
    """The commit of `top`, the stack top as the caller resolved it (this module ranks below fc_layers); else the project branch's, else HEAD's. "" when git has none."""
    for ref in (top,) if top else (fc_core.project_branch(proj), "HEAD"):
        if sha := fc_core.sh(["git", "rev-parse", "--verify", "-q", ref + "^{commit}"], repo, check=False).stdout.strip():
            return sha
    return ""


def checks_gap(proj, feature, top):
    """Why the full checks do not stand at `top`, "" when they do. Verify writes a row per check, and the ledger keeps a row that repeats
    at one commit once, so each check is judged by its own newest row; a `skipped` row (a review-only verify) says nothing about any check."""
    if not fc_core.project_config(proj).get("checks"):
        return "verify.json has no checks"
    newest = {r["detail"].rpartition(": exit ")[0] or r["detail"]: r["result"] for r in fc_evidence.rows(proj, feature)
              if r["phase"] == "checks" and r["source"] == "verify" and top and r["commit_sha"] == top and r["result"] != "skipped"}
    return "" if newest and set(newest.values()) == {"pass"} else "no verify has passed its checks at the stack top"


def task_passed(repo, proj, feature, meta):
    """Whether the task's newest counted `final` row is a pass."""
    rows = fc_ledger.counted(repo, proj, meta, fc_evidence.task_rows(proj, meta.get("linear"), feature, meta["id"]))
    return [r["result"] for r in rows if r["phase"] == "final"][-1:] == ["pass"]


def hand_gap(repo, proj, sid, cid, files, top):
    """Why the hand test does not prove criterion `cid`, "" when it does. With no `files` (no task names any) a change anywhere counts."""
    rows = [r for r in fc_evidence.rows(proj, sid) if r["phase"] == "hand" and cid in r["criterion_id"]]
    if not rows:
        return "no hand test verdict: compose handtest"
    if rows[-1]["result"] != "pass":
        return "hand test verdict was unmet"
    same = fc_core.sh(["git", "diff", "--quiet", rows[-1]["commit_sha"], top, "--", *files], repo, check=False).returncode == 0
    return "" if same else "the code under it changed since its hand test verdict"


def judge(repo, proj, top):
    """(the unproven criteria, each with its `text`; how many stories have no labels) at the commit `top`."""
    link = proj / "linear.json"
    feature = json.loads(link.read_text()).get("feature") if link.exists() else None
    metas = {m["id"]: m for m in fc_tasks.load_tasks(proj)}
    accepted, dismissed = fc_ac.acceptance(proj), fc_ac.dismissed(proj)
    checks = checks_gap(proj, feature, top)
    passed = functools.lru_cache(None)(lambda t: t in metas and task_passed(repo, proj, feature, metas[t]))  # only the tasks an `auto` criterion rests on, once each
    out, unlabelled = [], 0
    for sid, story, kids in fc_ac.stories(fc_tasks.linear_cache(proj).get("issues") or {}):
        labels = fc_routerec.story_proofs(story["description"])
        if labels is None:
            unlabelled += 1
            continue
        acs, tasks = fc_ac.trace(story["description"], kids)
        verdicts = {r["ac"]: r for r in ((accepted.get("stories") or {}).get(sid) or {}).get("rows") or []}
        for n, text in acs:
            cid, verdict, label = fc_ledger.story_criterion_id(sid, n, text), verdicts.get(n, {}), labels.get(n, "?")
            waived = verdict.get("criterion") == text and (verdict.get("dismissed") or verdict.get("id") in dismissed)
            if waived or cid in dismissed:
                continue
            cover = sorted(t for t, v in tasks.items() if n in (v or ()))
            if label == "hand":
                files = sorted({f for t in cover if t in metas for f in metas[t]["files"] + metas[t].get("delete", [])})
                why = [hand_gap(repo, proj, sid, cid, files, top)]
            elif label == "auto":
                why = [f"task {t} has not passed its check" for t in cover if not passed(t)] if cover else ["no task names it in `covers:`"]
                why.append(checks)
                if verdict.get("confirmed") and not verdict.get("proven_by"):
                    why.append(f"not met at the verified tip {str(accepted.get('commit') or '')[:7]} ({str(verdict.get('evidence') or '')[:80].strip()})")
            else:
                why = ["not labelled: compose route"]
            if why := "; ".join(filter(None, why)):
                out.append({"story": sid, "ac": f"AC{n}", "label": label, "why": why, "text": text})
    return out, unlabelled


def unproven(repo, proj, top=None):
    """[{"story", "ac", "label", "why"}] of every criterion of a labelled story that has no proof at the stack top `top` (see commit_of)."""
    return [{k: r[k] for k in ("story", "ac", "label", "why")} for r in judge(repo, proj, commit_of(repo, proj, top))[0]]


def hand_todo(repo, proj, top=None):
    """[{"story", "ac", "text"}]: the `hand` criteria the next hand test has to see."""
    return [{k: r[k] for k in ("story", "ac", "text")} for r in judge(repo, proj, commit_of(repo, proj, top))[0] if r["label"] == "hand"]


def refresh(repo, proj, top=None):
    """`unproven`, also kept in results/proof.json for the readers that rank below this module or run no git."""
    sha = commit_of(repo, proj, top)
    rows, unlabelled = judge(repo, proj, sha)
    stories = {}
    for r in rows:
        stories.setdefault(r["story"], []).append([r["ac"], r["why"]])
    (proj / "results").mkdir(parents=True, exist_ok=True)
    fc_core.atomic_write(proj / "results" / fc_ac.PROOF, json.dumps({"commit": sha, "stories": stories, "unlabelled": unlabelled}, indent=2))
    return [{k: r[k] for k in ("story", "ac", "label", "why")} for r in rows]
