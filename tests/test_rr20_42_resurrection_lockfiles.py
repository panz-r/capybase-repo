"""RR20-42: the lockfile exemption must cover NAME-based lockfiles
(npm/pnpm/yarn/composer/poetry carry no lock-ish suffix)."""

from __future__ import annotations

from capybase.resurrection import _LOCKFILE_NAMES, _LOCKFILE_SUFFIXES


def _exempt(path: str) -> bool:
    return (path.lower().endswith(_LOCKFILE_SUFFIXES)
            or path.rsplit("/", 1)[-1].lower() in _LOCKFILE_NAMES)


def test_rr20_42_name_based_lockfiles_are_exempt():
    """(fails pre-fix: package-lock.json / pnpm-lock.yaml end in
    .json/.yaml — the suffix-only guard let them through and a
    dependency entry reappearing after a version bump SAFE_STOPped
    the rebase on merge noise)."""
    for p in ("package-lock.json", "apps/web/package-lock.json",
              "pnpm-lock.yaml", "yarn.lock", "composer.lock",
              "poetry.lock", "Gemfile.lock", "npm-shrinkwrap.json",
              "packages.lock.json"):
        assert _exempt(p), p
    # the suffix shapes still exempt, and CODE files never are
    for p in ("Cargo.lock", "go.sum", "requirements.txt.lock"):
        assert _exempt(p), p
    for p in ("src/main.rs", "app.py", "pkg/json_file.py",
              "docs/lockfile-guide.md"):
        assert not _exempt(p), p
