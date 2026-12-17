"""Early push: a project with verify.json `early_push: true` pushes its finished layers as ready PRs while `compose run` still builds the rest."""
import importlib, threading
from types import SimpleNamespace
import fc_core, fc_ship, fc_tasks

def on(proj):
    """verify.json `early_push` is exactly true."""
    return fc_tasks.project_flag(proj, "early_push")

class Pusher:
    """One worker thread per run. `passed()` asks for a push and returns at once; any number of asks while a push runs make exactly one more.
    A push that stops is reported and the next ask tries again. `close()` waits for the running push and the one queued, then ends the worker."""

    def __init__(self, repo, proj, trunk):
        self.repo, self.proj, self.trunk = repo, proj, trunk
        self.cond = threading.Condition()
        self.wanted = self.closing = self.told = self.reviewing = self.pushing = False
        self.thread = None

    def passed(self):
        if not on(self.proj):
            if not self.told:
                self.told = True
                fc_core.say("early push is off: layers go up at compose stack --submit (verify.json early_push)")
            return
        with self.cond:
            self.wanted = True
            if not self.thread:
                self.thread = threading.Thread(target=self.work, daemon=True)  # daemon: a run that dies never waits on it
                self.thread.start()
            self.cond.notify()

    def busy(self):
        """A push is queued or running (for tests that wait on the worker)."""
        with self.cond:
            return self.wanted or self.pushing

    def close(self):
        with self.cond:
            self.closing = True
            self.cond.notify()
        if self.thread:
            self.thread.join()

    def work(self):
        while True:
            with self.cond:
                while not (self.wanted or self.closing):
                    self.cond.wait()
                if not self.wanted:
                    return
                self.wanted, self.pushing = False, True  # cleared before the submit, so a pass during it queues one more
            try:
                self.push()
            finally:
                with self.cond:
                    self.pushing = False

    def push(self):
        ns = SimpleNamespace(repo=self.repo, project=self.proj.name, trunk=self.trunk, submit=True, update=True, fresh=False)
        try:  # nothing here may end the worker: a crash is a report line and the next pass pushes again
            try:
                why = fc_ship.submit_quietly(ns)
            except Exception as e:
                why = f"{type(e).__name__}: {e}"
            if why:
                fc_ship.report_stop(self.proj, "early push", "layers not pushed", why)
            elif not self.reviewing:
                try:
                    fc_reviews = importlib.import_module("fc_reviews")  # not built yet, so no import line for the rank check; a later task makes it a plain import
                except ImportError:
                    return
                fc_reviews.start(self.repo, self.proj)
                self.reviewing = True
        except Exception as e:
            fc_core.say(f"early push crashed: {type(e).__name__}: {e}")
