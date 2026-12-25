"""The review watcher: `compose reviews` polls a project's open PRs for threads the AI reviewers (fc_aireview.KNOWN) opened, judges each,
answers the invalid ones, hands the valid ones to the task that wrote the line, and answers and resolves them once the fix is on GitHub.
A human's thread is never touched."""
import fcntl, hashlib, json, os, time
from pathlib import Path
import fc_core, fc_config, fc_models, fc_tasks, fc_worktree, fc_layerapply, fc_drift, fc_aireview, fc_reviewfix, fc_ghevidence, fc_review, fc_attempt, fc_verify, fc_ship

FIX_CAP = 3
UNJUDGED_CAP = 3  # polls that could not judge a thread before it goes to the team lead
POLL = 60  # seconds
STALL = 1800  # seconds a fix may go without a result, or a passed one without reaching its PR, once no run is live
# shortcut: no paging past 100 threads per PR or 30 comments per thread; page with `after:` cursors if a PR ever holds more
PR = ("p{n}: pullRequest(number: {n}) {{ state headRefOid reviewThreads(first: 100) {{ nodes {{ id isResolved isOutdated path line "
      "comments(first: 30) {{ nodes {{ author {{ login __typename }} body databaseId url }} }} }} }} }}")

def gh_graphql(repo, query, **fields):
    """One `gh api graphql` call; its data, else RuntimeError."""
    p = fc_core.sh(["gh", "api", "graphql", "-f", f"query={query}", *[x for k, v in fields.items() for x in ("-f", f"{k}={v}")]], repo, check=False)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout).strip()[-300:])
    return json.loads(p.stdout)["data"]

def threads(repo, numbers):
    """{PR number: its review threads} for the PRs in `numbers` that are still open, in one GraphQL call; a merged or closed PR is left out.
    Each thread is read from its first comment (`kind` its author's GraphQL __typename), with `last` and `last_id` the body and databaseId of the newest comment of the same author,
    and `head` the PR's head."""
    if not numbers:
        return {}
    q = "query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) { " + " ".join(PR.format(n=int(n)) for n in numbers) + " } }"
    p = fc_core.sh(["gh", "api", "graphql", "-f", f"query={q}", "-F", "owner={owner}", "-F", "name={repo}"], repo, check=False)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout).strip()[-300:])
    repo_data, out = json.loads(p.stdout)["data"]["repository"], {}
    for n in numbers:
        pr = repo_data.get(f"p{int(n)}") or {}
        if pr.get("state") != "OPEN":
            continue
        out[int(n)] = []
        for t in (pr.get("reviewThreads") or {}).get("nodes") or []:
            cs = (t.get("comments") or {}).get("nodes") or []
            if not cs:
                continue
            who = (cs[0].get("author") or {}).get("login")
            out[int(n)].append({"id": t["id"], "pr": int(n), "path": t.get("path"), "line": t.get("line"), "resolved": bool(t.get("isResolved")),
                                "author": who, "kind": (cs[0].get("author") or {}).get("__typename"), "body": cs[0].get("body") or "", "url": cs[0].get("url"), "head": pr.get("headRefOid"),
                                "last": [c.get("body") or "" for c in cs if (c.get("author") or {}).get("login") == who][-1],
                                "last_id": [c.get("databaseId") or 0 for c in cs if (c.get("author") or {}).get("login") == who][-1]})
    return out

def reply(repo, thread_id, body):
    gh_graphql(repo, "mutation($id: ID!, $body: String!) { addPullRequestReviewThreadReply(input: {pullRequestReviewThreadId: $id, body: $body}) { comment { id } } }", id=thread_id, body=body)

def resolve(repo, thread_id):
    gh_graphql(repo, "mutation($id: ID!) { resolveReviewThread(input: {threadId: $id}) { thread { id } } }", id=thread_id)

def config(proj):
    f = Path(proj) / "verify.json"
    return json.loads(f.read_text()) if f.exists() else {}

def resolves(repo, ref):
    return fc_core.sh(["git", "rev-parse", "--verify", "-q", f"{ref}^{{commit}}"], repo, check=False).returncode == 0

def layers(repo, proj):
    """{PR number: {"number", "branch", "tasks", "below"}} of the submitted layers; `below` is the layer under it, or the review base
    when it has none or its branch is gone (it merged)."""
    base = fc_worktree.review_base(repo, config(proj))
    out, below = {}, base
    for n, b, tasks, _ in fc_ghevidence.placements(proj):
        out[int(n)] = {"number": int(n), "branch": b, "tasks": tasks, "below": below if below == base or resolves(repo, below) else base}
        below = b
    return out

def own_diff(repo, layer):
    """The layer's own diff: what its PR shows."""
    return fc_core.sh(["git", "diff", "--no-ext-diff", "--no-color", f"{layer['below']}..{layer['branch']}"], repo, check=False).stdout

def owner_task(repo, proj, layer, below, path, line):
    """The task of the layer whose commit wrote `line` of `path` on the layer branch: the blamed commit matched by author, author date
    and files (fc_layerapply.commit_key: a layer is a rebuilt copy of its task branches). None when `line` is None, the line came from
    `below`, or no task of the layer has the commit. Tasks are tried bottom first, so a stacked task branch never claims one below it."""
    if line is None:
        return None
    p = fc_core.sh(["git", "blame", "--porcelain", "-L", f"{line},{line}", layer["branch"], "--", path], repo, check=False)
    if p.returncode or not p.stdout:
        return None
    c = p.stdout.split()[0]
    if fc_core.sh(["git", "merge-base", "--is-ancestor", c, below], repo, check=False).returncode == 0:
        return None
    key = fc_layerapply.commit_key(repo, c)
    for tid in layer["tasks"]:
        own = fc_core.sh(["git", "rev-list", f"{below}..{fc_worktree.task_branch(repo, proj, tid)}"], repo, check=False)
        if not own.returncode and any(fc_layerapply.commit_key(repo, x) == key for x in own.stdout.split()):
            return tid
    return None

def state(proj):
    """{thread id: {"pr", "bot", "path", "line", "outcome", "task", "rounds", "since", "why"}} from results/reviews.json, the outcome
    one of invalid, fixing, fixed, escalated, dropped (a person closed it before it was handed), or unjudged (with `tries`, the polls that could not judge it); a `fixing` thread also keeps whether it was handed to its task, the confirm step's fix and whether it needs a test (`test`), when its passed fix was last `held` by a criterion without its proof and whether the team lead was `told`, and the PR head and diff hash at the comment; every
    record keeps `seen`, the newest bot comment it answered, and `replied` once its reply went out."""
    f = Path(proj) / "results" / "reviews.json"
    try:
        return json.loads(f.read_text()) if f.exists() else {}
    except ValueError:
        return {}

def save(proj, s):
    fc_core.atomic_write(Path(proj) / "results" / "reviews.json", json.dumps(s, indent=2))

def judge(repo, proj, t, layer=None):
    """confirm_claim on the comment, read against the PR layer's own diff and the plan; the tests are taken as passing."""
    cfg, layer = config(proj), layer or layers(repo, proj)[t["pr"]]
    diff, plan, docs, _ = fc_verify.review_inputs(repo, proj, cfg, diff=own_diff(repo, layer))
    env = {**fc_core.load_env(cfg.get("env_file", fc_config.ENV_FILE)), **os.environ}  # the keys, loaded as fc_review.llm_review does
    if fc_config.REVIEW_MODEL:
        env["TEXT_MODEL"] = fc_config.REVIEW_MODEL
    return fc_review.confirm_claim(env, cfg, plan, diff, docs, True, {"severity": "medium", "file": t["path"], "line": t["line"], "note": t.get("last") or t["body"]}, label=True)

def escalated(proj):
    """One line per escalated thread, for `status` and the start of a run: they are kept in reviews.json for the team lead, who may not be listening."""
    return [f"review PR #{r['pr']} {r['bot']} escalated {r['path']}:{r['line']}: {' '.join(str(r.get('why') or '').split())[:200]}" for r in state(proj).values() if r.get("outcome") == "escalated"]

def digest(text):
    return hashlib.sha1(text.encode()).hexdigest()

def result(proj, rec):
    """(status, mtime) of the record's task result when it is newer than the record's `since`, else (None, None)."""
    f = Path(proj) / "results" / f"{rec['task']}.json"
    try:
        m = f.stat().st_mtime
        return (json.loads(f.read_text()).get("status"), m) if m > rec["since"] else (None, None)
    except (OSError, ValueError):
        return None, None

def hold(repo, proj, s, rec, alive, opened):
    """Whether the proof holds the push of a passed fix. The team lead is told once per fix which criteria and what to run: the early push
    ends such a submit without a word. A criterion that waits for a task of a live run, or for the verify that follows it, is not told.
    `opened`: the layer branches whose PR is open, as this poll read them."""
    rows, listed = fc_ship.unproven(repo, proj, gated=not fc_ship.fix_round(proj, opened.__contains__))
    if not rows:
        return False
    rec["held"] = time.time()
    fix = [r for r in s.values() if r["outcome"] == "fixing" and r.get("handed") and r["task"] == rec["task"]]
    tell = not any(r.get("told") for r in fix) and not (alive and all(r["not_run"] or "has not passed its check" in r["why"] for r in rows))
    if tell:
        rec["told"] = True
    save(proj, s)  # before the report: a kill after it never tells twice
    if tell:
        go = fc_tasks.project_flag(Path(proj), "early_push") or fc_tasks.force_push(Path(proj))  # with a standing go the push is the team lead's, else the stop is the product owner's (fc_ship.submit_stop_state)
        push = "then `compose stack --submit --update` pushes it"
        fc_ship.report_stop(proj, "reviews", f"the review fix of task {rec['task']} passed and waits for its proof" + (f"; {push}" if go else ""),
                            "\n".join(["it is not pushed while these criteria are unproven", *listed]) + ("" if go else f"\n  {push}"))
    return True

def poll(repo, proj):
    """One pass over the project's open PRs. False when none is open any more. Every record is saved before the GitHub call or report it
    guards, so a watcher killed mid-pass never repeats one: an outcome once set is not acted on again, except an unsent reply or resolve."""
    lay = layers(repo, proj)
    open_ = threads(repo, list(lay))
    if not open_:
        return False
    known, s = set(fc_aireview.reviewers(repo, proj)), state(proj)
    keep = lambda: save(proj, s)
    def say(rec, outcome):
        fc_core.say(f"reviews PR #{rec['pr']} {rec['bot']} {outcome} {rec['path']}:{rec['line']}")
    def escalate(rec, why):
        """Every fix handed together with `rec` ended with it, so its siblings escalate in the same step: the restored result of the task would read as their passed fix."""
        handed = rec.get("outcome") == "fixing" and rec.get("handed")
        if handed:  # first, and safe to repeat: its comments are archived and the task's last passed result put back; no later run reopens it for them
            fc_reviewfix.abandon(proj, rec["task"])
        group = [rec] + [r for r in s.values() if handed and r is not rec and r["outcome"] == "fixing" and r.get("handed") and r["task"] == rec["task"]]
        for r in group:
            r.update(outcome="escalated", why=why)
        keep()
        for r in group:
            fc_ship.report_stop(proj, "reviews", f"PR #{r['pr']} {r['bot']} comment needs you", why)
            say(r, "escalated")
    def answer(tid, rec, body):
        """The reply of a record, once: `replied` is saved right after it."""
        if not rec.get("replied"):
            reply(repo, tid, body)
            rec["replied"] = True
            keep()
    mine = {t["id"]: t for ts in open_.values() for t in ts  # a known login on a Bot account only: a person never gets a bot's name
            if not t["resolved"] and t.get("kind") == "Bot" and fc_aireview.bot(t["author"]) in known and t["pr"] in lay}
    alive = fc_tasks.run_alive(proj)
    for tid, rec in list(s.items()):
        if rec["outcome"] == "invalid" and not rec.get("replied", True) and tid in mine:  # a reply a failed or killed pass did not send
            answer(tid, rec, rec["reply"])
        if rec["outcome"] != "fixing":
            continue
        status, mtime = result(proj, rec)
        if not rec.get("handed"):
            if tid not in mine:  # a person closed it before it was handed: bookkeeping only
                rec["outcome"] = "dropped"
                keep()
                say(rec, "dropped")
            continue
        t, layer = mine.get(tid), lay.get(rec["pr"]) or {}  # t None: it left the watch (resolved by someone, PR closed, bot dropped)
        pushed = fc_drift.recorded(proj).get(layer.get("branch"), {}).get("pushed")
        if t and (rec.get("replied") or (status == "passed" and pushed and pushed == t["head"] and pushed != rec.get("head"))):
            if not rec.get("replied"):  # the fix is what GitHub shows, not the head the comment was on
                rec["rereview"] = digest(own_diff(repo, layer)) != rec.get("diff")
                keep()
            answer(tid, rec, f"Fixed in {(pushed or t['head'] or '')[:12]}.")
            resolve(repo, tid)
            rec.update(outcome="fixed", seen=t["last_id"])
            keep()
            say(rec, "fixed")
        elif not t and status == "passed":  # its fix ended well; the thread is no longer ours to answer
            rec["outcome"] = "fixed"
            keep()
            say(rec, "fixed")
        elif status == "passed" and hold(repo, proj, s, rec, alive, {lay[n]["branch"] for n in open_}):
            continue
        elif status == "passed" and time.time() - max(mtime, rec.get("held", 0)) > STALL:  # live run or not: a passed fix is pushed by then
            off = "" if fc_tasks.project_flag(Path(proj), "early_push") else "; early_push is off: compose stack --submit --update pushes it"
            escalate(rec, f"the review fix of task {rec['task']} passed but did not reach PR #{rec['pr']} within {STALL // 60} minutes{off}")
        elif alive:
            continue
        elif status and status != "passed":  # failed, a contradiction, or unproven with no run left to prove it
            escalate(rec, f"the review fix of task {rec['task']} ended {status}")
        elif not status and time.time() - rec["since"] > STALL:
            escalate(rec, f"the review fix of task {rec['task']} left no result within {STALL // 60} minutes")
    for tid, t in mine.items():
        rec = s.get(tid)
        if rec and rec["outcome"] != "unjudged" and (rec["outcome"] != "fixed" or t["last_id"] <= rec.get("seen", 0)):  # a fixed thread with a newer bot comment is a new round
            continue
        layer, rounds = lay[t["pr"]], (rec or {}).get("rounds", 0)
        v = judge(repo, proj, t, layer)
        new = {"pr": t["pr"], "bot": fc_aireview.bot(t["author"]), "path": t["path"], "line": t["line"], "outcome": "", "task": None,
               "rounds": rounds, "since": time.time(), "why": "", "seen": t["last_id"]}
        if v.get("unjudged") or v.get("judge_error"):
            fc_core.say(f"reviews PR #{t['pr']} {fc_aireview.bot(t['author'])} not judged {t['path']}:{t['line']}: {str(v.get('evidence'))[:200]}")
            tries = (rec["tries"] if rec and rec["outcome"] == "unjudged" else 0) + 1
            s[tid] = {**new, "outcome": "unjudged", "tries": tries}
            if tries >= UNJUDGED_CAP:
                escalate(s[tid], "the review could not judge it")
            keep()
            continue
        rec = s[tid] = new
        if not v.get("confirmed"):
            proof = f" A passing test already covers it: {v['proof']}." if v.get("proof") else ""  # never the judge's own evidence text
            rec.update(outcome="invalid", replied=False, reply="Not changed: compose's review of this PR found no defect at this line." + proof)
            keep()
            say(rec, "invalid")
            answer(tid, rec, rec["reply"])
        elif t["line"] is None:
            escalate(rec, f"{t['path']} has no line on the PR now (the comment is outdated); {t['url']}")
        elif rounds >= FIX_CAP:
            escalate(rec, f"{t['path']}:{t['line']} was fixed {FIX_CAP} times and the comment came back; {t['url']}")
        elif not (owner := owner_task(repo, proj, layer, layer["below"], t["path"], t["line"])):
            escalate(rec, f"no task of the layer wrote {t['path']}:{t['line']}; {t['url']}")
        else:
            rec.update(outcome="fixing", task=owner, rounds=rounds + 1, handed=False, fix=v.get("fix", ""), test=v.get("test", False), body=t.get("last") or t["body"],
                       head=t["head"], diff=digest(own_diff(repo, layer)))
            keep()
            say(rec, "valid")
    handing = []
    for task in dict.fromkeys(r["task"] for r in s.values() if r["outcome"] == "fixing" and not r.get("handed")):
        if any(r["outcome"] == "fixing" and r.get("handed") and r["task"] == task for r in s.values()):
            continue  # one fix per task at a time: these go once it ends
        ready = [r for r in s.values() if r["outcome"] == "fixing" and r["task"] == task]
        for r in ready:
            r.update(handed=True, since=time.time())
        keep()  # before the hand: a kill after this leaves no result, which escalates after STALL, never a second hand
        owned = [f for m in fc_tasks.load_tasks(proj) if m["id"] == task for f in fc_attempt.owed_tests(m, "", ["test"])][:1]  # the task's own test file; none beside a protected test
        case = lambda r: f"Add one test case for this in {owned[0]}.\n\n" if owned and r.get("test") else ""
        fc_reviewfix.add(proj, task, "".join(f"## {r['path']}:{r['line']}\n\n{r['body']}\n\nFix: {r['fix']}\n\n{case(r)}" for r in ready))
        handing.append(task)
    if handing:  # one run for all of them
        fc_reviewfix.hand(repo, proj, handing)
    for n in sorted({r["pr"] for r in s.values() if r.get("rereview")}):  # from the saved state: an earlier pass that failed still sends its own
        for r in s.values():
            if r["pr"] == n:
                r.pop("rereview", None)
        keep()
        fc_aireview.request(repo, [n], proj)
    return True

def cmd_reviews(a):
    proj = fc_core.project_dir(a)
    repo = Path(a.repo)
    (proj / "results").mkdir(exist_ok=True)
    f = open(proj / "results" / "reviews.lock", "a+")  # held open until the process ends: the lock goes with it
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.seek(0)
        fc_core.say(f"reviews already watched by pid {f.read().strip() or '?'}")
        return
    f.seek(0); f.truncate(); f.write(str(os.getpid())); f.flush()
    told = False
    while True:
        try:
            alive = poll(repo, proj)
        except fc_models.PaymentRequired as e:
            if not told:  # once: the next polls try again, and the first that is paid goes on
                fc_ship.report_stop(proj, "reviews", "AI review comments not judged", f"PAYMENT REQUIRED ({e})")
            told, alive = True, True
        except Exception as e:  # noqa: BLE001  a failed poll (gh down, a bad reply) is a line, and the next one tries again
            fc_core.say(f"reviews poll failed: {type(e).__name__}: {str(e)[-300:]}")
            alive = True
        if not alive:
            fc_core.say("reviews  every PR of the project is merged or closed; the watcher ends")
        if not alive or a.once:
            return
        time.sleep(POLL)
