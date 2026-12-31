"""`compose linear` verbs beyond the repo's project, the ones a session reaches for when it would otherwise use a Linear MCP tool: who the key
is (`whoami`), the workspace's users, teams, workflow states, projects and project milestones, an issue's attachments and a Linear upload downloaded to a file,
assigning an issue, deleting a comment, and a search of the workspace's documents. Each prints one line per item, and `--json` prints it whole.
`project --set` and `project --linked` are here too: they write and read the repo's link and nothing in Linear.
A verb that reads or writes an issue is scoped to the repo's Linear project like every other (`--any-project` lifts it)."""
import json, mimetypes, re, sys, tempfile, urllib.parse
from pathlib import Path

import fc_config, fc_core, fc_linear, fc_linear_cmd, fc_linearapi, fc_repos, fc_signlinear, fc_states

VERBS = ("whoami", "users", "teams", "states", "projects", "milestones", "attachments", "download", "assign", "delete-comment")
UPLOAD = re.compile(r"https://%s/[^\s)\"'<>\]]+" % re.escape(fc_linearapi.UPLOAD_HOST))
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
PAGE = "pageInfo { hasNextPage endCursor }"
PROJECT = "id name slugId url status { name } teams { nodes { key name } }"

def takes(a):
    """Whether this verb is here and not in fc_linear_cmd: the verbs above, `doc search`, and `project` with --set or --linked."""
    return a.action in VERBS or (a.action == "doc" and a.target[:1] == ["search"]) or (a.action == "project" and (getattr(a, "set", None) is not None or getattr(a, "linked", False)))

def run(a):
    """The verb of `a` with the workspace's key, its failures as one line (as fc_linear_cmd.cmd_linear)."""
    if getattr(a, "linked", False):  # the link file alone, so also with no key
        return linked(a)
    if not fc_config.LINEAR_KEY:
        sys.exit(fc_config.needs_linear_key("compose linear"))
    try:
        (verb_doc_search if a.action == "doc" else globals()[f"verb_{a.action.replace('-', '_')}"])(a)
    except (RuntimeError, OSError) as e:
        sys.exit(f"linear {a.action}: {fc_linearapi.explain(e, getattr(a, 'any_project', False), getattr(a, 'repo', None))}")

def out(a, rows, line):
    """`rows` as JSON with --json, else one `line(row)` each."""
    if a.json:
        print(json.dumps(rows, indent=1))
    else:
        for r in rows:
            print(line(r))

def contains(term, *fields):
    return {"or": [{f: {"containsIgnoreCase": term}} for f in fields]}

def verb_whoami(a):
    me = fc_linear.linear_gql("query { viewer { id name displayName email organization { name urlKey } teams { nodes { key name } } } }", {})["viewer"]
    if a.json:
        return print(json.dumps(me, indent=1))
    print(f"{me['name']} (@{me['displayName']}) {me['email']}")
    print(f"workspace {me['organization']['name']} ({me['organization']['urlKey']}), compose workspace '{fc_config.WORKSPACE}'")
    for t in me["teams"]["nodes"]:
        print(f"team {t['key']} {t['name']}")

def verb_users(a):
    f = contains(a.search, "name", "displayName", "email") if a.search else None
    users = fc_linear.linear_pages("query($after: String, $f: UserFilter) { users(first: 100, after: $after, filter: $f) { %s nodes { id name displayName email } } }" % PAGE,
                                   {"f": f}, "users")
    out(a, users, lambda u: f"{u['name']} (@{u['displayName']}) {u['email']}")

def verb_teams(a):
    teams = fc_linear.linear_pages("query($after: String) { teams(first: 100, after: $after) { %s nodes { id key name } } }" % PAGE, {}, "teams")
    out(a, teams, lambda t: f"{t['key']} {t['name']}")

def verb_states(a):
    """The workflow states of every team, or of the team a key or a name picks, in the board's order, under compose's names (the team's own beside them)."""
    teams = fc_linear.linear_pages("query($after: String) { teams(first: 100, after: $after) { %s nodes { key name states { nodes { name type position } } } } }" % PAGE, {}, "teams")
    if a.target:
        want = " ".join(a.target).lower()
        teams = [t for t in teams if want in (t["key"].lower(), t["name"].lower())]
        if not teams:
            sys.exit(f"no team '{' '.join(a.target)}': compose linear teams lists them")
    rows = [{"team": t["key"], **s} for t in teams for s in sorted(t["states"]["nodes"], key=lambda s: s.get("position") or 0)]
    out(a, rows, lambda s: f"{s['team']} {s['name']} {s['type']}" + (f" (the team's own name: {fc_states.shown(s)})" if s.get("team_name") else ""))

def project_line(p):
    return f"{(p.get('status') or {}).get('name', '-')} {p['name']} ({', '.join(t['key'] for t in p['teams']['nodes'])}) {p['url']}"

def picked(want):
    """The filter for the project `want` names: a project url, the slug in one (whole, or its id alone), a name in any case, or an id."""
    if UUID.fullmatch(want):
        return {"or": [{"id": {"eq": want}}]}
    if want.startswith("http"):
        slug = urllib.parse.urlsplit(want).path.split("/project/", 1)[-1].strip("/").split("/")[0].rsplit("-", 1)[-1]
    else:
        slug = want.rsplit("-", 1)[-1] if re.fullmatch(r"\S+-[0-9a-f]{12}", want) else want
    return {"or": [{"slugId": {"eq": slug}}, {"name": {"eqIgnoreCase": want}}]}

def projects_like(f, more=""):
    return fc_linear.linear_pages("query($after: String, $f: ProjectFilter) { projects(first: 100, after: $after, filter: $f) { %s nodes { %s %s } } }"
                                  % (PAGE, PROJECT, more), {"f": f}, "projects")

def team_named(teams, want, where):
    """The one of `teams` a key or a name picks, in any case; exits listing them for another."""
    team = next((t for t in teams if want.strip().lower() in (t["key"].lower(), t["name"].lower())), None)
    return team or sys.exit(f"no team '{want}' {where}: it has " + (", ".join(f"{t['key']} {t['name']}" for t in teams) or "none"))

def create_project(a):
    """projects --create <name> --team <key or name>: a new project of that team, printed as `projects` prints one."""
    name = a.create.strip()
    if a.target or a.search or a.body:
        sys.exit("projects --create takes a name and --team alone")
    if not name:
        sys.exit("projects --create needs a name")
    if not a.team:
        sys.exit("projects --create needs --team <key or name>: compose linear teams lists them")
    team = team_named(fc_linear.linear_pages("query($after: String) { teams(first: 100, after: $after) { %s nodes { id key name } } }" % PAGE, {}, "teams"), a.team, "in this workspace")
    if there := projects_like({"name": {"eqIgnoreCase": name}}):
        sys.exit(f"there is a project '{there[0]['name']}' already: {there[0]['url']}")
    made = fc_linear.linear_gql("mutation($in: ProjectCreateInput!) { projectCreate(input: $in) { success project { %s } } }" % PROJECT,
                                {"in": {"name": name, "teamIds": [team["id"]]}})["projectCreate"]
    if not made["success"]:
        raise RuntimeError(f"Linear did not create the project {name}")
    out(a, [made["project"]], project_line)

def verb_project(a):
    """project --set <url, slug or name> [--team <name or key>]: the repo's link names that project from now on, for every worktree of the repo.
    Linear is only read. `listed` and `repos` tell of the project before, so they go: the next `compose linear project` lists the repo on this one."""
    want = a.set.strip()
    if a.target or any(getattr(a, f, None) for f in ("body", "section", "append", "description", "file")):
        sys.exit("project --set takes a project and --team alone")
    if not want:
        sys.exit("project --set needs a project's url, slug or name: compose linear projects lists them")
    if not Path(a.repo).is_dir():
        sys.exit(f"no folder {a.repo}")
    now, path = fc_core.repo_link(a.repo), fc_core.repo_link(fc_core.main_checkout(a.repo))  # a link written in a linked worktree moves to the main checkout
    try:
        link = json.loads(now.read_text()) if now.exists() else {}
    except ValueError:
        link = None
    if not isinstance(link, dict):
        sys.exit(f"{now} is damaged, so nothing was written: mend it or remove it first")
    found = projects_like(picked(want))
    if len(found) != 1:
        sys.exit(f"{len(found)} projects are called '{want}', so name one by its url: " + ", ".join(p["url"] for p in found) if found else
                 f"no project '{want}' in the Linear of workspace '{fc_config.WORKSPACE}': compose linear projects lists them")
    p, teams = found[0], found[0]["teams"]["nodes"]
    if not a.team and len(teams) != 1:
        sys.exit(f"project {p['name']} is on {len(teams)} teams, so pass --team <name>: " + ", ".join(t["name"] for t in teams))
    team = team_named(teams, a.team, f"on project {p['name']}") if a.team else teams[0]
    path.parent.mkdir(exist_ok=True)
    fc_core.atomic_write(path, json.dumps({**{k: v for k, v in link.items() if k not in ("listed", "repos")}, "project": p["url"], "team": team["name"]}, indent=2) + "\n")
    say_link(a, {"project": p["url"], "team": team["name"], "name": p["name"]})

def linked(a):
    """project --linked: what the repo's link says, with nothing asked of Linear, so the name is the one in the url."""
    p = fc_repos.product(a.repo)
    say_link(a, p and {"project": p["url"], "team": fc_core.read_link(a.repo).get("team"), "name": p["name"]})

def say_link(a, link):
    print(json.dumps(link, indent=1) if a.json else f"{link['name']} on team {link['team']}: {link['project']}" if link else "no Linear project linked")

def verb_projects(a):
    """The workspace's projects (--search narrows by name), or the one a name, a slug or a project url picks, with --body its description; --create makes one."""
    if a.create is not None:
        return create_project(a)
    want = " ".join(a.target)
    f = picked(want) if want else {"name": {"containsIgnoreCase": a.search}} if a.search else None
    more = " content lead { name } targetDate" if want else ""
    projects = projects_like(f, more)
    if want and not projects:
        sys.exit(f"no project '{want}': compose linear projects lists them")
    out(a, projects, project_line)
    for p in projects if want and a.body and not a.json else ():
        print(f"lead {(p.get('lead') or {}).get('name', '-')}, target {p.get('targetDate') or '-'}\n" + (p.get("content") or "").rstrip("\n"))

def verb_milestones(a):
    """The repo's Linear project's milestones, one line each: name, id, target date (`--milestone <name|id>` on create and update takes either)."""
    out(a, fc_linearapi.milestones(fc_linear_cmd.linear_project(a.repo)["id"], fc_linear.linear_gql), lambda m: f"{m['name']} {m['id']} {m.get('targetDate') or '-'}")

def issue_of(a, extra=""):
    if not a.target:
        sys.exit(f"{a.action} needs an issue id")
    issue = fc_linear.linear_gql("query($id: String!) { issue(id: $id) { id identifier project { id name } %s } }" % extra, {"id": a.target[0]})["issue"]
    fc_linear_cmd.in_scope(issue, a)
    return issue

def uploads(text):
    return list(dict.fromkeys(UPLOAD.findall(text or "")))

def verb_attachments(a):
    """An issue's attachments (a pull request, a link: id, source, title, url), then every Linear upload (an image, a file) in its description and comments."""
    issue = issue_of(a, "description attachments(first: 50) { nodes { id title sourceType url } } comments(first: 100) { nodes { id body } }")
    rows = [{"kind": "attachment", **n} for n in issue["attachments"]["nodes"]]
    rows += [{"kind": "upload", "in": where, "url": u} for where, text in [("description", issue["description"]), *((f"comment {c['id']}", c["body"]) for c in issue["comments"]["nodes"])] for u in uploads(text)]
    out(a, rows, lambda r: f"attachment {r['id']} {r['sourceType'] or '-'} {r['title']} {r['url']}" if r["kind"] == "attachment" else f"upload {r['in']} {r['url']}")
    if not a.json and any(r["kind"] == "upload" for r in rows):
        print("(compose linear download <upload url> saves one to a file and prints its path)")

def verb_download(a):
    """Each Linear upload url saved to a file, under a new temp folder (the name its url has, so an image keeps its extension) or --out <path> for one, and its path printed."""
    if not a.target:
        sys.exit("download needs an upload url (https://uploads.linear.app/...): compose linear attachments <issue> lists them")
    if a.out and len(a.target) > 1:
        sys.exit("--out names one file: download one url at a time with it")
    folder = None
    for url in a.target:
        data, kind = fc_linearapi.fetch_upload(url)
        if a.out:
            path = Path(a.out)
        else:
            folder = folder or Path(tempfile.mkdtemp(prefix="compose-linear-"))
            name = re.sub(r"[^\w.-]", "_", urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1]))[:80] or "upload"
            path = folder / (name if Path(name).suffix else name + (mimetypes.guess_extension(kind) or ""))
        path.write_bytes(data)
        print(path)

def verb_assign(a):
    """assign <issue> <me|name|email|none>: the issue's assignee, by the same names `list --assignee` takes."""
    if len(a.target) != 2:
        sys.exit("assign takes an issue id and a user: compose linear assign <id> <me|name|email|none>")
    issue = issue_of(a)
    who = a.target[1]
    assignee = fc_linearapi.assignee(who, fc_linear.linear_gql)
    fc_linear.linear_gql("mutation($id: String!, $in: IssueUpdateInput!) { issueUpdate(id: $id, input: $in) { success } }",
                         {"id": issue["id"], "in": {"assigneeId": assignee and assignee["id"]}})
    print(f"assigned {issue['identifier']} to {assignee['name']}" if assignee else f"unassigned {issue['identifier']}")
    fc_linear_cmd.drop_get_cache(a)

def verb_delete_comment(a):
    """delete-comment <comment id>: the id `get <issue> --comments` prints on each comment's line."""
    if len(a.target) != 1:
        sys.exit("delete-comment takes one comment id: `compose linear get <issue> --comments` prints each comment's")
    c = fc_linear.linear_gql("query($id: String!) { comment(id: $id) { id issue { identifier project { id name } } } }", {"id": a.target[0]})["comment"]
    fc_linear_cmd.in_scope(c["issue"], a)
    fc_linear.linear_gql("mutation($id: String!) { commentDelete(id: $id) { success } }", {"id": c["id"]})
    print(f"deleted the comment on {c['issue']['identifier']}")
    fc_linear_cmd.drop_get_cache(a)

def verb_doc_search(a):
    """doc search <terms>: the workspace's documents that match, as `doc list` prints them."""
    term = " ".join(a.target[1:]) or a.search
    if not term:
        sys.exit('doc search needs terms: compose linear doc search "<terms>"')
    docs = fc_linear.linear_gql("query($t: String!) { searchDocuments(term: $t, first: 50) { nodes { id title updatedAt url project { name } } } }", {"t": term})["searchDocuments"]["nodes"]
    if fc_signlinear.TOKENS.get(fc_config.LINEAR_KEY):  # a browser sign-in: fc_linearagent looks through the titles
        print("(only documents with this in their title are found with a browser sign-in, not ones with it in their text"
              + ("; these are 50, the most it gives, so there may be more: search for more words)" if len(docs) == 50 else ")"), file=sys.stderr)
    out(a, docs, lambda d: f"{d['id']} {d['updatedAt'][:10]} {d['title']}" + (f" ({d['project']['name']})" if d.get("project") else ""))
