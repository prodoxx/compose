"""A layer's `## Risk Assessment` (sections/4.md), stated the way no-mistakes' review states it: one line, `<mark> <Level>: <one sentence>`.
The fast model judges each layer's own diff when a verify passes (assess, run by fc_layergate.layer_pass) and again when a submit is about
to write the PRs' text (refresh), and the answer is kept in results/risk.json under a key of the diff it judged; writing a PR's text
(risk_lines) only reads it, and a layer whose own diff is the one judged is never asked about twice."""
import hashlib, json, re
from pathlib import Path
import fc_config, fc_core, fc_fanout, fc_models, fc_routerec, fc_tasks

MARK = {"low": "✅", "medium": "⚠️", "high": "🚨"}
RATIONALE_CHARS = 300  # one sentence; a longer reply is cut at a word and ends in `...`
DIFF_CHARS = 150000  # the reviewers' own cut (fc_review)
SHAPE = '{"risk_level": "low|medium|high", "risk_rationale": str}'
# The three levels are no-mistakes' own words (its review prompt), so a level means the same in both tools' PRs.
SYSTEM = ("You assess how risky one pull request is to merge, from its diff. Its checks and tests pass, and the code review found nothing "
          "that blocks it; the review findings still open on its files are listed. "
          'Set risk_level to "low" if the change is well-bounded, mostly cosmetic, or straightforward with little ambiguity. '
          'Set risk_level to "medium" if the change has room to improve but is safe to merge first with concerns addressed as follow-ups. '
          'Set risk_level to "high" if the change should not be merged without explicit human approval - it is fundamental, risky, '
          "ambiguous, or has strong negative signals. "
          "Provide a risk_rationale of one short sentence, at most 200 characters, explaining why you chose that risk level: name what "
          "could break and where a reviewer should look. Judge the diff, never its size alone, and never the process that built it.")
CHANGED = re.compile(r"^\+\+\+ b/(.+)$", re.M)
HEADING = "## Risk Assessment"

def kept_file(proj):
    """Where the layers' assessments are kept: {<PR file name>: {level, rationale, diff}}, `diff` being the key of what was judged."""
    return Path(proj) / "results" / "risk.json"

def read_kept(proj):
    """The kept assessments, none when the file is missing or damaged."""
    try:
        found = json.loads(kept_file(proj).read_text())
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in found.items() if isinstance(v, dict) and v.get("level") in MARK and v.get("rationale")} if isinstance(found, dict) else {}

def diff_key(diff):
    """A key of a layer's own diff, "" when it has none: the blob ids and the hunks' line numbers are left out, so a layer that a rebase
    moved onto a new base, with the same change, keeps its key, and any change to the layer's own lines gives it another."""
    body = re.sub(r"^@@ .*? @@", "@@", re.sub(r"^index [0-9a-f]+\.\.[0-9a-f]+.*\n", "", diff, flags=re.M), flags=re.M)
    return hashlib.sha256(body.encode()).hexdigest()[:20] if diff.strip() else ""

def layer_diff(repo, l):
    """The layer's own diff, from the ref it was cut on (never the review base, which can sit behind it)."""
    return fc_core.sh(["git", "diff", f"{l['base']}...{l['branch']}"], repo, check=False).stdout

def risk_lines(repo, proj, name, l):
    """The `## Risk Assessment` line of layer `l` whose PR file is `name`; [] when it was never judged, or its own diff is no longer the
    one that was (a stale level would misstate the PR)."""
    e = read_kept(proj).get(name)
    return [f"{MARK[e['level']]} {e['level'].capitalize()}: {e['rationale']}"] if e and e.get("diff") and e["diff"] == diff_key(layer_diff(repo, l)) else []

def with_risk(body, lines):
    """`body` with its `## Risk Assessment` section set to `lines` and the rest of it as it was: the section is replaced where it stands,
    added after `## What changed` (else before `## How it was tested` or `## Tickets`, else at the end) when it had none, and removed
    when `lines` is empty. A body's own line ending is kept."""
    nl = "\r\n" if "\r\n" in body else "\n"
    rows = body.split(nl)
    heads = [i for i, x in enumerate(rows) if x.startswith("## ")]
    def span(name):
        a = next((i for i in heads if rows[i].strip() == f"## {name}"), None)
        return None if a is None else (a, next((j for j in heads if j > a), len(rows)))
    if own := span(HEADING[3:]):  # the section is its heading and the lines right under it: anything after a blank line is somebody's own
        a = own[0]
        z = next((j for j in range(a + 1, len(rows)) if not rows[j].strip() or rows[j].startswith("## ")), len(rows))
        if lines:
            return nl.join(rows[:a] + [HEADING, *lines] + rows[z:])
        z += 1 if z < len(rows) and not rows[z].strip() else 0
        out = rows[:a] + rows[z:]
        while z >= len(rows) and out and not out[-1].strip():
            out.pop()
        return nl.join(out)
    if not lines:
        return body
    changed = span("What changed")
    p = changed[1] if changed else next((span(n)[0] for n in ("How it was tested", "Tickets") if span(n)), len(rows))
    before, after = rows[:p], rows[p:]
    while before and not before[-1].strip():
        before.pop()
    return nl.join(before + ([""] if before else []) + [HEADING, *lines] + ([""] + after if after else []))

def task_notes(layer, tasks, issues):
    """One line per task of the layer: its title, and the depth compose built it at with the reason (its issue's `## Route`), which
    names the verification policies that cover its files."""
    by_id, lines = {m["id"]: m for m in tasks}, []
    for t in dict.fromkeys(layer["tasks"]):
        if not (m := by_id.get(t)):
            continue
        route = fc_routerec.parse_route((issues.get(m.get("linear")) or {}).get("description") or "") or {}
        checks = (route.get("verification requirements") or "none").strip()
        built = f"built at depth {route['depth']}: {route.get('reason') or 'no reason kept'}" + (f"; checks required: {checks}" if checks != "none" else "") if route.get("depth") else ""
        lines.append(f"- {m['title']}" + (f" ({built})" if built else ""))
    return lines

def assess(repo, proj, layers, names, tasks, findings=(), fresh=False):
    """Judge each layer (bottom first, `names` its PR file names) on its own diff, from the `base` it was cut on (not the review base,
    which can sit behind the ref the lowest layer was cut on, and its upstream's commits would read as the layer's), and keep
    the answers, replacing the file: a layer no longer in the stack loses its entry. `findings` are the review's confirmed ones;
    each layer is told those on the files it changes. A layer whose own diff is the one judged before (diff_key) is not
    asked about again unless `fresh`. A call that fails or a reply that is no assessment leaves the layer without one (its PR has no
    section) and says so: this never fails a verify. The layers go through fc_fanout.each: a verify judges its width of them at once."""
    env = {**fc_models.fast_env(), **({"TEXT_MODEL": fc_config.REVIEW_MODEL} if fc_config.REVIEW_MODEL else {})}
    issues = fc_tasks.linear_cache(Path(proj)).get("issues") or {}
    kept, out = read_kept(proj), {}

    def one(job):
        """(the layer's entry or None, the lines it says): its kept answer, or one call to the model about its own diff."""
        i, l, name = job
        label, diff = f"layer {i} of {len(layers)} ({l['branch']})", layer_diff(repo, l)
        if not diff.strip():
            return None, []
        key, old = diff_key(diff), kept.get(name)
        if old and not fresh and old.get("diff") == key:
            entry = old
        else:
            files = set(CHANGED.findall(diff))
            notes = [f"- [{f.get('severity')}] {str(f.get('file') or '').removeprefix('./')}{':' + str(f['line']) if f.get('line') else ''}: {f.get('note')}"
                     for f in findings if str(f.get("file") or "").removeprefix("./") in files]
            user = ("TASKS IN THIS PULL REQUEST:\n" + ("\n".join(task_notes(l, tasks, issues)) or "none: groundwork only") +
                    "\n\nREVIEW FINDINGS STILL OPEN ON ITS FILES:\n" + ("\n".join(notes) or "none") +
                    f"\n\nDIFF (may be cut off at the end; truncation is no risk in itself):\n{diff[:DIFF_CHARS]}")
            try:
                v = fc_models.fast_object(env, SYSTEM, user, SHAPE, "risk_level", max_tokens=500)
                level, why = str(v.get("risk_level") or "").strip().lower(), " ".join(str(v.get("risk_rationale") or "").split())
            except Exception as e:  # noqa: BLE001  the verdict stands without it
                return None, [f"risk   not assessed  {label}: {type(e).__name__}: {str(e)[:200]}"]
            if level not in MARK or not why:
                return None, [f"risk   not assessed  {label}: the reply names no level and reason"]
            entry = {"level": level, "rationale": why if len(why) <= RATIONALE_CHARS else why[:RATIONALE_CHARS - 3].rsplit(" ", 1)[0] + "...", "diff": key}
        return entry, [f"risk   {entry['level']:<6}  {label}  {entry['rationale']}"]

    def told(job):
        """`one`, its lines said at once when the layers go one by one; a wide verify says them in the layers' order once all are judged."""
        entry, said = one(job)
        if fc_fanout.WIDTH <= 1:
            for line in said:
                fc_core.say(line)
            said = []
        return entry, said

    jobs = [(i, l, name) for i, (l, name) in enumerate(zip(layers, names), 1)]
    for (_, _, name), (entry, said) in zip(jobs, fc_fanout.each(told, jobs)):
        if entry:
            out[name] = entry
        for line in said:
            fc_core.say(line)
    fc_core.atomic_write(kept_file(proj), json.dumps(out, indent=2))
    return out

def refresh(repo, proj, layers, names, tasks):
    """Judge the layers a submit is about to write the PRs of, before it writes them: assess, told the confirmed findings of the last
    verify, so a layer that changed since that verify (a fix pushed by hand, a rebase that changed its lines, a verify that left the risk
    out) has an assessment of the diff it now holds, and a layer whose own diff is unchanged costs no call. Nothing when the project's
    review is off, as in a verify."""
    if not fc_core.project_config(proj).get("review", True):
        return {}
    try:
        rounds = json.loads((Path(proj) / "results" / "verify.json").read_text()).get("rounds") or [{}]
    except (OSError, ValueError, AttributeError):
        rounds = [{}]
    return assess(repo, proj, layers, names, tasks, (rounds[-1].get("review") or {}).get("confirmed") or ())
