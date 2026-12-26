"""Targeted regression tests for High-priority issues #25, #26, #27, #28, and #29."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from agentic_science_core import app as app_mod
from agentic_science_core.contracts import DomainManifest, RubricAxisSpec, SandboxProfile, ZoneSpec
from agentic_science_core.orchestrator import DeliberationSession
from agentic_science_core.orchestrator.prompts import build_rubric_ballot_prompt
from agentic_science_core.payloads import build_ballots_json_schema
from agentic_science_core.persistence import PersistenceStore
from agentic_science_core.safety import NoOpSafetyPolicyGate
from agentic_science_core.schemas import (
    DerivationStep,
    LLMConfig,
    PhaseId,
    Proposal,
    TriangulationSummary,
    VerificationArtifact,
)
from agentic_science_core.security import (
    _ollama_loopback_allowed,
    auth_is_configured,
    validate_api_tokens_settings,
)
from agentic_science_sandbox import server as sandbox_server
from agentic_science_sandbox.registry import SandboxVerifierRegistry
from agentic_science_sandbox.sandbox import UnsafeVerificationCodeError, mark_sandbox_server_process
from vibe_bio.plugin import VibeDomainPlugin
from vpi_physics.plugin import PhysicsDomainPlugin
from vpi_physics.triangulation import _select_cross_track_pairs
from vpi_physics.verifiers.lean4_prover import validate_lean4_code


def _make_prop(
    pid: str,
    *,
    author_id: str = "theorist",
    track: str = "analytic",
    status: str = "VERIFIED",
    trust_level: str = "SELF_VERIFIED",
    script_tests_claim: bool | None = None,
) -> Proposal:
    return Proposal(
        proposal_id=pid,
        title=f"Proposal {pid}",
        author_id=author_id,
        author_name=f"Author {author_id}",
        generation=1,
        methodology_track=track,
        physical_regime="Test",
        assumptions=["A1"],
        core_ansatz_latex="E = mc^2",
        steps=[DerivationStep(step_number=1, statement="S1", latex="E = mc^2")],
        limiting_cases=["v -> 0"],
        falsifiable_prediction="P",
        verification=VerificationArtifact(
            code="import sympy as sp\nRESULT_EXPR = sp.Integer(1)\nassert RESULT_EXPR == 1\n",
            status=status,  # type: ignore[arg-type]
            trust_level=trust_level,  # type: ignore[arg-type]
            script_tests_claim=script_tests_claim,
        ),
    )


# ---------------------------------------------------------------------------
# Issue #25: Triangulation must never upgrade SELF_VERIFIED_WEAK or script_tests_claim=False
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_issue25_select_cross_track_pairs_excludes_weak_and_irrelevant_scripts() -> None:
    p_weak = _make_prop("P1", author_id="theorist", track="track_a", trust_level="SELF_VERIFIED_WEAK")
    p_irrelevant = _make_prop(
        "P2", author_id="computational", track="track_b", trust_level="SELF_VERIFIED", script_tests_claim=False
    )
    p_good_a = _make_prop("P3", author_id="theorist", track="track_a", trust_level="SELF_VERIFIED")
    p_good_b = _make_prop("P4", author_id="phenomenologist", track="track_b", trust_level="SELF_VERIFIED")

    pairs = _select_cross_track_pairs([p_weak, p_irrelevant, p_good_a, p_good_b], max_pairs=6)
    assert [(a.proposal_id, b.proposal_id) for a, b in pairs] == [("P3", "P4")]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue25_phase2_never_upgrades_weak_or_irrelevant_to_triangulated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = DeliberationSession(
        problem="Test triangulation trust guard",
        scenario_key="custom",
        budget_per_agent=8,
        max_generations=1,
        search_mode="standard",
        enable_triangulation=True,
        max_repair_retries=0,
        llm_config=LLMConfig(provider="benchmark"),
        pace_seconds=0.0,
    )
    p_weak = _make_prop("P1", author_id="theorist", track="track_a", trust_level="SELF_VERIFIED_WEAK")
    p_irrel = _make_prop(
        "P2", author_id="computational", track="track_b", trust_level="SELF_VERIFIED", script_tests_claim=False
    )
    p_good = _make_prop("P3", author_id="phenomenologist", track="track_c", trust_level="SELF_VERIFIED")
    # Mark checks non-empty so Phase 2 skips re-running verification sandbox
    for p in (p_weak, p_irrel, p_good):
        p.verification.checks = []
    session.proposals = [p_weak, p_irrel, p_good]

    async def _fake_verif(code: str, *_a: Any, **_kw: Any) -> VerificationArtifact:
        return VerificationArtifact(code=code, status="VERIFIED", trust_level="SELF_VERIFIED")

    async def _fake_tri(*_a: Any, **_kw: Any) -> TriangulationSummary:
        return TriangulationSummary(
            triangulated_proposal_ids=["P1", "P2", "P3"],
            agreement_count=1,
        )

    monkeypatch.setattr(session, "_run_verification", _fake_verif)
    monkeypatch.setattr(session, "apply_verification_strength", lambda art, _latex="": art)
    monkeypatch.setattr(session.plugin, "run_triangulation_async", _fake_tri)

    # Restore weak/irrelevant flags right after verification loop via plugin hook spy
    orig_verif = session._run_verification

    async def _preserve_flags(code: str, *_a: Any, **_kw: Any) -> VerificationArtifact:
        art = await orig_verif(code)
        return art

    monkeypatch.setattr(session, "_run_verification", _preserve_flags)
    # Give P1/P2/P3 pre-populated checks so Phase 2 keeps their existing trust_level & script_tests_claim
    from agentic_science_core.schemas import ProverCheckResult

    dummy_chk = ProverCheckResult(
        prover="sympy", engine_used="mock", code="", status="VERIFIED", stdout="ok", stderr="", duration_ms=1.0
    )
    for p in (p_weak, p_irrel, p_good):
        p.verification.checks = [dummy_chk]

    await session._run_phase2_formalize_and_verify()

    assert p_weak.verification.trust_level == "SELF_VERIFIED_WEAK"
    assert p_irrel.verification.trust_level == "SELF_VERIFIED"
    assert p_good.verification.trust_level == "TRIANGULATED_VERIFIED"


# ---------------------------------------------------------------------------
# Issue #26: Malformed VPI_API_TOKENS / ASC_API_TOKENS must fail closed
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_tokens",
    [
        "{not-valid-json",
        '["not-an-object"]',
        '{"secret": {"user_id": "alice", "role": "superadmin"}}',
        "malformed-no-colon",
        "alice:tok:superadmin",
        ",,,",
    ],
)
def test_issue26_malformed_api_tokens_fails_closed(
    monkeypatch: pytest.MonkeyPatch, bad_tokens: str
) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.delenv("ASC_API_TOKEN", raising=False)
    monkeypatch.delenv("VPI_OIDC_ISSUER", raising=False)
    monkeypatch.delenv("ASC_OIDC_ISSUER", raising=False)
    monkeypatch.setenv("VPI_API_TOKENS", bad_tokens)

    assert auth_is_configured() is True
    assert _ollama_loopback_allowed(urlsplit("http://127.0.0.1:11434"), "127.0.0.1") is False
    with pytest.raises(RuntimeError):
        validate_api_tokens_settings()


@pytest.mark.unit
def test_issue26_valid_api_tokens_pass_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ASC_API_TOKENS", "alice:tok-1:user,bob:tok-2:admin")
    validate_api_tokens_settings()
    monkeypatch.setenv("ASC_API_TOKENS", json.dumps({"tok-3": {"user_id": "carol", "role": "admin"}}))
    validate_api_tokens_settings()


# ---------------------------------------------------------------------------
# Issue #27: Native Lean 4 validation bypasses & production secret exposure without bwrap
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_lean",
    [
        "namespace IO\ndef x := 1\nend IO\ntheorem t : 1 = 1 := rfl",
        "open Nat IO\ntheorem t : 1 = 1 := rfl",
        "export IO (println)\ntheorem t : 1 = 1 := rfl",
        "namespace System\nend System\ntheorem t : 1 = 1 := rfl",
        "namespace Lean\nend Lean\ntheorem t : 1 = 1 := rfl",
        "#guard_msgs in theorem t : 1 = 1 := rfl",
        "register_deriving_handler\ntheorem t : 1 = 1 := rfl",
        "@[tactic myTac]\ntheorem t : 1 = 1 := rfl",
        "@[builtin_tactic myTac]\ntheorem t : 1 = 1 := rfl",
        "@[builtin_command_elab myCmd]\ntheorem t : 1 = 1 := rfl",
        "@[delab app.foo]\ntheorem t : 1 = 1 := rfl",
        "@[app_delab foo]\ntheorem t : 1 = 1 := rfl",
        "@[deriving_handler myDerive]\ntheorem t : 1 = 1 := rfl",
        "attribute [tactic myTac] foo\ntheorem t : 1 = 1 := rfl",
    ],
)
def test_issue27_lean4_blocks_namespace_io_and_elab_attributes(bad_lean: str) -> None:
    with pytest.raises(UnsafeVerificationCodeError):
        validate_lean4_code(bad_lean)


@pytest.mark.unit
def test_issue27_lean4_allows_benign_proof_attributes() -> None:
    good = "@[simp, ext]\ntheorem add_zero_eq (n : Nat) : n + 0 = n := by rfl\n"
    assert validate_lean4_code(good)


@pytest.mark.unit
def test_issue27_sandbox_fails_closed_in_prod_when_native_prover_and_secret_file_without_bwrap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token_file = tmp_path / "sandbox_token"
    token_file.write_text("super-secret-token", encoding="utf-8")

    reg = SandboxVerifierRegistry()
    reg.register_verifier(
        "lean4",
        lambda code, **_kw: None,  # type: ignore[arg-type, return-value]
        lambda: {"available": True, "native": True},
        is_native=True,
    )

    monkeypatch.setenv("VPI_ENV", "production")
    monkeypatch.setenv("VPI_ALLOW_INSECURE_VERIFIER_URL", "1")
    monkeypatch.setenv("VPI_SANDBOX_AUTH_TOKEN_FILE", str(token_file))
    monkeypatch.delenv("VPI_SANDBOX_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("VPI_SANDBOX_UNLINK_TOKEN_FILE", raising=False)
    monkeypatch.setattr(sandbox_server.shutil, "which", lambda _name: None)

    try:
        with pytest.raises(RuntimeError, match="without usable bubblewrap"):
            sandbox_server._init_security_and_auth(reg)

        # With VPI_SANDBOX_UNLINK_TOKEN_FILE=1, token file is removed before native provers can run -> succeeds
        monkeypatch.setenv("VPI_SANDBOX_AUTH_TOKEN_FILE", str(token_file))
        monkeypatch.setenv("VPI_SANDBOX_UNLINK_TOKEN_FILE", "1")
        sandbox_server._init_security_and_auth(reg)
        assert not token_file.exists()
    finally:
        mark_sandbox_server_process(False)
        monkeypatch.delenv("VPI_VERIFIER_MODE", raising=False)


# ---------------------------------------------------------------------------
# Issue #28: Phase 4 rubric voting respects custom manifest.rubric_axes
# ---------------------------------------------------------------------------


class _CustomAxesPlugin(PhysicsDomainPlugin):
    def __init__(self) -> None:
        super().__init__()
        self._custom_manifest = DomainManifest(
            domain_id="custom_chem",
            display_name="Custom Chem",
            namespace_prefix="vci",
            zones=[ZoneSpec(zone_id="podium", label="Podium")],
            rubric_axes=[
                RubricAxisSpec(
                    axis_id="synthetic_feasibility",
                    label="Synthetic Feasibility",
                    description="Practical step count and yield.",
                    weight=1.0,
                ),
                RubricAxisSpec(
                    axis_id="green_safety_profile",
                    label="Green Safety Profile",
                    description="Low toxicity and benign solvents.",
                    weight=1.5,
                ),
            ],
        )
        self._noop_gate = NoOpSafetyPolicyGate()
        self._sb_profile = SandboxProfile(domain_id="custom_chem")

    @property
    def manifest(self) -> DomainManifest:
        return self._custom_manifest


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue28_phase4_uses_custom_rubric_axes_schema_prompt_and_coercion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    schema = build_ballots_json_schema(["synthetic_feasibility", "green_safety_profile"])
    item_props = schema["properties"]["ballots"]["items"]["properties"]
    assert "synthetic_feasibility" in item_props
    assert "green_safety_profile" in item_props
    assert "mathematical_consistency" not in item_props

    plugin = _CustomAxesPlugin()
    session = DeliberationSession(
        problem="Design a green catalytic hydrogenation route",
        scenario_key="custom",
        budget_per_agent=10,
        max_generations=1,
        search_mode="standard",
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test"),
        pace_seconds=0.0,
        domain_plugin=plugin,
    )
    p_ok = _make_prop("P1", author_id="theorist", status="VERIFIED")
    p_fail = _make_prop("P2", author_id="computational", status="FAILED")
    session.proposals = [p_ok, p_fail]
    session.phase = PhaseId.ADVERSARIAL_DEBATE

    # Default rubric scores for FAILED proposal must NOT be 8.0
    fail_defaults = session._default_rubric_scores(p_fail)
    assert fail_defaults["synthetic_feasibility"] < 5.0
    assert fail_defaults["green_safety_profile"] < 5.0

    prompt_txt = build_rubric_ballot_prompt("{}", [p_ok], rubric_axes=plugin.manifest.rubric_axes)
    assert "synthetic_feasibility" in prompt_txt
    assert "green_safety_profile" in prompt_txt

    seen_schemas: list[dict[str, Any] | None] = []

    async def _fake_call_ex(**kwargs: Any) -> Any:
        from types import SimpleNamespace

        seen_schemas.append(kwargs.get("json_schema"))
        assert "synthetic_feasibility" in kwargs["user_prompt"]
        ballots = []
        for pid in ("P1", "P2"):
            if f"'{pid}'" in kwargs["user_prompt"]:
                ballots.append(
                    {
                        "target_proposal_id": pid,
                        "synthetic_feasibility": 9.1 if pid == "P1" else 2.2,
                        "green_safety_profile": 8.7 if pid == "P1" else 1.8,
                        "rationale": f"Scored {pid}",
                    }
                )
        return SimpleNamespace(data={"ballots": ballots}, fallback_reason=None)

    monkeypatch.setattr(session.llm, "call_agent_json_ex", _fake_call_ex)
    await session._run_phase4_referee_gate_and_vote()

    assert seen_schemas
    assert "synthetic_feasibility" in seen_schemas[0]["properties"]["ballots"]["items"]["properties"]  # type: ignore[index]
    p1_votes = [v for v in session.votes if v.target_proposal_id == "P1"]
    p2_votes = [v for v in session.votes if v.target_proposal_id == "P2"]
    assert p1_votes and p2_votes
    assert p1_votes[0].axes["synthetic_feasibility"] == pytest.approx(9.1)
    assert p1_votes[0].axes["green_safety_profile"] == pytest.approx(8.7)
    assert p2_votes[0].axes["synthetic_feasibility"] == pytest.approx(2.2)
    assert p2_votes[0].axes["green_safety_profile"] == pytest.approx(1.8)


# ---------------------------------------------------------------------------
# Issue #29: create_app(domain_plugin) rebinds STORE & Migration 017 domain_id scoping
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_issue29_create_app_rebinds_store_and_isolates_domain_id(tmp_path: Path) -> None:
    orig_store = app_mod.STORE
    orig_plugin = app_mod.ACTIVE_DOMAIN_PLUGIN
    db_url = f"sqlite:///{(tmp_path / 'shared_domains.db').as_posix()}"
    try:
        # 1. create_app(vibe) rebinds STORE to vibe_ prefix & VibeDomainPlugin while preserving DB URL
        base_store = PersistenceStore(database_url=db_url, table_prefix="asc_", seed_defaults=False)
        app_mod.set_persistence_store(base_store)
        vibe_plugin = VibeDomainPlugin()
        vibe_app = app_mod.create_app(vibe_plugin)
        assert app_mod.STORE.table_prefix == "vibe_"
        assert app_mod.STORE._domain_plugin is vibe_plugin
        assert vibe_app.state.store is app_mod.STORE

        # 2. Shared-table domain_id scoping on projects & sessions
        shared_phys = PersistenceStore(
            database_url=db_url,
            table_prefix="shared_",
            domain_plugin=PhysicsDomainPlugin(),
            seed_defaults=False,
        )
        shared_vibe = PersistenceStore(
            database_url=db_url,
            table_prefix="shared_",
            domain_plugin=vibe_plugin,
            seed_defaults=False,
        )
        try:
            proj_phys = shared_phys.create_project(title="Physics Proj", core_question="Q1")
            proj_vibe = shared_vibe.create_project(title="Vibe Proj", core_question="Q2")
            assert proj_phys.domain_id == "physics"
            assert proj_vibe.domain_id == "vibe"
            assert [p.project_id for p in shared_phys.list_projects()] == [proj_phys.project_id]
            assert [p.project_id for p in shared_vibe.list_projects()] == [proj_vibe.project_id]

            sess_vibe = DeliberationSession(
                problem="Vibe protein folding",
                scenario_key="custom",
                budget_per_agent=4,
                max_generations=1,
                pace_seconds=0.0,
                store=shared_vibe,
                domain_plugin=vibe_plugin,
            )
            assert sess_vibe.snapshot()["domain_id"] == "vibe"
            rec = shared_vibe.load_session_record(sess_vibe.session_id)
            assert rec is not None and rec["domain_id"] == "vibe"
            assert [s["session_id"] for s in shared_vibe.list_sessions()] == [sess_vibe.session_id]
            assert shared_phys.list_sessions() == []
            # Direct-by-ID reads and deletes are also domain-scoped on shared tables.
            assert shared_phys.get_project(proj_vibe.project_id) is None
            assert shared_phys.delete_project(proj_vibe.project_id)["status"] == "not_found"
            assert shared_vibe.get_project(proj_vibe.project_id) is not None
            assert shared_phys.load_session_record(sess_vibe.session_id) is None
            # Repeated create_app(SamePluginClass()) reuses STORE in place without leaking pools.
            store_before = app_mod.STORE
            app_mod.create_app(VibeDomainPlugin())
            assert app_mod.STORE is store_before
        finally:
            shared_phys.close()
            shared_vibe.close()
            base_store.close()
    finally:
        app_mod.set_persistence_store(orig_store)
        if orig_plugin is not None:
            app_mod.create_app(orig_plugin, store=orig_store)


@pytest.mark.unit
@pytest.mark.parametrize(
    "bypass_snippet",
    [
        "@ [init]\ntheorem t : 1 = 1 := rfl",
        "@\n[tactic myTac]\ntheorem t : 1 = 1 := rfl",
        "@[simp [x], init]\ntheorem t : 1 = 1 := rfl",
        "@[aesop [safe], tactic myTac]\ntheorem t : 1 = 1 := rfl",
        "@[local scoped init]\ntheorem t : 1 = 1 := rfl",
        "@[scoped local tactic foo]\ntheorem t : 1 = 1 := rfl",
        "@[local]\ntheorem t : 1 = 1 := rfl",
    ],
)
def test_issue27_lean4_blocks_attribute_whitespace_nested_bracket_and_stacked_scope_bypasses(
    bypass_snippet: str,
) -> None:
    from agentic_science_sandbox.sandbox import UnsafeVerificationCodeError
    from vpi_physics.verifiers import lean4_prover

    with pytest.raises(UnsafeVerificationCodeError):
        lean4_prover.validate_lean4_code(bypass_snippet)
