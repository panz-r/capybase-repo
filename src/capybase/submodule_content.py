"""SUBMODULE CONTENT FOR MATERIALIZED TREES — populated only when a
build calls for it, and never at the expense of an existing checkout.

A case tree materializes from ``git archive`` (or a real-ancestry
checkout); neither carries submodule content, so a build whose
configure demands it (clickhouse's "Submodules are not initialized",
protobuf's era third_party/utf8_range) dies before any gate exists.

WHEN IT IS CALLED FOR: only after a build step FAILED, and only on
evidence in that failure's own output. An explicit submodule demand
("not initialized", "git submodule update --init") asks for every
unpopulated declared submodule — the ``git submodule update --init``
equivalent (nested ones become eligible once their parent is
populated, the next round's ``--recursive``). A failure that names an
unpopulated submodule's path asks for that submodule alone.

THE LOCAL-WORK LAW: nothing that already exists is modified. The
``git submodule`` porcelain is never invoked — ``update`` without a
pathspec moves EVERY initialized submodule's HEAD to the recorded
commit (a detached HEAD's local commits become unreachable;
uncommitted changes ride along or abort the checkout) — and nothing
here checks out, resets, cleans, or fetches into anyone's working
tree:
  - objects land in a BARE cache owned by the caller (one repository
    per URL, fetched by commit at depth 1) — never the dataset clone,
    never a checkout;
  - content is extracted only into a target that is ABSENT or an
    EMPTY directory inside the repo; an initialized checkout (a .git
    inside), a non-empty directory, a symlink, a file, or tracked
    content under the path is left exactly as found;
  - a failed extraction removes only what it wrote;
  - a before/after snapshot of the repo's tracked status and HEAD and
    of every existing checkout's HEAD and status is the tripwire: any
    difference is reported, never silent.
The written directories stay invisible to git: under a gitlink git
never looks inside an unpopulated path, and a path with no gitlink in
the index is added to info/exclude before anything is written.

GUARDS: a free-space floor on both filesystems, checked before every
fetch and every extraction; one wall-clock budget across all rounds;
network URLs only (file:// and local paths, transport helpers, and
option-shaped or control-character URLs are refused, and
GIT_ALLOW_PROTOCOL repeats the refusal inside git); no terminal
prompts; a per-URL lock on the cache; archive members that would land
outside their target are skipped and counted.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import posixpath
import re
import shutil
import signal
import subprocess
import tarfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from capybase.git_backend import run_git_bytes, session_git_env
from capybase.lookahead import plumbing_env

#: the AGENTS.md headroom: never extract or fetch below this much free
DEFAULT_MIN_FREE_BYTES = 10 * 1024 ** 3
DEFAULT_BUDGET_S = 900.0
DEFAULT_ROUNDS = 3
#: one fetch's own wall inside the budget
FETCH_WALL_S = 600.0
#: local plumbing (status on an 89k-file tree included)
LOCAL_WALL_S = 300.0
MARKER_NAME = "capybase-submodules.json"
_NETWORK_PROTOCOLS = "https:http:git:ssh"

_DEMAND_RE = re.compile(
    r"submodules?\b[^\n]{0,80}?\bnot\b[^\n]{0,20}?"
    r"(?:initiali[sz]ed|checked[ -]out|cloned|populated)"
    r"|git\s+submodule\s+(?:update|init)\b"
    r"|--recurse-submodules\b",
    re.IGNORECASE)
_NET_URL_RE = re.compile(
    r"^(?:https?|git|ssh)://(?:[\w.+%-]+@)?[A-Za-z0-9][\w.-]*(?::\d+)?/\S+$",
    re.IGNORECASE)
_SCP_URL_RE = re.compile(r"^[\w.+-]+@[A-Za-z0-9][\w.-]*:[^\s/-]\S*$")


@dataclass(frozen=True)
class Gitlink:
    """One declared submodule: repo-relative path, recorded commit,
    absolute URL ("" when .gitmodules does not declare one)."""

    path: str
    sha: str
    url: str = ""


@dataclass
class PopulateResult:
    populated: list = field(default_factory=list)    # paths written
    declined: list = field(default_factory=list)     # (path, reason)
    left_alone: list = field(default_factory=list)   # (path, reason)
    nested: list = field(default_factory=list)       # Gitlinks found inside
    #: (path, reason) — the link's content landed and it is populated;
    #: the links nested inside it could not be read
    nested_unreadable: list = field(default_factory=list)
    #: (path, reason) — the link's content landed and it is populated;
    #: the marker recording that could not be written
    marker_unwritten: list = field(default_factory=list)
    skipped_members: int = 0
    tripwire: str = ""
    wall_s: float = 0.0


@dataclass
class RoundsOutcome:
    """``rebuilt``: the last rebuild's raw result (None when no round
    populated anything — the caller's original failure stands)."""

    ok: bool = False
    rebuilt: object = None
    diag: dict | None = None


def _local(repo, *args, timeout=LOCAL_WALL_S):
    # literal pathspecs: a submodule path holding `*` or `[` is a name
    # (the glob reading would also match siblings — false refusals)
    env = {**plumbing_env(), "GIT_LITERAL_PATHSPECS": "1"}
    return run_git_bytes(repo, *args, env=env, timeout=timeout)


def _killpg(proc) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)


def _run_network(cmd, *, timeout, env):
    """A network command in its own session: on the wall the WHOLE
    group dies (git fetch's remote helpers and ssh are children)."""
    proc = subprocess.Popen(
        cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, start_new_session=True)
    try:
        out, err = proc.communicate(timeout=max(1.0, timeout))
    except subprocess.TimeoutExpired:
        _killpg(proc)
        out, err = proc.communicate()
        return subprocess.CompletedProcess(
            cmd, -signal.SIGKILL, out, (err or b"") + b"\n[wall reached]")
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def _text(raw) -> str:
    """A command's MESSAGE text: undecodable bytes become U+FFFD."""
    return (raw or b"").decode("utf-8", "replace")


def _path_text(raw) -> str:
    """A ``-z`` listing of PATHS, decoded so that every raw byte survives:
    a path that is not UTF-8 rides as lone surrogates and goes back to
    its byte through the filesystem encoding. The message decode above
    minted U+FFFD into a path key, and the extraction then wrote under a
    directory that matched nothing in the index."""
    return (raw or b"").decode("utf-8", "surrogateescape")


def _tail(raw, n=160) -> str:
    return " ".join(_text(raw).split())[-n:]


def _free_bytes(path) -> int:
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return 0


# --------------------------------------------------------------------------
# what the tree declares
# --------------------------------------------------------------------------


def _index_gitlinks(repo) -> list[tuple[str, str]]:
    r = _local(repo, "ls-files", "-s", "-z")
    out = []
    for rec in _path_text(r.stdout).split("\0"):
        meta, _, path = rec.partition("\t")
        bits = meta.split()
        if len(bits) == 3 and bits[0] == "160000" and bits[2] == "0":
            out.append((path, bits[1]))
    return out


def _tree_gitlinks(repo, treeish: str) -> list[tuple[str, str]]:
    r = _local(repo, "ls-tree", "-r", "-z", treeish)
    if r.returncode != 0:
        return []
    out = []
    for rec in _path_text(r.stdout).split("\0"):
        meta, _, path = rec.partition("\t")
        bits = meta.split()
        if len(bits) == 3 and bits[0] == "160000" and bits[1] == "commit":
            out.append((path, bits[2]))
    return out


def _gitmodules_urls(repo, source_args: list[str]) -> dict[str, str]:
    """path -> url from a .gitmodules, read by git's own config parser
    (quoting and continuation lines are git's business, not a regex's)."""
    r = _local(repo, "config", "-z", *source_args, "--get-regexp",
               r"^submodule\..*\.(path|url)$")
    if r.returncode != 0:
        return {}
    by_name: dict[str, dict[str, str]] = {}
    for rec in _path_text(r.stdout).split("\0"):
        key, _, value = rec.partition("\n")
        if not key.startswith("submodule.") or "." not in key[10:]:
            continue
        name, _, attr = key[10:].rpartition(".")
        by_name.setdefault(name, {})[attr] = value
    return {d["path"]: d.get("url", "") for d in by_name.values()
            if d.get("path")}


def resolve_url(url: str, base: str) -> str:
    """git's relative-URL rule: ``./x`` and ``../x`` resolve against the
    superproject's remote URL treated as a directory. No base, no URL."""
    if not url.startswith(("./", "../")):
        return url
    if not base:
        return ""
    base = base.rstrip("/")
    m = re.match(r"^([a-z][a-z0-9+.-]*://[^/]+)(/.*)?$", base, re.IGNORECASE)
    if m:
        root, path = m.group(1), m.group(2) or "/"
    else:
        m = re.match(r"^([\w.+-]+@[\w.-]+:)(.*)$", base)
        if not m:
            return ""
        root, path = m.group(1), "/" + m.group(2)
    joined = posixpath.normpath(posixpath.join(path, url))
    if root.endswith(":"):
        joined = joined.lstrip("/")
    return root + joined


def read_gitlinks(repo, *, source=None, treeish: str = "",
                  base_url: str = "") -> list[Gitlink]:
    """The tree's declared submodules. A real-ancestry tree carries its
    gitlinks in the index; an archived tree carries none, so the
    archived commit's own tree in ``source`` is read instead. URLs come
    from the repo's .gitmodules (the archive carries it)."""
    entries = _index_gitlinks(repo)
    if not entries and source is not None and treeish:
        entries = _tree_gitlinks(source, treeish)
    if not entries:
        return []
    gm = Path(repo) / ".gitmodules"
    urls = (_gitmodules_urls(repo, ["--file", str(gm)])
            if gm.is_file() else {})
    return [Gitlink(path, sha, resolve_url(urls.get(path, ""), base_url))
            for path, sha in entries]


# --------------------------------------------------------------------------
# when it is called for
# --------------------------------------------------------------------------


def _path_refusal(rel: str) -> str:
    parts = PurePosixPath(rel).parts
    if (not rel or rel.startswith("/") or "\\" in rel
            or any(p in ("", ".", "..") for p in parts)):
        return "unsafe path — refused"
    return ""


def _unpopulated(repo: Path, rel: str) -> bool:
    if _path_refusal(rel):
        return False
    t = repo / rel
    if t.is_symlink():
        return False
    if not t.exists():
        return True
    return t.is_dir() and not any(t.iterdir())


def _names_path(output: str, rel: str, repo: Path) -> bool:
    """The failure output names this repo's path: its absolute form, or
    the repo-relative form standing alone (never as the tail of some
    other absolute path — a bare `lib` submodule is not named by
    `/usr/lib/...`)."""
    end = r"(?=$|[\s'\"`)/:,;])"
    roots = {str(repo), str(repo.resolve())}
    if any(re.search(re.escape(f"{r}/{rel}") + end, output, re.MULTILINE)
           for r in roots):
        return True
    return re.search(r"(?:^|[\s'\"`(=])" + re.escape(rel) + end,
                     output, re.MULTILINE) is not None


def demanded(output: str, links, repo) -> tuple[str, list]:
    """WHEN IT IS CALLED FOR: ``("explicit", every unpopulated link)``
    on a submodule demand in the failure output; ``("path", the
    unpopulated links whose paths it names)``; else ``("", [])``."""
    repo = Path(repo)
    pending = [lk for lk in links if _unpopulated(repo, lk.path)]
    if not pending or not output:
        return "", []
    if _DEMAND_RE.search(output):
        return "explicit", pending
    named = [lk for lk in pending if _names_path(output, lk.path, repo)]
    return ("path", named) if named else ("", [])


# --------------------------------------------------------------------------
# the guards
# --------------------------------------------------------------------------


def vet_url(url: str, *, allow_local: bool = False) -> str:
    """The empty string when the URL may be fetched, else the refusal."""
    if not url:
        return "no URL declared in .gitmodules"
    if url.startswith("-") or any(ord(c) < 32 or ord(c) == 127 for c in url):
        return "malformed URL refused"
    if _NET_URL_RE.match(url) or _SCP_URL_RE.match(url):
        return ""
    if allow_local and os.path.isabs(url) and "::" not in url:
        return ""
    return ("not a network URL — file://, local paths and transport "
            "helpers are refused")


def _target_refusal(repo: Path, rel: str) -> str:
    """The empty string when ``rel`` may be written: absent or an
    empty directory, reached through real directories only, with
    nothing tracked beneath it."""
    why = _path_refusal(rel)
    if why:
        return why
    cur = repo
    for part in PurePosixPath(rel).parts[:-1]:
        cur = cur / part
        if cur.is_symlink():
            return "a symlinked parent — left as found"
        if cur.exists() and not cur.is_dir():
            return "a non-directory parent — left as found"
        if (cur / ".git").exists() or (cur / ".git").is_symlink():
            return "inside an existing checkout — never touched"
    t = repo / rel
    if t.is_symlink():
        return "a symlink — left as found"
    if t.exists():
        if not t.is_dir():
            return "not a directory — left as found"
        if (t / ".git").exists() or (t / ".git").is_symlink():
            return "an initialized checkout — never touched"
        if any(t.iterdir()):
            return "not empty — never overwritten"
    r = _local(repo, "ls-files", "-z", "--", rel)
    if any(p and p != rel for p in _path_text(r.stdout).split("\0")):
        return "tracked content under the path — left as found"
    return ""


def _status_map(raw: str) -> dict[str, str]:
    """porcelain v1 -z → {path: XY}; a rename/copy record's second
    field (the source path) is consumed with it."""
    fields = raw.split("\0")
    out: dict[str, str] = {}
    i = 0
    while i < len(fields):
        rec = fields[i]
        i += 1
        if len(rec) < 4:
            continue
        xy, path = rec[:2], rec[3:]
        out[path] = xy
        if "R" in xy or "C" in xy:
            i += 1
    return out


#: the per-checkout dirty-file count whose CONTENT is hashed; past it the
#: snapshot keeps names and sizes (a regression still moves those)
_FINGERPRINT_MAX_FILES = 2000


def _file_mark(path: Path, full: bool):
    try:
        if path.is_symlink():
            return ("link", os.readlink(path))
        if not path.is_file():
            return ("absent",)
        if not full:
            st = path.stat()
            return ("size", st.st_size, st.st_mtime_ns)
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return ("sha", h.hexdigest())
    except OSError as exc:
        return ("error", type(exc).__name__)


def _checkout_mark(t: Path) -> tuple:
    """An existing checkout's HEAD, its full status, and the CONTENT of
    every file that status lists — an already-modified file rewritten
    again keeps its ` M`, so the status alone cannot see it."""
    head = _text(_local(t, "rev-parse", "-q", "--verify", "HEAD").stdout)
    raw = _path_text(_local(t, "status", "--porcelain=v1", "-z",
                            "--untracked-files=all").stdout)
    dirty = sorted(_status_map(raw))
    full = len(dirty) <= _FINGERPRINT_MAX_FILES
    return (head.strip(), raw,
            tuple((p, _file_mark(t / p, full)) for p in dirty))


def _dir_mark(t: Path, rel: str) -> tuple:
    """A non-empty declared directory with no checkout (someone's files
    under an unpopulated gitlink — invisible to git — or an earlier
    round's content): every file's repo-relative name, size and
    mtime."""
    out = []
    for root, dirs, files in os.walk(t):
        dirs.sort()
        for name in sorted(files):
            p = Path(root, name)
            out.append((f"{rel}/{p.relative_to(t).as_posix()}",
                        _file_mark(p, False)))
    return ("dir", tuple(out))


def _snapshot(repo: Path, links) -> dict:
    """The tripwire's evidence: the repo's tracked status and HEAD;
    every existing checkout's HEAD, status, and dirty-file content
    (uncommitted work is exactly what must survive); and every other
    non-empty declared directory's file listing."""
    st = _local(repo, "status", "--porcelain=v1", "-z",
                "--untracked-files=no", "--ignore-submodules=none")
    head = _local(repo, "rev-parse", "-q", "--verify", "HEAD")
    checkouts = {}
    for lk in links:
        t = repo / lk.path
        if _path_refusal(lk.path) or t.is_symlink() or not t.is_dir():
            continue
        if (t / ".git").exists():
            checkouts[lk.path] = _checkout_mark(t)
        elif any(t.iterdir()):
            checkouts[lk.path] = _dir_mark(t, lk.path)
    return {"status": _status_map(_path_text(st.stdout)),
            "head": _text(head.stdout).strip(), "checkouts": checkouts}


def _tripwire(before: dict, after: dict, written=()) -> str:
    """The empty string when nothing pre-existing changed. Exempt:
    a written path's OWN status line (an absent gitlink directory
    reads ` D` until its content lands) and its own new listing, and
    a parent listing's entries under a written path (an earlier
    round's content gaining its nested submodule). Anything tracked
    BENEATH a written path
    stays watched."""
    written = set(written)

    def _under(path):
        return any(path.startswith(w + "/") for w in written)

    def _mark(v):
        if isinstance(v, tuple) and v[:1] == ("dir",):
            return ("dir", tuple(e for e in v[1] if not _under(e[0])))
        return v

    st_b = {p: v for p, v in before["status"].items() if p not in written}
    st_a = {p: v for p, v in after["status"].items() if p not in written}
    co_b = {p: _mark(v) for p, v in before["checkouts"].items()
            if p not in written}
    co_a = {p: _mark(v) for p, v in after["checkouts"].items()
            if p not in written}
    changed = sorted(p for p in set(co_b) | set(co_a)
                     if co_b.get(p) != co_a.get(p))
    bits = []
    if before["head"] != after["head"]:
        bits.append("HEAD moved")
    if st_b != st_a:
        moved = sorted(p for p in set(st_b) | set(st_a)
                       if st_b.get(p) != st_a.get(p))
        bits.append("tracked status changed: " + ", ".join(moved[:5]))
    if changed:
        bits.append("existing content changed: " + ", ".join(changed[:5]))
    return "; ".join(bits)


# --------------------------------------------------------------------------
# the cache (objects) and the extraction (content)
# --------------------------------------------------------------------------


def _cache_repo(cache_dir: Path, url: str) -> Path:
    tail = re.sub(r"[^A-Za-z0-9._-]+", "_",
                  url.split("://", 1)[-1]).strip("_")[-60:]
    from capybase.carrier import carrier_key
    digest = hashlib.sha256(carrier_key(url)).hexdigest()[:12]
    return cache_dir / f"{tail}-{digest}.git"


@contextlib.contextmanager
def _locked(lock_path: Path, deadline: float):
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o644)
    got = False
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                got = True
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.5)
        yield got
    finally:
        if got:
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _has_commit(cache: Path, sha: str) -> bool:
    return _local(cache, "cat-file", "-e", f"{sha}^{{commit}}").returncode == 0


def _network_env(allow_local: bool) -> dict:
    env = session_git_env()
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never",
               GIT_ALLOW_PROTOCOL=(_NETWORK_PROTOCOLS + ":file"
                                   if allow_local else _NETWORK_PROTOCOLS))
    env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes")
    return env


def _fetch(cache: Path, url: str, refspecs: list[str], extra: list[str],
           deadline: float, allow_local: bool):
    cmd = ["git", "-C", str(cache), "fetch", "--quiet", "--no-tags",
           "--no-write-fetch-head", "--no-recurse-submodules", *extra,
           "--", url, *refspecs]
    return _run_network(
        cmd, env=_network_env(allow_local),
        timeout=min(FETCH_WALL_S, deadline - time.monotonic()))


def _ref_at(url: str, sha: str, deadline: float, allow_local: bool) -> str:
    """The branch or tag whose tip IS ``sha`` (a peeled annotated tag
    counts), from the remote's ref advertisement — "" when none."""
    r = _run_network(
        ["git", "ls-remote", "--", url], env=_network_env(allow_local),
        timeout=min(FETCH_WALL_S, deadline - time.monotonic()))
    if r.returncode != 0:
        return ""
    for line in _text(r.stdout).splitlines():
        oid, _, ref = line.partition("\t")
        if oid == sha and ref.startswith(("refs/heads/", "refs/tags/")):
            return ref[:-3] if ref.endswith("^{}") else ref
    return ""


def ensure_commit(cache_dir, url: str, sha: str, *, deadline: float,
                  min_free_bytes: int = DEFAULT_MIN_FREE_BYTES,
                  allow_local: bool = False) -> tuple[Path | None, str]:
    """The commit's objects in the URL's cache repository, by a depth-1
    fetch BY COMMIT (pinned under refs/capybase/pin/). A server that
    refuses unadvertised objects is asked for the one branch or tag
    whose tip is the commit, also at depth 1 — never a history
    download. Returns ``(cache_repo, "")`` or ``(None, reason)``."""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache = _cache_repo(cache_dir, url)
    with _locked(cache.with_suffix(".lock"), deadline) as got:
        if not got:
            return None, "cache lock not acquired within the budget"
        if not (cache / "HEAD").exists():
            r = _local(cache_dir, "init", "--bare", "-q", str(cache))
            if r.returncode != 0:
                return None, f"cache init failed: {_tail(r.stderr)}"
        if _has_commit(cache, sha):
            return cache, ""
        pin = f"refs/capybase/pin/{sha}"
        for attempt in ("by-commit", "by-ref"):
            if _free_bytes(cache) < min_free_bytes:
                return None, ("low disk at the cache — below the "
                              "free-space floor")
            if time.monotonic() >= deadline:
                return None, "budget exhausted before the fetch"
            if attempt == "by-commit":
                r = _fetch(cache, url, [f"+{sha}:{pin}"], ["--depth=1"],
                           deadline, allow_local)
            else:
                ref = _ref_at(url, sha, deadline, allow_local)
                if not ref:
                    return None, (
                        f"commit {sha[:12]} not fetchable by commit and no "
                        f"branch or tag points at it: {_tail(r.stderr)}")
                r = _fetch(cache, url, [f"+{ref}:{pin}"], ["--depth=1"],
                           deadline, allow_local)
            if _has_commit(cache, sha):
                return cache, ""
        return None, f"commit {sha[:12]} not fetchable: {_tail(r.stderr)}"


def _first_missing(repo: Path, rel: str) -> Path | None:
    cur = repo
    for part in PurePosixPath(rel).parts:
        cur = cur / part
        if not cur.exists():
            return cur
    return None


def _remove_written(repo: Path, rel: str, first_missing: Path | None) -> None:
    """Only what the extraction wrote: everything under the first path
    component that did not exist, or else the (verified empty) target's
    children."""
    if first_missing is not None:
        shutil.rmtree(first_missing, ignore_errors=True)
        return
    t = repo / rel
    if t.is_dir() and not t.is_symlink():
        for child in list(t.iterdir()):
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child, ignore_errors=True)
            else:
                with contextlib.suppress(OSError):
                    child.unlink()


def _extract(cache: Path, sha: str, repo: Path, rel: str,
             deadline: float) -> tuple[bool, str, int]:
    first_missing = _first_missing(repo, rel)
    target = repo / rel
    target.mkdir(parents=True, exist_ok=True)
    skipped = [0]

    def _member_filter(member, dest):
        try:
            return tarfile.data_filter(member, dest)
        except tarfile.FilterError:
            skipped[0] += 1
            return None

    proc = subprocess.Popen(
        ["git", "-C", str(cache), "archive", "--format=tar", sha],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL, env=plumbing_env(),
        start_new_session=True)
    timer = threading.Timer(max(1.0, deadline - time.monotonic()),
                            _killpg, [proc])
    timer.start()
    err = ""
    try:
        with tarfile.open(fileobj=proc.stdout, mode="r|") as tf:
            tf.extractall(target, filter=_member_filter)
        rc = proc.wait()
        if rc != 0:
            err = f"git archive rc={rc}: {_tail(proc.stderr.read())}"
    except (tarfile.TarError, OSError, EOFError) as exc:
        err = f"extraction failed: {type(exc).__name__}: {str(exc)[:120]}"
    finally:
        timer.cancel()
        if proc.poll() is None:
            _killpg(proc)
            proc.wait()
        for pipe in (proc.stdout, proc.stderr):
            with contextlib.suppress(OSError):
                pipe.close()
    if err:
        _remove_written(repo, rel, first_missing)
        return False, err, skipped[0]
    return True, "", skipped[0]


def _gitignore_escape(rel: str) -> str:
    esc = re.sub(r"([\\*?\[])", r"\\\1", rel)
    if esc[:1] in ("!", "#"):
        esc = "\\" + esc
    return re.sub(r" (?= *$)", r"\\ ", esc)


def _git_dir(repo: Path) -> Path | None:
    r = _local(repo, "rev-parse", "--absolute-git-dir")
    return (Path(_path_text(r.stdout).strip()) if r.returncode == 0
            else None)


def _hide(repo: Path, gitdir: Path, rel: str) -> bool:
    """A path with no gitlink in the index would read as untracked:
    excluded BEFORE anything is written. Returns whether THIS call
    appended the rule — the failure path removes only the line it
    added (a rule that was already there is not ours to take away)."""
    r = _local(repo, "ls-files", "-s", "-z", "--", rel)
    if any(rec.startswith("160000 ") and rec.endswith("\t" + rel)
           for rec in _path_text(r.stdout).split("\0")):
        return False
    info = gitdir / "info"
    info.mkdir(parents=True, exist_ok=True)
    exclude = info / "exclude"
    # Written as bytes: a path that is not UTF-8 rides as lone surrogates
    # and has to reach the file as its own.
    line = ("/" + _gitignore_escape(rel) + "/").encode(
        "utf-8", "surrogateescape")
    existing = exclude.read_bytes() if exclude.exists() else b""
    if line not in existing.splitlines():
        with open(exclude, "ab") as fh:
            if existing and not existing.endswith(b"\n"):
                fh.write(b"\n")
            fh.write(line + b"\n")
        return True
    return False


def _unhide(gitdir: Path, rel: str) -> None:
    """Remove the hide line a failed extraction's _hide appended —
    the undo takes the rule as well as the tree, or everything later
    created under the path stays invisible to `git status` (and
    skipped by `git add .`) for the life of the case repository.
    Only the caller-passed appended-this-run line is removed; a rule
    that was already in the file stays."""
    exclude = gitdir / "info" / "exclude"
    if not exclude.exists():
        return
    line = ("/" + _gitignore_escape(rel) + "/").encode(
        "utf-8", "surrogateescape")
    lines = exclude.read_bytes().splitlines(keepends=True)
    kept = [ln for ln in lines if ln.rstrip(b"\r\n") != line]
    if len(kept) != len(lines):
        # The file is the user's own: the take-back goes down by the
        # artifact-write law, so a write that fails leaves every rule
        # that stood there standing (an in-place write truncated them
        # away before the first byte landed).
        from capybase.atomic_io import atomic_write_bytes
        atomic_write_bytes(exclude, b"".join(kept))


def _record(gitdir: Path, rel: str, sha: str) -> None:
    marker = gitdir / MARKER_NAME
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    data.setdefault("populated", {})[rel] = sha
    tmp = marker.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(data, indent=1, sort_keys=True),
                       encoding="utf-8")
        os.replace(tmp, marker)
    finally:
        # the artifact law's cleanup leg: a failed write must not
        # litter the fixed .tmp name for the next run to trip on
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass   # a rival's replace already took it; nothing ours


def _nested(cache: Path, sha: str, prefix: str, url: str) -> list[Gitlink]:
    entries = _tree_gitlinks(cache, sha)
    if not entries:
        return []
    urls = _gitmodules_urls(cache, ["--blob", f"{sha}:.gitmodules"])
    return [Gitlink(f"{prefix}/{p}", s, resolve_url(urls.get(p, ""), url))
            for p, s in entries]


# --------------------------------------------------------------------------
# the entry points
# --------------------------------------------------------------------------


def populate(repo, links, *, cache_dir, watch=None,
             min_free_bytes: int = DEFAULT_MIN_FREE_BYTES,
             budget_s: float = DEFAULT_BUDGET_S,
             deadline: float | None = None, jobs: int = 1,
             allow_local_urls: bool = False) -> PopulateResult:
    """Write each link's content at its recorded commit into the repo,
    under the local-work law (module docstring). ``watch``: every
    declared link — the tripwire snapshots their existing checkouts
    (default: ``links``)."""
    t0 = time.monotonic()
    deadline = deadline if deadline is not None else t0 + budget_s
    repo = Path(repo).resolve()
    res = PopulateResult()
    watch = list(watch) if watch is not None else list(links)
    try:
        gitdir = _git_dir(repo)
    except (OSError, subprocess.SubprocessError) as exc:
        # The read is a failure of the whole call, not of any link: every
        # link is declined under it, and populate still answers. Raised,
        # the harness's blanket net replaced the module's whole outcome.
        res.declined = [
            (lk.path, f"repository unreadable: {type(exc).__name__}: "
                      f"{str(exc)[:120]}") for lk in links]
        return res
    if gitdir is None:
        res.declined = [(lk.path, "not a git repository") for lk in links]
        return res
    # The tripwire's two snapshots run local git, which raises on a wall.
    # Unguarded, one hung `git status` raised out of populate and the
    # harness's blanket net replaced the module's whole outcome — no
    # rebuild, no per-link reasons. A snapshot that fails is no verdict on
    # the tree: the writes still run, and the tripwire says it could not
    # run.
    unreadable = ""
    try:
        before = _snapshot(repo, watch)
    except (OSError, subprocess.SubprocessError) as exc:
        before = None
        unreadable = f"{type(exc).__name__}: {str(exc)[:120]}"
    plan = []
    for lk in links:
        try:
            why = _target_refusal(repo, lk.path)
        except (OSError, subprocess.SubprocessError) as exc:
            # a target the planner cannot read is declined by name, as
            # the write leg below declines; the later links still plan
            res.declined.append(
                (lk.path, f"target unreadable: {type(exc).__name__}: "
                          f"{str(exc)[:120]}"))
            continue
        if why:
            res.left_alone.append((lk.path, why))
            continue
        why = vet_url(lk.url, allow_local=allow_local_urls)
        if why:
            res.declined.append((lk.path, why))
            continue
        plan.append(lk)

    def _get(lk):
        try:
            return ensure_commit(cache_dir, lk.url, lk.sha,
                                 deadline=deadline,
                                 min_free_bytes=min_free_bytes,
                                 allow_local=allow_local_urls)
        except (OSError, subprocess.SubprocessError) as exc:
            return None, f"cache error: {type(exc).__name__}: {str(exc)[:120]}"

    fetched = {}
    if plan:
        # One fetch at a time by default: each is a network ``git fetch``,
        # and the project's law for heavy work is serial. ``jobs`` widens
        # the pool for a caller that asks for it.
        with ThreadPoolExecutor(max_workers=max(1, min(jobs, len(plan)))) as pool:
            for lk, got in zip(plan, pool.map(_get, plan)):
                fetched[lk.path] = got
    written = []       # paths whose content this run put on disk
    for lk in plan:
        cache, why = fetched[lk.path]
        if cache is None:
            res.declined.append((lk.path, why))
            continue
        if time.monotonic() >= deadline:
            res.declined.append((lk.path, "budget exhausted"))
            continue
        if _free_bytes(repo) < min_free_bytes:
            res.declined.append(
                (lk.path, "low disk at the tree — below the free-space floor"))
            continue
        hid = False
        landed = False
        try:
            # the write leg is the fetch leg's failure class (a disk
            # that fills between the free-space check and the write,
            # one hung ls-files): from here a failure is a structured
            # decline too — the link is recorded and the later links
            # still run — never a raise out of populate.
            why = _target_refusal(repo, lk.path)
            if why:
                res.left_alone.append((lk.path, why))
                continue
            hid = _hide(repo, gitdir, lk.path)
            ok, err, skipped = _extract(
                cache, lk.sha, repo, lk.path, deadline)
            res.skipped_members += skipped
            if not ok:
                if hid:
                    # the extraction's rollback removed the tree; the
                    # rule goes with it — a hide line for a path whose
                    # content never landed would keep everything later
                    # created there invisible to git status forever
                    _unhide(gitdir, lk.path)
                res.declined.append((lk.path, err))
                continue
            landed = True
            written.append(lk.path)
            # The content is the population: from here the link is
            # populated, whatever becomes of its marker. The marker's
            # write is the step after it, and has no reader — a disk that
            # fills between the checks took it to the write leg's handler,
            # which declined a written link as "write failed", left it out
            # of the populated, and ended the rounds loop before the
            # rebuild the landing had earned. Its failure is a note.
            res.populated.append(lk.path)
            try:
                _record(gitdir, lk.path, lk.sha)
            except (OSError, subprocess.SubprocessError) as exc:
                res.marker_unwritten.append(
                    (lk.path, f"{type(exc).__name__}: {str(exc)[:120]}"))
            # The scan of the links nested inside it is the next round's
            # input, and says nothing about this link — a failure there
            # is recorded on its own, and counted neither a failed write
            # nor an unpopulated link (the rounds loop rebuilds on what
            # landed).
            try:
                nested = _nested(cache, lk.sha, lk.path, lk.url)
            except (OSError, subprocess.SubprocessError) as exc:
                res.nested_unreadable.append(
                    (lk.path, f"{type(exc).__name__}: {str(exc)[:120]}"))
                nested = []
            res.nested.extend(nested)
        except (OSError, subprocess.SubprocessError) as exc:
            if hid and not landed:
                # A raise before the content landed (a mkdir refused by
                # the parent's mode): the rule _hide appended goes with
                # the content that never came, as it does above.
                _unhide(gitdir, lk.path)
            res.declined.append(
                (lk.path, f"write failed: {type(exc).__name__}: "
                          f"{str(exc)[:120]}"))
    if before is None:
        res.tripwire = f"tripwire could not run: {unreadable}"
    else:
        try:
            res.tripwire = _tripwire(before, _snapshot(repo, watch), written)
        except (OSError, subprocess.SubprocessError) as exc:
            res.tripwire = (f"tripwire could not run: "
                            f"{type(exc).__name__}: {str(exc)[:120]}")
    res.wall_s = round(time.monotonic() - t0, 1)
    return res


def populate_rounds(repo, output: str, links, rebuild, *, cache_dir,
                    max_rounds: int = DEFAULT_ROUNDS,
                    min_free_bytes: int = DEFAULT_MIN_FREE_BYTES,
                    budget_s: float = DEFAULT_BUDGET_S, jobs: int = 1,
                    allow_local_urls: bool = False) -> RoundsOutcome:
    """The build failed with ``output``: while that failure calls for
    submodules, populate what it asks for and ``rebuild()`` — which
    returns ``(ok, output, raw)``. One budget across every round; the
    first round that populates nothing ends the loop."""
    known = list(links)
    deadline = time.monotonic() + budget_s
    out = RoundsOutcome()
    diag = {"trigger": "", "rounds": 0, "populated": 0, "declined": 0,
            "left_alone": 0, "paths": [], "declines": [], "left": [],
            "nested_unreadable": [], "marker_unwritten": [],
            "skipped_members": 0, "rebuilt_ok": None, "wall_s": 0.0,
            "tripwire": ""}
    t0 = time.monotonic()
    for _ in range(max(1, max_rounds)):
        trigger, demand = demanded(output, known, repo)
        if not demand:
            break
        diag["trigger"] = diag["trigger"] or trigger
        diag["rounds"] += 1
        res = populate(repo, demand, cache_dir=cache_dir, watch=known,
                       min_free_bytes=min_free_bytes, deadline=deadline,
                       jobs=jobs, allow_local_urls=allow_local_urls)
        diag["populated"] += len(res.populated)
        diag["declined"] += len(res.declined)
        diag["left_alone"] += len(res.left_alone)
        diag["paths"] = (diag["paths"] + res.populated)[:8]
        diag["declines"] = (diag["declines"]
                            + [list(d) for d in res.declined])[:6]
        diag["left"] = (diag["left"] + [list(d) for d in res.left_alone])[:6]
        diag["nested_unreadable"] = (
            diag["nested_unreadable"]
            + [list(d) for d in res.nested_unreadable])[:6]
        diag["marker_unwritten"] = (
            diag["marker_unwritten"]
            + [list(d) for d in res.marker_unwritten])[:6]
        diag["skipped_members"] += res.skipped_members
        if res.tripwire:
            diag["tripwire"] = res.tripwire
            break
        known.extend(lk for lk in res.nested if lk not in known)
        if not res.populated:
            break
        ok, output, raw = rebuild()
        out.ok, out.rebuilt = ok, raw
        diag["rebuilt_ok"] = ok
        if ok:
            break
    diag["wall_s"] = round(time.monotonic() - t0, 1)
    out.diag = diag if diag["rounds"] else None
    return out
