"""A fresh team lead per story: the team lead is one long session, and over many stories its context fills and compacts until things
get lost. Its durable state lives in files (Linear, the project's tasks, results and decisions, and the handoff it keeps current,
fc_crew.handoff_path), so at a story boundary compose closes it and starts a new one under the same name, briefed to read them.
`compose crew restart` is that step by hand; the factory does it before handing the next story. It never happens mid-turn or
with work in flight."""
import argparse, json, shutil, sys, time
from pathlib import Path
import fc_core, fc_herdr, fc_fleet, fc_tasks, fc_crew, fc_update

# Only the core up front: every section read stays in the lead's context and is paid again on each later turn (#634).
LEAD_READS = ("SKILL.md, sections/0h.md and sections/0f.md (the factory), then each other section only when you reach its step (SKILL.md names the file at each step's heading), "
              "one at a time with Read, never several up front or with cat")
HANDOFF_MAX = 4000  # characters: the handoff is read in full after every compaction and restart, so each one is paid on every later turn (#634)

def handoff_warnings(proj, name, state):
    """What a team lead's report says about its handoff: missing or stale at `done`, too long at any report."""
    if state == "done" and (gap := fc_crew.handoff_gap(proj, name)):
        yield f"{name} {gap}; write it before `done`, or the next story is handed to this session, not a fresh team lead"
    try:
        size = len(fc_crew.handoff_path(proj, name).read_text())
    except OSError:
        return
    if size > HANDOFF_MAX:
        yield (f"{name}'s handoff is {size} characters, over {HANDOFF_MAX}: it is read in full after every compaction and restart, and paid again on every "
               "later turn. Rewrite it with one line per open item and no history; what is in Linear, the tasks and results/ stays out of it")

GONE_SECONDS = 30  # how long a closed team lead's name may stay in herdr's agent list before the start gives up waiting for it

def lead_name(proj):
    return fc_herdr.agent_name(Path(proj).name, "orchestrator")

def first_brief_path(proj, name):
    """Where the first team lead's brief is kept: the restart overwrites results/crew/<name>.brief.md, and what the product owner first asked is in it."""
    return fc_crew.scratch_dir(proj, name) / "brief.first.md"

def _feature(proj):
    try:
        got = json.loads((Path(proj) / "linear.json").read_text())
    except (OSError, ValueError):
        return None
    return got.get("feature") if isinstance(got, dict) else None

def restart_brief(proj, prompt=None):
    """The brief of a team lead that takes over from another: its state is in files, read in order, and the story prompt (if any) comes last."""
    proj = Path(proj)
    slug, wt, name = proj.name, fc_herdr.project_worktree(proj), lead_name(proj)
    handoff, first = fc_crew.handoff_path(proj, name), first_brief_path(proj, name)
    feature = _feature(proj)
    return (f"You are the team lead of project {slug} in {wt}{f', building feature {feature}' if feature else ''}, started fresh in place of the team lead before you: "
            "compose starts a new one at each story boundary so no one context carries every story. Your name is the same, so teammates and the engineering manager "
            "keep reporting to you and prompting you as before.\n"
            "What the one before you knew is in files, not in a conversation. Read, in this order:\n"
            f"1. Your handoff {handoff}: the open threads, holds, pending go's and live teammates it wrote down for you."
            f"{'' if handoff.exists() else ' It does not exist: rebuild all of that from 2.'}\n"
            f"2. The project's state: `compose status --repo {wt} --project {slug}`, `compose watch --repo {wt} --project {slug} --now`, "
            f"`compose crew list --repo {wt} --project {slug}`, the feature and its stories in Linear (their decisions and open questions), and results/. "
            "Where the handoff and this state disagree, the state wins.\n"
            f"3. The first brief of this project's team lead, {first}{'' if first.exists() else ' (not kept)'}: a story prompt in it is history, "
            "that story is done unless the state says otherwise.\n"
            f"Then read {LEAD_READS}, and pick up from 0r, then 0e. Run what you were handed, and nothing the handoff does not hand you.\n"
            f"Keep the handoff current ({handoff}) and rewrite it right before you report `done`.\n"
            + (prompt.rstrip() + "\n" if prompt else "No new job comes with this brief: continue what the handoff says, and wait for a prompt where it says nothing.\n"))

def gaps(proj, agents):
    """(whether the team lead is mid-turn, why it still cannot be replaced) now. Mid-turn is never overridden; the reasons are work
    in flight, an unreported question, or a handoff that would not carry a fresh lead, and `crew restart --force` overrides those."""
    proj, name = Path(proj), lead_name(proj)
    c = fc_crew.crew_record(proj, name)
    mine = next((ag for ag in agents if c and ag.get("name") == c.get("agent", c["name"]) and ag.get("workspace_id") == c.get("space")), {})
    reports = fc_crew.crew_reports(proj, name)
    last = reports[-1] if reports else {}
    why = []
    if last.get("state") != "done":
        why.append(f"its last report is {last.get('state', 'nothing')}, not done" + (f" ({last.get('message', '')[:80]})" if last.get("state") in ("needs-user", "blocked") else ""))
    if mine.get("agent_status") == "blocked":
        why.append("it waits at a prompt")
    wt = fc_herdr.project_worktree(proj)
    for w in fc_update.live_on(proj, wt, ("run", "resume", "verify")):
        why.append(f"a {w['kind']} is running (pid {w['pid']})")
    if not fc_update.live_on(proj, wt, ("run", "resume", "verify")) and (fc_tasks.run_alive(proj) or fc_tasks.fixing(proj)):
        why.append("a run or a verify fix round is going")
    live = []
    for f in sorted(fc_crew.crew_dir(proj).glob("*.json")):
        t = json.loads(f.read_text())
        if t["name"] == name or t.get("closed"):
            continue
        done = (fc_crew.crew_reports(proj, t["name"]) or [{}])[-1].get("state") == "done"
        if not done and not fc_fleet.tab_closed(t, agents):
            live.append(t["name"])
    if live:
        why.append(f"teammates are live: {', '.join(live)}")
    if gap := fc_crew.handoff_gap(proj, name):
        why.append(f"{name} {gap}")
    return mine.get("agent_status") == "working", why

def verdict(proj):
    """What a story handed to this project's live team lead does with it, as (how, why): "fresh" (a boundary: replace the lead), "wait" (it is mid-turn:
    the boundary comes when the turn ends) or "keep" (hand the story to the same lead; why, when not empty, says what stands in the way). herdr
    not answering its agent list, or no lead in it, is a "keep" with no why: the caller's own live check decides then."""
    listed = fc_fleet.agent_list()
    c = fc_crew.crew_record(proj, lead_name(proj))
    agents = listed.get("agents") or [] if isinstance(listed, dict) else None
    if agents is None or not c or fc_fleet.tab_closed(c, agents):
        return "keep", ""
    midturn, why = gaps(proj, agents)
    if midturn:
        return "wait", f"{lead_name(proj)} is mid-turn"
    return ("keep", "; ".join(why)) if why else ("fresh", "")

def _gone(name, space):
    """Whether herdr's agent list no longer holds the closed team lead's name, waiting up to GONE_SECONDS for it to go."""
    end = time.time() + GONE_SECONDS
    while True:
        got = fc_fleet.agent_list()
        if isinstance(got, dict) and not any(ag.get("name") == name and ag.get("workspace_id") == space for ag in got.get("agents") or []):
            return True
        if time.time() >= end:
            return False
        time.sleep(1)

def restart(a):
    """`crew restart --role orchestrator`: close the team lead (when its tab is still open) and start a fresh one under its name, briefed to read
    the handoff. Waits for the end of its turn rather than cut it; refuses while work is in flight or the handoff is stale, unless --force."""
    proj = fc_core.project_dir(a)
    if (a.role or "").strip().lower() != "orchestrator":
        sys.exit(f"usage: compose crew restart --project {proj.name} --role orchestrator [--brief \"<job>\" | --brief -] [--force]  (only the team lead restarts: its state is in its handoff)")
    if not fc_fleet.inside():
        sys.exit("team lead sessions live in the panes of a terminal host; there is no session to restart here")
    fc_fleet.manager_claim(proj, getattr(a, "takeover", False))
    name = lead_name(proj)
    c = fc_crew.crew_record(proj, name)
    listed = fc_fleet.agent_list()
    if listed is None:
        sys.exit("the terminal host did not answer its agent list; nothing was restarted")
    agents = listed.get("agents") or []
    if not c:
        sys.exit(f"no team lead {name} was ever started; start one with: compose crew start --project {proj.name} --role orchestrator --title orchestrator --brief -")
    gone = fc_fleet.tab_closed(c, agents)  # a lead that reported done has its tab closed: it is replaced all the same, there is just no tab to close
    midturn, why = gaps(proj, agents)
    if midturn:
        sys.exit(f"{name} is mid-turn; restarting it now would cut off what it is doing, with --force too. Wait for its turn to end (`compose crew read --project {proj.name} --role orchestrator --lines 40`), then run this again")
    if why and not a.force:
        sys.exit(f"{name} was not restarted: " + "; ".join(why) + f". Wait for the story boundary, or pass --force to restart it anyway "
                 f"(the fresh one starts from the handoff and the project's state)")
    brief = sys.stdin.read() if a.brief == "-" else a.brief
    text = restart_brief(proj, brief)
    first = first_brief_path(proj, name)
    brief_file = fc_crew.crew_dir(proj) / f"{name}.brief.md"
    if not first.exists() and brief_file.exists():
        first.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(brief_file, first)
    if not gone:
        fc_fleet.close_teammate(c)
    fc_crew.crew_closed(proj, name, "crew restart" + (" --force" if why else ""))
    if not _gone(c.get("agent", name), c.get("space")):
        sys.exit(f"{name}'s tab is closed but the host still lists it; run `compose crew start --project {proj.name} --role orchestrator --title orchestrator --brief -` once it is gone")
    fresh = argparse.Namespace(**{**vars(a), "action": "start", "role": "orchestrator", "title": c.get("title") or "orchestrator", "brief": text,
                                  "model": getattr(a, "model", None) or (c["model"] if c.get("model_from") == "--model" else None)})
    try:
        fc_crew.cmd_crew(fresh)
    except SystemExit as e:
        sys.exit(f"{name} was closed but its fresh replacement did not start: {e}\nStart it with: compose crew start --project {proj.name} --role orchestrator --title orchestrator --brief -")
    fc_crew.write_report(proj, name, "working", f"restarted fresh, from its handoff {fc_crew.handoff_path(proj, name)}")
    print(f"team lead {name} restarted fresh; it reads {fc_crew.handoff_path(proj, name)}")

def misses():
    """How many calls to the host failed or timed out so far in this process (0 for a host that cannot say): a lookup that found nothing while this grew may only have gone unanswered."""
    return getattr(fc_fleet.backend(), "MISSED", [0])[0]

def steer(a):
    """`crew prompt`: type a prompt into a teammate (`--role`, or any live agent of the host by `--agent`: an implementer, a test writer)
    as the team lead or product owner would, whichever host it runs in; `crew read`: print the last `--lines` lines of its pane;
    `crew keys`: press keys in it (`esc` to stop its turn). All exit 1 naming the host's refusal, so a session never has to know
    which host's CLI steers its teammates."""
    proj = fc_core.project_dir(a)
    if not a.role and not getattr(a, "agent", None):
        sys.exit(f"usage: compose crew {a.action} --project {proj.name} (--role <role> | --agent <name>)" + {"prompt": " \"<text>\"", "keys": " esc"}.get(a.action, ""))
    target = getattr(a, "agent", None)
    if not target:
        c = fc_crew.crew_record(proj, fc_herdr.agent_ref(proj.name, a.role))
        target = (c or {}).get("agent") or fc_herdr.agent_ref(proj.name, a.role)
    if a.action == "read":
        missed = misses()
        text = fc_fleet.read(target, lines=getattr(a, "lines", None) or 60)
        if not text.strip():  # never a bare empty line with exit 0: say which of the three it is
            live = fc_fleet.agent(target)
            if not live and misses() > missed:  # the host did not answer (a busy machine): that is not "no such agent" (#612)
                sys.exit(f"the host did not answer while looking for {target}: try again")
            sys.exit(f"no live agent {target}" if not live else f"{target} is live but its pane could not be read, or shows nothing")
        print(text)
        return
    if a.action == "keys":
        keys = (a.text or "").split()
        if not keys:
            sys.exit("crew keys needs the keys to press, e.g. esc")
        if not fc_fleet.send_keys(target, *keys):
            sys.exit(f"{target} did not take the keys: " + ("the host refused them (keys are names such as esc or enter; type a message with `crew prompt`)" if fc_fleet.agent(target) else "no live agent of that name"))
        print(f"pressed {' '.join(keys)} in {target}")
        return
    text = sys.stdin.read() if a.text == "-" else a.text
    if not (text or "").strip():
        sys.exit("crew prompt needs the text to send (or - with it on stdin)")
    _, err = fc_fleet.prompt(target, text, force=getattr(a, "force", False), confirm=True)
    if err:
        sys.exit(f"{target} did not take the prompt: {err}" + (f" (it waits at a dialog: {fc_fleet.dialog(target)}; answer it with `compose crew keys --project {proj.name} --agent {target} <keys>`, "
                                                                f"see it with `compose crew read --project {proj.name} --agent {target}`; where the pane shows no dialog, --force types the prompt anyway in Rex)" if err == "agent_blocked" else f" (no turn started after the text and Enter, so it may sit unsent in the box: look with `compose crew read --project {proj.name} --agent {target}`)" if err == "agent_prompt_stalled" else ""))
    print(f"prompted {target}")

def cmd_crew(a):
    """compose crew: `restart`, `prompt`, `read` and `keys` here, every other action in fc_crew."""
    if a.action in ("prompt", "read", "keys"):
        return steer(a)
    if a.action == "restart":
        return restart(a)
    fc_crew.cmd_crew(a)
    if a.action == "stop" and a.force and (a.role or "").strip().lower() == "orchestrator":  # forced: the product owner said stop, so what the lead started stops with it
        fc_update.end_verifies(fc_core.project_dir(a), a.repo)
