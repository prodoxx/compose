"""One made-up Linear workspace that both doors answer from, so that a question can be asked through each and the answers compared:
`both(test, ...)` sets it up. DATA is under GraphQL's names, a relation or a parent by id. The key's door gets its answer from DATA by
fc_lineargql itself; the door for a sign-in gets it from the tools in TOOLS, written after the real list and the shapes of real answers in
tests/linear_agent (test_linear_standin.py holds the two together). Each group adds its tools and what DATA lacks in its own section."""
import copy, json, re, time
from pathlib import Path
import fc_lineargql, linear_agent_kit

def uid(kind, n):
    return f"{kind:08x}-0000-4000-8000-{n:012x}"

USERS = [{"id": uid(1, 1), "name": "Ann Lee", "displayName": "ann", "email": "ann@example.com"}, {"id": uid(1, 2), "name": "Bo Berg", "displayName": "bo", "email": "bo@example.com"}]
ORGANIZATION = {"id": uid(2, 1), "name": "Acme", "urlKey": "acme"}
STATES = [{"id": uid(3, n), "name": name, "type": type, "position": n} for n, (name, type) in enumerate(
    (("Backlog", "backlog"), ("Todo", "unstarted"), ("In Progress", "started"), ("In Review", "started"), ("Done", "completed"), ("Canceled", "canceled"), ("Duplicate", "canceled")), 1)]
LABELS = [{"id": uid(4, 1), "name": "Type", "isGroup": True, "groupType": "singleSelect", "parent": None}, {"id": uid(4, 2), "name": "Feature", "isGroup": False, "groupType": None, "parent": uid(4, 1)},
          {"id": uid(4, 3), "name": "Story", "isGroup": False, "groupType": None, "parent": uid(4, 1)}, {"id": uid(4, 4), "name": "Task", "isGroup": False, "groupType": None, "parent": uid(4, 1)},
          {"id": uid(4, 5), "name": "Ready", "isGroup": False, "groupType": None, "parent": None}]
TEAMS = [{"id": uid(5, 1), "key": "ENG", "name": "Engineering"}]
MILESTONES = [{"id": uid(6, 1), "name": "Beta", "targetDate": "2027-02-01"}]
PROJECTS = [{"id": uid(7, 1), "name": "Shop", "slugId": "a1b2c3d4e5f6", "url": "https://linear.app/acme/project/shop-a1b2c3d4e5f6", "description": "The shop", "content": "# Shop\n\n## Repos\n\n- acme/shop\n",
             "status": "In Progress", "lead": uid(1, 1), "targetDate": "2027-03-01"}]
DOCUMENTS = [{"id": uid(8, n), "title": title, "content": f"# {title}\n\nText of {title}.\n", "url": f"https://linear.app/acme/document/doc-{n:012x}", "createdAt": "2026-12-01T08:00:00.000Z",
              "updatedAt": f"2026-12-{10 + n}T08:00:00.000Z", "project": uid(7, 1)} for n, title in enumerate(("Product delivery plan", "PRD", "Verification policies"), 1)]

def _issue(n, title, state, labels, parent=None, blocked_by=(), description="", archived=None):
    return {"id": uid(9, n), "identifier": f"ENG-{n}", "title": title, "description": description, "url": f"https://linear.app/acme/issue/ENG-{n}/ticket", "state": uid(3, state), "labels": [uid(4, l) for l in labels],
            "parent": parent and uid(9, parent), "blockedBy": [uid(9, b) for b in blocked_by], "project": uid(7, 1), "team": uid(5, 1), "projectMilestone": uid(6, 1) if n == 1 else None, "assignee": uid(1, 1) if n == 3 else None,
            "priority": 2, "attachments": [], "comments": [], "createdAt": "2026-12-01T08:00:00.000Z", "updatedAt": f"2026-12-{10 + n}T08:00:00.000Z", "archivedAt": archived}

ISSUES = [_issue(1, "Checkout", 3, [2]), _issue(2, "Pay by card", 3, [3, 5], 1, description="## Acceptance criteria\n\n- [ ] A card is taken\n"),
          _issue(3, "The form", 5, [4], 2, description="```compose\nid: T1\nfiles: src/form.py\n```\n"), _issue(4, "The receipt", 2, [4], 2, [3], "```compose\nid: T2\n```\n"),
          _issue(5, "Pay later", 2, [3], 1, [2]), _issue(6, "An old idea", 6, [3], 1), _issue(7, "Put away", 5, [3], None, archived="2026-12-20T08:00:00.000Z")]
COMMENTS = [{"id": uid(10, 1), "issue": uid(9, 3), "body": "* rerouted: red (run r1)", "createdAt": "2026-12-21T08:00:00.000Z", "user": uid(1, 2)}]

DATA = [ISSUES, COMMENTS, LABELS, PROJECTS, DOCUMENTS]  # what a change may touch
CHANGES = {}  # mutation -> what it does to DATA by its arguments, giving its answer

def put(data):
    for things, were in zip(DATA, copy.deepcopy(data)):
        things[:] = were


# ---------- what the ordinary API answers ----------
def _by(things, id):
    return next((t for t in things if id is not None and str(id).lower() in {str(t.get(k)).lower() for k in ("id", "identifier", "slugId") if t.get(k)}), None)

def full(thing):
    """A thing of DATA with every field a filter or a question may name: things in place of ids, connections as plain lists."""
    texts = {name: thing[name].strip("\n") for name in ("description", "content") if thing and thing.get(name)}  # Linear keeps no empty lines around a text
    return thing and {**full_of(thing), **texts}

def full_of(thing):
    if thing in ISSUES:
        kids = lambda a: [full(i) for i in ISSUES if i["parent"] == thing["id"]]
        rel = lambda type, one, two: {"id": f"{type}:{one}:{two}", "type": type, "issue": lambda a: full(_by(ISSUES, one)), "relatedIssue": lambda a: full(_by(ISSUES, two))}
        blocks = lambda of, by: {"id": uid(11, ISSUES.index(of) * 100 + ISSUES.index(by)), "type": "blocks", "issue": lambda a: full(by), "relatedIssue": lambda a: full(of)}
        return {**thing, "state": _by(STATES, thing["state"]), "labels": [full(_by(LABELS, l)) for l in thing["labels"]], "parent": full(_by(ISSUES, thing["parent"])), "children": kids,
                "project": lambda a: full(_by(PROJECTS, thing["project"])), "team": lambda a: full(_by(TEAMS, thing["team"])), "projectMilestone": _by(MILESTONES, thing["projectMilestone"]),
                "assignee": {**_by(USERS, thing["assignee"]), "isMe": thing["assignee"] == USERS[0]["id"]} if thing["assignee"] else None, "searchableContent": thing["title"] + " " + thing["description"].strip("\n"),
                "inverseRelations": lambda a: [blocks(thing, _by(ISSUES, b)) for b in thing["blockedBy"]] + [rel(*o) for o in OTHERS if o[0] == "duplicate" and o[2] == thing["id"]], "relations": lambda a: [blocks(i, thing) for i in ISSUES if thing["id"] in i["blockedBy"]] + [rel(*o) for o in OTHERS if o[0] == "duplicate" and o[1] == thing["id"]],
                "comments": lambda a: [full(c) for c in COMMENTS if c["issue"] == thing["id"]]}
    if thing in LABELS:
        return {**thing, "parent": full(_by(LABELS, thing["parent"]))}
    if thing in TEAMS:
        return {**thing, "states": lambda a: STATES, "labels": lambda a: [l for l in map(full, LABELS) if fc_lineargql.passes(l, a.get("filter"))]}
    if thing in PROJECTS:
        return {**thing, "status": {"name": thing["status"]}, "lead": _by(USERS, thing["lead"]), "teams": lambda a: [full(t) for t in TEAMS], "projectMilestones": lambda a: MILESTONES,
                "documents": lambda a: [full(d) for d in sorted(DOCUMENTS, key=lambda d: (d["createdAt"], d["id"]), reverse=True) if d["project"] == thing["id"]], "issues": lambda a: _issues(a, lambda i: i["project"] == thing["id"])}
    if thing in DOCUMENTS:
        return {**thing, "project": lambda a: full(_by(PROJECTS, thing["project"]))}
    if thing in COMMENTS:
        return {**thing, "issue": lambda a: full(_by(ISSUES, thing["issue"])), "user": _by(USERS, thing["user"])}
    return thing

def _issues(arguments, of=lambda i: True):
    found = [i for i in ISSUES if of(i) and (arguments.get("includeArchived") or not i["archivedAt"])]
    found = sorted(found, key=lambda i: i[arguments.get("orderBy", "createdAt")], reverse=True)
    whole = lambda i: {k: v({}) if callable(v) and k in json.dumps(arguments.get("filter") or {}) else v for k, v in full(i).items()}
    return [t for t in map(whole, found) if fc_lineargql.passes(t, arguments.get("filter"))]

def key(query, variables):
    """What Linear's ordinary API answers to a question about DATA. RuntimeError "Entity not found: ..." for a thing it lacks."""
    q = fc_lineargql.parse(query, variables)
    def top(name, a):
        if q.operation == "mutation":
            return {**WRITES, **CHANGES}[name](a)
        one = {"issue": ISSUES, "project": PROJECTS, "document": DOCUMENTS, "team": TEAMS, "comment": COMMENTS}
        if name in one:
            if not (found := _by(one[name], a["id"])):
                raise RuntimeError(f"Entity not found: {name.capitalize()}")
            return full(found)
        if name == "issues":
            return _issues(a)
        if name == "searchDocuments":
            return [full(d) for d in DOCUMENTS if a["term"].lower() in d["title"].lower()]
        if name == "viewer":
            return {**USERS[0], "organization": ORGANIZATION, "teams": [full(t) for t in TEAMS]}
        return [t for t in map(full, {"projects": PROJECTS, "teams": TEAMS, "users": USERS}[name]) if fc_lineargql.passes(t, a.get("filter"))]
    def field(of, name, a):
        if of is None:
            return top(name, a)
        if name not in of:
            raise fc_lineargql.Unknown(name)
        return of[name](a) if callable(of[name]) else of[name]
    return fc_lineargql.shaped((q.field,), None, field)

def both(test, fc_auth, fc_signin, fc_signlinear, fc_linearagent):
    """ask(query, variables), which asks through both doors, checks that the answers are equal but for the order of a list that names no order and
    for cursors, and gives the answer; a change has to leave the same workspace too. `ask.kit` is the Agent, with what each tool was sent in `ran`."""
    kit, path = linear_agent_kit.use(test, fc_auth, fc_signin, fc_signlinear)
    kit.answers = dict(TOOLS)
    kit.tools = [[], list(linear_agent_kit.TOOLS.values())]
    fc_linearagent.fc_lineardoor.fc_lineartools.keep(path, "acme", at=time.time())  # today's look at the list is made: test_linear_expected.py has the looks
    def expected():
        """Every call the test made is told of by an example in fc_lineartools.EXPECTED, which is what is compared with Linear's list."""
        for tool, sent in kit.ran:
            if not linear_agent_kit.told(sent, fc_linearagent.fc_lineardoor.fc_lineartools.EXPECTED.get(tool, []), linear_agent_kit.TOOLS[tool]["inputSchema"]):
                test.fail(f"no example tells of this call, so add one beside the code that makes it: expect({tool!r}, {sent})")
    test.addCleanup(expected)
    def even(v):
        if isinstance(v, dict):
            return {k: bool(x) if k == "endCursor" else even(x) for k, x in v.items()}
        return sorted((even(x) for x in v), key=lambda x: json.dumps(x, sort_keys=True)) if isinstance(v, list) else v
    def ask(query, variables=None):
        before = copy.deepcopy(DATA)
        got = fc_linearagent.answer(path, "acme", query, variables or {}, time.monotonic() + 60)
        after = copy.deepcopy(DATA)
        put(before)
        test.assertEqual(even(got), even(key(query, variables or {})))
        test.assertEqual(after, DATA)
        return got
    test.addCleanup(put, copy.deepcopy(DATA))
    ask.kit, ask.path = kit, path
    return ask


TOOLS = {}  # tool -> its answer for the arguments, a text for a refusal; see linear_agent_kit.Agent.answers
WRITES = {}  # mutation -> what the ordinary API answers for its arguments, DATA left as it is
ENTITIES = {}  # kind -> the whole row of an id, or None: what RetrieveEntities picks from

def _said():
    """{kind: its fields} as the real server listed them in its refusals, a word it was not let through with left out."""
    folder = Path(__file__).parent / "linear_agent"
    calls = json.loads((folder / "shapes-2026-12-29.json").read_text())["calls"]
    out = {kind: {f for f in fields.split(", ") if "<" not in f} for call in calls for text in call.get("refusal") or ()
           for kind, fields in re.findall(r"- '([\w.]+)' has no field '\w+'. Available fields: ([^\n]*)", text)}
    names = {"Issue.attachments": "Attachment", "Issue.projectMilestone": "ProjectMilestone", "Issue.comments": "Comment", "Issue.team": "Team", "Issue.team.issueStates": "WorkflowState"}
    return {**out, **{names.get(kind, kind): set(fields) for kind, fields in json.loads((folder / "fields-2026-12-29.json").read_text()).items()}}  # from the write proof

LISTS = _said()
# fields a real answer gave whose word was left out of the list
PROVED = {"Issue": {"url", "description"}, "Project": {"url", "description", "targetDate"}, "Document": {"url"}, "IssueLabel": {"url", "description"}, "Team": {"issueStates"}, "User": {"organization"}}
INSIDE = {"Issue": {"team": "Team", "project": "Project", "projectMilestone": "ProjectMilestone", "assignee": "User", "labels": "IssueLabel", "parentIssue": "Issue", "subIssues": "Issue", "comments": "Comment",
                    "relations": "Issue.relations", "attachments": "Attachment"}, "Issue.relations": {"issue": "Issue"}, "Comment": {"author": "User", "replies": "Comment"}, "Team": {"issueStates": "WorkflowState"},
          "IssueLabel": {"group": "IssueLabel"}, "Project": {"lead": "User", "teams": "Team", "milestones": "ProjectMilestone"}}  # what a field of a kind holds

def picked(row, select, of):
    """What a tool gives of `row`, a thing of the kind `of`, for a selection: a list in a window with its page, a text's lines as a text;
    ValueError, in Linear's words, for a field the real server does not have."""
    has = LISTS.get(of, set()) | PROVED.get(of, set())
    if of and (lacks := [name for name in select if name not in has]):
        order = [name for name in ("relationType", "direction", "issue") if name in has] if of == "Issue.relations" else sorted(has)
        raise ValueError("Invalid selection:" + "".join(f"\n- '{of}' has no field '{name}'. Available fields: {', '.join(order)}" for name in lacks))
    out = {"id": row["id"]} if "id" in row else {}
    for name, how in select.items():
        value, how = row[name]() if callable(row[name]) else row[name], how if isinstance(how, dict) else {}
        inside = lambda x, how=how, name=name: picked(x, how.get("select") or DEFAULT.get(name) or dict.fromkeys(x, True), INSIDE.get(of, {}).get(name) if "select" in how else None) if isinstance(x, dict) else x
        if isinstance(value, list):
            window = _window([inside(x) for x in value], how)
            value = window if "limit" in how or name == "subIssues" else window["items"]
        elif isinstance(value, str) and "limit" in how:
            lines, page = _window(value.split("\n"), how).values()
            value = "\n".join([*lines, f"[Lines {page['offset'] + 1}-{page['offset'] + page['count']} of {page['totalCount']}]"])  # its length and numbers are the real server's, its words a guess
        elif value is not None:
            value = inside(value)
        out[name] = value
    return out

# what a tool shows of a thing inside another one when no fields of it are selected
DEFAULT = {"relations": {"relationType": True, "direction": True, "issue": {"select": {"title": True, "identifier": True}}}, "labels": {"name": True}, "project": {"name": True, "identifier": True},
           "team": {"name": True, "key": True}, "teams": {"name": True, "key": True}, "author": {"type": True, "name": True}, "lead": {"name": True}, "assignee": {"name": True},
           "comments": {name: True for name in ("createdAt", "author", "body", "isResolved", "isResolvingComment", "replies", "url")},
           **{name: {"title": True, "identifier": True} for name in ("subIssues", "parentIssue", "issue")}}

def _window(rows, how):
    at, most = how.get("offset", 0), how.get("limit", 50)
    return {"items": rows[at:at + most], "page": {"offset": at, "count": len(rows[at:at + most]), "totalCount": len(rows), "hasMore": at + most < len(rows)}}

def _page(rows, a):
    """A page of rows as a test made them up."""
    window = _window(rows, {"offset": a.get("skip", 0), "limit": a["limit"]})
    window["page"]["nextOffset"] = window["page"]["offset"] + window["page"]["count"]
    return window

def _listed(name, of, rows, a):
    """A page of a listing tool: ListIssues and ListUsers give no count of all rows, and ListProjects does not say whether more follow."""
    window = _window([picked(row, a["select"], of) for row in rows], {"offset": a.get("skip", 0), "limit": a["limit"]})
    page, total = window["page"], window["page"].pop("totalCount")
    if name == "users":
        page["nextOffset"] = page["offset"] + page["count"]
    if name == "projects":
        del page["hasMore"]
    return {**({} if name in ("issues", "users") else {"totalCount": total}), "page": page, name: window["items"]}

LINK = re.compile(r"\[([^\]]+)\]\((https://linear\.app/acme/(issue|document|project)/[^)\s]+)\)")
TAG = re.compile(r'<(issue|document|project) id="([^"]+)" label="[^"]*" href="[^"]*" />')

def in_tags(text):
    """A text of DATA as a tool shows it: a link that is titled as Linear titles its own is a tag."""
    def tag(m):
        things, title = {"issue": (ISSUES, "identifier"), "document": (DOCUMENTS, "title"), "project": (PROJECTS, "name")}[m[3]]
        return next((f'<{m[3]} id="{t["id"]}" label="{t[title]}" href="{t["url"]}" />' for t in things if (t[title], t["url"]) == (m[1], m[2])), m[0])
    return LINK.sub(tag, text.strip("\n"))  # Linear keeps no empty lines around a text

def in_links(text):
    """A text a tool was sent as DATA keeps it, so that both doors have the same."""
    def link(m):
        things, title = {"issue": (ISSUES, "identifier"), "document": (DOCUMENTS, "title"), "project": (PROJECTS, "name")}[m[1]]
        return f"[{found[title]}]({found['url']})" if (found := _by(things, m[2])) else m[0]
    return TAG.sub(link, text)

def tool(name):
    """The answer of a tool; a name two groups give is refused, and a ValueError is what the tool says."""
    def known(answer):
        assert name not in TOOLS, f"{name} is here twice"
        def told(a):
            try:
                return answer(a)
            except ValueError as e:
                return str(e)
        TOOLS[name] = told
        return answer
    return known

@tool("RetrieveEntities")
def _retrieve(a):
    found = [(e["type"], ENTITIES[e["type"]](e["id"])) for e in a["entities"]]  # one that is not there is left out
    return {"entities": [{**picked(row, a["selectByType"][kind], kind), "type": kind, "entityName": kind, **({"headings": []} if "body" in a["selectByType"][kind] else {})} for kind, row in found if row]}


# ---------- group: teams, people, labels, files, the viewer ----------
TOOLS["GetCurrentUser"] = lambda a: {"user": picked({**USERS[0], "organization": {"id": ORGANIZATION["id"], "name": "Acme", "slug": "acme", "url": "https://linear.app/acme"}}, a.get("select") or {"name": True}, "User")}

def _state_row(s):
    return {"id": s["id"], "name": s["name"], "stateType": "duplicate" if s["name"] == "Duplicate" else s["type"], "position": s["position"]}

def _shown_name(name, group):
    return f"{group['name']} > {name}" if group else name  # as the real server was seen to answer, but for the sign itself

def _label_row(l):
    parent = _by(LABELS, l["parent"])
    return {"id": l["id"], "name": _shown_name(l["name"], parent), "isGroup": l["isGroup"], "groupType": l["groupType"], "group": parent and {"id": parent["id"], "name": parent["name"]}}

def _team_row(t):
    return {**t, "issueStates": [_state_row(s) for s in STATES]}

@tool("ListIssueLabels")
def _list_labels(a):
    found = [_label_row(l) for l in LABELS if a.get("name", l["name"]).lower() == l["name"].lower()]
    return _listed("labels", "IssueLabel", found[::-1] if a.get("orderBy") == "createdAt" else sorted(found, key=lambda l: l["name"]), a)  # LABELS has the oldest first

MADE = uid(4, 99)  # the id of a label either door makes
ENTITIES["Team"] = lambda id: (found := _by(TEAMS, id)) and _team_row(found)
tool("ListTeams")(lambda a: _listed("teams", "Team", [_team_row(t) for t in TEAMS], a))
tool("ListUsers")(lambda a: _listed("users", "User", [u for u in USERS if a.get("query", "").lower() in u["email"]], a))
TOOLS["CreateIssueLabel"] = lambda a: {"label": {"id": MADE, "name": _shown_name(a["name"], _by(LABELS, a.get("parent", {}).get("id")))}}
WRITES["issueLabelCreate"] = lambda a: {"success": True, "issueLabel": {"id": MADE, "name": a["input"]["name"]}}


# ---------- group: reading tickets ----------
def _comment_row(c):
    return {"id": c["id"], "createdAt": c["createdAt"], "body": in_tags(c["body"]), "author": {**_by(USERS, c["user"]), "type": "User"}, "isResolved": False, "isResolvingComment": False,
            "url": f"https://linear.app/acme/issue/{_by(ISSUES, c['issue'])['identifier']}/ticket#comment-1", "replies": lambda: [_comment_row(r) for r in COMMENTS if r.get("parent") == c["id"]]}

def _issue_row(i):
    state = _by(STATES, i["state"])
    other = lambda type, way, x: {"relationType": type, "direction": way, "issue": lambda: _issue_row(x)}
    return {**{name: i[name] for name in ("id", "identifier", "title", "url", "createdAt", "updatedAt", "archivedAt", "attachments")}, "trashed": False, "priority": ("No priority", "Urgent", "High", "Medium", "Low")[i["priority"]], "description": in_tags(i["description"]),
            "status": state["name"], "statusType": _state_row(state)["stateType"], "labels": [_label_row(_by(LABELS, l)) for l in i["labels"]],
            "parentIssue": lambda: i["parent"] and _issue_row(_by(ISSUES, i["parent"])), "subIssues": lambda: [_issue_row(k) for k in ISSUES if k["parent"] == i["id"]],
            "project": i["project"] and _project_row(_by(PROJECTS, i["project"])), "projectMilestone": _by(MILESTONES, i["projectMilestone"]), "team": _team_row(_by(TEAMS, i["team"])), "assignee": _by(USERS, i["assignee"]),
            "relations": lambda: [other("blockedBy", "inbound", _by(ISSUES, b)) for b in i["blockedBy"]] + [other("blocks", "outbound", x) for x in ISSUES if i["id"] in x["blockedBy"]]
                                 + [other(type, "outbound" if a == i["id"] else "inbound", _by(ISSUES, b if a == i["id"] else a)) for type, a, b in OTHERS if i["id"] in (a, b)],
            "comments": lambda: [_comment_row(c) for c in COMMENTS if c["issue"] == i["id"] and not c.get("parent")]}

ENTITIES["Issue"] = lambda id: (found := _by(ISSUES, id)) and _issue_row(found)

@tool("ListIssues")
def _list_issues(a):
    view, mode = a["view"], a.get("archiveMode", "active")
    found = [i for i in ISSUES if (mode == "all" or not i["archivedAt"]) and {"All": True, "Project": i["project"] == view.get("projectId"), "User": i["assignee"] == view.get("userId")}[view["type"]]]
    return _listed("issues", "Issue", [_issue_row(i) for i in sorted(found, key=lambda i: i[a["orderBy"]], reverse=a.get("orderDirection", "DESC") == "DESC")], a)

COMMENTS.append({"id": uid(10, 2), "issue": uid(9, 3), "parent": uid(10, 1), "body": "Seen", "createdAt": "2026-12-22T08:00:00.000Z", "user": uid(1, 1)})
ISSUES[2]["attachments"].append({"id": uid(12, 1), "title": "A plan", "sourceType": "github", "url": "https://github.com/acme/shop/pull/1"})


# ---------- group: writing tickets and relations ----------
DUPLICATE = uid(3, 7)
OTHERS = []  # (type, issue, relatedIssue) of every relation that does not block
DATA.append(OTHERS)

NAMES = {"title": "title", "priority": "priority", "state": "stateId", "assignee": "assigneeId", "milestone": "projectMilestoneId", "parent": "parentId", "project": "projectId"}
FIELD = {**{name + "Id": name for name in ("state", "assignee", "projectMilestone", "parent", "project", "team")}, "labelIds": "labels"}

def _as_key(sent):
    """What a tool was sent, under the names of the ordinary API."""
    return {NAMES[k]: v["id"] if isinstance(v, dict) else v for k, v in sent.items() if k in NAMES}

def _put_fields(ticket, given):
    for name, value in given.items():
        if name in ("addedLabelIds", "removedLabelIds"):
            ticket["labels"] = [l for l in ticket["labels"] if l not in value] + (value if name == "addedLabelIds" else [])
        else:
            ticket[FIELD.get(name, name)] = value
            if name == "stateId" and value != DUPLICATE:  # Linear drops the relation then, as the write proof saw
                OTHERS[:] = [o for o in OTHERS if o[:2] != ("duplicate", ticket["id"])]

def _relate(ticket, how, other):
    """Linear keeps one relation between two tickets: a new one takes the place of the one before."""
    for one, two in ((ticket, other), (_by(ISSUES, other), ticket["id"])):
        one["blockedBy"] = [b for b in one["blockedBy"] if b != two]
    OTHERS[:] = [o for o in OTHERS if {*o[1:]} != {ticket["id"], other}]
    if how == "isBlocking":
        _by(ISSUES, other)["blockedBy"].append(ticket["id"])
    elif how == "isDuplicateOf":
        OTHERS.append(("duplicate", ticket["id"], other))
        ticket["state"] = DUPLICATE

def _update_ticket(a):
    ticket = _by(ISSUES, a["issue"]["id"])
    _put_fields(ticket, _as_key(a))
    for step in a.get("labels", ()):
        _put_fields(ticket, {"addedLabelIds" if step["type"] == "add" else "removedLabelIds": step["ids"]})
    if "description" in a:
        ticket["description"] = in_links(a["description"][0]["value"])
    for step in a.get("issueRelations", ()):
        _relate(ticket, *next(iter(step.items())))
    return {"issue": {"id": ticket["id"], "title": ticket["title"], "identifier": ticket["identifier"]}}

def _update_by_key(a):
    _put_fields(_by(ISSUES, a["id"]), a["input"])
    return {"success": True}

TOOLS["UpdateIssue"] = _update_ticket
CHANGES["issueUpdate"] = _update_by_key

def _new_ticket(given):
    ISSUES.append(_issue(8, "", 1, []))
    _put_fields(ISSUES[-1], {"projectId": None, "priority": 0, **given})
    return {"id": ISSUES[-1]["id"], "title": ISSUES[-1]["title"], "identifier": "ENG-8"}

def _add_comment(issue, body):
    COMMENTS.append({"id": uid(10, 9), "issue": issue, "body": body, "createdAt": "2026-12-22T08:00:00.000Z", "user": USERS[0]["id"]})
    return {"success": True}

TOOLS.update({"CreateIssue": lambda a: {"issue": _new_ticket({**_as_key(a), "teamId": a["team"]["id"], "description": a.get("description", ""), "labelIds": [l["id"] for l in a.get("labels", ())]})},
              "PostComment": lambda a: {"comment": _add_comment(a["target"]["id"], a["body"]) and {"type": "Comment", "id": uid(10, 9), "parent": a["target"]}}})
CHANGES.update({"issueCreate": lambda a: {"success": True, "issue": _new_ticket(a["input"])}, "commentCreate": lambda a: _add_comment(a["input"]["issueId"], a["input"]["body"])})

def _relate_by_key(a):
    a = a["input"]
    _relate(_by(ISSUES, a["issueId"]), {"blocks": "isBlocking", "duplicate": "isDuplicateOf"}[a["type"]], a["relatedIssueId"])
    return {"success": True}

def _unblock_by_key(a):
    _, by, blocked = a["id"].split(":")  # the door's own id, since the two doors do not share one
    _by(ISSUES, blocked)["blockedBy"].remove(by)
    return {"success": True}

CHANGES.update({"issueRelationCreate": _relate_by_key, "issueRelationDelete": _unblock_by_key})


# ---------- group: comments, projects, milestones, documents ----------
WRITTEN = "2026-12-28T09:00:00.000Z"  # when every change is made

def _change(things, name):
    def change(a):
        thing = _by(things, a["id"])
        thing.update({**a["input"], **({"updatedAt": WRITTEN} if things is DOCUMENTS else {})})
        return {"success": True}
    CHANGES[name] = change

def _new_document(a):
    n = len(DOCUMENTS) + 1
    DOCUMENTS.append({"id": uid(8, n), "title": a["input"]["title"], "content": a["input"]["content"], "url": f"https://linear.app/acme/document/doc-{n:012x}",
                      "createdAt": WRITTEN, "updatedAt": WRITTEN, "project": a["input"]["projectId"]})
    return {"success": True, "document": DOCUMENTS[-1]}

def _new_project(a):
    n = len(PROJECTS) + 1
    PROJECTS.append({**PROJECTS[0], "id": uid(7, n), "name": a["input"]["name"], "slugId": f"{n:012x}", "url": f"https://linear.app/acme/project/new-{n:012x}", "content": ""})
    return {"success": True, "project": full(PROJECTS[-1])}

CHANGES["projectCreate"] = _new_project
_change(PROJECTS, "projectUpdate")
_change(DOCUMENTS, "documentUpdate")
CHANGES["documentCreate"] = _new_document

def _project_row(p):
    return {**{name: p[name] for name in ("id", "name", "url", "description", "targetDate")}, "identifier": "P-1", "content": in_tags(p["content"]), "status": {"id": uid(13, 1), "name": p["status"]},
            "lead": _by(USERS, p["lead"]), "teams": TEAMS, "milestones": MILESTONES}

def _document_row(d):
    project = _by(PROJECTS, d["project"])
    return {**{name: d[name] for name in ("id", "title", "url", "createdAt", "updatedAt")}, "body": in_tags(d["content"]), "headings": [], "parent": {"type": "Project", "id": project["id"], "name": project["name"], "identifier": "P-1"}}

ENTITIES["Project"] = lambda id: (found := _by(PROJECTS, id)) and _project_row(found)
ENTITIES["Document"] = lambda id: (found := _by(DOCUMENTS, id)) and _document_row(found)

@tool("ListProjects")
def _projects(a):
    return _listed("projects", "Project", [_project_row(p) for p in PROJECTS], a)

@tool("ListDocuments")
def _documents(a):
    if "parent" in a and not _by(PROJECTS, a["parent"]["id"]):
        return "Project not found"
    return _listed("documents", "Document", [_document_row(d) for d in sorted(DOCUMENTS, key=lambda d: d["updatedAt"], reverse=True) if "parent" not in a or d["project"] == a["parent"]["id"]], a)

def _edited(kind, things, change):
    def answer(a):
        id = a[kind]["id"]
        if not _by(things, id):
            return f"{kind} not found"
        CHANGES[change]({"id": id, "input": {**{k: v for k, v in a.items() if k != kind}, **({"content": in_links(a["content"][0]["value"])} if "content" in a else {})}})
        return {kind: {"id": id, "title": _by(things, id).get("title")}}
    return answer

TOOLS["UpdateProject"] = _edited("project", PROJECTS, "projectUpdate")
TOOLS["UpdateDocument"] = _edited("document", DOCUMENTS, "documentUpdate")
def _create_document(a):
    made = _new_document({"input": {"title": a["title"], "content": in_links(a["content"]), "projectId": a["parent"]["id"]}})["document"]
    return {"document": {"id": made["id"], "title": made["title"]}}

TOOLS["CreateDocument"] = _create_document
TOOLS["CreateProject"] = lambda a: {"project": {"id": _new_project({"input": {"name": a["name"]}})["project"]["id"]}}
