"""Exécution contrôlée des outils système (timeout, jamais de shell)."""
import shutil
import subprocess
import time


class CmdResult:
    def __init__(self, cmd, rc, out="", err="", duration=0.0, timed_out=False):
        self.cmd, self.rc, self.out, self.err = cmd, rc, out, err
        self.duration, self.timed_out = duration, timed_out

    @property
    def ok(self):
        return self.rc == 0 and not self.timed_out

    def tail(self, n=300):
        return " ".join(((self.out or "") + " " + (self.err or "")).split())[-n:]


def which(name):
    return shutil.which(name)


def run(cmd, timeout=600, input_data=None, cwd=None):
    t0 = time.time()
    if not which(cmd[0]):
        return CmdResult(cmd, 127, "", "outil absent : %s" % cmd[0], 0.0)
    try:
        p = subprocess.run(cmd, input=input_data, capture_output=True, timeout=timeout, cwd=cwd)
        dec = lambda b: (b or b"").decode("utf-8", "replace")  # noqa: E731
        return CmdResult(cmd, p.returncode, dec(p.stdout), dec(p.stderr), time.time() - t0)
    except subprocess.TimeoutExpired:
        return CmdResult(cmd, -1, "", "délai dépassé (%ss)" % timeout, time.time() - t0, True)
    except OSError as e:
        return CmdResult(cmd, 126, "", str(e), time.time() - t0)


class Runner:
    """Exécuteur injectable : ``dry_run=True`` enregistre les commandes sans les lancer."""

    def __init__(self, dry_run=False):
        self.dry_run = dry_run
        self.history = []

    def __call__(self, cmd, timeout=600, input_data=None, cwd=None):
        self.history.append(list(cmd))
        if self.dry_run:
            return CmdResult(cmd, 0, "", "", 0.0)
        return run(cmd, timeout, input_data, cwd)
