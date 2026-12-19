"""Which machine runs what: the browser host (hand tests, and verify's e2e browser when asked), the verify host (checks and the e2e
stage), and `local_runs`, whether anything may run on this Mac at all. Each of the four keys is set at three levels, the most specific
winning: the top of ~/.compose/config.json, the active workspace's entry, and the project's verify.json. `BP_HOST` and `BP_LOCAL_RUNS`
in the environment beat all of them, as they do for bp, which is how compose hands a project's choice to a teammate. Imports only
lower modules."""
import os
import fc_config, fc_core

E2E_ON = ("browser_host", "verify_host", "local")
LOCAL_RUNS = ("allow", "deny")
HOSTS = ("browser_host", "verify_host")
ENV = {"browser_host": "BP_HOST", "local_runs": "BP_LOCAL_RUNS"}  # the keys bp reads from its environment


class Where:
    """The four settings of one project (or of none) and where each came from: .browser_host and .verify_host (a machine or None),
    .verify_e2e_on, .local_runs, and .source[key] (`top level`, `workspace <name>`, `project <name>`, `BP_HOST`, or `default`)."""
    def __init__(self, values, source):
        self.__dict__.update(values)
        self.source = source

    @property
    def deny(self):
        return self.local_runs == "deny"

    @property
    def e2e_runner(self):
        """The machine the e2e stage (its setup, drivers, asserts and the model that drives the page) runs on: None is this Mac."""
        return None if self.verify_e2e_on == "local" else self.verify_host

    @property
    def e2e_browser(self):
        """The machine that shows the stage's browser, as the stage sees it: None means the machine the stage itself runs on."""
        return self.browser_host if self.verify_e2e_on == "browser_host" else None


def config_layers(cfg):
    """[(label, settings)] of a config.json's own two levels: its top level, and the active workspace's entry when there is one."""
    name = cfg.get("workspace") or "default"
    ws = (cfg.get("workspaces") or {}).get(name) if name != "default" else None
    return [("top level", cfg)] + ([(f"workspace {name}", ws)] if isinstance(ws, dict) else [])


def raw(cfg, key):
    """(value, level) of `key` in the config dict `cfg` as its top level and active workspace give it, the workspace winning, unchecked; (None, None) when neither has it."""
    got = (None, None)
    for label, layer in config_layers(cfg):
        if key in layer:
            got = (layer[key], label)
    return got


def layers(proj=None):
    """[(label, settings)] from the top level to the project: the config's top level, the active workspace's entry, the project's verify.json.
    A config that does not parse is an empty one here; compose's own commands refuse it where they read it."""
    try:
        cfg = fc_config.read_config()
    except (OSError, ValueError):
        cfg = {}
    out = config_layers(cfg if isinstance(cfg, dict) else {})
    if proj:
        try:
            out.append((f"project {proj.name}", fc_core.project_config(proj)))
        except (OSError, ValueError):
            pass
    return out


def checked(key, value, label):
    """`value` of `key` as set at `label`, or an exit naming both: a machine is a name ssh takes as a host (None or "" is none), the others one of their words."""
    if key in HOSTS:
        if value in (None, ""):
            return None
        if not fc_config.browser_host_ok(value):
            raise SystemExit(f"{key} {value!r} ({label}) is not a machine name ssh takes as a host: use a tailnet name, a host name, or user@host")
        return value
    words = E2E_ON if key == "verify_e2e_on" else LOCAL_RUNS
    if value not in words:
        raise SystemExit(f"{key} {value!r} ({label}) must be one of: {', '.join(words)}")
    return value


def resolve(proj=None):
    """The Where for `proj` (a project directory, or None for the top level and the workspace alone). Exits naming the level on a value it cannot use."""
    got, source = {"browser_host": None, "verify_host": None, "verify_e2e_on": None, "local_runs": "allow"}, {}
    for key in got:
        source[key] = "default"
        for label, layer in layers(proj):
            if key in layer:
                got[key], source[key] = checked(key, layer[key], label), label
    for key, var in ENV.items():
        if var in os.environ:
            got[key], source[key] = checked(key, os.environ[var], f"{var} in the environment"), f"{var} in the environment"
    if got["verify_e2e_on"] is None:
        got["verify_e2e_on"] = "verify_host" if got["verify_host"] else "local"
    return Where(got, source)


def bp_env(proj=None):
    """The env a teammate or implementer needs for bp to act on this project's choice: BP_HOST (the browser host, "" for none) and BP_LOCAL_RUNS,
    each only when set somewhere, as bp reads them before any config. An implementer runs with a config of its own, where bp would find none.
    A stored browser host ssh would misread is left out, so bp says so itself."""
    try:
        w = resolve(proj)
    except SystemExit:
        if "BP_HOST" in os.environ:
            return {"BP_HOST": os.environ["BP_HOST"]}
        return {}
    out = {}
    if w.browser_host or w.source["browser_host"] != "default":
        out["BP_HOST"] = w.browser_host or ""
    if w.source["local_runs"] != "default":
        out["BP_LOCAL_RUNS"] = w.local_runs
    return out


def conflicts(w, proj_checks=True):
    """What `local_runs: deny` rules out for these settings, one sentence each (none when local runs are allowed): a verify or a hand test that
    would still start something on this Mac."""
    out = []
    if w.verify_e2e_on == "verify_host" and not w.verify_host:
        out.append("verify_e2e_on is verify_host but no verify_host is set")
    if w.verify_e2e_on == "browser_host" and not w.browser_host:
        out.append("verify_e2e_on is browser_host but no browser_host is set")
    if not w.deny:
        return out
    if not w.verify_host and proj_checks:
        out.append("local_runs is deny and no verify_host is set, so verify's checks would run on this Mac")
    if w.verify_e2e_on == "local":
        out.append("local_runs is deny and verify_e2e_on is local, so the e2e stage would run on this Mac")
    if w.verify_e2e_on == "browser_host" and not w.verify_host:
        out.append("local_runs is deny and verify_e2e_on is browser_host with no verify_host, so the e2e stage's setup, drivers and asserts would run on this Mac")
    if not w.browser_host:
        out.append("local_runs is deny and no browser_host is set, so a hand test would open its browser on this Mac")
    return out


def line(w):
    """One line: where verify (its checks, then its e2e stage and that stage's browser) and hand tests run, and local_runs, each with the level that set it."""
    src = lambda key: "" if w.source[key] == "default" else f" ({w.source[key]})"
    host = lambda name, key: f"{name}{src(key)}" if name else "this Mac"
    e2e = {"verify_host": f"on {w.verify_host}", "local": "on this Mac",
           "browser_host": f"its browser on {w.browser_host}, the rest on {w.verify_host or 'this Mac'}"}[w.verify_e2e_on]
    return f"verify on {host(w.verify_host, 'verify_host')}, e2e {e2e}{src('verify_e2e_on')}; hand tests on {host(w.browser_host, 'browser_host')}; local runs {w.local_runs}{src('local_runs')}"


def hand_test_problem(proj):
    """Why a hand test of `proj` cannot start, or "": local runs are denied and no browser host is set, so bp would refuse every launch."""
    w = resolve(proj)
    return "handtest: local_runs is deny and no browser_host is set, so the hand test would open its browser on this Mac. Set browser_host (compose browser <machine>), or allow local runs for this project (docs/config.md)." if w.deny and not w.browser_host else ""


def problems(proj=None):
    """What stops a verify or a hand test of this project from running where the settings say: a value that cannot be used, or what deny would still run here."""
    try:
        return conflicts(resolve(proj))
    except SystemExit as e:
        return [str(e)]


def describe(proj=None):
    """What `compose status` and `compose doctor` print for a project (or for the top level and workspace alone): the line, and a value that cannot be
    used said instead, never raised: both commands go on."""
    try:
        return line(resolve(proj))
    except SystemExit as e:
        return f"PROBLEM: {e}"
