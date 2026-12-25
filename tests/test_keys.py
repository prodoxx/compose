import hermetic  # first: no test sees the real home
import io, os, stat, sys, tempfile, unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock
os.environ["HERDR_ENV"] = ""

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import fc_auth, fc_config, fc_keys, fc_prompt


class KeySave(unittest.TestCase):
    """Saving an entered key to auth.json or the Framelink env file, and the line for a skipped key; never a value."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp, self.calls = Path(tmp.name), []
        self.auth, self.env = self.tmp / "auth.json", self.tmp / "framelink" / "deep" / ".env"
        def set_key(path, workspace, kind, value): self.calls.append((Path(path), workspace, kind, value))
        for p in (mock.patch.object(fc_keys.fc_config, "AUTH_PATH", self.auth), mock.patch.object(fc_auth, "set_key", set_key)):
            p.start()
            self.addCleanup(p.stop)

    def save(self, kind, value):
        out = io.StringIO()
        with redirect_stdout(out): line = fc_keys.save_key(kind, value, "acme", self.env)
        if value: self.assertNotIn(value, line + out.getvalue())
        return line

    def test_auth_kinds(self):
        for kind, value in [("openrouter", "sk-or-test"), ("linear", "lin-test")]:
            self.calls.clear()
            self.assertIn(kind, self.save(kind, value).lower())
            self.assertEqual(self.calls, [(self.auth, "acme", kind, value)])
        self.assertFalse(self.env.parent.exists())

    def test_figma(self):
        self.assertIn("figma", self.save("figma", "fig-test").lower())
        self.assertEqual(self.env.read_text().splitlines(), ["FIGMA_API_KEY=fig-test"])
        self.assertEqual(stat.S_IMODE(self.env.stat().st_mode), 0o600)
        self.env.write_text("# framelink\nOTHER=1\nFIGMA_API_KEY=fig-old\n")
        self.env.chmod(0o644)
        self.save("figma", "fig-new")
        self.assertEqual(sorted(self.env.read_text().splitlines()), ["# framelink", "FIGMA_API_KEY=fig-new", "OTHER=1"])
        self.assertEqual(stat.S_IMODE(self.env.stat().st_mode), 0o600)
        self.assertEqual(self.calls, [])

    def test_empty_saves_nothing(self):
        self.env.parent.mkdir(parents=True)
        self.env.write_text("FIGMA_API_KEY=fig-old\n")
        for kind in ("openrouter", "linear", "figma"):
            self.assertEqual(self.save(kind, ""), fc_keys.skipped_line(kind, "acme"))
        self.assertEqual((self.calls, self.env.read_text()), ([], "FIGMA_API_KEY=fig-old\n"))
        self.assertFalse(self.auth.exists())

    def test_skipped_lines(self):
        fix = "pbpaste | compose workspace key acme"
        for kind, words in [("openrouter", ["run", "verify", "jev", fix]),
                            ("linear", ["compose linear", "sync", fix + " --linear"]),
                            ("figma", ["designer", "compose setup"])]:
            line = fc_keys.skipped_line(kind, "acme")
            for word in words: self.assertIn(word, line if " " in word else line.lower())
        self.assertNotIn("--linear", fc_keys.skipped_line("openrouter", "acme"))
        for word in ("connector", "claude.ai", "--from-linear"): self.assertNotIn(word, fc_keys.skipped_line("linear", "acme"))
        self.assertNotIn("workspace key", fc_keys.skipped_line("figma", "acme"))


class AskKeys(unittest.TestCase):
    """Each key asked with hidden input: its line, Enter keeps a set key or skips an unset one, a typed key saved, no value shown."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.auth, self.env = Path(tmp.name) / "auth.json", Path(tmp.name) / "framelink.env"
        p = mock.patch.object(fc_config, "AUTH_PATH", self.auth)
        p.start()
        self.addCleanup(p.stop)

    def ask(self, auth, typed, sure, designer):
        if auth: fc_auth.write_auth(self.auth, auth)
        out = io.StringIO()
        with mock.patch.object(fc_prompt, "password", side_effect=typed) as pw, \
             mock.patch.object(fc_prompt, "confirm", side_effect=sure) as ok, mock.patch.object(fc_prompt, "note") as note, \
             mock.patch.object(fc_keys, "key_status", wraps=fc_keys.key_status) as status, \
             mock.patch.object(fc_keys, "save_key", wraps=fc_keys.save_key) as save, \
             mock.patch.dict(os.environ, {"NO_COLOR": "1"}), redirect_stdout(out):
            got = fc_keys.ask_keys("acme", self.env, designer)
        note.assert_called_once_with("Keys for workspace acme", [])
        status.assert_called_once_with(auth, "acme", self.env)
        self.assertEqual(ok.call_args_list, [mock.call("Continue without it?", False)] * len(sure))
        self.assertNotIn("-test", out.getvalue())
        self.assertEqual([c.args[1] for c in save.call_args_list], [v for v in typed if v])
        return got, [c.args[0] for c in pw.call_args_list], out.getvalue().splitlines()

    def skipped(self, kind): return ["│  " + line for line in fc_keys.skipped_line(kind, "acme").splitlines()]

    def test_set_keys_kept_and_figma_typed(self):
        self.assertEqual([k[0] for k in fc_keys.KEYS], ["openrouter", "linear", "figma"])
        auth = {"workspaces": {"default": {"openrouter": "sk-or-test-0", "linear": "lin-test-0"}}}
        got, asked, lines = self.ask(auth, ["", "", "fig-test-1"], [], True)
        self.assertEqual(got, ["figma"])
        self.assertEqual(asked, ["OpenRouter key (Enter keeps it)", "Linear key (Enter keeps it)", "Figma token (Enter skips)"])
        self.assertEqual(lines, ["│  OpenRouter key (required), from openrouter.ai/keys [set]",
                                 "│  Linear key (required), from linear.app/settings/api [set]",
                                 "│  Figma token (optional), from Figma settings, personal access tokens [not set]",
                                 "│  Figma token saved to the Framelink env file"])
        self.assertEqual(self.env.read_text(), "FIGMA_API_KEY=fig-test-1\n")

    def test_unset_keys_typed_or_skipped(self):
        got, asked, lines = self.ask({}, ["", "sk-or-test-2", "", ""], [False, True], False)
        self.assertEqual(got, ["openrouter"])
        self.assertEqual(asked, [*["OpenRouter key (Enter skips)"] * 2, *["Linear key (Enter skips)"] * 1])
        self.assertEqual(lines[:1], ["│  OpenRouter key (required), from openrouter.ai/keys [not set]"])
        self.assertEqual(lines[-3:], ["│  Linear key (required), from linear.app/settings/api [not set]", *self.skipped("linear")])
        self.assertIn("│  openrouter key saved to auth.json for workspace acme", lines)
        self.assertEqual(lines.count(self.skipped("openrouter")[0]), 1)
        self.assertNotIn("Figma", "\n".join(lines))

    def test_set_key_replaced_and_figma_enter_moves_on(self):
        auth = {"workspaces": {"acme": {"openrouter": "sk-or-test-0"}}}
        got, asked, lines = self.ask(auth, ["sk-or-test-1", "", ""], [True], True)
        self.assertEqual((got, asked[0], asked[-1]), (["openrouter"], "OpenRouter key (Enter keeps it)", "Figma token (Enter skips)"))
        self.assertEqual(fc_auth.read_auth(self.auth)["workspaces"]["acme"]["openrouter"], "sk-or-test-1")
        self.assertIn("│  Figma token (optional), from Figma settings, personal access tokens [not set]", lines)


class DryKeys(unittest.TestCase):
    """With dry each key question is asked as without it; a typed key is discarded with a would line, and its kind returned."""
    def setUp(self):
        self.auth, self.env = Path.home() / "k" / "auth.json", Path.home() / "fl" / ".env"
        p = mock.patch.object(fc_config, "AUTH_PATH", self.auth)
        p.start()
        self.addCleanup(p.stop)

    def ask(self, typed, sure, designer, dry):
        out = io.StringIO()
        with mock.patch.object(fc_prompt, "password", side_effect=typed) as pw, \
             mock.patch.object(fc_prompt, "confirm", side_effect=sure) as ok, mock.patch.object(fc_prompt, "note") as note, \
             mock.patch.object(fc_keys, "save_key", wraps=fc_keys.save_key) as save, \
             mock.patch.dict(os.environ, {"NO_COLOR": "1"}), redirect_stdout(out):
            got = fc_keys.ask_keys("acme", self.env, designer, dry=dry)
        for value in filter(None, typed): self.assertNotIn(value, out.getvalue())
        return got, out.getvalue().splitlines(), [pw.call_args_list, ok.call_args_list, note.call_args_list], save

    def both(self, typed, sure, designer, saved):
        """Dry first, then the same answers without it: the same questions and lines, each saved line its would line."""
        files = lambda: [p.read_bytes() if p.exists() else None for p in (self.auth, self.env)]
        before = files()
        got, lines, asked, save = self.ask(typed, sure, designer, True)
        save.assert_not_called()
        self.assertEqual(files(), before)
        real_got, real_lines, real_asked, _ = self.ask(typed, sure, designer, False)
        self.assertEqual((got, asked), (real_got, real_asked))
        self.assertEqual(sum(line in saved for line in real_lines), len(saved), real_lines)
        self.assertEqual(lines, [saved.get(line, line) for line in real_lines])
        return got

    def test_each_kind_typed(self):
        saved = {f"│  {k} key saved to auth.json for workspace acme": f"│  would save {k} key to ~/k/auth.json"
                 for k in ("openrouter", "linear")}
        saved["│  Figma token saved to the Framelink env file"] = "│  would save the Figma token to ~/fl/.env"
        got = self.both(["sk-or-test-1", "lin-test-3", "fig-test-4"], [], True, saved)
        self.assertEqual(got, ["openrouter", "linear", "figma"])
        self.assertEqual(fc_auth.read_auth(self.auth)["workspaces"]["acme"]["linear"], "lin-test-3")  # dry False saves

    def test_enter_on_set_and_unset_keys(self):
        fc_auth.write_auth(self.auth, {"workspaces": {"acme": {"openrouter": "sk-or-test-0"}}})
        self.env.parent.mkdir()
        self.env.write_text("FIGMA_API_KEY=fig-test-0\n")
        saved = {f"│  {k} key saved to auth.json for workspace acme": f"│  would save {k} key to ~/k/auth.json"
                 for k in ("openrouter", "linear")}
        got = self.both(["sk-or-test-9", "", "lin-test-1", ""], [False], True, saved)
        self.assertEqual(got, ["openrouter", "linear"])
