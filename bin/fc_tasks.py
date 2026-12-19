import json, os, re, sys, threading, time
from pathlib import Path
import fc_core, fc_config, fc_labels, fc_standing, fc_states, fc_tiers


# ---------- tasks ----------

# Linear is the record humans and agents share. `compose sync` reads the feature and its tasks from Linear with the workspace
# key, or they are piped in with --stdin, and it keeps them in the git-ignored results/tasks.json.
# A task is any issue under the feature (directly or under a story) whose description ends with this block:
#   ```compose
#   id: 001
#   files: server/graph/validate.go
#   protected: server/graph/validate_test.go
#   test: cd server && go test ./graph/ -run TestValidateAnswers
#   ```
# Everything above the block is the implementer's brief. `after` is Linear's own "blocked by" between the feature's tasks;
# any other blocker is `waits_on` while it is not finished, and holds the task back without stacking it.
REPO_HOLD = "its repo (no repo: on the task)"  # a `waits_on` entry that holds a task naming no repo in a project whose tasks name repos

def no_blocker(entry):
    """Whether a `waits_on` entry holds the task without naming a blocker: the route hold `run` adds, or REPO_HOLD. Every reader that
    takes an entry's first word for a blocker id skips these."""
    return entry.startswith(("the route (", REPO_HOLD))

TASK_BLOCK = re.compile(r"\n*```compose[ \t]*\n(.*?)\n```[ \t]*\n*", re.S)
SYNC_SHAPE = ('{"feature": {"id", "title", "description", "parentId"}, "issues": [{"id", "title", "description", "status", "statusType", "parentId", "labels", '
              '"blockedBy": ["<issue id>" or {"id", "status", "statusType", "labels"}]}]}'
              ": every issue under the feature, its stories' children included, and under the linear.json `design_epic` when it names one")
WORKFLOWS = ("test-first", "implement-then-test", "fix-then-regression-test", "check-only")
DEPTHS = ("FAST", "STANDARD", "DEEP")

def task_blocks(desc):
    """The text inside each `compose` block of an issue description, in the order they sit. A task has one: the first is the one every
    reader takes (`task_from_issue`, `compose tasks`, `run`, `spec-check`) and the rest are ignored."""
    return [m.group(1) for m in TASK_BLOCK.finditer(desc or "")]

def block_meta(block):
    """The `key: value` lines of a compose block's text as {key: value}, each stripped; a line with no colon is no key. The one parse of
    a block every reader shares: `task_from_issue`, which then checks it, and the readers that must not stop on a malformed task."""
    return {k.strip(): v.strip() for k, v in (l.split(":", 1) for l in (block or "").splitlines() if ":" in l)}

def extra_blocks(desc):
    """The sentence that says an issue holds more than one `compose` block, the ids they carry and which one is read; "" for none or one."""
    blocks = task_blocks(desc)
    if len(blocks) < 2:
        return ""
    ids = [m.group(1) if (m := re.search(r"(?m)^id:[ \t]*(\S+)", b)) else "-" for b in blocks]
    return f"{len(blocks)} `compose` blocks (ids {', '.join(ids)}): a task has one, and only the first (id {ids[0]}) is read by `compose tasks`, `run` and `spec-check`; the others are ignored"

def route_span(desc):
    """Where the `## Route` section of an issue description sits, as (start, end) character offsets from its heading to the end of its last
    non-blank line before the next `## ` heading or the compose fence; None when there is none. Offsets, not text, so a write splices the
    section where it is and never finds the same words earlier in the body."""
    lines, at, start, end = desc.splitlines(keepends=True), 0, None, None
    for line in lines:
        text = line.rstrip("\r\n")
        if start is None:
            if text == "## Route":
                start, end = at, at + len(text)
        elif text.startswith("## ") or text.startswith("```compose"):
            break
        elif text.strip():
            end = at + len(text)
        at += len(line)
    return None if start is None else (start, end)

def route_text(desc):
    """The `## Route` section of an issue description, from its heading to the next `## ` heading or the compose fence; "" when there is none."""
    span = route_span(desc)
    return desc[span[0]:span[1]] if span else ""

def task_from_issue(issue):
    """A task meta (with its brief under "body") from a Linear issue whose description carries the compose block, else None."""
    desc = issue.get("description") or ""
    m = TASK_BLOCK.search(desc)
    if not m:
        return None
    span = route_span(desc)
    body_desc = desc[:span[0]] + re.sub(r"^\s+", "", desc[span[1]:]) if span else desc
    meta = block_meta(m.group(1))
    if "id" not in meta or "test" not in meta:
        sys.exit(f"{issue['id']}: its compose block needs id and test")
    for key in ("delete", "files", "protected", "reads", "nodes", "figma_nodes"):
        meta[key] = [f.strip() for f in meta.get(key, "").split(",") if f.strip()]
    if "figma" in meta:  # a design task's own file, a key or a url; else the project's stored key
        meta["figma"] = fc_core.figma_key(meta["figma"]) or sys.exit(f"{issue['id']}: figma is not a Figma file url or key: {meta['figma']}")
    if "route" in meta and meta["route"] not in WORKFLOWS:
        sys.exit(f"{issue['id']}: route must be test-first, implement-then-test, fix-then-regression-test or check-only, not {meta['route']}")
    if "tier" in meta and meta["tier"] not in fc_tiers.PINS:
        sys.exit(f"{issue['id']}: tier must be cheap, standard, frontier or no-frontier, not {meta['tier']}")
    meta.setdefault("kind", "code")
    meta.setdefault("repo", "")  # the repo the task's code lands in, `<owner>/<name>`; "" when the block names none
    if "model" not in meta:
        meta["model_auto"] = True
    meta.setdefault("model", fc_config.DEFAULT_MODEL)
    meta.update({"title": issue.get("title", ""), "linear": issue["id"], "linear_state": issue.get("status", ""),
                 "blocked_by": [b if isinstance(b, dict) else {"id": b} for b in issue.get("blockedBy") or []],  # MCP gives {id, title}
                 "body": re.sub(r"(?m)^## Evidence[ \t]*$[\s\S]*?(?=\n## |\Z)", "", TASK_BLOCK.sub("\n", body_desc)).strip()})
    return meta

def hand_task(issue):
    """An issue labelled Task that carries no compose block: work done by hand (a lowfi flow in Frame0), never dispatched."""
    return not TASK_BLOCK.search(issue.get("description") or "") and any(l.lower() == "task" for l in issue.get("labels") or ())

def qa_missing(issues, qa, types=None):
    """The `issues` that need no manual QA and lack the team's Skip QA label `qa` (None: the team keeps none, so nothing): a
    compose task (its compose block) or an issue with an always label (fc_labels.always_skips), so one made before the team
    kept the label, or by hand, gets it when compose next reads it. A canceled one is left as it is."""
    labels = lambda c: (c.get("labels") or {}).get("nodes") or []
    skips = lambda c: TASK_BLOCK.search(c.get("description") or "") or fc_labels.always_skips(labels(c), types)
    return [c for c in issues if qa and ((c.get("state") or {}).get("name") or "").lower() not in CANCELED
            and qa["id"] not in {l["id"] for l in labels(c)} and skips(c)]

def sync_tasks(proj, data, repo=None, several=False):
    """Store the feature and its tasks, as the team lead read them from Linear, in results/tasks.json. Returns the tasks. With `repo`
    (this repo's `<owner>/<name>`), a task whose block names another repo is no task here: it is kept under "elsewhere", and a task it
    blocks waits on it instead of stacking on it. A task naming no repo stays, so spec-check can fail it, and once any task names a repo,
    or `several` (the project's list held more than one repo when this checkout last read it), one that is not Done waits on REPO_HOLD:
    its repo is unknown, and a task never runs in a guessed one."""
    link = proj / "linear.json"
    feature = json.loads(link.read_text()).get("feature") if link.exists() else None
    if not feature:
        sys.exit(f'{link}: needs {{"feature": "<issue id, e.g. ENG-123>"}}, the Linear feature this project builds')
    if not isinstance(data, dict) or not isinstance(data.get("feature"), dict) or not isinstance(data.get("issues"), list):
        sys.exit(f"sync reads JSON on stdin shaped {SYNC_SHAPE}")
    if data["feature"].get("id") != feature:
        sys.exit(f"sync got feature {data['feature'].get('id')!r}, but {link} says {feature!r}")
    linked = json.loads(link.read_text())
    data = piped(data)  # a payload read from Linear by hand names each state as the team does: here it takes compose's name, as a read by the CLI already has
    stories, design_epic = set(linked.get("stories") or []), linked.get("design_epic")
    if stories:  # a project scoped to stories sees those stories and their children, nothing else under the feature; the design epic's issues stay
        missing = [i["id"] for i in data["issues"] if i["id"] not in stories and "parentId" not in i]
        if missing:
            sys.exit(f"{link} scopes this project to stories, so sync needs each issue's parentId (the `parentId` field of each issue): "
                     f"missing on {', '.join(missing)}")
        parents = {i["id"]: i.get("parentId") for i in data["issues"]}
        def in_design_epic(i):
            while i and i != design_epic:
                i = parents.get(i)
            return bool(design_epic and i)
        data = {**data, "issues": [i for i in data["issues"] if i["id"] in stories or i.get("parentId") in stories or in_design_epic(i["id"])]}
    # A canceled issue is no task even with its block still on: a re-plan or an undo canceled it, and it must not run or stack.
    tasks = [t for t in (task_from_issue(i) for i in data["issues"] if (i.get("status") or "").lower() not in CANCELED) if t]
    ids = [t["id"] for t in tasks]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        sys.exit(f"{feature}: task ids used twice: {', '.join(dupes)}")  # over every repo's tasks: an id is unique across the Linear project
    def here(t):
        return not repo or not t["repo"] or t["repo"].casefold() == repo.casefold()
    aside = sorted(({"linear": t["linear"], "id": t["id"], "repo": t["repo"], "title": t["title"], "status": t["linear_state"]}
                    for t in tasks if not here(t)), key=lambda t: t["id"])
    named = any(t["repo"] for t in tasks)
    tasks = [t for t in tasks if here(t)]
    by_issue = {t["linear"]: t["id"] for t in tasks}
    states = {i["id"]: i.get("status") for i in data["issues"]}
    for t in tasks:  # a blocker outside this feature's tasks does not stack: it holds the task back until it is finished
        blockers = [dict(b, status=b.get("status") or states.get(b["id"])) for b in t.pop("blocked_by")]
        t["after"] = ",".join(sorted(by_issue[b["id"]] for b in blockers if b["id"] in by_issue))
        t["waits_on"] = [f"{b['id']} ({b['status'] or 'state unknown'})" for b in blockers
                         if b["id"] not in by_issue and not blocker_finished(b["status"], b.get("labels") or ())]
        if repo and (named or several) and not t["repo"] and not linear_done(t):
            t["waits_on"].append(REPO_HOLD)
    tasks.sort(key=lambda t: t["id"])
    (proj / "results").mkdir(exist_ok=True)
    f = data["feature"]
    issues = {i["id"]: {"title": i.get("title", ""), "description": i.get("description") or "", "status": i.get("status") or "",
                        "blockedBy": sorted(b["id"] if isinstance(b, dict) else b for b in i.get("blockedBy") or []),
                        **({"parentId": i["parentId"]} if i.get("parentId") else {}), **({"labels": i["labels"]} if i.get("labels") else {})}
              for i in data["issues"]}  # whole, stories too: a change of course snapshots them and undo puts them back
    fc_core.atomic_write((proj / "results" / "tasks.json"), json.dumps({"synced_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "feature": {"id": f["id"], "title": f.get("title", ""), "description": f.get("description") or "",
                    **({"parentId": f["parentId"]} if f.get("parentId") else {})}, "tasks": tasks,
        "elsewhere": aside, "issues": issues}, indent=2))
    if any((proj / "tasks").glob("*.md")):
        fc_core.say(f"note: {proj / 'tasks'} still has task files; they are ignored, Linear is the record. Delete them.")
    return tasks


def linear_cache(proj):
    path = proj / "results" / "tasks.json"
    return json.loads(path.read_text()) if path.exists() else {"feature": {}, "tasks": []}

def elsewhere(proj):
    """The tasks of this feature that the last sync set aside as another repo's: [{"linear", "id", "repo", "title", "status"}], by id."""
    return linear_cache(proj).get("elsewhere") or []

_cache_lock = threading.Lock()

def set_cached_state(proj, tid, state):
    """Record in the stored tasks that Linear now holds task `tid` in `state`, before the next sync would say so. Returns the
    state it held, else None when the task is not stored."""
    path = proj / "results" / "tasks.json"
    with _cache_lock:  # parallel builder starts each read and write the whole file
        cache = linear_cache(proj)
        meta = next((m for m in cache["tasks"] if m["id"] == tid), None)
        if not meta:
            return None
        before, meta["linear_state"] = meta.get("linear_state"), state
        if meta.get("linear") in cache.get("issues", {}):
            cache["issues"][meta["linear"]]["status"] = state
        fc_core.atomic_write(path, json.dumps(cache, indent=2))
    return before

def set_cached_description(proj, issue, text):
    """Record in the stored tasks that Linear now holds `text` as the issue's description (a route just written into it)."""
    path = proj / "results" / "tasks.json"
    with _cache_lock:  # a sweep on threads records one task's route beside another's: each reads and writes the whole file
        cache = json.loads(path.read_text())
        if (cache.get("feature") or {}).get("id") == issue:  # the feature is kept apart from its stories and tasks
            cache["feature"]["description"] = text
        if issue in cache.get("issues", {}) or (cache.get("feature") or {}).get("id") != issue:
            cache["issues"][issue]["description"] = text
        fc_core.atomic_write(path, json.dumps(cache, indent=2))

def load_tasks(proj, required=False, hint=""):
    """The tasks as the team lead last synced them from Linear. Commands that act on tasks require a sync."""
    if required and not (proj / "results" / "tasks.json").exists():
        sys.exit(f"no tasks synced for {proj.name}: read the feature and its tasks from Linear and pipe them to "
                 f"`compose sync --project {proj.name}` (JSON {SYNC_SHAPE}){hint}")
    return linear_cache(proj)["tasks"]

def blocker_finished(status, labels=()):
    """A blocker no longer holds back what it blocks: Done or Canceled, or In Review carrying the Design label."""
    s = (status or "").lower()
    return s in ("done", *CANCELED) or (s == "in review" and any(l.lower() == "design" for l in labels))

def wait_releases(proj):
    """{task id: {"blockers": [ids], "reason", "at"}}: the outside blockers the team lead started a task ahead of on purpose
    (`compose hold --release <task> --reason`), kept in results/wait-releases.json while the blocked-by link stays in Linear."""
    try:
        return json.loads((proj / "results" / "wait-releases.json").read_text())
    except (OSError, ValueError):
        return {}

def waiting(tasks, released=(), freed=None):
    """{task id: {"reason"}} for each task a blocker outside the feature's tasks holds back, as of the last sync. `released`: blocker
    ids git shows are in the trunk already (fc_blockers.released), which hold nothing; `freed`: wait_releases, the ones a task was released from."""
    freed = freed or {}
    out = {m["id"]: [w for w in m.get("waits_on") or [] if no_blocker(w)
                     or w.split()[0] not in released and w.split()[0] not in (freed.get(m["id"]) or {}).get("blockers", ())] for m in tasks}
    return {tid: {"reason": "waits on " + ", ".join(w)} for tid, w in out.items() if w}

def linear_done(meta):
    """Linear says the task is Done: its work is on trunk, whatever this project's own files say."""
    return (meta.get("linear_state") or "").lower() == "done"

def code_tasks(tasks):
    """The tasks that change code: a design task never clones, stacks, or is judged from files."""
    return [t for t in tasks if t.get("kind") != "design"]

def built(proj, meta):
    """Whether the task was built: a design task has nothing to build, a task Done on Linear is on trunk, else its result says it ran
    (any status but `held` and `blocked_by_...`; a held or never-dispatched task has no branch in the stack, so nothing to judge)."""
    status = result_status(proj, meta["id"])
    return meta.get("kind") == "design" or linear_done(meta) or (status is not None and status != "held" and not status.startswith("blocked"))

def built_tasks(proj, tasks=None):
    """What verify judges, fixes and tests: `tasks` (else the synced ones) without the code tasks that were never built."""
    return [t for t in (load_tasks(proj) if tasks is None else tasks) if built(proj, t)]

def runnable(tasks):
    """The code tasks an implementer builds: a `kind: hand` task is built by hand on its own branch, so it is stacked and verified but never dispatched."""
    return [t for t in code_tasks(tasks) if t.get("kind") != "hand"]


def result_status(proj, tid):
    """The status in the task's result file, None when it has none or cannot be read."""
    try:
        return json.loads((proj / "results" / f"{tid}.json").read_text()).get("status")
    except (OSError, ValueError, AttributeError):
        return None

FINISHED = ("passed", "hand_done")  # a layer whose branch is the record: a run keeps it unless told to --redo

def task_finished(proj, meta, redo=False, since=None):
    """Why a task needs no more work, or None: the one rule `run`, `resume`, and `testcrews` share. Done or Canceled on Linear,
    always; else, unless --redo, a passed result (its branch kept, or gone because it landed, which `status` reads as merged) or
    a hand_done one (finished by hand, wherever its commits are: it needs no branch and never moves Linear again).
    With --redo, `since` (epoch seconds) is when the redo run started: a result written after it is that run's own and stands,
    an older one describes a branch the redo set aside."""
    if meta.get("linear_state") in ("Done", "Canceled"):
        return f"its state is {meta['linear_state']}"
    f = proj / "results" / f"{meta['id']}.json"
    status = json.loads(f.read_text()).get("status") if f.exists() else None
    if status in FINISHED and (not redo or (since is not None and f.stat().st_mtime >= since)):
        return f"its result is {status}"
    return None


CRITERION = re.compile(r"^(?:[-*+]|\d+[.)]|\*\*\d+[.)]\*\*)(?:\s+|$)")  # `- a`, `* a`, `1. a`, `1) a`, `**1.** a`; never `**bold**`
GIVEN = re.compile(r"^(?:[*_]+)?Given\b", re.I)
AC_LINE = re.compile(r"^(?:[*_]+)?AC[ \t]?\d+[*_]*[:.)]")  # `AC1: Given ...` written with no bullet, the way a person types a scenario

NOT_CRITERION = re.compile(r"^(?:\[[ xX]\]|\d{4}-\d{2}-\d{2}\b)")  # a QA checkbox (`[ ] ...`) and a dated change note (`2026-12-10 Name (QA): ...`)
LABEL = re.compile(r"^(?:\*\*[^*]+\*\*|__[^_]+__)[:.]?$")  # a line that is only bold: a heading in a list
SCENARIO_STEP = re.compile(r"^(?:[*_]+)?(?:When|Then|And|But)\b")  # the lines of a scenario typed with no bullets
AC_LABEL = re.compile(r"^(?:[*_]+)?AC[ \t]?\d+")

# A test runner's flag that runs only the tests whose names match: vitest, jest and bun `-t` / `--testNamePattern`, pytest `-k`
# and `file::name`, go `-run`, mocha and playwright `-g` / `--grep`, node `--test-name-pattern`, dotnet `--filter`, gradle `--tests`.
NAME_FILTER = re.compile(r"(?:^|\s)(?:-t|-k|-g|-run|--grep|--filter|--tests|--testNamePattern|--test-name-pattern)(?:\s|=)|\S::\S")

def name_filter(test):
    """Whether the test command runs only the tests it names, not every test of its file."""
    return bool(NAME_FILTER.search(test or ""))


def parse_criteria(text):
    """Criteria under '## Acceptance criteria' in a task or issue body: one per top-level bullet or numbered item.
    Top level is the first item's indent (Linear stores "-" as "*" and nests with 2 or 4 spaces); deeper items and
    wrapped lines fold into their parent, sub-items joined with "; ".
    A list with no markers at all is read as plain Given/When/Then lines: each Given starts a criterion, and so does a line
    that opens with its scenario number (`AC1: Given ...`), which keeps the number as part of the criterion."""
    m = re.search(r"## Acceptance criteria\n(.*?)(?:\n## |\n---[ \t]*(?:\n|\Z)|\Z)", text or "", re.S)  # the rule opens the planning and decision log
    out, base, plain, drop, closed, gap = [], None, False, set(), False, False
    for line in (m.group(1) if m else "").splitlines():
        body = line.strip()
        if not body:
            gap = True
            continue
        was_gap, gap = gap, False
        flat = line.expandtabs(4)
        indent = len(flat) - len(flat.lstrip())
        mark, top = CRITERION.match(body), base is None or indent <= base
        if mark and top:
            base, plain, closed = indent if base is None else base, False, False
            out.append([body[mark.end():].strip()])
            if NOT_CRITERION.match(out[-1][0]):
                drop.add(len(out) - 1)
        elif AC_LINE.match(body) and top:
            base, plain, closed = indent if base is None else base, False, False
            out.append([body])
        elif mark and out:
            out[-1].append(body[mark.end():].strip())
        elif GIVEN.match(body) and top and (plain or not out):
            base, plain, closed = indent if base is None else base, True, False
            out.append([body])
        elif top and out and not closed and (was_gap or LABEL.match(body)) and not SCENARIO_STEP.match(body):
            closed = True  # a label line ("User flow", "**Change notes**") ends the criterion above it and is no part of its text
        elif out and not closed:
            out[-1][-1] += " " + body
    def join(parts):
        s = parts[0]
        for p in parts[1:]:
            s += (" " if s.endswith(":") else "; ") + p
        return s
    kept = [join(parts) for n, parts in enumerate(out) if n not in drop]
    return [c for c in kept if AC_LABEL.match(c)] or kept  # a story that labels its criteria `AC<n>` has no others

def scenarios_block(text):
    m = re.search(r"^```scenarios *\n(.*?)^```$", text or "", re.S | re.M)
    return m.group(1).strip() if m else None

def parse_scenarios(text):
    block = scenarios_block(text)
    if block is None:
        return None
    out, key = [], None
    for line in block.splitlines():
        if not line.strip():
            continue
        m = re.match(r"^([a-z_]+):\s*(.*)$", line)
        if m:
            key = m.group(1)
            if key == "id" or not out:
                out.append({})
            out[-1][key] = m.group(2).strip()
        elif out and key:
            out[-1][key] += " " + line.strip()
    return out

def criteria_from_tasks(proj):
    """(task id, criterion text) for every criterion in every task file."""
    return [(meta["id"], c) for meta in load_tasks(proj) for c in parse_criteria(meta["body"])]


_hold_warned = []

def held(proj):
    """{task id: {"reason", "at"}} for every held task. A missing file holds nothing; so does an unreadable one, said once, so a broken file never freezes a run."""
    path = proj / "results" / "hold.json"
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as e:
        if not _hold_warned:
            _hold_warned.append(1)
            fc_core.say(f"hold.json unreadable ({e}); nothing is held until it is fixed: {path}")
        return {}

def held_behind(pending, hold, failed):
    """The pending tasks a hold keeps back: each held one, and each that waits on those with no failed dependency of its own."""
    stuck = {p for p in pending if p in hold}
    while True:
        more = {p for p, d in pending.items() if p not in stuck and set(d) & stuck and not set(d) & failed}
        if not more:
            return stuck
        stuck |= more


def yolo_state(proj):
    """The posture file, or None when yolo is off. Unreadable counts as off, so notifications keep firing. A file from
    before the mode was recorded reads as away."""
    try:
        y = json.loads((proj / "results" / "yolo.json").read_text())
    except (OSError, json.JSONDecodeError):
        return None
    return {**y, "mode": y.get("mode") or "away"}

def project_flag(proj, key):
    """verify.json `key` is exactly true. Off when it is missing, anything else, or the file does not read, so a typo never pushes."""
    try:
        cfg = json.loads((proj / "verify.json").read_text())
    except (OSError, ValueError):
        return False
    return isinstance(cfg, dict) and cfg.get(key) is True

def force_push(proj):
    """The product owner's standing go for compose to push its own stack, force push included: `force_push_stack` (verify.json, a workspace
    or the config's top level, fc_standing; verify.json's older `force_push` reads the same) is exactly true. A passed verify then submits
    with `--update` (--force-with-lease on each changed layer's PR head); never `--overwrite` of commits compose did not push, never the
    base, never land."""
    return fc_standing.on("force_push_stack", proj)

def submit_declined(proj):
    """`submit_after_verify` is exactly false where it is set: an explicit no, which `push_stack` and `force_push_stack` do not override (a missing key is not one)."""
    return fc_standing.declined("submit_after_verify", proj)

def submit_after_verify(proj):
    """The product owner's standing go for a submit after a passed verify: `submit_after_verify`, or `push_stack` or `force_push_stack`, which
    cover it unless `submit_after_verify` is explicitly false (then the stack stays local)."""
    return fc_standing.on("submit_after_verify", proj) or fc_standing.pushes_stack(proj)

def standing_push(proj):
    """What a passed verify pushes without asking, one phrase for status, yolo and watch."""
    if force_push(proj):
        return "a passed verify submits the stack and force-pushes changed layers with --force-with-lease (force_push_stack); --overwrite still needs your go" + land_note(proj)
    return "a passed verify submits the stack with a plain push (push_stack or submit_after_verify); --update still needs your go" + land_note(proj)

def land_note(proj):
    """What the project's `land` policy adds to a standing push, or ""."""
    return f"; land: {fc_standing.get('land', proj)[0]} merges a stack of that risk once its checks pass" if fc_standing.land_levels(proj) else "; land still needs your go"

def evidence_on_github(proj):
    try:
        return fc_config.evidence_target(proj) == "github"
    except SystemExit:  # a typo in verify.json `evidence` is said by the commands that write evidence, never by a read like this one
        return False

def verify_submit(proj, passed):
    """The one decision whether the verify that just ended pushes the stack, recorded in results/verify.json `submit` by that verify
    and read by compose verify (to push), the watch's tell and status: `running` (it pushes: evidence on GitHub submits after every
    full verify, submit_after_verify after a passed one) or `off`."""
    return "running" if evidence_on_github(proj) or (passed and submit_after_verify(proj)) else "off"

def latest_verify(proj):
    """The newest record of a verify run of the project, as (path, record): results/smoke.json when it is newer than results/verify.json
    (a run with a stage left out writes smoke.json and leaves verify.json as the last full run's), else verify.json; (None, {}) when neither exists."""
    r = Path(proj) / "results"
    found = [f for f in (r / "verify.json", r / "smoke.json") if f.exists()]
    f = max(found, key=lambda f: f.stat().st_mtime) if found else None
    return (f, json.loads(f.read_text())) if f else (None, {})

def submit_record(vd):
    """What a verify.json says about its push: `running` only while the verify process that decided it lives, `pushed`, `stopped: <why>`, `off`,
    or "" for a verify.json written by older compose code, which decided nothing."""
    s = vd.get("submit") or ""
    if s == "running" and not pid_alive(vd.get("submit_pid")):
        return "stopped: the verify process ended before the submit finished"
    return s

def push_stance(proj):
    """Who pushes a verified stack: `auto` (the project's submit_after_verify, or its evidence going to GitHub: compose submits the
    stack after a verify and marks it ready once one passes), `posture` (away/yolo with push: the team lead submits), or `ask`
    (the product owner is asked once)."""
    if submit_after_verify(proj) or evidence_on_github(proj):
        return "auto"
    y = yolo_state(proj)
    return "posture" if y and y.get("push") else "ask"

def yolo_by(y):
    """Who turned yolo on or last changed it, as this session sees it (yolo is per project, so another engineering manager session
    on it changes how this one answers): `this session`, `an engineering manager session in herdr pane w1:p2`, or `unknown` for
    a file from before it was recorded."""
    by = y.get("by") or {}
    if not by:
        return "unknown"
    if by.get("session") and by["session"] == fc_core.session_id():
        return "this session"
    who = {"manager": "an engineering manager session", "orchestrator": "the team lead"}.get(by.get("role"), f"a {by.get('role')} session")
    return who + (f" in herdr pane {by['session']}" if by.get("session") else " outside a terminal host")


CANCELED = ("canceled", "cancelled")
PLANNING = "Planning"  # the Linear state of an issue whose plan is being written (fc_planstate.linear_planning)
OPEN = ("todo", "backlog", PLANNING.lower())  # the states of an issue nothing has started building: a plan being written starts no build

def state_name(state):
    """The name compose reads a Linear state by (`{"name", "type"}`): Canceled for every state of the canceled type, so Duplicate, Won't Do
    and a team's own spelling all read as canceled; any other state keeps its own name. A state read without its type keeps its name."""
    state = state or {}
    return "Canceled" if state.get("type") == "canceled" else state.get("name") or ""


PIPED_CANCELED = ("duplicate", "won't do", "wont do")  # Linear's own states of the canceled type, by name: all a piped payload can say without a type

def piped_status(item):
    """The status of an issue, or a blocker, in a payload piped in by hand (sync --stdin, spec-check --stdin), as compose reads it from Linear:
    the team's name for a state becomes compose's (fc_states.canonical), and Canceled stands for a state of the canceled type, which the payload
    names by its optional `statusType` (Linear's `canceled`), or by Linear's own Duplicate and Won't Do. This list is no part of CANCELED, which
    linear_cancel picks the state it moves an issue to by: a cancel never lands in Duplicate."""
    status = fc_states.canonical(item.get("status"))
    if str(item.get("statusType") or "").lower() == "canceled" or str(status or "").replace("’", "'").strip().lower() in PIPED_CANCELED:
        return "Canceled"
    return status

def piped(data):
    """The sync payload with every issue's and every blocker's status read by piped_status."""
    ours = lambda b: {**b, "status": piped_status(b)} if isinstance(b, dict) and b.get("status") else b
    return {**data, "issues": [{**ours(i), **({"blockedBy": [ours(b) for b in i["blockedBy"]]} if i.get("blockedBy") else {})} for i in data["issues"]]}


def run_marker(proj):
    f = proj / "results" / "run.json"
    try:
        return json.loads(f.read_text()) if f.exists() else None
    except json.JSONDecodeError:
        return None

def pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False

def run_alive(proj):
    m = run_marker(proj)
    return bool(m and pid_alive(m.get("pid")))

def mark_fixing(proj, rnd):
    """Verify's fix round `rnd` is about to run in this process: `fixing` tells watch that a fix loop, not an ordinary run, is going."""
    (proj / "results").mkdir(parents=True, exist_ok=True)
    fc_core.atomic_write(proj / "results" / "fixing.json", json.dumps({"pid": os.getpid(), "round": rnd}))

def fixing(proj):
    """Whether the verify process that marked a fix round (mark_fixing) is still alive."""
    try:
        return pid_alive(json.loads((proj / "results" / "fixing.json").read_text()).get("pid"))
    except (OSError, ValueError, AttributeError):
        return False

def mark_interrupted(proj):
    """Ctrl-C stopped the run on purpose: keep its marker for `resume`, and say so in it."""
    m = run_marker(proj)
    if m:
        try:
            fc_core.atomic_write(proj / "results" / "run.json", json.dumps({**m, "interrupted": True}, indent=2))
        except OSError:
            pass  # the stop goes on; watch then reads the run as crashed

def since_of(stamp):
    """Epoch seconds of a `%Y-%m-%d %H:%M:%S` local time stamp as the run and halt files write it, None when it is not one."""
    try:
        return time.mktime(time.strptime(stamp, "%Y-%m-%d %H:%M:%S"))
    except (ValueError, TypeError):
        return None

def run_left(proj, m):
    """The tasks of the stopped run `m` that `compose resume` would still run: its own rule, task_finished, over the tasks it was started with.
    A result that cannot be read leaves its task in. The marker stays on disk, since only `resume` deletes it: a read (watch, status) that
    deleted it could remove the marker of a run another process just started."""
    redo, since = bool((m.get("args") or {}).get("redo")), since_of(m.get("started_at"))
    left = []
    for t in load_tasks(proj):
        try:
            if t["id"] in m.get("tasks", ()) and not task_finished(proj, t, redo, since):
                left.append(t["id"])
        except (OSError, ValueError, AttributeError):
            left.append(t["id"])
    return left

def run_ended(proj):
    """How a run whose process is gone ended: "interrupted" when Ctrl-C stopped it and a task of it is left to resume, "crashed" when it just died,
    None without a marker, while it lives, or once every task of an interrupted run is finished (nothing is left to resume)."""
    m = run_marker(proj)
    if not m or pid_alive(m.get("pid")):
        return None
    return ("interrupted" if run_left(proj, m) else None) if m.get("interrupted") else "crashed"
