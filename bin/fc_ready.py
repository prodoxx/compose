"""`compose doctor --json`: what compose finds on this Mac, for the app's setup screen. It changes no file, prints no key and no
account detail, and makes no paid call."""
from __future__ import annotations  # the X | None annotations on /usr/bin/python3 3.9
import json, os, shutil, subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import fc_auth, fc_browser, fc_config, fc_core, fc_harness, fc_init, fc_keys, fc_pi, fc_steps

SIGN_IN_LIMIT = 10  # seconds a program gets to say whether it is signed in


def step(row, checkout, other):
    name, _, install, level, _, mode = row
    try:
        ok, detail = fc_steps.check(row, checkout)
        detail = "" if mode == "key" else detail
    except Exception:  # one check that raises or times out must not cost the screen every other row
        ok, detail = False, "did not answer"
    level = "required" if fc_steps.required(row, other) else "designer" if level == "designer" else "optional"
    return {"name": name, "level": level, "ok": ok, "detail": detail, "fix": install, "by": "you" if mode == "manual" else "setup"}

def ask(argv, env=None):
    """The finished process, its output captured and its stdin closed; None when it did not answer."""
    try:
        return fc_core.sh(argv, Path.home(), timeout=SIGN_IN_LIMIT, check=False, env=env)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None

def claude_signed_in():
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

def agent(row):
    key, name, signed_in = row
    installed = bool(shutil.which(key))
    return {"id": key, "name": name, "installed": installed, "signed_in": signed_in() if installed else None}

def tailscale():
    if not shutil.which("tailscale"):
        return {"state": "missing", "macs": []}
    status = fc_browser.tailscale_status()
    if status.get("BackendState") != "Running":
        return {"state": "off", "macs": []}
    return {"state": "on", "macs": [{"name": m["name"], "online": m["online"]} for m in fc_browser.tailnet_macs(status)]}

def report():
    """The JSON object. The checks run side by side: the app waits 45 seconds, and one after another the slow ones add up past it."""
    checkout = Path(__file__).resolve().parents[1]
    other = fc_steps.other_harness(checkout)
    rows = [r for r in fc_init.step_rows() if not r[0].startswith("local provider ")]  # pinging one is not this screen's business
    agents = (("claude", "Claude Code", claude_signed_in), ("codex", "Codex", codex_signed_in), ("pi", "pi", pi_signed_in))
    with ThreadPoolExecutor(16) as pool:
        steps = pool.map(lambda r: step(r, checkout, other), rows)
        keys, tail, host = pool.submit(fc_init.key_states), pool.submit(tailscale), pool.submit(fc_browser.browser_state)
        found = pool.map(agent, agents)
        return {"workspace": fc_config.WORKSPACE,
                "steps": list(steps),
                "keys": {kind: state for kind, (state, _) in keys.result().items()},
                "agents": list(found),
                "figma": {"server": "framelink-figma" in fc_steps.user_mcp_servers(),
                          "token": fc_keys.key_status(fc_auth.read_auth(fc_config.AUTH_PATH), fc_config.WORKSPACE, fc_steps.FRAMELINK_ENV)["figma"]},
                "tailscale": tail.result(),
                "browser_host": dict(zip(("machine", "state"), host.result()))}

def cmd_doctor(a):
    if not getattr(a, "json", False):
        return fc_init.cmd_doctor(a)
    print(json.dumps(report()))
