"""The trust log: one line per merged stack of what the product owner's own check found that verify, review and Copilot missed, or
"nothing". It is the evidence for moving a kind of work between review tiers (land on its own, product check only, read the code).
It lives in the repo's `.compose/trust.jsonl` beside linear.json, so it outlives sessions and every worktree reads the same one.
Lines: a `stack` (written when `compose land` merges it, or when `compose clean` finds one merged some other way), a later `found`
for a stack, and an `escape`: a bug found in QA or production, linked back to the stack that shipped it. `compose trust` reports
per kind of work and suggests a tier move; compose never changes a tier itself."""
import calendar, json, re, sys, time
from pathlib import Path
import fc_core

FILE = "trust.jsonl"
STREAK = 10  # asked stacks of one kind of work in a row with no finding and no escape before a move down is suggested
NOTHING = ("nothing", "none", "no", "n/a", "-")
ASK = "trust  what did your check find that verify, review and Copilot missed? [nothing] "
# first match wins, on a changed file's path; the kind of a stack is the one with the most changed lines (tests only when nothing else changed)
KINDS = (("tests", r"(^|/)(tests?|__tests__|spec)/|\.(test|spec)\."), ("docs", r"\.(md|mdx|rst|txt)$|(^|/)docs?/"),
         ("worker", r"(^|/)(workers?|jobs?|queues?)/|worker"), ("server", r"(^|/)(api|server|routes?|controllers?|endpoints?|handlers?)/"),
         ("ui", r"\.(tsx|jsx|vue|svelte|css|scss|html)$|(^|/)(components?|panels?|pages?|views?|ui)/"),
         ("config", r"^\.github/|\.(ya?ml|toml|json)$|(^|/)Dockerfile"))


def path(repo):
    return fc_core.repo_link(repo).with_name(FILE)


def read(repo):
    """Every line of the repo's trust log, oldest first; a line that does not parse is skipped."""
    try:
        text = path(repo).read_text()
    except OSError:
        return []
    out = []
    for raw in text.splitlines():
        try:
            e = json.loads(raw)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get("type") in ("stack", "found", "escape"):
            out.append(e)
    return out


def append(repo, line):
    f = path(repo)
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "a") as out:
        out.write(fc_core.scrub(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"), **line})) + "\n")


def work_kind(files):
    """The kind of work of changed `files` ([{path, additions, deletions}]): the kind with the most changed lines, `code` when no rule names one."""
    lines = {}
    for f in files:
        kind = next((k for k, rx in KINDS if re.search(rx, f.get("path", ""), re.I)), "code")
        lines[kind] = lines.get(kind, 0) + (f.get("additions") or 0) + (f.get("deletions") or 0) + 1
    rest = {k: n for k, n in lines.items() if k != "tests"} or lines
    return max(rest, key=rest.get) if rest else "code"


def risk_level(body):
    """The level (low, medium, high) of a PR body's `## Risk Assessment`, "" when it has none."""
    m = re.search(r"^##\s+Risk Assessment\s*\n+(.*)", body or "", re.M)
    lv = re.search(r"\b(low|medium|high)\b", m.group(1), re.I) if m else None
    return lv.group(1).lower() if lv else ""


def seconds(stamp):
    try:
        return calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return None


def fetch(repo, numbers):
    """What gh says of each PR number: body, createdAt, files. A PR gh cannot read is left out (a trust entry is still written)."""
    out = []
    for n in numbers:
        p = fc_core.sh(["gh", "pr", "view", str(n), "--json", "number,body,createdAt,files"], repo, check=False)
        try:
            out.append(json.loads(p.stdout))
        except ValueError:
            pass
    return out


def answer(found):
    """The finding: the flag's words, else one question on a terminal, else "nothing", so a run nobody watches is never held up."""
    if found is None:
        try:
            found = input(ASK) if sys.stdin.isatty() else ""
        except EOFError:
            found = ""
    found = (found or "").strip()
    return "nothing" if found.lower() in NOTHING or not found else found


def record_stack(repo, proj, numbers, found=None, started=None, work=None, source="land"):
    """Write the entry of the stack whose PRs are `numbers`, once: None when every one is logged already. `found` is what the check found
    (None: not asked, as when clean finds a stack merged without land), `started` when the human check ended (epoch seconds: the wait
    is from the first PR's opening to it), `work` names the kind of work, else the changed files do."""
    new = [n for n in numbers if n not in {n for e in read(repo) if e["type"] == "stack" for n in e.get("prs", [])}]
    if not new:
        return None
    prs = fetch(repo, new)
    opened = [t for t in (seconds(p.get("createdAt")) for p in prs) if t]
    entry = {"type": "stack", "project": Path(proj).name, "stack": fc_core.project_branch(proj), "prs": new, "source": source,
             "risk": max((risk_level(p.get("body")) for p in prs), key=lambda r: ("", "low", "medium", "high").index(r), default=""),
             "work": work or work_kind([f for p in prs for f in p.get("files") or []]), "asked": found is not None,
             "found": answer(found) if found is not None else "nothing",
             "wait_hours": round((started - min(opened)) / 3600, 1) if started and opened else None}
    try:
        append(repo, entry)
    except OSError:
        return None  # a merge is never undone by its log
    return entry


def record_merged(repo, proj, layers):
    """`compose clean` finds `layers` of a project merged: log the stack unasked when `compose land` did not, from the PR numbers its submit kept."""
    try:
        kept = json.loads((Path(proj) / "results" / "prs.json").read_text())
    except (OSError, ValueError):
        return None
    numbers = [kept[b] for b in layers if isinstance(kept.get(b), int)]
    return record_stack(repo, proj, numbers, source="clean") if numbers else None


def find(repo, pr):
    """The stack entry that holds PR number `pr`, or exits saying what to check."""
    hit = next((e for e in read(repo) if e["type"] == "stack" and pr in e.get("prs", [])), None)
    if not hit:
        sys.exit(f"trust  no stack entry holds PR #{pr}: `compose land` or `compose clean` writes one when its stack is merged; `compose trust` lists them")
    return hit


def groups(repo, project=None):
    """{kind of work: its numbers}: stacks, asked, findings, escapes, escapes_after (asked stacks since the latest escape), streak
    (asked stacks since the latest finding or escape), wait (mean hours), and the escapes themselves."""
    log, out = read(repo), {}
    for e in log:
        if project and e.get("project") != project:
            continue
        w = e.get("work") or "code"
        g = out.setdefault(w, {"stacks": 0, "asked": 0, "findings": 0, "escapes": 0, "escapes_after": 0, "streak": 0, "waits": [], "list": []})
        if e["type"] == "stack":
            g["stacks"] += 1
            g["waits"] += [e["wait_hours"]] if e.get("wait_hours") is not None else []
            if e.get("asked"):
                g["asked"] += 1
                g["escapes_after"] += 1
                if e.get("found") != "nothing":
                    g["findings"] += 1
                    g["streak"] = 0
                else:
                    g["streak"] += 1
        elif e["type"] == "found":
            g["findings"] += 1
            g["streak"] = 0
        else:
            g["escapes"] += 1
            g["escapes_after"] = g["streak"] = 0
            g["list"].append(e)
    return out


def suggestion(g):
    if g["escapes"] and g["escapes_after"] < STREAK:
        last = g["list"][-1]
        check = f"the verify check that would have caught it: {last['check']}" if last.get("check") else \
            f"name the verify check that would have caught it (`compose trust escape {last['pr']} \"<what>\" --check <name>`)"
        return f"move up a tier: an escape (PR #{last['pr']}: {last['what']}); {check}"
    if g["streak"] >= STREAK:
        return f"move down a tier: {g['streak']} stacks in a row with no finding and no escape"
    return f"keep the tier: {g['streak']} of {STREAK} stacks in a row with no finding and no escape" if g["asked"] else "keep the tier: no stack was asked"


def report(repo, project=None):
    """Per kind of work: stacks, findings, escapes, the wait for the check, and a suggestion; suggestions only."""
    found = groups(repo, project)
    if not found:
        return "trust  none: `compose land --yes` writes an entry for each stack it merges"
    rows = [f"{'work':10} {'stacks':>6} {'found':>5} {'escapes':>7} {'wait h':>6}  suggestion"]
    for w, g in sorted(found.items()):
        wait = f"{sum(g['waits']) / len(g['waits']):.1f}" if g["waits"] else "-"
        un = f" ({g['stacks'] - g['asked']} not asked)" if g["stacks"] > g["asked"] else ""
        rows.append(f"{w:10} {g['stacks']:>6} {g['findings']:>5} {g['escapes']:>7} {wait:>6}  {suggestion(g)}{un}")
    return "\n".join([*rows, "trust  suggestions only: compose never changes a tier itself"])


def cmd_trust(a):
    """`compose trust`: the report; `trust found <PR> "<what>"` a finding on a stack after its land; `trust escape <PR> "<what>" [--check <name>]` a bug
    that reached QA or production, linked to the stack that shipped it."""
    repo, words = Path(a.repo).resolve(), list(a.words or [])
    if not words:
        print(report(repo, a.project))
        return
    verb, rest = words[0], words[1:]
    if verb not in ("found", "escape") or len(rest) != 2 or not rest[0].lstrip("#").isdigit() or not rest[1].strip():
        sys.exit('usage: compose trust | compose trust found <PR> "<what the check found>" | compose trust escape <PR> "<what>" [--check <verify check>]')
    pr = int(rest[0].lstrip("#"))
    s = find(repo, pr)
    line = {"type": verb, "pr": pr, "project": s["project"], "work": s["work"]}
    append(repo, {**line, ("what" if verb == "escape" else "found"): rest[1].strip(), **({"check": a.check} if verb == "escape" and getattr(a, "check", None) else {})})
    print(f"trust  {verb} recorded on PR #{pr} ({s['work']}, {s['project']})")
