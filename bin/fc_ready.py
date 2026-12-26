"""`compose doctor --json`: what compose finds on this Mac, for the app's setup screen. It changes no file, prints no key and no
account detail, and makes no paid call."""
from __future__ import annotations  # the X | None annotations on /usr/bin/python3 3.9
import json, os, re, shutil, subprocess, threading, time
from pathlib import Path
import fc_auth, fc_browser, fc_config, fc_core, fc_harness, fc_init, fc_keys, fc_pi, fc_steps

SIGN_IN_LIMIT = 10  # seconds a program gets to say whether it is signed in
LIMIT = 30  # seconds for the whole report: the app gives up at 45
GRACE = 1  # seconds past LIMIT for a command ended at LIMIT to be reaped and its fact reported


def entry(row, other, ok, detail):
    name, _, install, level, _, mode = row
    level = "required" if fc_steps.required(row, other) else "designer" if level == "designer" else "optional"
    return {"name": name, "level": level, "ok": ok, "detail": detail, "fix": install, "by": "you" if mode == "manual" else "setup"}

def step(row, checkout, other):
    try:
        ok, detail = fc_steps.check(row, checkout)
    except Exception:  # one check that raises or times out must not cost the screen every other row
        return entry(row, other, False, "did not answer")
    return entry(row, other, ok, "" if row[5] == "key" else detail)

def begin(fallback, fn, *args):
    """Start fn(*args) and return a call that gives its value, or `fallback` when it raised or had not answered by the deadline.
    The thread is a daemon: a pool's threads are joined at exit, so one stuck request would keep the process alive."""
    box = []
    def run():
        try:
            box.append(fn(*args))
        except Exception:
            pass
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    def get():
        thread.join(max(0, fc_core.DEADLINE + GRACE - time.monotonic()))
        return box[0] if box else fallback
    return get

def ask(argv, env=None):
    """The finished process, its output captured and its stdin closed; None when it did not answer."""
    try:
        return fc_core.sh(argv, Path.home(), timeout=SIGN_IN_LIMIT, check=False, env=env)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None

def claude_signed_in():
    usage = ask(["claude", "auth", "--help"])  # a claude without `auth` would take `auth status` as a prompt, which is paid
    if usage is None or not re.search(r"(?m)^Usage: claude auth\b", usage.stdout):
        return None
    p = ask(["claude", "auth", "status"])
    try:
        return json.loads(p.stdout)["loggedIn"] is True
    except (AttributeError, ValueError, KeyError, TypeError):
        return None

def codex_signed_in():
    p = ask(["codex", "login", "status"], {**os.environ, "CODEX_HOME": str(fc_harness.home_dir("codex"))})
    return None if p is None else p.returncode == 0

def pi_signed_in():
    """pi's auth.json has an entry per provider; only whether there is one is read."""
    try:
        auth = json.loads(fc_pi.PI_AUTH.read_text())
    except (OSError, ValueError):
        return False
    return isinstance(auth, dict) and bool(auth)

def tailscale():
    if not shutil.which("tailscale"):
        return {"state": "missing", "macs": []}
    status = fc_browser.tailscale_status()
    if status.get("BackendState") != "Running":
        return {"state": "off", "macs": []}
    return {"state": "on", "macs": [{"name": m["name"], "online": m["online"]} for m in fc_browser.tailnet_macs(status)]}

def figma():
    return {"server": "framelink-figma" in fc_steps.user_mcp_servers(),
            "token": fc_keys.key_status(fc_auth.read_auth(fc_config.AUTH_PATH), fc_config.WORKSPACE, fc_steps.FRAMELINK_ENV)["figma"]}

def report():
    """The JSON object, within LIMIT seconds. The checks run side by side, and each has a fallback for when it fails or is late."""
    fc_core.DEADLINE = time.monotonic() + LIMIT
    try:
        checkout = Path(__file__).resolve().parents[1]
        other = begin(None, fc_steps.other_harness, checkout)()
        rows = [r for r in fc_init.step_rows() if not r[0].startswith("local provider ")]  # pinging one is not this screen's business
        steps = [begin(entry(r, other, False, "did not answer"), step, r, checkout, other) for r in rows]
        keys = {k: begin({k: ("unchecked", None)}, fc_init.key_states, (k,)) for k in ("openrouter", "linear")}
        agents = []
        for key, name, signed_in in (("claude", "Claude Code", claude_signed_in), ("codex", "Codex", codex_signed_in), ("pi", "pi", pi_signed_in)):
            installed = bool(shutil.which(key))
            agents.append((key, name, installed, begin(None, signed_in) if installed else lambda: None))
        found = begin({"server": False, "token": False}, figma)
        tail = begin({"state": "off", "macs": []}, tailscale)
        host = begin((None, "error"), fc_browser.browser_state)
        return {"workspace": fc_config.WORKSPACE,
                "steps": [get() for get in steps],
                "keys": {k: get()[k][0] for k, get in keys.items()},
                "agents": [{"id": key, "name": name, "installed": installed, "signed_in": get()} for key, name, installed, get in agents],
                "figma": found(),
                "tailscale": tail(),
                "browser_host": dict(zip(("machine", "state"), host()))}
    finally:
        fc_core.DEADLINE = None

def cmd_doctor(a):
    if not getattr(a, "json", False):
        return fc_init.cmd_doctor(a)
    print(json.dumps(report()), flush=True)
