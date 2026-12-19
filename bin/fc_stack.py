"""The stack: the review layers registered as one gh stack, and each layer's PR title and body, written by the team lead or
generated from its commits and stories."""
import hashlib, json, os, re, subprocess, sys
from pathlib import Path
import fc_core, fc_config, fc_standing, fc_tasks, fc_stackhold, fc_worktree, fc_message, fc_layers, fc_drift, fc_prrisk, fc_ghstack, fc_aireview, fc_reviewfix


TITLE_CHARS = 72  # a PR title's length before its ` (i/n)` suffix, the ticket key included

def clip(text, room):
    """text in at most `room` characters: whole when it fits, else cut at a word boundary and ending in `...`."""
    if len(text) <= room:
        return text
    head = text[:room - 2]
    return (head.rsplit(" ", 1)[0] if " " in head else head[:-1]).rstrip(" ,;:-") + "..."

def title_prefix(proj):
    """`JS-2888: ` when verify.json has that `ticket_key` (`init --key`), else when the project branch starts with one (`JS-2888-panel`),
    else "". A key after a folder (`feat/JS-2888-panel`) is not read from the branch: `compose/step-2-x` would give `STEP-2: `."""
    cfg = fc_core.project_config(proj)
    key = str(cfg.get("ticket_key") or "").strip() or (m.group(1) if (m := re.match(r"([A-Za-z]+-\d+)-", cfg.get("branch") or "")) else "")
    return key.upper() + ": " if key else ""

def layer_title(repo, proj, l, pos, n, metas, written=None):
    """A layer's PR title names its change: the team lead's `written` title when there is one, else the feature's title for a
    one-PR stack, the story's for a layer that holds every task of one story and no other story's, `Groundwork for <feature
    title>` for a layer of groundwork only, `Learnings from planning <feature title>` for the learnings layer, else its one commit's subject, its stories' titles (`<story>; <story>`) when its
    tasks span several and they fit, or its first task's title or first commit's subject plus ` and N more tasks` (`commits`).
    With the ticket key, at most TITLE_CHARS characters (cut at a word boundary, ending in `...`), and the ` (pos/n)` suffix
    only when the stack has more than one PR: `pos` is the layer's place among the `n` layers now in the stack (layer_pr), never
    its branch's number, which stays when a layer below it merges (a stack of layer-02 and layer-03 reads (1/2) and (2/2))."""
    cache = fc_tasks.linear_cache(proj)
    feature, issues = cache.get("feature") or {}, cache.get("issues") or {}
    held = {m["id"] for m in metas if m["id"] in l["tasks"]}
    stories = list(dict.fromkeys(story_of(issues, m) for m in metas if m["id"] in held))
    whole = len(stories) == 1 and None not in stories and all(m["id"] in held for m in metas if story_of(issues, m) in stories)
    named = [title_text(issues[s].get("title") or "") for s in stories if s]
    tasks = [t for t in l["tasks"] if t not in ("groundwork", "learnings")]
    subjects = [fc_core.sh(["git", "log", "-1", "--format=%s", c], repo).stdout.strip() for c in l["commits"]]
    prefix = title_prefix(proj)
    room = TITLE_CHARS - len(prefix)
    if written:
        text = written
    elif n == 1 and feature.get("title"):
        text = clip(title_text(feature["title"]), room)
    elif whole and named[0]:
        text = clip(named[0], room)
    elif l["tasks"] == ["learnings"]:
        text = clip(" ".join(["Learnings from planning", title_text(feature.get("title") or "")]).strip(), room)
    elif not tasks and feature.get("title"):
        text = clip(f"Groundwork for {title_text(feature['title'])}", room)
    elif len(subjects) == 1:
        text = clip(subjects[0], room)
    elif len(stories) > 1 and None not in stories and all(named) and len("; ".join(named)) <= room:
        text = "; ".join(named)
    else:
        names = {m["id"]: fc_message.commit_message(m) for m in metas}
        first, more, unit = (names.get(tasks[0], tasks[0]), len(tasks) - 1, "task") if tasks else (subjects[0], len(subjects) - 1, "commit")
        tail = f" and {more} more {unit}{'s' if more > 1 else ''}" if more else ""
        text = clip(first, room - len(tail)) + tail
    return f"{prefix}{text}{f' ({pos}/{n})' if n > 1 else ''}"

WHY_CHARS = 400
GITHUB_ISSUE_RE = re.compile(r"https?://github\.com/([\w.-]+/[\w.-]+)/issues/(\d+)|(?<![\w/.-])([\w.-]+/[\w.-]+)#(\d+)")

def plain(text):
    """Linear markdown as plain text: its escapes (`r\\["x"\\]`) undone and links reduced to their text."""
    text = re.sub(r"\\([\\`*_{}\[\]()#+\-.!|<>~\"'])", r"\1", text or "")
    return re.sub(r"\[([^\]]*)\]\(<?[^)>]*>?\)", r"\1", text).strip()

def title_text(text):
    """A Linear title as plain text, without the decision cards it cites, as `(C3)` or `(C3, C4)`."""
    return re.sub(r"\s*\((?:C\d+[,/ ]*(?:and )?)+\)", "", plain(text)).strip()

def sentence(text):
    """A title as a sentence (title_text, ending in a full stop)."""
    text = title_text(text)
    return text + ("" if not text or text[-1] in ".!?" else ".")

def first_sentence(desc, key):
    """The first sentence of a description's opening prose that says something about the product, or "": nothing past the
    first heading, no list or next-action line, and no sentence that cites a decision card (C3), a ticket (`<key>-12`), or an
    issue it fixes, so no process text and no brief reaches a reader."""
    cites = re.compile(r"\bC\d+\b|^(Fixes|Closes|Resolves|Card|Decisions?)\b" + (rf"|\b{re.escape(key)}-\d+\b" if key else ""))
    for para in re.split(r"\n\s*\n", plain(desc)):
        para = " ".join(para.split())
        if para.startswith("#"):
            break
        if not para or re.match(r"([-*+]|\d+\.)\s|Next:", para):
            continue
        for s in re.split(r"(?<=[.!?])\s+", para):
            if not cites.search(s) and not GITHUB_ISSUE_RE.search(s) and "github.com/" not in s:
                return sentence(s)
    return ""

def issue_refs(text):
    """The GitHub issues a text names, as `owner/repo#N`, in order: issue URLs and `owner/repo#N` references."""
    return list(dict.fromkeys(f"{a or c}#{b or d}" for a, b, c, d in GITHUB_ISSUE_RE.findall(text or "")))

def linear_url(proj, ident):
    """A Linear issue's link, in the workspace of the repo's `.compose/linear.json` project; the bare id when that is unknown."""
    f = fc_core.repo_link(Path(proj).parent.parent)
    m = re.match(r"https://linear\.app/([^/]+)/", json.loads(f.read_text()).get("project") or "" if f.exists() else "")
    return f"[{ident}](https://linear.app/{m.group(1)}/issue/{ident})" if m else ident

def story_of(issues, m):
    """The Linear id of the story a task sits under, or None when its parent is not a cached story (the feature)."""
    parent = (issues.get(m.get("linear")) or {}).get("parentId")
    return parent if parent in issues else None

def issue_lines(proj, l, metas, layers):
    """The GitHub issues a layer's stories name, one line each: `- Fixes owner/repo#N` on the layer that holds the last of the
    issue's tasks, `- Part of owner/repo#N` below it. An issue belongs to the story that names it, else to the feature and all
    its tasks; a groundwork layer has none."""
    cache = fc_tasks.linear_cache(proj)
    feature, issues = cache.get("feature") or {}, cache.get("issues") or {}
    story = lambda m: story_of(issues, m)
    text = lambda s: issues[s] if s else feature
    owner = {}
    for s in [*dict.fromkeys(story(m) for m in metas if story(m)), None]:
        for ref in issue_refs(text(s).get("title", "") + "\n" + text(s).get("description", "")):
            owner.setdefault(ref, s)
    here = [x for x in layers if x["branch"] == l["branch"]]
    landed = {t for x in layers[:layers.index(here[0]) + 1] for t in x["tasks"]} if here else set(l["tasks"])
    later = {m["id"] for m in metas if m["id"] not in landed and not fc_tasks.linear_done(m)}
    refs = []
    for ref, s in owner.items():
        held = {m["id"] for m in metas if s is None or story(m) == s}
        if held & set(l["tasks"]):
            refs.append(f"- {'Part of' if held & later else 'Fixes'} {ref}")
    return refs

def layer_why(proj, l, metas, layers):
    """A layer's `## Why`: what its stories are for, in at most three sentences (their titles, and for a one-story layer the
    first sentence of its description; the feature's when its tasks sit under no story), then its issue_lines. A groundwork
    layer says what it prepares, the learnings layer what it holds. At most WHY_CHARS characters, the issue lines kept whole."""
    cache = fc_tasks.linear_cache(proj)
    feature, issues = cache.get("feature") or {}, cache.get("issues") or {}
    if l["tasks"] == ["learnings"]:
        return [sentence(f"The trail learnings recorded while planning {feature.get('title') or 'this feature'}, reviewed before its code")[:WHY_CHARS]]
    if not any(t != "groundwork" for t in l["tasks"]):
        return [sentence(f"Groundwork for {feature.get('title') or 'the tasks above'}")[:WHY_CHARS]]
    stories = list(dict.fromkeys(story_of(issues, m) for m in metas if m["id"] in l["tasks"]))
    text = lambda s: issues[s] if s else feature
    said = [sentence(text(s).get("title", "")) for s in stories]
    if len(stories) == 1:
        said.append(first_sentence(text(stories[0]).get("description", ""), (feature.get("id") or "").split("-")[0]))
    refs = issue_lines(proj, l, metas, layers)
    room, why = WHY_CHARS - sum(len(r) + 1 for r in refs), []
    for s in filter(None, said[:3]):
        if len(" ".join([*why, s])) <= room:
            why.append(s)
    if not why and said and room > 3:
        why = [said[0][:room - 3].rsplit(" ", 1)[0] + "..."]
    return [" ".join(why), *refs] if why else refs

def reviewer_command(cmd, repo):
    """`cmd` as a reviewer can run it from a checkout of the repository, or None: a path under this machine's checkout of the repository
    (the project worktree, the main checkout) becomes relative to it, and a command that still names an absolute path under the home
    directory, or a script in the git-ignored `.compose/` (machine-local), is left out. A checkout path that a command strips off
    as a prefix (`${PWD#<root>/}`) is the reviewer's own checkout root there, `$(git rev-parse --show-toplevel)`: made relative, the
    prefix would be empty and strip nothing."""
    for root in sorted({str(repo), str(fc_core.main_checkout(repo))}, key=len, reverse=True):
        cmd = re.sub(r"(\$\{\w+#)" + re.escape(root) + r"(/?\})", r"\1$(git rev-parse --show-toplevel)\2", cmd)
        cmd = re.sub(re.escape(root) + r"/", "", cmd)
        cmd = re.sub(re.escape(root) + r"(?![\w.-])", ".", cmd)
    home = str(Path.home())
    return None if re.search(r"(^|[\s\"'=:])\.?/?\.compose/", cmd) or re.search(re.escape(home) + r"(?![\w.-])", cmd) else cmd

def layer_body(repo, proj, l, metas, layers=(), written=None, risk=()):
    """A layer's PR body: `## Why` (layer_why), `## What changed` (one line per task, the subject of its first commit that is
    not one of its test commits, else its title; one per groundwork commit), `## How it was tested` (how_tested) and
    `## Tickets` (its tasks' Linear links), each left out when empty; `## Risk Assessment` (`risk`, fc_prrisk.risk_lines: the level
    the layer's diff was judged at, by a passing verify or by the submit, and why) sits after What changed. `written` (pr_text's Why, What changed and How it was tested
    lines) replaces the first two, its Why followed by the issue_lines, and its How it was tested bullets lead how_tested's.
    `layers` is the whole stack, bottom first, so an issue's `Fixes` lands on the layer that completes it; without
    it, every task not in this layer is still to come. The layer's size stays on its `layer` line, out of the body."""
    res = Path(proj) / "results"
    read = lambda name: json.loads((res / f"{name}.json").read_text()) if (res / f"{name}.json").exists() else {}
    by_id = {m["id"]: m for m in metas}
    tasks = [by_id[t] for t in dict.fromkeys(l["tasks"]) if t in by_id]
    subject = lambda c: fc_core.sh(["git", "log", "-1", "--format=%s", c], repo).stdout.strip()
    changed = []
    for t, commits in zip(l["tasks"], l["units"]):
        m = by_id.get(t)
        if not m:  # groundwork: one line per commit
            changed += [subject(c) for c in commits]
            continue
        own = [c for c in commits if not set(fc_layers.commit_facts(repo, c)[0]) <= set(m["protected"])]
        changed.append(subject(own[0]) if own else fc_message.commit_message(m))
    why, changed = ([*written[0], *issue_lines(proj, l, metas, list(layers))], written[1]) if written else \
        (layer_why(proj, l, metas, list(layers)), [f"- {x}" for x in changed])
    tested = how_tested(repo, tasks, read("verify"), written[2] if written else [])
    sections = [("Why", why), ("What changed", changed), ("Risk Assessment", list(risk)),
                ("How it was tested", tested), ("Tickets", [f"- {linear_url(proj, m['linear'])}" for m in tasks])]
    return "\n\n".join(f"## {h}\n" + "\n".join(lines) for h, lines in sections if lines)

INLINE_CMD = 80  # a longer command is a data dump in the list: it moves to the collapsed block

def how_tested(repo, tasks, verify, said=()):
    """A layer's `## How it was tested` lines, written for a reviewer who wants to know what was checked and how to rerun it.
    `said` (the team lead's bullets) says what each test proves; without it each task's test is named by the task's title,
    its command inline when it is short. Then one `Project checks` line with the short checks verify passed that no task
    names, then whether compose verify passed, then every command too long to read inline (or, with `said`, every task's
    command) in a collapsed `Commands to rerun` block, each named by its task. Commands are as a reviewer runs them (reviewer_command)."""
    seen, own = set(), []
    for m in tasks:
        cmd = reviewer_command(m["test"], repo)
        if cmd and cmd not in seen:
            seen.add(cmd)
            own.append((m.get("title") or m["id"], cmd))
    passed = [c["cmd"] for c in ((verify.get("rounds") or [{}])[-1].get("checks") or []) if c.get("exit") == 0]
    checks = [c for c in dict.fromkeys(filter(None, (reviewer_command(c, repo) for c in passed))) if c not in seen]
    lines, rerun = list(said), []
    for label, cmd in own:
        if said or len(cmd) > INLINE_CMD:
            rerun.append(f"- {label}: `{cmd}`")
        if not said:
            lines.append(f"- {label}: `{cmd}`" if len(cmd) <= INLINE_CMD else f"- {label}")
    short = [c for c in checks if len(c) <= INLINE_CMD]
    rerun += [f"- Project check: `{c}`" for c in checks if len(c) > INLINE_CMD]
    if checks:
        lines.append("- Project checks: " + ", ".join(f"`{c}`" for c in short) if short else "- Project checks, in the commands below")
    if verify:
        lines.append("- compose verify passed" if verify.get("passed") else "- compose verify failed")
    if rerun:
        lines += ["", "<details><summary>Commands to rerun</summary>", "", *rerun, "", "</details>"]
    return lines

NAME_CHARS = 200  # a longer PR text file name is its ends and a hash, which leaves room for `-2.md` in the 255 bytes a file name may have

def pr_names(layers):
    """Each layer's PR text file name, from what it holds (`001-002`, `groundwork`, `groundwork-after-003`), so a renumbered
    layer keeps its file and a regrouped one no longer matches it. Only groundwork split over the budget repeats a name: the
    higher layers get `-2`, `-3`. A name over NAME_CHARS is its first and last key and a hash of them all (#580)."""
    held, names = [], []
    for l in layers:
        keys = list(dict.fromkeys(k.replace(" ", "-") for k in l.get("keys", l["tasks"])))
        name = "-".join(keys)
        held.append(name if len(name) <= NAME_CHARS else f"{keys[0]}-to-{keys[-1]}-{hashlib.sha1(name.encode()).hexdigest()[:8]}")
        n = held.count(held[-1])
        names.append(f"{held[-1]}-{n}" if n > 1 else held[-1])
    return names

ISSUE_LINE_RE = re.compile(r"^(-\s*)?(Fixes|Closes|Resolves|Part of)\b", re.I)

TESTED_CHARS = 160  # one How it was tested bullet: what was checked and why, not the command

def pr_text(path, room):
    """The team lead's text for a layer's PR from its file, or None when there is none: line 1 `# <title>` (at most `room`
    characters, no ticket key or `(i/n)`), then `## Why` (prose, no issue lines), `## What changed` (`- ` bullets) and, optionally,
    `## How it was tested` (`- ` bullets of at most TESTED_CHARS, what each test proves; compose adds the commands and the verify
    line), nothing else. Returns (title, Why lines, What changed lines, How it was tested lines, [] when left out); anything else
    raises ValueError with the reason, never a guess."""
    if not path.exists():
        return None
    lines = path.read_text().splitlines()
    title = lines[0][2:].strip() if lines and lines[0].startswith("# ") else ""
    if not title:
        raise ValueError("line 1 must be `# <title>`")
    if re.match(r"[A-Za-z][A-Za-z0-9]*-\d+:", title) or re.search(r"\(\d+/\d+\)$", title):
        raise ValueError("the title carries a ticket key or (i/n); compose adds those")
    if len(title) > room:
        raise ValueError(f"the title is {len(title)} characters, at most {room}")
    heads = [i for i, x in enumerate(lines) if x.startswith("#")][1:]
    if [lines[i] for i in heads] not in (["## Why", "## What changed"], ["## Why", "## What changed", "## How it was tested"]) \
            or any(x.strip() for x in lines[1:heads[0]]):
        raise ValueError("after the title it must be `## Why`, `## What changed` and optionally `## How it was tested`, nothing else")
    strip = lambda part: "\n".join(part).strip().splitlines()
    why, changed, tested = [*(strip(lines[a + 1:b]) for a, b in zip(heads, [*heads[1:], len(lines)])), []][:3]
    if not why or not changed:
        raise ValueError("`## Why` and `## What changed` must not be empty")
    if len(heads) == 3 and not tested:
        raise ValueError("`## How it was tested` must not be empty; leave the section out for compose's own")
    if any(ISSUE_LINE_RE.match(x) for x in why):
        raise ValueError("`## Why` names an issue to fix; compose adds the Fixes and Part of lines")
    for name, part in (("What changed", changed), ("How it was tested", tested)):
        if any(x.strip() and not x.startswith("- ") for x in part):
            raise ValueError(f"every line of `## {name}` must be a `- ` bullet")
    if long := next((x for x in tested if len(x) - 2 > TESTED_CHARS), None):
        raise ValueError(f"a `## How it was tested` bullet is {len(long) - 2} characters, at most {TESTED_CHARS}: say what it checks, compose adds the command")
    if any(re.search(r"compose verify", x, re.I) for x in tested):
        raise ValueError("`## How it was tested` names compose verify; compose adds that line")
    return title, why, changed, [x for x in tested if x.strip()]

def layer_pr(repo, proj, l, metas, layers=()):
    """A layer's PR title and body, and where they came from: the team lead's file `pr/<name>.md` (pr_names, pr_text) gives the
    title, Why and What changed; without a valid one they are generated from the layer's commits and stories (layer_title,
    layer_body); its How it was tested bullets, when it has them, lead that section. The ticket key, ` (i/n)` (`l`'s place among `layers`,
    the stack as it stands now, bottom first), the issue lines, the
    test commands, the verify line, the Risk Assessment and Tickets are always compose's.
    Returns (title, body, `written: <file>` or `generated: <what to do about the file>`)."""
    stack = list(layers) or [l]
    at = next((i for i, x in enumerate(stack) if x["branch"] == l["branch"]), 0)
    name = pr_names(stack)[at]
    path = Path(proj) / "pr" / f"{name}.md"
    shown = f".compose/{Path(proj).name}/pr/{name}.md"
    try:
        written = pr_text(path, TITLE_CHARS - len(title_prefix(proj)))
        source = (f"written: {shown}" if written[3] else f"written: {shown}, How it was tested generated: add it to the file") \
            if written else f"generated: write {shown}"
    except ValueError as e:
        written, source = None, f"generated: {shown} refused: {e}"
    title = layer_title(repo, proj, l, at + 1, len(stack), metas, written and written[0])
    return title, layer_body(repo, proj, l, metas, layers, written and written[1:], fc_prrisk.risk_lines(repo, proj, name, l)), source

def stale_pr_files(proj, layers):
    """A line for each PR text file that matches no layer: its tasks moved, so it is never applied to different ones."""
    names = pr_names(layers)
    return [f".compose/{Path(proj).name}/pr/{f.name} matches no layer, so no PR uses it; the layers' files are {', '.join(f'{x}.md' for x in names)}"
            for f in sorted((Path(proj) / "pr").glob("*.md")) if f.stem not in names]

def layer_base(repo, proj, trunk):
    """The branch the layers sit on: the review base (fc_worktree.review_base), else the trunk; the trunk itself when it is not
    the project's branch or the review base is gone."""
    base = fc_worktree.review_base(repo, fc_core.project_config(proj)) or trunk
    if trunk != fc_core.project_branch(proj) or fc_core.sh(["git", "rev-parse", "--verify", "-q", base], repo, check=False).returncode:
        base = trunk
    return base

def layers_on(repo, proj, trunk):
    """The ref the layers are cut on: layer_base, or its upstream when that holds commits the base lacks (register_stack builds on it then),
    so a listing of what the layers add over their base counts from the same place (#548)."""
    base = layer_base(repo, proj, trunk)
    up = fc_core.sh(["git", "rev-parse", "--abbrev-ref", "--symbolic-full-name", f"{base}@{{upstream}}"], repo, check=False)
    count = lambda spec: int(fc_core.sh(["git", "rev-list", "--count", spec], repo, check=False).stdout.strip() or 0)
    upstream = up.stdout.strip() if up.returncode == 0 and not remote_of(repo, base) else ""
    return upstream if upstream and not count(f"{upstream}..{base}") and count(f"{base}..{upstream}") else base

def head_problem(repo, proj):
    """Why the stack must not be built from where `repo` stands, or "" when it can. task_branches reads the unmerged branches
    against HEAD, so HEAD on one of the project's own task or layer branches (a checkout by hand, a teammate, a stuck rebase)
    hides every task branch it contains: the chain is cut short and the layers above it are deleted. A HEAD on the project
    branch, or anywhere that holds none of the project's unmerged tasks, is fine."""
    branch = fc_core.project_branch(proj)
    here = fc_core.sh(["git", "branch", "--show-current"], repo, check=False).stdout.strip()
    own = [*fc_worktree.own_branches(repo, proj), *fc_core.sh(["git", "branch", "--list", f"{fc_layers.layer_prefix(repo, proj)}layer-*", "--format=%(refname:short)"], repo, check=False).stdout.split()]
    fix = f"Switch back with `git switch {branch}` in {repo}, then re-run"
    if here in own:
        return f"HEAD is on {here}, one of the project's own branches, not on {branch}; the layers and the stack are left as they were. {fix}"
    if fc_core.sh(["git", "rev-parse", "--verify", "-q", branch], repo, check=False).returncode:
        return ""
    prefix = fc_worktree.task_prefix(repo, proj)
    held = fc_core.sh(["git", "for-each-ref", "--format=%(refname:short)", "--merged=HEAD", f"--no-merged={branch}", f"refs/heads/{prefix}*"], repo, check=False).stdout.split()
    held = [b for b in held if re.fullmatch(rf"{re.escape(prefix)}\d+", b)]
    if held:
        return (f"HEAD holds the unmerged task branches {', '.join(held)}, which would be left out of the stack; the layers and the stack are "
                f"left as they were. {fix}")
    return ""

def fetch_landed_base(wt, base):
    """Bring the base a layer landed on in from origin: (the ref the layers are cut on, the fetch). The local branch is moved
    along when no checkout holds it. One that does (the user's tree) is never moved under them, and git would refuse anyway, so
    the layers are cut on origin/<base>, fetched on its own."""
    held = f"branch refs/heads/{base}" in fc_core.sh(["git", "worktree", "list", "--porcelain"], wt, check=False).stdout.splitlines()
    if held:
        return f"origin/{base}", fc_core.sh(["git", "fetch", "-q", "origin", f"+refs/heads/{base}:refs/remotes/origin/{base}"], wt, check=False)
    return base, fc_core.sh(["git", "fetch", "-q", "origin", f"{base}:{base}"], wt, check=False)

def remote_of(repo, ref):
    """The remote `ref` is a remote-tracking branch of (`origin` for origin/testing), else ""."""
    remote = ref.partition("/")[0]
    return remote if "/" in ref and fc_core.sh(["git", "show-ref", "--verify", "-q", f"refs/remotes/{ref}"], repo, check=False).returncode == 0 else ""

def push_remote_env(repo, remote):
    """The environment for gh stack: with several remotes and no remote.pushDefault it refuses to say where to push, so the remote the base
    lives on is the push default for its run (never written to the repository's config). None, the caller's environment, otherwise."""
    if not remote or fc_core.sh(["git", "config", "--get", "remote.pushDefault"], repo, check=False).stdout.strip():
        return None
    return {**os.environ, "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "remote.pushDefault", "GIT_CONFIG_VALUE_0": remote}

def upstream_ahead(repo, base, upstream):
    """How many commits `upstream` (the base's remote branch) holds that the local `base` does not, after a fetch of it. The user's checkout
    holds `base` and compose never moves it, so it can fall behind; a fetch that fails (offline) leaves what was fetched before."""
    remote, _, branch = upstream.partition("/")
    fc_core.sh(["git", "fetch", "-q", remote, f"+refs/heads/{branch}:refs/remotes/{upstream}"], repo, check=False)
    return int(fc_core.sh(["git", "rev-list", "--count", f"{base}..{upstream}"], repo, check=False).stdout.strip() or 0)

MAX_STACK_PRS = 10  # the PRs a stack holds unless verify.json or the config says `max_stack_prs`

def stack_cap(cfg, settings):
    """The most PRs a stack holds: verify.json's `max_stack_prs` (`cfg`), else the active workspace's settings (its entry over the top level), else MAX_STACK_PRS."""
    return int(cfg.get("max_stack_prs") or settings.get("max_stack_prs") or MAX_STACK_PRS)

def base_ahead(base, upstream, ahead, submit):
    """(`stop` for a submit, `warn` without one, else ""; what it says) for a base `ahead` commits past its `upstream`: its unpushed commits would go into the PRs. A base that is level with or behind its upstream (ahead 0) says nothing."""
    if not ahead:
        return "", ""
    them = "them" if ahead > 1 else "it"
    said = f"{base} is {ahead} commit{'s' * (ahead > 1)} ahead of {upstream}, so the PRs would carry {them}"
    if submit:
        return "stop", f"{said}; nothing was built or pushed. Push {base}, or wait until {upstream} has {them}, then re-run"
    return "warn", f"{said}; --submit stops until {base} is pushed"

HELD_STATUSES = ("passed", "already_green", "hand_done")

def submit_status(proj, t):
    """The status a submit reads for task `t`: its result's, else pending; `passed` while a review fix is pending on it, which keeps the
    layer at its branch tip (the fix moves the branch only with work whose test passed), so no fix in flight or failed drops a submitted task."""
    f = proj / "results" / f"{t}.json"
    return "passed" if fc_reviewfix.pending(proj, t) else (json.loads(f.read_text()).get("status") if f.exists() else None) or "pending"

def held_tasks(order, statuses, finished, after=None):
    """The ids of `order` (bottom to top) a submit leaves out: each one not `finished` on Linear whose result in `statuses` is not passed, already green or done by hand, or whose `after` tasks (`after`: {id: {ids}}) include a held one, so a failed task holds back the tasks built on it and no others."""
    held = []
    for t in order:
        if t not in finished and (statuses[t] not in HELD_STATUSES or (after or {}).get(t, set()) & set(held)):
            held.append(t)
    return held

@fc_stackhold.holding_stack("registering the stack")
def register_stack(repo, proj, trunk, submit=False, preview=False, gate=None, check_only=False, overwrite=False):
    """Make the project's passed task branches one gh stack, layer by layer, without touching the user's checkout. Branches built
    in parallel from trunk are rebased onto the layer below (tasks own disjoint files, so this is normally clean; a conflict
    stops the chain there, is reported, and nothing is built or registered). The stack itself is review layers on the real base (fc_worktree.review_base: `review_base`, else the default
    branch), not one PR per task and not the project branch as a PR: groundwork and each task's tests are cut into the layers
    too, so the project branch carries nothing the layers do not; when they cannot be built (build_layers' STOP), the layers and
    the registered stack stay as they were. Nothing is pushed unless submit=True; preview=True prints each layer's
    PR title and body as submit would write them, with no gh call. A project whose fast/<project>/ branches were never pushed
    first moves onto the names a new project gets (fc_worktree.rename_legacy_branches). A base ahead of its upstream would put
    its unpushed commits into the PRs: the stack says so, and a submit stops before anything changes. `gate(repo, proj, layers,
    trunk, wt)` runs on a submit once the layers stand and before anything is pushed; the reason it returns, when it returns one,
    stops the submit the same way. `check_only` (verify's gate, #456) stands the layers exactly as a submit would, held tasks left out, and runs
    `gate` on them (whatever it returns is the caller's to read, never a STOP), then stops: no gh stack is initialised, nothing is pushed, and a
    legacy branch name is left as it is. It returns [layer branches] when the layers stood, [] when they did not (STACK_STOP says why).
    A layer changed outside compose stops it before anything changes (fc_drift.layer_edits, and pushed_over for a head on GitHub, which `overwrite` skips).
    It holds the project's stack worktree from start to end (fc_stackhold.stack_hold), so a `run` registering and a `stack` started
    in the same minute take turns instead of moving each other's checkout (#514)."""
    if why := head_problem(repo, proj) or fc_drift.layer_edits(repo, proj):  # a layer changed outside compose is never rebuilt over (#548)
        fc_layers.STACK_STOP = why
        fc_core.say(f"stack  STOP  {why}")
        return []
    if not check_only:
        fc_worktree.rename_legacy_branches(repo, proj)
    if not fc_worktree.stack_order(repo, proj):
        return []
    if pushed := fc_drift.follow_pushed(repo, proj):  # layers pushed by hand at the tips compose built are on GitHub as far as the rest of this step goes (#624)
        fc_core.say(f"stack  adopt  {', '.join(pushed)} already on GitHub at the tip compose built: recorded as pushed")
    cfg = fc_core.project_config(proj)
    base = layer_base(repo, proj, trunk)
    remote = remote_of(repo, base)  # a review base that is a remote-tracking ref (origin/testing): the PRs' base is its branch
    if remote:
        upstream, base = base, base.partition("/")[2]
    else:
        up = fc_core.sh(["git", "rev-parse", "--abbrev-ref", "--symbolic-full-name", f"{base}@{{upstream}}"], repo, check=False)
        upstream = up.stdout.strip() if up.returncode == 0 else ""
    ahead = int(fc_core.sh(["git", "rev-list", "--count", f"{upstream}..{base}"], repo).stdout) if upstream and not remote else 0
    behind = upstream_ahead(repo, base, upstream) if upstream and not ahead else 0
    level, said = base_ahead(base, upstream, ahead, submit)
    if level == "stop":
        fc_layers.STACK_STOP = said
        fc_core.say(f"stack  STOP  {said}")
        return []
    if level == "warn":
        fc_core.say(f"stack  WARN  {said}")
    held, through = [], ()
    if submit or check_only:
        metas = fc_tasks.code_tasks(fc_tasks.load_tasks(proj))
        by_id = {m["id"]: m for m in metas}
        order = fc_worktree.layer_order(metas)
        status = lambda t: submit_status(proj, t)
        after = {t: {d.strip() for d in str(by_id[t].get("after") or "").split(",") if d.strip()} for t in order}
        held = held_tasks(order, {t: status(t) for t in order}, {t for t in order if fc_tasks.linear_done(by_id[t])}, after)
        if held:
            fc_core.say(f"stack  hold  {held[0]} is {status(held[0])}; {', '.join(held)} not submitted")
            prefix = fc_worktree.task_prefix(repo, proj)
            through = [b for b in fc_worktree.stack_order(repo, proj) if b.removeprefix(prefix) in order and b.removeprefix(prefix) not in held]
            if not through:
                fc_layers.STACK_STOP = f"nothing to submit: {held[0]} is {status(held[0])}"
                fc_core.say(f"stack  STOP  {fc_layers.STACK_STOP}")
                return []
    wt = fc_worktree.stack_worktree(repo, proj, trunk)
    env = push_remote_env(repo, remote or (upstream.partition("/")[0] if upstream else ""))
    gh = lambda *args: subprocess.run(["gh", "stack", *args], cwd=wt, capture_output=True, text=True, stdin=subprocess.DEVNULL, env=env)
    rec_file, landed = proj / "layers.json", []  # recorded layers whose PR was merged: the rest is built on the base they moved
    for b in json.loads(rec_file.read_text()) if rec_file.exists() else []:
        v = subprocess.run(["gh", "pr", "view", b, "--json", "state"], cwd=wt, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if v.returncode == 0 and json.loads(v.stdout).get("state") == "MERGED":
            landed.append(b)
    built = upstream if behind or remote else base  # the ref the layers are cut on: a base behind its remote is not the one the PRs land on
    if behind and not landed:
        kept = fc_drift.pushed_base(repo, proj, upstream)  # a stack already on GitHub keeps its base: a rebuild on the newer one would push what verify never tested (#602)
        built = kept or built
        fc_core.say(f"stack  base  {base} is {behind} commit{'s' * (behind > 1)} behind {upstream}; " + (f"keeping the base {kept[:9]} the pushed layers stand on (move {base} forward to build on {upstream})" if kept else f"building on {upstream}"))
    if landed:
        built, f = fetch_landed_base(wt, base)
        if f.returncode:
            fc_layers.STACK_STOP = f"{', '.join(landed)} landed but {base} cannot be fetched from origin: {(f.stderr or f.stdout).strip()[-300:]}; nothing was built or pushed"
            fc_core.say(f"stack  STOP  {fc_layers.STACK_STOP}")
            return []
        fc_core.say(f"stack  landed {', '.join(landed)}; building on origin/{base}")
    order = fc_worktree.stack_order(repo, proj)
    if not (check_only or overwrite) and (why := fc_drift.pushed_over(repo, proj, built)):  # a layer GitHub holds at a head compose did not push is never rebuilt over (#547)
        fc_layers.STACK_STOP = why
        fc_core.say(f"stack  STOP  {why}")
        return []
    if not landed and (why := fc_drift.one_base(repo, trunk, built, order)):  # the chain and the layers stand on one base, or nothing changes (#537)
        fc_layers.STACK_STOP = why
        fc_core.say(f"stack  STOP  {why}")
        return []
    before = fc_drift.tips(repo, order)
    linear = fc_layers.linearize(repo, proj, trunk, wt, through=through)
    if not linear or fc_layers.STACK_STOP:  # a stack of the layers below the stop would leave the rest out of review
        return []
    budget = int(cfg.get("review_layer_lines") or fc_layers.REVIEW_LAYER_LINES)
    cap = stack_cap(cfg, fc_config.settings(fc_config.read_config())[1])
    layers = fc_layers.build_layers(repo, proj, built, trunk, linear, wt, budget, cap, held=held, landed=landed)
    if layers is None:
        if back := fc_drift.put_back(repo, before):  # the STOP says nothing changed: the chain rebase above must not stay
            fc_core.say(f"stack  kept  {', '.join(back)} back at the tips they had before this stack step")
        return []
    fc_drift.record_built(repo, proj, layers)
    if check_only:
        if layers and gate:
            gate(repo, proj, layers, trunk, wt)
        fc_core.sh(["git", "checkout", "-q", "--detach", trunk], wt, check=False)
        return [[l["branch"] for l in layers]] if layers else []
    stack, stack_base = ([l["branch"] for l in layers], base) if layers else (linear, trunk)
    # A stack from an earlier wave is rebuilt with the grown chain: every existing stack that holds any of these branches is
    # unstacked locally (GitHub side untouched), then one init registers the whole chain.
    for b in fc_ghstack.tracked(wt, linear + stack):
        fc_core.sh(["git", "checkout", "-q", b], wt, check=False)
        if gh("view", "--json").returncode == 0:
            gh("unstack", "--local")
    # gh stack 0.2+ refuses to init from a detached HEAD ("finding current branch: not on any branch"), and the trunk is often
    # checked out in the user's tree, so init runs from one of the stack's own branches, which it adopts in place.
    for b in stack:
        if fc_core.sh(["git", "checkout", "-q", b], wt, check=False).returncode == 0:
            break
    p = gh("init", "--base", stack_base, *stack)
    if p.returncode:
        fc_core.say(f"stack  FAIL  {' <- '.join(stack)}: {(p.stderr or p.stdout).strip()[-300:]}")
        fc_core.sh(["git", "checkout", "-q", "--detach", trunk], wt, check=False)
        return []
    fc_core.say(f"stack  ok    ({stack_base}) <- {' <- '.join(stack)}")
    for l in layers or []:
        fc_core.say(f"layer  {l['branch'].removeprefix(fc_layers.layer_prefix(repo, proj))}  {fc_layers.layer_note(l, budget)}")
    for l in layers if preview and layers else []:
        title, body, source = layer_pr(repo, proj, l, fc_tasks.code_tasks(fc_tasks.load_tasks(proj)), layers)
        fc_core.say(f"pr     {l['branch']}  {title}  [{source}]\n" + "\n".join(f"    {x}" if x else "" for x in body.splitlines()))
    for line in stale_pr_files(proj, layers) if (preview or submit) and layers else []:
        fc_core.say(f"pr     {line}")
    if submit and gate and layers and (why := gate(repo, proj, layers, trunk, wt)):
        fc_layers.STACK_STOP = why
        fc_core.say(f"stack  STOP  {why}")
        fc_core.sh(["git", "checkout", "-q", "--detach", trunk], wt, check=False)
        return []
    if submit:
        fc_core.sh(["git", "checkout", "-q", stack[-1]], wt, check=False)
        before = {b: fc_ghstack.gh_pr_text(wt, b) for b in stack}  # which PRs exist, and their text, before this submit touches anything
        if layers:  # every layer whose own diff changed since it was judged is judged again, so no PR keeps the level of what it no longer holds
            fc_prrisk.refresh(repo, proj, layers, pr_names(layers), fc_tasks.code_tasks(fc_tasks.load_tasks(proj)))
        dropped = [b for b in (json.loads(rec_file.read_text()) if rec_file.exists() else {}) if b not in landed and b not in stack] if layers else []
        if why := fc_ghstack.restack(wt, stack, fc_layers.layer_prefix(repo, proj)):
            fc_layers.STACK_STOP = why
            fc_core.say(f"stack  STOP  {why}")
            fc_core.sh(["git", "checkout", "-q", "--detach", trunk], wt, check=False)
            return []
        q = gh("submit", "--auto", *(["--open"] if fc_standing.on("pr_ready", proj) else []))  # pr_ready: false opens drafts
        fc_core.say(f"submit {'ok  ' if q.returncode == 0 else 'FAIL'}  {(q.stdout + q.stderr).strip()[-400:]}")
        if q.returncode:
            fc_layers.STACK_STOP = f"gh stack submit failed: {(q.stderr or q.stdout).strip()[-300:]}"
        elif layers:
            fc_layers.record_layers(proj, layers)
            fc_drift.record_pushed(repo, proj, stack)
        prs, bases, opened = {}, {}, []
        for b in stack if q.returncode == 0 else []:  # a real GitHub stack is one PR per layer, each on the layer below
            pr = fc_ghstack.pr_fields(wt, b, "number,baseRefName,url")
            fc_core.say(f"submit {'PR #%d on %s  %s' % (pr['number'], pr['baseRefName'], pr['url']) if pr else 'NO PR for'}  {b}")
            lay = next((l for l in layers or [] if l["branch"] == b), None)
            if pr:
                prs[b], bases[b] = pr["number"], (pr["number"], pr["baseRefName"])
                if before[b] is None:
                    opened.append(pr["number"])
            if pr and lay:
                title, body, source = layer_pr(repo, proj, lay, fc_tasks.code_tasks(fc_tasks.load_tasks(proj)), layers)
                fc_core.say(f"pr     {b}  {title}  [{source}]")
                if not fc_ghstack.write_pr_text(proj, wt, b, before[b], title, body) and before[b] is not None:  # text a person edited keeps the edit; its Risk Assessment is still compose's
                    if fc_ghstack.write_risk(wt, b, before[b], fc_prrisk.risk_lines(repo, proj, pr_names(layers)[layers.index(lay)], lay)):
                        fc_core.say(f"pr     {b}  Risk Assessment updated, the rest of the text is yours")
        if prs:
            f = proj / "results" / "prs.json"
            fc_core.atomic_write(f, json.dumps({**{b: n for b, n in (json.loads(f.read_text()) if f.exists() else {}).items() if b not in dropped}, **prs}, indent=2))
            fc_ghstack.say_dropped(wt, dropped)
            if why := fc_ghstack.wrong_bases(bases, stack, stack_base):
                fc_layers.STACK_STOP = why
                fc_core.say(f"stack  STOP  {why}")
        fc_aireview.request(repo, opened, proj)  # the PRs this submit opened ask the repo's AI reviewers, once the PR record is written
    fc_core.sh(["git", "checkout", "-q", "--detach", trunk], wt, check=False)  # free the branches for the user's checkout
    return [] if submit and fc_layers.STACK_STOP else [stack]
