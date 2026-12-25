"""Shipping a verified stack: check every layer before it is submitted, reword its commits, land it on the base."""
import fcntl, json, os, subprocess, sys, time
from pathlib import Path
import fc_core, fc_ac, fc_fanout, fc_layerapply, fc_standing, fc_tasks, fc_stackhold, fc_worktree, fc_sidetrees, fc_message, fc_layers, fc_drift, fc_stack, fc_green, fc_ledger, fc_adopt, fc_layergate, fc_verify, fc_update, fc_crew, fc_herdr, fc_evidence, fc_ghevidence, fc_trust, fc_proof
from types import SimpleNamespace

LAND_POLL = 20      # seconds between looks at a pull request that is not ready yet
LAND_TRIES = 3      # asks of the merge API that get no usable reply, before land stops
LAND_SETTLE = 15    # seconds after a push before its required checks are read: GitHub registers them a moment later
LAND_METHODS = ("squash", "merge", "rebase")

def layer_changed(info, tip):
    """True when a layer's PR (`info`, or None) is open and GitHub holds a head other than the local `tip`."""
    return bool(info) and info["state"] == "OPEN" and info["headRefOid"] != tip

def change_cause(own, moved):
    """Why a layer moved since its PR: the files it owns (`own`, its diff against the layer below) that changed between GitHub's head and the tip (`moved`), else a layer below it or the base moved."""
    hit = sorted(set(own) & set(moved))
    return f"its own files changed: {', '.join(hit)}" if hit else "a layer below it or the base moved"

def changed_stop(i, b, info, tip, cause):
    """The STOP of a submit that finds layer `i` (branch `b`) changed since its PR `info`."""
    return (f"layer {i} ({b}) changed since PR #{info['number']}: GitHub has {info['headRefOid'][:9]}, here {tip[:9]}; {cause}. "
            "Nothing was pushed. `compose stack --submit --update` pushes it with --force-with-lease")

def lease_push(b, head):
    """The git command that pushes layer `b` over the `head` GitHub holds, and nothing else."""
    return ["git", "push", "-q", f"--force-with-lease={b}:{head}", "origin", f"{b}:{b}"]

REFUSED = "submit refused: "  # how the stop of a stack with unproven criteria starts

def unproven(repo, proj, top=None, gated=True):
    """(the criteria whose missing proof holds a push at `top`, by default the stack top, judged now; the lines that list them, with the hand test's
    command when it can prove one, then the dismissal's, then what the gate leaves out: fc_proof.left_out). One that waits only for another repo's tasks holds its story, never the push. On a fix
    round whose layer gate has not run (`gated` False) one that waits only for the checks is left out: that gate runs them."""
    rows = [r for r in fc_proof.refresh(repo, proj, top or fc_layers.stack_top(repo, proj)) if not r["elsewhere"] and (gated or not r["not_run"])]
    hand = [f"  the hand test proves the hand criteria: compose handtest --project {proj.name}"] if any(r["label"] == "hand" for r in rows) else []
    return rows, fc_proof.lines(rows) + hand + fc_proof.dismiss_line(rows, proj.name) + fc_proof.left_out(proj)

def refusal(repo, proj, top, gated):
    """The refusal of a submit whose criteria are not all proven at `top`, "" when they are."""
    rows, listed = unproven(repo, proj, top, gated)
    return "\n".join([f"{REFUSED}{len(rows)} criteri{'on' if len(rows) == 1 else 'a'} unproven. Nothing was pushed.", *listed]) if rows else ""

def fix_round(proj, is_open):
    """Whether a submit of the stack as last built (fc_drift.record_built) only pushes fixes to submitted work: it has the layers of the last submit
    (layers.json, written once one went through), each with the same tasks and its pull request open now: `is_open(branch)`, asked only
    when the layers match, and False for a state that cannot be read. A layer or task that joined or left, or a closed pull request, needs a verify."""
    tasks = lambda keys: {k for k in keys if not k.startswith(("groundwork", "learnings"))}
    built = {b: tasks(r.get("tasks") or []) for b, r in fc_drift.recorded(proj).items()}
    sent = {b: tasks(keys) for b, keys in fc_ac.read(Path(proj) / "layers.json").items()}
    return bool(built) and built == sent and all(map(is_open, built))

def gate_top(repo, proj, layers):
    """The commit a fix round's proof is judged at: the stack top, which a verify stands on, or the top layer's when their trees differ (a held task's work is left out of the push)."""
    top, tip = fc_layers.stack_top(repo, proj), layers[-1]["branch"]
    return top if fc_green.tree_of(repo, top) == fc_green.tree_of(repo, tip) else fc_proof.commit_of(repo, proj, tip)

def layer_gate(a, repo, proj, layers, trunk, wt):
    """The gate of a submit, run once the layers stand and before anything is pushed: every criterion has its proof (`unproven`), fc_layergate.layer_checks, then every layer whose open PR
    holds another head than its tip stops the submit; with --update it is pushed with a lease on that head, bottom up, and the first push refused stops it. "" when the submit may go on.
    On a fix round (`fix_round`) the pass of the layer gate stands for the checks at the top: the first refusal leaves them out, and every criterion is judged again after the pass;
    a layer whose pull request cannot be read after the checks stops it.
    On any other submit only a verify stands them, so no pull request opens before one."""
    cfg, fixing = fc_core.project_config(proj), fix_round(proj, lambda b: (pr_info(b, wt) or {}).get("state") == "OPEN")
    top = gate_top(repo, proj, layers) if fixing else fc_layers.stack_top(repo, proj)
    if why := refusal(repo, proj, top, gated=not fixing):
        return why
    for line in fc_proof.left_out(proj):  # a submit that goes on says it too: these criteria hold nothing, and a dismissed one stays in sight
        fc_core.say(line)
    fc_fanout.widen(cfg, getattr(a, "parallel", None))  # the layers are checked side by side, as wide as a verify works
    try:
        why = fc_layergate.layer_checks(repo, proj, layers, trunk, wt, getattr(a, "fresh", False), {l["branch"] for l in layers} if fixing else frozenset())
    finally:
        fc_sidetrees.release(repo, proj)
    if why:
        return why
    if fixing:
        fc_ledger.checks_stand(proj, top, cfg.get("checks") or [])
        if why := refusal(repo, proj, top, gated=True):
            return why
    below, pushes = fc_stack.layers_on(repo, proj, trunk), []
    bottom = below
    for i, l in enumerate(layers, 1):  # every layer is judged before the first is pushed, so a stop leaves the PRs as they were
        b = l["branch"]
        info = pr_info(b, wt)  # read after the checks, which take minutes: `gh stack submit` would push over a commit someone added meanwhile
        if fixing and not info:  # the read before the checks found it open: no answer now is an error, never "no change"
            return f"layer {i} ({b}): its pull request could not be read after the checks. Nothing was pushed; run the submit again"
        tip = fc_core.sh(["git", "rev-parse", b], repo).stdout.strip()
        prev, below = below, b
        if not layer_changed(info, tip):
            continue
        head = info["headRefOid"]
        own = fc_core.sh(["git", "diff", "--name-only", prev, b], repo).stdout.split()
        cause = change_cause(own, fc_core.sh(["git", "diff", "--name-only", head, tip], repo, check=False).stdout.split())
        if not a.update:
            return changed_stop(i, b, info, tip, cause)
        if not getattr(a, "overwrite", False) and (foreign := fc_drift.foreign_push(repo, proj, b, head, tip, bottom)):  # a head compose did not push is never pushed over (#547)
            return f"layer {i} {foreign}; pushing {tip[:9]} would overwrite them. Nothing was pushed. {fc_drift.FOLLOW}; `--update --overwrite` pushes over it"
        pushes.append((b, head, tip))
    for b, head, tip in pushes:
        q = fc_core.sh(lease_push(b, head), repo, check=False)
        if q.returncode:
            return f"push of {b} refused: {q.stderr.strip()[-200:]}"
        fc_drift.record_pushed(repo, proj, [b])
        fc_core.say(f"submit update {b} {tip[:9]} (was {head[:9]})")
    return ""

def cmd_stack(a):
    """`compose stack`; a submit of a project whose evidence goes to GitHub then writes the evidence tables on its PRs (fc_ghevidence.publish)."""
    proj = fc_core.project_dir(a); repo = Path(a.repo).resolve()
    trunk = a.trunk or fc_core.current_branch(repo)
    fc_update.refuse_while_verifying(proj, repo)
    if getattr(a, "adopt", None):
        if why := fc_adopt.adopt(repo, proj, trunk, a.adopt):
            fc_layers.STACK_STOP = why
            fc_core.say(f"stack  STOP  {why}")
            sys.exit(1)
        return
    gate = lambda repo, proj, layers, trunk, wt: layer_gate(a, repo, proj, layers, trunk, wt)
    if not fc_stack.register_stack(repo, proj, trunk, submit=a.submit, preview=not a.submit, gate=gate, overwrite=getattr(a, "overwrite", False)):
        if fc_layers.STACK_STOP:
            sys.exit(1)  # the STOP line already said why and what to do
        print("stack  nothing to register: no unmerged task branches")
        return
    if a.submit:
        if fc_standing.on("pr_ready", proj):  # pr_ready: false keeps compose's PRs drafts
            fc_ghevidence.ready(repo, proj)  # a PR compose opened as a draft before PRs opened ready is reviewed now
        if fc_standing.land_levels(proj):
            start_land_watch(repo, proj)
        if fc_tasks.project_flag(proj, "early_push") and proj not in WATCHED:
            try:
                start_reviews(repo, proj)
                WATCHED.add(proj)
            except OSError as e:  # the stack is on GitHub: no watcher is no failed submit
                fc_core.say(f"reviews  watcher not started ({e}): compose reviews --project {proj.name}")
        if fc_evidence.on_github(proj):
            fc_ghevidence.publish(repo, proj)

WATCHED = set()  # the projects whose review watcher this process started: a run pushes many times

def start_reviews(repo, proj):
    """Start `compose reviews` for the project in a session of its own, output to results/reviews.log, unless one already watches it."""
    lock = Path(proj) / "results" / "reviews.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        fcntl.flock(f, fcntl.LOCK_UN)
    cmd = [sys.executable, str(Path(__file__).resolve().with_name("compose.py")), "reviews", "--project", Path(proj).name, "--repo", str(repo)]
    with open(Path(proj) / "results" / "reviews.log", "ab") as log:
        subprocess.Popen(cmd, start_new_session=True, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    fc_core.say("reviews  watcher started")

def start_land_watch(repo, proj):
    """Start `compose land --policy --wait` for the project in a session of its own, output to results/land-policy.log: it lands the stack once the
    `land` policy's conditions hold. A second one ends at once (it holds results/land-policy.lock)."""
    (proj / "results").mkdir(exist_ok=True)
    cmd = [sys.executable, str(Path(__file__).resolve().with_name("compose.py")), "land", "--policy", "--wait", "--project", proj.name, "--repo", str(repo)]
    with open(proj / "results" / "land-policy.log", "ab") as log:
        subprocess.Popen(cmd, start_new_session=True, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    fc_core.say(f"land   policy {fc_standing.get('land', proj)[0]}: the stack lands itself once its checks pass and every review thread is resolved")

def verify_record(proj, since):
    """results/verify.json when a full verify wrote it at or after `since` (smoke and review-only runs write other files), else {}."""
    f = proj / "results" / "verify.json"
    try:
        vd = json.loads(f.read_text()) if f.stat().st_mtime >= since else {}
    except (OSError, ValueError):
        return {}
    return vd if isinstance(vd, dict) else {}

def record_submit(proj, vd, why):
    """Write what the push did into the verify.json that decided it (`pushed`, or `stopped: <why>`), keeping its time, which the watch reads as the verify's."""
    f = proj / "results" / "verify.json"
    st = f.stat()
    fc_core.atomic_write(f, json.dumps({**vd, "submit": f"stopped: {why}" if why else "pushed"}, indent=2))
    os.utime(f, (st.st_atime, st.st_mtime))

def submit_stop_state(why):
    """`needs-user` when the stop is a push only the product owner may allow (a changed layer needs `--update`, a force push; a base
    ahead of its remote needs its own push), else `blocked`."""
    return "needs-user" if "--update" in why or " ahead of " in why else "blocked"

def submit_after_verify(a, proj):
    """The project's standing go after a passing verify: one `compose stack --submit`, which pushes new branches and opens PRs.
    Only verify.json force_push adds --update (a force push with a lease); never land. A stop is reported to the team lead and tried no more."""
    force = fc_tasks.force_push(proj)
    fc_core.say(f"verify passed: {fc_tasks.standing_push(proj)}; submitting the stack now")
    ns = SimpleNamespace(repo=a.repo, project=getattr(a, "project", None), trunk=getattr(a, "trunk", None), submit=True, update=force, fresh=False)
    why = submit_quietly(ns)
    if why:
        report_stop(proj, "submit_after_verify", "verified stack not pushed", why)
    return why

def submit_quietly(ns):
    """Run `compose stack` with `ns`; "" when it went through, else why it stopped. STACK_STOP is one global that other threads' linearize
    also clears and sets, so the whole run, the read of the reason included, holds the stack worktree: no other thread touches it meanwhile."""
    try:
        with fc_stackhold.stack_hold(fc_core.project_dir(ns), "submitting the stack"):
            fc_layers.STACK_STOP = ""
            try:
                cmd_stack(ns)
                return ""
            except SystemExit as e:
                return fc_layers.STACK_STOP or f"compose stack exited {e.code}"
    except SystemExit as e:  # no such project
        return f"compose stack exited {e.code}"

def report_stop(proj, who, what, why):
    """Tell the team lead a push compose made on its own stopped: a needs-user report when only the product owner may allow what
    it needs (submit_stop_state), else blocked; one line either way."""
    state = submit_stop_state(why)
    ask = " A force push (`compose stack --submit --update`, --force-with-lease) needs your go." if "--update" in why else ""
    message = f"{what}: {why}.{ask}"
    name = fc_herdr.agent_name(proj.name, "orchestrator")
    if fc_crew.crew_record(proj, name):
        fc_crew.write_report(proj, name, state, message)
        fc_crew.crew_attention(proj, name, state, message)
    fc_core.say(f"{who} {state}: {message}")

def proof_wait(a, proj, passed):
    """Why the verify that just ended pushes nothing: criteria without their proof, said and listed. "" when every one has it."""
    try:
        rows, listed = unproven(Path(a.repo).resolve(), proj)
    except Exception as e:  # noqa: BLE001  verify has ended: its record must not stay at `running`
        why = f"the proof could not be judged ({str(e)[:200]}), nothing pushed"
        fc_core.say(f"verify {'passed' if passed else 'did not pass'}: {why}")
        return why
    if not rows:
        return ""
    why = f"{len(rows)} criteria wait for their proof, nothing pushed"
    fc_core.say("\n".join([f"verify {'passed' if passed else 'did not pass'}: {why}", *listed]))
    return why

def evidence_to_github(a, proj, passed):
    """After a full verify of a project whose evidence goes to GitHub: submit the stack (a changed layer needs the standing go to force
    push: force_push, or early_push) and write the evidence tables on its PRs. The PRs open ready, so a verify that did not pass
    leaves them for review as they are. A stopped submit is reported to the team lead; the rows stay in results/evidence.jsonl."""
    fc_core.say(f"verify {'passed' if passed else 'did not pass'} and evidence goes to GitHub: submitting the stack")
    ns = SimpleNamespace(repo=a.repo, project=getattr(a, "project", None), trunk=getattr(a, "trunk", None), submit=True,
                         update=fc_tasks.force_push(proj) or fc_tasks.project_flag(proj, "early_push"), fresh=False)
    if why := submit_quietly(ns):
        report_stop(proj, "evidence github", "stack not pushed, so its evidence tables are not on GitHub", why)
        return why
    return ""

def cmd_verify(a):
    """`compose verify`, then the project's standing go for the push: with verify.json submit_after_verify on, a full verify that passed submits the stack.
    A project whose evidence goes to GitHub submits it after every full verify and writes the evidence tables on its PRs (evidence_to_github).
    Neither pushes while a criterion waits for its proof (proof_wait)."""
    proj = fc_core.project_dir(a)
    started = time.time()
    code = 0
    try:
        fc_verify.cmd_verify(a)
    except SystemExit as e:
        code = e.code
    vd = verify_record(proj, started)
    if vd.get("submit") == "running":  # the decision fc_verify recorded: the tell and status read it too
        passed = code in (0, None) and vd.get("passed") is True
        why = proof_wait(a, proj, passed)
        if not why:  # evidence on GitHub: its push covers submit_after_verify's
            why = evidence_to_github(a, proj, passed) if fc_evidence.on_github(proj) else submit_after_verify(a, proj)
        record_submit(proj, vd, why)
    elif vd.get("submit") == "off" and vd.get("passed") is True and fc_tasks.submit_declined(proj):
        fc_core.say("verify passed: the stack stays local, because verify.json submit_after_verify is false"
                    + (" (force_push does not override it; `compose stack --submit --update` pushes it on your go)" if fc_tasks.force_push(proj) else "; `compose stack --submit` pushes it on your go"))
    sys.exit(code)

def layer_commits(repo, proj, trunk):
    """[(branch, [commit, ...])] bottom first: each layer's own commits, oldest first."""
    out, below = [], fc_stack.layers_on(repo, proj, trunk)
    for b in fc_layers.layer_branches(repo, proj):
        out.append((b, fc_core.sh(["git", "rev-list", "--reverse", f"{below}..{b}"], repo).stdout.split()))
        below = b
    return out

def cmd_reword(a):
    """List the stack's commits with the ones that break the commit rules flagged; with --set SHA=MESSAGE, choose a commit's
    message and rebuild the layers with it. The choice is kept by the commit (author, date, files), so every later rebuild
    applies it. Layers are rebuilt in compose's own worktree; nothing is pushed."""
    proj = fc_core.project_dir(a); repo = Path(a.repo).resolve()
    trunk = a.trunk or fc_core.current_branch(repo)
    conv = fc_core.commit_convention(proj)
    layers = layer_commits(repo, proj, trunk)
    if not layers:
        fc_core.say("reword nothing to reword: no layers; `compose stack` builds them")
        sys.exit(1)
    subject = lambda c: fc_core.sh(["git", "show", "-s", "--format=%s", c], repo).stdout.strip()
    prefix = fc_layers.layer_prefix(repo, proj)
    show = lambda: [print(f"  {b.removeprefix(prefix)}  {c[:9]}  {subject(c)}"
                          + (f"   <- {why}" if (why := fc_message.message_problem(fc_core.sh(['git', 'show', '-s', '--format=%B', c], repo).stdout, conv)) else ""))
                    for b, cs in layers for c in cs]
    if not a.set:
        show()
        print(f"reword set one with `compose reword --project {proj.name} --set <sha>=<message>`; `compose stack` also rewrites a flagged message on its own")
        return
    fc_update.refuse_while_verifying(proj, repo)
    every = [c for _, cs in layers for c in cs]
    chosen = dict(fc_layerapply.rewords(proj))
    for item in a.set:
        sha, _, message = item.partition("=")
        hits = [c for c in every if sha and c.startswith(sha)]
        if len(hits) != 1:
            fc_core.say(f"reword FAIL  {sha!r} names {len(hits)} commits of the stack; `compose reword --project {proj.name}` lists them")
            sys.exit(1)
        why = "" if a.as_is else fc_message.message_problem(message, conv)
        if why:
            fc_core.say(f"reword FAIL  {message.splitlines()[0] if message.strip() else '(empty)'!r}: {why}")
            sys.exit(1)
        chosen[fc_layerapply.commit_key(repo, hits[0])] = {"message": message.strip(), "was": subject(hits[0])}
    fc_core.atomic_write(Path(proj) / "rewords.json", json.dumps(chosen, indent=2))
    if not fc_stack.register_stack(repo, proj, trunk):
        fc_core.say("reword the choice is kept, but the layers were not rebuilt" + (f": {fc_layers.STACK_STOP}" if fc_layers.STACK_STOP else ""))
        sys.exit(1)
    layers = layer_commits(repo, proj, trunk)
    show()
    print("reword layers rebuilt, nothing pushed. A layer that already has a PR is pushed with its new commits by the next `compose stack --submit`")

def gh(args, cwd):
    """A gh call that can never stop to ask: no prompt, no stdin."""
    return subprocess.run(["gh", *args], cwd=cwd, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          env={**os.environ, "GH_PROMPT_DISABLED": "1"})

def pr_view(which, cwd):
    """(the pull request for a PR number or a head branch or None, gh's error). The error is empty when gh found the PR
    or said there is none; any other failure of `gh pr view` is named in it."""
    p = gh(["pr", "view", str(which), "--json", "number,baseRefName,state,isDraft,headRefOid,url,mergeStateStatus"], cwd)
    said = (p.stderr or p.stdout).strip()
    if p.returncode:
        if "no pull requests found" in said.lower() or "could not resolve to a pullrequest" in said.lower():
            return None, ""
        return None, said.splitlines()[-1][:300] if said else f"gh exited {p.returncode}"
    try:
        return json.loads(p.stdout), ""
    except ValueError:
        return None, "gh printed no JSON"

def pr_info(which, cwd):
    """The pull request for a PR number or a head branch, or None."""
    return pr_view(which, cwd)[0]

def required_checks(n, cwd, required=True):
    """'pass' | 'pending' | 'none' (no required checks, or no checks at all with required=False) | 'fail: <names>' | 'error: <gh's words>' for a PR's required checks."""
    p = gh(["pr", "checks", str(n), *(["--required"] if required else []), "--json", "name,bucket"], cwd)
    try:
        rows = json.loads(p.stdout)
    except ValueError:
        text = (p.stdout + p.stderr).strip()
        return "none" if "no required checks" in text.lower() or "no checks reported" in text.lower() else f"error: {text[-200:]}"
    bad = [r.get("name", "?") for r in rows if r.get("bucket") in ("fail", "cancel")]
    if bad:
        return "fail: " + ", ".join(bad)
    return "pending" if any(r.get("bucket") == "pending" for r in rows) else ("pass" if rows else "none")

def wait(probe, deadline):
    """probe() until it returns something but None, LAND_POLL seconds apart; None once the deadline passes."""
    while True:
        r = probe()
        if r is not None:
            return r
        if time.time() >= deadline:
            return None
        time.sleep(LAND_POLL)

def in_stack(n, cwd):
    """True when GitHub holds PR n in a native stack (`gh stack`): such a PR merges only through the asynchronous merge API,
    and GitHub itself retargets and rebases the layer above a merged one. False when gh cannot say."""
    p = gh(["api", "graphql", "-F", "owner={owner}", "-F", "name={repo}", "-F", f"n={n}", "-f",
            "query=query($owner:String!,$name:String!,$n:Int!){repository(owner:$owner,name:$name){pullRequest(number:$n){stack{size}}}}"], cwd)
    try:
        return bool(json.loads(p.stdout)["data"]["repository"]["pullRequest"]["stack"])
    except (ValueError, KeyError, TypeError):
        return False

def merge_async(n, sha, method, cwd, deadline):
    """Merge PR n, which is in a stack, through the asynchronous merge API at head sha, and poll it until GitHub is done. "" when
    it merged, else why not."""
    url = f"repos/{{owner}}/{{repo}}/pulls/{n}/merge-async"
    for tries in range(LAND_TRIES):  # a reply that is no JSON at all (gh: `unexpected end of JSON input` after a 502) says nothing about a refusal: look at the PR, ask again
        if tries:
            time.sleep(LAND_POLL)
        p = gh(["api", "-X", "PUT", url, "-f", f"sha={sha}", "-f", f"merge_method={method}", "-f", "merge_action=direct_merge"], cwd)
        try:  # a 409 (a merge already pending) carries the pending request's uuid too, so a re-run joins it
            body = json.loads(p.stdout)
        except ValueError:
            body = {}
        if not (p.returncode and not body):
            break
        if (pr_info(n, cwd) or {}).get("state") == "MERGED":
            return ""
    else:
        return f"merge of #{n}: GitHub sent no usable reply to the merge request after {LAND_TRIES} tries ({(p.stderr or p.stdout).strip()[-200:] or 'gh printed nothing'})"
    uuid = (body.get("details") or {}).get("uuid")
    if p.returncode and not uuid:
        return f"merge of #{n} refused: {(p.stderr or p.stdout).strip()[-300:]}"
    misses = 0
    while True:
        status, details = body.get("status"), body.get("details") or {}
        if status == "merged":
            return ""
        if status == "failed":
            return f"merge of #{n} failed: {details.get('message', 'no reason given')}"
        if status == "enqueued":
            return f"#{n} went into a merge queue, which compose land does not wait for"
        if time.time() >= deadline:
            return f"#{n} was asked to merge but GitHub has not finished after the timeout; re-run to resume"
        time.sleep(LAND_POLL)
        g = gh(["api", f"{url}/{uuid}"], cwd)
        try:
            body = json.loads(g.stdout) if not g.returncode else None
        except ValueError:
            body = None
        if body is None:  # one bad read of the status is not an answer: the next poll may be
            misses += 1
            if misses >= LAND_TRIES:
                return f"merge of #{n}: cannot read its result after {LAND_TRIES} tries: {(g.stderr or g.stdout).strip()[-200:] or 'gh printed no JSON'}"
            body = {}
        else:
            misses = 0

def land_layer(repo, wt, i, b, prev, rec, base, method, minutes):
    """Land layer b (index i). "" when it is merged, else why it stopped. A layer above the first has lost its parent to the
    merge: it is rebased onto the base (from the tip its parent had when the land began), its PR retargeted, and pushed with a
    lease on the commit compose last saw there. Every remote change waits for the layer's own required checks. A PR in a GitHub
    stack is merged through the asynchronous merge API instead, and GitHub moves the layer above it onto the base itself, so
    compose touches nothing there and merges whatever head GitHub left."""
    n, deadline = rec["pr"][b], time.time() + minutes * 60
    tip = lambda: fc_core.sh(["git", "rev-parse", b], repo).stdout.strip()
    info = pr_info(n, repo)
    if not info:
        return f"{b}: gh cannot read PR #{n}"
    if info["state"] == "MERGED":
        fc_core.say(f"land   skip  #{n} {b} is already merged")
        return ""
    if info["state"] != "OPEN":
        return f"PR #{n} ({b}) is {info['state'].lower()}, not open"
    old, pushed = tip(), False
    stacked = in_stack(n, repo)
    if stacked and prev:
        if wait(lambda: True if (pr_info(n, repo) or {}).get("baseRefName") == base else None, deadline) is None:
            return f"PR #{n} ({b}) never moved onto {base} after its parent merged"
        info, pushed = pr_info(n, repo) or info, True  # GitHub rewrites the head as it moves the layer
        old = new = info["headRefOid"]
    elif prev:
        if fc_core.sh(["git", "merge-base", "--is-ancestor", prev, old], repo, check=False).returncode == 0:  # not rebased yet
            fc_core.sh(["git", "fetch", "-q", "origin", base], wt)
            fc_core.sh(["git", "checkout", "-q", "--detach", b], wt)
            r = fc_core.sh(["git", "rebase", "-q", "--onto", f"origin/{base}", prev], wt, check=False)
            if r.returncode:
                files = fc_core.sh(["git", "diff", "--name-only", "--diff-filter=U"], wt, check=False).stdout.split()
                fc_core.sh(["git", "rebase", "--abort"], wt, check=False)
                return f"{b} conflicts with {base} in {', '.join(files) or 'files git does not name'} after its parent merged; resolve it by hand, nothing of it was pushed"
            fc_core.sh(["git", "branch", "-f", b, fc_core.sh(["git", "rev-parse", "HEAD"], wt).stdout.strip()], repo)
    new = old if stacked and prev else tip()
    if info["headRefOid"] not in (old, new):
        return f"PR #{n} ({b}) has commits compose did not push ({info['headRefOid'][:9]}, local {new[:9]}); `compose stack --submit` first"
    if prev and not stacked and info["baseRefName"] != base:
        fc_core.say(f"land   edit  #{n} base {info['baseRefName']} -> {base}")
        q = gh(["pr", "edit", str(n), "--base", base], repo)
        if q.returncode:
            return f"gh pr edit #{n}: {(q.stderr or q.stdout).strip()[-200:]}"
    if info["headRefOid"] != new:
        fc_core.say(f"land   push  {b} {new[:9]} (was {info['headRefOid'][:9]})")
        q = fc_core.sh(["git", "push", "-q", f"--force-with-lease={b}:{info['headRefOid']}", "origin", f"{b}:{b}"], repo, check=False)
        if q.returncode:
            return f"push of {b} refused: {q.stderr.strip()[-200:]}"
        pushed = True
    if info["isDraft"]:
        fc_core.say(f"land   ready #{n}")
        gh(["pr", "ready", str(n)], repo)
    for _ in range(2):  # a second round when the base moved on while the checks ran
        if wait(lambda: True if (pr_info(n, repo) or {}).get("headRefOid") == new else None, deadline) is None:
            return f"PR #{n} ({b}) never showed {new[:9]} as its head"
        if pushed:
            time.sleep(LAND_SETTLE)
        status = wait(lambda: None if (s := required_checks(n, repo)) == "pending" else s, deadline)
        if status is None:
            return f"required checks on #{n} ({b}) still pending after {minutes} minutes; re-run to resume"
        if status.startswith(("fail", "error")):
            return f"required checks on #{n} ({b}): {status}"
        fc_core.say(f"land   checks #{n} {status}")
        if stacked or (pr_info(n, repo) or {}).get("mergeStateStatus") != "BEHIND":
            break
        fc_core.say(f"land   update #{n} is behind {base}; gh pr update-branch")
        q = gh(["pr", "update-branch", str(n), "--rebase"], repo)
        if q.returncode:
            return f"gh pr update-branch #{n}: {(q.stderr or q.stdout).strip()[-200:]}"
        moved = lambda: (h if (h := (pr_info(n, repo) or {}).get("headRefOid")) != new else None)
        new = wait(moved, deadline) or new
        pushed = True
    if stacked:
        if why := merge_async(n, (pr_info(n, repo) or {}).get("headRefOid") or new, method, repo, deadline):
            return f"{why} ({b})"
    elif (q := gh(["pr", "merge", str(n), f"--{method}"], repo)).returncode:
        return f"gh pr merge #{n} ({b}): {(q.stderr or q.stdout).strip()[-300:]}"
    if wait(lambda: True if (pr_info(n, repo) or {}).get("state") == "MERGED" else None, deadline) is None:
        return f"#{n} ({b}) was asked to merge but is not merged after {minutes} minutes; re-run to resume"
    fc_core.say(f"land   merged #{n} {b} ({method})")
    return ""

def cmd_land(a):
    """Merge the submitted stack into its base, bottom up, one `gh pr merge` per PR (the asynchronous merge API for a PR in a GitHub stack). It pushes and merges on GitHub, so without
    --yes it only prints the plan."""
    proj = fc_core.project_dir(a); repo = Path(a.repo).resolve()
    trunk = a.trunk or fc_core.current_branch(repo)
    method = a.method or fc_core.project_config(proj).get("land_method") or "squash"
    names = fc_layers.layer_branches(repo, proj)
    stop = lambda why: (fc_core.say(f"land   STOP  {why}"), sys.exit(1))
    if not names:
        stop("no layers: `compose stack --submit` builds and submits them")
    base = fc_stack.layer_base(repo, proj, trunk)
    kept = Path(proj) / "results" / "land.json"
    rec = json.loads(kept.read_text()) if kept.exists() else {}
    if set(rec.get("orig", {})) != set(names):
        rec = {"orig": {b: fc_core.sh(["git", "rev-parse", b], repo).stdout.strip() for b in names}, "pr": {}}
    views = {b: pr_view(rec["pr"].get(b) or b, repo) for b in names}
    infos = {b: views[b][0] for b in names}
    for b in names:
        if views[b][1]:  # gh itself failed: the PR may exist, so say what gh said instead of "no pull request"
            stop(f"gh pr view failed for {b}: {views[b][1]}")
    missing = [b for b in names if not infos[b]]
    cut = next((i for i, b in enumerate(names) if not infos[b]), len(names))
    if not cut:
        stop(f"{', '.join(missing)} has no pull request: `compose stack --submit` first")
    m = len(names)
    names = names[:cut]
    rec["pr"] = {b: infos[b]["number"] for b in names}
    v, vd = fc_tasks.latest_verify(proj)  # the newest run, as `compose status` shows it: a smoke run is named with what it left out
    verify = "not run" if not v else ("PASS" if vd["passed"] else "FAIL") + (f" (smoke, {', '.join('no ' + x for x in vd.get('left_out', []))})" if v.name == "smoke.json" else "")
    print(f"land   plan  {len(names)} of {m} layer(s) submitted, verify {verify}; landing {len(names)} into {base} by {method}, bottom up:")
    for i, b in enumerate(names, 1):
        i_ = infos[b]
        print(f"  {i}  {b}  #{i_['number']}  {i_['state'].lower()}{' (draft)' if i_['isDraft'] else ''}  {i_['url']}")
    print(f"  for each: mark it ready, wait up to {a.timeout:g} min for its required checks, `gh pr merge --{method}` (the async merge API for a PR in a GitHub stack);\n"
          f"  after each: rebase the next layer onto origin/{base}, retarget its PR to {base}, push it with --force-with-lease (not for a GitHub stack: GitHub does it)")
    if not a.yes:
        print(f"land   nothing was merged or pushed. Re-run with --yes once the user has said to land this stack")
        return
    found, started = fc_trust.answer(getattr(a, "found", None)), time.time()  # the human check is done: the answer is asked before the merges, which can take long
    fc_update.refuse_while_verifying(proj, repo)
    with fc_stackhold.stack_hold(proj, "landing the layers"):  # each layer is rebased in the CLI worktree: no other compose process works there until the last one is merged
        wt = fc_worktree.stack_worktree(repo, proj, trunk)
        fc_core.atomic_write(kept, json.dumps(rec, indent=2))
        try:
            for i, b in enumerate(names):
                if why := land_layer(repo, wt, i, b, rec["orig"][names[i - 1]] if i else None, rec, base, method, a.timeout):
                    stop(f"{why}. Layers below it are merged; re-run `compose land` to resume")
        finally:
            fc_core.sh(["git", "checkout", "-q", "--detach", trunk], wt, check=False)
            fc_drift.accept(repo, proj, names)  # a land rebases the layers above a merged one: that is compose's own move, not a change of someone else's
    kept.unlink(missing_ok=True)
    if entry := fc_trust.record_stack(repo, proj, [rec["pr"][b] for b in names], found, started, getattr(a, "kind", None)):  # best effort: a merge is never undone by its log
        print(f"trust  {entry['work']} stack of {len(names)} PR(s), risk {entry['risk'] or 'unjudged'}, found: {entry['found']}; `compose trust` reports")
    print(f"land   done  {len(names)} layer(s) merged into {base}")
    if len(names) < m:
        print(f"land   left  {m - len(names)} layer(s) not submitted: they rebuild on {base} at the next compose stack")
        print(f"next: compose stack --submit --project {proj.name}")
    else:
        print(f"next: compose clean --project {proj.name}")
