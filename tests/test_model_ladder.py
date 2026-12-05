"""P68 (S29-253's M6-D): the HIERARCHICAL interaction routing — rung 1
(choose among deterministic plans) is the P63 portfolio chooser; rung 2
fills a deterministic template's parameter; rung 3 the bounded typed
plan (FREEFORM withheld); rung 4 exact REPLACE_REGION; rung 5
whole-file FREEFORM. The first rung producing an application wins;
most models should rarely reach 5."""

from __future__ import annotations

import json

from capybase.causal_validation import Diagnostic
from capybase.config import Config
from capybase.orchestrator import Orchestrator
from capybase.repair_graph import (
    CandidateEdit,
    build_repair_graph,
    extract_repair_cluster,
)
from capybase.repair_task import parse_transform_response

T_LIB = "def connect(host):\n    return host\n"
C_LIB = "def connect(host, port):\n    return host\n"
T_CALLER = C_CALLER = "out = connect('h')\n"


def _config(repo):
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = True
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    return cfg


def _shape(extra_edit=None):
    texts = {"lib.py": C_LIB, "caller.py": C_CALLER}
    targets = {"lib.py": T_LIB, "caller.py": T_CALLER}
    edits = [CandidateEdit(id="lib.py:1-1", file="lib.py", span=(1, 1),
                           before="def connect(host):",
                           after="def connect(host, port):",
                           provenance="resolver")]
    if extra_edit is not None:
        edits.append(extra_edit)
    diag = Diagnostic(tool="py", symbol="connect", path="caller.py",
                      line=1,
                      message="connect() missing 1 required positional "
                              "argument: 'port'")
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=edits, new_diagnostics=[diag])
    cluster = extract_repair_cluster(g, "D0:caller.py:connect",
                                     candidate_texts=texts)
    return g, cluster, [diag], texts, targets


class _RecordingClient:
    """Scripted repair answers; every prompt is recorded so the tests
    can assert the rung's narrowing vocabulary."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.prompts = []

    def complete(self, messages, *, model, temperature, max_tokens,
                 json_mode):
        prompt = messages[-1]["content"] if messages else ""
        self.prompts.append(prompt)
        return type("R", (), {"text": self.answers.pop(0)
                              if self.answers else "not json"})()


def _orch(tmp_path, client):
    from tests.conftest import git
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    if not (repo / ".git").exists():
        git(repo, "init", "-q", "-b", "main")
        (repo / "seed.txt").write_text("seed\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "seed")
    orch = Orchestrator(_config(repo), repo=str(repo),
                        resolution_engine=None)
    orch.resolution_engine = type("E", (), {"client": client})()
    return orch


def _roots_key(diags):
    return [Diagnostic(**d) if isinstance(d, dict) else d for d in diags]


def test_rung3_typed_answer_accepted_first(tmp_path):
    """A typed (non-FREEFORM) response at rung 3 is applied and the
    ladder never escalates: exactly ONE repair ask."""
    g, cluster, diags, texts, targets = _shape()
    client = _RecordingClient([json.dumps({
        "kind": "REPLACE_REGION", "file": "caller.py",
        "old_text": "connect('h')", "new_text": "connect('h', 8080)",
        "rationale": "the new port"})])
    orch = _orch(tmp_path, client)
    apps = orch._causal_model_repair(cluster, g, diags, texts, targets)
    assert len(apps) == 1
    assert apps[0].mechanism == "typed_REPLACE_REGION"
    asks = [p for p in client.prompts if "NOT a re-merge" in p]
    assert len(asks) == 1
    # the rung-3 vocabulary withholds FREEFORM
    assert "REPLACE_REGION | FREEFORM" not in asks[0]
    assert "UPDATE_CALL" in asks[0]


def test_rung3_declines_a_freeform_response(tmp_path):
    """The routing's discipline is enforced at PARSE: a well-formed
    FREEFORM response offered to rung 3 declines and the ladder
    escalates to rung 4."""
    g, cluster, diags, texts, targets = _shape()
    client = _RecordingClient([
        json.dumps({"kind": "FREEFORM", "file": "caller.py",
                    "code": "out = connect('h', 8080)\n",
                    "rationale": "x"}),
        json.dumps({"kind": "REPLACE_REGION", "file": "caller.py",
                    "old_text": "connect('h')",
                    "new_text": "connect('h', 8080)",
                    "rationale": "x"}),
    ])
    orch = _orch(tmp_path, client)
    apps = orch._causal_model_repair(cluster, g, diags, texts, targets)
    assert len(apps) == 1
    assert apps[0].mechanism == "typed_REPLACE_REGION"
    asks = [p for p in client.prompts if "NOT a re-merge" in p]
    assert len(asks) == 2                     # rung 3, then rung 4
    assert "REPLACE_REGION only" in asks[1]   # the rung-4 narrowing


def test_rung5_freeform_last_resort(tmp_path):
    """Both typed rungs decline; the FREEFORM ask is the THIRD repair
    ask and its within-budget answer applies."""
    g, cluster, diags, texts, targets = _shape()
    client = _RecordingClient([
        "garbage {",       # rung 3
        "garbage {",       # rung 4
        json.dumps({"kind": "FREEFORM", "file": "caller.py",
                    "code": "out = connect('h', 8080)\n",
                    "rationale": "x"}),
    ])
    orch = _orch(tmp_path, client)
    apps = orch._causal_model_repair(cluster, g, diags, texts, targets)
    assert len(apps) == 1
    assert apps[0].mechanism == "typed_FREEFORM"


def test_declined_proposals_are_journaled_bounded(tmp_path):
    """An unparseable or out-of-vocabulary proposal leaves its head (<= 600
    chars) and its full length on the decline event, so a stop can be read
    after the fact without the model's raw reply on disk."""
    g, cluster, diags, texts, targets = _shape()
    junk = "I would edit ext/reflection/php_reflection.c but it is not allowed. " * 30
    client = _RecordingClient([
        junk,      # rung 3: prose, no JSON object
        "```json\n{\"kind\": \"EDIT_FILE\", \"file\": \"lib.py\"}\n```",  # rung 4
        json.dumps({"kind": "FREEFORM", "file": "caller.py",
                    "code": "out = connect('h', 8080)\n",
                    "rationale": "x"}),
    ])
    orch = _orch(tmp_path, client)
    apps = orch._causal_model_repair(cluster, g, diags, texts, targets)
    assert len(apps) == 1
    events = [e for e in orch.journal.read_events()
              if e.event_type == "causal_repair_model_declined"]
    assert [e.payload["rung"] for e in events] == [3, 4]
    assert events[0].payload["proposal_chars"] == len(junk.strip())
    assert events[0].payload["proposal_head"] == junk.strip()[:600]
    assert events[1].payload["proposal_head"].startswith("```json")
    assert all(len(e.payload["proposal_head"]) <= 600 for e in events)


def test_rung2_template_fill_beats_the_typed_rungs(tmp_path):
    """A proven fill-needing family (the non-literal added argument
    the deterministic layer must not invent) routes to rung 2: the
    model fills ONLY the parameter, the application is built
    DETERMINISTICALLY, and the typed rungs are never asked."""
    from capybase.causal_validation import Diagnostic as D
    from capybase.families import mine_families
    # BOTH edits: the def change (the declaration-diff corroborator)
    # and the migrated caller (the fill-needing exemplar)
    def_edit = CandidateEdit(id="lib.py:1-1", file="lib.py", span=(1, 1),
                             before="def connect(host):",
                             after="def connect(host, port):",
                             provenance="resolver")
    call_edit = CandidateEdit(id="caller1.py:1-1", file="caller1.py",
                              span=(1, 1), before="out = connect('h')",
                              after="out = connect('h', port)",
                              provenance="resolver")
    texts = {"lib.py": C_LIB, "caller.py": C_CALLER,
             "caller1.py": "out = connect('h', port)\n"}
    targets = {"lib.py": T_LIB, "caller.py": T_CALLER,
               "caller1.py": "out = connect('h')\n"}
    diag = D(tool="py", symbol="connect", path="caller.py", line=1,
             message="connect() missing 1 required positional "
                     "argument: 'port'")
    g = build_repair_graph(candidate_texts=texts,
                           target_texts=targets,
                           edits=[def_edit, call_edit],
                           new_diagnostics=[diag])
    cluster = extract_repair_cluster(g, "D0:caller.py:connect",
                                     candidate_texts=texts)
    fams, _ = mine_families([def_edit, call_edit])
    assert any(f.kind == "ARGUMENT_ADDITION" for f in fams), \
        "the fixture must mine the fill-needing family"
    client = _RecordingClient([
        json.dumps({"fill": "app_port"}),
        json.dumps({"kind": "REPLACE_REGION", "file": "caller.py",
                    "old_text": "connect('h')",
                    "new_text": "connect('h', 8080)",
                    "rationale": "x"}),
    ])
    orch = _orch(tmp_path, client)
    apps = orch._causal_model_repair(cluster, g, [diag], texts, targets)
    assert len(apps) == 1
    a = apps[0]
    assert a.mechanism == "template_fill_argument_addition"
    assert "connect('h', app_port)" in a.new_text
    # exactly ONE repair ask (rung 2); the typed rungs never ran
    asks = [p for p in client.prompts if "STRICT JSON only" in p
            and '"fill"' in p]
    assert len(client.prompts) == 1
    assert asks


def test_rung2_bad_fill_falls_through_to_the_typed_rungs(tmp_path):
    """A fill that fails the template's grammar declines rung 2 and
    the ladder escalates — garbage never becomes an edit."""
    from capybase.causal_validation import Diagnostic as D
    def_edit = CandidateEdit(id="lib.py:1-1", file="lib.py", span=(1, 1),
                             before="def connect(host):",
                             after="def connect(host, port):",
                             provenance="resolver")
    call_edit = CandidateEdit(id="caller1.py:1-1", file="caller1.py",
                              span=(1, 1), before="out = connect('h')",
                              after="out = connect('h', port)",
                              provenance="resolver")
    texts = {"lib.py": C_LIB, "caller.py": C_CALLER,
             "caller1.py": "out = connect('h', port)\n"}
    targets = {"lib.py": T_LIB, "caller.py": T_CALLER,
               "caller1.py": "out = connect('h')\n"}
    diag = D(tool="py", symbol="connect", path="caller.py", line=1,
             message="connect() missing 1 required positional "
                     "argument: 'port'")
    g = build_repair_graph(candidate_texts=texts,
                           target_texts=targets,
                           edits=[def_edit, call_edit],
                           new_diagnostics=[diag])
    cluster = extract_repair_cluster(g, "D0:caller.py:connect",
                                     candidate_texts=texts)
    client = _RecordingClient([
        json.dumps({"fill": "x; import os"}),
        json.dumps({"kind": "REPLACE_REGION", "file": "caller.py",
                    "old_text": "connect('h')",
                    "new_text": "connect('h', 8080)",
                    "rationale": "x"}),
    ])
    orch = _orch(tmp_path, client)
    apps = orch._causal_model_repair(cluster, g, [diag], texts, targets)
    assert len(apps) == 1
    assert apps[0].mechanism == "typed_REPLACE_REGION"
    assert len(client.prompts) == 2     # the fill ask, then rung 4


def test_parse_enforces_the_rung_vocabulary():
    """The parse-level enforcement, pinned directly: a well-formed
    FREEFORM response declines under rung-3 kinds and parses under
    the default vocabulary."""
    freeform = json.dumps({"kind": "FREEFORM", "file": "f.py",
                           "code": "x\n", "rationale": "r"})
    assert parse_transform_response(freeform) is not None
    assert parse_transform_response(
        freeform, allowed_kinds=("REPLACE_SYMBOL", "UPDATE_CALL")) is None


def test_typed_vocabulary_membership_not_order():
    """Rung 3 withholds FREEFORM by MEMBERSHIP, not position — a kind
    appended after FREEFORM must not leak into the typed rung."""
    from capybase.repair_task import RUNG_NOTES, TYPED_KINDS
    assert "FREEFORM" in TYPED_KINDS
    # RR47-26: the two legs below restated the local comprehension
    # (cannot fail by construction); the LAW lives in the parse
    # enforcement assert that follows — the construction stays as
    # setup, the tautologies are gone
    typed_only = tuple(k for k in TYPED_KINDS if k != "FREEFORM")
    # the parse enforcement agrees with the same construction
    freeform = json.dumps({"kind": "FREEFORM", "file": "f.py",
                           "code": "x\n", "rationale": "r"})
    assert parse_transform_response(
        freeform, allowed_kinds=typed_only) is None
    # the rung notes reference the budget constant, not a literal
    import capybase.repair_task as rt
    assert str(rt.FREEFORM_MAX_DIFF_LINES) in RUNG_NOTES["freeform"]


# ---------------------------------------------------------------------------
# P69 (S29-253's M6-D): multi-operation PLANS in the model protocol —
# operations[] with a low hard max; ATOMIC parsing, ATOMIC per-op
# guards, and the whole-plan verifier downstream: nothing applies
# until the entire plan validates.
# ---------------------------------------------------------------------------

def test_parse_plan_accepts_both_forms():
    from capybase.repair_task import parse_transform_plan
    single = json.dumps({"kind": "REPLACE_REGION", "file": "f.py",
                         "old_text": "a", "new_text": "b"})
    ops = parse_transform_plan(single)
    assert ops is not None and len(ops) == 1
    multi = json.dumps({"operations": [
        {"kind": "REPLACE_REGION", "file": "f.py",
         "old_text": "a", "new_text": "b"},
        {"kind": "REPLACE_REGION", "file": "g.py",
         "old_text": "c", "new_text": "d"},
    ]})
    ops2 = parse_transform_plan(multi)
    assert ops2 is not None and len(ops2) == 2
    assert [o.file for o in ops2] == ["f.py", "g.py"]


def test_parse_plan_is_atomic():
    """A half-parseable plan is NO plan: one malformed operation
    declines the whole response."""
    from capybase.repair_task import parse_transform_plan
    bad = json.dumps({"operations": [
        {"kind": "REPLACE_REGION", "file": "f.py",
         "old_text": "a", "new_text": "b"},
        {"kind": "NOPE", "file": "g.py"},
    ]})
    assert parse_transform_plan(bad) is None
    # a malformed occurrence inside ANY operation declines all
    bad2 = json.dumps({"operations": [
        {"kind": "REPLACE_REGION", "file": "f.py",
         "old_text": "a", "new_text": "b"},
        {"kind": "REPLACE_REGION", "file": "g.py",
         "old_text": "c", "new_text": "d", "occurrence": "two"},
    ]})
    assert parse_transform_plan(bad2) is None
    # shape failures
    assert parse_transform_plan('{"operations": []}') is None
    assert parse_transform_plan('{"operations": "x"}') is None
    assert parse_transform_plan('{"operations": [1, 2]}') is None


def test_parse_plan_hard_max():
    """The low hard max: 5 operations decline even though all parse
    (the plan IR allows 6; the model gets 4)."""
    from capybase.repair_task import MODEL_MAX_OPERATIONS, \
        parse_transform_plan
    assert MODEL_MAX_OPERATIONS == 4
    five = json.dumps({"operations": [
        {"kind": "REPLACE_REGION", "file": f"f{i}.py",
         "old_text": "a", "new_text": "b"} for i in range(5)]})
    assert parse_transform_plan(five) is None
    four = json.dumps({"operations": [
        {"kind": "REPLACE_REGION", "file": f"f{i}.py",
         "old_text": "a", "new_text": "b"} for i in range(4)]})
    assert parse_transform_plan(four) is not None


def test_multi_op_plan_applies_atomically(tmp_path):
    """The draft's shape: declaration + caller repaired by ONE plan —
    two operations, both applied, the ladder names the count."""
    def_edit = CandidateEdit(id="lib.py:1-1", file="lib.py", span=(1, 1),
                             before="def connect(host):",
                             after="def connect(host, port):",
                             provenance="resolver")
    texts = {"lib.py": C_LIB, "caller.py": C_CALLER}
    targets = {"lib.py": T_LIB, "caller.py": T_CALLER}
    diag = Diagnostic(tool="py", symbol="connect", path="caller.py",
                      line=1,
                      message="connect() missing 1 required positional "
                              "argument: 'port'")
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[def_edit], new_diagnostics=[diag])
    cluster = extract_repair_cluster(g, "D0:caller.py:connect",
                                     candidate_texts=texts)
    client = _RecordingClient([json.dumps({"operations": [
        {"kind": "REPLACE_REGION", "file": "lib.py",
         "old_text": "return host",
         "new_text": "return host or 8080", "rationale": "the def"},
        {"kind": "REPLACE_REGION", "file": "caller.py",
         "old_text": "connect('h')",
         "new_text": "connect('h', 8080)", "rationale": "the caller"},
    ]})])
    orch = _orch(tmp_path, client)
    apps = orch._causal_model_repair(cluster, g, [diag], texts, targets)
    assert len(apps) == 2
    assert {a.file for a in apps} == {"lib.py", "caller.py"}
    asks = [p for p in client.prompts if "NOT a re-merge" in p]
    assert len(asks) == 1
    assert "operations" in asks[0]      # the multi-op contract stated


def test_multi_op_one_bad_operation_declines_all(tmp_path):
    """ATOMICITY: the second operation's preimage is missing — the
    WHOLE plan declines (the first operation's edit never surfaces),
    and the ladder escalates to the next rung."""
    def_edit = CandidateEdit(id="lib.py:1-1", file="lib.py", span=(1, 1),
                             before="def connect(host):",
                             after="def connect(host, port):",
                             provenance="resolver")
    texts = {"lib.py": C_LIB, "caller.py": C_CALLER}
    targets = {"lib.py": T_LIB, "caller.py": T_CALLER}
    diag = Diagnostic(tool="py", symbol="connect", path="caller.py",
                      line=1,
                      message="connect() missing 1 required positional "
                              "argument: 'port'")
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[def_edit], new_diagnostics=[diag])
    cluster = extract_repair_cluster(g, "D0:caller.py:connect",
                                     candidate_texts=texts)
    # the BAD op is an UPDATE_CALL with a dreamed call text — a
    # non-REPLACE_REGION failure has no fill-in rescue, so the atomic
    # decline is exercised pure (the dreamed-PREIMAGE shape is now a
    # P77 rescue case, pinned separately)
    client = _RecordingClient([
        json.dumps({"operations": [
            {"kind": "REPLACE_REGION", "file": "lib.py",
             "old_text": "return host", "new_text": "return host or 1"},
            {"kind": "UPDATE_CALL", "file": "caller.py",
             "old_call": "NO SUCH CALL", "new_call": "x"},
        ]}),
        json.dumps({"kind": "REPLACE_REGION", "file": "caller.py",
                    "old_text": "connect('h')",
                    "new_text": "connect('h', 8080)",
                    "rationale": "x"}),
    ])
    orch = _orch(tmp_path, client)
    apps = orch._causal_model_repair(cluster, g, [diag], texts, targets)
    assert len(apps) == 1
    assert apps[0].file == "caller.py"   # the ESCALATION's app only
    asks = [p for p in client.prompts if "NOT a re-merge" in p]
    assert len(asks) == 2                # the plan rung, then rung 4


def test_scanner_skips_non_transform_dicts():
    """The pre-P69 contract restored (the S29-289 review's regression
    probe): a decodable but non-transform dict BEFORE the real
    response is SKIPPED — first VALID object wins, not first object."""
    from capybase.repair_task import parse_transform_plan, \
        parse_transform_response
    text = ('{"note": "thinking"} '
            '{"kind": "UPDATE_CALL", "file": "f.py", '
            '"old_call": "a()", "new_call": "b()"}')
    tt = parse_transform_response(text)
    assert tt is not None and tt.kind == "UPDATE_CALL"
    ops = parse_transform_plan(text)
    assert ops is not None and len(ops) == 1


def test_same_file_multi_op_plan_declines_and_escalates(tmp_path):
    """The S29-289 review's semantics find: two operations for the
    SAME file cannot be composed (each carries the full file), and a
    silent half-plan via the deferral pass would hide the model's
    intent — the plan declines with the named reason and the ladder
    escalates to rung 5, whose whole-file FREEFORM IS the same-file
    multi-edit shape."""
    def_edit = CandidateEdit(id="lib.py:1-1", file="lib.py", span=(1, 1),
                             before="def connect(host):",
                             after="def connect(host, port):",
                             provenance="resolver")
    texts = {"lib.py": C_LIB, "caller.py": C_CALLER}
    targets = {"lib.py": T_LIB, "caller.py": T_CALLER}
    diag = Diagnostic(tool="py", symbol="connect", path="caller.py",
                      line=1,
                      message="connect() missing 1 required positional "
                              "argument: 'port'")
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[def_edit], new_diagnostics=[diag])
    cluster = extract_repair_cluster(g, "D0:caller.py:connect",
                                     candidate_texts=texts)
    client = _RecordingClient([
        json.dumps({"operations": [
            {"kind": "REPLACE_REGION", "file": "caller.py",
             "old_text": "out", "new_text": "result"},
            {"kind": "REPLACE_REGION", "file": "caller.py",
             "old_text": "connect", "new_text": "connect2"},
        ]}),
        "garbage {",                    # rung 4 declines
        json.dumps({"kind": "FREEFORM", "file": "caller.py",
                    "code": "result = connect2('h')\n",
                    "rationale": "x"}),
    ])
    orch = _orch(tmp_path, client)
    apps = orch._causal_model_repair(cluster, g, [diag], texts, targets)
    # the ESCALATION's whole-file rewrite stands — not a half-plan
    assert len(apps) == 1
    assert apps[0].mechanism == "typed_FREEFORM"
    assert apps[0].new_text == "result = connect2('h')\n"
    asks = [p for p in client.prompts if "NOT a re-merge" in p]
    assert len(asks) == 3            # rung 3 plan, rung 4, rung 5


# ---------------------------------------------------------------------------
# P77 (S29-307): the old_text FILL-IN ladder — a preimage-less
# REPLACE_REGION is grounded against the cluster's OWN literal lines
# (auto-quote on one option; ONE enumerated re-ask on several; the
# guards hold throughout).
# ---------------------------------------------------------------------------

def test_fillin_auto_quote_single_option(tmp_path):
    """One literal option (the diagnostic's own line) -> auto-quoted:
    the app applies with that line as the preimage, telemetry used."""
    g, cluster, diags, texts, targets = _shape()
    # the model names the kind but omits old_text; its new_text is the
    # fixed line (the S29-306 baseline shape)
    client = _RecordingClient([json.dumps({
        "kind": "REPLACE_REGION", "file": "caller.py",
        "new_text": "out = connect('h', 8080)",
        "rationale": "the new port"})])
    orch = _orch(tmp_path, client)
    seen = []
    orch.journal.emit = lambda et, p, **k: seen.append(
        (et, dict(p))) if et == "causal_repair_fillin" else None
    apps = orch._causal_model_repair(cluster, g, diags, texts, targets)
    assert len(apps) == 1
    a = apps[0]
    # the fill-in grounded the preimage to the diagnostic's line
    # (the rewrites pair IS the grounded grounding record)
    assert a.rewrites == (("out = connect('h')",
                           "out = connect('h', 8080)"),)
    modes = [p["mode"] for _e, p in seen if p.get("mode")]
    assert modes == ["used"]


def test_fillin_reask_enumerates_and_applies(tmp_path):
    """Several literal options -> ONE enumerated re-ask; the model's
    index selects the line; the app applies; telemetry reask."""
    g, cluster, diags, texts, targets = _shape()
    texts2 = dict(texts)
    texts2["caller.py"] = ("out = connect('h')\n"
                           "aux = connect('h')\n")
    client = _RecordingClient([
        json.dumps({"kind": "REPLACE_REGION", "file": "caller.py",
                    "new_text": "out = connect('h', 8080)",
                    "rationale": "x"}),
        json.dumps({"choice": 0}),
    ])
    orch = _orch(tmp_path, client)
    apps = orch._causal_model_repair(cluster, g, diags, texts2,
                                     targets)
    assert len(apps) == 1
    assert "connect('h', 8080)" in apps[0].new_text
    asks = [p for p in client.prompts if "omitted old_text" in p]
    assert len(asks) == 1               # exactly ONE re-ask
    assert "0: caller.py:1:" in asks[0]


def test_fillin_garbage_choice_declines(tmp_path):
    """A garbage index on the re-ask is an honest decline — no line
    is guessed, nothing applies."""
    g, cluster, diags, texts, targets = _shape()
    texts2 = dict(texts)
    texts2["caller.py"] = "out = connect('h')\naux = connect('h')\n"
    client = _RecordingClient([
        json.dumps({"kind": "REPLACE_REGION", "file": "caller.py",
                    "new_text": "out = connect('h', 8080)",
                    "rationale": "x"}),
        json.dumps({"choice": 99}),
    ])
    orch = _orch(tmp_path, client)
    apps = orch._causal_model_repair(cluster, g, diags, texts2,
                                     targets)
    assert apps == []                   # the ladder escalated honestly


def test_fillin_no_options_declines(tmp_path):
    """No literal options (the diagnostic's line out of range and the
    model's new_text sharing no identifier) -> the plain decline
    stands. (A present diag line IS an option — the tool pointed at
    it — so the empty case needs the line gone.)"""
    g, cluster, diags, texts, targets = _shape()
    far = [Diagnostic(tool="py", symbol="connect",
                      path="caller.py", line=999,
                      message="connect() missing 1 required "
                              "positional argument: 'port'")]
    client = _RecordingClient([json.dumps({
        "kind": "REPLACE_REGION", "file": "caller.py",
        "new_text": "zzz_unrelated_qq(1)",
        "rationale": "x"})])
    orch = _orch(tmp_path, client)
    apps = orch._causal_model_repair(cluster, g, far, texts, targets)
    assert apps == []


def test_fillin_options_come_from_cluster_texts_only(tmp_path):
    """The P72 structural rule at the fill-in layer: the options are
    the CLUSTER's lines — a shared identifier with an outside file
    never becomes a preimage."""
    g, cluster, diags, texts, targets = _shape()
    texts2 = dict(texts)
    texts2["outside.py"] = "out = connect('h')  # the decoy\n"
    client = _RecordingClient([json.dumps({
        "kind": "REPLACE_REGION", "file": "caller.py",
        "new_text": "out = connect('h', 8080)",
        "rationale": "x"})])
    orch = _orch(tmp_path, client)
    apps = orch._causal_model_repair(cluster, g, diags, texts2,
                                     targets)
    assert len(apps) == 1
    # the options are the OP'S FILE's lines only — the decoy file
    # never enters the option set (single option: the diag line,
    # auto-quoted)
    assert "decoy" not in apps[0].new_text
    assert apps[0].rewrites[0][0] == "out = connect('h')"


def test_fillin_grounded_on_a_dreamed_preimage(tmp_path):
    """The registration's SECOND shape: the model CLAIMS an old_text
    that is absent from the file (it dreamed the preimage) — the
    ladder fires on 'not found' too, and the diagnostic's line
    grounds the repair."""
    g, cluster, diags, texts, targets = _shape()
    client = _RecordingClient([json.dumps({
        "kind": "REPLACE_REGION", "file": "caller.py",
        "old_text": "WRONG PREIMAGE THE MODEL DREAMED",
        "new_text": "out = connect('h', 8080)",
        "rationale": "x"})])
    orch = _orch(tmp_path, client)
    seen = []
    orch.journal.emit = lambda et, p, **k: seen.append(
        (et, dict(p))) if et == "causal_repair_fillin" else None
    apps = orch._causal_model_repair(cluster, g, diags, texts, targets)
    assert len(apps) == 1
    assert apps[0].rewrites[0][0] == "out = connect('h')"
    modes = [p["mode"] for _e, p in seen if p.get("mode")]
    assert modes == ["used"]


def test_rr38_93_rung2_emits_carry_prompt_chars(tmp_path):
    """RR38-93: the rung-2 fill-in ladder's emits carry
    prompt_chars — the census's prompt_chars_max sees the fill-in
    asks (a session whose only oversized failures were fill-in asks
    rendered 'prompt chars max: 0' — the exact misdiagnosis the
    telemetry exists to block; the rung-2 emits were the only asks
    without the field)."""
    from capybase.causal_validation import Diagnostic as D
    def_edit = CandidateEdit(id="lib.py:1-1", file="lib.py", span=(1, 1),
                             before="def connect(host):",
                             after="def connect(host, port):",
                             provenance="resolver")
    call_edit = CandidateEdit(id="caller1.py:1-1", file="caller1.py",
                              span=(1, 1),
                              before="out = connect('h')",
                              after="out = connect('h', port)",
                              provenance="resolver")
    texts = {"lib.py": C_LIB, "caller.py": C_CALLER,
             "caller1.py": "out = connect('h', port)\n"}
    targets = {"lib.py": T_LIB, "caller.py": T_CALLER,
               "caller1.py": "out = connect('h')\n"}
    diag = D(tool="py", symbol="connect", path="caller.py", line=1,
             message="connect() missing 1 required positional "
                     "argument: 'port'")
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[def_edit, call_edit],
                           new_diagnostics=[diag])
    cluster = extract_repair_cluster(g, "D0:caller.py:connect",
                                     candidate_texts=texts)

    class _Rec:
        def __init__(self):
            self.events = []

        def emit(self, name, payload=None, **kw):
            self.events.append((name, payload or {}))

    # leg 1: the DECLINE arm — an unusable fill answer
    orch = _orch(tmp_path, _RecordingClient(["not json at all"]))
    rec = _Rec()
    orch.journal = rec
    orch._causal_model_repair(cluster, g, [diag], texts, targets)
    declines = [p for n, p in rec.events
                if n == "causal_repair_model_declined"
                and p.get("rung") == 2]
    assert declines, "the rung-2 decline must emit"
    pc = declines[0].get("prompt_chars")
    assert isinstance(pc, int) and pc > 300, \
        "the fill ask's size must ride the decline (the census " \
        "reads prompt_chars on exactly this arm)"

    # leg 2: the ERROR arm — the endpoint itself fails
    class _RaisingClient:
        def complete(self, *a, **k):
            raise RuntimeError("endpoint down")

    orch2 = _orch(tmp_path, _RaisingClient())
    rec2 = _Rec()
    orch2.journal = rec2
    orch2._causal_model_repair(cluster, g, [diag], texts, targets)
    errors = [p for n, p in rec2.events
              if n == "causal_repair_model_error"
              and p.get("rung") == 2]
    assert errors
    pc2 = errors[0].get("prompt_chars")
    assert isinstance(pc2, int) and pc2 > 300


def test_a_cluster_that_holds_no_file_is_never_posed_to_the_model(tmp_path):
    """A failed test that names no file builds a cluster with no file in
    it. The cluster is the boundary — an operation naming any other file
    is rejected outright — so every ask on such a cluster is refused
    before it is applied. sqlite-history-0021: five roots, three rungs
    each, fifteen asks and fifteen refusals ("file 'N/A' is outside the
    repair cluster"). The seat declines before the first ask and says
    why."""
    from capybase.suite_output import parse_suite_output

    texts = {"lib.py": C_LIB}
    (diag,) = parse_suite_output("!Failures on these tests: alter-9.2\n")
    g = build_repair_graph(candidate_texts=texts, target_texts=texts,
                           edits=[], new_diagnostics=[diag])
    cluster = extract_repair_cluster(g, "D0:?:alter-9.2",
                                     candidate_texts=texts)
    assert cluster is not None and cluster.file_paths == ()
    # an answer the boundary refuses, offered at every rung
    client = _RecordingClient([json.dumps({
        "kind": "FREEFORM", "file": "N/A", "code": "x",
        "rationale": "x"})] * 3)
    orch = _orch(tmp_path, client)
    assert orch._causal_model_repair(cluster, g, [diag], texts, texts) == []
    assert client.prompts == []
    (skipped,) = [e.payload for e in orch.journal.read_events()
                  if e.event_type == "causal_repair_model_skipped"]
    assert skipped["diagnostic"] == "D0:?:alter-9.2"
    assert "no file" in skipped["reason"]
