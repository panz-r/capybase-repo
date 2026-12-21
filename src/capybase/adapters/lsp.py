"""External language-server / type-checker adapters.

Runs external tools (pyright, rust-analyzer/cargo check) on candidate-resolved
source and returns structured diagnostics. These are the deterministic
verification backends behind the ``LspDiagnosticsValidator``: an LLM is a
probabilistic guesser that must be paired with an unforgiving checker.

All tools are assumed installed system-wide (not bundled). Every function
degrades gracefully — if the tool is absent or the command fails, an empty
diagnostic list is returned so the validator can report "not checked" rather
than crash. This keeps capybase functional on minimal installs and in CI
without the toolchain.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from capybase.git_backend import replace_worktree_file
from capybase.process_hygiene import _run_bounded
from typing import Callable, Protocol


@dataclass
class Diagnostic:
    """One language-server diagnostic.

    Line/column are 0-based to match capybase's convention. ``severity`` is
    the tool's level (``"error"``, ``"warning"``, ``"information"`` ...);
    callers gate on ``"error"``.
    """

    severity: str
    message: str
    line: int = 0
    column: int = 0
    code: str = ""
    source: str = ""  # which tool produced it


@dataclass
class Diagnostics:
    """The result of checking one source file."""

    checked: bool = False  # False if the tool was absent/failed to run
    tool: str = ""
    diagnostics: list[Diagnostic] = field(default_factory=list)

    @property
    def errors(self) -> list[Diagnostic]:
        return [d for d in self.diagnostics if d.severity == "error"]

    @property
    def error_count(self) -> int:
        return len(self.errors)


class LspRunner(Protocol):
    """Check source and return diagnostics. Pluggable for testing/languages."""

    def check(self, source: str, *, path: str, repo_root: str) -> Diagnostics: ...


# ---------------------------------------------------------------------------
# Python: pyright (falls back to py_compile message-only)
# ---------------------------------------------------------------------------


#: RR39-09: the cargo seat's never-infinite ceiling — used only when
#: the runner was constructed with timeout=None (S30-240's unbounded
#: doctrine). High enough that no honest cold compile ever touches it;
#: finite so a degenerate candidate cannot park the engine forever.
_CARGO_HARD_CEILING_S = 3600


class PyrightRunner:
    """Run pyright on a temp file and parse its JSON output.

    Pyright reports type errors, undefined names, and similar issues that
    py_compile cannot. It is the primary Python backend when installed. The
    temp file is written next to nothing (a standalone temp path) so pyright
    doesn't pick up unrelated project config — we want diagnostics for THIS
    source only.
    """

    def __init__(self, pyright_path: str = "pyright", *, timeout: int = 60) -> None:
        self.pyright_path = pyright_path
        self.timeout = timeout

    def check(self, source: str, *, path: str, repo_root: str) -> Diagnostics:
        exe = _resolve(self.pyright_path)
        if exe is None:
            return Diagnostics(checked=False, tool="pyright")
        from capybase.process_hygiene import scratch_dir
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".py", delete=False, encoding="utf-8",
            errors="surrogateescape", dir=scratch_dir(),
        ) as tf:
            tf.write(source)
            tmp = tf.name
        try:
            # RR39-09's stdin wall + RR57-78's session kill
            proc, _timed_out = _run_bounded(
                [exe, "--outputjson", tmp],
                timeout=self.timeout, cwd=repo_root)
        except (FileNotFoundError, UnicodeError):
            return Diagnostics(checked=False, tool="pyright")
        finally:
            Path(tmp).unlink(missing_ok=True)
        if _timed_out:
            return Diagnostics(checked=False, tool="pyright")
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            return Diagnostics(checked=False, tool="pyright")
        diags: list[Diagnostic] = []
        for d in data.get("generalDiagnostics", []):
            rng = d.get("range", {}).get("start", {})
            diags.append(
                Diagnostic(
                    severity=str(d.get("severity", "warning")).lower(),
                    message=str(d.get("message", "")),
                    line=int(rng.get("line", 0)),
                    column=int(rng.get("character", 0)),
                    code=str(d.get("rule", "")),
                    source="pyright",
                )
            )
        return Diagnostics(checked=True, tool="pyright", diagnostics=diags)


# ---------------------------------------------------------------------------
# Rust: rust-analyzer diagnostics (via CLI) or cargo check
# ---------------------------------------------------------------------------


class RustAnalyzerRunner:
    """Check Rust source with rust-analyzer or cargo check.

    For a standalone ``.rs`` file we try ``rust-analyzer diagnostics``. For a
    file inside a cargo project (``Cargo.toml`` present), ``cargo check`` is
    more reliable — it invokes rustc's analysis and reports compilation
    errors/warnings as structured JSON. The runner auto-detects which to use.
    """

    def __init__(
        self,
        rust_analyzer_path: str = "rust-analyzer",
        cargo_path: str = "cargo",
        *,
        timeout: int = 120,
        journal: "Callable[[str, dict], None] | None" = None,
    ) -> None:
        self.rust_analyzer_path = rust_analyzer_path
        self.cargo_path = cargo_path
        self.timeout = timeout
        #: Where the probe's own failures are said (a restore that could
        #: not put the file back): the verification engine wires its build
        #: state's sink, which the orchestrator journals. None says nothing.
        self._journal = journal

    def check(self, source: str, *, path: str, repo_root: str) -> Diagnostics:
        # Prefer cargo check if this is part of a cargo project. Use the NEAREST
        # manifest (handles workspaces where each crate lives in a subdir, not
        # just a root manifest) — falling back to _has_cargo_manifest for the
        # simple single-crate-at-root layout.
        crate_dir = nearest_cargo_manifest_dir(repo_root, path)
        if crate_dir is not None or _has_cargo_manifest(repo_root):
            return self._check_cargo(source, path, repo_root, crate_dir)
        return self._check_rust_analyzer(source, path, repo_root)

    def _say_failed_restore(self, exc: OSError, path: str) -> None:
        """A restore that could not put the probed file back is said here,
        with its path: the file now holds the probed text, or is absent."""
        if self._journal is not None:
            self._journal("verify_probe_restore_failed", {
                "path": path,
                "error": f"{type(exc).__name__}: {exc}"[:160]})

    def _check_cargo(
        self, source: str, path: str, repo_root: str,
        crate_dir: Path | None = None,
    ) -> Diagnostics:
        cargo = _resolve(self.cargo_path)
        if cargo is None:
            return Diagnostics(checked=False, tool="cargo")
        # The directory to run ``cargo check`` from: the crate's own directory
        # (nearest manifest) when known, else the repo root. This matters for
        # workspaces — cargo must run from the member crate's dir (or with the
        # right manifest) to resolve ``crate::`` paths in that crate's files.
        run_cwd = str(crate_dir) if crate_dir is not None else repo_root
        # Write the resolved source into the actual file path so cargo sees it.
        target_path = Path(repo_root) / path
        original: bytes | None = None
        created = not target_path.exists()
        # A SYMLINK is its own state (RR17-13, the whole-file probes' law):
        # the backend's write would put a regular file over the link, and
        # the restore would leave it there. The link is unlinked for the
        # swap and re-created on restore; the bytes it points at are never
        # the probe's to save.
        is_link = target_path.is_symlink()
        link_dest = os.readlink(target_path) if is_link else None
        # RR43-39: bound BEFORE the try — the finally references it on
        # the created path; an exception between the exists() probe and
        # the walk (a hostile parent path) must not turn cleanup into a
        # NameError that masks the honest checked=False decline.
        _created_parents: list[Path] = []
        # set by the belt below: the restore then only says its own failure
        _body_failed = False
        try:
            # RR39-08: read_bytes INSIDE the belt — a directory at the
            # target path raised IsADirectoryError OUTSIDE it (and a
            # file-as-parent raised FileExistsError from mkdir past
            # the narrow tuple): the honest checked=False abstain
            # aborted the whole verification thread instead. The belt
            # widens to OSError (FileNotFoundError ⊂ OSError).
            if target_path.exists() and not is_link:
                original = target_path.read_bytes()
            # RR19-54: a candidate adding a module in a NEW nested
            # directory wrote into a nonexistent parent — the
            # FileNotFoundError meant a silent checked=False decline
            # (cargo never ran); the parent is created so the check
            # happens. RR43-39: the parents THIS mkdir creates are
            # remembered so the created file's cleanup removes them
            # too (the unlink alone left src/new/deep/ behind).
            if not target_path.parent.exists():
                _pp = target_path.parent
                while not _pp.exists():
                    _created_parents.append(_pp)
                    if _pp.parent == _pp:
                        break
                    _pp = _pp.parent
            target_path.parent.mkdir(parents=True, exist_ok=True)
            if is_link:
                # missing_ok, the law every unlink of this path carries: a
                # link removed between the probe above and here is no
                # reason to abstain — the restore re-creates it
                target_path.unlink(missing_ok=True)
            # RR28-11: house text carries lone surrogates for any
            # non-UTF-8 byte (RR17-46 surrogateescape decode) —
            # a strict write crashes on exactly the files that
            # most need the honest "not checked" degradation. The
            # backend's write: a failed one leaves the file as it was.
            replace_worktree_file(
                target_path, source.encode("utf-8", "surrogateescape"))
            # RR39-09's stdin wall + ceiling + RR57-78's session
            # kill (the candidate-authored build.rs's grandchildren
            # cannot hold the pipes past expiry)
            proc, _timed_out = _run_bounded(
                [cargo, "check", "--message-format=json", "--quiet"],
                timeout=(self.timeout if self.timeout is not None
                         else _CARGO_HARD_CEILING_S),
                cwd=run_cwd)
        except (OSError, UnicodeError):
            _body_failed = True
            return Diagnostics(checked=False, tool="cargo")
        finally:
            if is_link and link_dest is not None:
                # a restore that raises is said to the journal and never
                # replaces the belt's abstention — with the probe's answer
                # standing, it raises as before
                try:
                    target_path.unlink(missing_ok=True)
                    os.symlink(link_dest, target_path)
                except OSError as exc:
                    self._say_failed_restore(exc, path)
                    if not _body_failed:
                        raise
            elif original is not None:
                # the saved bytes go back by the same write, under the
                # same law as the link above
                try:
                    replace_worktree_file(target_path, original)
                except OSError as exc:
                    self._say_failed_restore(exc, path)
                    if not _body_failed:
                        raise
            elif created:
                # s27-74 (ninth pass): the candidate source was a NEW file —
                # the old finally only restored pre-existing files, leaking
                # it as an untracked worktree file (same contract as
                # verification.py's temp_worktree_file). RR43-39: the
                # parent tree the mkdir created rides the cleanup
                # (bottom-up; a non-empty dir — another file landed in
                # it during the run — stops the walk).
                try:
                    # RR43-39's residue (RR44-19's rider): missing_ok —
                    # a concurrent clean/prune between the exists probe
                    # and here aborted the parents walk and leaked the
                    # created src/new/deep/ tree, the exact leftover
                    # the fix targeted, one exception earlier.
                    target_path.unlink(missing_ok=True)
                    # the collection is deepest-first — bottom-up walk
                    for _cp in _created_parents:
                        if _cp.is_dir() and not any(_cp.iterdir()):
                            _cp.rmdir()
                        else:
                            break
                except OSError:
                    pass
        if _timed_out:
            # a compile killed at its ceiling is no verdict: the file is
            # already back, and the sibling seats refuse the same way
            return Diagnostics(checked=False, tool="cargo")
        diags, _torn = _parse_cargo_messages(proc.stdout, path)
        # RR43-34 (RF-899): a TORN stream (U+2028/\x0c inside cargo's
        # JSON strings splits the error's own line) parses to span-less
        # notes while the error itself is lost — non-empty diags with
        # zero error-severity messages is NOT a clean verdict when
        # fragments were torn. Treat it exactly like the empty case.
        _has_error = any(d.severity == "error" for d in diags)
        if _torn and not _has_error and proc.returncode != 0:
            diags.append(Diagnostic(
                severity="error",
                message=(f"cargo output torn ({_torn} unparseable "
                         "fragments) — verdict withheld, not clean"),
                line=0, column=0, code="", source="cargo"))
        # Cargo emits most errors on the JSON stream, but a fatal failure it
        # can't structurally report — notably an unparseable Cargo.toml ("newlines
        # are unsupported in inline tables"), a missing manifest, or a build-script
        # abort — short-circuits before any JSON and lands on STDERR. Without this
        # a malformed-manifest merge would look clean (zero diagnostics) and slip
        # through the syntax floor. When cargo exited non-zero yet produced no
        # JSON diagnostics, surface the first ``error:`` line of stderr as one.
        if proc.returncode != 0 and not diags:
            err_line = _first_error_line(proc.stderr or "")
            if err_line:
                diags.append(
                    Diagnostic(
                        severity="error",
                        message=err_line,
                        line=0,
                        column=0,
                        code="",
                        source="cargo",
                    )
                )
        return Diagnostics(checked=True, tool="cargo", diagnostics=diags)

    def _check_rust_analyzer(
        self, source: str, path: str, repo_root: str
    ) -> Diagnostics:
        exe = _resolve(self.rust_analyzer_path)
        if exe is None:
            return Diagnostics(checked=False, tool="rust-analyzer")
        from capybase.process_hygiene import scratch_dir
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".rs", delete=False, encoding="utf-8",
            errors="surrogateescape", dir=scratch_dir(),
        ) as tf:
            tf.write(source)
            tmp = tf.name
        try:
            # RR57-77's runner-wide ceiling + RR57-78's session kill
            proc, _timed_out = _run_bounded(
                [exe, "diagnostics", tmp],
                timeout=(self.timeout if self.timeout is not None
                         else _CARGO_HARD_CEILING_S),
                cwd=repo_root)
        except (FileNotFoundError, UnicodeError):
            return Diagnostics(checked=False, tool="rust-analyzer")
        finally:
            Path(tmp).unlink(missing_ok=True)
        if _timed_out:
            return Diagnostics(checked=False, tool="rust-analyzer")
        diags = _parse_rust_analyzer_output(proc.stdout, tmp)
        return Diagnostics(checked=True, tool="rust-analyzer", diagnostics=diags)


def _span_file_matches(span_file: str, target: str) -> bool:
    """True when cargo's span file names the SAME file as ``target``.

    cargo's ``file_name`` varies by invocation — absolute, workspace-
    relative, or crate-relative — while the caller's ``path`` is
    repo-relative. Compare resolved paths first, then bounded suffixes
    (a separator boundary, so ``xb.rs`` never matches ``b.rs``; the
    bidirectional suffix also matches a crate-relative span against the
    repo-relative target).
    """
    if not span_file or not target:
        return False
    try:
        if Path(span_file).resolve() == Path(target).resolve():
            return True
    except (OSError, ValueError):
        pass
    sf = span_file.replace("\\", "/").rstrip("/")
    tf = target.replace("\\", "/").rstrip("/")
    return sf == tf or sf.endswith("/" + tf) or tf.endswith("/" + sf)


def _parse_cargo_messages(stdout: str, path: str) -> tuple[list[Diagnostic], int]:
    """Parse cargo's ``--message-format=json`` lines into diagnostics.

    cargo emits one JSON object per line; compiler messages have
    ``reason: "compiler-message"`` with a nested ``message`` containing
    ``level``, ``message``, and ``spans`` (with file/line info).

    RR-F-29: only THIS file's compiler messages ride — cargo emits the
    whole workspace's build output, and a sibling crate's pre-existing
    error attributed to the resolved file rejected valid resolutions
    (the multi-crate shape: resolve crates/core, cargo reports
    crates/server's break, core's candidate dies). Span-less messages
    (linker/summary text) are file-agnostic and kept.

    Returns ``(diagnostics, torn_fragments)`` — a TUPLE since RR43-34
    (RR46-20: the stale ``list[Diagnostic]`` annotation was the trap that
    made the corpus caller's miss silent).
    """
    diags: list[Diagnostic] = []
    # RR43-34 (RF-899): split on "\n" ONLY — splitlines() also tears at
    # U+2028/\x0c, which cargo emits RAW inside JSON strings (a source
    # line in spans[].text). The torn fragments all fail json.loads and
    # are skipped, but rustc's span-less failure-note still parses, so
    # diags comes back non-empty and the caller's stderr fallback (which
    # fires only on EMPTY diags) never runs — the compile error on the
    # exotic-separator line vanishes and the candidate reads
    # syntax_passed: True. Verdict-gate readers never splitlines().
    torn_fragments = 0
    for line in stdout.split("\n"):
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            torn_fragments += 1
            continue
        # RR44-19 (RF-911, the line-shape law): a VALID-JSON NON-OBJECT
        # line (42, null, true, "proc-macro noise" — legal JSON-lines
        # output) parsed fine and raised AttributeError at msg.get,
        # escaping check() and _run_cargo_syntax_check into verify_file
        # with no belt anywhere on the path — the whole Rust syntax
        # verification for the unit died as a raised exception instead
        # of the honest checked=False abstain. Counted-torn, never a
        # raise (the canonical reader's shape law).
        if not isinstance(msg, dict):
            torn_fragments += 1
            continue
        if msg.get("reason") != "compiler-message":
            continue
        inner = msg.get("message", {})
        spans = inner.get("spans", [])
        # RR-F-29: only THIS file's compiler messages — cargo emits the
        # whole workspace's build output, and a sibling crate's
        # pre-existing error attributed to the resolved file rejected
        # valid resolutions (the multi-crate shape: resolve crates/core,
        # cargo reports crates/server's break, core's candidate dies).
        # Filter only messages whose spans NAME files and none match
        # (span-less text — linker/summary — is file-agnostic and kept,
        # as are spans carrying no file evidence at all).
        if path:
            named = [sp.get("file_name", "") for sp in spans
                     if sp.get("file_name")]
            if named and not any(
                    _span_file_matches(f, path) for f in named):
                continue
        line_no = 0
        col = 0
        # Prefer the primary span.
        for sp in spans:
            if sp.get("is_primary"):
                line_no = int(sp.get("line_start", 1)) - 1  # cargo is 1-based
                col = int(sp.get("column_start", 1)) - 1
                break
        diags.append(
            Diagnostic(
                severity=str(inner.get("level", "warning")).lower(),
                message=str(inner.get("message", "")),
                line=line_no,
                column=col,
                code=str((inner.get("code") or {}).get("code", "")),
                source="cargo",
            )
        )
    # RR43-34 (RF-899): the torn count rides with the diagnostics — a
    # reader whose output decides a verdict treats torn fragments as a
    # NAMED refusal, never as success-by-default (see _check_cargo).
    return diags, torn_fragments


def _first_error_line(stderr: str) -> str:
    """Return the first actionable ``error:`` line of cargo's stderr.

    When cargo aborts before emitting any JSON (an unparseable manifest, a
    missing manifest, a build-script crash), the diagnostic lands on stderr in
    the human-readable form ``error: <message>`` followed by a ``--> file:line``
    caret block. The first ``error:`` line is the actionable message (the caret
    block is just location noise). Falls back to the first non-empty line.
    """
    for line in stderr.splitlines():
        s = line.strip()
        if s.startswith("error"):
            # Drop a trailing ``;``/``.`` and normalize whitespace.
            return s
    for line in stderr.splitlines():
        if line.strip():
            return line.strip()
    return ""


def _parse_rust_analyzer_output(stdout: str, tmp_path: str) -> list[Diagnostic]:
    """Parse ``rust-analyzer diagnostics`` text output.

    The CLI emits lines like ``<file>:<line>:<col>: <severity>: <message>``
    — a colon after the column, before the severity. This is a best-effort
    parse; the cargo JSON path is preferred when available.
    """
    diags: list[Diagnostic] = []
    # Verdict-gate readers split on "\n" ONLY (the cargo reader's law):
    # splitlines() also tears at U+2028/\x0c, and a diagnostic message
    # carrying a wide boundary breaks mid-message — the tail fragment
    # carries no path prefix of its own and is dropped silently.
    for line in stdout.split("\n"):
        line = line.strip()
        if not line or tmp_path not in line:
            continue
        # Strip the file prefix.
        rest = line.split(":", 3)
        if len(rest) < 4:
            continue
        try:
            ln = int(rest[1]) - 1 if rest[1].isdigit() else 0
            col = int(rest[2]) - 1 if rest[2].isdigit() else 0
        except (ValueError, IndexError):
            ln, col = 0, 0
        msg_part = rest[3].strip()
        # RR37-05: severity is POSITIONAL (the docstring's own grammar:
        # ``<file>:<line>:<col>: <severity>: <message>``) — the old
        # substring find promoted a warning saying "error-prone" to an
        # error and truncated its text at the match.
        severity = "warning"
        message = msg_part
        m = re.match(r"(error|warning)\b:?\s*(.*)", msg_part,
                     re.IGNORECASE | re.DOTALL)
        if m:
            severity = m.group(1).lower()
            message = m.group(2).strip()
        diags.append(
            Diagnostic(
                severity=severity,
                message=message,
                line=ln,
                column=col,
                source="rust-analyzer",
            )
        )
    return diags


# ---------------------------------------------------------------------------
# Dispatch + helpers
# ---------------------------------------------------------------------------


def runner_for(language: str | None, *, config: "LspConfig | None" = None) -> LspRunner | None:
    """Return an LspRunner for ``language`` or None if unsupported.

    ``config`` supplies tool paths; when None, defaults are used. The caller is
    responsible for deciding whether to actually invoke the runner (based on
    config flags). Returning a runner does not guarantee the tool is installed
    — the runner reports ``checked=False`` if the binary is missing at run time.
    """
    from capybase.langs import canonical_language
    language = canonical_language(language)  # RR36-09: "py"/"rs" aliases
    if language == "python":
        path = (config.pyright_path if config else "pyright")
        return PyrightRunner(path)
    if language == "rust":
        return RustAnalyzerRunner(
            rust_analyzer_path=config.rust_analyzer_path if config else "rust-analyzer",
            cargo_path=config.cargo_path if config else "cargo",
        )
    return None


def _resolve(cmd: str) -> str | None:
    """Return the executable path if ``cmd`` is runnable, else None."""
    # Allow absolute paths and PATH lookups. Do NOT run the binary — just check
    # it exists, so a missing tool is cheap to detect.
    if os.path.isabs(cmd):
        return cmd if os.path.isfile(cmd) and os.access(cmd, os.X_OK) else None
    from shutil import which

    return which(cmd)


def _has_cargo_manifest(repo_root: str) -> bool:
    return (Path(repo_root) / "Cargo.toml").exists()


def nearest_cargo_manifest_dir(repo_root: str, path: str) -> Path | None:
    """The directory of the nearest ``Cargo.toml`` enclosing ``path``.

    Walks upward from ``path`` toward ``repo_root``, returning the innermost
    directory that contains a ``Cargo.toml``. Handles Cargo WORKSPACES (multiple
    crates each in a subdirectory, no root manifest) — the common layout where
    ``_has_cargo_manifest(repo_root)`` wrongly returns False. Returns None when
    there's no manifest between the file and the root (a loose ``.rs``).

    Bounded by ``repo_root``: never consults a manifest above the project root
    (an outer workspace can't leak in). Used by the Rust syntax check to decide
    whether to run crate-aware ``cargo check`` (and from which directory) instead
    of the standalone-rustc fallback that false-positives on ``crate::`` paths.
    """
    root = Path(repo_root).resolve()
    # ``path`` is repo-relative (e.g. "member/src/leaf.rs"); join onto repo_root
    # before resolving so it doesn't get anchored to the process cwd. An absolute
    # path is also accepted (used as-is).
    p = Path(path)
    start = (root / p) if not p.is_absolute() else p
    start = start.resolve()
    try:
        start.relative_to(root)
    except ValueError:
        return None  # path not under root → no walk
    cur = start.parent if start.is_file() else start
    chain: list[Path] = []
    while cur not in chain:
        chain.append(cur)
        if (cur / "Cargo.toml").is_file():
            return cur
        if cur == root:
            break
        cur = cur.parent
    return None


def run_clippy(
    repo_root: str, *, cargo_path: str = "cargo", deny_warnings: bool = True,
    timeout: int = 180,
) -> Diagnostics:
    """Run ``cargo clippy`` on the crate and return its diagnostics.

    Clippy emits the SAME ``--message-format=json`` format as ``cargo check``
    (``reason: compiler-message`` with ``message.level``/``message.message``),
    so diagnostics parse identically via ``_parse_cargo_messages``. By default
    ``-D warnings`` is passed so lint findings surface as errors (clippy
    otherwise exits 0 even with warnings); pass ``deny_warnings=False`` to keep
    them as warnings. Runs against the CURRENT worktree state — the caller
    (Phase B) has already written every resolved file, so the whole crate is
    checked. Returns ``checked=False`` (never raises) when cargo is absent,
    there's no Cargo.toml, or the invocation fails.
    """
    cargo = _resolve(cargo_path)
    if cargo is None:
        return Diagnostics(checked=False, tool="clippy")
    if _has_cargo_manifest(repo_root):
        return _run_clippy_at(cargo, repo_root,
                              deny_warnings=deny_warnings,
                              timeout=timeout)
    # RR19-54: a multi-crate WORKSPACE without a root manifest — the
    # module's own nearest_cargo_manifest_dir exists because this layout
    # is common. Running cargo from the manifest-less root would error
    # (and read as a run), so clippy runs from each member crate's
    # manifest dir and the diagnostics merge.
    # RR23-18: the manifest sweep must PRUNE, not sweep — a built
    # Rust tree carries hundreds of GENERATED manifests under
    # target/ (build-script out dirs), and vendor/node_modules
    # trees carry their own; probing each read as lock contention
    # and false failures (probe pre-fix: 1 real crate + 50
    # target/debug/build/*/Cargo.toml = 51 member dirs, 50 bogus
    # clippy runs). The exclusion law follows cargo's OWN package
    # discovery: hidden directories (.git, .cargo, ...) are never
    # members, and the named build/dependency trees are not either.
    _excluded = {"target", "node_modules", "vendor"}
    root_p = Path(repo_root)
    found_dirs: set = set()
    for p in root_p.glob("**/Cargo.toml"):
        rel = p.relative_to(root_p)
        if any(part in _excluded
               or part.startswith(".") for part in rel.parts):
            continue
        found_dirs.add(p.parent)
    member_dirs = sorted(found_dirs)
    if not member_dirs:
        return Diagnostics(checked=False, tool="clippy")
    merged: list[Diagnostic] = []
    checked_any = False
    for d in member_dirs:
        r = _run_clippy_at(cargo, str(d),
                           deny_warnings=deny_warnings,
                           timeout=timeout)
        checked_any = checked_any or r.checked
        merged.extend(r.diagnostics)
    return Diagnostics(checked=checked_any, tool="clippy",
                       diagnostics=merged)


def _run_clippy_at(cargo: str, cwd: str, *, deny_warnings: bool,
                   timeout: int) -> Diagnostics:
    argv = [cargo, "clippy", "--message-format=json", "--quiet"]
    if deny_warnings:
        argv += ["--", "-D", "warnings"]
    try:
        # RR39-09's stdin wall + RR57-78's session kill
        proc, _timed_out = _run_bounded(argv, timeout=timeout, cwd=cwd)
    except (FileNotFoundError, UnicodeError):
        # RR37-05: the three sibling runners' tuple — text=True
        # strict-decodes and raises UnicodeDecodeError from inside the
        # call; the docstring's "never raises" leg now holds here too.
        return Diagnostics(checked=False, tool="clippy")
    if _timed_out:
        return Diagnostics(checked=False, tool="clippy")
    # Clippy always produces JSON regardless of exit code; parse the messages.
    diags, _torn_clippy = _parse_cargo_messages(proc.stdout, "")
    # RR43-34: the clippy twin had NO fallback at all — a torn stream
    # read as whatever notes survived. Same law as _check_cargo: torn +
    # no errors + a non-zero exit is a named refusal, never clean (an
    # exit-0 run with stray non-JSON lines still reads clean — cargo's
    # own exit code is the honest verdict when it is zero).
    if (_torn_clippy
            and proc.returncode != 0
            and not any(d.severity == "error" for d in diags)):
        diags.append(Diagnostic(
            severity="error",
            message=(f"clippy output torn ({_torn_clippy} unparseable "
                     "fragments) — verdict withheld, not clean"),
            line=0, column=0, code="", source="cargo"))
    return Diagnostics(checked=True, tool="clippy", diagnostics=diags)


@dataclass
class LspConfig:
    """Paths and toggles for the LSP runners."""

    pyright_path: str = "pyright"
    rust_analyzer_path: str = "rust-analyzer"
    cargo_path: str = "cargo"
    enable_lsp_diagnostics: bool = False
    enable_shadow_tests: bool = False
