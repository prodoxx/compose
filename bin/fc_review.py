"""The reviewer: fast-model reviews of a diff, one per perspective, each high or medium finding confirmed by an independent call."""

import hashlib, json, os, re, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import fc_ac
import fc_config
import fc_core
import fc_fanout
import fc_models
import fc_routejev


SIMPLICITY_BAR = ("A finding must be a defect against the plan's requirements. Hardening the requirements do not ask for (portability, "
                  "extra error handling, defensive guards, retries) is no defect: no hardening.")

PERSPECTIVES = {
    "correctness": "Find bugs: wrong logic, unhandled inputs, off-by-one, broken edge cases, error paths that lose data. Ignore style.",
    "security": "Find security and data-loss risks: injection, secrets in code, unsafe eval, missing validation at trust boundaries, "
                "destructive operations without guards, credentials leaving the client.",
    "spec": "Check the diff against the plan and acceptance criteria: unmet criteria, scope creep, gamed or weakened tests, "
            "hardcoded site-specific or example-specific logic where general behavior was required. When a decision says to follow or port a prototype, "
            "compare the behavior the diff builds with the prototype's as the plan describes it: an older path kept where the prototype's replaces it is a finding.",
    "approach": "Check the diff's approach against the plan's Intent, Decisions so far and any prior art or prototype it names (#568, #576). Report a change "
                "whose approach departs from them: a hardcoded rule or label match where the design says a model or a generic mechanism decides, an older "
                "path kept where a decision says to follow the prototype, a different mechanism than the one decided. Quote the Intent or Decisions line in the note. "
                "A bug fixed inside the agreed approach is no departure.",
    "docs": "Check whether the diff changes behavior, commands, config, or interfaces that the provided docs describe, "
            "and whether those docs were updated to match. Only flag real mismatches.",
}

DESIGNED = re.compile(r"(?mi)^#+[ \t]*(?:Intent|Decisions so far)\b")

def departures(issues):
    """The confirmed findings of the approach perspective: a change that departs from the Intent, Decisions or prior art. They are the product owner's to rule on, never a fixer's."""
    return [i for i in issues if i.get("perspective") == "approach" and i.get("confirmed")]

def departure_line(i):
    """The `needs-user` line a confirmed departure goes up as, with the way out when it is false."""
    return (f"needs-user  {finding_id(i)} {i['file']}: the approach departs from the design: {' '.join(str(i.get('note', '')).split())[:200]}. Not a fix round's to change and not ruled: "
            "the team lead reports it `needs-user` with a recommendation (follow the design, or record the change with `compose decide`), or dismisses it when it is false")

def finding_id(i):
    """A short id for a review finding, from its file and its words (whitespace and case aside): what a dismissal names."""
    words = " ".join(str(i.get("note", "")).lower().split())
    return hashlib.sha256(f"{str(i.get('file', '')).removeprefix('./')}\n{words}".encode()).hexdigest()[:8]

def acceptance_finding(row):
    """The dismissable finding of an acceptance row that is not MET (a NOT_MET, an UNCLEAR): its file names the task and its note is the
    criterion, so its id (finding_id) follows the task and the words of the criterion and a reworded criterion is a new row."""
    return {"file": f"acceptance of task {row['task']}", "line": None, "severity": "high", "note": row["criterion"], "task": row["task"]}

def acceptance_id(row):
    """The id of an acceptance row, what `review --dismiss` takes."""
    return finding_id(acceptance_finding(row))

def design_finding(row):
    """The dismissable finding of a design mismatch (fc_designjudge): its file names the task and its note the node's element and the
    property, so its id holds while the node keeps that element, whatever words a model gives the mismatch."""
    return {"file": f"design of task {row['task']}", "line": None, "severity": "high", "note": f"{row['element']} {row['property']}", "task": row["task"], "phase": "design"}

def design_id(row):
    """The id of a design mismatch, what `review --dismiss` takes."""
    return finding_id(design_finding(row))

def node_finding(tid, node, name):
    """The dismissable finding that stands for a whole frame of a task's Figma node and everything under it (#592): not this task's to build."""
    return {"file": f"design of task {tid}", "line": None, "severity": "high", "note": f"everything under {name}", "task": tid, "phase": "design", "node": node}

def dismissed_nodes(proj, tid):
    """The ids of the frames the team lead said are not task `tid`'s to build (`review --dismiss-node`)."""
    return {d["node"] for d in read_dismissed(proj) if d.get("node") and d.get("file") == f"design of task {tid}"}

def e2e_case_text(case):
    """What makes an e2e case this case, in words: its driver, assert, goal and url (not its env, setup or secrets), whitespace aside."""
    return "; ".join(f"{k}: {' '.join(str(case[k]).split())}" for k in ("driver", "assert", "goal", "url") if case.get(k)) or "(no driver, assert, goal or url)"

def e2e_finding(name, case_text):
    """The dismissable finding of a failed e2e case: its file names the case and its note is what e2e_case_text says, so its id (finding_id)
    holds while the case does, and a case whose name, driver or assert changed is a new one."""
    return {"file": f"e2e case {name}", "line": None, "severity": "high", "note": case_text, "phase": "e2e"}

def e2e_id(case):
    """The id of an e2e case, what `review --dismiss` takes: of the case as verify.json writes it, before its ports are expanded."""
    return finding_id(e2e_finding(case.get("name"), e2e_case_text(case)))

def dismissed_file(proj):
    """Where the findings the team lead dismissed are kept: the project's dismissed.json, a list of {id, file, note, severity, reason, at}."""
    return Path(proj) / "dismissed.json"

def read_dismissed(proj):
    """The project's dismissals, none when the file is missing or damaged."""
    try:
        found = json.loads(dismissed_file(proj).read_text())
    except (OSError, ValueError):
        return []
    return [d for d in found if isinstance(d, dict) and d.get("id") and d.get("reason")] if isinstance(found, list) else []

def keep_dismissal(proj, finding, reason):
    """Keep the dismissal of `finding` with its reason, under its own `criterion` id when it is a story criterion (a second one for the same id replaces the first); returns the record."""
    record = {"id": finding.get("criterion") or finding_id(finding), "file": finding.get("file"), "line": finding.get("line"), "note": finding.get("note"), "severity": finding.get("severity"),
              "reason": " ".join(reason.split()), "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **({"node": finding["node"]} if finding.get("node") else {})}
    fc_core.atomic_write(dismissed_file(proj), json.dumps([d for d in read_dismissed(proj) if d["id"] != record["id"]] + [record], indent=2))
    return record

def dismissable(r):
    """Whether `review --dismiss` takes the id of acceptance row `r`: it is not MET, no passing test of its task proves it and the team lead has not dismissed it.
    The one rule behind both the id verify prints for a row and the ids the dismiss command knows, so they cannot disagree."""
    return r.get("choice") != "MET" and not r.get("proven_by") and not r.get("dismissed")

def last_confirmed(proj):
    """{id: finding} for every confirmed or held finding, every confirmed design mismatch, every failed e2e case that is no tool error and not dismissed, and every acceptance criterion left neither MET nor proven by a test nor dismissed, of the
    project's last verify and reviews (results/verify.json, smoke.json, review.json, review-*.json), the ones a dismissal may name."""
    found = {}
    results = Path(proj) / "results"
    for f in [results / "verify.json", results / "smoke.json", results / "review.json", *sorted(results.glob("review-*.json"))]:
        try:
            data = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        last = data.get("rounds", [])[-1:] if "rounds" in data else []
        for r in ((last[0].get("acceptance") or {}).get("criteria") or []) if last else []:
            if dismissable(r):
                found[acceptance_id(r)] = acceptance_finding(r)
        for r in ((last[0].get("design") or {}).get("failed") or []) if last else []:
            found[design_id(r)] = design_finding(r)
        for r in (last[0].get("e2e") or []) if last else []:
            if r.get("exit") and not r.get("tool_error") and not r.get("dismissed") and r.get("case") and r.get("name") is not None:
                found[finding_id(e2e_finding(r["name"], r["case"]))] = e2e_finding(r["name"], r["case"])
        reviews = [r.get("review") for r in last] if "rounds" in data else [data.get("review")]
        for rv in reviews:
            for i in (rv or {}).get("confirmed", []) + (rv or {}).get("held", []):
                found[finding_id(i)] = i
    try:  # a story's own criteria, judged at the last verify's tip
        stories = json.loads((results / fc_ac.STORE).read_text()).get("stories") or {}
    except (OSError, ValueError):
        stories = {}
    for entry in stories.values():
        for r in entry.get("rows") or []:
            if not r.get("skipped") and dismissable(r):
                found[acceptance_id(r)] = acceptance_finding(r)
    return found

def well_formed(i):
    """A finding in the shape the reviewer is asked for. The reply is always valid JSON, so a model that spends it on its
    reasoning returns objects of loose thoughts or the schema echoed back; those are not findings."""
    return (isinstance(i, dict) and isinstance(i.get("file"), str) and i["file"].strip() != "" and i.get("severity") in ("high", "medium", "low")
            and isinstance(i.get("note"), str) and i["note"].strip() != "" and (i.get("line") is None or type(i["line"]) is int))

PACK_CHARS = 150000  # of a diff one reviewer reads
FILE_START = re.compile(r"(?m)^(?=diff --git |==== .+ ====$)")  # where a file starts in a git diff, or in verify's pack of whole files

def diff_packs(diff, cap=None):
    """The diff as packs of whole files, each within `cap` (else PACK_CHARS), in the diff's order: [(text, [file, ...])]. A file is
    never split; one over `cap` is a pack of its own, and the reviewer reads its start. A diff within `cap` is one pack."""
    cap = cap or PACK_CHARS
    if len(diff) <= cap:
        return [(diff, [])]
    packs = []
    for part in [x for x in FILE_START.split(diff) if x]:
        m = re.match(r"diff --git a/.+? b/(.+)\n|==== (.+) ====\n", part)
        name = [m.group(1) or m.group(2)] if m else []
        if packs and len(packs[-1][0]) + len(part) <= cap:
            packs[-1] = (packs[-1][0] + part, packs[-1][1] + name)
        else:
            packs.append((part, name))
    return packs

def review_packs(cfg, diff, plan, docs_text, tests_pass, dismissed=(), plan_of=None):
    """llm_review of the whole diff. One over a reviewer's cut (PACK_CHARS) used to be reviewed up to the cut and no further, so a
    long stack's later files had no review; it now goes out in packs of whole files (diff_packs), a verify's width of them side by
    side, and the reviews are one result: every pack's issues, a pass only when every pack passes. `plan_of(files)` gives a pack
    the plan with the tasks that own its files first."""
    packs = diff_packs(diff)
    if len(packs) == 1:
        return llm_review(cfg, diff, plan, docs_text, tests_pass, dismissed)
    fc_core.say(f"review {len(packs)} packs of whole files, side by side: the diff is {len(diff)} characters and one reviewer reads {PACK_CHARS}")
    got = fc_fanout.each(lambda p: llm_review(cfg, p[0], plan_of(p[1]) if plan_of else plan, docs_text, tests_pass, dismissed), packs)
    skipped = list({d["id"]: d for r in got for d in r.get("dismissed", [])}.values())
    errors = [r["error"] for r in got if r.get("error")]
    return {"pass": all(r["pass"] for r in got), "issues": [i for r in got for i in r["issues"]], "confirmed": [i for r in got for i in r["confirmed"]],
            "malformed": sum(r.get("malformed", 0) for r in got), "packs": len(packs), **({"dismissed": skipped} if skipped else {}), **({"error": "; ".join(errors)[:600]} if errors else {})}

def flat(s):
    return " ".join(str(s).split())

def confirm_claim(env, cfg, plan, diff, docs_text, tests_pass, claim, told="", label=False):
    """One independent call judges one claim: it must name the line that breaks a requirement and how it must read, or the claim is
    dropped. Returns the claim with `confirmed`, `evidence`, `fix`, `proof` (the passing test that disproves it) when there is one, and `unjudged` or `judge_error` when it went unjudged. `told` is
    what the call is told was dismissed. With `label` the call also says what the fix needs (fc_routejev.PROOFS): `test` is True for TEST, and
    False for CHECK or any other answer. Raises fc_models.PaymentRequired."""
    docs = docs_text[:20000] if claim.get("perspective") == "docs" else ""
    try:
        # The verdict comes last, so the model compares the line with the requirement before it decides.
        v = fc_models.fast_object(
            env, "You are verifying one code-review claim against the actual code, the plan, and the design context. Fill the fields "
            'in order. "requirement": the words of the plan, design context, or docs the claim says are broken, copied verbatim; for a '
            'crash, data loss, or security hole, one sentence naming it. "wrong_line": the line of the code or docs that breaks it, '
            'copied verbatim, nothing else. "fixed_line": that line as it must read to meet the requirement ("" if it must go). '
            '"confirmed": true only if wrong_line really breaks the requirement. If the code already does what the requirement says, '
            "the claim's own text says the code is correct, or the claim contradicts the plan or the design context, confirmed is "
            "false. If the claim is wrong, speculative, contradicted by passing tests, or about style, reject it. "
            '"proof": the name of a test in the code, copied verbatim, whose assertions already prove the code does what the claim says it '
            'does not ("" if no test does). ' + (f'"needs": what the fix needs, "TEST" or "CHECK". TEST: {fc_routejev.PROOFS["TEST"]} CHECK: {fc_routejev.PROOFS["CHECK"]} ' if label else "") + SIMPLICITY_BAR,
            told + (f"DESIGN CONTEXT (authoritative):\n{cfg.get('review_context')}\n\n" if cfg.get("review_context") else "") +
            f"PLAN AND CRITERIA:\n{plan[:15000]}\n\nCLAIM: [{claim['severity']}] {claim['file']}{':' + str(claim['line']) if claim.get('line') else ''}: {claim['note']}\n\n"
            f"CODE (may be cut off at the end; truncation is not evidence):\n{diff[:150000]}\n\n" + (f"DOCS:\n{docs}\n\n" if docs else "")
            + ("The tests currently pass." if tests_pass else ""),
            '{"requirement": str, "wrong_line": str, "fixed_line": str, "proof": str, ' + ('"needs": "TEST|CHECK", ' if label else "") + '"confirmed": bool}', "confirmed")
        wrong, claim["fix"] = str(v.get("wrong_line") or ""), str(v.get("fixed_line") or "")
        claim["confirmed"], claim["evidence"] = bool(v["confirmed"]), wrong[:300]
        if claim["confirmed"] and (not flat(wrong) or flat(wrong) not in flat(diff + "\n" + docs)):
            claim["confirmed"], claim["evidence"] = False, "evidence is not a quote from the code: " + wrong[:300]
        elif claim["confirmed"] and flat(claim["fix"]) == flat(wrong):
            claim["confirmed"], claim["evidence"] = False, "the line as it must read is the line as it is: " + wrong[:300]
        if label:
            claim["test"] = v.get("needs") == "TEST"
        proof = flat(v.get("proof") or "")
        if claim["confirmed"] and tests_pass and proof and proof in flat(diff + "\n" + docs):  # a claim a passing test disproves is no finding, however it reads
            claim["confirmed"], claim["evidence"], claim["proof"] = False, "a passing test already proves it: " + proof[:300], proof[:300]
    except fc_models.PaymentRequired:
        raise
    except fc_models.BadReply as e:  # the claim went unjudged: the model's reply is not the code's defect, and it must not fail verify
        claim["confirmed"], claim["unjudged"] = False, True
        claim["evidence"] = f"confirm unparseable, not judged ({e}); the reply was: {e.reply or '(none)'}"
    except Exception as e:  # noqa: BLE001
        claim["confirmed"], claim["evidence"], claim["judge_error"] = False, str(e), True
    return claim

def llm_review(cfg, diff, plan, docs_text, tests_pass, dismissed=()):
    """Parallel fast-model reviews, one per perspective, then a confirmation pass on each high or medium finding.
    Only confirmed findings count. Fails on any confirmed high. `dismissed`: the team lead's dismissals (read_dismissed): a finding
    with a dismissed id is not confirmed again (it comes back under "dismissed" with its reason), and the confirm call is told those
    claims were judged false, so the same claim in other words is rejected too."""
    by_id = {d["id"]: d for d in dismissed}
    env = {**fc_core.load_env(cfg.get("env_file", fc_config.ENV_FILE)), **os.environ}
    if fc_config.REVIEW_MODEL:
        env["TEXT_MODEL"] = fc_config.REVIEW_MODEL
    wanted = cfg.get("perspectives", ["correctness", "security", "spec"] + (["docs"] if docs_text else []))
    if "approach" not in wanted and cfg.get("approach", True) and DESIGNED.search(plan):  # a plan with an Intent or Decisions has an approach to depart from
        wanted = [*wanted, "approach"]
    schema = ('Return JSON {"issues": [{"file": str, "line": int|null, "severity": "high|medium|low", "note": str}]}. '
              "Be concrete and terse. An empty list means clean. Never invent files not in the input. "
              "Severity: high only for a bug that breaks a stated requirement, loses data, or is a security hole. Performance or style "
              "concerns at the scale this project runs at are low, never high. " + SIMPLICITY_BAR + " Report it as low if you must mention it. "
              + ("The tests currently PASS; do not report anything the tests already prove works." if tests_pass else ""))
    user = (f"PLAN AND CRITERIA:\n{plan[:15000]}\n\nDIFF OR FILES (may be cut off at the end; a file that ends mid-line "
            f"is truncated by this pack, which is never a finding):\n{diff[:150000]}")
    def one(name):
        """(well-formed findings, how many other entries the reply held, why the call failed or None)."""
        try:
            out = fc_models.fast_json_whole(env, f"You are a strict code reviewer. Perspective: {PERSPECTIVES[name]} {schema}",
                            user + (f"\n\nDOCS:\n{docs_text[:20000]}" if name == "docs" else ""))
            # Small models sometimes return the issues array bare, or something else entirely; never let that crash the stage.
            issues = out.get("issues", []) if isinstance(out, dict) else (out if isinstance(out, list) else [])
            issues = issues if isinstance(issues, list) else []
            kept = [i for i in issues if well_formed(i)]
            malformed, failed = len(issues) - len(kept), None
        except fc_models.PaymentRequired:
            raise
        except Exception as e:  # noqa: BLE001
            # A reviewer that fails to answer is a coverage gap to report, not a defect in the code under review.
            kept, malformed, failed = [{"file": "-", "severity": "low", "note": f"{name} review did not return usable findings this round ({type(e).__name__}: {str(e)[:80]})", "confirmed": False}], 0, f"{type(e).__name__}: {str(e)[:200]}"
        for i in kept:
            i["perspective"] = name
        return kept, malformed, failed
    with ThreadPoolExecutor(max_workers=len(wanted)) as ex:
        batches = list(ex.map(one, wanted))
    raw, malformed = [i for kept, _, _ in batches for i in kept], sum(n for _, n, _ in batches)
    failed = [why for _, _, why in batches if why]
    if wanted and len(failed) == len(wanted):  # nothing was reviewed (every call rate-limited, say): never a pass
        return {"pass": False, "issues": raw, "confirmed": [], "malformed": malformed,
                "error": f"no review perspective returned a result ({len(failed)} of {len(wanted)} failed): {failed[0]}"}
    # Confirmation pass: an independent call must name the line that breaks a requirement and how it must read, or the claim is dropped.
    def told_of(i):
        """What the confirm call is told was dismissed: the claims on the same file first (a reworded claim is most likely there), then the latest others, 20 in all."""
        mine = [d for d in dismissed if str(d.get("file")).removeprefix("./") == str(i.get("file")).removeprefix("./")][-20:]
        shown = ([d for d in dismissed if d not in mine][-(20 - len(mine)):] if len(mine) < 20 else []) + mine
        return ("DISMISSED BY THE TEAM LEAD (each claim was judged false, for the reason given; the CLAIM below is not a finding when it says the same, in any words):\n"
                + "\n".join(f"- {d.get('file')}: {' '.join(str(d.get('note', '')).split())[:300]} (reason: {d['reason'][:300]})" for d in shown) + "\n\n") if shown else ""
    def confirm(i):
        if i.get("confirmed") or i.get("severity") not in ("high", "medium"):
            i.setdefault("confirmed", False)
            return i
        if (d := by_id.get(finding_id(i))) is not None:  # the team lead judged this claim false: no call, no finding
            i["confirmed"], i["dismissed"], i["evidence"] = False, d["reason"], "dismissed by the team lead: " + d["reason"]
            return i
        return confirm_claim(env, cfg, plan, diff, docs_text, tests_pass, i, told_of(i))
    with ThreadPoolExecutor(max_workers=3) as ex:
        issues = list(ex.map(confirm, raw))
    confirmed = [i for i in issues if i["confirmed"]]
    errors = [i for i in issues if i.get("judge_error")]
    skipped = [{"id": finding_id(i), "file": i["file"], "note": i["note"], "reason": i["dismissed"]} for i in issues if i.get("dismissed")]
    return {"pass": not errors and not any(i["severity"] == "high" for i in confirmed), "issues": issues, "confirmed": confirmed, "malformed": malformed,
            **({"dismissed": skipped} if skipped else {}), **({"error": f"{len(errors)} confirm call(s) failed: {errors[0]['evidence']}"} if errors else {})}
