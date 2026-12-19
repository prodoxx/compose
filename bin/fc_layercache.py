"""What a rebuild of the review layers asks git, kept so it asks once: every commit's facts read in one call (`prime`), and each built
layer remembered by what it was built from (`layer_key`), so a layer whose inputs did not change is the same commits again and a
rebuild costs the layers that changed, not every task commit in the stack (#584)."""
import hashlib, json
from pathlib import Path
import fc_core

CACHE_VERSION = 1  # bump it when what a layer is built from changes in a way the key does not see
_info = {}  # full commit hash -> its facts (see prime); a commit never changes, so these are kept for the process
FIELDS = "%x01%H%x1f%an <%ae> %aI%x1f%cn%x1f%ce%x1f%cI%x1f%B%x02"

def prime(repo, *spec):
    """Read the facts of every non-merge commit that `spec` (git log arguments, such as `^base`, `trunk`) names, with one git call:
    {"who": author, "committer": (name, email, date), "message", "files", "numstat": [(added, deleted, file)], "deleted": {files}}.
    A commit it did not read has none, and its callers ask git for it."""
    p = fc_core.sh(["git", "log", "--no-merges", "--no-renames", "--numstat", "--summary", f"--format={FIELDS}", *spec], repo, check=False)
    for chunk in (p.stdout if p.returncode == 0 else "").split("\x01")[1:]:
        head, _, diff = chunk.partition("\x02")
        c, who, cn, ce, ci, body = head.split("\x1f", 5)
        stat = [tuple(l.split("\t", 2)) for l in diff.splitlines() if l.count("\t") == 2]
        _info[c] = {"who": who, "committer": (cn, ce, ci), "message": body.strip(), "files": [f for _, _, f in stat], "numstat": stat,
                    "deleted": {l.split(" ", 4)[4] for l in diff.splitlines() if l.startswith(" delete mode ")}}

def info(c):
    """The facts `prime` read for commit `c`, or None."""
    return _info.get(c)

def segments(repo, trunk, chain, tips):
    """[the commits each branch of `chain` adds over the one before it (the trunk for the first), oldest first] from one git call, as
    `rev-list --reverse --no-merges prev..b` would say for each; None when they are not one line of single-parent commits that `prime`
    read, and the caller asks git for each branch. `tips`: {branch: its tip}."""
    if not chain or any(b not in tips for b in chain):
        return None
    rows = [l.split() for l in fc_core.sh(["git", "rev-list", "--parents", f"^{trunk}", tips[chain[-1]]], repo, check=False).stdout.splitlines()]
    line = [r[0] for r in reversed(rows)]
    at = {c: i for i, c in enumerate(line)}
    cuts = [-1] + [at.get(tips[b], -2) for b in chain]
    if any(len(r) != 2 for r in rows) or any(a > b for a, b in zip(cuts, cuts[1:])) or not all(c in _info for c in line):
        return None
    return [line[a + 1:b + 1] for a, b in zip(cuts, cuts[1:])]

def heads(repo, branches):
    """{branch: its tip} for the local `branches` that exist, from one git call."""
    if not branches:
        return {}
    out = fc_core.sh(["git", "for-each-ref", "--format=%(refname:lstrip=2) %(objectname)", *(f"refs/heads/{b}" for b in branches)], repo, check=False).stdout
    held = dict(l.rsplit(" ", 1) for l in out.splitlines() if " " in l)
    return {b: held[b] for b in branches if b in held}

def layer_key(prev, sources, proj, conv, rules):
    """What a layer is built from: the tip below it, the commits of each unit it holds, and what turns those commits into its own (the
    messages `compose reword` chose, the repo's commit convention, `rules`: the digest of the code that builds a layer). The same key
    is the same commits, hash for hash: a pick keeps its commit's author and committer, so only these inputs reach its hash."""
    f = Path(proj) / "rewords.json"
    return hashlib.sha1(json.dumps([CACHE_VERSION, prev, sources, f.read_text() if f.exists() else "", conv, rules]).encode()).hexdigest()

def digest():
    """A digest of the code that builds a layer (these modules' source): a layer another version of compose built is never reused."""
    here = Path(__file__).resolve().parent
    return hashlib.sha1(b"\0".join((here / f"{m}.py").read_bytes() for m in ("fc_layers", "fc_layergroup", "fc_layerapply", "fc_layercache", "fc_message"))).hexdigest()

def load(proj):
    """{layer_key: {"tip", "units", "said"}} of the layers the last build made."""
    f = Path(proj) / "layer-cache.json"
    try:
        return json.loads(f.read_text())
    except (OSError, ValueError):
        return {}

def save(proj, entries):
    if Path(proj).is_dir():
        fc_core.atomic_write(Path(proj) / "layer-cache.json", json.dumps(entries, indent=1))

def alive(repo, entry):
    """Whether every commit the entry names is still in the repository (a layer nobody points at can be collected)."""
    commits = [entry["tip"], *(c for u in entry["units"] for c in u)]
    return fc_core.sh(["git", "rev-list", "--no-walk", "--count", *commits], repo, check=False).returncode == 0
