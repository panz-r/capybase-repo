#!/usr/bin/env python3
"""commit-msg validator — the mechanical tier of the commit-message law.

Enforces the format AGENTS.md points to: a `type(scope): ` subject, a body
of change bullets followed by one file section per file, no
Co-authored-by trailers. Passing does NOT certify that the subject is in
the imperative, that a bullet starts with a verb, that the scope names
the right subsystem, or that the message accurately describes the diff
— those are the author's responsibility (AGENTS.md, commit messages).

Usage: commit-msg.py <message-file>   (exit 0 = pass, 1 = reject)
       commit-msg.py -                (read the message from stdin)
Stdlib only — no third-party packages, no virtualenv assumptions.
"""
import re
import sys

TYPES = ("fix", "feat", "perf", "refactor", "docs", "test", "chore",
         "revert", "review")
BODY_REQUIRED = {"fix", "feat", "refactor", "perf"}
SUBJECT_MAX = 72          # characters, not bytes; the scope is counted
LONG_LINE = 96            # warn threshold; long evidence lines are exempt

_TOKEN = r"[a-z0-9*]+(?:[-_][a-z0-9]+)*"
SUBJECT = re.compile(r"^(?P<type>[a-z]+)\((?P<scope>%s(?:,%s)*)\): (?P<desc>\S.*)$"
                     % (_TOKEN, _TOKEN))
DIRECTORY = re.compile(r"^\S.*/$")    # directory line: column 0, trailing slash
TRAILER = re.compile(r"^[A-Za-z][A-Za-z0-9-]*: (\S.*)$")   # any trailer; one is refused
COAUTHORED = re.compile(r"^co-authored-by:", re.I)
# a description may open on an identifier, an acronym or a proper noun
IDENTIFIER = re.compile(r"^(`|\w*[_0-9]\w*|\w+[A-Z]\w*)")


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


def indent(line):
    return len(line) - len(line.lstrip(" "))


def body_shape(body, errors):
    """Walk the body — top-level bullets, then file sections — and count both.

    A file section is a directory line (column 0, trailing slash), the
    file line under it (indented, trailing colon) and its indented
    bullets; a section's lines share one indent and a bullet's
    continuation lines sit deeper. Lines are classified without their
    trailing whitespace, and a trailer block may follow the body.
    """
    top = files = 0
    started = False         # a directory line has been seen
    sec_indent = None       # the indent of the open section's file lines
    open_top = open_file = False
    trailers = False        # a trailer other than Co-authored-by has been seen
    for i, l in enumerate(body):
        if not l.strip():
            continue
        text = l.rstrip()
        if COAUTHORED.match(l):
            errors.append("F4: no Co-authored-by trailers — the author and the "
                          "committer are the contributor")
            continue
        ind = indent(l)
        nxt = next((x for x in body[i + 1:] if x.strip()), "")
        blank_before = i == 0 or not body[i - 1].strip()
        if ind == 0 and not text.startswith("- ") and not DIRECTORY.match(text) \
                and TRAILER.match(text) and (blank_before or trailers):
            trailers = True
            open_top = open_file = False
            continue
        if trailers and ind > 0:    # a trailer's own continuation line
            continue
        if ind == 0 and text.startswith("- "):
            if trailers:
                errors.append("F4: the trailer block closes the message, no "
                              "bullet follows it: " + text[:50])
            elif started:
                errors.append("F4: the change bullets come before the file "
                              "sections: " + text[:50])
            top += 1
            open_top, open_file = True, False
            continue
        if ind == 0 and DIRECTORY.match(text):
            if trailers:
                errors.append("F4: the trailer block closes the message, no "
                              "file section follows it: " + text[:50])
            # the announced file line: indented, no bullet, ending with a colon
            if not nxt or indent(nxt) == 0 or not nxt.rstrip().endswith(":") \
                    or nxt.lstrip(" ").startswith("- "):
                errors.append("F4: a directory line is followed by its file "
                              "line, indented, ending with a colon: " + text[:50])
            started = True
            sec_indent = None
            open_top = open_file = False
            continue
        if not started:
            # outside the sections: an indented line continues a top-level bullet
            if ind == 0:
                errors.append("F4: the body is a bullet list of the changes, "
                              "then the file sections — not a paragraph: "
                              + l[:50])
            elif not open_top:
                errors.append("F4: an indented body line continues a bullet: "
                              + l[:50])
            continue
        if ind == 0:
            errors.append("F4: the change bullets come before the file "
                          "sections, and nothing else stands at column 0: "
                          + l[:50])
            continue
        if sec_indent is None:
            # the file line a directory line announces
            if not l.rstrip().endswith(":"):
                errors.append("F4: a directory line is followed by its file "
                              "line, ending with a colon: " + l[:50])
            else:
                files += 1
                sec_indent = ind
            continue
        if ind < sec_indent:
            errors.append("F4: keep the file section's indent: " + l[:50])
            continue
        if ind > sec_indent:
            if not open_file:
                errors.append("F4: an indented line under a file continues "
                              "one of its bullets: " + l[:50])
            continue
        # the bullet form is read first: a bullet's text may end with a colon
        if text.lstrip(" ").startswith("- "):
            open_file = True
        elif text.endswith(":"):
            files += 1
            sec_indent = ind
            open_file = False
        else:
            errors.append("F4: a line at the file's indent is a file line "
                          "(trailing colon) or a bullet: " + text[:50])
    return top, files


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

    # F1: type, scope and one colon-space.
    m = SUBJECT.match(subject)
    typ = m.group("type") if m else None
    if not m:
        errors.append("F1: subject must start '<type>(<scope>): ' — types: "
                      + ", ".join(TYPES) + "; scope: the module or package "
                      "touched, lowercase with hyphens, * for a cross-cutting "
                      "change, comma-separated for several")
    elif typ not in TYPES:
        errors.append(f"F1: '{typ}' is not a commit type — types: "
                      + ", ".join(TYPES))
    elif m.group("desc")[0].isupper() and not IDENTIFIER.match(m.group("desc")):
        warns.append("description starts uppercase (house style: lowercase "
                     "after the colon, unless an identifier, an acronym or a "
                     "proper noun)")

    # F2: subject length in characters (Unicode-safe), single line, no period.
    if len(subject) > SUBJECT_MAX:
        errors.append(f"F2: subject is {len(subject)} characters (max "
                      f"{SUBJECT_MAX}) — move the detail into the body")
    if len(lines) > 1 and lines[1].strip():
        errors.append("F2: the subject is one line — follow it with a blank "
                      "line before the body")
    if subject.endswith("."):
        errors.append("F2: subject ends with a period (house style: none)")

    # F3: body presence and shape by type. Which change a bullet names and
    # why it was made are the author's judgment.
    body = lines[2:] if len(lines) > 1 else []
    has_body = any(l.strip() for l in body)
    top, files = body_shape(body, errors)
    if typ in BODY_REQUIRED:
        if not has_body:
            errors.append(f"F3: '{typ}' commits require a body — the changes "
                          "as bullets, then the files")
        else:
            if not top:
                errors.append(f"F3: '{typ}' commits state their changes as a "
                              "bullet list")
            if not files:
                errors.append(f"F3: '{typ}' commits name their files in file "
                              "sections")
    elif has_body and not top and not files:
        errors.append("F4: a body is a bullet list of the changes, then the "
                      "file sections")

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
