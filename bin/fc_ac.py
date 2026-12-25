"""The trace from a story's acceptance criteria to its tasks (#555): a task's compose block says `covers: AC1, AC3`, the story numbers its
criteria, and spec-check, `compose tasks` and the roll-up read the same map. A criterion no task names is a gap, so a story is never built
or rolled up with a scenario nobody cut a task for."""
import json, re
import fc_core, fc_tasks

ROLLED = ("In Review", "Done")
STORE = "story_acceptance.json"  # results/: verify's verdict on each story's own criteria at the tip it judged (fc_accept.story_acceptance)
PROOF = "proof.json"  # results/: the criteria without a proof at the stack top (fc_proof.refresh, which ranks above this module)

def numbered(desc):
    """[(n, criterion)] of a story's `## Acceptance criteria`: n is the number of its own `AC<n>` label, else its place in the list."""
    return [(int(m.group(1)) if (m := re.match(r"(?:[*_]+)?AC[ \t]?(\d+)", text)) else at, text) for at, text in enumerate(fc_tasks.parse_criteria(desc), 1)]

def trace(desc, children):
    """(criteria, tasks): the story's numbered criteria and {task id: set of AC numbers its `covers:` names, None when its block has no `covers:`}
    for each description in `children` that carries a compose block (the first block, as every reader takes it). A hand task has no block."""
    tasks = {}
    for d in children:
        if (blocks := fc_tasks.task_blocks(d)):
            meta = fc_tasks.block_meta(blocks[0])
            tasks[meta.get("id", "?")] = {int(n) for n in re.findall(r"\d+", meta["covers"])} if "covers" in meta else None
    return numbered(desc), tasks

def checked(tasks):
    """Whether any task names its criteria: a story whose tasks all predate `covers:` is not traced, and only spec-check says so."""
    return any(v is not None for v in tasks.values())

def gaps(desc, children):
    """The spec-check lines for one story: its criteria no task names, and a `covers:` that names one the story has not. [] with no criteria or no task."""
    acs, tasks = trace(desc, children)
    if not acs or not tasks:
        return []
    if not checked(tasks):
        return [f"no task names the criteria it covers: add `covers: {', '.join(f'AC{n}' for n, _ in acs)}` (the ones it builds) to each task's compose block"]
    named = {n for v in tasks.values() for n in v or ()}
    have = {n for n, _ in acs}
    return ([f"AC{n} has no task ({text[:70]}): name it in the `covers:` of the task that builds it, or cut a task for it" for n, text in acs if n not in named]
            + [f"task {tid} `covers:` AC{n}, which the story does not have" for tid, v in tasks.items() for n in sorted((v or set()) - have)])

def read(path):
    """The JSON object in `path`, {} when it is missing or damaged."""
    try:
        found = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}

def acceptance(proj):
    """What verify's story acceptance last wrote, {} when it never judged this project."""
    return read(proj / "results" / STORE)

def dismissed(proj):
    """The ids the team lead dismissed (fc_review.dismissed_file, which ranks above this module), also after the last verify."""
    try:
        return {d["id"] for d in json.loads((proj / "dismissed.json").read_text()) if d.get("reason")}
    except (OSError, ValueError, TypeError, KeyError):
        return set()

def unproven(proj, sid, named):
    """[(AC label, why)] for story `sid`: its rows in results/proof.json when fc_proof judged it, trusted as they are (the file is refreshed before
    a roll-up). For any other story (no labels, nothing built, no such file): each criterion some task names that verify's story acceptance did not prove at the tip it judged. It holds on
    a NOT_MET the confirm call confirmed, on a criterion the judge did not answer, and on UNCLEAR only when the gate is on (`acceptance_gate`, as for a
    task's criteria); a row that is MET, proven by a test or dismissed (also after that verify) does not. A criterion with no row at all was not judged
    (the story or its tasks changed since). [] when verify never judged the story: a story built before this is not stranded."""
    judged = read(proj / "results" / PROOF).get("stories") or {}
    if sid in judged:
        return [(ac, why) for ac, why in judged[sid]]
    data = acceptance(proj)
    rows = ((data.get("stories") or {}).get(sid) or {}).get("rows")
    if rows is None:
        return []
    waived = dismissed(proj)
    out, tip = [], str(data.get("commit") or "")[:7] + (f" of {data['branch']}" if data.get("branch") else "")  # the stack top verify stood on, not the layer branch that is submitted
    for r in rows:
        if r.get("choice") == "MET" or r.get("skipped") or r.get("proven_by") or r.get("dismissed") or r.get("id") in waived:
            continue
        if r.get("confirmed"):
            out.append((r["ac"], f"not met at the verified tip {tip} ({str(r.get('evidence') or '')[:80].strip()})"))
        elif r.get("judge_error") or r.get("unjudged") or r.get("choice") is None:
            out.append((r["ac"], f"not judged at the verified tip {tip}: verify again"))
        elif data.get("gate"):
            out.append((r["ac"], f"unproven at the verified tip {tip} (UNCLEAR): prove it with a test or dismiss it"))
    out += [(n, f"has no verdict at the verified tip {tip}: verify again") for n in sorted(named - {r["ac"] for r in rows})]
    return [(f"AC{n}", why) for n, why in sorted(out)]

def hold(issue, target, proj=None):
    """`target`, the state the table gives a story, unless it is In Review or Done while a criterion of the story is named by no task or, with a `proj`,
    was not proven by verify's story acceptance (`unproven`): then In Progress, and one line names the criterion. A story whose tasks name no criteria
    at all (made before `covers:`) is not held, and neither is an issue with no task."""
    if target not in ROLLED:
        return target
    kids = [c.get("description") or "" for c in issue["children"]["nodes"] if c["state"].get("type") != "canceled"]
    acs, tasks = trace(issue.get("description"), kids)
    named = {n for v in tasks.values() for n in v or ()}
    lost = [f"AC{n}" for n, _ in acs if n not in named]
    if not checked(tasks):
        return target
    if lost:
        fc_core.say(f"linear {issue['identifier']}: stays In Progress, {', '.join(lost)} has no task (name it in a task's `covers:`)")
        return "In Progress"
    if proj and (bad := unproven(proj, issue["identifier"], {n for n, _ in acs} & named)):
        fc_core.say(f"linear {issue['identifier']}: stays In Progress, " + "; ".join(f"{ac} {why}" for ac, why in bad))
        return "In Progress"
    return target

def stories(issues):
    """[(story id, story, descriptions of its tasks)] of the stored {linear id: issue}: each open story that has criteria and at least one task with a compose block."""
    out = []
    for sid, s in issues.items():
        if (s.get("status") or "").lower() in fc_tasks.CANCELED or fc_tasks.TASK_BLOCK.search(s.get("description") or "") or not fc_tasks.parse_criteria(s.get("description") or ""):
            continue
        kids = [k.get("description") or "" for k in issues.values() if k.get("parentId") == sid and (k.get("status") or "").lower() not in fc_tasks.CANCELED]
        if trace(s["description"], kids)[1]:
            out.append((sid, s, kids))
    return out

def print_map(issues, proof):
    """The AC-to-task map of `compose tasks`: per story, each criterion and the tasks that name it, then its labels as `proof(description)`
    says them, then a WARNING for each gap. `issues` is the stored {linear id: issue} of the feature."""
    out, bad = [], []
    for sid, s, kids in stories(issues):
        acs, tasks = trace(s["description"], kids)
        for n, text in acs:
            who = [t for t, v in tasks.items() if n in (v or ())]
            out.append(f"    {sid} AC{n} <- {', '.join(sorted(who)) or 'NO TASK'}: {text[:60]}")
        out.append(f"    {sid} proof {proof(s['description'])}")
        bad += [f"    {sid}: {g}" for g in gaps(s["description"], kids)]
    if out:
        print("\n  acceptance criteria to tasks (a task names its criteria with `covers: AC1, AC3`):\n" + "\n".join(out))
    if bad:
        print("\n  WARNING a story's criterion is named by no task (`spec-check` fails it):\n" + "\n".join(bad))
