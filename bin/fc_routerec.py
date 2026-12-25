"""The route's record: the reason the CLI composes, the CLI-owned `## Route` section of the task issue, and the
CLI-owned `## Proof` section of a story."""
import re

import fc_ac, fc_plan

FALLBACK = "* decided by: fallback"  # in a story's `## Proof` section: Jev was unreachable


def workflow_part(route, pin):
    """The workflow and what decided it: the protected test (with the Bug label), the pin, or the proof labels; and the floor that refused check-only."""
    if route["decided_by"].startswith("rule"):
        bug = "Bug label and " if route["workflow"] == "fix-then-regression-test" else ""
        return f"workflow {route['workflow']} from its {bug}protected test"
    floored = route["decided_by"] == "floor"
    if pin:
        return f"workflow {pin} pinned" + (", refused by the floor" if floored else "")
    return f"workflow {route['workflow']} from " + ("the floor, whatever its proof labels say" if floored else "its proof labels")


def route_reason(route, state):
    """The recorded reason: Jev's answers or the fallback, the context, the Bug flags, the floor, and the policy note."""
    pin = state["pin"]
    fell = route.get("fell_back") or []
    if (route["fallback"] or "").startswith("Jev unavailable") and not state.get("recorded"):  # no answer to keep: `compose route` asks again
        part1 = f"fallback {route['depth']} {route['workflow']}{' pinned' if pin else ''}: {route['fallback']}"
    else:
        d, part1 = route["answers"].get("depth"), workflow_part(route, pin)
        if "depth" in fell:
            conf = f"confidence {d['confidence']:.2f}, " if d and d.get("confidence") is not None else "no answer, "
            part1 = f"Jev: depth STANDARD fallback ({conf}{route['fallback'].removeprefix('confidence ')}), {part1}"
        elif d:
            part1 = f"Jev: depth {d['choice']} (p {d['probabilities'][d['choice']]:.2f}, confidence {d['confidence']:.2f}), {part1}"
        elif route["decided_by"] != "floor":
            part1 += f", depth {route['depth']} from check-only"
        unsure = [k.removeprefix("proof") for k in fell if k != "depth"]
        if unsure:
            part1 += f", criteri{'on' if len(unsure) == 1 else 'a'} {', '.join(unsure)} unsure so check"
    if route["retry"] is not None:
        part1 += (" after a retry with dependency analysis" if "callers" in route["retry"]
                  else " after a retry, dependency analysis unavailable")
    files = state["files"]
    tops = []
    for f in files:
        top = f["path"].split("/")[0]
        if top not in tops:
            tops.append(top)
    new = sum(1 for f in files if not f["exists"])
    shared = len({f["path"] for f in files} & set(state["other_files"]))
    n, c = len(files), len(state["criteria"])
    part2 = f"{n} file{'s' if n != 1 else ''}"
    if tops:
        part2 += f" under {', '.join(tops)}"
    part2 += f" ({new} new), {c} criteri{'on' if c == 1 else 'a'}, {shared} shared with other open tasks"
    bug = state["bug"]
    if bug["label"]:
        part3 = (f"Bug label, reproduction {'documented' if bug['documented'] else 'not documented'},"
                 f" {'confirmed' if bug['confirmed'] else 'not confirmed'}")
    else:
        part3 = "no Bug label"
    parts = [part1, part2, part3]
    if route["floor"]:
        parts.append(f"floor DEEP from {', '.join(route['floor'])}")
    if route.get("note"):
        parts.append(route["note"])
    return "; ".join(parts)


def route_section(route):
    """The `## Route` section text for one route; no `proof` bullet when its criteria were never labelled."""
    confidence = f"{route['confidence']:.2f}" if route["confidence"] is not None else "-"
    checks = ", ".join(route["checks"]) if route["checks"] else "none"
    proofs = route.get("proofs")
    labels = [] if proofs is None else ["* proof: " + (", ".join(f"{n} {p}" for n, p in enumerate(proofs, 1)) or "none")]
    return "\n".join(["## Route", "",
                      f"* workflow: {route['workflow']}",
                      *labels,
                      f"* depth: {route['depth']}",
                      f"* decided by: {route['decided_by']}",
                      f"* confidence: {confidence}",
                      f"* reason: {route['reason']}",
                      f"* verification requirements: {checks}",
                      f"* context hash: {route['hash']}"])


def parse_route(desc):
    """The Route section's bullets keyed by their labels; None without the section."""
    import fc_tasks
    text = fc_tasks.route_text(desc)
    if not text:
        return None
    out = {}
    for line in text.splitlines():
        if line.startswith("* ") or line.startswith("- "):
            label, _, value = line[2:].partition(": ")
            out[label] = value
    return out


def task_proofs(desc):
    """The `test` or `check` label of each criterion, in order; None for an unlabelled task: no Route section or no `proof` bullet."""
    value = (parse_route(desc) or {}).get("proof")
    if value is None:
        return None
    return re.findall(r"\d+ (test|check)\b", value)


def with_route(desc, section):
    """`desc` with its Route section replaced in place, else inserted right above the compose block."""
    import fc_tasks
    span = fc_tasks.route_span(desc)
    if span:
        return desc[:span[0]] + section + desc[span[1]:]
    m = re.search(r"^```compose", desc, re.M)
    if m:
        return desc[:m.start()].rstrip("\n") + "\n\n" + section + "\n\n" + desc[m.start():]
    return desc.rstrip("\n") + "\n\n" + section


def with_proof(desc, labels, fallback=False):
    """A story's `desc` with its `## Proof` section, one `hand` or `auto` bullet per criterion number, replaced in place, else appended.
    `fallback` adds the bullet that has the next `compose route` ask again."""
    bullets = [f"* AC{n}: {label}" for n, label in labels.items()] + ([FALLBACK] if fallback else [])
    return fc_plan.replace_section(desc, "## Proof", "\n".join(bullets))


def _proof_lines(desc):
    """The lines of a story's `## Proof` section; None without one."""
    lines = desc.split("\n")
    span = fc_plan.section_span(lines, "## Proof")
    return lines[span[0]:span[1]] if span else None


def story_proofs(desc):
    """{criterion number: `hand` or `auto`} of a story; None without a `## Proof` section."""
    lines = _proof_lines(desc)
    if lines is None:
        return None
    return {int(m[1]): m[2] for line in lines if (m := re.match(r"[*-] AC(\d+): (hand|auto)\b", line))}


def proof_current(desc):
    """Whether a story's `## Proof` section labels exactly the criteria the story has, and Jev decided it, not the fallback."""
    labels = story_proofs(desc)
    return labels is not None and set(labels) == {n for n, _ in fc_ac.numbered(desc)} and FALLBACK[2:] not in [line[2:].strip() for line in _proof_lines(desc)]
