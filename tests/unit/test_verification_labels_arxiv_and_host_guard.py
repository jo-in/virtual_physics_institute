"""Unit tests for Item 4 (Script Passed vs Spec Verified), Item 5 (no QCD arXiv fallback), and Item 6 (TrustedHostGuardMiddleware)."""

from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest

from backend import arxiv_client
from backend.app import create_app
from backend.evals.report import render_markdown_report
from backend.evals.schemas import EvalReport
from backend.mcts import compute_proposal_reward
from backend.orchestrator import DeliberationSession
from backend.scenarios import PRESET_SCENARIO_KEYS, get_benchmark_blueprint
from backend.schemas import (
    DEFAULT_AI_DISCLAIMER,
    DerivationStep,
    DualFormatReport,
    LLMConfig,
    Proposal,
    VerificationArtifact,
)


@pytest.mark.unit
def test_display_status_and_markdown_reserve_verified_for_spec_verified() -> None:
    self_art = VerificationArtifact(
        code="import sympy as sp\na, b = sp.symbols('a b')\nassert sp.simplify(sp.expand((a + b)**2) - (a**2 + 2*a*b + b**2)) == 0\n",
        status="VERIFIED",
        trust_level="SELF_VERIFIED",
    )
    assert self_art.display_status == "SCRIPT_PASSED"

    adv_art = VerificationArtifact(
        code="assert 1 == 1",
        status="VERIFIED",
        trust_level="ADVERSARIALLY_VERIFIED",
    )
    assert adv_art.display_status == "SCRIPT_PASSED"

    tri_art = VerificationArtifact(
        code="assert 1 == 1",
        status="VERIFIED",
        trust_level="TRIANGULATED_VERIFIED",
    )
    assert tri_art.display_status == "SCRIPT_PASSED"

    spec_art = VerificationArtifact(
        code="assert 1 == 1",
        status="VERIFIED",
        trust_level="SPEC_VERIFIED",
        spec_checks_passed=2,
        spec_checks_total=2,
        spec_pass_rate=1.0,
    )
    assert spec_art.display_status == "VERIFIED"

    report_self = DualFormatReport(
        title="Self Checked Report",
        winning_proposal_id="P1",
        contributors=["Dr. Emmy Noether"],
        generations_completed=1,
        total_llm_calls_used=4,
        ste100_plain_english_markdown="Summary.",
        technical_paper_markdown="Paper.",
        final_verification=self_art,
    )
    md_self = report_self.to_combined_markdown()
    assert "`SCRIPT_PASSED`" in md_self
    assert "Script Passed" in md_self
    assert "no user-written or user-approved Phase 0 Physics Constraint Spec" in md_self

    report_spec = DualFormatReport(
        title="Spec Verified Report",
        winning_proposal_id="P1",
        contributors=["Dr. Emmy Noether"],
        generations_completed=1,
        total_llm_calls_used=4,
        ste100_plain_english_markdown="Summary.",
        technical_paper_markdown="Paper.",
        final_verification=spec_art,
    )
    md_spec = report_spec.to_combined_markdown()
    assert "Spec-Verified Multi-Prover Verification" in md_spec
    assert "`VERIFIED` · `SPEC_VERIFIED`" in md_spec
    assert "no user-written or user-approved Phase 0" not in md_spec


@pytest.mark.unit
def test_mcts_reward_ranks_spec_verified_above_triangulated_and_adversarial() -> None:
    def _prop(trust: str) -> Proposal:
        return Proposal(
            proposal_id="P1",
            title="Test",
            author_id="theorist",
            author_name="Dr. Emmy Noether",
            physical_regime="Test",
            assumptions=[],
            core_ansatz_latex="E(a) = 1/a",
            steps=[DerivationStep(step_number=1, statement="s", latex="x")],
            limiting_cases=[],
            falsifiable_prediction="p",
            verification=VerificationArtifact(
                code="import sympy as sp\na = sp.Symbol('a')\nassert sp.diff(a**2, a) == 2*a",
                status="VERIFIED",
                trust_level=trust,  # type: ignore[arg-type]
            ),
            average_score=8.0,
        )

    assert compute_proposal_reward(_prop("SPEC_VERIFIED")) > compute_proposal_reward(
        _prop("TRIANGULATED_VERIFIED")
    )
    assert compute_proposal_reward(_prop("TRIANGULATED_VERIFIED")) > compute_proposal_reward(
        _prop("ADVERSARIALLY_VERIFIED")
    )


@pytest.mark.asyncio
@pytest.mark.unit
async def test_arxiv_fetch_failure_returns_empty_not_qcd_papers() -> None:
    def _fail_500(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_fail_500)) as client:
        res = await arxiv_client.fetch_arxiv_papers_ex(
            "Superconducting transmon qubit decoherence rate", http_client=client
        )
        papers = await arxiv_client.fetch_arxiv_papers(
            "Superconducting transmon qubit decoherence rate", http_client=client
        )

    assert res.papers == []
    assert res.error == "HTTP 503"
    assert papers == []


@pytest.mark.asyncio
@pytest.mark.unit
async def test_trusted_host_guard_blocks_dns_rebinding_in_local_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.delenv("VPI_API_TOKENS", raising=False)
    monkeypatch.delenv("VPI_OIDC_ISSUER", raising=False)
    monkeypatch.delenv("VPI_ALLOWED_HOSTS", raising=False)

    app = create_app()
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 5000))

    # Allowed local Host headers
    for good_host in ("localhost", "localhost:8090", "127.0.0.1:8090", "[::1]:8090"):
        async with httpx.AsyncClient(
            transport=transport, base_url=f"http://{good_host}"
        ) as client:
            resp = await client.get("/healthz")
            assert resp.status_code == 200, f"Expected 200 for Host={good_host}, got {resp.status_code}"

    # DNS-rebinding / untrusted Host headers must be rejected with 400
    for bad_host in ("evil.example", "evil.example:8090", "127.0.0.1.evil.example"):
        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1:8090"
        ) as client:
            resp = await client.get("/api/provers", headers={"Host": bad_host})
            assert resp.status_code == 400, f"Expected 400 for Host={bad_host}, got {resp.status_code}"
            assert resp.json()["detail"] == "Invalid host header"

    # Explicit VPI_ALLOWED_HOSTS overrides the allowlist
    monkeypatch.setenv("VPI_ALLOWED_HOSTS", "vpi.example.com, *.corp.example")
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        assert (await client.get("/healthz", headers={"Host": "vpi.example.com"})).status_code == 200
        assert (
            await client.get("/healthz", headers={"Host": "physics.corp.example:443"})
        ).status_code == 200
        assert (await client.get("/healthz", headers={"Host": "other.example"})).status_code == 400

    # Authenticated mode without VPI_ALLOWED_HOSTS permits remote Host headers (auth enforces access)
    monkeypatch.delenv("VPI_ALLOWED_HOSTS", raising=False)
    monkeypatch.setenv("VPI_API_TOKEN", "secret-token")
    async with httpx.AsyncClient(transport=transport, base_url="http://vpi.example.com") as client:
        assert (await client.get("/healthz")).status_code == 200
        assert (
            await client.get("/api/provers", headers={"Authorization": "Bearer secret-token"})
        ).status_code == 200


@pytest.mark.static
def test_frontend_verification_labels_and_sse_spec_sync() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    sse_js = (repo_root / "static" / "js" / "sse.js").read_text(encoding="utf-8")
    mcts_js = (repo_root / "static" / "js" / "mcts.js").read_text(encoding="utf-8")
    chalkboard_js = (repo_root / "static" / "js" / "chalkboard.js").read_text(encoding="utf-8")
    index_html = (repo_root / "static" / "index.html").read_text(encoding="utf-8")

    # SSE client handles constraint_spec_evaluated live and never downgrades SPEC_VERIFIED on triangulation
    assert 'case "constraint_spec_evaluated":' in sse_js
    assert 'trust_level !== "SPEC_VERIFIED"' in sse_js
    assert "formatVerificationStatus" in sse_js

    # MCTS tree uses formatVerificationStatus instead of raw VERIFIED
    assert "formatVerificationStatus(" in mcts_js

    # Spec check tooltip uses SpecCheckResult.detail
    assert "r.detail ||" in chalkboard_js

    # In-app help modal reflects SPEC_VERIFIED & Script Passed labels and Launch Console avoids fallback wording
    assert "✓ Spec Verified" in index_html
    assert "Default / Fallback Backend" not in index_html

    # Frontend surfaces simulated-results and AI-can-make-mistakes warnings
    report_js = (repo_root / "static" / "js" / "report.js").read_text(encoding="utf-8")
    assert "AI Can Make Mistakes" in report_js
    assert "Simulated Results" in report_js
    assert "renderSimulatedBanner" in chalkboard_js
    assert "AI can make mistakes" in index_html
    assert "AI Can Make Mistakes" in index_html
    assert "benchmark-sim-note" in index_html
    assert "chalkboard-simulated-banner" in index_html


@pytest.mark.unit
def test_seeded_scenarios_include_simulated_warnings_and_ste100_conciseness() -> None:
    for key in PRESET_SCENARIO_KEYS:
        bp = get_benchmark_blueprint(key, f"Test problem for {key}")
        ste = bp["ste100_report"]
        paper = bp["technical_paper"]
        assert "simulated" in ste.lower(), f"{key} ste100_report missing simulated warning"
        assert "simulated" in paper.lower(), f"{key} technical_paper missing simulated warning"

        # Every STE-100 sentence must stay concise (<= 26 words)
        ste_lines = [
            ln.strip()
            for ln in ste.splitlines()
            if ln.strip() and not ln.strip().startswith("#") and not ln.strip().startswith("*")
        ]
        for line in ste_lines:
            for sent in re.split(r"[.!?]+", line):
                words = [w for w in sent.strip().split() if w]
                assert len(words) <= 26, f"{key} STE-100 sentence too long ({len(words)} words): {sent}"


@pytest.mark.unit
def test_report_markdown_and_session_snapshot_warnings() -> None:
    verif = VerificationArtifact(code="assert 1 == 1", status="VERIFIED", trust_level="SELF_VERIFIED")
    live_report = DualFormatReport(
        title="Live Study",
        winning_proposal_id="P1",
        contributors=["Dr. Noether"],
        generations_completed=1,
        total_llm_calls_used=10,
        ste100_plain_english_markdown="Summary.",
        technical_paper_markdown="Paper.",
        final_verification=verif,
        is_simulated=False,
    )
    live_md = live_report.to_combined_markdown()
    assert "Warning — AI Can Make Mistakes:" in live_md
    assert DEFAULT_AI_DISCLAIMER in live_md
    assert "Warning — Simulated Results:" not in live_md

    sim_report = DualFormatReport(
        title="Seeded Benchmark Study",
        winning_proposal_id="P1",
        contributors=["Dr. Noether"],
        generations_completed=2,
        total_llm_calls_used=20,
        ste100_plain_english_markdown="Summary.",
        technical_paper_markdown="Paper.",
        final_verification=verif,
        is_simulated=True,
    )
    sim_md = sim_report.to_combined_markdown()
    assert "Warning — Simulated Results:" in sim_md
    assert "Warning — AI Can Make Mistakes:" in sim_md

    # Session snapshot exposes is_simulated & simulated_notice accurately
    sim_session = DeliberationSession(
        problem="Test",
        scenario_key="qcd_k_string",
        pace_seconds=0.0,
    )
    sim_snap = sim_session.snapshot()
    assert sim_snap["is_simulated"] is True
    assert "simulated" in sim_snap["simulated_notice"].lower()

    live_session = DeliberationSession(
        problem="Test",
        scenario_key="qcd_k_string",
        llm_config=LLMConfig(provider="anthropic", model="claude-sonnet-5-6", api_key="sk-test"),
        pace_seconds=0.0,
    )
    live_snap = live_session.snapshot()
    assert live_snap["is_simulated"] is False
    assert live_snap["simulated_notice"] == ""

    # Eval harness Markdown reports include both warnings as appropriate
    eval_dry = EvalReport(
        provider="benchmark",
        model="benchmark-sim",
        is_live_run=False,
        allow_arxiv=False,
        case_ids=["c1"],
        arm_names=[],
        arm_summaries=[],
        runs=[],
    )
    eval_dry_md = render_markdown_report(eval_dry)
    assert "Warning (Synthetic Dry-Run)" in eval_dry_md
    assert "simulated" in eval_dry_md.lower()
    assert "AI Can Make Mistakes" in eval_dry_md

    eval_live = EvalReport(
        provider="anthropic",
        model="claude-sonnet-5-6",
        is_live_run=True,
        allow_arxiv=False,
        case_ids=["c1"],
        arm_names=[],
        arm_summaries=[],
        runs=[],
    )
    eval_live_md = render_markdown_report(eval_live)
    assert "Warning (Synthetic Dry-Run)" not in eval_live_md
    assert "AI Can Make Mistakes" in eval_live_md


