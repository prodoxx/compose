"""Every question the CLI asks Linear, found in the code of bin/ itself, and the request each one makes with a pasted key.
`python3 tests/linear_questions_kit.py` writes the record of those requests again: run it only when a question is meant to change.
What the record proves: the text of every question, the address, the method, the headers, and how the variables below are written out.
What it does not: which variables a command builds (the filters below repeat what the callers build, and those callers have their own
tests), the order and number of the calls, and the download of a file from uploads.linear.app, which is no question."""
import hermetic  # first: no key and no config of the real home
import ast, importlib, io, itertools, json, os, re, sys, urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
RECORD = ROOT / "tests" / "linear_agent" / "key-requests.json"
sys.path.insert(0, str(ROOT / "bin"))
import fc_config, fc_labels, fc_linearapi, fc_linearws  # noqa: E402

ASKS = {"linear_gql": 0, "gql": 0, "linear_pages": 0, "_paged": 0, "_linear_post": 0}  # what asks Linear, and which argument is the text; fc_signlinear.post takes it second
UUID = "3f2b8c1e-9d47-4e6a-8b15-00000000000{}".format
NAMED = lambda name: {"name": {"eqIgnoreCase": name}}
IN_PROJECT = {"project": {"id": {"eq": UUID(1)}}}
VALUES = {  # for each type a question declares, the values it is asked with in turn; the filters are the ones the callers build
    "String!": ['Zoë\'s "text"\n- a line'], "String": [None, "a cursor of Linear's"], "ID!": [UUID(1)], "ID": [UUID(1)], "[ID!]": [[UUID(1), "ENG-2"]], "[String!]!": [[UUID(3), UUID(4)]],
    "IssueFilter": [{**IN_PROJECT, "assignee": fc_linearapi.user_filter("ann")}, {"assignee": {"isMe": {"eq": True}}}, {**IN_PROJECT, "parent": {"id": {"eq": "ENG-9"}}},
                    {**IN_PROJECT, "searchableContent": {"contains": "cart total"}, "state": NAMED("Todo")}, {**IN_PROJECT, "parent": {"id": {"eq": "ENG-9"}}, "state": {"or": [NAMED("Todo"), NAMED("Ready for Dev")]}},
                    {**IN_PROJECT, "description": {"contains": "```compose"}}, {**IN_PROJECT, "state": {"type": {"nin": ["completed", "canceled"]}}, "labels": {"some": {"or": [NAMED("ready"), NAMED("bug")]}}},
                    *({**IN_PROJECT, "parent": {"id": {"eq": "ENG-9"}}, "labels": {"some": fc_labels.list_filter(l)}} for l in (["Bug"], ["Type > Story"], ["Bug", "Type > Story"]))],
    "UserFilter": [fc_linearapi.user_filter("ann"), fc_linearws.contains("ann", "name", "displayName", "email"), None],
    "ProjectFilter": [{"or": [{"slugId": {"eq": "0b1c"}}, NAMED("Checkout")]}, {"or": [{"id": {"eq": UUID(1)}}]}, {"name": {"containsIgnoreCase": "check"}}, None],
    "IssueCreateInput!": [{"teamId": UUID(5), "title": "A ticket", "description": "Text", "labelIds": [UUID(3)], "priority": 2}],
    "IssueUpdateInput!": [{"title": "A ticket", "description": "Text", "assigneeId": None, "addedLabelIds": [UUID(3)]}],
    "IssueLabelCreateInput!": [{"name": "Ready", "teamId": UUID(5)}], "ProjectCreateInput!": [{"name": "Checkout", "teamIds": [UUID(5)]}], "ProjectUpdateInput!": [{"content": "Text"}], "DocumentUpdateInput!": [{"content": "Text"}],
    "DocumentCreateInput!": [{"title": "A doc", "content": "Text", "projectId": UUID(1)}],
    "WorkflowStateCreateInput!": [{"teamId": UUID(5), "name": "Planning", "type": "unstarted", "color": "#bb87fc", "position": 1.5}]}
SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


class Source:
    """One file of bin/, able to say every text a call in it can ask Linear."""
    all = {}

    def __init__(self, name, text):
        self.name, self.tree, self.busy = name, ast.parse(text), []
        self.up = {c: n for n in ast.walk(self.tree) for c in ast.iter_child_nodes(n)}

    def refuse(self, node, why="a question is built in a way tests/linear_questions_kit.py cannot follow"):
        raise AssertionError(f"bin/{self.name}.py:{node.lineno}: {why}: {ast.unparse(node)}")

    def binding(self, name):
        """(the function that gives `name` its value, whether as a parameter, the names it stores it under), or Nones for one of the module."""
        fn = self.up.get(name)
        while fn:
            if isinstance(fn, SCOPES):
                a = fn.args
                param = name.id in [x.arg for x in (*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg) if x]
                stored = [n for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id == name.id and isinstance(n.ctx, ast.Store)]
                if param or stored:
                    return fn, param, stored
            fn = self.up.get(fn)
        return None, False, []

    def texts(self, node):
        if node in self.busy:
            self.refuse(node)
        self.busy.append(node)
        try:
            return self._texts(node)
        finally:
            self.busy.pop()

    def _texts(self, node):
        if isinstance(node, ast.Constant):
            return [node.value]
        if isinstance(node, ast.IfExp):
            return self.texts(node.body) + self.texts(node.orelse)
        if isinstance(node, ast.Tuple):
            return list(itertools.product(*map(self.texts, node.elts)))
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mod, ast.Add)):
            return [a % b if isinstance(node.op, ast.Mod) else a + b for a in self.texts(node.left) for b in self.texts(node.right)]
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "replace" and not node.keywords:
            return [a.replace(*b) for a in self.texts(node.func.value) for b in itertools.product(*map(self.texts, node.args))]
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in self.all:
            return [getattr(importlib.import_module(node.value.id), node.attr)]
        if isinstance(node, ast.Name):
            fn, param, stored = self.binding(node)
            if not fn and self.name.startswith("fc_"):
                return [getattr(importlib.import_module(self.name), node.id)]
            if param and not stored and isinstance(fn, ast.FunctionDef):
                return self.passed(fn, node)
            if stored and not param and all(isinstance(self.up[n], ast.Assign) for n in stored):
                return [t for n in stored for t in self.texts(self.up[n].value)]
        self.refuse(node)

    def passed(self, fn, name):
        """What the callers of `fn` give its parameter `name`, its default where one gives none."""
        out, args = [], [a.arg for a in fn.args.args]
        i = args.index(name.id)
        for s in self.all.values():
            for n in ast.walk(s.tree):
                if not isinstance(n, (ast.Name, ast.Attribute)) or fn.name != getattr(n, "attr", getattr(n, "id", None)):
                    continue
                c = s.up[n]
                if not (isinstance(c, ast.Call) and c.func is n) or any(isinstance(a, ast.Starred) for a in c.args) or any(k.arg is None for k in c.keywords):
                    s.refuse(c)
                given = c.args[i] if i < len(c.args) else next((k.value for k in c.keywords if k.arg == name.id), None)
                out += s.texts(given) if given else self.texts(fn.args.defaults[i - len(args)])
        return out

    def place(self, n):
        """Which argument is the text when `n` names something that asks Linear, else None."""
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
            return 1 if n.id == "post" and self.name == "fc_signlinear" else ASKS.get(n.id)
        if isinstance(n, ast.Attribute):
            return 1 if n.attr == "post" and ast.unparse(n.value) == "fc_signlinear" else ASKS.get(n.attr)

    def handed_on(self, n):
        """Whether `n`, not called here, goes to a function that calls it by the name `gql`."""
        c = self.up[n]
        if not isinstance(c, ast.Call) or n not in c.args:
            return False
        name = getattr(c.func, "attr", getattr(c.func, "id", None))
        defs = [d for s in self.all.values() for d in ast.walk(s.tree) if isinstance(d, ast.FunctionDef) and d.name == name]
        return bool(defs) and all([a.arg for a in d.args.args][c.args.index(n):][:1] == ["gql"] for d in defs)

    def questions(self):
        """(line, text) of what each call here asks. A function that asks for its caller is followed to its callers' own calls."""
        for n in ast.walk(self.tree):
            i = self.place(n)
            if i is None:
                continue
            call = self.up[n]
            if not (isinstance(call, ast.Call) and call.func is n):
                if not self.handed_on(n):
                    self.refuse(call, "what asks Linear is used under another name, so tests/linear_questions_kit.py cannot see its questions")
                continue
            if len(call.args) <= i:
                self.refuse(call)
            text = call.args[i]
            if isinstance(text, ast.Name):
                fn, param, stored = self.binding(text)
                if param and not stored and getattr(fn, "name", None) in ASKS:
                    continue
            try:
                found = self.texts(text)
            except AssertionError:
                raise
            except Exception:  # noqa: BLE001  whatever went wrong, the place is what helps
                found = []
            if not found or not all(isinstance(t, str) for t in found):
                self.refuse(call)
            yield from ((call.lineno, t) for t in found)


def asked_in(files):
    """{the text of a question: the first place that asks it} in `files`, {module: its code}."""
    Source.all = {name: Source(name, code) for name, code in files.items()}
    out = {}
    for s in Source.all.values():
        for line, text in s.questions():
            out.setdefault(text, f"bin/{s.name}.py:{line}")
    return out


def questions():
    return asked_in({p.stem: p.read_text() for p in sorted((ROOT / "bin").glob("*.py"))})


def variables(text):
    """The variables a question is asked with, one dict for each request of it on record."""
    declared = {name: VALUES[kind] for name, kind in re.findall(r"\$(\w+): ([\w\[\]!]+)", text.split("{", 1)[0])}
    return [{name: v[min(i, len(v) - 1)] for name, v in declared.items()} for i in range(max(map(len, declared.values()), default=1))]


def request(text, given):
    """The whole request `linear_gql` makes of a question with a pasted key, the key itself left out."""
    sent = []
    def urlopen(req, timeout=None):
        sent.append(req)
        return io.BytesIO(b'{"data": {}}')
    with mock.patch.object(urllib.request, "urlopen", urlopen), mock.patch.object(fc_config, "LINEAR_KEY", "lin_api_pasted"), mock.patch.dict(os.environ, {"COMPOSE_NO_PACE": "1", "LINEAR_URL": ""}):
        fc_linearapi.linear_gql(text, given)
    [req] = sent
    return {"url": req.full_url, "method": req.get_method(), "headers": {k: v.replace("lin_api_pasted", "<key>") for k, v in sorted(req.header_items())}, "body": req.data.decode()}


def requests(text):
    return [request(text, given) for given in variables(text)]


if __name__ == "__main__":
    lines = [json.dumps(r) for text in sorted(questions()) for r in requests(text)]
    RECORD.write_text("[\n" + ",\n".join(lines) + "\n]\n")
    print(f"{len(lines)} requests written to {RECORD.relative_to(ROOT)}")
