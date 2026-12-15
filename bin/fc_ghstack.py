"""What GitHub holds for a stack: the text of each layer's PR, the order its PRs are stacked in, and the base of each."""
import json, subprocess
from pathlib import Path
import fc_core, fc_prrisk


def gh_pr_text(wt, b):
    """The title and body of the PR on branch b, or None when it has none."""
    v = subprocess.run(["gh", "pr", "view", b, "--json", "title,body"], cwd=wt, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    return json.loads(v.stdout) if v.returncode == 0 else None

def write_pr_text(proj, wt, b, before, title, body):
    """Write a layer's generated title and body on its PR only when the CLI owns the text: the PR was just created (before is None),
    or its text still equals what the CLI wrote last time (recorded in pr_text.json). A person's or reviewer's edit, and any PR
    from before the record existed, keeps its text; the whole text is regenerated or none of it."""
    rec_file = Path(proj) / "pr_text.json"
    rec = json.loads(rec_file.read_text()) if rec_file.exists() else {}
    last = rec.get(b)
    if before is not None and not (last and (before["title"], before["body"].strip()) == (last["title"], last["body"].strip())):
        return False
    r = subprocess.run(["gh", "pr", "edit", b, "--title", title, "--body", body], cwd=wt, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if r.returncode == 0:
        fc_core.atomic_write(rec_file, json.dumps({**rec, b: {"title": title, "body": body}}, indent=2))
    return r.returncode == 0

def write_risk(wt, b, before, risk):
    """Set the Risk Assessment of the PR on branch b, whose text a person or a reviewer owns now (write_pr_text left it), to `risk` and
    nothing else of its body: the level is compose's, and the layer changed since the one that stands there. True when the PR was edited."""
    body = fc_prrisk.with_risk(before["body"], risk)
    if body == before["body"]:
        return False
    return subprocess.run(["gh", "pr", "edit", b, "--body", body], cwd=wt, capture_output=True, text=True, stdin=subprocess.DEVNULL).returncode == 0

def pr_fields(wt, b, fields):
    """The `fields` of the PR on branch b, or None when it has none."""
    v = subprocess.run(["gh", "pr", "view", b, "--json", fields], cwd=wt, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    return json.loads(v.stdout) if v.returncode == 0 else None

def tracked(wt, branches):
    """The ones of `branches` that gh stack may hold in a stack on this machine, read from its state files (the repository's, and this worktree's
    from before version 0.2): asking `gh stack view` about each task branch of a long chain takes minutes (#584). All of them when there is no file."""
    c = fc_core.checkout(wt)
    files = [f for f in {c.common / "gh-stack", c.git_dir / "gh-stack"} if f.is_file()] if c else []
    text = "".join(f.read_text() for f in files)
    return [b for b in branches if not files or json.dumps(b) in text]

def held_stacks(wt, numbers):
    """The stacks GitHub holds that contain one of the PRs `numbers`, as its API gives them ({"number", "pull_requests"}); none when it cannot say."""
    out, seen = [], set()
    for n in numbers:
        if n in seen:
            continue
        p = subprocess.run(["gh", "api", f"repos/{{owner}}/{{repo}}/stacks?pull_request={n}"], cwd=wt, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        for s in json.loads(p.stdout) if p.returncode == 0 else []:
            out.append(s)
            seen |= {pr["number"] for pr in s["pull_requests"]}
    return out

def restack(wt, stack, prefix):
    """"" when `gh stack submit` can make GitHub's stack the layers `stack`, else why not. It only ever adds PRs on top of a stack GitHub holds,
    and GitHub refuses a new base for a PR in one, so a stack that holds a layer compose dropped, or the layers in another order, is taken
    apart first (the PRs stay open) and the submit stacks them again (#591). One that holds a PR of no layer of this project (its branch does
    not start with `prefix`) is somebody's work on top: it is never taken apart."""
    prs = [pr_fields(wt, b, "number,state") for b in stack]
    ours = [pr["number"] for pr in prs if pr and pr["state"] == "OPEN"]
    for s in held_stacks(wt, ours):
        held = [pr for pr in s["pull_requests"] if not pr.get("merged_at")]
        if [pr["number"] for pr in held] == ours[:len(held)]:
            continue
        if other := [f"#{pr['number']} ({pr['head']['ref']})" for pr in held if pr["number"] not in ours and not pr["head"]["ref"].startswith(prefix)]:
            return (f"the stack on GitHub has to be taken apart to match the layers, but it also holds {', '.join(other)}, which is no layer of this project. Nothing more was "
                    f"pushed. Take it apart with `gh stack unstack {s['number']}`, then re-run")
        p = subprocess.run(["gh", "stack", "unstack", str(s["number"])], cwd=wt, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if p.returncode:
            return f"the stack on GitHub does not match the layers and `gh stack unstack {s['number']}` failed: {(p.stderr or p.stdout).strip()[-300:]}"
        fc_core.say(f"submit restack  GitHub's stack held {', '.join('#%d' % pr['number'] for pr in held)}, not the layers as they are now; it is stacked again from the layers")
    return ""

def say_dropped(wt, dropped):
    """Say which layers of the last submit are in the stack no more (`dropped`) and still have an open PR, with the command that closes it."""
    for b in dropped:
        if (pr := pr_fields(wt, b, "number,state")) and pr["state"] == "OPEN":
            fc_core.say(f"submit dropped {b} is no layer any more and PR #{pr['number']} is still open: `gh pr close {pr['number']} --delete-branch` closes it")

def wrong_bases(bases, stack, stack_base):
    """Why the submitted PRs are not the stack, or "": each PR's base (`bases`: {branch: (PR number, base)}) must be the layer below it, the lowest's `stack_base`."""
    wrong = [f"PR #{bases[b][0]} ({b}) is on {bases[b][1]}, not on {below}" for below, b in zip([stack_base, *stack], stack) if b in bases and bases[b][1] != below]
    return (f"the layers were pushed, but {'; '.join(wrong)}, so it shows changes that are not its own. Take the stack apart on GitHub "
            "(`gh stack unstack <stack number>`), then run `compose stack --submit` again") if wrong else ""
