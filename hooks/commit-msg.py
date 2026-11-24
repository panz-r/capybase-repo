#!/usr/bin/env python3
"""commit-msg validator — the mechanical tier of the commit-message law.

Enforces only formatting (F1-F6). Passing does NOT certify that the
message accurately describes the diff, that the commit is causally
coherent, or that verification claims are true — those are the author's
responsibility (AGENTS.md, commit-message law).

Usage: commit-msg.py <message-file>   (exit 0 = pass, 1 = reject)
       commit-msg.py -                (read the message from stdin)
Stdlib only — no third-party packages, no virtualenv assumptions.
"""
import re
import sys

TYPES = ("fix", "feat", "test", "docs", "refactor", "perf", "chore",
         "revert", "review")
BODY_REQUIRED = {"fix", "feat", "refactor", "perf"}
SUBJECT_MAX = 72          # characters, not bytes
LONG_LINE = 96            # warn threshold; long evidence lines are exempt


def effective_lines(raw):
    """Drop git comment lines and everything past the scissors marker."""
    out = []
    for line in raw.splitlines():
        if line.startswith("# ------------------------ >8"):
            break
        if line.startswith("#"):
            continue
        out.append(line)
    while out and not out[-1].strip():
        out.pop()
    return out


def main(argv):
    if len(argv) < 2:
        print("commit-msg: usage: commit-msg.py <message-file>", file=sys.stderr)
        return 1
    try:
        if argv[1] == "-":
            raw = sys.stdin.read()
        else:
            with open(argv[1], encoding="utf-8") as fh:
                raw = fh.read()
    except OSError as exc:
        print(f"commit-msg: cannot read message file ({exc})", file=sys.stderr)
        return 1

    errors = []
    warns = []
    lines = effective_lines(raw)
    if not lines or not any(l.strip() for l in lines):
        print("reject F6: empty message")
        return 1

    subject = lines[0].rstrip()

    # Native Git-generated forms are accepted as-is (F5, narrow prefixes).
    if subject.startswith("Merge ") or subject.startswith('Revert "'):
        print("accept: native Git merge/revert form")
        return 0

    # F1: closed type set, exactly one colon-space, no scope parens.
    m = re.match(r"^([a-z]+): ", subject)
    if not m:
        errors.append("F1: subject must start '<type>: ' — types: "
                      + ", ".join(TYPES))
    else:
        if m.group(1) not in TYPES:
            errors.append(f"F1: '{m.group(1)}' is not a commit type — types: "
                          + ", ".join(TYPES))
        if "(" in subject[:m.end()]:
            errors.append("F1: no scope parentheses — the context rides the "
                          "subject narrative")
    typ = m.group(1) if m else None

    # F2: subject length in characters (Unicode-safe), single line.
    if len(subject) > SUBJECT_MAX:
        errors.append(f"F2: subject is {len(subject)} characters (max "
                      f"{SUBJECT_MAX}) — move the detail into the body")
    if len(lines) > 1 and lines[1].strip():
        errors.append("F2: the subject is one line — follow it with a blank "
                      "line before the body")

    if subject.endswith("."):
        warns.append("subject ends with a period (house style: none)")

    # F3 (deterministic half): body presence by type. The semantic half —
    # "include a body whenever the subject alone cannot explain the change,
    # its motivation, its verification, or its remaining limits" — is the
    # author's judgment.
    body = lines[2:] if len(lines) > 1 else []
    has_body = any(l.strip() for l in body)
    if typ in BODY_REQUIRED and not has_body:
        errors.append(f"F3: '{typ}' commits require a body — what landed, "
                      "why, and the verification status")

    # W2: warn on long prose lines; lines without spaces are treated as
    # machine-readable evidence (paths, hashes, records) and exempt.
    for l in body:
        if len(l) > LONG_LINE and l.count(" ") >= 2:
            warns.append("long body line (" + str(len(l)) + " chars): "
                         + l[:60] + "…")
            break

    for w in warns:
        print("warn:", w)
    for e in errors:
        print("reject:", e)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
