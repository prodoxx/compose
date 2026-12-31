import hermetic  # first: no test sees the real home
import contextlib, io, json, os, re, sys, tempfile, threading, time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
os.environ["HERDR_ENV"] = ""

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")] + ["linear_world"]: sys.modules.pop(_m, None)
import fc_auth, fc_change, fc_config, fc_core, fc_decide, fc_delivery, fc_evidence, fc_factoryturn, fc_labels, fc_linear, fc_linear_cmd, fc_linearagent, fc_linearapi, fc_lineardocs, fc_lineardoor, fc_linearedits, fc_lineargql, fc_linearmcp, fc_lineartags, fc_linearwait
import fc_linearws, fc_planstate, fc_policy, fc_prd, fc_quick, fc_readiness, fc_regress, fc_repolist, fc_route, fc_signin, fc_signlinear
import linear_world
from linear_world import uid

PROJECT, DOCUMENT = uid(7, 1), uid(8, 1)
READ_DOCUMENT = "query($id: String!) { document(id: $id) { id title content url project { id name } } }"
WRITE_DOCUMENT = "mutation($id: String!, $in: DocumentUpdateInput!) { documentUpdate(id: $id, input: $in) { success } }"
DOCUMENTS = "query($p: String!, $after: String) { project(id: $p) { documents(first: 50, after: $after) { pageInfo { hasNextPage endCursor } nodes { %s } } } }"
SLUG = "a1b2c3d4e5f6"
STAMP = """query($slug: String!) { projects(filter: {slugId: {eq: $slug}}) { nodes { issues(first: 1, orderBy: updatedAt, includeArchived: true) {
  nodes { id updatedAt } } documents(first: 50) { pageInfo { hasNextPage } nodes { id updatedAt } } } } }"""
CREATE = "mutation($in: DocumentCreateInput!) { documentCreate(input: $in) { document { id title url content } } }"


class Doors(unittest.TestCase):
    """Every question is asked through both doors of one made-up workspace, and the answers are the same."""
    def setUp(self):
        self.ask = linear_world.both(self, fc_auth, fc_signin, fc_signlinear, fc_linearagent)
        fc_linearedits.forget_readings()

    def test_two_groups_cannot_give_the_same_name(self):
        for table in (fc_lineardoor.ROOTS, fc_lineardoor.FIELDS):
            with self.assertRaises(KeyError):
                table[next(iter(table))] = None

    # ---------- group: teams, people, labels, files, the viewer ----------
    def test_who_is_signed_in(self):
        self.assertEqual(self.ask("{ viewer { id name organization { name } } }")["viewer"]["organization"], {"name": "Acme"})
        self.ask("{ viewer { id name displayName email organization { name urlKey } teams { nodes { key name } } } }")
        for lacks in ("url", "name"):
            me = linear_world.TOOLS["GetCurrentUser"]({"select": {"name": True, "organization": True}})
            del me["user"]["organization"][lacks]
            self.ask.kit.answers["GetCurrentUser"] = me
            with self.subTest(lacks), self.assertRaises(fc_linearagent.Changed):
                self.gql("{ viewer { id organization { name urlKey } } }")

    def test_teams_their_states_and_labels(self):
        team = linear_world.TEAMS[0]["id"]
        self.ask("query($id: String!) { team(id: $id) { name states { nodes { id name type position } } %s } }" % fc_labels.TEAM_LABELS, {"id": team})
        self.ask('query($id: String!) { team(id: $id) { labels(first: 5, filter: { name: { eqIgnoreCase: "ready" } }) { nodes { id name } } } }', {"id": team})
        self.ask("{ teams(first: 100) { pageInfo { hasNextPage endCursor } nodes { id key name states { nodes { name type position } } } } }")
        with self.assertRaisesRegex(RuntimeError, "Entity not found: Team"):
            self.ask("query($id: String!) { team(id: $id) { name } }", {"id": uid(5, 9)})
        listed = [s["stateType"] for s in linear_world._team_row(linear_world.TEAMS[0])["issueStates"]]
        self.assertIn("duplicate", listed)  # the type the tool gives, and `ask` compared it with the ordinary API's `canceled`
        self.ask.kit.answers["ListTeams"] = lambda a: linear_world._page([{"id": "t", "issueStates": {"items": [], "page": {}}}], a)  # whether there are more is not said
        with self.assertRaises(fc_linearagent.Changed):
            self.gql("{ teams { nodes { states { nodes { name } } } } }")

    def labels(self):
        return self.gql("query($id: String!) { team(id: $id) { %s } }" % fc_labels.TEAM_LABELS, {"id": linear_world.TEAMS[0]["id"]})["team"]["labels"]["nodes"]

    def gql(self, query, variables=None):
        return fc_linearagent.answer(self.ask.path, "acme", query, variables or {}, time.monotonic() + 60)

    def test_labels_come_newest_first_as_from_the_ordinary_api(self):
        self.assertEqual([l["id"] for l in self.labels()], [l["id"] for l in reversed(linear_world.LABELS)])

    def test_a_label_s_name_is_without_its_group_s(self):
        group = {**linear_world._label_row(linear_world.LABELS[0]), "name": "Bug"}
        rows = lambda *names: [group, *({**group, "isGroup": False, "groupType": None, "name": name, "group": {"id": group["id"], "name": "Bug"}} for name in names)]
        def listed(*found):
            self.ask.kit.answers["ListIssueLabels"] = lambda a: linear_world._page(list(found), a)
            return [l["name"] for l in self.labels()]
        self.assertEqual(listed(*rows("Bug > UI", "bug / UI", "Bug > Bug: UI", "Bug > Bug > UI", "Bug: UI", "UI", "Bugs > UI")), ["Bug", "UI", "UI", "Bug: UI", "Bug > UI", "Bug: UI", "UI", "Bugs > UI"])
        with self.assertRaises(fc_linearagent.Changed):
            listed({**group, "groupType": None})

    def test_users_by_each_filter(self):
        query = "query($f: UserFilter) { users(first: 5, filter: $f) { nodes { id name displayName email } } }"
        for f in (None, fc_linearapi.user_filter("ANN"), fc_linearws.contains("berg", "name", "displayName", "email")):
            self.ask(query, {"f": f})

    def test_people_go_on_where_the_page_says(self):
        pages = {0: {"hasMore": True, "nextOffset": 7}, 7: {"hasMore": False}}
        self.ask.kit.answers["ListUsers"] = lambda a: {"items": [linear_world.USERS[a["skip"] // 7]], "page": pages[a["skip"]]}
        query = "{ users(first: 5) { nodes { name } } }"
        self.assertEqual([u["name"] for u in self.gql(query)["users"]["nodes"]], ["Ann Lee", "Bo Berg"])
        for pages[0] in ({"hasMore": True}, {"hasMore": True, "nextOffset": 0}, {}):
            with self.subTest(pages[0]), self.assertRaises(fc_linearagent.Changed):
                self.gql(query)

    def test_the_viewer_s_teams_are_those_they_are_in(self):
        other = {"id": uid(5, 2), "key": "OPS", "name": "Operations"}
        self.ask.kit.answers["ListTeams"] = lambda a: linear_world._page([linear_world.TEAMS[0], other], a)
        self.ask.kit.answers["ListUsers"] = lambda a: linear_world._page(linear_world.USERS if a["team"]["id"] != other["id"] else [], a)
        got = fc_linearagent.answer(self.ask.path, "acme", "{ viewer { teams { nodes { key } } } }", {}, time.monotonic() + 60)
        self.assertEqual(got["viewer"]["teams"]["nodes"], [{"key": "ENG"}])

    def test_a_new_label_is_answered_with_its_id(self):
        mutation = "mutation($name: String!, $team: String!) { issueLabelCreate(input: {name: $name, teamId: $team}) { success issueLabel { id name } } }"
        self.ask(mutation, {"name": "deep-dive", "team": linear_world.TEAMS[0]["id"]})
        self.ask(mutation.replace("teamId: $team", f'teamId: $team, parentId: "{uid(4, 1)}"'), {"name": "Bug", "team": linear_world.TEAMS[0]["id"]})
        self.assertEqual(self.ask.kit.ran[-1][0], "CreateIssueLabel")  # its answer has the group's name in front, and is not read back
        self.ask.kit.answers["CreateIssueLabel"] = {"success": True}  # an answer without the label: it is read back
        got = fc_linearagent.answer(self.ask.path, "acme", mutation, {"name": "ready", "team": linear_world.TEAMS[0]["id"]}, time.monotonic() + 60)
        self.assertEqual(got["issueLabelCreate"]["issueLabel"]["id"], linear_world.LABELS[4]["id"])
        view = self.ask.kit.ran[-1][1]["view"]
        self.assertEqual((view["includeWorkspaceLabels"], view["includeInheritedLabels"]), (False, False))  # another's label of that name is not the new one

    def test_a_person_is_told_once_to_add_the_planning_state(self):
        name = "Engineering " * 20
        self.ask.kit.answers["RetrieveEntities"] = lambda a: {"entities": [{**linear_world._team_row(linear_world.TEAMS[0]), "name": name}]}
        issue = {"id": "i", "identifier": "ENG-1", "state": {"name": "Todo", "type": "unstarted"}, "team": {"id": linear_world.TEAMS[0]["id"], "states": {"nodes": []}}}
        tell = mock.Mock(side_effect=[False, True])  # the first time nothing could show it
        with mock.patch.object(fc_planstate.fc_linear, "linear_issue", return_value=issue), mock.patch.object(fc_planstate.fc_linear, "linear_gql", self.gql), \
                mock.patch.object(sys, "stderr", io.StringIO()) as said:
            for _ in range(3):
                self.assertFalse(fc_planstate.linear_planning("ENG-1", tell))
        sentence = f'Add a state named "Planning" to the team {name} in Linear\'s settings, and Compose will use it.'
        self.assertEqual(said.getvalue(), f"linear ENG-1 not moved to Planning: {sentence}\n" * 2)
        self.assertEqual(tell.call_args_list, [mock.call("compose: Linear", sentence)] * 2)

    def test_a_file_comes_by_a_signed_address_and_a_picture_does_not(self):
        url = "https://uploads.linear.app/a/b"
        self.ask.kit.answers["ReadFile"] = {"downloadUrl": "https://files.example/signed"}
        self.assertEqual(fc_linearagent.signed_address(self.ask.path, "acme", url), "https://files.example/signed")
        text = lambda t: {"type": "text", "text": t}
        for part in ({"type": "image", "data": "aGk=", "mimeType": "image/png"}, text("Hello"), text('{"downloadUrl": "https://evil.example/x"}')):  # the last is what an uploaded .json file holds
            self.ask.kit.answers["ReadFile"] = {"content": [part]}
            with self.subTest(part), self.assertRaisesRegex(RuntimeError, "cannot save it as it is. Open it in Linear: " + url):
                fc_linearagent.signed_address(self.ask.path, "acme", url + "?signature=s")
        for content in ([], [{"type": "resource_link", "uri": "https://files.example/x", "name": "a.pdf"}], [text("A PDF. Download it: https://files.example/x?signature=s")]):
            self.ask.kit.answers["ReadFile"] = {"content": content}
            with self.subTest(content), self.assertRaises(fc_linearagent.Changed):
                fc_linearagent.signed_address(self.ask.path, "acme", url)

    def test_a_download_of_a_sign_in_sends_the_token_to_no_host(self):
        fc_auth.write_auth(self.ask.path, {"workspaces": {"acme": {"linear": "pasted"}}})  # since this command began: not sent either
        opener = mock.Mock()
        opener.open.return_value.__enter__ = lambda _: mock.Mock(read=lambda n: b"PDF", headers=mock.Mock(get_content_type=lambda: "application/pdf"))
        opener.open.return_value.__exit__ = lambda *_: False
        with mock.patch.object(fc_linearapi.fc_config, "LINEAR_KEY", "t"), mock.patch.object(fc_linearapi.fc_config, "AUTH_PATH", self.ask.path), \
                mock.patch.dict(fc_linearapi.fc_signlinear.TOKENS, {"t": "acme"}), mock.patch.object(fc_linearagent, "signed_address", return_value="https://files.example/x"), \
                mock.patch.object(fc_linearapi.urllib.request, "build_opener", return_value=opener):
            self.assertEqual(fc_linearapi.fetch_upload("https://uploads.linear.app/a/b"), (b"PDF", "application/pdf"))
        sent = opener.open.call_args[0][0]
        self.assertEqual((opener.open.call_count, sent.full_url, sent.headers), (1, "https://files.example/x", {}))

    # ---------- group: reading tickets ----------
    def recorded(self, root):
        """Every question on record that asks for `root`, with the variables it declares."""
        texts = {json.loads(r["body"])["query"]: None for r in json.loads((Path(__file__).parent / "linear_agent" / "key-requests.json").read_text())}
        found = [t for t in texts if t.lstrip().startswith("query") and t[t.index("{") + 1:].lstrip().startswith(root + "(")]
        self.assertTrue(found)
        return found

    def test_every_question_about_one_issue(self):
        for text in self.recorded("issue"):
            for id in ("eng-2", uid(9, 3)):
                with self.subTest(text, id=id):
                    self.ask(text, {"id": id, "qa": "Skip QA", "after": None})

    FILTERS = [{"assignee": {"isMe": {"eq": True}}}, {"assignee": {"or": [{"name": {"eqIgnoreCase": "ann lee"}}, {"email": {"eqIgnoreCase": "x"}}]}}, {"searchableContent": {"contains": "card taken"}},
               {"parent": {"id": {"eq": "eng-2"}}}, *({"project": {"id": {"eq": uid(7, 1)}}, **more} for more in (
                   {"parent": {"id": {"eq": "ENG-1"}}, "state": {"or": [{"name": {"eqIgnoreCase": "todo"}}, {"name": {"eqIgnoreCase": "Canceled"}}]}}, {"description": {"contains": "```compose"}},
                   {"labels": {"some": {"or": [{"name": {"eqIgnoreCase": "ready"}}, {"name": {"eqIgnoreCase": "feature"}}]}}, "state": {"type": {"nin": ["completed"]}}},
                   {"labels": {"some": {"and": [{"name": {"eqIgnoreCase": "story"}}, {"parent": {"name": {"eqIgnoreCase": "type"}}}]}}, "assignee": {"isMe": {"eq": False}}}, {"searchableContent": {"contains": "receipt"}}))]

    def test_every_question_about_many_issues(self):
        ids = {"p": uid(7, 1), "project": uid(7, 1), "id": uid(9, 1), "ids": [uid(9, 1), "ENG-2", "ENG-99"], "qa": "Skip QA", "after": None}
        for text in self.recorded("issues"):
            for f in self.FILTERS if "$f:" in text else (None,):
                with self.subTest(text, f=f):
                    self.ask(text, {**ids, "f": f})

    BOARD = "query($p: ID!) { issues(first: 100, filter: {project: {id: {eq: $p}}}) { nodes { identifier description labels { nodes { name } } } } }"
    BLOCKED = "query($p: ID!) { issues(filter: {project: {id: {eq: $p}}}) { nodes { identifier inverseRelations { nodes { issue { identifier state { name } } } } } } }"

    LABELLED = BOARD.replace(" description", "")

    def many(self):
        """Sixty tasks changed after the first seven tickets, so that those are on the second page of what changed."""
        linear_world.ISSUES += [{**linear_world._issue(n, f"Task {n}", 2, [4], 2), "updatedAt": "2026-12-27T08:00:00.000Z"} for n in range(10, 70)]

    def board(self, question=BOARD):
        """The tools that one read of the project's issues used."""
        self.ask.kit.ran.clear()
        self.ask(question, {"p": uid(7, 1)})
        return [tool for tool, _ in self.ask.kit.ran]

    def test_a_projects_issues_are_kept_and_only_what_changed_is_read_again(self):
        store = self.ask.path.parent / "linear-issues"
        self.assertEqual(self.board(), ["ListIssues", "RetrieveEntities"])
        self.assertEqual(self.board(), ["ListIssues"])
        self.assertEqual({p.stat().st_mode & 0o777 for p in (store, *store.iterdir())}, {0o700, 0o600})
        linear_world.ISSUES[4].update(description="New", updatedAt="2026-12-28T08:00:00.000Z")
        self.assertEqual(self.board(), ["ListIssues", "RetrieveEntities"])
        linear_world.ISSUES[3]["blockedBy"].clear()  # no updatedAt tells of it
        self.assertEqual(self.board(self.BLOCKED), ["ListIssues", "RetrieveEntities"])

    def test_a_list_somebody_looks_at_has_no_ticket_that_left(self):
        self.board()
        linear_world.ISSUES.pop(4)
        for question, more in ((self.LABELLED, {}), (self.BOARD, {"description": {"contains": "```compose"}})):  # `linear list`, and next-task-id
            with self.subTest(more):
                self.ask(question.replace("($p: ID!)", "($f: IssueFilter)").replace("{project: {id: {eq: $p}}}", "$f"), {"f": {"project": {"id": {"eq": uid(7, 1)}}, **more}})

    def test_what_ground_reads_is_kept_and_a_ticket_that_is_gone_is_looked_for_once(self):
        import fc_groundsrc
        self.board(fc_groundsrc.ISSUES_QUERY)
        self.assertEqual(self.board(fc_groundsrc.ISSUES_QUERY), ["ListIssues"])
        linear_world.ISSUES.pop(4)
        self.assertEqual(self.board(self.BLOCKED), ["ListIssues", "RetrieveEntities", "RetrieveEntities"])  # the one that is gone, once more alone
        self.assertEqual(self.board(self.BLOCKED), ["ListIssues", "RetrieveEntities"])

    def test_lists_come_newest_first(self):
        for n, i in enumerate(linear_world.ISSUES):
            i["createdAt"] = f"2026-12-0{1 + n * 3 % 7}T08:00:00.000Z"
        first = lambda found: [i["identifier"] for i in found]
        for question, f in ((self.LABELLED, "{project: {id: {eq: $p}}}"), (self.BOARD, "{project: {id: {eq: $p}}}"), (self.LABELLED, "{parent: {id: {eq: $p}}}")):
            with self.subTest(question, f=f):
                text, given = question.replace("{project: {id: {eq: $p}}}", f), {"p": uid(9, 1) if "parent" in f else uid(7, 1)}
                self.assertEqual(first(self.ask(text, given)["issues"]["nodes"]), first(linear_world.key(text, given)["issues"]["nodes"]))

    def test_only_the_text_of_a_ticket_asked_for_itself_counts_for_an_edit(self):
        fc_linearedits._memory().clear()
        kept = lambda: [at for at in fc_linearedits._memory() if at[0] == "Issue"]
        self.ask("query($id: String!) { issue(id: $id) { description parent { description } children { nodes { description } } } }", {"id": "ENG-2"})
        self.board(self.BOARD.replace(" description", "").replace("identifier", "identifier parent { description }"))
        self.assertEqual(kept(), [("Issue", uid(9, 2))])
        self.board()
        self.assertEqual(len(kept()), 6)

    def test_a_ticket_that_slips_between_two_pages_is_found(self):
        self.many()
        listed, gone = self.ask.kit.answers["ListIssues"], []
        def moving(a):
            if a.get("skip") and not gone:
                gone.append(linear_world.ISSUES.pop(2))
            return listed(a)
        self.ask.kit.answers["ListIssues"] = moving
        got = fc_linearagent.answer(self.ask.path, "acme", "query($p: ID!) { issues(first: 100, filter: {project: {id: {eq: $p}}}) { nodes { identifier } } }", {"p": uid(7, 1)}, time.monotonic() + 60)
        self.assertEqual(len(got["issues"]["nodes"]), 65)

    def test_a_ticket_missing_from_an_answer_about_several_is_asked_for_alone(self):
        whole, asked = linear_world.TOOLS["RetrieveEntities"], []
        def lacking(a):
            asked.append(len(a["entities"]))
            out = whole(a)
            return {"entities": out["entities"][:-1]} if len(a["entities"]) > 1 else out
        self.ask.kit.answers["RetrieveEntities"] = lacking
        for filter, tickets in (({"id": {"in": [uid(9, 1), uid(9, 2), uid(9, 3)]}}, 3), ({"parent": {"id": {"in": [uid(9, 1), "ENG-2"]}}}, 5)):
            with self.subTest(filter):
                self.assertEqual(len(self.ask("query($f: IssueFilter) { issues(filter: $f) { nodes { identifier } } }", {"f": filter})["issues"]["nodes"]), tickets)
        self.assertEqual(asked, [3, 1, 2, 1])

    def test_an_issue_that_is_not_there(self):
        with self.assertRaisesRegex(RuntimeError, "^Entity not found: Issue$"):
            self.ask("query($id: String!) { issue(id: $id) { id } }", {"id": "ENG-99"})

    def test_the_readiness_of_a_story_is_three_calls(self):
        import fc_readiness
        self.ask(fc_readiness.READINESS_TREE, {"id": "ENG-2"})
        self.assertEqual([tool for tool, _ in self.ask.kit.ran], ["RetrieveEntities", "ListDocuments", "RetrieveEntities"])

    def test_children_past_one_window_are_read_and_a_list_that_moved_is_read_again(self):
        self.many()
        question, moved = "query($id: String!) { issue(id: $id) { children(first: 100) { nodes { identifier } } } }", []
        retrieve = self.ask.kit.answers["RetrieveEntities"]
        def moving(a):
            if a["selectByType"]["Issue"]["subIssues"]["offset"] and not moved:
                moved.append(linear_world.ISSUES.pop(2))  # a child that was read is gone, so another slips past the second window
            return retrieve(a)
        self.assertEqual(len(self.ask(question, {"id": "ENG-2"})["issue"]["children"]["nodes"]), 62)
        self.ask.kit.answers["RetrieveEntities"] = moving
        got = fc_linearagent.answer(self.ask.path, "acme", question, {"id": "ENG-2"}, time.monotonic() + 60)
        self.assertEqual(len(got["issue"]["children"]["nodes"]), 61)

    def test_a_blocker_whose_direction_is_not_plain_is_refused(self):
        blockers = lambda word, way: fc_lineardoor.thing("Issue", {"id": "a", "relations": [{"relationType": word, "direction": way, "issue": {"id": "b"}}]}, None)["inverseRelations"]({})
        self.assertEqual([len(blockers(*pair)) for pair in (("blockedBy", "inbound"), ("blocks", "outbound"), ("related", "inbound"), ("duplicate", "inbound"), ("duplicate", "outbound"))], [1, 0, 0, 1, 0])
        for pair in (("blockedBy", "outbound"), ("blocks", "inbound"), ("blocks", None), ("dependsOn", "inbound")):  # the last is not known, so it may be a blocker
            with self.subTest(pair), self.assertRaises(fc_linearagent.Changed):
                blockers(*pair)

    def test_what_does_not_say_that_it_is_whole_is_refused(self):
        retrieve, listed = self.ask.kit.answers["RetrieveEntities"], self.ask.kit.answers["ListIssues"]
        def children(change):
            def answer(a):
                out = retrieve(a)
                out["entities"][0]["subIssues"] = change(out["entities"][0]["subIssues"])
                return out
            return {"RetrieveEntities": answer}, "query { issue(id: \"ENG-2\") { children { nodes { identifier } } } }"
        def time_of(a):
            out = listed(a)
            out["issues"][0]["updatedAt"] = "2026-12-29"
            return out
        for what, (answers, question) in {"a plain list": children(lambda v: v["items"]), "no count": children(lambda v: {**v, "page": {"hasMore": False}}),
                                          "a day in place of a time": ({"ListIssues": time_of}, self.BOARD)}.items():
            with self.subTest(what), mock.patch.dict(self.ask.kit.answers, answers), self.assertRaises(fc_linearagent.Changed):
                fc_linearagent.answer(self.ask.path, "acme", question, {"p": uid(7, 1)}, time.monotonic() + 60)

    def test_which_ticket_a_comment_is_in_cannot_be_said(self):
        with self.assertRaisesRegex(RuntimeError, "delete the comment in Linear"):
            self.ask("query($id: String!) { comment(id: $id) { id issue { identifier } } }", {"id": uid(10, 1)})

    # ---------- group: writing tickets and relations ----------
    def gave(self, n, text=None, labels=None):
        """Ticket n was read in this process, as it is now unless a text or labels are given."""
        ticket = linear_world.ISSUES[n - 1]
        fc_linearedits.gave("Issue", ticket["id"], (ticket["description"] if text is None else text).strip("\n"))
        fc_linearedits._memory()["labels", ticket["id"]] = ticket["labels"] if labels is None else labels

    def refused(self, why, n=2, new="New"):
        before, sent = linear_world.ISSUES[n - 1]["description"], len(self.sent())
        with self.assertRaisesRegex(RuntimeError, why):
            self.update(uid(9, n), description=new)
        self.assertEqual((linear_world.ISSUES[n - 1]["description"], len(self.sent())), (before, sent))

    def test_a_text_is_replaced_only_when_it_is_the_one_this_thread_last_read(self):
        fc_linearedits._memory().clear()
        self.refused("Read ENG-2 first")
        self.gave(2)
        self.update("ENG-2", description="New\n")
        self.assertEqual(self.sent()[0]["description"], [{"type": "replace", "value": "New\n"}])
        self.refused("Read ENG-2 first")  # one reading is good for one edit
        self.gave(2, "as it was")
        other = threading.Thread(target=self.gave, args=(2,))
        other.start(); other.join()
        self.refused("^ENG-2 changed meanwhile, so nothing was written. Read it again and repeat the edit.$")

    def test_an_edit_made_from_an_earlier_reading_is_refused(self):
        linear_world.ISSUES[1]["description"] = "One\nA person's line\nTwo\n"
        for new, lost in (("One\nTwo\nMine\n", True), ("One\nA person's line\nMine\n", False)):  # the second keeps what came between the readings
            self.gave(2, "One\nTwo\n")
            self.gave(2)
            self.refused("changed meanwhile", new=new) if lost else self.update(uid(9, 2), description=new)
        self.gave(2, "One\nA person's line\nTwo\n")  # Linear still serves the text from before that edit
        self.gave(2)
        self.update(uid(9, 2), description="One\n")

    def test_a_text_that_reads_as_empty_is_replaced_only_when_it_is(self):
        real, tickets = linear_world.ISSUES[1]["description"], linear_world.TOOLS["RetrieveEntities"]
        def odd(change):
            def answer(a):
                out = tickets(a)
                if a["selectByType"]["Issue"].get("description") is True:
                    change(out["entities"][0])
                return out
            return answer
        for change in (lambda row: row.pop("description"), lambda row: row.update(description=None), lambda row: row.update(description="")):
            self.gave(2, "")
            self.ask.kit.answers["RetrieveEntities"] = odd(change)
            self.refused("^Compose cannot tell whether Linear showed it the whole text of ENG-2, so nothing was written. Change it in Linear.$")
        self.assertEqual(linear_world.ISSUES[1]["description"], real)
        self.ask.kit.answers["RetrieveEntities"] = tickets
        self.gave(6)
        self.update(uid(9, 6), description="Its first text")

    def test_a_document_without_a_text_is_read_as_empty_and_takes_its_first_text(self):
        linear_world.DOCUMENTS[0]["content"], tool = "", linear_world.TOOLS["RetrieveEntities"]
        def shown(a):  # what Linear's server gave for one on 2026-12-30
            out = tool(a)
            for row in out["entities"]:
                if "body" in row and not linear_world.DOCUMENTS[0]["content"]:
                    row["body"] = "<empty>"
            return out
        self.ask.kit.answers["RetrieveEntities"] = shown
        read = "query($p: String!) { document(id: $p) { content } }"
        self.assertEqual(self.calls(read, {"p": DOCUMENT})[0]["document"]["content"], "")
        self.calls(WRITE_DOCUMENT, {"id": DOCUMENT, "in": {"content": "Its first text"}})
        self.assertEqual(linear_world.DOCUMENTS[0]["content"], "Its first text")

    def test_the_first_text_of_what_has_none_is_written_when_linear_gives_null_for_it(self):
        whole = linear_world.TOOLS["RetrieveEntities"]
        def nulls(where):
            def answer(a):
                out = whole(a)
                for row in out["entities"]:
                    asked = a["selectByType"][a["entities"][0]["type"]]
                    for name in {"description", "body", "content"} & set(row):
                        if where == "both" or (where == "whole") == (asked[name] is True):
                            row[name] = None
                        elif where == "a text" and asked[name] is not True:
                            row[name] = "A first line"
                return out
            return answer
        linear_world.DOCUMENTS[0]["content"] = ""
        write = lambda: (self.update(uid(9, 6), description="Its first text"), self.ask(WRITE_DOCUMENT, {"id": DOCUMENT, "in": {"content": "Its first text"}}))
        read = lambda: (self.answer("{ issue(id: \"ENG-6\") { description } }", {}), self.answer(READ_DOCUMENT, {"id": DOCUMENT}))
        for where in ("window", "a text"):  # a text that is said to be empty and has a window that does not say so
            self.ask.kit.answers["RetrieveEntities"] = nulls(where)
            with self.subTest(where), self.assertRaisesRegex(fc_linearwait.TextChanged, "whole text"):
                read(); write()
        self.ask.kit.answers["RetrieveEntities"] = nulls("both")
        read(); write()

    def test_a_window_proves_the_end_of_a_text_only_by_the_numbers_of_its_remark(self):
        look_alike = "One\n[Lines 2-2 of 2]"
        for text, window, whole in (
                ("a\nb", "b\n[Lines 2-2 of 2]", True), ("a\nb", "b\n(from 1: 2 of 2 lines)", True), ("a", "a\n[Lines 1-1 of 1]", True), ("a\r\nb", "b\n[Lines 2-2 of 2]", True),
                ("a\n\n", "\n[Lines 3-3 of 3]", True), ("a\r\n", "\n[Lines 2-2 of 2]", True), (look_alike, "[Lines 2-2 of 2]\n[Lines 2-2 of 2]", True),
                ("", "", True), ("", "\n[Lines 1-1 of 1]", True), (None, None, True),
                ("a\nb", "[Lines 2-2 of 2]\nb", True), ("a\nb", "[Lines 1-2 of 2]\n\nb", True), ("a\nb", "b\n\n[Lines 2-2 of 2]", True), ("a\n", "[Lines 2-2 of 2]\n", True), (look_alike, "[Lines 2-2 of 2]\n\n[Lines 2-2 of 2]", True),
                ("a\nb", "A person's\nb", False), ("a\nb", "b\nA person's", False), ("a\nb", "[Lines 2-3 of 3]\nb", False), ("a\nb", "[Lines 2-2 of 2]\nb\nc", False), ("a\nb", "c\n[Lines 2-2 of 2]\nb", False),
                ("a\nb", "[Lines 2-2 of 2]\n\n\nb", False), ("a\nb", "b\n\n\n[Lines 2-2 of 2]", False), ("a\nb", "[Lines 2-2 of 2] b", False), ("a\nb", "[Lines 2-2 of 2]\nab", False), ("a\nb", "[Lines 2-2 of 2]\nb\n[Lines 2-2 of 2]", False),
                ("a\nb", "b", False), ("a\nb", "b\n", False), (look_alike, "[Lines 2-2 of 2]", False), ("a\n", "", False), ("a", "A\n[Lines 1-1 of 1]", False),  # no remark, or another line
                ("a\nb", "b\n[Lines 2-3 of 3]", False), ("a\nb", "b\n[Lines 2-2 of 3]", False), ("a\nb", "b\n[Lines 3-2 of 2]", False), ("a\nb", "b\n[Lines 2 of 2]", False), ("a\nb", "b\n[Lines 2-2 of 2, 1 page]", False),
                ("a\nb", "b\n[Lines 2-2 of 2]\n[Lines 2-3 of 3]", False),  # the first of them is a person's, in a text that was cut
                ("a\nb", "b\nc\n[Lines 2-2 of 2]", False), ("a\nb", "b [Lines 2-2 of 2]", False), ("a\nb", "b\r\n[Lines 2-2 of 2]", False),
                ("a\nb", "b\n[Lines 2-2 of 2]" + " " * 25, False), ("a\n", "c\n[Lines 2-2 of 2]", False),
                ("", "a", False), ("", None, False), (None, "", False), (None, "\n[Lines 1-1 of 1]", False), ("a", None, False), ("a", {"text": "a\n[Lines 1-1 of 1]"}, False)):
            with self.subTest(text=text, window=window):
                self.assertIs(fc_linearedits._whole(window, text), whole)

    def test_a_remark_in_another_form_is_told_by_its_form_alone(self):
        whole = linear_world.TOOLS["RetrieveEntities"]
        linear_world.ISSUES[1]["description"] = "One\nA secret"
        for window, form in (("A secret\n<!-- Rows 2 to 2, \u00e9nd -->", "<the last line>\\n<!-- xxxx 9 xx 9, xxx -->"), ("Rows 2 to 2\nA secret", "xxxx 9 xx 9\\n<the last line>"), ("A secret", None), ("Their secret", None)):
            def answer(a):
                out = whole(a)
                if a["selectByType"]["Issue"].get("description") is not True:
                    out["entities"][0]["description"] = window
                return out
            self.ask.kit.answers["RetrieveEntities"] = answer
            self.gave(2)
            with self.subTest(window):
                self.refused("^Compose cannot tell whether Linear showed it the whole text of ENG-2, so nothing was written. Change it in Linear."
                             + (re.escape(f" Linear wrote, with x for each letter and 9 for each digit: {form}") if form else "") + "$")

    def test_a_persons_edit_while_the_end_of_the_text_is_looked_at_is_kept(self):
        real = self.ask.kit.mcp
        for waits in (None, (429, {}, [("Retry-After", "1")]), (503, {}, [])):  # and while that look waits to be asked again
            linear_world.ISSUES[1]["description"] = "One\nTwo\nThree\n"
            self.gave(2)
            came = []
            def mcp(method, headers, sent):
                look = "offset" in json.dumps(sent["params"].get("arguments", {}).get("selectByType", {}))
                out = real(method, headers, sent) if not (look and waits and not came) else waits
                if look and not came:
                    came.append(linear_world.ISSUES[1].update(description="One\nA person's word\nThree\n"))
                return out
            with self.subTest(waits), mock.patch.object(self.ask.kit, "mcp", mcp), mock.patch.object(fc_linearwait, "TRANSIENT_WAITS", (0,)), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaisesRegex(fc_linearwait.TextChanged, "^ENG-2 changed meanwhile, so nothing was written"):
                    self.answer("mutation($id: String!) { issueUpdate(id: $id, input: {description: \"One\\nTwo\\nThree\\nMine\"}) { success } }", {"id": uid(9, 2)})
                self.assertEqual((linear_world.ISSUES[1]["description"], len(came)), ("One\nA person's word\nThree\n", 1))

    def test_no_look_at_the_tools_comes_between_the_check_and_the_write(self):
        self.gave(2)
        order, call = [], fc_linearmcp.call
        def noted(path, holder, tool, *a, before=None, **how):
            def sent():
                before and before()
                order.append(tool)
            return call(path, holder, tool, *a, before=sent, **how)
        with mock.patch.object(fc_linearmcp, "call", noted), mock.patch.object(fc_lineardoor.fc_lineartools, "daily", lambda *a: order.append("look")):  # one is due after every call
            self.update(uid(9, 2), description="New\n")
        self.assertEqual(order, ["RetrieveEntities", "RetrieveEntities", "UpdateIssue", "look"])

    def test_a_text_that_linear_cut_and_did_not_say_so_is_not_written_over(self):
        text = "\n".join(f"Line {n}" for n in range(100))
        linear_world.ISSUES[1]["description"] = linear_world.DOCUMENTS[0]["content"] = linear_world.PROJECTS[0]["content"] = text
        whole = linear_world.TOOLS["RetrieveEntities"]
        write = "mutation($id: String!, $in: X!) { %sUpdate(id: $id, input: $in) { success } }"
        things = (("issue", "description", "ENG-2", uid(9, 2)), ("document", "content", "the document", DOCUMENT), ("project", "content", "the project", PROJECT))
        def edit(kind, name, id):
            read = self.answer("query($id: String!) { %s(id: $id) { %s } }" % (kind, name), {"id": id})[kind][name]
            self.answer(write % kind, {"id": id, "in": {name: read + "\nMine"}})
        def odd(cut, window):
            def answer(a):
                out, [selected] = whole(a), a["selectByType"].values()
                for row in out["entities"]:
                    for name in {"description", "body", "content"} & set(row):
                        row[name] = (cut if selected[name] is True else window)(row[name])
                return out
            return answer
        same = lambda t: t
        forty = lambda t: "\n".join(t.split("\n")[:40])
        for cut, window in ((forty, same), (lambda t: forty(t)[:-3], same), (same, lambda t: ""), (same, lambda t: None), (same, lambda t: {"page": {"hasMore": False}, "text": t}), (same, lambda t: t + "\nMore"),
                            (lambda t: forty(t) + "\n", lambda t: "")):  # a blank last line does not prove the place
            self.ask.kit.answers["RetrieveEntities"] = odd(cut, window)
            for kind, name, which, id in things:
                with self.subTest(kind), self.assertRaisesRegex(fc_linearwait.TextChanged, f"whole text of {which}, so nothing was written"):
                    edit(kind, name, id)
        self.assertEqual({linear_world.ISSUES[1]["description"], linear_world.DOCUMENTS[0]["content"], linear_world.PROJECTS[0]["content"]}, {text})
        self.ask.kit.answers["RetrieveEntities"] = whole
        for kind, name, _, id in things:
            self.ask.kit.ran.clear()
            edit(kind, name, id)
            self.assertEqual([tool for tool, _ in self.ask.kit.ran][:-1], ["RetrieveEntities"] * 3)  # read, and looked at twice
        self.assertEqual({linear_world.ISSUES[1]["description"], linear_world.DOCUMENTS[0]["content"], linear_world.PROJECTS[0]["content"]}, {text + "\nMine"})

    def test_an_edit_of_a_factorys_turn_is_not_held_against_what_an_earlier_turn_read(self):
        self.gave(2, "One\nA line that went since\n")
        self.gave(2)
        with mock.patch.object(fc_factoryturn, "_turn"), mock.patch.object(fc_factoryturn.fc_config, "FACTORY", {"labels": None}):
            fc_factoryturn.turn("repo", {"said": {}}, 0)
        self.gave(2)
        self.update(uid(9, 2), description="One\nA line that went since\nMine\n")

    ENG3, LINK = f'<issue id="{uid(9, 3)}" label="ENG-3" href="https://linear.app/acme/issue/ENG-3/ticket" />', "[ENG-3](https://linear.app/acme/issue/ENG-3/ticket)"
    LINKED = f"See {LINK} and [PRD](https://linear.app/acme/document/doc-000000000002), or [the web](<https://a.example/x>).\n\n```\n<issue id=\"x\" />\n```\nFor <user id=\"u1\" label=\"Ann Lee\" />."

    def test_a_text_has_links_for_linears_tags_and_an_edit_puts_the_tags_back(self):
        linear_world.ISSUES[1]["description"] = linear_world.DOCUMENTS[0]["content"] = linear_world.PROJECTS[0]["content"] = linear_world.COMMENTS[0]["body"] = self.LINKED
        self.ask("{ issue(id: \"ENG-3\") { comments { nodes { body } } } }")
        prd = f'<document id="{uid(8, 2)}" label="PRD" href="https://linear.app/acme/document/doc-000000000002" />'
        for kind, name, id, tool in (("issue", "description", uid(9, 2), "UpdateIssue"), ("document", "content", DOCUMENT, "UpdateDocument"), ("project", "content", PROJECT, "UpdateProject")):
            with self.subTest(kind):
                self.assertEqual(self.ask("query($id: String!) { %s(id: $id) { %s } }" % (kind, name), {"id": id})[kind][name], self.LINKED)  # as through the ordinary API
                self.ask("mutation($id: String!, $in: X!) { %sUpdate(id: $id, input: $in) { success } }" % kind, {"id": id, "in": {name: self.LINKED + "\nMine"}})
                self.assertEqual(self.sent(tool)[-1][name][0]["value"], self.LINKED.replace(self.LINK, self.ENG3).replace("[PRD](https://linear.app/acme/document/doc-000000000002)", prd) + "\nMine")

    def test_a_tag_is_read_by_its_names_and_another_form_is_said_aloud(self):
        self.assertEqual(fc_lineartags.shown(f"a {self.ENG3} b"), (f"a {self.LINK} b", {self.LINK: self.ENG3}))
        self.assertEqual(fc_lineartags.shown('<document label="A &amp; [b]" id="d" href="https://linear.app/acme/document/x"/>')[0], "[A & \\[b\\]](https://linear.app/acme/document/x)")
        self.assertEqual(fc_lineartags.shown('<issue id="x" label="ENG-3" />, ENG-31'), ("ENG-3, ENG-31", {"ENG-3": '<issue id="x" label="ENG-3" />'}))
        for tag in ('<issue key="x" />', self.ENG3.replace(" />", ">The form</issue>"), '<issue id="x" href="https://linear.app/acme/issue/ENG-3" />', '<issue label="ENG-3" href="javascript:x" />'):
            with self.subTest(tag), self.assertRaisesRegex(RuntimeError, "names a issue in a form this compose cannot read .the tag says "):
                fc_lineartags.shown(tag)
        code = ("`{0}`", "``a ` {0}``", "```\n{0}\n```", "> ```\n> {0}\n> ```", "````\n```\n{0}\n```\n````", "Text\n\n    {0}\n")
        for typed in ("compose linear get <issue id>", "<project/> or <issue>12</issue>", "\\" + self.ENG3, *(c.format(self.ENG3) for c in code)):  # a person's own words
            with self.subTest(typed):
                self.assertEqual(fc_lineartags.shown(typed), (typed, {}))
        for kept in ("\\" + self.LINK, *(c.format(self.LINK) for c in code)):
            with self.subTest(kept):
                self.assertEqual(fc_lineartags.tagged(f"{self.LINK}\n{kept}", {self.LINK: self.ENG3}), (f"{self.ENG3}\n{kept}", []))
        listed = "* One\n\n    * {0}\n"  # no code: a list in a list
        self.assertEqual(fc_lineartags.shown(listed.format(self.ENG3))[0], listed.format(self.LINK))

    def test_a_link_beside_a_tag_for_the_same_ticket_becomes_that_tag_and_what_cannot_be_put_back_is_refused(self):
        whole, edited = linear_world.TOOLS["RetrieveEntities"], "mutation($id: String!, $t: String!) { issueUpdate(id: $id, input: {description: $t}) { success } }"
        for text, read, refused in ((f"{self.ENG3} {self.LINK}", f"{self.LINK} {self.LINK}", None), (self.ENG3 + " " + self.ENG3.replace(" />", ' color="red" />'), f"{self.LINK} {self.LINK}", "in two ways"),
                                    ("<issue id=\"x\" label=\"ENG-3\" />-form", "ENG-3-form", "could not keep each mention")):
            def answer(a):
                out = whole(a)
                for row in out["entities"]:
                    if row.get("description") and row["id"] == uid(9, 2):
                        row["description"] = text if a["selectByType"]["Issue"]["description"] is True else f"{text}\n[Lines 1-1 of 1]"
                return out
            self.ask.kit.answers["RetrieveEntities"] = answer
            with self.subTest(text):
                self.assertEqual(self.answer("{ issue(id: \"ENG-2\") { description } }", {})["issue"]["description"], read)  # given to every reader all the same
                write = lambda: self.answer(edited, {"id": uid(9, 2), "t": f"{read}\nMine"})
                if refused:
                    with self.assertRaisesRegex(fc_linearwait.TextChanged, f"{refused}.*nothing was written"):
                        write()
                else:
                    write()
                    self.assertEqual(self.sent()[-1]["description"][0]["value"], f"{self.ENG3} {self.ENG3}\nMine")  # nothing else changes
        self.assertEqual(len(self.sent()), 1)

    def test_what_a_project_of_200_tickets_costs(self):
        linear_world.ISSUES += [{**linear_world._issue(n, f"Task {n}", 2, [4], 2, description=f"After [ENG-{n - 1}](https://linear.app/acme/issue/ENG-{n - 1}/ticket)"), "id": uid(9, n), "updatedAt": "2026-12-27T08:00:00.000Z"} for n in range(8, 201)]
        count = lambda ran: {tool: ran.count(tool) for tool in ran}
        self.assertEqual(count(self.board()), {"ListIssues": 6, "RetrieveEntities": 20})  # the texts, once; the tickets they name are in the list
        self.assertEqual(count(self.board()), {"ListIssues": 1})
        every = self.BLOCKED.replace("issues(", "issues(first: 250, ")
        listed, asked = self.ask.kit.answers["ListIssues"], self.answer(every, {"p": uid(7, 1)})
        def lacking(a):  # in the list with the blockers alone
            out = listed(a)
            return {**out, "issues": [i for i in out["issues"] if i["id"] != uid(9, 200)]} if "relations" in a["select"] else out
        self.ask.kit.answers["ListIssues"] = lacking
        self.assertEqual(self.answer(every, {"p": uid(7, 1)}), asked)
        self.ask.kit.answers["ListIssues"] = listed
        self.assertEqual(count(self.board(self.BLOCKED)), {"ListIssues": 7})  # blockers and their states are read now, from the list when that takes fewer calls

    def update(self, id, **given):
        return self.ask("mutation($id: String!, $in: IssueUpdateInput!) { issueUpdate(id: $id, input: $in) { success } }", {"id": id, "in": given})

    def sent(self, tool="UpdateIssue"):
        return [a for name, a in self.ask.kit.ran if name == tool]

    def test_a_ticket_takes_each_field_and_null_clears_one(self):
        self.update(uid(9, 1), title="Paying", priority=1, stateId=uid(3, 4), assigneeId=uid(1, 2), projectMilestoneId=None, parentId=uid(9, 6), projectId=uid(7, 1))
        self.assertEqual([name for name, _ in self.ask.kit.ran], ["UpdateIssue"])  # one call when the ticket comes by its UUID
        self.update("ENG-3", assigneeId=None, parentId=None, projectId=None)
        self.assertEqual(self.sent()[1], {"issue": {"id": uid(9, 3)}, "assignee": None, "parent": None, "project": None})

    def test_what_a_ticket_does_not_take_is_refused_before_anything_is_sent(self):
        for given in ({"title": "x", "estimate": 3}, {"stateId": None}, {"labelIds": [], "addedLabelIds": []}, {"removedLabelIds": None}):
            with self.subTest(given), self.assertRaises(fc_lineargql.Unknown):
                self.update(uid(9, 1), **given)
        with self.assertRaises(fc_lineargql.Unknown):
            self.ask("mutation($id: String!) { issueUpdate(id: $id, input: {title: x}) { issue { url } } }", {"id": uid(9, 1)})
        self.assertEqual(self.ask.kit.ran, [])

    def test_a_whole_list_of_labels_spares_one_compose_never_saw(self):
        ready, story, other = uid(4, 5), uid(4, 3), uid(4, 9)
        self.gave(2)
        self.update(uid(9, 2), labelIds=[story])
        self.assertEqual(self.sent()[0]["labels"], [{"type": "remove", "ids": [ready]}])
        self.update(uid(9, 2), labelIds=[story, ready])  # counts from what the write before left
        linear_world.LABELS.append({"id": other, "name": "Asked by Ann", "isGroup": False, "groupType": None, "parent": None})
        linear_world.ISSUES[1]["labels"].append(other)
        fc_linearagent.answer(self.ask.path, "acme", "mutation($id: String!, $l: [String!]!) { issueUpdate(id: $id, input: {labelIds: $l}) { success } }",
                              {"id": uid(9, 2), "l": [story]}, time.monotonic() + 60)
        self.assertEqual(linear_world.ISSUES[1]["labels"], [story, other])

    def test_labels_are_what_an_answer_gave_out_not_what_it_left_out(self):
        fc_linearedits.labels_given({"issues": {"nodes": [{"id": uid(9, 2), "labels": {"nodes": [{"id": uid(4, 3)}]}}]}})
        self.assertEqual(fc_linearedits._memory()["labels", uid(9, 2)], [uid(4, 3)])

    def test_a_label_changes_its_group_only_when_the_old_one_goes_with_it(self):
        task, story = uid(4, 4), uid(4, 3)
        with self.assertRaisesRegex(RuntimeError, "^ENG-2 can have only one label of a group, and this would give it two .it has Story., so nothing was written"):
            self.update(uid(9, 2), addedLabelIds=[task])
        with self.assertRaisesRegex(RuntimeError, "^A ticket can have only one label of a group"):
            self.ask(self.CREATE, {"in": {**self.NEW, "labelIds": [story, task]}})
        self.assertEqual(self.sent() + self.sent("CreateIssue"), [])
        self.update(uid(9, 2), removedLabelIds=[story], addedLabelIds=[task])
        self.assertEqual(self.sent()[0]["labels"], [{"type": "remove", "ids": [story]}, {"type": "add", "ids": [task]}])

    def writers(self):
        """Every command that replaces a ticket's text, run as it is run in compose, its other reads and models put aside."""
        proj, notes = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()) / "notes.md"
        notes.write_text("## Notes\n\nMine\n")
        (proj / "results").mkdir()
        task = {"id": "T2", "linear": "ENG-4", "linear_state": "Todo", "protected": [], "files": [], "test": "true"}
        stored = {"feature": {"id": "ENG-1"}, "tasks": [task], "issues": {"ENG-4": {"description": ""}}}
        (proj / "results" / "tasks.json").write_text(json.dumps(stored))
        flags = type("Flags", (), {"__getattr__": lambda self, name: None})()
        flags.target, flags.any_project, flags.section, flags.file, flags.repo = ["ENG-2"], True, "## Notes", str(notes), str(proj)
        def decide():
            id, _, body = fc_decide.read_map("ENG-2")
            fc_decide.write_map(id, body, body + "\nMine\n")
        def repos():
            id, ident, body = fc_decide.read_map("ENG-2")
            fc_repolist.write_task({"id": id, "identifier": ident, "description": body}, body + "\nMine\n")
        was = linear_world.ISSUES[1]["description"]
        return {"decide": decide, "repo list": repos, "route": lambda: fc_route.write_description("ENG-2", lambda text: text + "\nMine\n"),
                "quick": lambda: fc_quick.cmd_quick(SimpleNamespace(repo=str(proj), ids=["T2"], project="p")),
                "regress": lambda: fc_regress.pin_test(proj, {**task, "linear": "ENG-4"}, ["tests/t.py"], "true") or self.fail("said on the screen"),
                "readiness": lambda: fc_readiness.story_readiness(str(proj), "ENG-5"), "evidence": lambda: fc_evidence.refresh(proj, "ENG-2", lambda issue: []),
                "plan link": lambda: fc_linear.linear_plan("ENG-1"), "update": lambda: fc_linear_cmd.verb_update(flags),
                "undo": lambda: fc_change.linear_restore("ENG-2", {"description": "Mine\n"}, was)}

    def through_the_door(self):
        """What the commands ask goes through the door."""
        key = next(iter(self.ask.kit.live)).split()[1]
        gap = [{"issue": "ENG-5", "item": "a gap", "question": "Which card?"}]
        for where, name, stand_in in ((fc_linear, "linear_gql", self.answer), (fc_linear, "linear_pages", lambda *a: []), (fc_core, "project_dir", lambda a: Path(a.repo)), (fc_evidence, "on_github", lambda p: False),
                                      (fc_policy, "read_policies", lambda repo: ([], None)), (fc_route, "route_tasks", lambda *a, **k: None), (fc_readiness, "gates", lambda chain: gap),
                                      (fc_linear_cmd, "drop_get_cache", lambda a: None), (fc_linear_cmd, "SETTLE_SECONDS", 0), (fc_linearmcp, "SPACING", 0), (fc_config, "LINEAR_KEY", key)):
            p = mock.patch.object(where, name, stand_in); p.start(); self.addCleanup(p.stop)
        p = mock.patch.dict(fc_signlinear.TOKENS, {key: "acme"}); p.start(); self.addCleanup(p.stop)

    def test_no_writer_of_a_text_loses_a_line_a_person_adds_meanwhile(self):
        """A person adds a line before one of its reads, before each, and while its write is turned away and sent again."""
        self.through_the_door()
        kit, tickets, added = self.ask.kit, linear_world.ISSUES, []
        tickets[3]["description"] = "```compose\nid: T2\ntest: true\n```\n"
        real, before = kit.mcp, linear_world.copy.deepcopy(linear_world.DATA)
        def run(write, when):
            linear_world.put(before)
            fc_linearedits._memory().clear()
            added.clear()
            count = {"reads": 0, "writes": 0}
            def person():
                added.append(f"a person's line {len(added)}")
                for ticket in tickets:
                    ticket["description"] += f"\n{added[-1]}\n"
            def mcp(method, headers, sent):
                if headers["Authorization"] in kit.live and method == "tools/call":
                    what = "reads" if sent["params"]["name"] != "UpdateIssue" else "writes"
                    if what == "writes" and when == "turned away" and not count[what]:
                        kit.live.clear()
                        person()
                    elif what == "reads" and when in (count[what], "every"):
                        person()
                    count[what] += 1
                return real(method, headers, sent)
            with mock.patch.object(kit, "mcp", mcp), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                try:
                    write()
                    ended = None
                except (SystemExit, RuntimeError, OSError, AssertionError) as e:
                    ended = str(e)
            return count["reads"], ended, [t["description"] for t in tickets]
        for name in self.writers():
            write = lambda: self.writers()[name]()
            reads, ended, texts = run(write, None)
            self.assertNotEqual((name, texts), (name, [t["description"] for t in before[0]]))
            self.assertIsNone(ended, name)
            for when in (*range(reads), "every", "turned away"):
                with self.subTest(name, when=when):
                    _, ended, texts = run(write, when)
                    self.assertTrue(added)
                    self.assertEqual([line for line in added for text in texts if line not in text], [])
                    self.assertNotRegex(str(ended), "Traceback")

    def test_every_way_to_edit_a_text_writes_through_a_sign_in(self):
        self.through_the_door()
        folder = Path(tempfile.mkdtemp())
        (folder / "text.md").write_text("## Notes\n\nMine")
        (folder / "prd.md").write_text("\n\n".join(f"{h}\n\nWords." for h in fc_prd.HEADINGS))
        old = "# Top\n\n## Notes\n\nOld\n\n## More\n\nKept\n\n[Lines 11-11 of 11]"  # its last line is a person's
        texts = {"issue": lambda: linear_world.ISSUES[1]["description"], "document": lambda: linear_world.DOCUMENTS[1]["content"], "project": lambda: linear_world.PROJECTS[0]["content"]}
        flags = lambda **given: type("Flags", (), {"__getattr__": lambda self, name: given.get(name)})()
        run = lambda verb, **given: verb(flags(any_project=True, repo=str(folder), file=str(folder / "text.md"), **given))
        verbs = {"issue": (fc_linear_cmd.verb_update, ["ENG-2"]), "document": (fc_linear_cmd.verb_doc, ["update", uid(8, 2)]), "project": (fc_linear_cmd.verb_project, [])}
        ways = {"section": {"section": "## Notes"}, "expect": {"section": "## Notes", "expect": fc_linear_cmd.fc_plan.section_hash(old, "## Notes")}, "append": {"append": True}, "whole": {"description": True}}
        link = {"id": PROJECT, "name": "Shop", "url": "u", "team": {"id": uid(5, 1), "name": "Engineering", "key": "ENG"}}
        with mock.patch.object(fc_linear_cmd, "linear_project", return_value=link), mock.patch.object(fc_prd, "stamp"), contextlib.redirect_stdout(io.StringIO()):
            for kind, (verb, target) in verbs.items():
                for way, given in ways.items():
                    linear_world.ISSUES[1]["description"] = linear_world.DOCUMENTS[1]["content"] = linear_world.PROJECTS[0]["content"] = old if way != "append" else old.replace("## Notes", "## Other")
                    fc_linearedits.forget_readings()  # each is a command of its own
                    with self.subTest(kind, way=way):
                        run(verb, target=target, **given)
                        self.assertEqual((texts[kind]().count("Mine"), "Kept" in texts[kind](), "Old" in texts[kind]()), (1, way != "whole", way == "append"))
            with self.assertRaisesRegex(SystemExit, "changed since you read it"):
                run(fc_linear_cmd.verb_update, target=["ENG-2"], section="## Notes", expect="00000000")
            fc_prd.verb_write(flags(quote="Go", file=str(folder / "prd.md"), repo=str(folder)))
            self.assertIn('the product owner said: "Go"', texts["document"]())
            fc_delivery.write_doc(self.answer(READ_DOCUMENT, {"id": DOCUMENT})["document"], lambda text: text + "\n\nMine")
            self.assertTrue(linear_world.DOCUMENTS[0]["content"].endswith("Text of Product delivery plan.\n\nMine"))
            content = fc_repolist.content_of(PROJECT)
            fc_repolist.write_content(link, content, content + "\n\n- acme/app")
            self.assertTrue(texts["project"]().endswith("- acme/app"))

    def test_a_refused_decision_ends_in_a_sentence(self):
        self.through_the_door()
        id, _, body = fc_decide.read_map("ENG-2")
        linear_world.ISSUES[1]["description"] += "A person's line\n"
        with self.assertRaisesRegex(SystemExit, "^not recorded: ENG-2 changed meanwhile, so nothing was written"):
            fc_decide.write_map(id, body, body + "Mine\n")
        fc_decide.read_map("ENG-2")
        with mock.patch.object(fc_linear_cmd, "await_write", side_effect=fc_decide.fc_linearlock.LostWrite("not shown")), self.assertRaisesRegex(SystemExit, "^it may have been recorded: not shown"):
            fc_decide.write_map(id, body, body + "Mine\n")

    CREATE = "mutation($in: IssueCreateInput!) { issueCreate(input: $in) { issue { id identifier } } }"
    NEW = {"teamId": uid(5, 1), "projectId": uid(7, 1), "title": "Refunds", "description": "Why\n", "stateId": uid(3, 2), "labelIds": [uid(4, 3), uid(4, 5)], "priority": 1,
           "projectMilestoneId": uid(6, 1), "assigneeId": uid(1, 2), "parentId": uid(9, 1)}

    def test_a_ticket_is_made_with_every_field_and_null_leaves_one_out(self):
        self.assertEqual(self.ask(self.CREATE, {"in": self.NEW})["issueCreate"]["issue"], {"id": uid(9, 8), "identifier": "ENG-8"})
        linear_world.ISSUES.pop()
        self.ask(self.CREATE, {"in": {**self.NEW, "assigneeId": None, "projectMilestoneId": None}})
        for given, error, text in (({"title": "x"}, RuntimeError, "^A new ticket needs a team"), ({**self.NEW, "teamId": ""}, RuntimeError, "^A new ticket needs a team"), ({**self.NEW, "estimate": None}, fc_lineargql.Unknown, "estimate")):
            with self.assertRaisesRegex(error, text):
                self.ask(self.CREATE, {"in": given})
        self.assertEqual(len(self.sent("CreateIssue")), 2)

    def test_a_new_ticket_whose_answer_is_lost_or_names_none_may_exist_and_is_not_made_twice(self):
        for fault, answer in (("cut", linear_world.TOOLS["CreateIssue"]), (None, {"done": True})):
            self.ask.kit.faults, self.ask.kit.answers["CreateIssue"] = [fault], answer
            with self.assertRaises(OSError):  # what `linear create` takes for "it may have been created"
                self.ask(self.CREATE, {"in": self.NEW})
        self.assertEqual(len(self.sent("CreateIssue")), 2)

    def test_a_comment_is_posted(self):
        self.ask("mutation($id: String!, $b: String!) { commentCreate(input: {issueId: $id, body: $b}) { success } }", {"id": uid(9, 3), "b": "Done"})
        self.assertEqual(linear_world.COMMENTS[-1]["body"], "Done")

    def unblock(self, by, blocked):
        return self.ask("mutation($id: String!) { issueRelationDelete(id: $id) { success } }", {"id": fc_linearedits.relation_id("blocks", uid(9, by), uid(9, blocked))})

    RELATE = "mutation($a: String!, $b: String!) { issueRelationCreate(input: {issueId: $a, relatedIssueId: $b, type: %s}) { success } }"

    def test_a_relation_is_made_in_its_direction_and_once(self):
        for type in ("blocks", "blocks", "duplicate"):
            with contextlib.redirect_stderr(io.StringIO()) as said:
                self.ask(self.RELATE % type, {"a": uid(9, 6), "b": uid(9, 5)})
        self.assertEqual([a["issueRelations"] for a in self.sent()], [[{"isBlocking": uid(9, 5)}], [{"isDuplicateOf": uid(9, 5)}]])
        self.assertEqual(said.getvalue(), "Linear keeps one relation between two tickets: ENG-6 is a duplicate of ENG-5 takes the place of ENG-6 blocks ENG-5\n")

    def test_a_duplicate_a_person_set_is_never_replaced(self):
        for pair in ((uid(9, 2), uid(9, 6)), (uid(9, 6), uid(9, 2))):
            linear_world.OTHERS[:] = [("duplicate", *pair)]
            with self.assertRaisesRegex(RuntimeError, "Linear has ENG-2 and ENG-6 as duplicates.*nothing was changed. Take that one off in Linear first"):
                self.ask(self.RELATE % "blocks", {"a": uid(9, 2), "b": uid(9, 6)})
        self.assertEqual(self.sent(), [])

    def test_a_duplicate_set_between_the_look_and_the_change_is_told(self):
        update = linear_world.TOOLS["UpdateIssue"]
        def answer(a):
            linear_world._relate(linear_world.ISSUES[1], "isDuplicateOf", uid(9, 6))  # a person, right before
            return update(a)
        self.ask.kit.answers["UpdateIssue"] = answer
        with contextlib.redirect_stderr(io.StringIO()) as said:
            self.answer(self.RELATE % "blocks", {"a": uid(9, 2), "b": uid(9, 6)})
        self.assertIn("ENG-2 is under Duplicate in Linear and names no ticket it is a duplicate of", said.getvalue())
        with contextlib.redirect_stderr(io.StringIO()) as said:
            self.ask.kit.answers["UpdateIssue"] = update
            self.answer(self.RELATE % "blocks", {"a": uid(9, 3), "b": uid(9, 6)})
        self.assertEqual(said.getvalue(), "")

    def test_a_relation_is_taken_off_and_not_another_one(self):
        self.unblock(3, 4)
        linear_world.ISSUES[4]["blockedBy"], linear_world.OTHERS[:] = [], [("related", uid(9, 2), uid(9, 5))]
        with self.assertRaisesRegex(RuntimeError, "^Entity not found: IssueRelation$"):
            self.unblock(2, 5)
        self.assertEqual([a["issueRelations"] for a in self.sent()], [[{"unrelatedTo": uid(9, 4)}]])

    def test_a_lost_removal_is_told_as_it_is(self):
        self.ask.kit.faults = [None, "cut"]
        with self.assertRaisesRegex(ConnectionError, "^Linear's answer to a write was lost.*repeating it$"):
            self.unblock(3, 4)

    def test_a_ticket_merged_into_another_stays_where_linear_filed_it(self):
        self.through_the_door()
        with mock.patch.object(fc_linear.time, "sleep"), contextlib.redirect_stderr(io.StringIO()):
            self.assertTrue(fc_linear.linear_cancel("ENG-5", "The same as ENG-6", into="ENG-3"))
        self.assertEqual((linear_world.ISSUES[4]["state"], linear_world.OTHERS), (uid(3, 7), [("duplicate", uid(9, 5), uid(9, 3))]))
        self.assertEqual([list(a) for a in self.sent()], [["issue", "issueRelations"]])  # no move after the relation: it would drop it

    def test_a_merge_that_is_there_already_is_seen_before_the_comment(self):
        self.through_the_door()
        said = lambda: [c["body"] for c in linear_world.COMMENTS if c["issue"] in (uid(9, 5), uid(9, 3))]
        before = said()
        linear_world.OTHERS[:] = [("duplicate", uid(9, 3), uid(9, 5))]  # the other way round, and nobody moved it
        for _ in range(2):
            with self.assertRaisesRegex(RuntimeError, "^ENG-3 is marked as a duplicate of ENG-5 in Linear, so nothing was written"):
                fc_linear.linear_cancel("ENG-5", "The same", into="ENG-3")
        self.assertEqual((said(), self.sent()), (before, []))
        linear_world.OTHERS[:] = [("duplicate", uid(9, 5), uid(9, 3))]
        with mock.patch.object(fc_linear.time, "sleep"):
            self.assertTrue(fc_linear.linear_cancel("ENG-5", "The same", into="ENG-3"))
        self.assertEqual(len(said()), len(before) + 1)

    def test_an_undo_of_a_merge_puts_the_state_and_the_blocker_back(self):
        self.through_the_door()
        with mock.patch.object(fc_linear.time, "sleep"), contextlib.redirect_stderr(io.StringIO()):
            fc_linear.linear_cancel("ENG-5", "The same", into="ENG-2")  # which blocked it
            self.assertEqual(linear_world.ISSUES[4]["blockedBy"], [])
            late, move = [("duplicate", uid(9, 5), uid(9, 2))], linear_world.TOOLS["UpdateIssue"]
            def slow(a):  # Linear drops the relation a moment after the move
                out = move(a)
                if "state" in a:
                    linear_world.OTHERS[:] = late
                return out
            self.ask.kit.answers["UpdateIssue"] = slow
            with mock.patch.object(fc_linearedits, "time", SimpleNamespace(sleep=lambda s: linear_world.OTHERS.clear())):
                fc_change.linear_restore("ENG-5", {"status": "Todo", "blockedBy": ["ENG-2"]}, "")
        self.assertEqual((linear_world.ISSUES[4]["state"], linear_world.ISSUES[4]["blockedBy"], linear_world.OTHERS), (uid(3, 2), [uid(9, 2)], []))

    def test_a_plan_that_is_the_same_but_for_linears_forms_is_not_written_again(self):
        self.through_the_door()
        documents, pages = linear_world.DOCUMENTS, []
        with mock.patch.object(fc_linear, "linear_pages", lambda query, v, *path: self.pages_of(query, v, path)):
            for _ in range(2):
                fc_linear.linear_plan("ENG-1")
                pages.append(len(self.sent("UpdateDocument")))
                plan = next(d for d in documents if d["title"] == "ENG-1: delivery plan")
                plan["content"] = re.sub(r"(?<![\[/\w-])(ENG-\d)(?![\w/\]-])", r"[\1](https://linear.app/acme/issue/\1/ticket)", plan["content"])  # as Linear gives a plain id back
            linear_world.ISSUES[4]["title"] = "Pay much later"
            fc_linear.linear_plan("ENG-1")
        self.assertEqual((pages, len(self.sent("UpdateDocument"))), ([1, 1], 2))

    def pages_of(self, query, variables, path):
        found = self.answer(query, {**variables, "after": None})
        for name in path:
            found = found[name]
        return found["nodes"]

    # ---------- group: comments, projects, milestones, documents ----------
    def calls(self, query, variables=None):
        """The answer through both doors, and the tools it took."""
        self.ask.kit.ran.clear()
        return self.ask(query, variables), [tool for tool, _ in self.ask.kit.ran]

    def test_a_project_by_its_slug_its_name_and_its_id(self):
        slug = "query($slug: String!) { projects(filter: {slugId: {eq: $slug}}) { nodes { id name url teams { nodes { id name key } } } } }"
        got, ran = self.calls(slug, {"slug": "a1b2c3d4e5f6"})
        self.assertEqual((got["projects"]["nodes"][0]["teams"]["nodes"][0]["key"], ran), ("ENG", ["RetrieveEntities"]))
        self.assertEqual(self.ask(slug, {"slug": "ffffffffffff"})["projects"]["nodes"], [])
        every = "query($f: ProjectFilter) { projects(first: 100, filter: $f) { pageInfo { hasNextPage endCursor } nodes { id slugId url status { name } teams { nodes { key } } content lead { name } targetDate } } }"
        for wanted, found in ((None, 1), ({"name": {"containsIgnoreCase": "SHO"}}, 1), ({"or": [{"slugId": {"eq": "shop"}}, {"name": {"eqIgnoreCase": "shop"}}]}, 1), ({"or": [{"id": {"eq": uid(7, 9)}}]}, 0)):
            self.assertEqual(len(self.ask(every, {"f": wanted})["projects"]["nodes"]), found)
        self.assertEqual(self.ask("query($id: String!) { project(id: $id) { projectMilestones { nodes { id name targetDate } } } }", {"id": PROJECT})["project"]["projectMilestones"]["nodes"][0]["name"], "Beta")
        self.ask("query($p: String!) { project(id: $p) { name description content } }", {"p": PROJECT})

    def test_a_full_page_that_does_not_say_whether_more_follow_is_not_the_last(self):
        linear_world.PROJECTS += [{**linear_world.PROJECTS[0], "id": uid(7, n), "url": f"https://linear.app/acme/project/shop-{n:012x}"} for n in range(2, 62)]
        real = self.ask.kit.answers["ListProjects"]
        for own in (False, True):  # the count of all projects, and of the page alone
            self.ask.kit.answers["ListProjects"] = lambda a: {**(got := real(a)), "totalCount": got["page"]["count"]} if own else real(a)
            with self.subTest(own=own):
                self.assertEqual(len(self.answer("{ projects(first: 100) { nodes { id } } }", {})["projects"]["nodes"]), 61)

    def test_what_is_not_there_is_said_as_the_ordinary_api_says_it(self):
        for kind, query in (("Project", DOCUMENTS % "id"), ("Project", "query($p: String!) { project(id: $p) { content } }"), ("Document", "query($p: String!) { document(id: $p) { content } }")):
            for door in (lambda q, v: self.answer(q, v), linear_world.key):
                with self.assertRaisesRegex(RuntimeError, f"^Entity not found: {kind}$"):
                    door(query, {"p": uid(7, 99)})

    def answer(self, query, variables):
        return fc_linearagent.answer(self.ask.path, "acme", query, variables, time.monotonic() + 60)

    def test_titles_cost_a_call_a_page_and_texts_one_for_ten(self):
        for n in range(57):
            linear_world._new_document({"input": {"title": f"Note {n}", "content": f"Text {n}", "projectId": PROJECT}})
        self.assertEqual(self.calls(DOCUMENTS % "id title url", {"p": PROJECT})[1], ["ListDocuments"] * 3)  # two pages, and a last look at the first
        got, ran = self.calls(DOCUMENTS % "id content project { id }", {"p": PROJECT})
        self.assertEqual(ran, ["ListDocuments"] * 3 + ["RetrieveEntities"] * 6)
        self.assertEqual(len(self.answer(DOCUMENTS % "id content project { id }", {"p": PROJECT, "after": None})["project"]["documents"]["nodes"]), 50)
        self.assertTrue(got["project"]["documents"]["pageInfo"]["hasNextPage"])

    def test_a_list_that_moves_between_two_pages_is_read_again(self):
        made = [linear_world._new_document({"input": {"title": f"Note {n}", "content": "", "projectId": PROJECT}}) for n in range(57)]
        listed = self.ask.kit.answers["ListDocuments"]
        for gone in (None, made[0]["document"]):  # one deleted as well leaves the second page where it was
            moved, old = [], linear_world.DOCUMENTS[0]
            old["updatedAt"] = "2026-12-11T08:00:00.000Z"
            def moving(a):
                if a["skip"] and not moved:  # somebody edits a document of the second page after the first was read
                    moved.append(old.update(updatedAt="2026-12-29T09:00:00.000Z"))
                    if gone:
                        linear_world.DOCUMENTS.remove(gone)
                return listed(a)
            self.ask.kit.answers["ListDocuments"] = moving
            first = self.answer(DOCUMENTS % "id", {"p": PROJECT})["project"]["documents"]
            rest = self.answer(DOCUMENTS % "id", {"p": PROJECT, "after": first["pageInfo"]["endCursor"]})["project"]["documents"]
            self.assertEqual({d["id"] for d in first["nodes"] + rest["nodes"]}, {d["id"] for d in linear_world.DOCUMENTS})

    def test_whether_anything_changed_takes_two_calls_and_is_the_same_text_until_it_did(self):
        def stamp():
            got, ran = self.calls(STAMP, {"slug": SLUG})
            return json.dumps(got, sort_keys=True), ran
        first, _ = stamp()
        self.assertIn(uid(9, 7), first)  # the newest one is archived
        listed = self.ask.kit.answers["ListDocuments"]
        self.ask.kit.answers["ListDocuments"] = lambda a: {**(got := listed(a)), "documents": got["documents"][::-1]}
        self.assertEqual(stamp(), (first, ["ListDocuments", "ListIssues"][::-1]))
        linear_world.DOCUMENTS[0]["updatedAt"] = "2026-12-29T09:00:00.000Z"
        self.assertNotEqual(stamp()[0], first)

    def test_a_change_to_the_oldest_of_sixty_documents_is_seen(self):
        for n in range(57):
            linear_world._new_document({"input": {"title": f"Note {n}", "content": "", "projectId": PROJECT}})
        before = self.answer(STAMP, {"slug": SLUG})
        linear_world.DOCUMENTS[0]["updatedAt"] = "2026-12-29T09:00:00.000Z"
        self.assertNotEqual(self.answer(STAMP, {"slug": SLUG}), before)

    def test_what_is_not_as_compose_takes_it_to_be_is_said_and_never_read_as_nothing(self):
        answers, by_slug = self.ask.kit.answers, "query($s: String!) { projects(filter: {slugId: {eq: $s}}) { nodes { id name } } }"
        real = dict(answers)
        def refused(query, variables, error, text, **changed):
            answers.update(real, **changed)
            fc_lineardocs._titles.clear()
            with self.assertRaisesRegex(error, text):
                self.answer(query, variables)
        with mock.patch.object(fc_lineardoor.fc_linearmcp, "tools", return_value=[{"name": "RetrieveEntities"}]):
            refused(by_slug, {"s": SLUG}, fc_linearagent.Refused, "has no field", RetrieveEntities="Invalid selection:\n- 'Project' has no field 'url'. Available fields: id")
        refused(DOCUMENTS % "id", {"p": uid(7, 99)}, RuntimeError, "^Entity not found: Project$", ListDocuments={"page": {"hasMore": False}, "documents": []})
        refused(DOCUMENTS % "id", {"p": PROJECT}, fc_linearagent.Changed, "", ListDocuments={"page": {"hasMore": False}, "documents": [{"createdAt": "2026-12-01"}]})
        refused(STAMP, {"slug": SLUG}, fc_linearagent.Changed, "", ListIssues=lambda a: {**(got := real["ListIssues"](a)), "issues": got["issues"][::-1]})
        refused(READ_DOCUMENT, {"id": DOCUMENT}, fc_linearagent.Changed, "",
                RetrieveEntities={"entities": [{"id": DOCUMENT, "title": "", "body": "", "url": "", "parent": {"type": "Folder", "id": "1", "name": "F"}}]})
        refused(READ_DOCUMENT, {"id": DOCUMENT}, fc_linearagent.Changed, "", RetrieveEntities={"entities": [{"id": DOCUMENT, "body": "", "url": "", "parent": None}]})
        answers.update(real, RetrieveEntities="Project not found")
        self.assertEqual(self.answer(by_slug, {"s": SLUG})["projects"]["nodes"], [{"id": PROJECT, "name": "Shop"}])  # found in the list
        answers["RetrieveEntities"] = {"entities": [{"id": DOCUMENT, "title": "Empty", "url": "u", "parent": None}]}
        self.assertEqual(self.answer(READ_DOCUMENT, {"id": DOCUMENT})["document"], {"id": DOCUMENT, "title": "Empty", "url": "u", "content": None, "project": None})

    def test_a_search_goes_through_every_title_once_for_terms_in_a_row(self):
        search = "query($t: String!) { searchDocuments(term: $t, first: 50) { nodes { id title url content createdAt updatedAt project { id name } } } }"
        fc_lineardocs._titles.clear()
        got, ran = self.calls(search, {"t": "prd"})
        self.assertEqual(([d["title"] for d in got["searchDocuments"]["nodes"]], ran), (["PRD"], ["ListDocuments", "RetrieveEntities"]))
        self.assertEqual(self.calls(search, {"t": "nothing like it"})[1], [])

    def test_an_edit_is_written_only_over_the_text_that_was_read(self):
        write = lambda text: self.ask(WRITE_DOCUMENT, {"id": DOCUMENT, "in": {"content": text}})
        fc_linearedits._memory().clear()
        with self.assertRaisesRegex(RuntimeError, "^Read the document first: this command has not seen its text, so nothing was written.$"):
            write("never read")
        self.ask(READ_DOCUMENT, {"id": DOCUMENT})
        linear_world.DOCUMENTS[0]["content"] = "a person's text"
        for why in ("^The document changed meanwhile, so nothing was written. Read it again and repeat the edit.$", "^Read the document first"):  # a refused edit does not count as a read
            with self.assertRaisesRegex(RuntimeError, why):
                write("ours")
        self.assertEqual(linear_world.DOCUMENTS[0]["content"], "a person's text")
        self.ask(READ_DOCUMENT, {"id": DOCUMENT})
        write("ours")
        self.assertEqual(self.ask(READ_DOCUMENT, {"id": DOCUMENT})["document"]["content"], "ours")
        self.assertEqual(self.calls(WRITE_DOCUMENT, {"id": DOCUMENT, "in": {"title": "Plan"}})[1], ["UpdateDocument"])

    def test_a_projects_text_is_written_over_the_text_that_was_read(self):
        write = "mutation($id: String!, $in: ProjectUpdateInput!) { projectUpdate(id: $id, input: $in) { success } }"
        self.ask("query($id: String!) { project(id: $id) { content } }", {"id": PROJECT})
        self.ask(write, {"id": PROJECT, "in": {"content": "ours"}})
        with self.assertRaisesRegex(RuntimeError, "^Read the project first"):
            self.ask(write, {"id": PROJECT, "in": {"content": "again, from the old text"}})
        with self.assertRaises(fc_lineargql.Unknown):
            self.ask(write, {"id": PROJECT, "in": {"name": "Other"}})

    def test_a_new_document_is_read_back_and_exists_when_that_fails(self):
        new = {"in": {"title": "ENG-1: delivery plan", "content": "text", "projectId": PROJECT}}
        got, ran = self.calls(CREATE, new)
        self.assertEqual((got["documentCreate"]["document"]["content"], ran), ("text", ["CreateDocument", "RetrieveEntities"]))
        self.ask(WRITE_DOCUMENT, {"id": got["documentCreate"]["document"]["id"], "in": {"content": "built on it"}})
        self.ask.kit.answers["CreateDocument"] = {"made": "somehow"}
        with self.assertRaisesRegex(OSError, '^The document "ENG-1: delivery plan" was created in Linear, but it could not be read back: .* Look for it'):
            self.answer(CREATE, new)

    def test_a_new_project_is_read_back(self):
        create = "mutation($in: ProjectCreateInput!) { projectCreate(input: $in) { success project { %s } } }" % fc_linearws.PROJECT
        got, ran = self.calls(create, {"in": {"name": "Till", "teamIds": [uid(5, 1)]}})
        self.assertEqual((got["projectCreate"]["project"]["name"], ran), ("Till", ["CreateProject", "RetrieveEntities"]))
        self.assertEqual(self.ask.kit.ran[0][1], {"name": "Till", "teams": [{"id": uid(5, 1)}]})


if __name__ == "__main__":
    unittest.main()
