"""`compose browser`: the Mac that shows the hand-test browsers (`browser_host` in config.json), and the doctor's line about it.

The command lists the Macs Tailscale knows, sets one up and proves it with a real headed browser, or turns it off. `bp` does the work
on the machine: `bp host` is the check, `bp launch`, `eval`, `shot` and `kill` are the proof.

While a hand-test browser is open on the browser host, the pane it was launched from says so (`show`): bp calls `compose browser
--mark <host>` when its launch opened there and `--unmark <pane>` when `bp kill` ended that pane's last session."""
from __future__ import annotations  # the X | None annotations on /usr/bin/python3 3.9
import datetime, http.server, json, os, re, shlex, shutil, subprocess, sys, tempfile, threading
from pathlib import Path
import fc_config, fc_core, fc_hc, fc_herdr, fc_host, fc_rex, fc_where

TITLE = "compose browser check"
PAGE = f"<!doctype html><title>{TITLE}</title><body style='font:48px sans-serif;background:#e8f0fe;padding:40px'><h1>{TITLE}</h1><p>This window closes by itself.</p></body>"
LIST_END = ("Pick one with: compose browser <machine>", "A Mac that is not on the tailnet works too, by any name ssh accepts.")
SSH_ADVICE = ("Allow SSH at {host}, once: with Tailscale on both Macs, run `tailscale set --ssh` there.\n"
              "Without Tailscale, turn on Remote Login in System Settings (General, then Sharing) and add this Mac's SSH key, "
              "then run `ssh {host}` once in a terminal here and accept its host key: compose's ssh never answers a prompt.")
SKEW = ("BP_HEADLESS", "BP_CHROME", "BP_PROFILE", "BP_EXT", "BP_HOST_TIMEOUT")  # an inherited one would run the check or the proof elsewhere, or on other terms
CHECK_LIMIT, INSTALL_LIMIT = 60, 900  # seconds: a backstop above bp host's own deadline (45 s, 870 s with --install), which closes its connection
FOR_AGENTS = "ask the product owner"  # bp's lines that start so are written for an agent, not for the product owner compose talks to


TAILSCALE = ("/opt/homebrew/bin/tailscale", "/usr/local/bin/tailscale", "/Applications/Tailscale.app/Contents/MacOS/Tailscale")  # where to look when PATH lacks it, as in an app opened from Finder


def tailscale_status():
    """Tailscale's own status as a dict, {} when Tailscale is not installed, does not answer, or says nothing useful. Connects to no machine."""
    tool = shutil.which("tailscale") or next((t for t in TAILSCALE if os.path.exists(t)), "tailscale")
    try:
        p = fc_core.sh([tool, "status", "--json"], Path.home(), check=False, timeout=5, env={**os.environ, "TAILSCALE_BE_CLI": "1"})  # the app's own binary then answers instead of opening the app
        out = json.loads(p.stdout) if p.returncode == 0 and p.stdout.strip() else {}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    return out if isinstance(out, dict) else {}


def last_seen(peer):
    """Tailscale's timestamp of when a peer was last there, None when it gives none (the year 1)."""
    seen = peer.get("LastSeen")
    return seen if seen and not seen.startswith("0001-") else None


def tailnet_macs(status):
    """One {"name", "online", "ssh", "last_seen"} per peer that is a Mac: the name is the first label of its DNSName (the name to type),
    ssh says Tailscale SSH is on there, last_seen is Tailscale's timestamp or None. This Mac (Self) and other systems are left out."""
    macs = []
    for peer in (status.get("Peer") or {}).values():
        name = (peer.get("DNSName") or "").split(".")[0]
        if peer.get("OS") != "macOS" or not name:
            continue
        macs.append({"name": name, "online": bool(peer.get("Online")), "ssh": bool(peer.get("sshHostKeys")),
                     "last_seen": last_seen(peer)})
    return macs


def ago(stamp, now=None):
    """'3 days ago' for a Tailscale timestamp ('' when it cannot be read)."""
    try:
        then = datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return ""
    secs = max(0, int(((now or datetime.datetime.now(datetime.timezone.utc)) - then).total_seconds()))
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if secs >= size:
            n = secs // size
            return f"{n} {unit}{'' if n == 1 else 's'} ago"
    return "just now"


def same_machine(host, name):
    """True when the configured browser host (a name, a full DNS name, or user@name) is the tailnet machine `name`."""
    return isinstance(host, str) and bool(host) and host.rsplit("@", 1)[-1].split(".")[0] == name


def list_lines(current):
    """The lines `compose browser list` prints: one per Mac on the tailnet, online first, then the two closing lines."""
    macs = tailnet_macs(tailscale_status())
    if not macs:
        head = ["Tailscale shows no other Mac here (it is not installed, not running, or the tailnet has none)."]
        return head + [LIST_END[1]]
    macs.sort(key=lambda m: (not m["online"], m["name"]))
    width = max(len("MACHINE"), *(len(m["name"]) for m in macs))
    row = lambda mark, name, state, ssh, note: f"{mark} {name:<{width}}  {state:<8}  {ssh:<13}  {note}".rstrip()
    lines = [row(" ", "MACHINE", "STATE", "TAILSCALE SSH", "")]
    for m in macs:
        notes = [f"last seen {ago(m['last_seen'])}"] if not m["online"] and m["last_seen"] else []
        if same_machine(current, m["name"]):
            notes.append("browser host")
        lines.append(row("*" if same_machine(current, m["name"]) else " ", m["name"], "online" if m["online"] else "offline",
                         "on" if m["ssh"] else "off" if m["online"] else "-", ", ".join(notes)))
    return lines + list(LIST_END)


def bp_env(host, **knobs):
    """The env of a `bp` call for `host`: this process's, without the SKEW knobs, on a free BP_PORT, with `knobs` on top."""
    return {**{k: v for k, v in os.environ.items() if k not in SKEW}, "BP_HOST": host, "BP_PORT": str(fc_core.free_port()), **knobs}


def for_people(text):
    """bp's `text` without its lines for agents (FOR_AGENTS) and its `reason:` line: what compose shows the product owner."""
    return "\n".join(l for l in text.splitlines() if l.strip() and not l.startswith((FOR_AGENTS, "reason:")))


def host_state(host, install=False, timeout=None, knobs=None):
    """(exit code, reason, text) of `bp host` for `host`, run with a free BP_PORT and `knobs` in its env, and with --install when asked.
    bp keeps its own deadline (BP_HOST_TIMEOUT, unset here unless `knobs` set it); the call is killed after `timeout` seconds only as a
    backstop (default CHECK_LIMIT, or INSTALL_LIMIT with --install). `reason` is bp's last stderr line `reason: <code>` ('' when it
    printed none); `text` is what bp said for people (for_people)."""
    env = bp_env(host, **(knobs or {}))
    try:
        p = fc_core.sh(["bp", "host", *(["--install"] if install else [])], Path.home(), check=False, env=env, timeout=timeout or (INSTALL_LIMIT if install else CHECK_LIMIT))
    except FileNotFoundError:
        return 1, "", "bp is not on PATH: run compose setup"
    except subprocess.TimeoutExpired:
        return 4, "unreachable", f"error: bp host did not answer for {host} in time"
    reason = next((l[len("reason:"):].strip() for l in reversed(p.stderr.splitlines()) if l.startswith("reason:")), "")
    return p.returncode, reason, for_people(p.stdout + "\n" + p.stderr)


class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGE.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def prove(host):
    """Serve one page from this Mac, open it in a headed browser on `host`, read its title, take a screenshot, close the browser.
    (True, what was seen) when bp's launch line says the browser is on `host`, the title matches, the png is larger than 1000 bytes and
    bp closed the browser; (False, what went wrong and what to do) otherwise. `bp kill` always runs. The browser uses the relative
    profile `proof`, which bp keeps in the session's directory on `host` and removes with it, so a proof leaves nothing there."""
    env = bp_env(host)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    tmp = Path(tempfile.mkdtemp(prefix="compose-browser-"))
    shot, sel = tmp / "check.png", f"localhost:{port}"
    again = f"run the command again: compose browser {host}"
    dark = f"A browser that starts but shows nothing is often a locked screen or a closed lid at {host}: wake and unlock it, then {again}"

    def bp(*args, timeout):
        try:
            return fc_core.sh(["bp", *args], Path.home(), check=False, env=env, timeout=timeout)
        except (OSError, subprocess.SubprocessError) as e:
            return subprocess.CompletedProcess(args, 1, "", f"bp {args[0]}: {e}")
    said = lambda p: for_people(p.stdout + "\n" + p.stderr)

    def steps():
        launched = bp("launch", f"http://localhost:{port}/", "--profile", "proof", timeout=120)
        if launched.returncode:
            return False, f"{said(launched)}\n{dark}"
        if not any(l.rstrip().endswith(f" host {host}") for l in launched.stdout.splitlines()):
            return False, (f"{said(launched)}\nbp opened the browser, but not on {host}, so this proves nothing there: the bp on PATH may be older "
                           f"than this compose. Run compose update, then {again}")
        title = bp("eval", sel, "document.title", timeout=60)
        if title.returncode or title.stdout.strip().strip("\"'") != TITLE:
            return False, f"{said(title) or f'the page title read {title.stdout.strip()!r}, not {TITLE!r}'}\n{dark}"
        taken = bp("shot", sel, str(shot), timeout=60)
        if taken.returncode:
            return False, f"{said(taken)}\n{dark}"
        size = shot.stat().st_size if shot.exists() else 0
        if size <= 1000:
            return False, f"the screenshot is {size} bytes: the window painted nothing\n{dark}"
        return True, f"the browser loaded the page and took a {size} byte screenshot"
    try:
        ok, seen = steps()
    finally:
        killed = bp("kill", timeout=60)
        server.shutdown()
        server.server_close()
        shutil.rmtree(tmp, ignore_errors=True)
    if killed.returncode:  # a browser left open there is not a working setup, even when the rest passed
        close = f"BP_HOST={shlex.quote(host)} BP_PORT={env['BP_PORT']} bp kill"
        return False, (f"{seen}\n" if not ok else "") + (f"could not close the browser on {host}: {said(killed) or 'bp kill failed'}\n"
                                                         f"Close it from this Mac with: {close}\nThen {again}")
    return ok, seen


def failure(host, code, reason, text, install=False):
    """What to do about a `bp host` that failed, in the words of the design's table; bp's own text goes first. After --install, a host that
    still has no Chromium gets bp's text alone: it says what went wrong with the install and what to do."""
    if reason == "no-chromium" and install:
        return text
    user = next((m[1] for m in (re.search(r"\bthe ssh user (\S+)", text),) if m), None) or (host.split("@")[0] if "@" in host else None) \
        or (re.search(r"(?m)^user\s+(\S+)", text) or [None, None])[1] or "the user ssh logs in as"
    advice = {
        "approval": "Open the link above to approve the login, then run the command again: compose browser " + host,
        "unreachable": SSH_ADVICE.format(host=host) + "\nThen run the command again: compose browser " + host,
        "no-desktop": f"At {host}'s own screen, log in as {user} (the user ssh lands in), leave it logged in and awake, then run the command again.",
        "no-chromium": f"{host} has no Playwright Chromium. To put one there: compose browser {host} --install",
    }.get(reason, f"Fix what is said above, then run the command again: compose browser {host}")
    return f"{text}\n{advice}"


PANE = re.compile(r"[\w:][\w:.-]{0,79}")  # a herdr pane, an hc terminal or a Rex block id: never an option of the host's CLI

def show(pane, host):
    """Show on `pane` that a hand-test browser of its agent is open on browser host `host`; None takes the mark off. The pane's id
    says which host draws it (`bp kill` may run in a pane of another host than the launch did): the Herdr app's `compose.browser`
    label, the end of the Rex block's label, herdr's pane token `browser`."""
    kind = fc_host.kind_of(pane)
    if kind == fc_host.HC:
        fc_hc.show_browser(pane, host)
    elif kind == fc_host.REX:
        fc_rex.show_browser(pane, host)
    else:
        fc_herdr.herdr("pane", "report-metadata", pane, "--source", "compose-browser", *(("--token", f"browser={host}") if host else ("--clear-token", "browser")))

def cmd_mark(a):
    """bp's two calls. `--mark <host>` marks the pane this command runs in and prints its id, for bp to keep with the session; outside
    a terminal host it prints nothing. `--unmark <pane>` takes the mark off that pane."""
    pane = a.unmark or fc_core.session_id()
    if a.mark and not fc_config.browser_host_ok(a.mark) or pane and not PANE.fullmatch(pane):
        sys.exit(f"not a machine or a pane compose can mark: {a.mark or pane!r}")
    if pane:
        show(pane, a.mark)
        if a.mark:
            print(pane)

def cmd_browser(a):
    """`browser` shows the browser host and its state, then the list; `browser list` lists the Macs on the tailnet; `browser <machine>`
    checks and sets that machine up, proves it with a real headed browser and saves it; `browser off` removes the setting."""
    if a.mark or a.unmark:
        return cmd_mark(a)
    cfg = fc_config.read_config()
    host, level = fc_where.raw(cfg, "browser_host")  # the active workspace's wins over the top level's
    machine = a.machine
    if machine == "list":
        print("\n".join(list_lines(host)))
    elif machine == "off":
        if host and level != "top level":
            print(f"the browser host {host} is set by the {level}, not at the top level: remove browser_host there in {fc_config.CONFIG_PATH}")
        elif host:
            del cfg["browser_host"]
            fc_config.write_config(cfg)
            print(f"no browser host: hand tests run on this Mac again (it was {host})")
        else:
            print("no browser host was set: hand tests run on this Mac")
    elif machine is None:
        if host and not fc_config.browser_host_ok(host):
            print(f"browser host: {host!r} in {fc_config.CONFIG_PATH} is not a usable machine name, so bp is not asked. "
                  "Replace it with `compose browser <machine>`, or remove it with `compose browser off`.")
        elif host:
            code, reason, text = host_state(host)
            print(f"browser host: {host}" + ("" if level == "top level" else f" ({level})") + ("" if code == 0 else f" ({reason or 'error'})"))
            print(text)
        else:
            print("no browser host: hand tests run on this Mac. Set one: compose browser <machine>")
        print()
        print("\n".join(list_lines(host)))
    else:
        if not fc_config.browser_host_ok(machine):
            sys.exit(f"{machine!r} is not a machine name ssh would take as a host: use a name from `compose browser list`, a host name, or user@host")
        print(f"checking {machine} ...")
        code, reason, text = host_state(machine, install=a.install)
        if code:
            print(failure(machine, code, reason, text, install=a.install))
            sys.exit(1)
        print(text)
        print(f"opening a headed browser on {machine} for a few seconds ...")
        ok, seen = prove(machine)
        if not ok:
            print(seen)
            sys.exit(1)
        print(seen)
        fc_config.write_config({**fc_config.read_config(), "browser_host": machine})
        print(f"{machine} is the browser host: hand tests now run there")
        if (other := fc_where.raw(fc_config.read_config(), "browser_host"))[1] != "top level":
            print(f"but the {other[1]} sets browser_host {other[0]!r}, which wins over the top level there: change it in {fc_config.CONFIG_PATH}")


def browser_state():
    """(machine, state) of the browser host: state is `none` (machine None), `ok`, `invalid` for a stored name ssh would misread,
    `unknown` (machine None, the config cannot be read), or why bp host failed. bp host gets 4 seconds of its own (BP_HOST_TIMEOUT
    and BP_SSH_TIMEOUT), is killed after 5 as a backstop, and leaves no approval connection waiting."""
    try:
        host = fc_where.raw(fc_config.read_config(), "browser_host")[0]
    except (Exception, SystemExit):
        return None, "unknown"
    if not host:
        return None, "none"
    if not fc_config.browser_host_ok(host):  # a hand-edited value ssh would read as an option or two words: never passed to bp
        return str(host), "invalid"
    try:
        code, reason, _ = host_state(host, timeout=5, knobs={"BP_APPROVAL_WAIT": "0", "BP_SSH_TIMEOUT": "4000", "BP_HOST_TIMEOUT": "4000"})
    except Exception:
        code, reason = 1, "error"
    return host, "ok" if code == 0 else reason or "error"


def doctor_line():
    """The doctor's line about the browser host (browser_state), never a problem: 'browser host: none (optional)',
    'browser host: air ok', or 'browser host: air <reason> - optional'."""
    host, state = browser_state()
    if host is None:
        return f"browser host: {state} (optional)"
    return f"browser host: {host} ok" if state == "ok" else f"browser host: {host} {state} - optional"
