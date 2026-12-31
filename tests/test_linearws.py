import hermetic  # first: no test sees the real home
import http.client, importlib.machinery, importlib.util, io, json, os, subprocess, tempfile, unittest, urllib.error
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
import sys
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_linearapi  # noqa: E402


KEY, URL = "lin_api_SECRET_do_not_print", "https://linear.app/acme/project/my-shop-abc123"
UP = "https://uploads.linear.app/org-1/file-1/shot.png"


class Verbs(unittest.TestCase):
    """The `compose linear` verbs that serve what a Linear MCP tool would: each through fc_repolist.cmd_linear with Linear's answers faked."""
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp()).resolve()
        (self.repo / ".compose").mkdir()
        (self.repo / ".compose" / "linear.json").write_text(json.dumps({"project": URL, "team": "Engineering"}))
        self.calls, self.answers = [], {}
        for mod, name, value in ((fc.fc_config, "LINEAR_KEY", KEY), (fc.fc_config, "WORKSPACE", "work"), (fc.fc_linear, "linear_gql", self.gql)):
            p = mock.patch.object(mod, name, value); p.start(); self.addCleanup(p.stop)

    def gql(self, query, variables):
        q = " ".join(query.split())
        self.calls.append((q, variables))
        if "projects(filter: {slugId" in q:  # the repo's own project, for the scope check
            return {"projects": {"nodes": [{"id": "p1", "name": "Shop", "url": URL, "teams": {"nodes": [{"id": "t1", "name": "Engineering", "key": "ENG"}]}}]}}
        for needle, answer in self.answers.items():
            if needle in q:
                return answer(variables) if callable(answer) else answer
        raise AssertionError(f"unexpected Linear call: {q}")

    def args(self, action, *target, **kw):
        return SimpleNamespace(**{**dict(repo=str(self.repo), project=None, action=action, target=list(target), body=False, comments=False, json=False, append=False,
                                         description=False, any_project=False, fresh=False, label=None, parent=None, search=None, state=None, title=None, priority=None,
                                         blocked_by=None, file=None, section=None, expect=None, create=None, into=None, add_label=None, skip_qa=False, drop_label=None,
                                         add_blocked_by=None, drop_blocked_by=None, milestone=None, subsections=None, quote=None, assignee=None, out=None, set=None, linked=False, team=None), **kw})

    def run_verb(self, action, *target, **kw):
        with redirect_stdout(io.StringIO()) as out:
            fc.fc_repolist.cmd_linear(self.args(action, *target, **kw))
        return out.getvalue().splitlines()

    def fails(self, action, *target, **kw):
        err = io.StringIO()
        with redirect_stderr(err), self.assertRaises(SystemExit) as e:
            self.run_verb(action, *target, **kw)
        return (e.exception.code if isinstance(e.exception.code, str) else "") + err.getvalue().strip()

    def sent(self, needle):
        return [v for q, v in self.calls if needle in q]

    def page(self, key, nodes):
        return {key: {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}}

    def test_users_search_matches_name_display_name_and_email(self):
        self.answers["users(first: 100"] = self.page("users", [{"id": "u1", "name": "Ann Lee", "displayName": "ann", "email": "ann@acme.co"}])
        self.assertEqual(self.run_verb("users", search="ann"), ["Ann Lee (@ann) ann@acme.co"])
        self.assertEqual(self.sent("users(first: 100")[0]["f"], {"or": [{f: {"containsIgnoreCase": "ann"}} for f in ("name", "displayName", "email")]})
        self.run_verb("users")
        self.assertIsNone(self.sent("users(first: 100")[1]["f"])

    def test_milestones_lists_the_projects_milestones_with_their_ids(self):
        # #594
        self.answers["projectMilestones"] = {"project": {"projectMilestones": {"nodes": [{"id": "m1", "name": "Beta", "targetDate": "2026-12-31"}, {"id": "m2", "name": "GA", "targetDate": None}]}}}
        self.assertEqual(self.run_verb("milestones"), ["Beta m1 2026-12-31", "GA m2 -"])
        self.assertEqual(self.sent("projectMilestones"), [{"id": "p1"}])

    def test_teams_and_each_teams_states_in_board_order_under_composes_names(self):
        self.answers["teams(first: 100, after: $after) { pageInfo { hasNextPage endCursor } nodes { id key name } }"] = self.page("teams", [{"id": "t1", "key": "ENG", "name": "Engineering"}])
        self.assertEqual(self.run_verb("teams"), ["ENG Engineering"])
        states = lambda: [{"key": "ENG", "name": "Engineering", "states": {"nodes": [{"name": "Done", "type": "completed", "position": 3, "team_name": "Staged"}, {"name": "Todo", "type": "unstarted", "position": 1}]}},
                          {"key": "DES", "name": "Design", "states": {"nodes": [{"name": "Backlog", "type": "backlog", "position": 0}]}}]
        self.answers["states { nodes { name type position } }"] = lambda v: self.page("teams", states())
        self.assertEqual(self.run_verb("states"), ["ENG Todo unstarted", "ENG Done completed (the team's own name: Staged)", "DES Backlog backlog"])
        self.assertEqual(self.run_verb("states", "design"), ["DES Backlog backlog"])
        self.assertEqual(self.run_verb("states", "ENG")[0], "ENG Todo unstarted")
        self.assertIn("no team 'ops'", self.fails("states", "ops"))

    def test_projects_list_search_and_one_by_name_slug_url_or_id(self):
        project = {"id": "p1", "name": "Shop", "slugId": "abc123", "url": URL, "status": {"name": "In Progress"}, "teams": {"nodes": [{"key": "ENG"}, {"key": "DES"}]},
                   "content": "# Shop\n\nBody.\n", "lead": {"name": "Ann"}, "targetDate": "2027-01-31"}
        self.answers["projects(first: 100"] = self.page("projects", [project])
        line = f"In Progress Shop (ENG, DES) {URL}"
        self.assertEqual(self.run_verb("projects", search="sho"), [line])
        self.assertEqual(self.sent("projects(first: 100")[0]["f"], {"name": {"containsIgnoreCase": "sho"}})
        self.assertEqual(self.run_verb("projects", "Shop", body=True), [line, "lead Ann, target 2027-01-31", "# Shop", "", "Body."])
        self.assertEqual(self.sent("projects(first: 100")[1]["f"], {"or": [{"slugId": {"eq": "Shop"}}, {"name": {"eqIgnoreCase": "Shop"}}]})
        self.run_verb("projects", URL)
        self.assertEqual(self.sent("projects(first: 100")[2]["f"], {"or": [{"slugId": {"eq": "abc123"}}, {"name": {"eqIgnoreCase": URL}}]})
        self.run_verb("projects", "264604d4-a105-4010-a19f-70ec9942b7ca")
        self.assertEqual(self.sent("projects(first: 100")[3]["f"], {"or": [{"id": {"eq": "264604d4-a105-4010-a19f-70ec9942b7ca"}}]})
        self.answers["projects(first: 100"] = self.page("projects", [])
        self.assertIn("no project 'Nope'", self.fails("projects", "Nope"))
        self.assertEqual(self.run_verb("projects"), [])

    ENG, DES = {"id": "t1", "key": "ENG", "name": "Engineering"}, {"id": "t2", "key": "DES", "name": "Design"}

    def test_project_set_writes_the_link_and_only_reads_linear(self):
        file, slug = self.repo / ".compose" / "linear.json", "till-0123456789ab"
        url, link = f"https://linear.app/acme/project/{slug}", lambda: json.loads(file.read_text())
        till = lambda *teams: {"id": "p2", "name": "Till", "url": url, "teams": {"nodes": list(teams)}}
        file.write_text(json.dumps({"project": URL, "team": "Old", "repo": "acme/shop", "types": {"task": "Task"}, "listed": URL, "repos": 2}))
        self.answers["projects(first: 100"] = self.page("projects", [till(self.ENG)])
        self.assertEqual(json.loads("\n".join(self.run_verb("project", set=slug, json=True))), {"project": url, "team": "Engineering", "name": "Till"})
        self.assertEqual(link(), {"project": url, "team": "Engineering", "repo": "acme/shop", "types": {"task": "Task"}})
        self.assertEqual(self.sent("projects(first: 100")[0]["f"]["or"][0], {"slugId": {"eq": "0123456789ab"}})
        self.assertEqual(json.loads("\n".join(self.run_verb("project", linked=True, json=True))), {"project": url, "team": "Engineering", "name": "Till"})
        self.answers["projects(first: 100"] = self.page("projects", [till(self.ENG, self.DES)])
        self.assertIn("pass --team <name>: Engineering, Design", self.fails("project", set="Till"))
        self.assertIn("no team 'ops' on project Till", self.fails("project", set="Till", team="ops"))
        self.assertEqual(link()["team"], "Engineering")
        self.run_verb("project", set="Till", team="des")
        self.assertEqual(link()["team"], "Design")
        for nodes, said in (([], "no project 'Till'"), ([till(self.ENG)] * 2, "2 projects are called")):
            self.answers["projects(first: 100"] = self.page("projects", nodes)
            self.assertIn(said, self.fails("project", set="Till"))
        file.write_text("{damaged")
        self.assertIn("is damaged, so nothing was written", self.fails("project", set="Till"))
        self.assertEqual((file.read_text(), [q for q, _ in self.calls if q.startswith("mutation")]), ("{damaged", []))

    def test_project_set_from_a_linked_worktree_writes_in_the_main_checkout(self):
        main, tree = self.repo / "main", self.repo / "tree"
        main.mkdir(); (tree / ".compose").mkdir(parents=True)
        (tree / ".compose" / "linear.json").write_text(json.dumps({"repo": "acme/shop"}))
        self.answers["projects(first: 100"] = self.page("projects", [{"name": "Shop", "url": URL, "teams": {"nodes": [self.ENG]}}])
        with mock.patch.object(fc.fc_core, "checkout", lambda p: fc.fc_core.Checkout((Path(p), main / ".git", main / ".git"))):
            self.run_verb("project", set=URL, repo=str(tree))
        self.assertEqual(json.loads((main / ".compose" / "linear.json").read_text()), {"repo": "acme/shop", "project": URL, "team": "Engineering"})

    def test_projects_create_refuses_a_taken_name_and_an_unknown_team_before_it_writes(self):
        self.answers["teams(first: 100"] = self.page("teams", [self.ENG, self.DES])
        self.answers["projects(first: 100"] = self.page("projects", [{"name": "Till", "url": URL}])
        for said, kw in (("needs a name", {"create": " "}), ("needs --team", {"create": "Till", "team": None}), ("no team 'ops'", {"create": "Till", "team": "ops"}), ("there is a project 'Till' already", {"create": "till"})):
            self.assertIn(said, self.fails("projects", **{"team": "ENG", **kw}))
        self.assertEqual(self.sent("projects(first: 100"), [{"f": {"name": {"eqIgnoreCase": "till"}}, "after": None}])
        self.answers["projects(first: 100"] = self.page("projects", [])
        self.answers["projectCreate"] = {"projectCreate": {"success": True, "project": {"name": "Till", "url": URL, "status": {"name": "Backlog"}, "teams": {"nodes": [self.DES]}}}}
        self.assertEqual(self.run_verb("projects", create=" Till ", team="design"), [f"Backlog Till (DES) {URL}"])
        self.assertEqual(self.sent("projectCreate"), [{"in": {"name": "Till", "teamIds": ["t2"]}}])

    def issue(self, project="p1"):
        return {"issue": {"id": "i1", "identifier": "ENG-7", "project": {"id": project, "name": "Shop" if project == "p1" else "Other"}, "description": f"look ![a]({UP}) and ![b]({UP}) and ![c](https://example.com/x.png)",
                          "attachments": {"nodes": [{"id": "a1", "title": "PR 12", "sourceType": "github", "url": "https://github.com/acme/api/pull/12"}]},
                          "comments": {"nodes": [{"id": "c1", "body": "[spec](https://uploads.linear.app/org-1/file-2/spec.pdf)"}, {"id": "c2", "body": "no files"}]}}}

    def test_attachments_lists_the_issues_links_then_each_upload_once_with_where_it_is(self):
        self.answers["issue(id: $id)"] = self.issue()
        self.assertEqual(self.run_verb("attachments", "ENG-7"), ["attachment a1 github PR 12 https://github.com/acme/api/pull/12", f"upload description {UP}",
                                                                 "upload comment c1 https://uploads.linear.app/org-1/file-2/spec.pdf",
                                                                 "(compose linear download <upload url> saves one to a file and prints its path)"])
        self.assertEqual(len(json.loads("\n".join(self.run_verb("attachments", "ENG-7", json=True)))), 3)

    def test_an_issue_of_another_project_is_refused_unless_any_project(self):
        self.answers["issue(id: $id)"] = self.issue(project="p2")
        self.assertIn("ENG-7 is not in project Shop; pass --any-project to use it", self.fails("attachments", "ENG-7"))
        self.assertEqual(len(self.run_verb("attachments", "ENG-7", any_project=True)), 4)
        self.assertIn("attachments needs an issue id", self.fails("attachments"))

    def test_download_saves_each_upload_under_its_name_with_an_extension_and_prints_the_path(self):
        with mock.patch.object(fc_linearapi, "fetch_upload", side_effect=[(b"PNG", "image/png"), (b"PDF", "application/pdf"), (b"RAW", "image/png")]) as fetch:
            (path,) = self.run_verb("download", UP)
            both = self.run_verb("download", "https://uploads.linear.app/o/f/spec.pdf", "https://uploads.linear.app/o/f/6f1c")
            self.addCleanup(lambda: [Path(p).unlink(missing_ok=True) for p in [path, *both]])
            self.assertEqual((Path(path).name, Path(path).read_bytes()), ("shot.png", b"PNG"))
            self.assertEqual([Path(p).name for p in both], ["spec.pdf", "6f1c.png"])
            self.assertEqual(len({Path(p).parent for p in both}), 1)
            target = self.repo / "out.png"
            fetch.side_effect = [(b"X", "image/png")]
            self.assertEqual(self.run_verb("download", UP, out=str(target)), [str(target)])
            self.assertEqual(target.read_bytes(), b"X")
        self.assertIn("download needs an upload url", self.fails("download"))
        self.assertIn("--out names one file", self.fails("download", UP, UP, out=str(target)))

    def test_a_failed_download_is_one_line_and_never_names_the_key(self):
        with mock.patch.object(fc_linearapi, "fetch_upload", side_effect=RuntimeError("Linear answered HTTP 403 for the upload")):
            err = self.fails("download", UP)
        self.assertEqual(err, "linear download: Linear answered HTTP 403 for the upload")

    def test_assign_resolves_me_a_name_or_none_and_refuses_an_unknown_or_ambiguous_user(self):
        self.answers["issue(id: $id)"] = self.issue()
        self.answers["viewer { id name }"] = {"viewer": {"id": "u1", "name": "Ann Lee"}}
        self.answers["issueUpdate"] = {"issueUpdate": {"success": True}}
        users = [{"id": "u2", "name": "Bob Ray", "displayName": "bob", "email": "bob@acme.co"}]
        self.answers["users(first: 5"] = lambda v: {"users": {"nodes": users}}
        self.assertEqual(self.run_verb("assign", "ENG-7", "me"), ["assigned ENG-7 to Ann Lee"])
        self.assertEqual(self.run_verb("assign", "ENG-7", "bob"), ["assigned ENG-7 to Bob Ray"])
        self.assertEqual(self.run_verb("assign", "ENG-7", "none"), ["unassigned ENG-7"])
        self.assertEqual([v["in"] for v in self.sent("issueUpdate")], [{"assigneeId": "u1"}, {"assigneeId": "u2"}, {"assigneeId": None}])
        self.assertEqual(self.sent("users(first: 5")[0]["f"], {"or": [{k: {"eqIgnoreCase": "bob"}} for k in ("displayName", "name", "email")]})
        users[:] = []
        self.assertIn("0 users are called 'zed'", self.fails("assign", "ENG-7", "zed"))
        users[:] = [{"id": "u2", "name": "Bob Ray", "displayName": "bob", "email": "b@acme.co"}, {"id": "u3", "name": "Bob Roy", "displayName": "bobr", "email": "r@acme.co"}]
        self.assertIn("2 users are called 'bob': Bob Ray b@acme.co, Bob Roy r@acme.co", self.fails("assign", "ENG-7", "bob"))
        self.assertIn("assign takes an issue id and a user", self.fails("assign", "ENG-7"))
        self.assertEqual(len(self.sent("issueUpdate")), 3)  # the refusals wrote nothing

    def test_delete_comment_checks_the_comments_issue_is_in_the_project_then_deletes_it(self):
        comment = {"comment": {"id": "c1", "issue": {"identifier": "ENG-7", "project": {"id": "p1", "name": "Shop"}}}}
        self.answers["comment(id: $id)"] = lambda v: comment
        self.answers["commentDelete"] = {"commentDelete": {"success": True}}
        self.assertEqual(self.run_verb("delete-comment", "c1"), ["deleted the comment on ENG-7"])
        self.assertEqual(self.sent("commentDelete"), [{"id": "c1"}])
        comment["comment"]["issue"]["project"] = {"id": "p2", "name": "Other"}
        self.assertIn("ENG-7 is not in project Shop; pass --any-project", self.fails("delete-comment", "c1"))
        self.assertEqual(len(self.sent("commentDelete")), 1)
        self.run_verb("delete-comment", "c1", any_project=True)
        self.assertEqual(len(self.sent("commentDelete")), 2)
        self.assertIn("delete-comment takes one comment id", self.fails("delete-comment"))

    def test_doc_search_prints_the_workspaces_documents_like_doc_list(self):
        self.answers["searchDocuments"] = {"searchDocuments": {"nodes": [{"id": "d1", "title": "Tech doc", "updatedAt": "2026-11-12T10:00:00Z", "url": "u", "project": {"name": "Shop"}},
                                                                         {"id": "d2", "title": "Notes", "updatedAt": "2026-10-01T10:00:00Z", "url": "u", "project": None}]}}
        self.assertEqual(self.run_verb("doc", "search", "tech", "doc"), ["d1 2026-11-12 Tech doc (Shop)", "d2 2026-10-01 Notes"])
        self.assertEqual(self.sent("searchDocuments"), [{"t": "tech doc"}])
        self.assertIn("doc search needs terms", self.fails("doc", "search"))
        node = self.answers["searchDocuments"]["searchDocuments"]["nodes"][0]
        for found, more in ((49, False), (50, True)):  # with a browser sign-in
            self.answers["searchDocuments"]["searchDocuments"]["nodes"] = [node] * found
            with mock.patch.dict(fc.fc_linearws.fc_signlinear.TOKENS, {KEY: "work"}), redirect_stderr(io.StringIO()) as err:
                self.run_verb("doc", "search", "tech")
            self.assertEqual("there may be more" in err.getvalue(), more)

    def test_list_takes_an_assignee_and_any_project_without_the_project_lookup(self):
        self.answers["issues(first: 100"] = self.page("issues", [{"identifier": "ENG-1", "title": "T", "state": {"name": "Todo"}, "labels": {"nodes": []}}])
        self.assertEqual(self.run_verb("list", assignee="me", any_project=True), ["ENG-1 Todo - T"])
        self.run_verb("list", assignee="Ann@Acme.co", any_project=True, state="Todo")
        f = [v["f"] for v in self.sent("issues(first: 100")]
        self.assertEqual(f[0], {"assignee": {"isMe": {"eq": True}}})
        self.assertEqual(f[1]["assignee"], {"or": [{k: {"eqIgnoreCase": "Ann@Acme.co"}} for k in ("displayName", "name", "email")]})
        self.assertFalse([1 for q, _ in self.calls if "projects(filter" in q])
        self.run_verb("list", assignee="me")  # without the flag it stays in the repo's project
        self.assertEqual(self.sent("issues(first: 100")[2]["f"], {"project": {"id": {"eq": "p1"}}, "assignee": {"isMe": {"eq": True}}})

    def test_without_a_key_each_verb_stops_with_the_line_that_stores_one(self):
        p = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / "bin" / "compose"), "linear", "whoami"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 1)
        self.assertIn("compose linear needs a Linear key for workspace 'default'", p.stderr)
        with mock.patch.object(fc.fc_config, "LINEAR_KEY", None):
            self.assertIn("compose linear needs a Linear key", self.fails("users"))
        self.assertEqual(self.calls, [])


class FakeOpener:
    """urllib's opener: answers each request with the next of `replies`, an exception to raise or (bytes, content type) to return, and keeps the requests."""
    def __init__(self, replies):
        self.replies, self.requests = list(replies), []

    def open(self, req, timeout=None):
        self.requests.append(req)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        data, kind = reply
        out = mock.MagicMock()
        out.__enter__.return_value = out
        out.read.side_effect = lambda n=-1: data[:n] if n >= 0 else data
        out.headers.get_content_type.return_value = kind
        return out


def http_error(code, location=None):
    headers = http.client.HTTPMessage()
    if location:
        headers["Location"] = location
    return urllib.error.HTTPError("https://uploads.linear.app/x", code, "x", headers, io.BytesIO(b""))


class FetchUpload(unittest.TestCase):
    def fetch(self, url, replies):
        opener = FakeOpener(replies)
        with mock.patch.object(fc.fc_config, "LINEAR_KEY", KEY), mock.patch.object(fc_linearapi.urllib.request, "build_opener", return_value=opener):
            return opener, fc_linearapi.fetch_upload(url)

    def test_the_key_goes_in_the_authorization_header_to_the_upload_host_only(self):
        opener, got = self.fetch(UP, [(b"PNG", "image/png")])
        self.assertEqual(got, (b"PNG", "image/png"))
        self.assertEqual([(r.full_url, r.get_header("Authorization")) for r in opener.requests], [(UP, KEY)])
        for url in ("https://example.com/a.png", "http://uploads.linear.app/a", "https://uploads.linear.app.evil.test/a", "https://evil.test/uploads.linear.app/a", "file:///etc/passwd"):
            with self.subTest(url), self.assertRaises(RuntimeError) as e:
                self.fetch(url, [])
            self.assertIn("not a Linear upload", str(e.exception))
            self.assertNotIn(KEY, str(e.exception))

    def test_a_redirect_is_followed_without_the_key_and_only_to_https(self):
        opener, got = self.fetch(UP, [http_error(302, "https://storage.example.com/signed?x=1"), (b"DATA", "image/jpeg")])
        self.assertEqual(got, (b"DATA", "image/jpeg"))
        self.assertEqual([(r.full_url, r.get_header("Authorization")) for r in opener.requests], [(UP, KEY), ("https://storage.example.com/signed?x=1", None)])
        with self.assertRaises(RuntimeError):
            self.fetch(UP, [http_error(302, "http://storage.example.com/plain")])
        with self.assertRaises(RuntimeError):
            self.fetch(UP, [http_error(302, UP)] * 6)  # a loop ends

    def test_an_error_status_says_the_link_may_have_expired_without_the_url_query(self):
        with self.assertRaises(RuntimeError) as e:
            self.fetch(UP + "?signature=SECRET", [http_error(403)])
        self.assertIn("HTTP 403", str(e.exception))
        self.assertIn("expired", str(e.exception))
        self.assertNotIn("SECRET", str(e.exception))
        with self.assertRaises(RuntimeError) as e:
            self.fetch(UP, [http_error(500)])
        self.assertEqual(str(e.exception), "Linear answered HTTP 500 for the upload")

    def test_a_file_over_the_limit_is_not_kept(self):
        with mock.patch.object(fc_linearapi, "UPLOAD_LIMIT", 3), self.assertRaises(RuntimeError) as e:
            self.fetch(UP, [(b"ABCD", "image/png")])
        self.assertIn("over", str(e.exception))


if __name__ == "__main__":
    unittest.main()
