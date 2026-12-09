import os, re, shutil
from pathlib import Path
import fc_harness

# ---------- the terminal host ----------
# The fleet is visible and steerable inside a terminal host: herdr (the TUI, `herdr`), the Herdr app (herdr-core's `hc` runs
# the terminals, `herdr-app` draws the window), or Rex (`rex`). Each marks its terminals with its own variables; compose reads
# them once per call, so a test sets its own. Outside any host every command runs headless, as it does with COMPOSE_NO_HERDR.

HERDR, HC, REX = "herdr", "hc", "rex"
KINDS = (HERDR, HC, REX)
NAMES = {HERDR: "herdr", HC: "the Herdr app", REX: "Rex"}
SESSION_VARS = {HERDR: "HERDR_PANE_ID", HC: "HC_TERMINAL_ID", REX: "REX_BLOCK"}
def which(name):
    return shutil.which(name)

# The copy of the rex CLI that Rex.app keeps for its server (macOS): what REX_BIN_DIR names in a Rex terminal.
REX_BUNDLED = Path.home() / "Library/Application Support/com.superlogical.rex/RexServer/Versions/Current/Rex Server.app/Contents/MacOS/rex"

def rex_bin():
    """The rex CLI: in REX_BIN_DIR (Rex sets it in every terminal it opens), else on PATH, else the copy Rex.app keeps for its server,
    so a command run outside a Rex terminal (a panel of another host asking about a session in Rex) still reaches it. None when none has it."""
    d = os.environ.get("REX_BIN_DIR")
    if d and os.access(Path(d) / "rex", os.X_OK):
        return str(Path(d) / "rex")
    return which("rex") or (str(REX_BUNDLED) if os.access(REX_BUNDLED, os.X_OK) else None)

def kind_of(session):
    """The host a session id belongs to, told by its shape: Rex's `block:<id>`, herdr's `w1:p2`, else the Herdr app's terminal (`t7`).
    None for no id. For a session other than this one, whose variables cannot be read."""
    if not session:
        return None
    if session.startswith("block:"):
        return REX
    return HERDR if re.fullmatch(r"w\w+:p\w+", session) else HC

def kind():
    """Which host this session's terminal belongs to, or None (headless). `COMPOSE_NO_HERDR` makes every host headless;
    `COMPOSE_HOST=<kind>` names one for a test or a session whose variables were lost. herdr is checked first: a herdr pane
    inside the Herdr app or Rex is still steered through herdr."""
    if os.environ.get("COMPOSE_NO_HERDR"):
        return None
    if forced := os.environ.get("COMPOSE_HOST"):
        return forced if forced in KINDS else None
    if os.environ.get("HERDR_ENV") == "1" and os.environ.get("HERDR_SOCKET_PATH"):
        return HERDR
    if os.environ.get("HC_TERMINAL_ID") and os.environ.get("HC_TERMINAL_SOCKET") and which("hc"):
        return HC
    if os.environ.get("REX_BLOCK") and rex_bin():  # the block is the pane's identity (session_id); some Rex panes carry no REX_SESSION
        return REX
    return None

def inside():
    return kind() is not None

def name(k=None):
    """The host's name for a message: 'herdr', 'the Herdr app', 'Rex'; 'a terminal host' when none."""
    return NAMES.get(k or kind(), "a terminal host")

def session_id():
    """This session's identity in its host: the herdr pane, the hc terminal, or the Rex block it runs in. None headless.
    Each host keeps that id for the terminal's life, so a Claude session resumed in it is the same session."""
    k = kind()
    return (os.environ.get(SESSION_VARS[k]) or None) if k else None

def installed():
    """The hosts this machine has, in the order bare `compose` offers them: the Herdr app, herdr, Rex."""
    out = []
    if which("hc") and which("herdr-app"):
        out.append(HC)
    if which("herdr"):
        out.append(HERDR)
    if rex_bin():
        out.append(REX)
    return out

# ---------- a project's space under the space it was started from ----------
# herdr groups a project's worktree space under the repo's space. The Herdr app and Rex have flat lists, so compose names the
# project's space `<parent> › <slug>` and puts it right after its parent and the parent's other projects, which reads as the
# same tree.

SPACE_SEP = " › "

def space_root(name):
    """The top of a space's tree: a project's space names its parent first (`dtt › recommender` -> `dtt`)."""
    return (name or "").split(SPACE_SEP)[0]

def space_name(parent, slug):
    """The name a project's space gets under `parent` (a space's name, or None: the plain slug)."""
    return f"{space_root(parent)}{SPACE_SEP}{slug}" if parent and space_root(parent) != slug else slug

def agent_name(slug, tid):
    """herdr agent names: [a-z][a-z0-9_-]{0,31}, unique among live agents. `<slug>-<id>`, slug trimmed to fit."""
    s = re.sub(r"[^a-z0-9_-]+", "-", slug.lower()).strip("-")
    if not re.match(r"[a-z]", s):
        s = "fc-" + s
    return f"{s[:32 - len(tid) - 1]}-{tid}"

def agent_id(slug, name):
    """The id `agent_name(slug, id)` built `name` from, else None: a cut name no longer starts with the whole slug.
    The shortest id wins: `clean-recut-branche-orchestrator` is `orchestrator`, not `recut-branche-orchestrator` on a 5-character cut."""
    return next((name[i + 1:] for i in range(len(name) - 1, -1, -1) if name[i] == "-" and agent_name(slug, name[i + 1:]) == name), None)

def is_space_of(name, slug):
    """Whether a space named `name` is the project `slug`'s: the plain slug, or the slug under a parent."""
    return bool(name) and (name == slug or name.endswith(SPACE_SEP + slug))

def after_group(names, parent):
    """The index (0-based, in `names`) of the last space of `parent`'s tree: the parent or its last project; None when absent."""
    root = space_root(parent)
    hits = [i for i, n in enumerate(names) if n == root or (n or "").startswith(root + SPACE_SEP)]
    return hits[-1] if hits else None

SHELL_GUARD = (("DISABLE_AUTO_UPDATE", "true"), ("DISABLE_UPDATE_PROMPT", "true"))
# A host starts a teammate by typing its command into a new shell (herdr) or runs it under the login shell (hc, rex), so a
# prompt that shell asks first swallows the command. oh-my-zsh's update prompt is the known one; both variables are its
# old-style switches (an explicit `zstyle ':omz:update' mode` in the user's files outranks them: fc_herdr.shell_startup_check).

def pane_env():
    """The variables a new pane gets from the caller, as {name: value}: SHELL_GUARD, then the caller's COMPOSE_CONFIG and HOME (a scratch
    config stays scratch in the CLI, agent, or teammate that pane runs), each harness row's home variable when set (the pane's harness
    must use the home compose wrote hooks, trust and skills into, and its sign-in), and PATH (compose decides a harness is installed by
    its own PATH, so the pane must run with that PATH)."""
    out = dict(SHELL_GUARD)
    homes = [h for k in fc_harness.rows() if (h := fc_harness.HARNESSES[k].get("home_env")) and os.environ.get(h)]
    out.update({k: os.environ[k] for k in ("COMPOSE_CONFIG", "HOME", *homes, "PATH") if os.environ.get(k)})
    return out

def with_env(env, argv):
    """`argv` run with `env` set, for a host that passes no environment of its own to a new terminal (hc, rex): `env K=V ... argv`."""
    return ["env", *(f"{k}={v}" for k, v in env.items()), *argv] if env else list(argv)
