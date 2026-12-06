"""`compose browser`: the Mac that shows the hand-test browsers (`browser_host` in config.json), and the doctor's line about it.

The command lists the Macs Tailscale knows, sets one up and proves it with a real headed browser, or turns it off. `bp` does the work
on the machine: `bp host` is the check, `bp launch`, `eval`, `shot` and `kill` are the proof."""
from __future__ import annotations  # the X | None annotations on /usr/bin/python3 3.9
import contextlib, datetime, http.server, json, os, re, shutil, subprocess, sys, tempfile, threading
from pathlib import Path
import fc_config, fc_core

TITLE = "compose browser check"
PAGE = f"<!doctype html><title>{TITLE}</title><body style='font:48px sans-serif;background:#e8f0fe;padding:40px'><h1>{TITLE}</h1><p>This window closes by itself.</p></body>"
NAME = re.compile(r"[A-Za-z0-9_.][A-Za-z0-9_.@:%+-]*")  # what ssh takes as a host: never a leading "-", which it reads as an option
LIST_END = ("Pick one with: compose browser <machine>", "A Mac that is not on the tailnet works too, by any name ssh accepts.")
SSH_ADVICE = ("Allow SSH at {host}, once: with Tailscale on both Macs, run `tailscale set --ssh` there.\n"
              "Without Tailscale, turn on Remote Login in System Settings (General, then Sharing) and add this Mac's SSH key.")


def tailscale_status():
    """Tailscale's own status as a dict, {} when Tailscale is not installed, does not answer, or says nothing useful. Connects to no machine."""
    try:
        p = fc_core.sh(["tailscale", "status", "--json"], Path.home(), check=False, timeout=5)
        out = json.loads(p.stdout) if p.returncode == 0 and p.stdout.strip() else {}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    return out if isinstance(out, dict) else {}


def tailnet_macs(status):
    """One {"name", "online", "ssh", "last_seen"} per peer that is a Mac: the name is the first label of its DNSName (the name to type),
    ssh says Tailscale SSH is on there, last_seen is Tailscale's timestamp or None. This Mac (Self) and other systems are left out."""
    macs = []
    for peer in (status.get("Peer") or {}).values():
        name = (peer.get("DNSName") or "").split(".")[0]
        if peer.get("OS") != "macOS" or not name:
            continue
        seen = peer.get("LastSeen")
        macs.append({"name": name, "online": bool(peer.get("Online")), "ssh": bool(peer.get("sshHostKeys")),
                     "last_seen": seen if seen and not seen.startswith("0001-") else None})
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
    return bool(host) and host.rsplit("@", 1)[-1].split(".")[0] == name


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


def host_state(host, install=False, timeout=None):
    """(exit code, reason, text) of `bp host` for `host`, run with a free BP_PORT, and with --install when asked, killed after `timeout` seconds (default: the ssh wait plus 5, or 900 with --install). `reason` is bp's
    last stderr line `reason: <code>` ('' when it printed none); `text` is what bp said, without that line."""
    env = {**os.environ, "BP_HOST": host, "BP_PORT": str(fc_core.free_port())}
    ssh_s = int(env.get("BP_SSH_TIMEOUT") or 15000) / 1000
    try:
        p = fc_core.sh(["bp", "host", *(["--install"] if install else [])], Path.home(), check=False, env=env, timeout=timeout or (900 if install else ssh_s + 5))
    except FileNotFoundError:
        return 1, "", "bp is not on PATH: run compose setup"
    except subprocess.TimeoutExpired:
        return 4, "unreachable", f"error: bp host did not answer for {host} in time"
    lines = [l for l in (p.stdout + "\n" + p.stderr).splitlines() if l.strip()]
    reason = next((l[len("reason:"):].strip() for l in reversed(p.stderr.splitlines()) if l.startswith("reason:")), "")
    return p.returncode, reason, "\n".join(l for l in lines if not l.startswith("reason:"))


@contextlib.contextmanager
def quick_env(**knobs):
    """Set environment variables for the block, and put them back."""
    saved = {k: os.environ.get(k) for k in knobs}
    os.environ.update(knobs)
    try:
        yield
    finally:
        for k, v in saved.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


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
    (True, what was seen) when the title matches and the png is larger than 1000 bytes; (False, the browser's report) otherwise. `bp kill` always runs."""
    env = {**os.environ, "BP_HOST": host, "BP_PORT": str(fc_core.free_port())}
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    tmp = Path(tempfile.mkdtemp(prefix="compose-browser-"))
    shot, sel = tmp / "check.png", f"localhost:{port}"

    def bp(*args, timeout):
        try:
            return fc_core.sh(["bp", *args], Path.home(), check=False, env=env, timeout=timeout)
        except (OSError, subprocess.SubprocessError) as e:
            return subprocess.CompletedProcess(args, 1, "", f"bp {args[0]}: {e}")
    said = lambda p: "\n".join(s.strip() for s in (p.stdout, p.stderr) if s.strip())
    try:
        launched = bp("launch", f"http://localhost:{port}/", timeout=120)
        if launched.returncode:
            return False, said(launched)
        title = bp("eval", sel, "document.title", timeout=60)
        if title.returncode or title.stdout.strip().strip("\"'") != TITLE:
            return False, said(title) or f"the page title read {title.stdout.strip()!r}, not {TITLE!r}"
        taken = bp("shot", sel, str(shot), timeout=60)
        if taken.returncode:
            return False, said(taken)
        size = shot.stat().st_size if shot.exists() else 0
        if size <= 1000:
            return False, f"the screenshot is {size} bytes: the window painted nothing"
        return True, f"the browser loaded the page and took a {size} byte screenshot"
    finally:
        bp("kill", timeout=60)
        server.shutdown()
        server.server_close()
        shutil.rmtree(tmp, ignore_errors=True)


def failure(host, code, reason, text):
    """What to do about a `bp host` that failed, in the words of the design's table; bp's own text goes first."""
    user = host.split("@")[0] if "@" in host else (re.search(r"(?m)^user\s+(\S+)", text) or [None, None])[1] or os.environ.get("USER") or "the user ssh logs in as"
    advice = {
        "approval": "Open the link above to approve the login, then run the command again: compose browser " + host,
        "unreachable": SSH_ADVICE.format(host=host) + "\nThen run the command again: compose browser " + host,
        "no-desktop": f"At {host}'s own screen, log in as {user} (the user ssh lands in), leave it logged in and awake, then run the command again.",
        "no-chromium": f"{host} has no Playwright Chromium. To put one there: compose browser {host} --install",
    }.get(reason, f"Fix what is said above, then run the command again: compose browser {host}")
    return f"{text}\n{advice}"


def valid(name):
    return isinstance(name, str) and NAME.fullmatch(name) is not None


def cmd_browser(a):
    """`browser` shows the browser host and its state, then the list; `browser list` lists the Macs on the tailnet; `browser <machine>`
    checks and sets that machine up, proves it with a real headed browser and saves it; `browser off` removes the setting."""
    cfg = fc_config.read_config()
    host, machine = cfg.get("browser_host"), a.machine
    if machine == "list":
        print("\n".join(list_lines(host)))
    elif machine == "off":
        if host:
            del cfg["browser_host"]
            fc_config.write_config(cfg)
            print(f"no browser host: hand tests run on this Mac again (it was {host})")
        else:
            print("no browser host was set: hand tests run on this Mac")
    elif machine is None:
        if host and not valid(host):
            print(f"browser host: {host!r} in {fc_config.CONFIG_PATH} is not a usable machine name, so bp is not asked. "
                  "Replace it with `compose browser <machine>`, or remove it with `compose browser off`.")
        elif host:
            code, reason, text = host_state(host)
            print(f"browser host: {host}" + ("" if code == 0 else f" ({reason or 'error'})"))
            print(text)
        else:
            print("no browser host: hand tests run on this Mac. Set one: compose browser <machine>")
        print()
        print("\n".join(list_lines(host)))
    else:
        if not valid(machine):
            sys.exit(f"{machine!r} is not a machine name ssh would take as a host: use a name from `compose browser list`, a host name, or user@host")
        print(f"checking {machine} ...")
        code, reason, text = host_state(machine, install=a.install)
        if code:
            print(failure(machine, code, reason, text))
            sys.exit(1)
        print(text)
        print(f"opening a headed browser on {machine} for a few seconds ...")
        ok, seen = prove(machine)
        if not ok:
            print(f"{seen}\nA browser that starts but shows nothing is often a locked screen or a closed lid at {machine}: wake and unlock it, then run the command again: compose browser {machine}")
            sys.exit(1)
        print(seen)
        fc_config.write_config({**fc_config.read_config(), "browser_host": machine})
        print(f"{machine} is the browser host: hand tests now run there")


def doctor_line():
    """The doctor's line about the browser host, never a problem: 'browser host: none (optional)', 'browser host: air ok', or
    'browser host: air <reason> - optional', or '<value> invalid' for a stored name ssh would misread. bp host is killed after 5 seconds and leaves no approval connection waiting."""
    try:
        host = fc_config.read_config().get("browser_host")
    except (Exception, SystemExit):
        return "browser host: unknown (optional)"
    if not host:
        return "browser host: none (optional)"
    if not valid(host):  # a hand-edited value ssh would read as an option or two words: never passed to bp
        return f"browser host: {host} invalid - optional"
    try:
        with quick_env(BP_APPROVAL_WAIT="0", BP_SSH_TIMEOUT="5000"):
            code, reason, _ = host_state(host, timeout=5)
    except Exception:
        code, reason = 1, "error"
    return f"browser host: {host} ok" if code == 0 else f"browser host: {host} {reason or 'error'} - optional"
