"""Which story criteria are unproven, and why: one rule over the evidence ledger, by each criterion's label (fc_routerec.story_proofs).
Each needs every task that covers it passed. Then `hand` needs a met hand test verdict on the code as it stands, and `auto` the full checks
passing at the stack top and no confirmed NOT_MET. With no `checks` in verify.json neither label is proven, and with `jev_acceptance` false no `auto` one. A criterion with no covering task passed yet is not judged, nor is a Done story; a story
with no labels is only counted, and so is a labelled one whose tasks name no criteria (no `covers:`). fc_ac, which ranks below, reads the answer from results/proof.json."""
import json

import fc_ac, fc_core, fc_evidence, fc_ledger, fc_routerec, fc_tasks

BUILT = ("passed", "already_green", "hand_done")  # the results a submit takes (fc_reviewfix.KEPT and fc_stack.HELD_STATUSES, which rank above)
NOT_RUN = "no verify has passed its checks at the stack top: compose verify"  # the one gap a fix round's own layer gate closes too (fc_ship.layer_gate)
NO_CHECKS = "verify.json has no checks"  # nothing ever runs then: no criterion is proven, a `hand` one neither
JUDGE_OFF = "the acceptance judge is off in verify.json (jev_acceptance)"  # the switch only: a judge stage the depth skips (FAST) is no missing proof


def commit_of(repo, proj, top=None):
    """The commit of `top`, the stack top as the caller resolved it (this module ranks below fc_layers); else the project branch's, else HEAD's. "" when git has none."""
    for ref in (top,) if top else (fc_core.project_branch(proj), "HEAD"):
        if sha := fc_core.sh(["git", "rev-parse", "--verify", "-q", ref + "^{commit}"], repo, check=False).stdout.strip():
            return sha
    return ""


def checks_gap(repo, proj, feature, top):
    """Why the full checks do not stand at `top`, "" when they do: each command now in `checks` needs its newest row there to be a pass (verify
    writes a row per check, and so does the layer gate of a fix round: fc_ledger.checks_stand). At a stack top verify runs, and records, a command with its absolute paths moved to the stack worktree, so a
    row is known by either form."""
    cmds = fc_core.project_config(proj).get("checks")
    if not cmds:
        return NO_CHECKS
    root = fc_ac.read(proj / "results" / "slots.json").get("stackroot") or proj / "worktrees" / ".stackroot"  # fc_worktree.stack_worktree, which ranks above
    shown = lambda c: fc_ledger.event("", "", [], [], "", "", "", None, f"{c}: exit ")["detail"]  # as the ledger cleans and cuts it
    rows = [r for r in fc_evidence.rows(proj, feature) if r["phase"] == "checks" and r["source"] == "verify" and top and r["commit_sha"] == top]
    for c in cmds:
        forms = (shown(c), shown(fc_core.at_root(c, (repo, fc_core.main_checkout(repo)), root)))
        mine = [r for r in rows if r["detail"].startswith(forms)]
        if not mine or any(r["result"] != "pass" for r in mine if r["at"] == mine[-1]["at"]):  # two long commands the cut makes alike: both must pass
            return NOT_RUN
    return ""


def passed_tasks(proj, issues):
    """The ids of the tasks that passed, of every task among the stored `issues`, another repo's too: the issue is Done, or this repo's
    result is one a submit takes, or for a task that is not code (a design) the issue is In Review."""
    metas, out = {m["id"]: m for m in fc_tasks.load_tasks(proj)}, set()
    for i in issues.values():
        state, blocks = i.get("status") or "", fc_tasks.task_blocks(i.get("description"))
        if not blocks or state.lower() in fc_tasks.CANCELED:
            continue
        tid = fc_tasks.block_meta(blocks[0]).get("id")
        code = tid in metas and fc_tasks.code_tasks([metas[tid]])
        if state == "Done" or (fc_tasks.result_status(proj, tid) in BUILT if code else tid in metas and state == "In Review"):
            out.add(tid)
    return out


def hand_gap(repo, proj, sid, cid, files, top):
    """Why the hand test does not prove criterion `cid`, "" when it does. With no `files` (its tasks name none) a change anywhere counts."""
    rows = [r for r in fc_evidence.rows(proj, sid) if r["phase"] == "hand" and cid in r["criterion_id"]]
    if not rows:
        return "no hand test verdict: compose handtest"
    if rows[-1]["result"] != "pass":
        return "hand test verdict was unmet"
    same = fc_core.sh(["git", "--literal-pathspecs", "diff", "--quiet", rows[-1]["commit_sha"], top, "--", *files], repo, check=False).returncode == 0
    return "" if same else "the code under it changed since its hand test verdict"


def judge(repo, proj, top):
    """({story: its unproven criteria, each with its `text` and whether a hand test has to see it (`unseen`)
    and whether it waits only for tasks of another repo (`elsewhere`) or, of this repo, only for the checks to run at `top` (`not_run`)} of every story judged,
    what the rule does not judge: how many stories are `unlabelled`, how many labelled ones are `uncovered`, their tasks naming no criteria, and each criterion
    `dismissed`, as [story, AC, the reason], of any story of the project, a Done or an unjudged one too) at the commit `top`."""
    link = proj / "linear.json"
    feature = json.loads(link.read_text()).get("feature") if link.exists() else None
    issues, metas = fc_tasks.linear_cache(proj).get("issues") or {}, {m["id"]: m for m in fc_tasks.load_tasks(proj)}
    built, aside = passed_tasks(proj, issues), {t["id"] for t in fc_tasks.elsewhere(proj)}
    accepted, dismissed = fc_ac.acceptance(proj), fc_ac.dismissed(proj)
    off = "" if fc_core.project_config(proj).get("jev_acceptance", True) else JUDGE_OFF
    checks, out, blind = checks_gap(repo, proj, feature, top), {}, {"unlabelled": 0, "uncovered": 0, "dismissed": []}
    for sid, story, kids in fc_ac.stories(issues):
        labels = fc_routerec.story_proofs(story["description"])
        acs, tasks = fc_ac.trace(story["description"], kids)
        verdicts = {r["ac"]: r for r in ((accepted.get("stories") or {}).get(sid) or {}).get("rows") or []}
        waived = set()  # counts as proven, and stays in sight: of every story, also one the rule does not judge
        for n, text in acs:
            verdict = verdicts.get(n, {})
            by_row = verdict.get("criterion") == text and (verdict.get("dismissed") or dismissed.get(verdict.get("id")))
            if reason := by_row or dismissed.get(fc_ledger.story_criterion_id(sid, n, text)):
                waived.add(n)
                blind["dismissed"].append([sid, f"AC{n}", str(reason)])
        if story.get("status") == "Done":
            continue
        if labels is None or not fc_ac.checked(tasks):  # no `covers:` at all: nothing says which criteria are built
            blind["unlabelled" if labels is None else "uncovered"] += 1
            continue
        for n, text in acs:
            cover = sorted(t for t, v in tasks.items() if n in (v or ()))
            if not built & set(cover):
                continue
            found, gap = out.setdefault(sid, []), ""
            cid, verdict, label = fc_ledger.story_criterion_id(sid, n, text), verdicts.get(n, {}), labels.get(n, "?")
            if n in waived:
                continue
            unbuilt = [t for t in cover if t not in built]
            why = [f"task {t} has not passed its check" for t in unbuilt if t not in aside]
            if label == "hand":
                files = sorted({f for t in cover if t in metas for f in metas[t]["files"] + metas[t].get("delete", [])})
                why += [gap := hand_gap(repo, proj, sid, cid, files, top), checks if checks == NO_CHECKS else ""]
            elif label == "auto":
                why += [checks, off]
                if verdict.get("criterion") == text and verdict.get("confirmed") and not verdict.get("proven_by"):  # by its words too: an edited criterion does not inherit the verdict on the old one
                    why.append(f"not met at the verified tip {str(accepted.get('commit') or '')[:7]} ({str(verdict.get('evidence') or '')[:80].strip()}): "
                               "compose verify at STANDARD depth or deeper judges it again, or dismiss it")
            else:
                why.append("not labelled: compose route")
            here = [w for w in why if w]
            why += [f"task {t} has not passed its check" for t in unbuilt if t in aside]
            if why := "; ".join(filter(None, why)):
                found.append({"story": sid, "ac": f"AC{n}", "id": cid, "label": label, "why": why, "text": text, "unseen": bool(gap), "elsewhere": not here, "not_run": here == [NOT_RUN]})
    return out, blind


def listed(stories, *keys):
    """The criteria `judge` found, in one list, with these keys only."""
    return [{k: r[k] for k in keys} for rows in stories.values() for r in rows]


def unproven(repo, proj, top=None):
    """[{"story", "ac", "id", "label", "why", "text"}] of every criterion judged that has no proof at the stack top `top` (see commit_of)."""
    return listed(judge(repo, proj, commit_of(repo, proj, top))[0], "story", "ac", "id", "label", "why", "text")


def hand_todo(repo, proj, top=None):
    """[{"story", "ac", "text"}]: the `hand` criteria with no met verdict on the code as it stands, which the next hand test has to see."""
    stories = judge(repo, proj, commit_of(repo, proj, top))[0]
    return listed({sid: [r for r in rows if r["unseen"]] for sid, rows in stories.items()}, "story", "ac", "text")


def lines(rows):
    """One line per unproven criterion, as the submit gate and verify print them."""
    return [f"  {r['story']} {r['ac']} ({r['label']}) {r['why']}" for r in rows]


def dismiss_line(rows, name):
    """The way out for a criterion nobody can prove, with the first of `rows` as its example; [] with none."""
    return [f"  a criterion nobody can prove (no browser for the hand test, say) is dismissed with a reason: compose review --project {name} --dismiss {r['story']}:{r['ac']} --reason \"<why it counts as met>\"" for r in rows[:1]]


def blind_lines(unlabelled, uncovered):
    """One line for the stories with no labels and one for the labelled stories whose tasks have no `covers:`: the rule judges neither, and neither holds a push."""
    return ([f"{unlabelled} stories unlabelled: compose route labels them"] if unlabelled else []) + (
        [f"{uncovered} stories have tasks without covers: their criteria cannot be judged; add covers: to the task blocks"] if uncovered else [])


def dismissed_lines(proj):
    """`N criteria dismissed:` and a line each with its reason, as the last judging (results/proof.json) found them; [] with none, and for a file written before the key."""
    rows = fc_ac.read(proj / "results" / fc_ac.PROOF).get("dismissed") or []
    return [f"{len(rows)} criteri{'on' if len(rows) == 1 else 'a'} dismissed:", *(f"  {sid} {ac} {why}" for sid, ac, why in rows)] if rows else []


def left_out(proj):
    """What a submit says of the criteria the last judging (results/proof.json) left out of its gate: the stories whose tasks have no `covers:`, then the criteria dismissed."""
    return blind_lines(0, fc_ac.read(proj / "results" / fc_ac.PROOF).get("uncovered")) + dismissed_lines(proj)


def verify_lines(repo, proj, top):
    """What every verify says of the proof at the commit it stood on, judged now and kept: each unproven criterion, then what leaves the rule blind."""
    rows, cfg = refresh(repo, proj, top), fc_core.project_config(proj)
    kept = fc_ac.read(proj / "results" / fc_ac.PROOF)
    return ([f"proof  {len(rows)} unproven" if rows else "proof  ok", *lines(rows), *dismiss_line(rows, proj.name)]
            + blind_lines(kept.get("unlabelled"), kept.get("uncovered")) + dismissed_lines(proj)
            + (["verify WARN  the acceptance judge is off in verify.json"] if not cfg.get("jev_acceptance", True) else [])
            + (["verify WARN  verify.json has no checks"] if not cfg.get("checks") else []))


def refresh(repo, proj, top=None):
    """`unproven`, also kept in results/proof.json for the readers that rank below this module or run no git: `stories` has an entry for each
    story judged, empty when all of it is proven, and `holds_push` counts the criteria a submit waits for. A row whose `elsewhere` is true waits only
    for tasks of another repo: those are Done once merged, so two repos' stacks would wait for each other if it held the push. `unlabelled` and
    `uncovered` count the stories the rule cannot judge and `dismissed` lists the criteria dismissed (`judge`); a file written before a key existed lacks it."""
    sha = commit_of(repo, proj, top)
    stories, blind = judge(repo, proj, sha)
    (proj / "results").mkdir(parents=True, exist_ok=True)
    fc_core.atomic_write(proj / "results" / fc_ac.PROOF, json.dumps(
        {"commit": sha, "stories": {sid: [[r["ac"], r["why"]] for r in rows] for sid, rows in stories.items()}, "holds_push": sum(not r["elsewhere"] for rows in stories.values() for r in rows), **blind}, indent=2))
    return listed(stories, "story", "ac", "label", "why", "elsewhere", "not_run")
