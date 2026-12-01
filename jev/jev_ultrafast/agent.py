"""The complete agent loop. Typed choices, observable state, bounded execution."""

import base64
import re
import time
from pathlib import Path

from .browser import CONTENT_WAIT, Browser, StalePage, content
from .model import CYCLE_STOP, action_space, choose, cycling, field_context, field_text
from .questions import MAX_STEPS


EMPTY_WAIT = 5.0  # seconds an empty page may stay empty before the model's BLOCKED stands
SETTLE_WAIT = 1.5  # seconds a page the last action changed gets to stop changing before the model's BLOCKED stands
LOOK = 0.25  # seconds between two looks at the page while a BLOCKED waits


def seen(page):
    """What the page showed: its control and text counts, as observe() took them before any password field was left out."""
    return page.get("content") or content(page)


def shows(page):
    """Those counts as a stop reason says them, so an empty page reads differently from a model that gave up."""
    n = seen(page)
    plural = lambda count, noun: f"{count} {noun}" + ("" if count == 1 else "s")
    return f"the page had {plural(n['controls'], 'control')} and {plural(n['chars'], 'character')} of text"


def field_key(label):
    """A field label as secrets are matched to it: case, spacing, and a required marker or colon at the ends ignored."""
    return re.sub(r"\s+", " ", re.sub(r"^\W+|\W+$", "", label)).casefold()


class Agent:
    def __init__(self, url, goals, *, record_dir=None, screenshots=False, secrets=None):
        """`secrets` maps field labels to values the run types itself: a value never reaches a model or the history, and
        a password never leaves the page. A password field no secret names is left out of the actions, as every
        password field once was, and named in the stop reason."""
        task = goals.strip() if isinstance(goals, str) else "\n".join(goals).strip()
        if not task:
            raise ValueError("Supply a task")
        plan = [task]
        self.pending_text = None
        self.secrets = {field_key(k): v for k, v in (secrets or {}).items()}
        self.browser = Browser(url)
        self.record_dir = Path(record_dir) if record_dir else None
        self.screenshots = screenshots or bool(record_dir)
        self.state = {"browser": self.browser, "skipped": []}
        try:
            # An app that draws after the document says it is complete shows nothing at first: wait for it.
            page = self.observe(wait=CONTENT_WAIT)
        except Exception:
            self.browser.close()
            raise
        self.state.update(
            goal="\n".join(plan),
            page=page,
            decision=None,
            history=[],
            status="ready",
            stop_reason=None,
            plan=plan,
            plan_index=0,
            decisions=[],
            text_calls=[],
            elapsed_ms=0,
            started_at=None,
            record=bool(self.record_dir),
        )
        if self.record_dir:
            self.record_dir.mkdir(parents=True, exist_ok=True)
            (self.record_dir / "000000.jpg").write_bytes(base64.b64decode(page["screenshot"]))

    def snapshot(self):
        return {
            **{k: v for k, v in self.state.items() if k != "browser"},
            "elements": action_space(self.state["page"]["actions"])[0],
        }

    def observe(self, wait=0.0, screenshot=None):
        """The page with its secret fields settled: a field a secret names is marked secret and shows only whether it is
        filled; a password field none names loses its actions, and its label is kept for the stop reason. With `wait`,
        a page that shows nothing yet is looked at again for up to that many seconds. `content` is what the page showed
        before any password field was left out."""
        page = self.state["browser"].observe(screenshot=self.screenshots if screenshot is None else screenshot, wait=wait)
        page["content"] = content(page)
        secret = {a["node"] for a in page["actions"] if a["kind"] == "fill" and field_key(a["label"]) in self.secrets}
        dropped = {a["node"]: a["label"] for a in page["actions"]
                   if a["kind"] == "fill" and a.get("secret") and a["node"] not in secret}
        for label in dropped.values():
            if label not in self.state["skipped"]:
                self.state["skipped"].append(label)
        page["actions"] = [a for a in page["actions"] if a.get("node") not in dropped]
        for a in page["actions"]:
            if a.get("node") in secret:
                a.update(secret=True, value="[filled]" if a.get("value") else "")
        return page

    def stop(self, reason):
        """End the run blocked, saying why, and which password fields it could not fill for want of a secret."""
        skipped = self.state["skipped"]
        if skipped:
            reason += (f"; skipped the password field{'s' if len(skipped) > 1 else ''} "
                       f"{', '.join(repr(s) for s in skipped)}: no secret names {'them' if len(skipped) > 1 else 'it'}")
        self.state["status"], self.state["stop_reason"] = "blocked", reason

    def wait_out_blocked(self, page):
        """Before the model's BLOCKED on `page` ends the run: an empty page is not an answer, since the app may still be
        drawing, so it is looked at again until EMPTY_WAIT seconds pass, and a page the last action changed gets a moment
        to stop changing. A page that shows something by then, or that the last action changed and is different when looked
        at again, raises StalePage, which sends the model back to choose on what is there now. A page that showed something and was not just changed returns at once."""
        history = self.state["history"]
        empty = not any(seen(page).values())
        if not empty and not (history and history[-1].get("page_changed")):
            return
        deadline = time.monotonic() + (EMPTY_WAIT if empty else SETTLE_WAIT)
        while time.monotonic() < deadline:
            time.sleep(LOOK)
            now = self.observe(screenshot=False)
            if any(seen(now).values()) if empty else now["fingerprint"] != page["fingerprint"]:
                raise StalePage("Page changed while waiting. Choose again.")
            if not empty:
                return

    def command(self, name, body=None):
        body = body or {}
        state = self.state
        if name == "tick":
            try:
                self.command("predict", {})
                if state["status"] == "blocked":  # the model-call budget is spent
                    return self.snapshot()
                return self.command("act", {"fingerprint": state["page"]["fingerprint"]})
            except StalePage:
                state["decision"] = None
                state["status"] = "ready"
                state["page"] = self.observe()
                state["elapsed_ms"] = round((time.perf_counter() - state["started_at"]) * 1000)
                return self.snapshot()
        elif name == "predict":
            if not state["browser"]:
                raise ValueError("Start a demo first")
            if state["started_at"] is None:
                state["started_at"] = time.perf_counter()
            if not state["browser"].fresh(state["page"]):
                state["page"] = self.observe()
            state["decision"] = None
            if state["status"] in {"done", "blocked"}:
                raise ValueError("This run has stopped. Start a fresh demo.")
            if len(state["decisions"]) >= MAX_STEPS * 2:
                self.stop(f"Stopped at the {MAX_STEPS * 2}-call model budget")
                return self.snapshot()
            state["decision"] = choose(state["page"], state["goal"], state["history"])
            state["decisions"].append(
                {
                    **state["decision"],
                    "fingerprint": state["page"]["fingerprint"],
                    "elapsed_ms": round((time.perf_counter() - state["started_at"]) * 1000),
                }
            )
            state["status"] = "predicted"
        elif name == "act":
            decision, page = state["decision"], state["page"]
            if not decision or body.get("fingerprint") != page["fingerprint"]:
                raise ValueError("Observe and choose before acting")
            # Consume once, before any mutation or model call. A retry cannot double-click.
            state["decision"] = None
            selected = decision["choice"]
            if selected in {"DONE", "BLOCKED"}:
                if not state["browser"].fresh(page):
                    state["status"] = "ready"
                    raise StalePage("Page changed since the decision. Choose again.")
                if selected == "DONE":
                    state["status"] = "done"
                else:
                    self.wait_out_blocked(page)
                    empty = ", and it stayed empty for %g s" % EMPTY_WAIT if not any(seen(page).values()) else ""
                    self.stop(f"The model chose BLOCKED: no listed action could make progress; {shows(page)}{empty}")
                state["plan_index"] = int(selected == "DONE")
                state["elapsed_ms"] = round((time.perf_counter() - state["started_at"]) * 1000)
                return self.snapshot()
            action = next(a for a in page["actions"] if a["id"] == selected)
            if len(state["history"]) >= MAX_STEPS:
                self.stop(f"Stopped at the {MAX_STEPS}-action budget")
                state["elapsed_ms"] = round((time.perf_counter() - state["started_at"]) * 1000)
                return self.snapshot()
            text, helper = None, None
            secret = action["kind"] == "fill" and action.get("secret")
            if secret:
                text = self.secrets[field_key(action["label"])]  # typed as is: no model call, never in the history
            elif action["kind"] == "fill":
                if not state["browser"].fresh(page):
                    raise StalePage("Page changed before text generation. Choose again.")
                context = field_context(state["goal"], action, page, state["history"])
                if self.pending_text and self.pending_text[0] == context:
                    _, text, helper = self.pending_text
                else:
                    text, helper = field_text(context)
                    self.pending_text = (context, text, helper)
                    state["text_calls"].append({**helper, "field": action["label"], "value": text})
            # Browser.act checks freshness immediately before input, including after text generation.
            state["browser"].act(action, page, text=text)
            self.pending_text = None
            state["elapsed_ms"] = round((time.perf_counter() - state["started_at"]) * 1000)
            # Record execution before observing. A stale post-action observation must not erase the action.
            state["history"].append(
                {
                    "step": len(state["history"]) + 1,
                    "action": action["label"],
                    "kind": action["kind"],
                    "choice": selected,
                    "probability": decision["probabilities"][selected],
                    "confidence": decision["confidence"],
                    "latency_ms": decision["latency_ms"],
                    "text": "[secret]" if secret else text,
                    "text_helper": helper["model"] if helper else None,
                    "text_latency_ms": helper["latency_ms"] if helper else 0,
                    "operation": decision["operation"],
                    "target": decision["target"],
                    "page_changed": None,
                    "before": page["fingerprint"],
                    "url": page["url"],
                    "usage": decision["usage"],
                    "executed_ms": round((time.perf_counter() - state["started_at"]) * 1000),
                    "elapsed_ms": state["elapsed_ms"],
                }
            )
            state["page"] = self.observe()
            state["elapsed_ms"] = round((time.perf_counter() - state["started_at"]) * 1000)
            state["history"][-1].update(
                page_changed=state["page"]["fingerprint"] != page["fingerprint"],
                after=state["page"]["fingerprint"],
                url=state["page"]["url"],
                elapsed_ms=state["elapsed_ms"],
            )
            if state["record"]:
                (self.record_dir / f"{state['elapsed_ms']:06d}.jpg").write_bytes(
                    base64.b64decode(state["page"]["screenshot"])
                )
            repeated = state["history"][-3:]
            state["status"], state["stop_reason"] = "ready", None
            if len(repeated) == 3 and all(h["page_changed"] is False and h["kind"] != "wait" for h in repeated):
                self.stop("The last 3 actions did not change the page")
            elif cycling(state["history"], CYCLE_STOP):
                # Alternating actions (scroll down, scroll up, ...) each change the page, so the check above misses
                # them. The model was told after CYCLE_WARN; stop instead of spending the rest of the budget.
                self.stop(f"The last {CYCLE_STOP} actions cycled between the same page states without progress")
        else:
            raise ValueError("Unknown command")
        return self.snapshot()

    def run(self):
        while self.state["status"] not in {"done", "blocked"}:
            yield self.command("tick")

    def close(self):
        self.browser.close()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()
