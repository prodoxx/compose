import ast, json, re, sys
from pathlib import Path
import fc_ac, fc_clauses, fc_config, fc_core, fc_reads, fc_readguard, fc_routerec, fc_stale, fc_tasks, fc_linear, fc_worktree, fc_change, fc_status, fc_repos, fc_repolist, fc_designmatch, fc_framelink


def ordered(tasks, a, b):
    """Whether task `b` is reached from task `a` through `after:` links, so `b` runs before `a`."""
    deps = {m["id"]: {d.strip() for d in str(m.get("after") or "").split(",") if d.strip()} for m in tasks}
    seen, todo = set(), [a]
    while todo:
        for d in deps.get(todo.pop(), ()):
            if d == b:
                return True
            if d not in seen:
                seen.add(d); todo.append(d)
    return False

def file_clashes(tasks):
    """Files two still-open tasks own without one being reachable from the other through `after:`: {file: [task ids]}."""
    shared = {}
    for m in tasks:
        for f in m["files"]:
            shared.setdefault(f, []).append(m["id"])
    clashes = {}
    for f, ids in shared.items():
        loose = [i for i in ids if any(j != i and not ordered(tasks, i, j) and not ordered(tasks, j, i) for j in ids)]
        if loose:
            clashes[f] = loose
    return clashes

def whole_shared_tests(tasks):
    """Open tasks whose `test:` runs a whole test file another open task also writes to: {task id: {file: [the other ids]}}.
    Every writer's test is collected onto the project branch before `run`, so the file holds the other tasks' tests too, and
    they fail until those tasks land: a whole-file run fails this task's gate on code it does not own. A sharer below the task
    through `after:` has landed by then and is left out; a command with a name filter (fc_tasks.name_filter) runs its own tests only."""
    writers = {}
    for m in tasks:
        for f in m.get("protected") or []:
            writers.setdefault(f, []).append(m["id"])
    out = {}
    for m in tasks:
        if fc_tasks.name_filter(m.get("test")):
            continue
        for f in m.get("protected") or []:
            others = [i for i in writers[f] if i != m["id"] and not ordered(tasks, m["id"], i)]
            if others:
                out.setdefault(m["id"], {})[f] = others
    return out

def whole_shared_text(found):
    """The gap for each file a task runs whole while other tasks write to it."""
    return [f"`protected:` {f} also holds the tests of {', '.join(ids)}, and `test:` runs the whole file: their tests fail this task's gate "
            "until they land; filter by this task's test names (-t, -k, -run, --grep) or give each task its own file" for f, ids in found.items()]

def path_pattern(path):
    """The regex for `path` named in prose, with or without its extension, never as part of a longer path or name: the path followed
    by another extension (`x.test.ts` for `x.ts`, `.env.example` for `.env`) or a hyphen (`auth-client.ts` for `auth.ts`) is another
    file. A dotfile's suffix is part of its name: `.env.example` without it is `.env`, another file."""
    end = r"(?![\w-]|\.\w)"
    bare = "" if Path(path).stem.startswith(".") else str(Path(path).with_suffix(""))
    return rf"(?<![\w./-]){re.escape(path)}{end}" + (rf"|(?<![\w./-]){re.escape(bare)}(?![\w/-]|\.\w)" if bare and bare != path else "")

def on_base(text, path, defined):
    """Whether every name a brief's `text` uses from the Python module at `path` is already defined there at the base (`defined(path,
    name)`), so the task needs nothing the file's owner is adding. Only a brief that names the module by its names alone (`stem.name`,
    `from stem import name`) can say so: the path or a bare `import stem` says nothing of which part it needs."""
    if defined is None or Path(path).suffix != ".py":
        return False
    stem = re.escape(Path(path).stem)
    if re.search(path_pattern(path), text) or re.search(rf"(?<![\w./-]){stem}\.py\b|\bimport\s+{stem}\b", text):
        return False
    names = set(re.findall(rf"(?<![\w./-]){stem}\.([A-Za-z_]\w*)", text))
    for m in re.finditer(rf"\bfrom\s+{stem}\s+import\s+\(?([^\n)]*)", text):
        names |= {n.split()[0] for n in m.group(1).split(",") if n.split()}
    return bool(names) and all(defined(path, n) for n in names)

def base_definitions(repo, rev):
    """`defined(path, name)` for on_base: whether the Python file at `path`, as it is at `rev`, defines `name` at its top level.
    A file that is not there at `rev`, or does not parse, defines nothing."""
    seen = {}
    def names(path):
        if path not in seen:
            r = fc_core.sh(["git", "show", f"{rev}:{path}"], repo, check=False) if rev else None
            seen[path] = set()
            if r is not None and r.returncode == 0:
                try:
                    tree = ast.parse(r.stdout)
                except SyntaxError:
                    tree = ast.Module(body=[], type_ignores=[])
                for n in tree.body:
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        seen[path].add(n.name)
                    elif isinstance(n, (ast.Assign, ast.AnnAssign)):
                        seen[path] |= {x.id for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) for x in ast.walk(t) if isinstance(x, ast.Name)}
        return seen[path]
    return lambda path, name: name in names(path)

PM_RUN = re.compile(r"(?:bun|npm|pnpm|yarn)(?:\s+--?[\w-]+)*\s+run\s+([\w:.@/-]+)")

def package_scripts(check):
    """(package.json path, script) for each package script a verify `check` runs with `bun|npm|pnpm|yarn run`, in the directory a
    relative `cd` before it moves to. A `cd` it cannot follow (absolute, or out of the repo) ends what it can tell."""
    out, cwd = [], Path()
    for part in re.split(r"&&|\|\||;", check):
        part = part.strip()
        cd = re.fullmatch(r"cd\s+(\S+)", part)
        if cd:
            d = Path(cd.group(1).strip("'\""))
            if d.is_absolute() or str(d).startswith(("~", "$")) or ".." in d.parts:
                break
            cwd = cwd / d
        elif PM_RUN.match(part):
            out.append((str(cwd / "package.json"), PM_RUN.match(part).group(1)))
    return out

def base_scripts(repo, rev):
    """`has(package.json path, name)` for spec_check: whether `<pm> run name` runs at `rev`: a script of that package.json there,
    a dependency it names (a bin mostly shares its package's name), or a bin installed under the repo's `node_modules` (installs
    are git-ignored, so they are read from disk). A package.json that is not there at `rev`, or is not JSON, has nothing."""
    seen = {}
    def names(pkg):
        if pkg not in seen:
            r = fc_core.sh(["git", "show", f"{rev}:{pkg}"], repo, check=False) if rev else None
            try:
                d = json.loads(r.stdout) if r is not None and r.returncode == 0 else {}
            except ValueError:
                d = {}
            d = d if isinstance(d, dict) else {}
            seen[pkg] = {n for k in ("scripts", "dependencies", "devDependencies") for n in (d.get(k) or {})}
        return seen[pkg]
    bins = lambda pkg, name: any((Path(repo) / d / "node_modules" / ".bin" / name).exists() for d in {Path(pkg).parent, Path()})
    return lambda pkg, name: name in names(pkg) or bins(pkg, name)

def uses(text, path):
    """Whether a brief's `text` names the code at `path`: the path itself, with or without its extension, or its module called, imported or required by name.
    A bare stem is a module name only where the file name is one: `stem.name` and `import stem` for Python, `require('./stem')` for JS and TS.
    Elsewhere (a Go package, a JSON file) the stem is a word that other code or prose shares, so only the path counts."""
    stem = Path(path).stem
    by_path = path_pattern(path)
    by_module = {".py": rf"(?<![\w./-]){re.escape(stem)}\.[A-Za-z_]|\b(?:import|from)\s*{re.escape(stem)}\b"}
    for ext in (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"):
        by_module[ext] = rf"\brequire\(['\"]\./?{re.escape(stem)}\b"
    return bool(re.search("|".join(filter(None, (by_path, by_module.get(Path(path).suffix)))), text))

def missing_after(tasks, defined=None):
    """Code a task's brief or test command names that other tasks own, when the task has no `after:` path to or from any of them:
    {task id: {owner id: [files]}}. The owner named is the first to change the file. The brief states every signature its test
    asserts, so a file it names is code the test imports or calls, and the task cannot pass until the owner's change is in its worktree.
    With `defined` (base_definitions), a file whose every name the brief uses is already on the base is no dependency (on_base)."""
    code = [m for m in tasks if m.get("kind") != "design"]
    found = {}
    for m in code:
        text = f"{m.get('body') or ''}\n{m.get('test') or ''}"
        owners = {}
        for o in code:
            for f in o["files"] if o["id"] != m["id"] else ():
                if f not in m["files"] and not fc_worktree.GENERATED_RE.search(f) and uses(text, f) and not on_base(text, f, defined):
                    owners.setdefault(f, []).append(o["id"])
        for f, ids in owners.items():
            if any(ordered(tasks, m["id"], i) or ordered(tasks, i, m["id"]) for i in ids):
                continue
            first = min(i for i in ids if not any(ordered(tasks, i, j) for j in ids))  # the owner no other owner of the file comes before
            found.setdefault(m["id"], {}).setdefault(first, []).append(f)
    return found

def missing_after_text(found):
    """The lines that say what each task in `found` (from missing_after) must be `after:`."""
    return [f"{tid} names {', '.join(fs)}, which {oid} owns: add `after: {oid}`" for tid, owners in found.items() for oid, fs in owners.items()]

def cmd_tasks(a):
    """The task list as the user should review it before dispatch: id, title, files it owns, what it builds on, its test."""
    proj = fc_core.project_dir(a); repo = Path(a.repo).resolve()
    fc_linear.refresh_tasks(proj, say_stale=False)  # an edit made on Linear is what the list shows; a key-less session keeps its sync
    tasks = fc_tasks.load_tasks(proj, required=True)
    if not tasks:
        sys.exit("no tasks on Linear under this feature carry a compose block")
    # Only tasks still to land are layers or can clash; a later wave may legitimately touch a file an already-merged task owned,
    # or a page a passed design task built (a design task never merges, so passed is its finish).
    trunk_head = fc_status.project_head(repo, proj)
    facts = fc_status.branch_facts(repo, proj, trunk_head)
    finished = lambda m, st: st in ("merged", "hand_done", "already_green") or (m.get("kind") == "design" and st == "passed")
    open_tasks = [m for m in tasks if not finished(m, fc_status.task_state(repo, proj, m, trunk_head, facts)["state"].split(" ")[0])]
    # The layers in the order the chain stacks them once each has a branch: the rule stack_order applies to the branches.
    layers = fc_worktree.layer_order(fc_tasks.code_tasks(open_tasks))
    issues = fc_tasks.linear_cache(proj).get("issues") or {}
    print(f"project {proj.name}   {len(tasks)} tasks   stack order (bottom first): {' <- '.join(layers) or '-'}")
    print(f"  {'id':4} {'route':33} {'title':40} {'after':10} {'linear':9} files | protected | test")
    for m in tasks:
        r = fc_routerec.parse_route((issues.get(m.get("linear")) or {}).get("description") or "")
        route = f"{r['depth']} {r['workflow']}" if r else "-"
        after = str(m.get("after") or "").strip() or "-"
        linear = str(m.get("linear") or "").strip() or "-"
        owned = ', '.join(m['nodes']) if m.get('kind') == 'design' else ', '.join(m['files'])
        print(f"  {m['id']:4} {route:33} {m.get('title', '')[:40]:40} {after:10} {linear:9} {owned or '-'} | {', '.join(m['protected']) or '-'} | {m['test']}")
        if m.get("kind") not in ("design", "hand"):  # the kinds `route` never labels
            print(f"       proof {(r or {}).get('proof', 'unlabelled')}")
    clashes = file_clashes(open_tasks)
    if clashes:
        print("\n  WARNING two tasks own the same file (they must be one task, or one must be `after:` the other):")
        for f, ids in clashes.items():
            print(f"    {f}: {', '.join(ids)}")
    loose = missing_after_text(missing_after(open_tasks, base_definitions(repo, trunk_head)))
    if loose:
        print("\n  WARNING a task names code another task owns, with no `after:` on it (its test cannot pass until that code is in its worktree):")
        for line in loose:
            print(f"    {line}")
    whole = whole_shared_tests(fc_tasks.code_tasks(open_tasks))
    if whole:
        print("\n  WARNING a task's test runs a whole test file other open tasks write to (their tests fail its gate until they land): "
              "filter by the task's own test names (-t, -k, -run, --grep) or give each task its own file:")
        for tid, found in whole.items():
            for f, ids in found.items():
                print(f"    {tid}: {f} also holds the tests of {', '.join(ids)}")
    pages = {}
    for m in (t for t in open_tasks if t.get("kind") == "design"):
        for n in m["nodes"]:
            pages.setdefault(n.split("/")[0], set()).add(m["id"])
    page_clashes = {p: sorted(ids) for p, ids in pages.items() if len(ids) > 1}
    if page_clashes:
        print("\n  WARNING two design tasks own the same page (one page per task):")
        for p, ids in page_clashes.items():
            print(f"    {p}: {', '.join(ids)}")
    big = [(m["id"], why) for m in open_tasks if (why := too_big(m, fc_routerec.task_proofs((issues.get(m.get("linear")) or {}).get("description") or "")))]
    if big:
        print("\n  WARNING TASK TOO BIG: split it before `run`; a task is one tiny change a fast model finishes in one short turn:")
        for tid, why in big:
            print(f"    {tid}: {why}")
    many = [(k, more) for k, v in issues.items() if (v.get("status") or "").lower() not in fc_tasks.CANCELED and (more := fc_tasks.extra_blocks(v.get("description")))]
    if many:  # the list above shows the first block of each: say so, the way `spec-check` does
        print("\n  WARNING an issue holds more than one compose block (the list shows the first; `spec-check` fails it):")
        for k, more in many:
            print(f"    {k}: {more}")
    fc_ac.print_map(issues, lambda desc: ", ".join(f"AC{n} {label}" for n, label in (fc_routerec.story_proofs(desc) or {}).items()) or "unlabelled")
    big_stories = [(k, len(fc_tasks.parse_criteria(v.get("description") or "")))
                   for k, v in issues.items()
                   if (v.get("status") or "").lower() not in fc_tasks.CANCELED and not fc_tasks.task_from_issue(dict(v, id=k))
                   and not fc_tasks.hand_task(v)]
    if any(n > 5 for _, n in big_stories):
        print("\n  WARNING STORY TOO BIG: split it into thinner stories before cutting its tasks:")
        for k, n in big_stories:
            if n > 5:
                print(f"    {k}: {n} criteria (max 5)")
    # Waves are what `run` still dispatches: an unmerged passed layer can still clash above, but it never runs again.
    to_run = [m for m in open_tasks if not fc_tasks.task_finished(proj, m)]
    stuck = [m["id"] for m in to_run if fc_framelink.no_file(proj, m)]
    if stuck:  # `run` stops each at its start (#523); spec-check fails it
        print(f"\n  WARNING {', '.join(stuck)}: {fc_framelink.NO_FILE}: {fc_framelink.NO_FILE_FIX} (run stops the task at its start)")
    waves = run_waves(to_run)
    if waves:
        print(f"\n  run waves (each wave in parallel): {'  then  '.join(', '.join(w) for w in waves)}")
    if len(to_run) >= 3 and len(waves) > len(to_run) / 2:
        print(f"\n  WARNING SERIAL CHAIN: {len(to_run)} tasks run in {len(waves)} waves, mostly one after another. Keep an `after:` "
              "(blocked-by) only where a task needs another task's code or file; the stack puts a task above its `after:` tasks and orders the rest by id, so review order needs no `after:`.")
        sys.exit(1)  # the team lead cuts every `after:` that is not a real code need before 3b


def run_waves(tasks):
    """The tasks grouped as `run` dispatches them when every task passes: a task waits only for its `after:` tasks in the list."""
    ids = {m["id"] for m in tasks}
    deps = {m["id"]: {d.strip() for d in str(m.get("after") or "").split(",") if d.strip() in ids} for m in tasks}
    waves, done = [], set()
    while len(done) < len(deps):
        wave = sorted(t for t, d in deps.items() if t not in done and d <= done)
        if not wave:  # a cycle in `after:`; `run` would mark these blocked
            break
        waves.append(wave)
        done |= set(wave)
    return waves

def kind_at(repo, path, rev="HEAD"):
    """What `path` is at `rev` of the checkout `repo`: "blob" for a file, "tree" for a directory, None when it is not there."""
    try:
        r = fc_core.sh(["git", "cat-file", "-t", f"{rev}:{path}"], repo, check=False)
    except OSError:  # the checkout is gone since the path map was read
        return None
    return r.stdout.strip() if r.returncode == 0 else None

def other_repos(repos):
    """{name: path} of the listed repos other than this one that are checked out here (repos, a fc_repos.Known)."""
    return {n: p for n, p in repos.paths.items() if not (repos.own and fc_repos.same(n, repos.own))}

def listed_repo(meta, repos):
    """How the project's list `repos` (a fc_repos.Known) spells the repo the task names, None when it names none or one off the list."""
    r = meta.get("repo") or ""
    return next((n for n, _ in repos.listed if fc_repos.same(n, r)), None) if r else None

def task_repo(meta, repos, made=None):
    """(the repo whose tasks `meta` is checked with, its gaps against the project's list `repos`, a fc_repos.Known). The repo is None, this
    one, for this repo's task and for a task whose repo is unusable, which its gap names, so the rules across tasks still see it. Another
    repo's task must find each path it reads, a file, and each it deletes, a file or a directory (`run` deletes with `git rm -r`), at the
    HEAD of that repo's checkout, which its other checks read too: this repo's tree says nothing of it. A path a task of that repo makes
    (`made`, {listed name casefolded: the `files:` of its tasks}) counts as there, a directory when a file it makes is under it: spec-check
    run in that repo passes it, and the planner passes spec-check in one repo for the whole story."""
    names, r = ", ".join(n for n, _ in repos.listed), meta.get("repo") or ""
    listed = listed_repo(meta, repos)
    if not repos.listed:
        return None, ["the project lists no repos: run compose linear project in each checkout"]
    if not r or listed is None:
        return None, [f"no `repo:`: name {'one of ' if len(repos.listed) > 1 else ''}{names}" if not r else f"`repo: {r}` is not in the project's Repos ({names})"]
    if repos.own and fc_repos.same(listed, repos.own):
        return None, []
    at = next((p for n, p in other_repos(repos).items() if fc_repos.same(n, listed)), None)
    if at is None:
        return None, [f"`repo: {r}` is not on this machine: run `compose linear project` in its checkout"]
    plain = [path for rev, path in map(fc_reads.split, meta.get("reads") or []) if rev is None and not fc_reads.invalid(path)]
    wanted = [("delete", path, ("blob", "tree")) for path in meta["delete"]] + [("reads", path, ("blob",)) for path in plain]
    mine = (made or {}).get(listed.casefold(), set())
    def there(key, path, kinds):
        p = path.rstrip("/")
        return p in mine or (key == "delete" and any(f.startswith(p + "/") for f in mine)) or kind_at(at, p) in kinds
    return listed, [f"`{key}:` {path} is not in {listed}" for key, path, kinds in wanted if not there(key, path, kinds)]

def spec_check(data, checks=(), defined=None, scripts=None, repos=None, bases=None, unnamed=True, proj=None):
    """(ok, issue id, level, gaps) for the feature, then every non-canceled issue: a story or a task. `checks` are
    verify.json's: a task whose `test:` is one of them runs the whole suite after every implementer turn. `defined` says what
    the base already has (base_definitions), so a task naming only that code needs no `after:`. `scripts` (base_scripts) says
    which package scripts the base runs: a check that runs one a task adds fails on every layer below that task's, so the task
    that adds it is `kind: toolchain`, whose layer goes below groundwork. With `repos` (fc_repos.Known) each task names a repo of
    the project's list that is checked out here, and the rules across tasks hold within each repo, whose files, stack and waves are
    its own: a blocked-by on another repo's task holds the task and never stacks, so it is no `after:`. `bases` is {name: defined}
    for the other repos; verify.json's checks, and so `scripts`, are this repo's, so only this repo's tasks are held to them. With
    `unnamed` False a task with no `repo:` is a gap only when a task of the set names a repo: the list was not read, so nothing else says
    the project has more than one. `proj` is the project's directory, whose stored Figma file a task with `figma_nodes:` and no `figma:`
    line reads (fc_framelink.node_file); `--stdin` names no project, so nothing says whether that file exists and the check is skipped."""
    suite = {" ".join(c.split()) for c in checks}
    issues = [i for i in data["issues"] if (i.get("status") or "").lower() not in fc_tasks.CANCELED]
    tasks = [t for t in (fc_tasks.task_from_issue(i) for i in issues) if t]
    made = {}
    for t in tasks if repos else ():
        if name := listed_repo(t, repos):
            made.setdefault(name.casefold(), set()).update(t["files"])
    def place(t):  # a Done task is merged, maybe before the project listed its repos: never checked for its repo, grouped with it still
        home, gaps = task_repo(t, repos, made) if repos else (None, [])
        free = not t["repo"] and not unnamed and not any(x["repo"] for x in tasks)
        return home, [] if fc_tasks.linear_done(t) or free else gaps
    placed = {t["id"]: place(t) for t in tasks}
    out = []
    desc = (data["feature"].get("description") or "")
    gaps = []
    for name, fix in (("Not yet specified", "answer its open questions with `compose decide`, or say `None`"),
                      ("Open questions", "the design is approved only once they are answered and the section is empty or says `None`")):
        held = next((l.strip() for l in fc_change.map_section(desc, name).splitlines() if l.strip() and not fc_core.says_none(l)), "")  # an absent or empty section, or one whose every line says None, is settled
        if held:
            gaps.append(f"`## {name}` holds {held}: {fix}")
    if "### Codebase brief" not in desc:
        gaps.append("no `### Codebase brief` section")
    if "### Grounding brief" not in desc:
        gaps.append("no `### Grounding brief` section: run `compose ground build` and write it under the feature's Notes")
    if "## Plan" not in desc:
        gaps.append("no `## Plan` section")
    by_issue = {t["linear"]: t["id"] for t in tasks}
    home = lambda tid: placed[tid][0]
    tasks = [dict(t, after=",".join(by_issue[b["id"]] for b in t["blocked_by"] if b["id"] in by_issue and home(by_issue[b["id"]]) == home(t["id"])))
             for t in tasks]
    groups = {}
    for t in tasks:
        groups.setdefault(home(t["id"]), []).append(t)
    loose, whole, chains = {}, {}, []
    for name, mine in groups.items():
        clashes = file_clashes(mine)
        if clashes:
            detail = "; ".join(f"{f}: {', '.join(ids)}" for f, ids in clashes.items())
            gaps.append(f"two tasks{f' of {name}' if name else ''} own the same file (they must be one task, or one must be `after:` the other): {detail}")
        loose.update(missing_after(mine, defined if name is None else (bases or {}).get(name)))
        to_run = [t for t in mine if (t["linear_state"] or "").lower() not in ("in review", "done")]  # a passed or merged layer never runs again
        waves = run_waves(to_run)
        whole.update(whole_shared_tests(to_run))
        if len(to_run) >= 3 and len(waves) > len(to_run) / 2:
            chains.append(f"serial chain{f' in {name}' if name else ''}: {len(to_run)} tasks run in {len(waves)} waves, mostly one after another")
    here = groups.get(None, [])
    for pkg, script in dict.fromkeys(ps for c in checks for ps in package_scripts(c)) if scripts else ():
        if scripts(pkg, script):
            continue
        c = next(c for c in checks if (pkg, script) in package_scripts(c))
        owners = sorted(t["id"] for t in here if pkg in t["files"])
        if not owners:
            gaps.append(f"verify check `{c}` runs {script}, which {pkg} does not define on the base, and no task adds it: "
                        "put it in the `kind: toolchain` task that sets its tool up, or drop the check")
        elif not any(t["kind"] == "toolchain" for t in here if t["id"] in owners):
            gaps.append(f"verify check `{c}` runs {script}, which {pkg} does not define on the base: make the task of {', '.join(owners)} "
                        "that sets its tool up `kind: toolchain`, so its layer goes below groundwork and every layer can run the check")
    gaps += chains
    gaps += fc_stale.stale({"id": data["feature"]["id"], "description": desc})  # a sync carries no label or state of the feature: judged by what it holds
    gaps += fc_clauses.gaps(desc, data["feature"]["id"], issues)  # a decision clause no criterion covers (#576)
    gaps += fc_clauses.prototype_gaps(desc, [i.get("description") or "" for i in issues if not fc_tasks.task_from_issue(i) and not fc_tasks.hand_task(i) and (i.get("status") or "").lower() != "done"])
    out.append((not gaps, data["feature"]["id"], "feature", gaps))
    story_task = any("parentId" in i for i in data["issues"])
    for i in issues:
        meta = fc_tasks.task_from_issue(i)
        desc = i.get("description") or ""
        bullets = fc_tasks.parse_criteria(desc)
        if meta:
            gaps = list(placed[meta["id"]][1])
            built = (meta.get("linear_state") or "").lower() in ("in review", "done")  # a built task is judged on its code, not on a brief nobody builds from again
            if more := fc_tasks.extra_blocks(desc):  # a write that held a block once added another (#454); a reroute does not (#485)
                gaps.append(more + "; keep the one you mean and write the whole body with `compose linear update <id> --description`")
            if why := too_big(meta, fc_routerec.task_proofs(desc)):
                gaps.append(f"too big: {why}")
            if len(bullets) > 5:
                gaps.append(f"{len(bullets)} bullets under `## Acceptance criteria` (max 5)")
            if meta["kind"] == "design":  # it names its Figma page and frames, and its test is the judge
                if not meta["nodes"]:
                    gaps.append("empty `nodes:`")
            else:
                if not meta["files"] and not meta["delete"]:
                    gaps.append("empty `files:`")
                proofs = fc_routerec.task_proofs(desc)
                unwritten = (not meta["protected"] and not meta["delete"] and meta.get("route") != "check-only" and meta["kind"] != "hand"
                             and (proofs is None or fc_routerec.parse_route(desc).get("workflow") == "test-first"))  # else no writer's test is due: it deletes, a pin or its labels say how it is proven, or it is built by hand
                if unwritten:
                    gaps.append("empty `protected:`")
                if not unwritten and not built:
                    gaps += label_gaps(meta, proofs)
                if meta["figma_nodes"] and not built and not any(fc_designmatch.MEASURED.search(b) for b in bullets):  # criteria of words alone let a build with none of the node's styling pass (#496)
                    gaps.append(f"`figma_nodes:` and no acceptance criterion states a value measured on node {', '.join(meta['figma_nodes'])}: add one with the wrapper's fill "
                                "as a hex and its border, radius or padding in px (and the variant of each component it places), so the look is in the brief")
                if proj and not built and fc_framelink.no_file(proj, meta):  # `run` stops the task at its start (#523)
                    gaps.append(f"{fc_framelink.NO_FILE}: {fc_framelink.NO_FILE_FIX} (run stops the task at its start)")
            gaps += [f"`reads:` {e} must be {fc_reads.invalid(e)}" for e in meta.get("reads") or [] if fc_reads.invalid(e)]
            gaps += missing_after_text({meta["id"]: loose[meta["id"]]} if meta["id"] in loose else {})
            after = next((t["after"] for t in tasks if t["id"] == meta["id"]), "")
            if meta["kind"] == "toolchain" and after:
                gaps.append(f"`kind: toolchain` sets up the tools every layer runs, so its layer is the bottom one: drop its `after:` (blocked-by {after})")
            if " ".join(meta["test"].split()) in suite and home(meta["id"]) is None:
                gaps.append(f"`test:` is the verify check `{meta['test']}`, the whole suite: run only this task's test (its file, or a name filter)")
            gaps += whole_shared_text(whole.get(meta["id"], {}))
            if re.search(r"(?i)contract\.md|\b(?:from|in|per|see) the (?:groundwork )?contract\b", desc):
                gaps.append("the brief points at the contract, which implementers never see: state its signatures and exact lines in the brief")
            gaps += scenario_gaps(desc, None if meta["protected"] or built else fc_routerec.task_proofs(desc))
            gaps += beyond_implementer(meta, desc)
            gaps += [] if (meta.get("linear_state") or "").lower() in ("in review", "done") else fc_clauses.departure(data["feature"].get("description") or "", desc)  # "keep the existing X" against a decision to follow a prototype (#576)
            out.append((not gaps, i["id"], "task", gaps))
        elif fc_tasks.hand_task(i):
            out.append((True, i["id"], "hand task", []))
        elif (i.get("status") or "").lower() == "done":
            continue  # a finished story has nothing left to specify: its criteria and tasks may never have been written
        else:
            gaps = []
            if not bullets:
                gaps.append("no bullet under `## Acceptance criteria`")
            if len(bullets) > 5:
                gaps.append(f"too big: {len(bullets)} criteria under `## Acceptance criteria` (max 5)")
            if story_task and not any(j.get("parentId") == i["id"] for j in issues if fc_tasks.task_from_issue(j) or fc_tasks.hand_task(j)):
                gaps.append("no task carries this story as its parentId (cut its code, dependency and toolchain changes into tasks)")
            gaps += fc_ac.gaps(desc, [j.get("description") or "" for j in issues if j.get("parentId") == i["id"]])
            gaps += fc_clauses.gaps(desc, i["id"], issues)
            gaps += fc_stale.stale(i)
            out.append((not gaps, i["id"], "story", gaps))
    return out

def cmd_spec_check(a):
    """The feature, its stories, and its tasks against the spec: one PASS or FAIL line each, exit 1 on any FAIL.
    The base is the project's head, or the repo's HEAD for --stdin, which names no project. With a Linear key and a linked project the
    repo is listed in it first (fc_repolist.ensure, which returns the list it read), and every repo's task the sync read (the cache's issues
    hold them all) is checked against that list, each other repo's at the HEAD of its checkout here; --stdin reads no list. Without
    the key or the project, spec-check says the list went unchecked and checks this repo's tasks alone, never mixed with the ones the sync
    set aside, each held to this repo's name (fc_repos.repo_name), none with no name at all; a task naming no repo fails there only on the
    boundary sync holds it on: some task names a repo, or the list held several repos when this checkout last read it."""
    repo = Path(a.repo).resolve()
    repos, unnamed = None, True
    if a.stdin:
        try:
            d = json.loads(sys.stdin.read())
        except ValueError as e:
            sys.exit(f"spec-check: stdin is not JSON ({e}); expected {fc_tasks.SYNC_SHAPE}")
        checks, base = [], "HEAD"
        if isinstance(d, dict) and isinstance(d.get("issues"), list) and all(isinstance(i, dict) for i in d["issues"]):
            d = fc_tasks.piped(d)  # the states as sync --stdin reads them: Duplicate and Won't Do are canceled
    else:
        proj = fc_core.project_dir(a)
        unread = fc_repolist.unread(repo)
        def asked(fn):
            try:
                return fn(repo)
            except (RuntimeError, OSError) as e:  # a Linear or link file error, as `compose linear` exits on one
                sys.exit(f"spec-check: {e}")
        if not unread:
            repos = asked(fc_repolist.ensure)
        fc_linear.refresh_tasks(proj, say_stale=False)
        aside = set()
        if unread:  # the list cannot be read: check this repo's tasks alone, against this repo's own name
            print(f"spec-check: the project's repo list was not checked ({unread})")
            aside = {t["linear"] for t in fc_tasks.elsewhere(proj)}
            own = fc_repos.repo_name(repo)
            repos = fc_repos.Known(own, [(own, "")], {}) if own else None
            unnamed = bool(aside) or fc_repos.listed_count(repo) > 1  # the sync's boundary: a task it set aside names a repo
        fc_tasks.load_tasks(proj, required=True)
        cache = fc_tasks.linear_cache(proj)
        d = {"feature": cache.get("feature") or {},
             "issues": [dict(v, id=k) for k, v in (cache.get("issues") or {}).items() if k not in aside]}
        checks, base = fc_core.project_config(proj).get("checks", []), fc_status.project_head(repo, proj)
    defined = base_definitions(repo, base)
    bases = {n: base_definitions(p, "HEAD") for n, p in other_repos(repos).items()} if repos else {}
    bad = False
    for ok, ident, level, gaps in spec_check(d, checks, defined, base_scripts(repo, base), repos, bases, unnamed, None if a.stdin else proj):
        print(f"{'PASS' if ok else 'FAIL'} {ident} {level}" + (f": {'; '.join(gaps)}" if gaps else ""))
        bad = bad or not ok
    if bad:
        sys.exit(1)

def label_gaps(meta, proofs):
    """Where a task's `files:` and `test:` disagree with its criteria's labels `proofs`; [] for an unlabelled task, one with a protected test and one that only deletes."""
    if proofs is None or meta["protected"] or not meta["files"]:
        return []
    if tested := [str(n) for n, p in enumerate(proofs, 1) if p == "test"]:
        return [] if fc_reads.tests_run(meta["files"], meta["test"]) else [
            f"criteri{'on' if len(tested) == 1 else 'a'} {', '.join(tested)} {'is' if len(tested) == 1 else 'are'} labelled `test`: name the unit's test file in `files:` and run it in `test:`"]
    own = [f for f in meta["files"] if fc_reads.test_file(f)]
    new_case = re.match(r"grep\s+-q", meta["test"]) and any(fc_reads.test_file(w.strip("'\"")) for w in meta["test"].split())
    drop = f"drop {', '.join(own)} from `files:` and " if own else ""
    return [f"no criterion of this task is labelled `test`: {drop}make `test:` an existing check"] if own or new_case else []

def scenario_gaps(desc, proofs=None):
    """The gaps a task's ```scenarios block has against its acceptance criteria: each scenario's required keys and the ids, which are the
    criteria labelled `test` in `proofs`, or every criterion with None."""
    scenarios = fc_tasks.parse_scenarios(desc)
    if scenarios is None:
        return []
    keys = ("id", "scenario", "given", "when", "then", "test_type", "oracle")
    gaps = [f"scenario {n} lacks {', '.join(k for k in keys if not sc.get(k))}"
            for n, sc in enumerate(scenarios, 1) if any(not sc.get(k) for k in keys)]
    for line in fc_tasks.scenarios_block(desc).splitlines():  # parse_scenarios joins these onto the value above, so say so
        m = re.match(r"^([A-Za-z][A-Za-z0-9_]*):", line)
        if m and not re.match(r"^[a-z_]+:", line):
            fix = m.group(1).lower()
            gaps.append(f"scenario line `{line.strip()}` is read as more text of the key above it: a key is lowercase letters and _"
                        + (f" (`{fix}:`)" if re.fullmatch(r"[a-z_]+", fix) else ""))
    ids = [sc.get("id") or "?" for sc in scenarios]
    k = len(fc_tasks.parse_criteria(desc))
    want = [str(n) for n in range(1, k + 1) if proofs is None or proofs[n - 1:n] == ["test"]]
    if ids != want and len(want) < k:
        gaps.append(f"scenario ids {', '.join(ids) or 'none'} do not match the criteria labelled `test` (expected {', '.join(want) or 'none'})")
    elif ids != want:
        gaps.append(f"scenario ids {', '.join(ids) or 'none'} do not match the {k} criteria (expected 1 to {k})")
    return gaps

MAX_TASK_FILES, MAX_TASK_BRIEF = 2, 2500  # the size the fast implementers pass first try; bigger ones are where they miss

def too_big(meta, proofs=None):
    """Why a task is too big for one fast turn, or None. Cheap signals only: files it owns and the length of its brief.
    A lockfile it names is regenerated, not written, so it counts toward neither the cap nor the branch's lines. The test file a `test` label in `proofs` asks for is outside the cap too.
    A hand task is never dispatched, so no implementer reads its brief or misses on its size."""
    if meta.get("kind") == "hand":
        return None
    why = []
    owned = [f for f in meta["files"] if not fc_worktree.GENERATED_RE.search(f) and f not in (fc_reads.tests_run(meta["files"], meta["test"])[:1] if "test" in (proofs or ()) else ())]
    if len(owned) > MAX_TASK_FILES:
        why.append(f"owns {len(owned)} files (max {MAX_TASK_FILES})")
    if len(meta.get("body") or "") > MAX_TASK_BRIEF:
        why.append(f"brief is {len(meta['body'])} chars (max {MAX_TASK_BRIEF})")
    return "; ".join(why) or None


BINARY_RE = re.compile(r"(?i)\.(png|jpe?g|gif|webp|ico|icns|bmp|pdf|woff2?|ttf|otf|eot|zip|gz|tgz|mp3|mp4|mov|wav|wasm|jar|so|dylib|exe|bin|sqlite|db)$")
MOVES_RE = re.compile(r"(?:git\s+(?:mv|rm)|rm|mv)\s+\S")
INSTALLS_RE = re.compile(r"(?:cd\s+\S+\s+&&\s+)?(bun|npm|pnpm|yarn|uv|pip3?|pipx|poetry)\s+(?:install|i|add|remove|rm|uninstall|update|upgrade|up|lock|sync)\b")
REMOVES_RE = re.compile(r"(?i)(?<!not )(?<!never )(?<!n't )\b(?:delete|remove)[sd]?\s+(?:the\s+)?(?:(?:old|stale|unused|whole)\s+)?(?:(?:files?|tests?|directory|folder|scripts?)\s+)?"
                        r"((?:`[^`\n]+`(?:\s*,?\s*(?:and\s+)?)?)+)")
FILE_RE = re.compile(r"(?![/-])[^\s*:(){}$<>|]*/(?:[^\s*:(){}$<>|/]+\.[A-Za-z0-9]{1,6})?")


def beyond_implementer(meta, desc):
    """What the brief of a dispatched task asks for that no implementer can do, each with the route that can: an implementer writes the
    text files its `files:` name and runs nothing but a listed package manager's own commands (fc_readguard). The CLI's own sections, the
    fenced blocks and the task's `test:` (which compose runs) are not the brief's asks."""
    if meta["kind"] in ("hand", "design"):
        return []
    text = re.sub(r"(?ms)^```.*?^```[ \t]*$|^## (?:Route|Evidence)\n.*?(?=^## |\Z)", "", desc)
    spans = [x.strip() for x in re.findall(r"`([^`\n]+)`", text) if x.strip() not in meta["test"]]
    hand, gaps = "make it a `kind: hand` task (docs/tasks.md)", []
    if made := [f for f in meta["files"] if BINARY_RE.search(f)]:
        gaps.append(f"`files:` names {', '.join(made)}, which only a program can make, and an implementer writes text: {hand}")
    if moves := [x for x in spans if MOVES_RE.match(x)]:
        gaps.append(f"the brief asks for {', '.join(f'`{x}`' for x in moves)}, and an implementer cannot delete or rename a file: put a file it removes under `delete:` "
                    f"(a rename is `delete:` the old path, `files:` the new one, and `reads: <rev>:<old path>` when its content moves), or {hand}")
    under = lambda path: any(path.rstrip("/") == d.rstrip("/") or path.startswith(d.rstrip("/") + "/") for d in meta["delete"])
    gone = [x for m in REMOVES_RE.finditer(text) for x in re.findall(r"`([^`\n]+)`", m.group(1)) if FILE_RE.fullmatch(x) and not under(x)]
    if gone:
        gaps.append(f"the brief has the implementer delete {', '.join(dict.fromkeys(gone))}, which it cannot: name each under `delete:` and `run` removes it")
    names = {Path(f).name for f in meta["files"]}
    mine = sorted(m for m, pkg in fc_readguard.PACKAGE_FILE.items() if pkg in names or any(fc_readguard.LOCK_MANAGERS.get(n) == m for n in names))
    locked = sorted({fc_readguard.LOCK_MANAGERS[n] for n in names if n in fc_readguard.LOCK_MANAGERS}) or mine
    never, unnamed, refused = [], [], []
    for x in spans:
        if not (m := INSTALLS_RE.match(x)):
            continue
        if m.group(1) not in fc_readguard.COMMANDS:
            never.append(x)
        elif m.group(1) not in mine:
            unnamed.append(x)
        elif not fc_readguard.install(x, "/clone", mine):
            refused.append(x)
    quoted = lambda xs: ", ".join(f"`{x}`" for x in xs)
    if never:
        gaps.append(f"the brief asks for {quoted(never)}, which no implementer may run: {hand}")
    if unnamed:
        gaps.append(f"the brief asks for {quoted(unnamed)}, which this task may not run: name the package file and its lockfile in `files:` (docs/tasks.md)")
    if refused:
        gaps.append(f"the brief asks for {quoted(refused)}, which the implementer's sandbox refuses: with these `files:` it may run only {fc_readguard.allowed(locked)}; for anything else {hand}")
    return gaps
