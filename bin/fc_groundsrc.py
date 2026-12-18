"""Planning grounding's sources: reads a project's Linear tickets and documents, and the PRs and unmerged branches of every repo it spans,
and maps each to fc_groundfilter's item dict. Nothing is filtered here: a canceled parent or a closed PR is still returned, so findings can see it.
Issue items also carry `parent` and `relations` ({related id: Linear relation type}); `links` = parent + every related id. PR items carry `merged_at`.
An issue's `project` is its Linear project id; a PR's `state_type` is open|merged|closed, a branch's is unmerged, or unrelated when it shares no history with its repo's trunk."""
import json, re, sys, time
from datetime import datetime, timedelta, timezone
import fc_core, fc_groundlinks, fc_linear, fc_worktree

GH_TIMEOUT = 60
BRANCH_SECONDS = 120  # the whole branch loop of one repo: a repo with thousands of branches returns what it read and says what it left
BRANCH_PROGRESS = 100  # branches read between two progress lines
MERGED_DAYS = 180  # how far back merged PRs are read when no open ticket dates the window
MAX_TERMS = 10  # workspace document searches, one query each
ISSUE_FIELDS = """identifier title description url archivedAt createdAt updatedAt state { name type } labels(first: 20) { nodes { name } }
  parent { identifier } project { id } relations(first: 50) { nodes { type relatedIssue { identifier } } }
  inverseRelations(first: 50) { nodes { type issue { identifier } } }"""
ISSUES_QUERY = "query($p: ID!, $after: String) { issues(first: 50, after: $after, includeArchived: true, filter: {project: {id: {eq: $p}}}) { pageInfo { hasNextPage endCursor } nodes { %s } } }" % ISSUE_FIELDS
ISSUE_QUERY = "query($id: String!) { issue(id: $id) { %s } }" % ISSUE_FIELDS
DOC_FIELDS = "id title url content createdAt updatedAt project { id }"
DOCS_QUERY = "query($p: String!, $after: String) { project(id: $p) { documents(first: 50, after: $after) { pageInfo { hasNextPage endCursor } nodes { %s } } } }" % DOC_FIELDS
SEARCH_QUERY = "query($t: String!) { searchDocuments(term: $t, first: 50) { nodes { %s } } }" % DOC_FIELDS
PR_FIELDS = "number,title,body,headRefName,state,files,url,createdAt,updatedAt,mergedAt"

def _now(): return datetime.now(timezone.utc)

def _stamp(): return _now().isoformat(timespec="seconds")

def _text(s): return fc_core.scrub(s or "")

def _files_in(text):
    """Paths named in backticks: a token with a / or a file extension, not a URL."""
    return list(dict.fromkeys(t for t in re.findall(r"`([^`\s]+)`", text or "") if "://" not in t and ("/" in t or re.search(r"\.\w{1,6}$", t))))

def _issue_item(n):
    parent = (n.get("parent") or {}).get("identifier")
    rel = {}
    for r in (n.get("relations") or {}).get("nodes") or []: rel[r["relatedIssue"]["identifier"]] = r["type"]
    for r in (n.get("inverseRelations") or {}).get("nodes") or []: rel.setdefault(r["issue"]["identifier"], r["type"])
    desc = _text(n.get("description"))
    return {"kind": "issue", "id": n["identifier"], "title": _text(n.get("title")), "url": n.get("url") or "", "state": n["state"]["name"], "state_type": n["state"]["type"],
            "project": (n.get("project") or {}).get("id"), "repo": None, "text": desc, "files": _files_in(desc), "links": list(dict.fromkeys(([parent] if parent else []) + list(rel))),
            "labels": [l["name"] for l in (n.get("labels") or {}).get("nodes") or []], "created_at": n.get("createdAt") or "", "updated_at": n.get("updatedAt") or "",
            "archived": bool(n.get("archivedAt")), "read_at": _stamp(), "parent": parent, "relations": rel}

def project_issues(project_id):
    return [_issue_item(n) for n in fc_linear.linear_pages(ISSUES_QUERY, {"p": project_id}, "issues")]

def issue_item(ident):
    """One issue mapped like project_issues does, None when Linear has no such issue."""
    n = fc_linear.linear_gql(ISSUE_QUERY, {"id": ident})["issue"]
    return _issue_item(n) if n else None

def _isolated(errors, label, fn):
    """fn(), or None with the failure noted in `errors` so the caller keeps what else it read; raises when there is no `errors` list."""
    try: return fn()
    except (Exception, SystemExit) as e:
        if errors is None: raise
        errors.append(f"{label}: {_why(e)}")

def linked_issues(idents, own_project, errors=None):
    """The issues named in `idents` (ids the project's tickets link to) that live in another project or none. A failing read is noted in `errors` and the rest still read."""
    found = (_isolated(errors, i, lambda: issue_item(i)) for i in sorted(idents))
    return [i for i in found if i and i["project"] != own_project]

def _doc_item(d):
    text = _text(d.get("content"))
    return {"kind": "doc", "id": d["id"], "title": _text(d.get("title")), "url": d.get("url") or "", "state": "", "state_type": "", "project": (d.get("project") or {}).get("id"),
            "repo": None, "text": text, "files": [], "links": list(dict.fromkeys(fc_groundlinks.ID_TOKEN.findall(text))), "labels": [], "created_at": d.get("createdAt") or "",
            "updated_at": d.get("updatedAt") or "", "archived": False, "read_at": _stamp()}

def documents(project_id, terms, errors=None):
    """The project's documents, plus workspace documents whose title contains one of the first MAX_TERMS terms. A failing term search is noted in `errors`."""
    docs = {d["id"]: d for d in fc_linear.linear_pages(DOCS_QUERY, {"p": project_id}, "project", "documents")}
    for t in terms[:MAX_TERMS]:
        found = _isolated(errors, f"search {t}", lambda: fc_linear.linear_gql(SEARCH_QUERY, {"t": t})["searchDocuments"]["nodes"])
        for d in found or []:
            if t.lower() in (d.get("title") or "").lower(): docs.setdefault(d["id"], d)
    return [_doc_item(d) for d in docs.values()]

def _pr_item(repo, p):
    state = (p.get("state") or "").lower()
    return {"kind": "pr", "id": f"PR#{p['number']}", "title": _text(p.get("title")), "url": p.get("url") or "", "state": p.get("state") or "", "state_type": state,
            "project": None, "repo": repo, "text": _text(f"{p.get('body') or ''}\n{p.get('headRefName') or ''}"), "files": [f["path"] for f in p.get("files") or []],
            "links": [], "labels": [], "created_at": p.get("createdAt") or "", "updated_at": p.get("updatedAt") or "", "archived": False, "read_at": _stamp(),
            "merged_at": p.get("mergedAt") or ""}

def pull_requests(repo, path, since):
    cmd = ["gh", "pr", "list", "--state", "all", "--json", PR_FIELDS, "--limit", "200"] + ([] if path else ["--repo", repo])
    prs = json.loads(fc_core.sh(cmd, path, timeout=GH_TIMEOUT).stdout or "[]")
    return [_pr_item(repo, p) for p in prs if not ((p.get("state") or "").lower() == "merged" and p.get("mergedAt") and p["mergedAt"] < since)]

def pull_request(repo, path, number):
    """One PR of `repo` mapped like pull_requests does, whatever its age or state."""
    cmd = ["gh", "pr", "view", str(number), "--json", PR_FIELDS] + ([] if path else ["--repo", repo])
    return _pr_item(repo, json.loads(fc_core.sh(cmd, path, timeout=GH_TIMEOUT).stdout))

def trunk(path):
    """The repo's own trunk: its default branch (origin's HEAD, else main, else master), else origin's HEAD as a remote ref
    (origin/testing) when no local branch of that name exists; None when there is neither."""
    b = fc_worktree.default_branch(path)
    if b: return b
    p = fc_core.sh(["git", "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD"], path, check=False)
    return p.stdout.strip() if p.returncode == 0 and p.stdout.strip() else None

def branches(path, trunk, errors=None):
    """Local and remote branches not merged into trunk (a branch on both sides is read once, the local one). A branch with no merge base
    shares no history with trunk, so it is returned unrelated, with no files, for the filter to leave out. A branch git cannot read
    is skipped, and the skipped ones are counted in one line in `errors` (git's last line); raises on the first when there is no `errors` list."""
    refs = fc_core.sh(["git", "for-each-ref", "--format=%(refname)\t%(committerdate:iso-strict)", "refs/heads", "refs/remotes"], path, timeout=GH_TIMEOUT).stdout
    merged = set(fc_core.sh(["git", "for-each-ref", "--merged", trunk, "--format=%(refname)", "refs/heads", "refs/remotes"], path, timeout=GH_TIMEOUT).stdout.split())  # one call, not one per branch
    todo = [l for l in refs.splitlines() if l.partition("\t")[0] not in merged]
    seen, out, skipped, start = set(), [], [], time.monotonic()
    for n, line in enumerate(todo):
        ref, _, date = line.partition("\t")
        name = re.sub(r"^refs/(?:heads|remotes/[^/]+)/", "", ref)
        if name in seen or name in (trunk, trunk.removeprefix("origin/"), "HEAD"): continue
        if time.monotonic() - start > BRANCH_SECONDS:
            if errors is not None: errors.append(f"stopped after {n} of {len(todo)} unmerged branches: the {BRANCH_SECONDS} s limit")
            break
        if n and n % BRANCH_PROGRESS == 0: print(f"compose ground: read {n} of {len(todo)} unmerged branches of {path}", file=sys.stderr, flush=True)
        try:
            base = fc_core.sh(["git", "merge-base", trunk, ref], path, timeout=GH_TIMEOUT, check=False)
            if base.returncode not in (0, 1): raise RuntimeError(f"git merge-base {trunk} {ref}\n{base.stderr}")  # 1 is no merge base; 128 a bad ref
            related = base.returncode == 0
            files = fc_core.sh(["git", "diff", "--name-only", f"{trunk}...{ref}"], path, timeout=GH_TIMEOUT).stdout.split() if related else []
        except (Exception, SystemExit) as e:
            if errors is None: raise
            skipped.append(_why(next(iter(str(e).strip().splitlines()[-1:]), "")))
            continue
        seen.add(name)  # only once unmerged: a merged local `f` must not hide an unmerged `origin/f`
        out.append({"kind": "branch", "id": name, "title": name, "url": "", "state": "unmerged", "state_type": "unmerged" if related else "unrelated", "project": None, "repo": None, "text": "",
                    "files": files, "links": [], "labels": [], "created_at": "", "updated_at": date, "archived": False, "read_at": _stamp()})
    if skipped: errors.append(f"skipped {len(skipped)} branch{'es' if len(skipped) > 1 else ''}: {skipped[0]}")
    return out

def _repo_branches(path, errors):
    t = trunk(path)
    if not t: raise RuntimeError("no trunk branch (origin HEAD, main or master)")
    return branches(path, t, errors)

def _why(e): return fc_core.scrub(" ".join(str(e).split()))[:300]

def gather(project_id, repos, terms_for, tree_ids):
    """(items, failures): everything every source returns, unfiltered; one failure line per source that raised. Never raises.
    Workspace documents are searched with terms_for(the project's issues read), so the search uses key terms cut by the project's word counts.
    Each repo's branches are read against that repo's own trunk."""
    items, failures = [], []
    def read(label, fn):
        try: return fn()
        except (Exception, SystemExit) as e:
            failures.append(f"{label}: {_why(e)}")
            return []
    issues = read("linear issues", lambda: project_issues(project_id))
    own = {i["id"] for i in issues}
    named = {l for i in issues if i["id"] in tree_ids for l in i["links"]} - own
    def isolated(label, fn):
        errs = []
        got = read(label, lambda: fn(errs))
        failures.extend(f"{label}: {e}" for e in errs)
        return got
    items += issues + isolated("linear linked issues", lambda e: linked_issues(named, project_id, e)) + isolated("linear documents", lambda e: documents(project_id, terms_for(issues), e))
    # merged PRs are read back to the oldest open ticket's creation; with no open ticket, MERGED_DAYS back
    opened = [i["created_at"] for i in issues if i["state_type"] not in ("completed", "canceled") and not i["archived"] and i["created_at"]]
    since = min(opened) if opened else (_now() - timedelta(days=MERGED_DAYS)).isoformat(timespec="seconds")
    for repo, path in repos.items():
        items += read(f"github {repo}", lambda: pull_requests(repo, path, since))
        if path: items += [{**b, "repo": repo} for b in isolated(f"git {repo}", lambda e: _repo_branches(path, e))]
    return items, failures
