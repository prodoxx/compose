import hermetic  # first: no test sees the real home
import json, os, subprocess, sys, unittest
from pathlib import Path
from unittest import mock
os.environ["HERDR_ENV"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import fc_browser, fc_config, fc_load, fc_machines, fc_shed, fc_started

LINES = ["16", "68719476736", "{ 4.12 5.86 4.49 }", "1"]  # what sysctl answers, one line a value
REST = """+-o product  <class IOPlatformDevice, id 0x10000031b, registered, matched, active, busy 0 (115 ms), retain 20>
    {
      "product-name" = <"MacBook Pro (14-inch, Nov 2024)">
      "product-soc-name" = <"Apple M4 Max">
    }

Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                   767072.
Pages wired down:                             291052.
Pages purgeable:                                5512.
Anonymous pages:                             1998877.
Pages stored in compressor:                  1124614.
Pages occupied by compressor:                 369791.
"""
MAC = "\n".join(LINES) + "\n" + REST
APP = "/Applications/Google Chrome.app/Contents/Frameworks/Google Chrome Framework.framework/Helpers/Google Chrome Helper.app/Contents/MacOS/Google Chrome Helper"
SEEN = "2026-12-20T10:00:00Z"
PEERS = {"Self": {"DNSName": "here.tail.ts.net.", "TailscaleIPs": ["100.64.0.1", "fd7a::1"]}, "Peer": {
    "s": {"DNSName": "mini.other.ts.net.", "OS": "macOS", "Online": True, "TailscaleIPs": ["100.64.0.9"]},  # shared from another tailnet
    "a": {"DNSName": "air.tail.ts.net.", "OS": "macOS", "Online": True, "TailscaleIPs": ["100.64.0.3"]},
    "b": {"DNSName": "mini.tail.ts.net.", "OS": "macOS", "Online": False, "LastSeen": SEEN, "TailscaleIPs": ["100.64.0.2", "fd7a::2"]},
    "c": {"DNSName": "box.tail.ts.net.", "OS": "linux", "Online": False, "LastSeen": "0001-01-01T00:00:00Z", "TailscaleIPs": ["100.64.0.4"]}}}

ALIASES = {"me@desk": "100.64.0.2", "work": "mini.tail.ts.net", "self": "100.64.0.1"}  # what ~/.ssh/config makes of a name


class Facts(unittest.TestCase):
    def test_a_macs_answer_is_read_and_what_is_missing_is_none(self):
        memory = {"used_gb": 40.5, "total_gb": 64.0, "level": 1}
        whole = {"model": "MacBook Pro", "cores": 16, "load": 4.1, "memory": memory}
        self.assertEqual(fc_machines.facts(MAC), whole)
        self.assertEqual(fc_machines.facts(""), dict.fromkeys(whole))
        for i, gone in enumerate(({"cores": None}, {"memory": None}, {"load": None}, {"memory": {**memory, "level": None}})):  # one line short: the others stay in place
            with self.subTest(gone):
                self.assertEqual(fc_machines.facts("\n".join(LINES[:i] + LINES[i + 1:]) + "\n" + REST), {**whole, **gone})

    def test_a_program_goes_by_its_app_or_its_file_name(self):
        self.assertEqual([fc_machines.program(p) for p in (APP, "/opt/homebrew/bin/node")], ["Google Chrome", "node"])


class Machines(unittest.TestCase):
    def setUp(self):
        self.asked, self.looked_up, self.level = [], [], 1
        rows = [(os.getpid(), 1, 400.0, "me"), (50, 1, 300.0, "claude"), (51, 50, 250.0, "node"), (60, 1, 210.0, APP), (61, 1, 5.0, "x")]
        for p in (mock.patch.object(fc_machines, "ask", self.ask), mock.patch.object(fc_shed, "table", return_value=rows),
                  mock.patch.object(fc_shed, "largest", return_value=(61, 9.26, "x")), mock.patch.object(fc_started, "entries", return_value=[{"pid": 50}]),
                  mock.patch.object(fc_shed, "alive", lambda pid: pid == 50), mock.patch.object(fc_load, "memory_level", lambda: self.level),
                  mock.patch("os.getloadavg", return_value=(4.16, 1, 1)), mock.patch("os.cpu_count", return_value=16),
                  mock.patch.object(fc_browser, "tailscale_status", return_value=PEERS)):
            p.start(); self.addCleanup(p.stop)

    def ask(self, argv, limit=None):
        if argv[0] == "ps":
            return subprocess.CompletedProcess(argv, 0, {"60": APP, "61": "/usr/bin/x"}[argv[-1]] + "\n", "")
        if argv[0] == "sh":
            return subprocess.CompletedProcess(argv, 0, MAC, "")
        (self.looked_up if "-G" in argv else self.asked).append(argv[-1] if "-G" in argv else argv[-2])
        if "raises" in argv:
            raise OSError("no ssh")
        if "hangs" in argv:
            raise subprocess.TimeoutExpired(argv, 6)
        if "-G" in argv:
            return subprocess.CompletedProcess(argv, 0, f"host {argv[-1]}\nhostname {ALIASES.get(argv[-1], argv[-1])}\nport 22\n", "")
        return subprocess.CompletedProcess(argv, 0, MAC, "")

    def read(self, **config):
        fc_config.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        fc_config.CONFIG_PATH.write_text(json.dumps(config)); self.addCleanup(fc_config.CONFIG_PATH.unlink, missing_ok=True)
        return fc_machines.machines()["machines"]

    def test_this_mac_is_whole_and_nothing_is_written(self):
        home = Path.home() / ".compose"; home.mkdir(exist_ok=True)
        (home / "shed.json").write_text(json.dumps({"paused": [{"pid": 50}, {"pid": 99}]}))  # 99 is gone
        (home / "load.json").write_text(json.dumps({"held": True}))  # stale: the load is far below the low mark
        files = lambda: {p: p.read_bytes() for p in home.rglob("*") if p.is_file()}
        before = files()
        here = {"id": "here", "here": True, "name": "MacBook Pro", "model": "MacBook Pro", "state": "online", "last_seen": None, "uses": [], "cores": 16, "load": 4.2,
                "marks": {"high": 24.0, "low": 16.0, "warn": 20.0}, "memory": {"used_gb": 40.5, "total_gb": 64.0, "level": 1},
                "guard": {"state": "free", "why": None, "paused": 1}, "busiest": {"name": "Google Chrome", "cores": 2.1, "gb": None}}
        self.assertEqual(fc_machines.machines(), {"machines": [here]})
        fc_browser.tailscale_status.assert_not_called()  # no host in the config: nothing to ask it
        self.level = 2
        got = fc_machines.machines()["machines"][0]
        self.assertEqual((got["guard"], got["busiest"]), ({"state": "held", "why": "memory", "paused": 1}, {"name": "x", "cores": None, "gb": 9.3}))
        self.assertEqual(files(), before)

    def test_one_host_in_both_roles_is_one_machine(self):
        self.assertEqual(self.read(browser_host="me@air", verify_host="air")[1:], [
            {"id": "air", "here": False, "name": "air", "model": "MacBook Pro", "state": "online", "last_seen": None, "uses": ["browser", "verify"], "cores": 16, "load": 4.1,
             "marks": None, "memory": {"used_gb": 40.5, "total_gb": 64.0, "level": 1}, "guard": None, "busiest": None}])
        self.assertEqual(self.asked, ["me@air"])

    def test_an_offline_host_is_never_contacted_and_this_mac_is_not_listed_twice(self):
        mini = lambda name: [(name, "offline", SEEN)]
        for browser, verify, want in (("Mini", "here", mini("Mini")), ("me@100.64.0.2", "mini", mini("100.64.0.2")), ("FD7A:0::2", "100.64.0.1", mini("FD7A:0::2")),
                                      ("mini.tail.ts.net", "here.tail.ts.net", mini("mini.tail.ts.net")), ("box", None, [("box", "offline", None)]),
                                      ("Mini.local", "here.local", mini("Mini.local")), ("me@desk", "work", mini("desk")), ("self", "work", mini("work"))):
            with self.subTest(browser):
                self.assertEqual([(m["id"], m["state"], m["last_seen"]) for m in self.read(browser_host=browser, verify_host=verify)[1:]], want)
                self.assertEqual(self.asked, [])
        self.read(browser_host="mini.other.ts.net", verify_host="here.other.ts.net")  # a full name is that machine alone
        self.assertEqual(sorted(self.asked), ["here.other.ts.net", "mini.other.ts.net"])
        self.asked.clear(); self.looked_up.clear(); fc_browser.tailscale_status.return_value = {}  # no answer: nothing to match, so the login just goes
        self.read(browser_host="work")
        self.assertEqual((self.asked, self.looked_up), (["work"], []))

    def test_a_host_that_fails_is_silent_and_the_rest_still_print(self):
        here, *others = self.read(browser_host="hangs", verify_host="raises")
        self.assertEqual([(m["id"], m["state"], m["model"], m["cores"], m["load"], m["memory"]) for m in others], [(h, "silent", None, None, None, None) for h in ("hangs", "raises")])
        self.assertEqual((here["state"], here["cores"]), ("online", 16))

    def test_trouble_on_this_mac_costs_its_own_fields_alone(self):
        def slow(timeout=None):
            raise subprocess.TimeoutExpired("ps", timeout) if timeout else AssertionError("ps has no limit")
        home, fine = Path.home() / ".compose", '{"paused": []}'; home.mkdir(exist_ok=True)
        for load, shed in (("null", fine), ('{"held": tr', fine), ("{}", ""), ("{}", "{}"), ("{}", '{"paused": null}'), ("{}", '{"paused": [{}]}')):
            with self.subTest(load=load, shed=shed), mock.patch.object(fc_shed, "table", slow):
                for name, text in (("load.json", load), ("shed.json", shed)):
                    (home / name).write_text(text); self.addCleanup((home / name).unlink, missing_ok=True)
                here, air = self.read(browser_host="air")
                self.assertEqual((here["guard"], here["busiest"], here["load"], here["memory"]["level"], air["state"]), (None, None, 4.2, 1, "online"))

    def test_a_host_ssh_would_misread_leaves_this_mac_alone(self):
        self.assertEqual([m["id"] for m in self.read(browser_host="-oProxyCommand=x")], ["here"])
        self.assertEqual(self.asked, [])
