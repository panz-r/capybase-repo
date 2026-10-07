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
    typed_only = tuple(k for k in TYPED_KINDS if k != "FREEFORM")
    assert "FREEFORM" not in typed_only
    assert set(typed_only) | {"FREEFORM"} == set(TYPED_KINDS)
    # the parse enforcement agrees with the same construction
    freeform = json.dumps({"kind": "FREEFORM", "file": "f.py",
                           "code": "x\n", "rationale": "r"})
    assert parse_transform_response(
        freeform, allowed_kinds=typed_only) is None
    # the rung notes reference the budget constant, not a literal
    import capybase.repair_task as rt
    assert str(rt.FREEFORM_MAX_DIFF_LINES) in RUNG_NOTES["freeform"]
