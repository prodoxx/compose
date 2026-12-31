"""Projects, their milestones and documents, for a workspace that is signed in in the browser (fc_linearagent)."""
import re, time
import fc_lineardoor, fc_linearedits, fc_lineargql, fc_linearstore

Unknown, Refused, Changed, FIELDS, MAYBE, PAGE = fc_lineardoor.Unknown, fc_lineardoor.Refused, fc_lineardoor.Changed, fc_lineardoor.FIELDS, fc_lineardoor.MAYBE, fc_lineardoor.PAGE
expect, ID, TEXT = fc_lineardoor.expect, fc_lineardoor.ID, fc_lineardoor.TEXT
root, select, thing, plain, rows, items, nodes, missing, field_of = (
    fc_lineardoor.root, fc_lineardoor.select, fc_lineardoor.thing, fc_lineardoor.plain, fc_lineardoor.rows, fc_lineardoor.items, fc_lineardoor.nodes,
    fc_lineardoor.missing, fc_lineardoor.field_of)

TEXTS = {kind: fc_linearedits.TEXTS[kind][0] for kind in ("Project", "Document")}  # the field with its text, which is `content` in a write
_page, _new_text = {"limit": PAGE, "skip": 0}, {"content": [{"type": "replace", "value": TEXT}]}
expect("RetrieveEntities", *({"entities": [{"type": kind, "id": id}], "selectByType": {kind: select}} for id in (ID, "shop-abc123") for kind, select in {
    "Project": {"id": True, "lead": {"select": {"id": True}}, "teams": {"offset": 0, "limit": PAGE, "select": {"id": True}}}, "Document": {"id": True}}.items()),
       *({"entities": [{"type": kind, "id": ID}], "selectByType": {kind: {"id": True, name: {"offset": 0, "limit": PAGE}}}} for kind, name in TEXTS.items()))
expect("ListProjects", {"view": {"type": "All"}, "orderBy": "createdAt", **_page, "select": {"id": True, "lead": {"select": {"id": True}}, "teams": {"offset": 0, "limit": PAGE, "select": {"id": True}}}})
expect("ListDocuments", {**_page, "select": {"id": True}}, {"parent": {"type": "Project", "id": ID}, **_page, "select": {"id": True}})
expect("ListIssues", {"view": {"type": "Project", "projectId": ID}, "archiveMode": "all", "orderBy": "updatedAt", "orderDirection": "DESC", "limit": 2, "select": {"id": True}})
expect("CreateDocument", {"title": TEXT, "content": TEXT, "parent": {"type": "Project", "id": ID}})
expect("UpdateDocument", {"document": {"id": ID}, "title": TEXT}, {"document": {"id": ID}, **_new_text})
expect("CreateProject", {"name": TEXT, "teams": [{"id": ID}]})
expect("UpdateProject", {"project": {"id": ID}, **_new_text})

SEEN_SECONDS = 60  # how long the titles a search read serve the next one: `ground` asks for ten terms in a row
_slugs = {}   # (workspace, a project's slug) -> its id, neither of which ever changes
_titles = {}  # workspace -> (when, every document the person can see, without its text)

def _gone(kind):
    return RuntimeError(f"Entity not found: {kind}")

def _there(door, kind, id, selection):
    """The row of a project or a document, by its id, slug or address: always from this one tool where a text is asked for, so that two reads are equal."""
    row = door.entities(kind, [id], selection)[0]
    if not row or row.get("trashed"):
        raise _gone(kind)
    return row

def _text(door, kind, id):
    return _there(door, kind, id, {"id": True, TEXTS[kind]: True}).get(TEXTS[kind])

def _content(kind):
    return TEXTS[kind], True, lambda value, row, door: fc_linearedits.given(kind, row["id"], value)

def _slug(value, row, door):
    """The end of a project's address, by which compose's own files name it: the tools have no field for it."""
    if not isinstance(value, str) or not (m := re.fullmatch(r"https://linear\.app/[^/]+/project/(?:[^/?#]*-)?([^-/?#]+)(?:[/?#].*)?", value)):
        raise Changed
    return m[1]

def _some_of(name, kind):
    """The first 50 of a list inside a row, as the ordinary API gives without `first`."""
    def read(value, row, door):
        found = items(value)
        if len(found) < PAGE and isinstance(value, dict) and (value.get("page") or {}).get("hasMore"):
            raise Changed
        return [thing(kind, x, door) for x in found]
    return name, lambda f: {"offset": 0, "limit": PAGE, "select": select(kind, nodes(f))}, read

def _date(value, row, door):
    value = value.get("date") if isinstance(value, dict) and "date" in value else value
    if value is not None and not isinstance(value, str):
        raise Changed
    return value

def _status(value, row, door):
    if not isinstance(value, dict) or not isinstance(value.get("name"), str):
        raise Changed
    return {"name": value["name"]}

def _lead(value, row, door):
    if value is not None and not (isinstance(value, dict) and value.get("name")):
        raise Changed
    return value

PARENTS = ("Project", "Initiative", "Team", "Issue", "Release", "Cycle")  # what a document can be in, by ListDocuments' parent.type

def _parent(value, row, door):
    """The project a document is in, None for one that is in something else."""
    if value is None:
        return None
    kind = isinstance(value, dict) and (value.get("entityName") or value.get("type"))
    if kind not in PARENTS or kind == "Project" and not (value.get("id") and value.get("name")):
        raise Changed
    return {"id": value["id"], "name": value["name"]} if kind == "Project" else None

FIELDS["ProjectMilestone"] = {"id": ("id", True, plain), "name": ("name", True, plain), "targetDate": ("targetDate", True, _date)}
FIELDS["Project"] = {
    **{name: (name, True, plain) for name in ("id", "name", "url", "description")}, "slugId": ("url", True, _slug), "content": _content("Project"), "targetDate": ("targetDate", True, _date),
    "status": ("status", True, _status), "lead": ("lead", {"select": {"id": True, "name": True}}, _lead),
    "teams": _some_of("teams", "Team"), "projectMilestones": _some_of("milestones", "ProjectMilestone")}
FIELDS["Document"] = {**{name: (name, True, plain) for name in ("id", "title", "url", "createdAt", "updatedAt")}, "content": _content("Document"), "project": ("parent", True, _parent)}

MAYBE["Project"], MAYBE["Document"], MAYBE["ProjectMilestone"] = ("description", "targetDate"), ("body",), ("targetDate",)

def _only(arguments, *known):
    for name in arguments:
        if name not in known:
            raise Unknown(name)

def _own(tree):
    """What a project's own row answers: its documents and its issues are lists of other tools."""
    return [f for f in tree if f.name not in ("documents", "issues")]

def project_thing(door, row, tree):
    """The project of `row`, which was selected with _own(tree), with the lists `tree` asks for: each is read only when it is asked for."""
    out = thing("Project", row, door)
    for f in tree:
        if f.name == "documents":
            out["documents"] = lambda a, f=f: _documents(door, row["id"], a, nodes(f))
        elif f.name == "issues":
            out["issues"] = lambda a, f=f: _newest(door, row["id"], a, f)
    return out

def _documents(door, project, arguments, tree):
    """Every document of the project with the id `project`, the newest first and always in one order; the texts ten in a call. For the question
    whether anything changed, which sees 50, the newest is the one changed last."""
    _only(arguments, "first", "after")
    by = "updatedAt" if {f.name for f in tree} == {"id", "updatedAt"} else "createdAt"
    listed = select("Document", [f for f in tree if f.name not in ("content", "project")])
    try:
        found = door.pages("ListDocuments", {"parent": {"type": "Project", "id": project}, "select": {**listed, by: True}})
    except Refused as e:
        raise _gone("Project") if missing(e) else e
    if not found:
        _there(door, "Project", project, {"id": True})  # a project that is gone is not one without documents
    if any(not isinstance(row.get(by), str) for row in found):
        raise Changed
    found.sort(key=lambda row: (row[by], row["id"]), reverse=True)
    return [{**d, "project": {"id": project}} for d in _with_texts(door, found, tree)]

def _with_texts(door, found, tree):
    if any(f.name == "content" for f in tree):
        texts = door.entities("Document", [row["id"] for row in found], {"id": True, "body": True})
        found = [{**row, "body": text.get("body")} for row, text in zip(found, texts) if text and not text.get("trashed")]  # one deleted since is gone
    return [thing("Document", row, door) for row in found]

def _newest(door, project, arguments, field):
    """The issue that changed last, for the question whether anything did. Everything else about a project's issues is asked of `issues`."""
    if arguments != {"first": 1, "orderBy": "updatedAt", "includeArchived": True} or [f.name for f in field.tree] != ["nodes"] or {f.name for f in nodes(field)} != {"id", "updatedAt"}:
        raise Unknown("issues")
    found = rows(door.read("ListIssues", {"view": {"type": "Project", "projectId": project}, "archiveMode": "all", "orderBy": "updatedAt", "orderDirection": "DESC",
                                          "limit": 2, "select": {"id": True, "updatedAt": True}}))
    when = [row.get("updatedAt") for row in found]
    if not all(isinstance(w, str) for w in when) or when != sorted(when, reverse=True):  # two, to see that the newest does come first
        raise Changed
    return found[:1]

@root("project")
def _project(door, field):
    _only(field.arguments, "id")
    id, own = field.arguments["id"], _own(field.tree)
    row = {"id": id} if not own and fc_linearstore.UUID.fullmatch(id) else _there(door, "Project", id, select("Project", own))
    return project_thing(door, row, field.tree)

@root("projects")
def _projects(door, field):
    """By an id or a slug one call, by a name all that the person can see, 50 in a call."""
    _only(field.arguments, "filter", "first", "after")
    wanted, tree, found = field.arguments.get("filter"), nodes(field), []
    def passing(rows):
        if any(not isinstance(row.get(k), str) for row in rows for k in ("id", "name", "url")):
            raise Changed
        return [row for row in rows if fc_lineargql.passes({"id": row["id"], "name": row["name"], "slugId": _slug(row["url"], row, door)}, wanted)]
    way = wanted["or"][0] if wanted and len(wanted.get("or") or ()) == 1 else wanted or {}
    name, want = next(iter(way.items())) if len(way) == 1 else (None, None)
    one = name in ("id", "slugId") and isinstance(want, dict) and set(want) == {"eq"}
    if one:
        known = _slugs.get((door.holder, want["eq"]))
        if known and not _own(tree):
            return [project_thing(door, {"id": known}, tree)]
        found = passing([row for row in door.entities("Project", [want["eq"]], {**select("Project", _own(tree)), "name": True, "url": True}) if row and not row.get("trashed")])
    if not found and not (one and name == "id"):  # also for a slug that was not found
        listed = select("Project", [f for f in _own(tree) if f.name != "content"])
        found = passing(door.pages("ListProjects", {"view": {"type": "All"}, "orderBy": "createdAt", "select": {**listed, "name": True, "url": True}}))
        if any(f.name == "content" for f in tree):
            found = [{**row, "content": _text(door, "Project", row["id"])} for row in found]
    _slugs.update({(door.holder, _slug(row["url"], row, door)): row["id"] for row in found})
    return [project_thing(door, row, tree) for row in found]

def _document_thing(door, id, tree):
    return thing("Document", _there(door, "Document", id, select("Document", tree)), door)

@root("document")
def _document(door, field):
    _only(field.arguments, "id")
    return _document_thing(door, field.arguments["id"], field.tree)

@root("searchDocuments")
def _search(door, field):
    """The documents whose title holds the term, from the titles of all the person can see: the tool that searches goes by meaning, and gives no
    sign of what it left out. Words that are only in a text are not found, which `doc search` says."""
    _only(field.arguments, "term", "first")
    _only([f.name for f in field.tree], "nodes")
    when, found = _titles.get(door.holder, (0, None))
    if found is None or time.monotonic() - when > SEEN_SECONDS:
        found = door.pages("ListDocuments", {"select": {name: True for name in ("id", "title", "url", "createdAt", "updatedAt", "parent")}})
        if any(not isinstance(row.get("title"), str) for row in found):
            raise Changed
        _titles[door.holder] = time.monotonic(), found
    found = [row for row in found if field.arguments["term"].lower() in row["title"].lower()]
    return _with_texts(door, found[:field.arguments.get("first", PAGE)], nodes(field))

def _written(door, kind, tool, arguments, text=None):
    """The tool's answer, which names the thing and says nothing of whether the change was made; a `text` takes the place of the one there now."""
    try:
        answer = door.write(tool, arguments) if text is None else fc_linearedits.replace(door, kind, arguments[kind.lower()]["id"], text, tool, arguments)
    except Refused as e:
        raise _gone(kind) if missing(e) else e
    return answer

def _update(door, field, kind, tool, known):
    _only(field.arguments, "id", "input")
    id, given = field.arguments["id"], dict(field.arguments["input"])
    _only(given, *known)
    if not given or not all(isinstance(v, str) for v in given.values()):
        raise Unknown("input")
    text = given.get("content")
    if text is not None:
        text = fc_linearedits.as_linear(kind, id, text)
        given["content"] = [{"type": "replace", "value": text}]
    _written(door, kind, tool, {kind.lower(): {"id": id}, **given}, text)
    return {"success": True}

@root("projectUpdate", "mutation")
def _project_update(door, field):
    return _update(door, field, "Project", "UpdateProject", ("content",))

@root("documentUpdate", "mutation")
def _document_update(door, field):
    return _update(door, field, "Document", "UpdateDocument", ("title", "content"))

@root("documentCreate", "mutation")
def _document_create(door, field):
    _only(field.arguments, "input")
    given = field.arguments["input"]
    _only(given, "title", "content", "projectId")
    if len(given) != 3 or not all(isinstance(v, str) for v in given.values()):
        raise Unknown("input")
    answer = _written(door, "Project", "CreateDocument", {"title": given["title"], "content": given["content"], "parent": {"type": "Project", "id": given["projectId"]}})
    _titles.pop(door.holder, None)
    return _read_back(field, "document", answer, given["title"], "the project", lambda id, asked: _document_thing(door, id, asked))

@root("projectCreate", "mutation")
def _project_create(door, field):
    _only(field.arguments, "input")
    given = field.arguments["input"]
    _only(given, "name", "teamIds")
    if len(given) != 2:
        raise Unknown("input")
    answer = door.write("CreateProject", {"name": given["name"], "teams": [{"id": id} for id in given["teamIds"]]})
    return _read_back(field, "project", answer, given["name"], "Linear",
                      lambda id, asked: project_thing(door, _there(door, "Project", id, select("Project", _own(asked))), asked))

def _read_back(field, kind, answer, title, where, read):
    """What a mutation that made a thing answers: `read(id, fields)` of the one the tool's answer names under `kind`."""
    asked = next((f.tree for f in field.tree if f.name == kind), ())
    if not asked:
        return {"success": True}
    try:
        made = answer.get(kind)
        if not isinstance(made, dict) or not isinstance(made.get("id"), str):
            raise Changed
        found = read(made["id"], asked)
        return {"success": True, kind: {f.name: field_of(found, f.name, f.arguments) for f in asked}}
    except (RuntimeError, OSError) as e:  # an OSError, as for every write that may have gone through: it is not to be sent again
        raise OSError(f"The {kind} \"{title}\" was created in Linear, but it could not be read back: {str(e).rstrip('.')}. "
                      f"Look for it in {where} before creating it again.") from e
