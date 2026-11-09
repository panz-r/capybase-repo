"""Dead build-gate detection: the merge is not judged by errors the
pristine sides cannot escape.

sqlite-0080 (TRIAL-R41): the tree's own headers failed to compile
(`src/wal.h:137: unknown type name 'sqlite3_ckpt'`) for EVERY text of
the conflict file — current, replayed, the human's resolution. The gate
still failed the merged file on that error, and the session spent its
whole repair ladder on it: a prototype injected for a TYPE, a correct
side takeover declined because the side "doesn't build", a rescue
declined because "no side verifies".

The rule (no oracle needed — the pristine sides are the reference):
when BOTH pristine sides fail the build with IDENTICAL error sets, and
every one of those errors sits in a file other than the conflict file,
the gate is dead for that path. A later validation of the path whose
every hard failure is one of those errors is not the merge's failure:
it passes with the failures downgraded to warnings and the build
outcome recorded as unknown. A failure outside the dead set (an error
the merge introduced) still fails. Fail-closed: a message that is not a
parseable compiler error line never matches.
"""

from __future__ import annotations

import posixpath
import re

_ERROR_LINE = re.compile(r"^\s*(\S+?):\d+(?::\d+)?:\s*(?:fatal\s+)?(error:.*?)\s*$")


def failure_keys(messages) -> set[str] | None:
    """``basename|error: message`` per compiler error line (line and
    column dropped — the same defect lands on different lines in
    different texts of a file). None when any message carries a line
    that is not a compiler error (fail-closed)."""
    keys: set[str] = set()
    for msg in messages or ():
        lines = [ln for ln in str(msg).splitlines() if ln.strip()]
        if not lines:
            return None
        for ln in lines:
            m = _ERROR_LINE.match(ln)
            if m is None:
                return None
            keys.add(f"{posixpath.basename(m.group(1))}|{m.group(2)}")
    return keys


def detect(path: str, side_failures: dict) -> set[str] | None:
    """The dead set for ``path``, or None: both sides failed, their
    error sets parse and are identical, and none of the errors is in the
    conflict file itself."""
    if set(side_failures) != {"current", "replayed"}:
        return None
    sets = [failure_keys(side_failures[s]) for s in ("current", "replayed")]
    if any(not s for s in sets) or sets[0] != sets[1]:
        return None
    own = posixpath.basename(path)
    if any(k.split("|", 1)[0] == own for k in sets[0]):
        return None
    return sets[0]


class DeadGateVerification:
    """Wraps a verification object: a failed ``verify_file`` on a path
    with a dead gate passes when every hard failure is in the dead set.
    Everything else delegates."""

    def __init__(self, inner):
        self._inner = inner
        self.dead: dict[str, set[str]] = {}
        self.downgrades: list[dict] = []

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def verify_file(self, path, *args, **kwargs):
        res = self._inner.verify_file(path, *args, **kwargs)
        dead = self.dead.get(path)
        if not dead or getattr(res, "passed", True):
            return res
        hard = list(getattr(res, "hard_failures", None) or [])
        keys = failure_keys(getattr(f, "message", "") for f in hard)
        if not hard or keys is None or not keys <= dead:
            return res
        from capybase.verification import VerificationWarning
        res.hard_failures = []
        res.passed = True
        res.warnings = list(getattr(res, "warnings", None) or []) + [
            VerificationWarning(
                validator=getattr(f, "validator", "") or "dead_build_gate",
                message="[dead-gate] " + (getattr(f, "message", "") or ""))
            for f in hard]
        features = getattr(res, "features", None)
        if isinstance(features, dict):
            features["build_gate_dead"] = True
            features["syntax_outcome"] = "unknown"
        self.downgrades.append({"path": path, "downgraded": len(hard)})
        return res


def install(orchestrator, path: str, dead: set[str]) -> DeadGateVerification:
    """Record ``dead`` for ``path`` on the orchestrator's verification,
    wrapping it once."""
    ver = orchestrator.verification
    if not isinstance(ver, DeadGateVerification):
        ver = DeadGateVerification(ver)
        orchestrator.verification = ver
    ver.dead[path] = set(dead)
    return ver
