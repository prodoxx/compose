"""`compose ground`: builds a temporary per-feature index of the Linear tickets, documents, PRs and branches relevant to a feature, prints the short brief a planner reads,
and answers questions about the index. The index lives at <proj>/results/ground/<feature>/: index.json {feature, built_at, items, edges, failures, terms, project},
left-out.jsonl (what was read and left out, with why) and findings.jsonl. One failing source never fails a build: it is named in the brief's first line.
Linear being down for the feature itself is the only fatal case."""
import json, re, shutil, sys, time
from pathlib import Path
import fc_change, fc_core, fc_groundfilter as gf, fc_groundlinks as gl, fc_groundsrc as gs, fc_herdr, fc_repolist, fc_repos, fc_tasks, fc_trailpack

MAX_LINES = 40
LINE_CHARS = 160
SECTIONS = (("Related open work", lambda i: i["kind"] == "issue" and i["state_type"] not in ("completed", "canceled")),
            ("Done work and the decisions it shipped", lambda i: i["state_type"] in ("completed", "merged")),
            ("Work in flight on the same files", lambda i: i["state_type"] in ("open", "unmerged")),
            ("Documents that bind the feature", lambda i: i["kind"] == "doc"))

def index_dir(proj, feature): return Path(proj) / "results" / "ground" / feature

def _one_line(s, n=LINE_CHARS):
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[:n - 3] + "..."

def _jsonl(rows): return "".join(json.dumps(r) + "\n" for r in rows)

def _read_jsonl(path):
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()] if path.exists() else []

def _repos(repo):
    """{owner/name: local path or None} for the repos the project lists, None where one is not checked out here; this repo alone when there is no list."""
    try:
        k = fc_repolist.known(repo)
        own = k.own
    except (Exception, SystemExit):
        k = own = None
    if not k or not k.listed: return {own or Path(repo).name: str(repo)}
    repos = {n: k.paths.get(n) for n, _ in k.listed}
    for n in repos:
        if own and fc_repos.same(n, own): repos[n] = str(repo)
    return repos

def _tree(proj, feature):
    """The feature, its epic, stories and tasks, as the last sync stored them."""
    c = fc_tasks.linear_cache(proj)
    ids = {feature, (c.get("feature") or {}).get("parentId")} | set(c.get("issues") or {}) | {t.get("linear") for t in c.get("tasks") or []}
    return {i for i in ids if i}

def _feature(feature):
    missing = f"compose ground: feature {feature} not found in Linear"
    try: f = gs.issue_item(feature)
    except (Exception, SystemExit) as e:
        if "entity not found" in str(e).lower(): sys.exit(missing)  # Linear answers an unknown id with "Entity not found: Issue"
        sys.exit(f"compose ground: Linear is not reachable, so the feature {feature} cannot be read: {gs._why(e)}")
    if not f: sys.exit(missing)
    return f

def _keep_finding(f, kept):
    """A stale finding stays when its subject is kept (its canceled parent or merged PR may not be); a conflict, when every item it rests on is."""
    return f["subject"] in kept if f["kind"] == "stale" else all(i in kept for i in f["ids"])

def build(proj, repo, feature):
    f = _feature(feature)
    print("compose ground: reading Linear, GitHub and each repo's branches; this takes minutes on a repo with thousands of branches", file=sys.stderr, flush=True)
    feat = {"title": f["title"], "description": f["text"]}
    files = set(gs._files_in(fc_change.map_section(f["text"], "Codebase brief")))
    tree, repos = _tree(proj, feature), _repos(repo)
    def terms_for(corpus): return gf.key_terms(feat, [i for i in corpus if i["id"] != feature])
    items, failures = gs.gather(f["project"], repos, terms_for, tree)
    terms = terms_for(items)
    every = gl.connect(items)  # over everything read, so a canceled parent is visible; only what touches a kept item is kept below
    found = gl.findings(items, every, time.time())
    kept, left = gf.split(items, tree, files, terms, f["project"])
    left += [{"id": n, "kind": "branch", "why": "repo not checked out here"} for n, p in repos.items() if not p]
    keep = {i["id"] for i in kept}
    edges = [e for e in every if e["from"] in keep and e["to"] in keep]
    found = [x for x in found if _keep_finding(x, keep)]
    index = {"feature": feature, "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "items": kept, "edges": edges, "failures": failures, "terms": terms, "project": f["project"]}
    d = index_dir(proj, feature)
    shutil.rmtree(d, ignore_errors=True)  # this feature's earlier index only
    d.mkdir(parents=True)
    _save(d, index)
    fc_core.atomic_write(d / "left-out.jsonl", _jsonl(left))
    fc_core.atomic_write(d / "findings.jsonl", _jsonl(found))
    return index

def _save(d, index): fc_core.atomic_write(d / "index.json", json.dumps(index, indent=1))

def _line(i):
    out = f"- {i['id']} {i['state']} {i['title']} {i['url']}".replace("  ", " ")
    if i["state_type"] in ("completed", "merged"):
        d = next(iter(gf.live_decisions(i.get("text") or "")), "")
        if d: out += f" - decision: {d}"
    return _one_line(out)

def brief(index, findings, left_out, hints):
    """At most MAX_LINES lines: the failed sources, then each non-empty section with as many of its lines as fit (its heading counts the rest), then the hints and the left-out count."""
    feature = index["feature"]
    head = [_one_line(f"Sources that failed (the rest is read): {'; '.join(index['failures'])}", 300)] if index["failures"] else []
    items = gf.ranked([i for i in index["items"] if i["id"] != feature])
    secs = [(name, [_line(i) for i in items if test(i)]) for name, test in SECTIONS]
    secs.insert(4, ("Stale or conflicting", [_one_line(f"- {x['kind']} {x['subject']}: {'; '.join(x['evidence'])}. {x['recommendation']} {' '.join(x['links'])}") for x in findings]))
    secs.append(("Hints from past sessions", [_one_line(f"hint: {l}") for l in (hints or "").splitlines() if l.strip()]))
    secs = [s for s in secs if s[1]]
    room, shown = MAX_LINES - len(head) - 1 - len(secs), [0] * len(secs)
    while room > 0 and any(n < len(s[1]) for n, s in zip(shown, secs)):  # one line to each section in turn, so none is crowded out
        for k, s in enumerate(secs):
            if room > 0 and shown[k] < len(s[1]): shown[k], room = shown[k] + 1, room - 1
    out = list(head)
    for n, (name, lines) in zip(shown, secs):
        out += [name + (f" (+{len(lines) - n} more)" if n < len(lines) else "")] + lines[:n]
    return "\n".join(out + [f"left out: {left_out} items (results/ground/{feature}/left-out.jsonl)"])

def _fetch(repo, index, query, matched):
    """The item a query names that the index lacks, read from its source: an issue id or PR#<n>, or (when nothing in the index matched) an exact document title. None when it names none."""
    q = query.strip()
    if gl.ID_TOKEN.fullmatch(q): return gs.issue_item(q.upper())
    if m := re.fullmatch(r"PR#(\d+)", q, re.I):  # shortcut: the first repo of the project's list, which is this one when it lists none
        name, path = next(iter(_repos(repo).items()))
        return gs.pull_request(name, path, int(m.group(1)))
    return None if matched else next((d for d in gs.documents(index["project"], []) if d["title"] == q), None)

def _matches(index, q):
    """The items that hold every word of the query, in any order and case, in their id, title, files or text."""
    words = q.lower().split()
    hay = lambda i: "\n".join([i["id"], i["title"], *i["files"], i.get("text") or ""]).lower()
    return [i for i in index["items"] if words and all(w in hay(i) for w in words)]

def ask(proj, repo, feature, query):
    d = index_dir(proj, feature)
    if not (d / "index.json").exists(): build(proj, repo, feature)
    index = json.loads((d / "index.json").read_text())
    if not any(i["id"].lower() == query.strip().lower() for i in index["items"]):
        try: new = _fetch(repo, index, query, _matches(index, query))
        except (Exception, SystemExit) as e: return [f"could not read {query} from its source: {gs._why(e)}"]
        if new:
            index["items"].append(new)
            index["edges"] = gl.connect(index["items"])
            _save(d, index)
            left = [r for r in _read_jsonl(d / "left-out.jsonl") if r["id"] != new["id"]]
            fc_core.atomic_write(d / "left-out.jsonl", _jsonl(left))
    out = []
    for i in gf.ranked(_matches(index, query)):
        out.append(f"{i['kind']} {i['id']} {i['state']} {i['title']} {i['url']} (read {i['read_at']})")
        out += [f"  -> {e['to'] if e['from'] == i['id'] else e['from']} {e['why']}" for e in index["edges"] if i["id"] in (e["from"], e["to"])]
    return out or [f"nothing in the index of {feature} matches {query!r}"]

def _hints(proj, index):
    """What past sessions learned, one line per learning; the code trail ranks for the terms is not a hint."""
    try: pack = fc_trailpack.trail_pack(fc_herdr.project_worktree(proj), " ".join(index["terms"])) or ""
    except (Exception, SystemExit): return ""
    return "\n".join(" ".join(b.split()) for b in fc_trailpack.split(pack)[1])

def end(proj, feature):
    """Commits the session's new trail learnings alone on the project branch (unless .trail is ignored), then deletes the feature's index."""
    wt = fc_herdr.project_worktree(proj)
    if not fc_core.sh(["git", "check-ignore", "-q", ".trail"], wt, check=False).returncode: msg = "learnings stay local: .trail is ignored"
    else:
        # -uall lists each new file, not a new folder as one line
        files = [l for l in fc_core.sh(["git", "status", "--porcelain", "-uall", "--", ".trail/learnings"], wt).stdout.splitlines() if l.strip()]
        if files:
            fc_core.sh(["git", "add", "--", ".trail/learnings"], wt)
            fc_core.sh(["git", "commit", "-m", fc_core.typed("Save what planning learned", "docs", fc_core.commit_convention(proj)), "--", ".trail/learnings"], wt)  # no issue key: it belongs in the PR title (#632)
        msg = f"committed {len(files)} learnings" if files else "no new learnings"
    shutil.rmtree(index_dir(proj, feature), ignore_errors=True)
    return msg

def cmd_ground(a):
    proj = fc_core.project_dir(a)
    link = proj / "linear.json"
    feature = a.feature or (json.loads(link.read_text()).get("feature") if link.exists() else "")
    if not feature: sys.exit(f'compose ground: pass --feature, or put {{"feature": "<issue id>"}} in {link}')
    if a.action == "end":
        print(end(proj, feature))
        return
    if a.action == "ask":
        if not a.query: sys.exit("compose ground ask: pass the question, such as a file path, an issue id or PR#<n>")
        print("\n".join(ask(proj, a.repo, feature, a.query)))
        return
    index = build(proj, a.repo, feature)
    d = index_dir(proj, feature)
    print(brief(index, _read_jsonl(d / "findings.jsonl"), len(_read_jsonl(d / "left-out.jsonl")), _hints(proj, index)))
