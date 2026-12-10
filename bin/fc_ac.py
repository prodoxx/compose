"""The trace from a story's acceptance criteria to its tasks (#555): a task's compose block says `covers: AC1, AC3`, the story numbers its
criteria, and spec-check, `compose tasks` and the roll-up read the same map. A criterion no task names is a gap, so a story is never built
or rolled up with a scenario nobody cut a task for."""
import re
import fc_core, fc_tasks

ROLLED = ("In Review", "Done")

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

def hold(issue, target):
    """`target`, the state the table gives a story, unless it is In Review or Done while a criterion of the story is named by no task: then In Progress,
    and one line names the criterion. A story whose tasks name no criteria at all (made before `covers:`) is not held, and neither is an issue with no task."""
    if target not in ROLLED:
        return target
    kids = [c.get("description") or "" for c in issue["children"]["nodes"] if c["state"].get("type") != "canceled"]
    acs, tasks = trace(issue.get("description"), kids)
    named = {n for v in tasks.values() for n in v or ()}
    lost = [f"AC{n}" for n, _ in acs if n not in named]
    if not checked(tasks) or not lost:
        return target
    fc_core.say(f"linear {issue['identifier']}: stays In Progress, {', '.join(lost)} has no task (name it in a task's `covers:`)")
    return "In Progress"

def print_map(issues):
    """The AC-to-task map of `compose tasks`: per story, each criterion and the tasks that name it, then a WARNING for each gap. `issues` is the stored
    {linear id: issue} of the feature."""
    out, bad = [], []
    for sid, s in issues.items():
        if (s.get("status") or "").lower() in fc_tasks.CANCELED or fc_tasks.TASK_BLOCK.search(s.get("description") or "") or not fc_tasks.parse_criteria(s.get("description") or ""):
            continue
        kids = [k.get("description") or "" for k in issues.values() if k.get("parentId") == sid and (k.get("status") or "").lower() not in fc_tasks.CANCELED]
        acs, tasks = trace(s["description"], kids)
        if not tasks:
            continue
        for n, text in acs:
            who = [t for t, v in tasks.items() if n in (v or ())]
            out.append(f"    {sid} AC{n} <- {', '.join(sorted(who)) or 'NO TASK'}: {text[:60]}")
        bad += [f"    {sid}: {g}" for g in gaps(s["description"], kids)]
    if out:
        print("\n  acceptance criteria to tasks (a task names its criteria with `covers: AC1, AC3`):\n" + "\n".join(out))
    if bad:
        print("\n  WARNING a story's criterion is named by no task (`spec-check` fails it):\n" + "\n".join(bad))
