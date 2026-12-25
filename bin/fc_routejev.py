"""Jev's route for one task: a depth and a `test` or `check` label per criterion on closed choices, the workflow that follows from the
labels, one retry with more context, the fallback of each answer that stays unsure, and the policy floor Jev never lowers. Also a story's
`hand` or `auto` label per criterion."""

import fc_models

# What a change needs: the labels of a task's criterion, and of an AI review comment (fc_review.confirm_claim).
PROOFS = {"TEST": "Important logic that can break without anyone seeing it at once: a branch, a loop, a parser, a data transformation, "
                  "money, security, a contract between modules. It needs one unit or integration test.",
          "CHECK": "Everything else: layout, wording, wiring, configuration, a delete or a rename. The repo's existing checks and a "
                   "look at the running product prove it; no new test."}


def rule_workflow(state):
    """What a protected test decides without a pin: fix-then-regression-test for a Bug-labelled task, else test-first; None otherwise."""
    if state.get("pin") or not state.get("test"):
        return None
    return "fix-then-regression-test" if (state.get("bug") or {}).get("label") else "test-first"


def route_questions(state, plain):
    """The choice questions for one task: depth, `proof<n>` per criterion (unless its protected test, a check-only pin or a recorded
    route decides the labels), and one per policy without globs."""
    depths = {"FAST": "Low regression risk and low implementation uncertainty: only docs or prose change, or a one-line or "
                      "one-argument edit, or a new file nothing else uses yet; the task text says exactly what to write.",
              "STANDARD": "Some regression risk or some uncertainty: new behavior in an existing code module, up to about three "
                          "code files; the task's own tests would catch a mistake.",
              "DEEP": "High regression risk or high implementation uncertainty: many modules or users rely on what changes (a "
                      "shared interface, a command line, a data format, process or file handling), or it spans more than three "
                      "code files, or it is unclear how to do it."}
    applies = {"APPLIES": "The task's own change can delete or overwrite something the user made.",
               "DOES_NOT_APPLY": "The task cannot delete or overwrite what the user made. Files that a tool or the task itself "
                                 "creates and removes (clones, checkouts, scratch, caches, locks, logs, results) are not the "
                                 "user's work, even when the task deletes them."}
    questions = {}
    recorded = state.get("recorded")
    if state.get("pin") != "check-only" or recorded:
        questions["depth"] = {"type": "choice", "criteria": depths, "instructions": {"task": state.get("task", "")}}
        if not state.get("test") and not recorded:
            for n, criterion in enumerate(state.get("criteria", []), 1):
                questions[f"proof{n}"] = {"type": "choice", "criteria": PROOFS, "instructions": {"task": state.get("task", ""), "criterion": criterion}}
    for i, policy in enumerate(plain):
        if policy.get("globs"):
            continue
        questions[f"policy{i}"] = {"type": "choice", "criteria": applies,
                                   "instructions": {"policy": policy["name"], "statement": policy["statement"], "task": state.get("task", ""),
                                                    "files": [f["path"] for f in state.get("files", [])], "criteria": state.get("criteria", [])}}
    return questions


def decide(env, cfg, state, matched, plain, more):
    """Ask Jev, retry once with {**state, "dependencies": more()} while an answer is unsure, let each answer that stays
    unsure fall back on its own (a label to check, depth to STANDARD), apply the floor. Returns {"workflow", "proofs", "depth",
    "decided_by", "confidence", "answers", "retry", "fallback", "fell_back", "floor", "checks"}."""
    questions = route_questions(state, plain)
    threshold = cfg.get("route_threshold", 0.6)
    rule = rule_workflow(state)
    pin = state.get("pin")
    recorded = state.get("recorded")
    asked = [k for k in questions if not k.startswith("policy")]

    def weak(a):
        return not a or (a.get("confidence") or 0) < threshold

    def low(answers):
        return any(weak(answers.get(k)) for k in questions)

    reply, retry, why = None, None, None
    try:
        reply = fc_models.jev_ask(env, cfg, state, questions, "Jev route") if questions else {"answers": {}}
        if questions and low(reply.get("answers", {})):
            retry = more()
            reply = fc_models.jev_ask(env, cfg, {**state, "dependencies": retry}, questions, "Jev route retry")
    except fc_models.PaymentRequired:
        raise
    except Exception as e:  # noqa: BLE001
        why = f"Jev unavailable: {e}"
    answers = (reply or {}).get("answers", {})
    confs = [a["confidence"] for a in answers.values() if a.get("confidence") is not None]
    fell = asked if why else [k for k in asked if weak(answers.get(k))]
    depth = "FAST" if "depth" not in asked else "STANDARD" if "depth" in fell else answers["depth"]["choice"]  # only a check-only pin leaves it unasked
    floor = [p["name"] for p in matched]
    checks = [c for p in matched for c in p["checks"]]
    if reply is None:
        checks += [c for p in plain for c in p["checks"]]
    else:
        for i, p in enumerate(plain):
            a = answers.get(f"policy{i}")
            if not (a and a.get("choice") == "DOES_NOT_APPLY" and (a.get("confidence") or 0) >= threshold):
                floor.append(p["name"])
                checks += p["checks"]
    checks = list(dict.fromkeys(checks))
    if floor:
        depth = "DEEP"
    if depth == "FAST":
        fell = []  # every label is check, so an unsure one decided nothing
    names = [f"proof{n}" for n in range(1, len(state.get("criteria", [])) + 1)]
    if state.get("test"):
        proofs = ["test"] * len(names)
    elif depth == "FAST":
        proofs = ["check"] * len(names)
    else:
        proofs = ["test" if k in asked and k not in fell and answers[k]["choice"] == "TEST" else "check" for k in names]
    bug = (state.get("bug") or {}).get("label")
    workflow = pin or rule or ("check-only" if "test" not in proofs else "fix-then-regression-test" if bug else "implement-then-test")
    if why:
        decided_by = "fallback"
    elif not questions:
        decided_by = None
    else:
        decided_by = "jev" if retry is None else "jev after retry"
        if fell:
            decided_by = "fallback" if len(fell) == len(asked) else decided_by + " + fallback"
    if floor and not recorded and (workflow == "check-only" or not (pin or rule)):  # the policy asks for a test, whatever the labels say
        if workflow != "fix-then-regression-test":
            workflow, decided_by, pin, rule = "test-first", "floor", None, None
        proofs = ["test"] * len(names)  # as with a protected test
        fell = [k for k in fell if k == "depth"]  # an unsure label decided nothing
    label = "pin" if pin else "rule" if rule else None
    by = label if decided_by is None else f"{label} + {decided_by}" if label else decided_by
    return {"workflow": workflow, "proofs": proofs, "depth": depth, "decided_by": by,
            "confidence": min(confs) if confs else None, "answers": answers, "retry": retry,
            "fallback": why or (f"confidence below {threshold}" if fell else None), "fell_back": fell,
            "floor": floor, "checks": checks}


def story_labels(env, cfg, criteria, browser):
    """(labels, fallback): `hand` (a person checks it in the running product) or `auto` for each of a story's criteria, and whether Jev was
    unreachable. `hand` where Jev is unsure, silent or unreachable; all `auto`, without a call, in a project with no browser product."""
    if not browser:
        return ["auto"] * len(criteria), False
    choices = {"HAND": "A person would check this in the running product: what is on screen, a flow, a state the user sees.",
               "AUTO": "Nothing a user sees in the product: an API, a job, a command line, stored data. Its tasks prove it."}
    questions = {f"s{n}": {"type": "choice", "criteria": choices, "instructions": {"criterion": c}} for n, c in enumerate(criteria, 1)}
    try:
        answers = fc_models.jev_ask(env, cfg, {"criteria": criteria}, questions, "Jev story labels").get("answers", {})
    except fc_models.PaymentRequired:
        raise
    except Exception:  # noqa: BLE001
        return ["hand"] * len(criteria), True
    sure = lambda a: a.get("choice") == "AUTO" and (a.get("confidence") or 0) >= cfg.get("route_threshold", 0.6)
    return ["auto" if sure(answers.get(k) or {}) else "hand" for k in questions], False
