"""The installs a checkout runs on: which git-ignored dependency directories are copied and which are made, and the files a generate step makes.
Imports only fc_core. fc_worktree.ready_checkout decides which of them each checkout gets."""
import shutil, sys
from pathlib import Path
import fc_core

DEV_SERVERS = ("vite", "vitest", "storybook", "@storybook")  # in a node_modules: a dev server that serves files to a browser

def serves_files(install):
    """True for a node_modules whose project runs a dev server (Vite, Vitest browser mode, Storybook). Vite resolves a symlink to
    its real path and refuses to serve a file outside the clone's root (server.fs.allow), so a dependency or setup file reached
    through a borrowed link fails in the browser with `Failed to fetch dynamically imported module`. Such an install is copied."""
    return install.name == "node_modules" and any((install / n).exists() for n in DEV_SERVERS)

CACHE_DIRS = (".vite", ".vite-temp", ".vitest", ".vitest-cache", ".cache")  # what a tool keeps inside a node_modules between runs

def clear_caches(wt):
    """Remove the tool caches inside each node_modules of the checkout `wt` that holds real files (an own or copied install), keeping the
    install. A cache keyed on a module's own text (Vitest's, Vite's) cannot see which files a glob import matches, so one left by another
    tree makes a check read that tree's result. A linked install is the main checkout's, shared: never touched. Call it whenever `wt` moves to a tree."""
    for d in fc_core.sh(["git", "ls-files", "--others", "--ignored", "--exclude-standard", "--directory"], wt, check=False).stdout.splitlines():
        if Path(d).name == "node_modules" and not (wt / d).is_symlink():
            for c in CACHE_DIRS:
                shutil.rmtree(wt / d / c, ignore_errors=True)

def copy_install(src, dst):
    """A copy-on-write copy of the install `src` at `dst` (clonefile on APFS, reflink on Linux, a plain copy elsewhere), so the
    clone holds real files and costs no disk where the filesystem can share blocks. A copy made from a source that has changed
    since (its mtime is the stamp inside the copy) is made again, which a link never needs."""
    if src.resolve() == dst.resolve():  # the copy removes dst first: onto itself it would delete the install it reads from
        return
    stamp = dst / ".compose-copied"
    if dst.is_dir() and not dst.is_symlink() and stamp.exists() and stamp.read_text() == str(src.stat().st_mtime_ns):
        return
    if dst.is_symlink():
        dst.unlink()
    shutil.rmtree(dst, ignore_errors=True)
    fast = ["cp", "-cR"] if sys.platform == "darwin" else ["cp", "-a", "--reflink=auto"]
    if fc_core.sh([*fast, str(src), str(dst)], ".", check=False).returncode:
        shutil.rmtree(dst, ignore_errors=True)
        fc_core.sh(["cp", "-R", str(src), str(dst)], ".")
    stamp.write_text(str(src.stat().st_mtime_ns))

def is_venv(path):
    """Whether `path` is a Python virtual environment: it holds a pyvenv.cfg."""
    return (Path(path) / "pyvenv.cfg").is_file()

def uv_venvs(repo, wt, deps):
    """The `.venv`s among `deps` (the main checkout's git-ignored installs) that a uv project keeps: a venv at `repo`, and a uv.lock beside
    it in `wt`. Such a venv is never shared between checkouts (see sync_venv); none when uv is not installed."""
    return [d for d in deps if Path(d).name == ".venv" and is_venv(repo / d) and (wt / Path(d).parent / "uv.lock").is_file() and shutil.which("uv")]

def sync_venv(wt, d):
    """Give the checkout `wt` its own venv at `d`, made from its own uv.lock (`uv sync --frozen`: packages come from uv's cache, so it is
    quick). A venv is not relocatable and not shareable: its scripts and activate name the venv's own path, and its editable install of the
    project names the checkout it was made in. A link to another checkout's venv ran that checkout's Python, and the first `uv run` in a
    borrower rewrote the editable install to name itself, so every other checkout imported the wrong code. A link from an earlier borrow goes first."""
    venv = wt / d
    if venv.is_symlink():
        venv.unlink()
    r = fc_core.sh(["uv", "sync", "--frozen", "--quiet"], venv.parent, check=False)
    if r.returncode:
        fc_core.say(f"warning: uv sync --frozen failed in {venv.parent}; `uv run` there makes the venv: {(r.stderr or r.stdout).strip()[-300:]}")

def generate(wt, cmd):
    """Run verify.json `generate` (for example `bun run db:generate`) in the checkout `wt`: it makes the git-ignored files a build or an e2e
    check reads that no install makes (a generated Prisma client, compiled schemas), which a fresh clone lacks. Its failure is said and does not
    stop the checkout: the check that needed the files fails with its own message."""
    r = fc_core.sh(cmd, wt, check=False)
    if r.returncode:
        fc_core.say(f"warning: generate `{cmd}` failed in {wt}: {fc_core.scrub((r.stderr or r.stdout).strip()[-300:])}")
