import json, os, re, subprocess, sys, time
from pathlib import Path
import fc_core, fc_host

# ---------- Rex (superlogical.com/rex): a session per project, a window per tab, a block per pane ----------
# A compose agent is a terminal block whose label starts with its name (`<name> · <title> · <state>`): Rex names nothing itself,
# and every block id is unique across sessions, so a block id reaches its block in any command. Status is what the program
# reports over OSC 7501 (`block call program_status`), which Claude Code, pi and Codex do. Text is pasted with `rex send` and
# submitted with Enter, as a person would. Every call is best-effort, like fc_herdr's.

SEP = " · "
NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}")
STATUS = {"idle": "idle", "working": "working", "done": "done", "blocked": "blocked", "error": "blocked"}
TEAMMATE_RULE = (" You run in a tab of the project's Rex session, which compose names after the project and finds by that name: "
                 "never rename the Rex session, even when a hook or a guide asks you to name it after your task.")
GUARD_EVERY = 5  # seconds between two looks at whether a teammate renamed a project's session (see restore_names)
WATCHED = {}  # slug -> project worktree: the projects this process works in, whose session compose keeps named
_guard = {"at": None, "busy": False}
SHELL_FLAVOR = "com.superlogical.terminal.shell"
DETACHED_SIZE = {"columns": 200, "rows": 50}  # a detached block has no window to take its size from; placing it resizes it
PROMPT_START_WAIT = 5  # seconds a prompt gets to show as a turn (working or blocked) before it counts as stalled, as herdr's own gate

def _json(p):
    try:
        return json.loads(p.stdout.strip() or "{}")
    except json.JSONDecodeError:
        return {}

PLAIN = {"send", "send-key", "kill", "focus", "do"}  # the commands that answer no JSON; `block`/`window` subcommands that act are plain too

HERE_VARS = ("REX_SESSION", "REX_BLOCK")

def cli_env():
    """The environment every `rex` call runs with: this terminal's own, without REX_SESSION and REX_BLOCK. Rex scopes `-b BLOCK` (and
    `capture`, `send`, `block rename|inspect|close`) to REX_SESSION when it is set, so from the manager's terminal a block in the
    project's session would be "not found"; without them a block id reaches its block in any session. REX_SERVER stays: it names
    the server this terminal belongs to. A command that needs a session names it with `-s`."""
    return {k: v for k, v in os.environ.items() if k not in HERE_VARS}

MISSED = [0]  # `rex` calls that failed or timed out in this process: a listing emptied by one proves nothing about who is live (#612)

def rex_err(*args, timeout=60, text=False):
    """One `rex` call: (result, None), or (None, error) when Rex refused (exit 3: the target is not there) or did not answer.
    The commands that list or inspect answer JSON; `text` for `capture`; the ones that act answer nothing (result {})."""
    exe = fc_host.rex_bin()
    if not exe:
        return None, "rex is not installed"
    restore_names()
    args = list(map(str, args))
    plain = text or args[0] in PLAIN or (args[0] in ("block", "window") and len(args) > 1 and args[1] in ("rename", "close", "focus")) \
        or args[:2] in (["session", "move"], ["session", "rename"])
    raw = args[:2] in (["block", "call"], ["api", "call"])  # answer JSON by themselves and take no --json
    cut = args.index("--") if "--" in args else len(args)  # --json goes before the program's own arguments
    argv = args if plain or raw else [*args[:cut], "--json", *args[cut:]]
    try:
        p = subprocess.run([exe, *argv], capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL, env=cli_env())
    except (OSError, subprocess.TimeoutExpired) as e:
        MISSED[0] += 1
        return None, f"rex {' '.join(args[:1])}: {e}"
    if p.returncode:
        MISSED[0] += p.returncode != 3
        return None, "not_found" if p.returncode == 3 else p.stderr.strip()[-200:] or "error"
    return (p.stdout if text else {} if plain else _json(p)), None

def rex(*args, timeout=60):
    return rex_err(*args, timeout=timeout)[0]

def api(method, session, args):
    """One call of the server's API in `session` (the CLI has no command for detached blocks): (result, error)."""
    return rex_err("api", "call", "-s", session, method, json.dumps(args), timeout=90)

def sessions():
    return (rex("ls") or {}).get("sessions") or []

def blocks(session):
    """The session's terminal blocks: block_id, label, window_id."""
    return [b for b in (rex("block", "ls", "-s", session) or {}).get("blocks") or [] if (b.get("flavor") or "").startswith("com.superlogical.terminal")]

BROWSER = "hand test on "  # the last part of a block's label while a hand-test browser of its agent is open on the browser host

def split_browser(label):
    """(the label without its hand-test mark, the browser host the mark names or None). Every reader of a label takes the mark off
    first, so `shell · hand test on air` names no agent and `manager: shop · hand test on air` still lists one project."""
    label = label or ""
    if (i := label.rfind(SEP + BROWSER)) >= 0:
        return label[:i], label[i + len(SEP + BROWSER):]
    return ("", label[len(BROWSER):]) if label.startswith(BROWSER) else (label, None)

def with_browser(label, host):
    return SEP.join(x for x in (label, BROWSER + host if host else "") if x)

def show_browser(pane, host):
    """Mark the block's label ` · hand test on <host>` while a hand-test browser of its agent is open there; None takes the mark off."""
    _, b = find(pane)
    if b:
        rex("block", "rename", b["block_id"], with_browser(split_browser(b.get("label"))[0], host) or "shell")

def name_of(label):
    """The agent name a block label carries (`<name> · ...`, as compose labels every block it starts), else None: a plain `shell`
    or a label the person gave carries no separator."""
    label = split_browser(label)[0]
    head = label.split(SEP)[0]
    return head if SEP in label and NAME.fullmatch(head) else None

def state(block):
    """The program's own state word in `block` (idle, working, done, blocked, error), None when nothing reported."""
    got = rex("block", "call", "-b", block, "program_status")
    recs = (got or {}).get("records") or []
    root = next((r for r in recs if not r.get("id")), recs[0] if recs else {})
    return root.get("state")

def status(block):
    """The program's reported status in `block`, in compose's words; None when nothing reported."""
    return STATUS.get(state(block))

def agents():
    """Every labelled block as a compose agent record, over every session: name, pane_id (the block), workspace_id (the session),
    tab_id (the window), agent_status. None when Rex did not answer."""
    listed = rex("ls")
    if listed is None:
        return None
    out = []
    for s in listed.get("sessions") or []:
        for b in blocks(s["session_id"]):
            if name := name_of(b.get("label")):
                out.append({"name": name, "pane_id": b["block_id"], "workspace_id": s["session_id"], "tab_id": b.get("window_id"), "agent_status": status(b["block_id"]),
                            "background": detached(b)})
    return out

def detached(block):
    """Whether the block runs in no window, so Rex draws nothing for it (a background agent, see start)."""
    return (block.get("placement") or "placed") != "placed"

def find(ref):
    """The block of agent `ref` (a name, else a block id): (session, block record) or (None, None)."""
    for s in sessions():
        for b in blocks(s["session_id"]):
            if b["block_id"] == ref or name_of(b.get("label")) == ref:
                return s["session_id"], b
    return None, None

def agent(ref):
    s, b = find(ref)
    if not b:
        return None
    proc = rex("block", "call", "-b", b["block_id"], "process") or {}
    fg = proc.get("foreground") or proc.get("child") or {}
    return {"name": name_of(b.get("label")), "pane_id": b["block_id"], "workspace_id": s, "tab_id": b.get("window_id"), "agent_status": status(b["block_id"]),
            "background": detached(b), "pids": [fg["pid"]] if fg.get("pid") else [], "cwd": fg.get("cwd"), "label": b.get("label")}

def _block(ref):
    _, b = find(ref)
    return b["block_id"] if b else None

def starts_turn(block):
    """Whether the block's program shows a turn (working or blocked) within PROMPT_START_WAIT seconds."""
    for _ in range(PROMPT_START_WAIT * 2):
        if status(block) in ("working", "blocked"):
            return True
        time.sleep(0.5)
    return False

def prompt(name, text, wait=False, timeout=None, force=False, confirm=False):
    """Paste `text` into the agent's block and press Enter. (result, None) once submitted (and, with `wait`, once the turn it started
    ended), else (None, err): agent_blocked (a dialog is up; `force` types over it), agent_not_found, agent_prompt_stalled (no turn started
    within PROMPT_START_WAIT; with `confirm`, not after a second Enter either: the box kept the text unsent), timeout. A program in state
    `error` (a turn that ended on an API error) asks for a message, so it takes one. `confirm` checks the turn on a program that reports a state."""
    block = _block(name)
    if not block:
        return None, "agent_not_found"
    st = state(block)
    if st == "blocked" and not force:
        return None, "agent_blocked"
    if rex_err("send", "-b", block, text)[1] or rex_err("send-key", "-b", block, "enter")[1]:
        return None, "send_failed"
    if not (wait or confirm and st):
        return {"block": block}, None
    end, seen = time.time() + (timeout or 180), starts_turn(block)
    if not seen and confirm and rex_err("send-key", "-b", block, "enter")[1] is None:  # a box that kept the text without submitting: Enter once more
        seen = starts_turn(block)
    if not seen:
        return {"block": block}, "agent_prompt_stalled"
    return {"block": block}, wait_block(block, end) if wait else None

def wait_block(block, end):
    """None once the block's program is idle, done or blocked, else "timeout" at `end`."""
    while time.time() < end:
        if status(block) in ("idle", "done", "blocked"):
            return None
        time.sleep(2)
    return "timeout"

def send_keys(name, *keys):
    block = _block(name)
    return bool(block) and rex_err("send-key", "-b", block, *keys)[1] is None

def read(ref, lines=12, source="recent-unwrapped", fmt="text"):
    """The block's last `lines` lines (its screen and scrollback), plain text; "" when it cannot be read."""
    block = _block(ref)
    if not block:
        return ""
    out, _ = rex_err("capture", "-b", block, "--trim", *(["--unwrap"] if source != "visible" else []), text=True)
    rows = (out or "").rstrip("\n").split("\n")
    return "\n".join(rows[-(40 if source == "visible" else lines):])

def wait(name, timeout=None, until=None):
    block = _block(name)
    if not block:
        return "agent_not_found"
    end = time.time() + (timeout or 180)
    if until:
        while time.time() < end:
            if status(block) == until:
                return None
            time.sleep(2)
        return "timeout"
    return wait_block(block, end)

# ---------- sessions and windows ----------

def space_file(slug, wt):
    return Path(wt) / ".compose" / slug / "results" / "rex.json"

def remember(slug, wt, session, label, made=False):
    """Keep the project's session id with the project; `made` when compose created the session for it (only such a session is named
    back or killed: one found by its label may be the session the managers of other projects live in)."""
    f = space_file(slug, wt)
    if not f.parent.parent.is_dir():  # no project there (yet): nothing to keep it with
        return
    try:
        f.parent.mkdir(exist_ok=True)
        fc_core.atomic_write(f, json.dumps({"session": session, "label": label, "made": made}))
    except OSError:
        pass

def kept_session(slug, wt):
    """What compose keeps of the project's session in results/rex.json: {"session": id, "label": name, "made": bool}, {} when nothing."""
    try:
        return json.loads(space_file(slug, wt).read_text())
    except (OSError, ValueError):
        return {}

def watch_space(slug, wt):
    """Count the project as one this process works in: from now on restore_names keeps its session named."""
    WATCHED[slug] = wt

def restore_names():
    """Name each watched project's session back when a teammate renamed it. Every `rex` call makes it, so any compose call that starts,
    polls or watches work in a project undoes a rename within GUARD_EVERY seconds, with no process of its own. A session that Rex does
    not answer for, or that has no label, is left alone."""
    if _guard["busy"] or not WATCHED or (_guard["at"] is not None and time.monotonic() - _guard["at"] < GUARD_EVERY):
        return
    _guard["busy"], _guard["at"] = True, time.monotonic()  # busy: the calls made here do not start another look
    try:
        for slug, wt in list(WATCHED.items()):
            kept = kept_session(slug, wt)
            if not kept.get("session") or not kept.get("label") or not kept.get("made"):
                continue
            label = (rex("session", "inspect", kept["session"]) or {}).get("label")
            if label and not fc_host.is_space_of(label, slug):
                rex("session", "rename", kept["session"], kept["label"])
    finally:
        _guard["busy"] = False

def in_repo(session, wt):
    """Whether a block of the session runs in the repo of the project worktree `wt`: a label is no proof, since a project of another
    repo may bear the same slug, and a session that says nothing of where its blocks run is not taken (#554)."""
    for b in blocks(session):
        proc = rex("block", "call", "-b", b["block_id"], "process") or {}
        if cwd := (proc.get("foreground") or proc.get("child") or {}).get("cwd"):
            if fc_core.same_repo(cwd, wt):
                return True
    return False

def find_space(slug, wt):
    """The project's session: the one compose made for it (its id kept in results/rex.json), else one labelled for the project whose
    blocks run in the project's repo (a project of another repo may have the same slug).
    A Claude Code session started in a Rex terminal is told by Rex's SessionStart hook to name its session after its task, so a
    teammate renames the project's session (`shop-architect`); compose finds it by its id and names it back, here and on every
    later `rex` call of the process (restore_names)."""
    watch_space(slug, wt)
    listed = sessions()
    kept = kept_session(slug, wt)
    if s := next((s for s in listed if kept.get("session") and s["session_id"] == kept["session"]), None):
        if kept.get("made") and not fc_host.is_space_of(s.get("label"), slug) and kept.get("label"):
            rex("session", "rename", s["session_id"], kept["label"])
        return s["session_id"]
    if s := next((s for s in listed if fc_host.is_space_of(s.get("label"), slug) and in_repo(s["session_id"], wt)), None):
        remember(slug, wt, s["session_id"], s["label"])
        return s["session_id"]
    return None

def my_session():
    """The Rex session this terminal runs in: REX_SESSION when the pane has it, else the session its REX_BLOCK belongs to (some panes
    carry only the block). None when neither says; the project's session then gets its plain name, not one under this session's."""
    if here := os.environ.get("REX_SESSION"):
        return here
    if block := os.environ.get("REX_BLOCK"):
        return (rex("block", "inspect", block) or {}).get("session_id")
    return None

def space(slug, wt):
    """The project's session, made when none is the project's: its terminals in the project worktree, its first window `shell`. Rex lists
    sessions flat, so it is labelled `<parent> › <slug>` after the session this one runs in (my_session) and moved right after that
    session's tree (fc_host.space_name), as herdr groups a worktree space under its repo's."""
    if found := find_space(slug, wt):
        return found
    listed, me = sessions(), my_session()
    parent = next((s for s in listed if me and me in (s.get("session_id"), s.get("label"))), None)
    label = fc_host.space_name((parent or {}).get("label"), slug)
    made = rex("new", label, "-c", str(wt), "--window", "shell", "--", *shell_tab())
    if new := (made or {}).get("session_id"):
        remember(slug, wt, new, label, made=True)
    if new and parent and (at := fc_host.after_group([s.get("label") for s in listed], parent.get("label"))) is not None:
        rex("session", "move", new, "--after", listed[at]["session_id"])
    return new

def shell_tab():
    """The program of the project's `shell` tab: the person's login shell with fc_host.SHELL_GUARD, so it opens at a prompt and not at
    oh-my-zsh's update question (a plain `rex new` starts the shell with the server's environment, which has no guard)."""
    return fc_host.with_env(dict(fc_host.SHELL_GUARD), [os.environ.get("SHELL") or "/bin/sh", "-l"])

def tabs(space):
    return {w.get("label"): {"tab_id": w.get("window_id"), "label": w.get("label")} for w in (rex("window", "ls", "-s", space) or {}).get("windows") or []}

def start(space, label, cwd, env, name, argv, join=False, title=None, background=False, labels=None):
    """Start `argv` in `cwd` with `env` as a block labelled `<name> · <title>`: split into the window labelled `label` when `join` and it
    exists (the implementers'), else in a new window named `label`. {"tab": window id, "pane": block id}. Raises RuntimeError when Rex refused.
    With `background` the block is detached: it runs in the session, answers capture, send and block calls, and sits in no window, so
    Rex draws nothing for it until show() places it ({"tab": None}). `labels` are the Herdr app's panel labels; Rex has none."""
    if not space:
        raise RuntimeError("rex: no session for the project")
    shown = SEP.join((name, title or label))
    if background:
        got, err = api("session.new_block", space, {"flavor": SHELL_FLAVOR, "label": shown, "options": {
            "command": fc_host.with_env({**fc_host.pane_env(), **env}, argv), "cwd": str(cwd), "size": DETACHED_SIZE}})
        if err or not (got or {}).get("block_id"):
            raise RuntimeError(f"rex session.new_block: {err or 'no block'}")
        return {"tab": None, "pane": got["block_id"]}
    cmd = ["--focus=false", "-c", str(cwd), "--", *fc_host.with_env({**fc_host.pane_env(), **env}, argv)]
    tab = tabs(space).get(label, {}).get("tab_id") if join else None
    if tab:
        anchors = [b["block_id"] for b in blocks(space) if b.get("window_id") == tab]
        direction = "right" if len(anchors) % 2 else "below"
        got, err = rex_err("split", "-s", space, "-b", anchors[-1], "--split", direction, "--label", shown, *cmd, timeout=90)
    else:
        got, err = rex_err("window", "new", "-s", space, label, *cmd, timeout=90)
    ids = (got or {}).get("block_ids") or []
    if err or not ids:
        raise RuntimeError(f"rex {'split' if tab else 'window new'}: {err or 'no block'}")
    if not tab:
        tab = got.get("window_id")
        rex("block", "rename", ids[0], shown)
    return {"tab": tab, "pane": ids[0]}

def show(pane):
    """Give a background block a window of its own in its session, named after its agent; the window id, or None when it is gone or
    Rex refused. Rex places a detached block only beside a placed one, so a placeholder opens the window and closes once it is in."""
    s, b = find(pane)
    if not b:
        return None
    if not detached(b):
        return b.get("window_id")
    got, err = rex_err("window", "new", "-s", s, name_of(b.get("label")) or "agent", "--focus=false", "--", "/bin/sleep", "60", timeout=90)
    ids = (got or {}).get("block_ids") or []
    if err or not ids:
        return None
    _, err = api("session.move_block", s, {"block_id": b["block_id"], "anchor_block_id": ids[0]})
    rex("block", "close", ids[0])
    return None if err else got.get("window_id")

def hide(pane):
    """Take the block out of its window, still running: the background again. Its window closes when it held only this block."""
    s, b = find(pane)
    if b:
        api("session.detach_block", s, {"block_id": b["block_id"]})

def pane_label(pane, title=None, state=None, tokens=None, clear=None):
    """The block's label: `<name> · <title> · <state> · <tokens>`, each part kept from the last label when not given now."""
    _, b = find(pane)
    if not b:
        return
    label, browser = split_browser(b.get("label"))
    parts = label.split(SEP)
    name = parts[0] if parts and NAME.fullmatch(parts[0]) else None
    old = {"title": parts[1] if len(parts) > 1 else "", "state": parts[2] if len(parts) > 2 else "", "tokens": SEP.join(parts[3:])}
    if title and name and title.startswith(name + ": "):  # crew start titles a pane `<name>: <title>` for herdr; the label carries the name already
        title = title[len(name) + 2:]
    new = {"title": old["title"] if title is None else title, "state": old["state"] if state is None else state,
           "tokens": old["tokens"] if tokens is None else " ".join(f"{k}={v}" for k, v in tokens.items())}
    rex("block", "rename", pane, with_browser(SEP.join(x for x in (name, new["title"], new["state"], new["tokens"]) if x), browser))

def close_pane(pane):
    rex("block", "close", pane)

def close_tab(tab):
    rex("window", "close", tab)

def tab_gone(tab):
    return rex_err("window", "inspect", tab)[1] == "not_found"

def close_space(space):
    rex("kill", space)

def kept_windows(slug, space):
    """The windows of the session no clean of `slug` closes: those holding a manager pane, the block this process runs in, or an agent
    of another project."""
    me = os.environ.get("REX_BLOCK")
    return {b.get("window_id") for b in blocks(space) if b["block_id"] == me or (lab := split_browser(b.get("label"))[0]) == MANAGER or lab.startswith(MANAGER + ": ")
            or ((n := name_of(lab)) and not fc_host.agent_id(slug, n))}

def project_tabs(slug, wt, space):
    """The project's windows in its session, less kept_windows: all of them in a session compose made for it, else only those that
    hold one of its agents (any other session holds other projects' work too)."""
    kept = kept_session(slug, wt)
    made = bool(kept.get("made")) and kept.get("session") == space
    mine = {b.get("window_id") for b in blocks(space) if (n := name_of(b.get("label"))) and fc_host.agent_id(slug, n)}
    held = kept_windows(slug, space)
    return [t for t in tabs(space).values() if (made or t["tab_id"] in mine) and t["tab_id"] not in held]

def space_is(space, slug):
    """Whether a clean may kill the session for the project: compose made it for the project (results/rex.json), it still bears the
    project's name, it is not the session this process runs in, and it holds nothing of anyone else (kept_windows)."""
    kept = kept_session(slug, WATCHED.get(slug) or "")
    return bool(kept.get("made") and kept.get("session") == space and not kept_windows(slug, space) and my_session() != space
                and fc_host.is_space_of((rex("session", "inspect", space) or {}).get("label"), slug))

APP_SHOW_WAIT = 20  # seconds Rex.app gets to show a session: long enough to answer macOS's one-time question about it

def app_show(session):
    """Ask Rex.app itself, through its AppleScript `show`, to come forward on the session: it needs no Remote Control, only
    macOS's one-time permission for the calling app to control Rex. None when done, else why not."""
    if sys.platform != "darwin":
        return "Rex.app is scripted on macOS only"
    if not re.fullmatch(r"[\w:.-]+", session or ""):
        return f"not a Rex session id: {session!r}"
    try:
        p = subprocess.run(["osascript", "-e", f'tell application "Rex" to show (first session whose id ends with "{session}")'],
                           capture_output=True, text=True, timeout=APP_SHOW_WAIT, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:  # macOS holds the request while its question is on screen
        return "macOS is asking whether this app may control Rex: answer Allow on that question, once"
    except OSError as e:
        return f"osascript: {e}"
    if p.returncode == 0:
        return None
    if "-1743" in p.stderr or "not authorized" in p.stderr.lower():
        return "macOS does not let this app control Rex: turn it on in System Settings, Privacy & Security, Automation"
    return p.stderr.strip()[-200:] or "osascript failed"

def focus(space=None, tab=None, pane=None):
    """Focus the tab and pane in the session, and ask Rex.app to show the session. None when done; else a line saying the app did
    not switch. The app takes client actions only with Remote Control on, a setting that is the person's to change, so without it
    the app is asked through its own AppleScript `show` (macOS), which also brings it forward."""
    if tab:
        rex("focus", *(["-s", space] if space else []), tab)
    if pane:
        rex("block", "focus", pane)
    if space:
        _, err = rex_err("do", "session.select", f"session_id={space}")  # the app shows it, when one client is connected and lets the CLI drive it
        if err and (why := app_show(space)) is not None:
            shown = (rex("session", "inspect", space) or {}).get("label") or space
            return f"Rex.app did not switch to it: pick the session '{shown}' in its sidebar. To let it switch, either works: {why}; or {err.removeprefix('Error: ').rstrip('.')}"
    return None

def live(pane):
    return rex_err("block", "inspect", pane)[1] is None

def pane_pids(pane):
    return (agent(pane) or {}).get("pids") or []

MANAGER = "manager"

def manager_label(pane):
    """The block's label when it is compose's manager label, "" when the block has none or a label of its own."""
    _, b = find(pane)
    label = split_browser((b or {}).get("label"))[0]
    return label if label == MANAGER or label.startswith(MANAGER + ": ") else ""

def set_manager_label(pane, text):
    _, b = find(pane)
    rex("block", "rename", pane, with_browser(text or "", split_browser((b or {}).get("label"))[1]) or "shell")

def manager_panes():
    out = {}
    for s in sessions():
        for b in blocks(s["session_id"]):
            if (label := split_browser(b.get("label"))[0]) == MANAGER or label.startswith(MANAGER + ": "):
                out[b["block_id"]] = label
    return out

def attach():
    """Bare `compose` on a terminal outside any host, with Rex installed: open it and say what to do there."""
    if sys.platform == "darwin":
        subprocess.run(["open", "-a", "Rex"], check=False, capture_output=True)
    print("open Rex, run claude in a tab and type /compose", flush=True)
