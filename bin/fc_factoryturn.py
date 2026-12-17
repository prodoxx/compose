"""The build loop's decision step: what is in flight, and which ready stories to start next."""
import copy, hashlib, json, os, re, subprocess, sys, time, traceback
from pathlib import Path
import fc_change, fc_config, fc_core, fc_crew, fc_delivery, fc_linearapi, fc_herdr, fc_fleet, fc_linear, fc_load, fc_plan, fc_prd, fc_readiness, fc_reconcile, fc_repos, fc_tasks
import fc_factorystate, fc_lead

JUDGE_LIMIT = 6
MOVE_UP_JUDGES = 2  # judges a turn spends on out-of-order tickets, beyond pick's
BACKOFF_TURNS = 3  # turns a story whose dispatch failed waits before it is tried again
LEAD_WAIT = 600  # seconds a story waits for a team lead that is mid-turn to finish it, so a fresh lead can take the story; then the same lead gets it
PLANNING_HOURS = 24  # a planning conversation older than this no longer holds offers back
PRD_FIRST = ("event factory=prd-missing  (no PRD and no product delivery plan yet: plan the PRD with the product owner from compose prd seed "
             "(sections/0q.md), then the delivery plan from it; nothing is dispatched before they exist)")
PRD_OFFER = "event factory=prd-missing  (no PRD yet: offer to plan it with the product owner from compose prd seed (sections/0q.md); building goes on)"
OPEN = fc_tasks.OPEN
FREED = ("in review", "done", "canceled")
SHAPING = "needs-shaping"
FULL_READ_SECONDS = 600  # a plan whose project shows no change is kept this long; then it is read in full, for what the stamp misses
_PLANS = {}  # repo -> {"stamp", "at", "plan", "proposed"}: the last plan read and reconciled, for the turns where Linear shows no change

def story_of(plan, ident):
    """The plan's story with this id, or None."""
    for f in plan["features"].values():
        for s in f.get("stories") or []:
            if s["id"] == ident:
                return s
    return None

def classify(labels, r):
    """What a judged story is ready for: "build" (tasks cut and labeled Ready), "cut" (specced, no tasks yet), or None."""
    if not r["ready"] or SHAPING in labels:
        return None
    if r["has_tasks"]:
        return "build" if "Ready" in labels else None
    return "cut"

def in_flight(plan, state):
    """Ids of stories being built: In Progress in Linear, or dispatched here and not yet In Review, Done or Canceled."""
    live = set()
    for f in plan["features"].values():
        for s in f.get("stories") or []:
            if s["state"].lower() == "in progress" or (s["id"] in state["dispatched"] and s["state"].lower() not in FREED):
                live.add(s["id"])
    return sorted(live, key=fc_plan.issue_num)

def _why(missing, labels):
    if missing:
        return "; ".join(f"{m['item']}: {m['question']}" for m in missing)[:200]
    return ("labeled " + SHAPING) if SHAPING in labels else "not specced"

def backed_off(state, ident):
    """True while a story's failed dispatch keeps it out of the picks: through turn until_turn (state["turns"] counts the loop's turns)."""
    b = (state.get("backoff") or {}).get(ident)
    return isinstance(b, dict) and b.get("until_turn", 0) >= state.get("turns", 0)

def pick(entries, plan, state, free, judge, own=None):
    """Walk the entries in order and start up to free ready stories, and find the first ticket to offer for planning: planning goes on
    while stories build, and reaches stories whose feature waits on another, which are never started. judge(id, write=True) is the
    caller's readiness check; the caller binds the repo. Only a fresh verdict counts toward JUDGE_LIMIT: a kept one costs nothing.
    With own (this repo's name), a story to build whose tasks name no repo but others is theirs: their own factory builds it, so here it
    is skipped and said nothing about. One whose tasks name this repo and another is built by hand, each repo its own part: it goes in
    "spans" as (id, repos). Neither takes a slot or is offered. "judged" holds every story a verdict came back for, so a spans line is
    said again only after the story was judged and no longer spans."""
    flying = set(in_flight(plan, state))
    out = {"picks": [], "ready_waiting": False, "offer": None, "failed": [], "specced": set(), "busy": False, "spans": [], "judged": set()}
    candidate, judged = None, 0
    for e in entries:
        if judged >= JUDGE_LIMIT or (len(out["picks"]) == free and candidate):
            break
        if e["id"] in flying or e["state"].lower() not in OPEN or backed_off(state, e["id"]):
            continue
        if e["kind"] == "feature":
            candidate = candidate or {"id": e["id"], "layer": "stories", "why": "no stories yet"}
            continue
        if e["waits_on"] and candidate:  # it can only be planned, and a ticket to plan is found
            continue
        labels = (story_of(plan, e["id"]) or {}).get("labels", [])
        try:
            r = judge(e["id"], write=True)
        except fc_linearapi.LinearBusy:  # not a judge failure: the pace holds every call, so no other story is judged this turn either
            out["busy"] = True
            break
        except (fc_readiness.NotAStory, RuntimeError, OSError) as ex:
            out["failed"].append((e["id"], str(ex)))
            continue
        judged += not r.get("cached")
        if r.get("error"):
            out["failed"].append((e["id"], r["error"]))
            continue
        out["judged"].add(e["id"])
        if r.get("specced"):
            out["specced"].add(e["id"])
        kind = None if e["waits_on"] else classify(labels, r)
        repos = r.get("repos") or []
        if kind == "build" and own and repos and not any(fc_repos.same(n, own) for n in repos):
            continue
        if kind == "build" and own and any(not fc_repos.same(n, own) for n in repos):
            out["spans"].append((e["id"], repos))
        elif kind:
            if len(out["picks"]) < free:
                out["picks"].append((e, kind))
            else:
                out["ready_waiting"] = True
        elif r.get("specced") is False or SHAPING in labels:
            candidate = candidate or {"id": e["id"], "layer": "story", "why": _why(r.get("missing") or [], labels)}
    out["offer"] = candidate
    return out

CLI_TIMEOUT = 1800  # crew start waits while the machine is loaded
TICKET = "ticket"  # the kind of a ticket built for its label (`factory.labels`): its own project and team lead, no feature above it
HOW = {"build": "Its tasks are cut: run them through the 3b gate.",
       "cut": "It has no tasks yet: start the planner for this story only (0j, story), then run its tasks through the 3b gate."}

def lead_prompt(story, feature, title, kind):
    """The prompt that hands one story to a feature's team lead, or one labeled ticket to its own (sections/0t.md is that lead's whole job)."""
    if kind == TICKET:
        return (f"factory: build ticket {story} ({title}), picked by its label. Read sections/0t.md and follow it: plan it as one story with its tasks "
                "directly under it, run them through the 3b gate, verify, open its pull requests ready for review, and answer the AI reviewers until "
                "every pull request is green. Build only this ticket, report done when its pull requests are green, and never merge.")
    return (f"factory: build story {story} of feature {feature} ({title}). {HOW[kind]} Build only this story: verify and stack it "
            "as SKILL.md says, report done when it passes, and never start another story on your own.")

def lead_brief(slug, wt, feature, prompt):
    """The first brief of a new team lead: who it is, what to read, then the prompt."""
    return (f"You are the team lead of project {slug} in {wt}, building feature {feature} for the compose factory.\n"
            f"Read {fc_lead.LEAD_READS}, then continue from 0e.\n{prompt}\n")

def slug_for(title, taken):
    """A short kebab project name from a title: at most 4 words within 24 characters, numbered while taken."""
    words = [w for w in re.sub(r"[^a-z0-9]+", "-", title.lower()).split("-") if w][:4] or ["feature"]
    while len(words) > 1 and len("-".join(words)) > 24:
        words.pop()
    base = "-".join(words)[:24].strip("-")
    slug, n = base, 2
    while slug in taken:
        slug, n = f"{base}-{n}", n + 1
    return slug

class _Taken:
    """Names `slug_for` must not make: the repo's projects, and any leftover branch or sibling worktree folder `init` would trip on."""
    def __init__(self, repo, names):
        self.repo, self.names = Path(repo), set(names)
        self.prefix = fc_config.settings(fc_config.read_config())[1].get("branch_prefix", "compose/")

    def __contains__(self, slug):
        return (slug in self.names or (self.repo.parent / f"compose-{slug}").exists()
                or fc_core.sh(["git", "rev-parse", "--verify", "-q", self.prefix + slug], self.repo, check=False).returncode == 0)

def _linear(proj):
    try:
        got = json.loads((Path(proj) / "linear.json").read_text())
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}

def project_for(repo, feature):
    """(slug, worktree, project dir) of the feature's compose project, or None."""
    for slug, (wt, proj) in sorted(fc_core.all_projects(Path(repo)).items()):
        if _linear(proj).get("feature") == feature:
            return slug, Path(wt), Path(proj)
    return None

def after_project(repo, plan, feature):
    """The project of the first blocker that is built (verified) but not merged, by id number, or None."""
    blockers = (plan["features"].get(feature) or {}).get("blockers") or []
    for b in sorted(blockers, key=lambda b: fc_plan.issue_num(b["id"])):
        if fc_plan.base_built(b["state"], b["labels"]) and not fc_tasks.blocker_finished(b["state"], b["labels"]):
            got = project_for(repo, b["id"])
            if got:
                return got[0]
    return None

def compose_cli(args, stdin=None, pane=None):
    """Run one compose command as the engineering manager, from its pane when given (the loop's own may be stale); its stdout, or RuntimeError with its stderr."""
    env = {k: v for k, v in os.environ.items() if k != "COMPOSE_ROLE"}
    if pane:
        env[fc_fleet.session_var()] = pane
    try:
        p = subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "compose.py"), *map(str, args)], input=stdin,
                           stdin=None if stdin is not None else subprocess.DEVNULL, capture_output=True, text=True, env=env, timeout=CLI_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"compose {args[0]} did not finish in {CLI_TIMEOUT // 60} minutes")
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout).strip() or f"compose {args[0]} exited {p.returncode}")
    return p.stdout

HERDR_DOWN = "herdr did not answer"

class HerdrDown(RuntimeError):
    """herdr's agent list failed: no lead can be told live from gone this turn."""

def leads_or_none(repo):
    """live_leads, or None when herdr's agent list call failed (a failure is not "no lead")."""
    got = fc_fleet.agent_list()
    return None if not isinstance(got, dict) else fc_reconcile.leads_among(repo, got.get("agents") or [])

def prompt_lead(name, text):
    """Send a prompt to a live team lead; whether herdr took it."""
    return fc_fleet.prompt(name, text)[1] is None

def _add_story(proj, story):
    meta = _linear(proj)
    if isinstance(meta.get("stories"), list) and story not in meta["stories"]:
        meta["stories"].append(story)
        fc_core.atomic_write(proj / "linear.json", json.dumps(meta, indent=2) + "\n")

def _new_project(repo, plan, feature, title, story, pane=None):
    """The feature's project as (slug, worktree, project dir): an `init` that died before linking is taken up, else a new one is made.
    With no story the project is not scoped to stories: a labeled ticket is its own feature, and its tasks sit directly under it."""
    projects = fc_core.all_projects(Path(repo))
    slug = slug_for(title, set())
    if slug in projects and not _linear(projects[slug][1]).get("feature"):
        wt, proj = projects[slug]
    else:
        slug = slug_for(title, _Taken(repo, projects))
        after = after_project(repo, plan, feature)
        compose_cli(["init", "--repo", str(repo), "--project", slug] + (["--after", after] if after else []), pane=pane)
        got = fc_core.all_projects(Path(repo)).get(slug)
        if not got:
            raise RuntimeError(f"compose init made no project {slug}")
        wt, proj = got
    fc_core.atomic_write(Path(proj) / "linear.json", json.dumps({"feature": feature, **({"stories": [story]} if story else {})}, indent=2) + "\n")
    return slug, Path(wt), Path(proj)

def lead_boundary(proj, state, now):
    """How a story reaches the project's live team lead, as (how, why): "fresh" (replace the lead: a story boundary, nothing in flight, a handoff
    that carries a new one), "wait" (it is mid-turn: the boundary comes when the turn ends, for at most LEAD_WAIT), or "keep" (prompt the same
    lead, with why it was not replaced when a replacement was wanted). A project with another story in flight is no boundary: "keep", no why."""
    slug, waits = Path(proj).name, state.setdefault("lead_wait", {})
    if any(r.get("project") == slug for r in state["dispatched"].values()):
        return "keep", ""
    how, why = fc_lead.verdict(proj)
    if how == "wait":
        since = waits.setdefault(slug, now)
        if now - since < LEAD_WAIT:
            return "wait", why
        return "keep", f"{why} for {int((now - since) // 60)} minutes"
    waits.pop(slug, None)
    return how, why

def dispatch(repo, plan, entry, kind, state, now):
    """Hand a ready story to its feature's team lead, making the project and starting the lead when missing. A live lead at a story boundary
    is replaced by a fresh one that reads its handoff; one mid-turn is waited for (None: nothing recorded, the story is picked again next
    turn). Returns the event line."""
    feature, story = entry["feature"], entry["id"]
    title = (plan["features"].get(feature) or {}).get("title") or feature
    leads = leads_or_none(repo)
    if leads is None:
        raise HerdrDown(f"{HERDR_DOWN}; the next turn tries again")
    slug, wt, proj = project_for(repo, feature) or _new_project(repo, plan, feature, title, None if kind == TICKET else story, state.get("manager_pane"))
    prompt = lead_prompt(story, feature, title, kind)
    lead, how, why = leads.get(slug), "", ""
    if lead:
        how, why = lead_boundary(proj, state, now)
        if how == "wait":
            return None
        if how == "fresh":
            _add_story(proj, story)
            compose_cli(["crew", "restart", "--repo", str(wt), "--project", slug, "--role", "orchestrator", "--brief", "-"], stdin=prompt, pane=state.get("manager_pane"))
        elif not prompt_lead(lead, prompt):
            raise RuntimeError(f"could not prompt {lead}")
        else:
            _add_story(proj, story)
    else:
        _add_story(proj, story)  # a new lead reads its scope at start
        replacing = fc_crew.crew_record(proj, fc_lead.lead_name(proj))  # one that had a lead before is briefed from its files
        compose_cli(["crew", "start", "--repo", str(wt), "--project", slug, "--role", "orchestrator", "--title", "orchestrator", "--brief", "-"],
                    stdin=fc_lead.restart_brief(proj, prompt) if replacing else lead_brief(slug, wt, feature, prompt), pane=state.get("manager_pane"))
    state.get("lead_wait", {}).pop(slug, None)
    state["dispatched"][story] = {"feature": feature, "project": slug, "kind": kind, "at": now}
    note = " lead=fresh" if how == "fresh" else (f' lead=kept why="{why}"' if why else "")
    return (f"event factory=dispatched story={story} project={slug} kind={kind}{note}  "
            f"(its team lead builds it; relay it: compose watch --project {slug} --from orchestrator)")

DECISION_ID = re.compile(r"^([A-Z]+)(\d+):")
TAG = re.compile(r'\s*\((?:product owner[^()"]*; said: ".*"|[^()]*)\)\s*$')  # the one tag saying who or when: '(product owner, <date>; said: "<their words>")', "(away, 2026-10-26)", "(C1)"
STORY_NOTES = re.compile(r"^#+[ \t]*(?:Open questions|Not yet specified|Decisions so far)[^\n]*$.*?(?=^#|\Z)", re.M | re.S)  # what the loop and `compose decide` write on a story

def fingerprint(feature_desc, story_desc):
    """What a plan change would touch: the feature's live decision lines, the story's own, and a hash of the story without the sections
    the loop and `compose decide` write (Open questions, Not yet specified, Decisions so far: a decision added there changes no course)."""
    body = STORY_NOTES.sub("", story_desc or "").rstrip()
    return {"decisions": fc_change.decision_lines(feature_desc), "story_decisions": fc_change.decision_lines(story_desc),
            "story": hashlib.sha256(body.encode()).hexdigest()}

def _decisions(lines):
    """({id: (sort key, text without tags)}, {text without tags of the lines with no id})."""
    ids, bare = {}, set()
    for line in lines:
        text = TAG.sub("", line).strip()
        m = DECISION_ID.match(text.lstrip("*_ "))
        if m:
            ids[m.group(1) + m.group(2)] = ((m.group(1), int(m.group(2))), text)
        else:
            bare.add(text)
    return ids, bare

def _lost(old_lines, new_lines):
    """(ids of the decisions removed, struck or reworded in id order, whether a line with no id went away or was reworded): an added one is neither."""
    (old_ids, old_bare), (new_ids, new_bare) = _decisions(old_lines or []), _decisions(new_lines or [])
    return sorted((i for i, (_, text) in old_ids.items() if new_ids.get(i, (None, None))[1] != text), key=lambda i: old_ids[i][0]), bool(old_bare - new_bare)

def changed_refs(old, new, story):
    """What changed between two fingerprints: the ids of the feature's decisions removed, struck or reworded (an added one changes no course), in id order,
    then the story when its text changed or a decision line without an id went away or was reworded, or one of its own decisions was removed, struck or reworded.
    A print from before the story's decisions were kept (no story_decisions) is adopted, so only the feature's decisions are compared."""
    ids, bare = _lost(old.get("decisions"), new.get("decisions"))
    kept = "story_decisions" in old
    story_ids, story_bare = _lost(old.get("story_decisions"), new.get("story_decisions")) if kept else ([], False)
    return ids + ([story] if kept and old.get("story") != new.get("story") or bare or story_ids or story_bare else [])

def hold_changed(repo, proj_dir, story, refs, why):
    """Hold the tasks that rest on what changed; returns the event line."""
    ids = sorted(fc_change.rests_on(proj_dir, refs))
    if not ids:
        return f'event factory=changed story={story} why="{why}"  (nothing running rests on it)'
    fc_change.hold_tasks(proj_dir, ids, f"factory: {why}")
    return (f'event factory=held story={story} tasks={",".join(ids)} why="{why}"  '
            "(re-plan it with the product owner: keep, part, or discard each held task with compose change, step 8)")

def offer_day(repo, state, offer, now, out):
    """What a day turn does with a ticket to plan, whether or not stories build: offer it to the product owner to shape."""
    state["offer"] = {"id": offer["id"], "layer": offer["layer"], "at": now}
    fc_factorystate.say_once(state, "offer", f'event factory=offer ticket={offer["id"]} layer={offer["layer"]} why="{offer["why"]}"  '
                             "(offer to plan it with the product owner (sections/0f.md); they may pick another ticket or decline)", out)

ORDER_FILTER = {}  # mode -> fn(plan, entries, state) -> entries: a mode's say over which ordered stories may start
IDLE = {"day": offer_day}
PRD_IDLE = {}  # mode -> fn(repo, state, now, out): a mode's use of a turn that waits on the PRD (night prep prepares it)

def story_verified(repo, rec) -> bool:
    """Whether the story's project passed a verify since the story was dispatched: its tasks all In Review is the roll-up, not the verify."""
    found = fc_core.all_projects(repo).get(rec.get("project"))
    try:
        v = found[1] / "results" / "verify.json"
        return bool(json.loads(v.read_text()).get("passed")) and v.stat().st_mtime >= (rec.get("at") or 0)
    except (TypeError, OSError, ValueError, AttributeError):
        return False

def _settle(repo, plan, state, out):
    """Drop the records of stories that left the build (verified, finished, out of the plan) or lost their team lead.
    When herdr does not answer, no lead counts as lost this turn."""
    leads = False  # not asked yet
    for story, rec in list(state["dispatched"].items()):
        found = story_of(plan, story)
        s = (found or {}).get("state", "").lower()
        if found is None:
            out.append(f"event factory=dropped story={story}  (it left the product delivery plan)")
        elif s in FREED:
            if s == "in review":
                if not story_verified(repo, rec):  # its tasks are all In Review, but the story verify has not passed: not verified yet
                    continue
                out.append(f"event factory=verified story={story} project={rec.get('project')}  (verified: waiting for the product owner's look and merge)")
        else:
            leads = leads_or_none(repo) if leads is False else leads
            if leads is None or rec.get("project") in leads:
                continue
            if s in OPEN:
                out.append(f"event factory=lead-lost story={story} project={rec.get('project')}  (its team lead is gone: the story goes back in the queue)")
            else:
                out.append(f"event factory=lead-lost story={story} project={rec.get('project')} state={found['state'].replace(' ', '-')}  "
                           "(its team lead is gone and the story is not in Todo: start its lead again or move the story back to Todo)")
        del state["dispatched"][story]
        state["prints"].pop(story, None)

def _watch(repo, plan, entries, state, out):
    """Hold the tasks of an in-flight story whose text, decisions or place in the plan changed since the last look: the texts are
    the plan's, read this turn or kept while Linear showed no change."""
    waits = {e["id"]: e["waits_on"] for e in entries}
    for story in in_flight(plan, state):
        feature = next((fid for fid, f in plan["features"].items() if any(s["id"] == story for s in f.get("stories") or [])), None)
        got = project_for(repo, feature) if feature else None
        if not got:
            continue
        new = fingerprint(plan["features"][feature]["description"], story_of(plan, story)["description"])
        new["waits_on"] = list(waits.get(story) or [])
        old = state["prints"].get(story)
        refs = changed_refs(old, new, story) if old else []
        if refs:
            ids = [r for r in refs if r != story]
            if ids and story in refs:
                why = f"{', '.join(ids)} changed on {feature}; {story} changed"
            else:
                why = f"{', '.join(refs)} changed on {feature if ids else story}"
            out.append(hold_changed(repo, got[2], story, refs, why))
        if old and new["waits_on"] and not old.get("waits_on"):
            out.append(hold_changed(repo, got[2], story, [story], f"the product delivery plan now puts {feature} after {', '.join(new['waits_on'])}"))
        state["prints"][story] = new  # only once the holds went through, so a failed hold is tried again

def _move_up(repo, plan, entries, picked, state, judge, out):
    """Ask once whether a ticket planned out of order, now specced, should move up in the plan, judging at most MOVE_UP_JUDGES stories a turn.
    Returns the (id, error) of judges that failed."""
    failed, budget = [], MOVE_UP_JUDGES
    for key in [k for k in state["said"] if k.startswith("move-up:") and k[8:] not in state["out_of_order"]]:
        del state["said"][key]
    for ident in list(state["out_of_order"]):
        under = [e for e in entries if e["id"] == ident or e["feature"] == ident]
        ids = [ident] + [s["id"] for s in (plan["features"].get(ident) or {}).get("stories") or []] + [e["id"] for e in under]
        ids = [i for n, i in enumerate(ids) if i not in ids[:n] and (story_of(plan, i) or any(e["id"] == i and e["kind"] == "story" for e in entries))]
        done = next((i for i in ids if i in picked), None)
        for i in ids:
            if done or not budget:
                break
            budget -= 1
            try:
                done = i if judge(i, write=False).get("specced") else None
            except fc_readiness.NotAStory:
                continue
            except fc_linearapi.LinearBusy:
                return failed
            except (RuntimeError, OSError) as ex:
                failed.append((i, str(ex)))
                continue
        if not done:
            continue
        e = next((e for e in entries if e["id"] == done), None)
        state["out_of_order"].remove(ident)
        if e and not e["waits_on"]:
            continue
        waits = ", ".join(e["waits_on"]) if e else "not-in-plan"
        fc_factorystate.say_once(state, f"move-up:{ident}", f"event factory=move-up ticket={ident} waits_on={waits}  (planned out of order and now specced: ask the "
                                 "product owner whether to move it up; on yes, write the tracks again (sections/0p.md))", out)
    return failed

def _stopped(repo, stopping):
    """A stop asked for while the turn runs: SIGTERM (stopping), or `compose factory stop` on disk."""
    return bool(stopping and stopping()) or bool(fc_factorystate.load_state(repo)["stopped"])

def _dispatch_all(repo, plan, picks, state, now, stopping, saved, out):
    """Start each pick in turn. A story whose dispatch fails backs off BACKOFF_TURNS turns and the rest go on; herdr not answering ends
    the turn's dispatch. saved(story, record) runs after each start, so the record is on disk before the next. False when a stop cut it short."""
    said = state["said"]
    for e, kind in picks:
        if _stopped(repo, stopping):
            return False
        story = e["id"]
        try:
            line = dispatch(repo, plan, e, kind, state, now)
        except HerdrDown:
            fc_factorystate.say_once(state, "herdr", fc_factorystate.turn_failed(HERDR_DOWN), out)
            return True
        except RuntimeError as ex:
            state["backoff"][story] = {"why": str(ex), "until_turn": state["turns"] + BACKOFF_TURNS}
            fc_factorystate.say_once(state, "backoff:" + story, fc_factorystate.turn_failed(str(ex), story, f"it waits {BACKOFF_TURNS} turns; the rest go on"), out)
            continue
        if line is None:  # its team lead is finishing a turn: the story is picked again next turn
            continue
        out.append(line)
        said.pop("herdr", None); said.pop("backoff:" + story, None); state["backoff"].pop(story, None)
        if saved:
            saved(story, state["dispatched"][story])
    return True

def _expire(plan, state):
    """Forget the backoffs that ended, and every backoff of a story that left the plan (the line for a story that keeps failing the same way is said once)."""
    for story, b in list(state["backoff"].items()):
        if not isinstance(b, dict) or b.get("until_turn", 0) < state["turns"] or story_of(plan, story) is None:
            del state["backoff"][story]
    for key in [k for k in state["said"] if k.startswith("backoff:") and story_of(plan, k[8:]) is None]:
        del state["said"][key]

def _settle_tickets(repo, tickets, state, out):
    """_settle for a factory that builds by label. A ticket that is finished, canceled or lost its label is dropped. A verified one keeps
    its record, so its project still needs no build go while its team lead fixes what the reviewers found, but gives its place up."""
    leads = False  # not asked yet
    for ident, rec in list(state["dispatched"].items()):
        found = tickets.get(ident)
        if found is None:
            out.append(f"event factory=dropped story={ident}  (it is finished, canceled, or no longer carries a factory label)")
        elif rec.get("verified"):
            continue
        elif story_verified(repo, rec):
            rec["verified"] = True
            out.append(f"event factory=verified story={ident} project={rec.get('project')}  (verified: its team lead opens its pull requests ready "
                       "and answers the AI reviewers until they are green (sections/0t.md); it no longer takes a place)")
            continue
        else:
            leads = leads_or_none(repo) if leads is False else leads
            if leads is None or rec.get("project") in leads:
                continue
            if found["state"].lower() in OPEN:
                out.append(f"event factory=lead-lost story={ident} project={rec.get('project')}  (its team lead is gone: the story goes back in the queue)")
            else:
                out.append(f"event factory=lead-lost story={ident} project={rec.get('project')} state={found['state'].replace(' ', '-')}  "
                           "(its team lead is gone and the story is not in Todo: start its lead again or move the story back to Todo)")
        del state["dispatched"][ident]

def _label_turn(repo, state, labels, now, stopping, saved, out):
    """A turn of a factory that builds by label (`factory.labels`): every unfinished ticket of the project that carries one of the labels is
    built as its own project by its own team lead, oldest first, as many at once as the pace allows. The PRD, the delivery plan, the
    readiness judge and the planning offers have no say: the label is the product owner's go."""
    said = state["said"]
    state["turns"] += 1
    try:
        tickets = {i: t for i, t in fc_delivery.labelled(repo, labels).items() if not fc_tasks.TASK_BLOCK.search(t["description"])}  # a task is built with its ticket
        _settle_tickets(repo, tickets, state, out)
    except (SystemExit, RuntimeError, OSError, ValueError, KeyError) as ex:
        fc_factorystate.say_once(state, "turn-failed", fc_factorystate.turn_failed(str(ex)), out)
        return
    said.pop("turn-failed", None)
    if "herdr" in said and leads_or_none(repo) is not None:
        said.pop("herdr")
    plan = {"tracks": [], "features": {i: {**t, "stories": [t]} for i, t in tickets.items()}}  # each ticket as its own feature, for dispatch
    _expire(plan, state)
    building = sum(not r.get("verified") for r in state["dispatched"].values())
    free = 0 if fc_load.held() else max(0, fc_factorystate.pace(state)["cap"] - building)
    picks = [({"id": i, "feature": i}, TICKET) for i in sorted(tickets, key=fc_plan.issue_num)
             if tickets[i]["state"].lower() in OPEN and i not in state["dispatched"] and not backed_off(state, i)][:free]
    _dispatch_all(repo, plan, picks, state, now, stopping, saved, out)

def turn(repo, state, now, stopping=None, saved=None):
    """One pass of the build loop: follow the roadmap, start ready stories, pause work whose ground changed, offer what to shape next.
    stopping() says a stop came while the turn runs; saved(story, record) persists each dispatch as it happens. Returns the event lines:
    whatever goes wrong ends the turn with a turn-failed line after the lines it already made, said once until a turn goes through."""
    out = []
    try:
        if labels := fc_config.FACTORY["labels"]:
            _label_turn(repo, state, labels, now, stopping, saved, out)
        else:
            _turn(repo, state, now, stopping, saved, out)
    except Exception as ex:
        traceback.print_exc()
        fc_factorystate.say_once(state, "turn-crash", fc_factorystate.turn_failed(f"{type(ex).__name__}: {ex}"), out)
    else:
        state["said"].pop("turn-crash", None)
    return out

def _day(now):
    return time.strftime("%Y-%m-%d", time.localtime(now))

def _stamp(repo):
    """fc_delivery.stamp, or None when Linear does not answer it: the plan is then read in full."""
    try:
        return fc_delivery.stamp(repo)
    except (SystemExit, RuntimeError, OSError, ValueError, KeyError):
        return None

def _plan(repo, now):
    """(plan, proposed fixes), or (None, None) with no plan yet. The plan is read and reconciled only when the project changed in
    Linear since the last turn or the last full read is FULL_READ_SECONDS old, and read again only when the reconcile wrote to it:
    a quiet project costs a turn one read, not one per feature and story group."""
    before, seen = _stamp(repo), _PLANS.pop(str(repo), None)
    if seen and before is not None and seen["stamp"] == before and now - seen["at"] < FULL_READ_SECONDS:
        _PLANS[str(repo)] = seen
        return copy.deepcopy(seen["plan"]), seen["proposed"]
    writes = fc_linear.WRITES[0]
    plan, result = fc_delivery.plan_and_reconcile(repo)
    if plan is None:
        return None, None
    proposed = (result or {}).get("proposed") or []
    after = before
    if fc_linear.WRITES[0] != writes:  # the stamp after its own writes, so the next turn does not take them for a change
        after = _stamp(repo) if before is not None else None
        plan = fc_delivery.product_plan(repo)
        if plan is None:
            raise RuntimeError("the product delivery plan went away during the turn")
    if after is not None:
        _PLANS[str(repo)] = {"stamp": after, "at": now, "plan": copy.deepcopy(plan), "proposed": proposed}
    return plan, proposed

def _turn(repo, state, now, stopping, saved, out):
    said = state["said"]
    state["turns"] += 1
    prd = fc_prd.check(repo, state, now)  # never raises: a failed lookup leaves the cache and blocks nothing
    if prd:
        said.pop("prd-missing", None); said.pop("prd-day", None)
    try:
        plan, proposed = _plan(repo, now)
        if plan is None and prd is False:
            fc_factorystate.say_once(state, "prd-missing", PRD_FIRST, out)
            PRD_IDLE.get(fc_factorystate.pace(state)["mode"], lambda *a: None)(repo, state, now, out)
            return
        if plan is None:
            fc_factorystate.say_once(state, "bootstrap", "event factory=bootstrap  (no product delivery plan yet: plan it with the product owner from "
                                 "compose delivery seed (sections/0p.md); nothing is dispatched before it exists)", out)
            return
        said.pop("bootstrap", None)
        for key in [k for k in said if k.startswith("proposed:") and k[9:] not in proposed]:
            del said[key]
        for text in proposed:
            fc_factorystate.say_once(state, "proposed:" + text, f'event factory=proposed fix="{text}"  (bring it to the product owner with its reason; never apply it without their yes)', out)
        entries = fc_plan.order_entries(plan["tracks"], plan["features"])
        entries = ORDER_FILTER.get(state["mode"], lambda plan, entries, state: entries)(plan, entries, state)
        _settle(repo, plan, state, out)
        _watch(repo, plan, entries, state, out)
    except (SystemExit, RuntimeError, OSError, ValueError, KeyError) as ex:
        fc_factorystate.say_once(state, "turn-failed", fc_factorystate.turn_failed(str(ex)), out)
        return
    said.pop("turn-failed", None)
    if "herdr" in said and leads_or_none(repo) is not None:  # herdr answers again: a later outage is said again
        said.pop("herdr")
    _expire(plan, state)
    free = 0 if fc_load.held() else max(0, fc_factorystate.pace(state)["cap"] - len(in_flight(plan, state)))
    judge = lambda s, **kw: fc_readiness.story_readiness(repo, s, **kw)
    got = pick(entries, plan, state, free, judge, own=fc_repos.repo_name(repo))
    spans = dict(got["spans"])
    for key in [k for k in said if k.startswith("spans:") and k[6:] not in spans and (k[6:] in got["judged"] or story_of(plan, k[6:]) is None)]:
        del said[key]
    for ident, repos in got["spans"]:
        fc_factorystate.say_once(state, f"spans:{ident}", f"event factory=spans story={ident} repos={','.join(repos)}  "
                                 "(its tasks are in more than this repo: build this repo's part by hand, compose init, run and verify here; "
                                 "each other repo builds its own part)", out)
    if not got["busy"]:  # Linear is rate limited: no judge runs until it passes
        got["failed"] += _move_up(repo, plan, entries, got["specced"], state, judge, out)
    live = {i for i, _ in got["failed"]}
    for key in [k for k in said if k.startswith("judge-failed:") and k[13:] not in live]:
        del said[key]
    for ident, err in got["failed"]:
        fc_factorystate.say_once(state, f"judge-failed:{ident}", f'event factory=judge-failed story={ident} why="{err}"', out)
    if not _dispatch_all(repo, plan, got["picks"], state, now, stopping, saved, out):
        return
    planning = state["planning"] if isinstance(state["planning"], dict) and now - (state["planning"].get("at") or 0) < PLANNING_HOURS * 3600 else None
    offers = not planning and now >= (state["declined_until"] or 0) and not _stopped(repo, stopping)
    if prd is False and offers and fc_factorystate.pace(state)["mode"] == "day" and said.get("prd-day") != _day(now):
        said["prd-day"] = _day(now)  # once a day, ahead of any ticket offer
        out.append(PRD_OFFER)
    if not got["offer"]:
        said.pop("offer", None)
        state["offer"] = None
    elif offers:
        IDLE[fc_factorystate.pace(state)["mode"]](repo, state, got["offer"], now, out)
