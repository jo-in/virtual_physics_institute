"""API-driven end-to-end test: replace the default team over REST, then solve a custom problem."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from backend import app as app_module
from backend.app import app, set_persistence_store
from backend.llm_provider import BudgetedLLMClient
from backend.persistence import PersistenceStore
from backend.schemas import ArxivPaper, LLMConfig

PROBLEM = "Derive the Casimir energy per unit area between parallel conducting plates in 3+1D."
DEFAULT_IDS = {"theorist", "computational", "phenomenologist", "referee", "scholar_1", "scholar_2"}
DEFAULT_NAMES = (
    "Theory Chair",
    "Compute Lead",
    "Observational Lead",
    "Chief Referee",
    "Geometry Fellow",
    "Emergence Fellow",
)
VALID_SYMPY = (
    "import sympy as sp\n"
    "a = sp.Symbol('a', positive=True)\n"
    "E = -sp.pi**2 / (720 * a**3)\n"
    "assert sp.simplify(sp.diff(E, a) - sp.pi**2 / (240 * a**4)) == 0\n"
    "print('CASIMIR_VERIFIED')\n"
)

# agent_id -> (full name, team role, home zone)
CUSTOM_TEAM = {
    "ada": ("Ada Lovelace", "proposer", "chalkboard"),
    "grace": ("Grace Hopper", "formal_theorist", "chalkboard"),
    "alan": ("Alan Turing", "referee", "podium"),
    "hedy": ("Hedy Lamarr", "scholar", "scholars_commons"),
}


def _client() -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 5000))
    return httpx.AsyncClient(transport=transport, base_url="http://localhost")


def _proposal(title: str) -> str:
    return json.dumps(
        {
            "title": title,
            "physical_regime": "3+1D free electromagnetic field between parallel PEC plates",
            "assumptions": ["Perfectly conducting plates", "Zeta regularization"],
            "core_ansatz_latex": r"\mathcal{E}(a) = -\frac{\pi^2 \hbar c}{720 a^3}",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Quantize the transverse modes.",
                    "latex": r"\omega_n = n\pi c / a",
                },
                {
                    "step_number": 2,
                    "statement": "Regularize the mode sum.",
                    "latex": r"\mathcal{E}(a) = -\frac{\pi^2 \hbar c}{720 a^3}",
                },
            ],
            "limiting_cases": ["a -> infinity: the energy shift vanishes."],
            "falsifiable_prediction": "Attractive pressure F/A = -pi^2 hbar c / (240 a^4).",
            "sympy_code": VALID_SYMPY,
        }
    )


@pytest.mark.asyncio
@pytest.mark.e2e
async def test_replace_default_team_over_api_and_solve_custom_problem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    prev_store = app_module.STORE
    store = PersistenceStore(f"sqlite:///{tmp_path / 'custom_team_api.db'}")
    set_persistence_store(store, clear_cache=True)

    async def _fake_arxiv(problem: str, max_results: int = 4) -> list[ArxivPaper]:
        return []

    monkeypatch.setattr("backend.orchestrator.fetch_arxiv_papers", _fake_arxiv)

    # Which agent (by system-prompt name) answered each kind of request.
    answered_by: dict[str, set[str]] = {}
    system_prompts: list[str] = []
    unexpected: list[str] = []

    def _speaker(system_prompt: str) -> str:
        return next(
            (name for name, _, _ in CUSTOM_TEAM.values() if name in system_prompt), "<unknown>"
        )

    async def _fake_dispatch(
        self: BudgetedLLMClient, cfg: LLMConfig, system_prompt: str, user_prompt: str
    ) -> str:
        system_prompts.append(system_prompt)

        def _kind(kind: str) -> None:
            answered_by.setdefault(kind, set()).add(_speaker(system_prompt))

        if "Propose an independent physics derivation graph" in user_prompt:
            _kind("proposal")
            return _proposal(f"Casimir Ansatz by {_speaker(system_prompt)}")
        if user_prompt.startswith("Verification Digest:"):
            _kind("audit")
            return json.dumps({"fatal_flags": [], "summary": "All Casimir checks verified."})
        if "Return JSON: {target_step_number, severity," in user_prompt:
            _kind("critique")
            return json.dumps(
                {
                    "target_step_number": 1,
                    "severity": "MAJOR",
                    "objection": "Show the heat-kernel equivalence explicitly.",
                    "suggested_fix_latex": r"\int_0^\infty dt\, t^{-3/2}",
                    "rebuttal": "Pending.",
                    "resolved": False,
                }
            )
        if "Return JSON: {rebuttal, resolved}" in user_prompt:
            _kind("rebuttal")
            return json.dumps({"rebuttal": "Acknowledged.", "resolved": False})
        if "Score ONLY these non-self proposals:" in user_prompt:
            _kind("ballot")
            ballots = [
                {
                    "target_proposal_id": pid,
                    "mathematical_consistency": 8.5,
                    "limiting_case_recovery": 8.5,
                    "empirical_compatibility": 8.5,
                    "falsifiability": 8.5,
                    "rationale": f"Scored {pid}",
                }
                for pid in ("P1", "P2", "P3", "P1-G1", "P1-G2")
                if f"'{pid}'" in user_prompt
            ]
            return json.dumps({"ballots": ballots})
        if "Open Unresolved Critiques:" in user_prompt:
            _kind("bridge")
            return json.dumps(
                {"bridge_idea": "Heat-kernel bridge", "suggested_ansatz_latex": r"\mathcal{E}"}
            )
        if "Synthesize an upgraded evolutionary proposal" in user_prompt:
            _kind("synthesis")
            return _proposal("Gen-2 Unified Casimir Derivation")
        if user_prompt.startswith("Final Verification Digest:"):
            _kind("final_verification_signoff")
            return json.dumps({"verified": True, "summary": "Final verification passed."})
        if "Return JSON: {ste100_markdown}" in user_prompt:
            _kind("ste100")
            return json.dumps(
                {
                    "ste100_markdown": (
                        "### 1. What Problem We Studied\nTwo metal plates attract in empty space.\n"
                    )
                }
            )
        if "Return JSON: {title, technical_paper_markdown}" in user_prompt:
            _kind("paper")
            return json.dumps(
                {
                    "title": "Casimir Energy Between Parallel Plates",
                    "technical_paper_markdown": "### Abstract\nWe derive the Casimir energy.\n",
                }
            )
        if "Manuscript Digest:" in user_prompt:
            _kind("manuscript_signoff")
            return json.dumps({"approved": True, "caveats": []})

        unexpected.append(user_prompt[:160])
        return "{}"

    monkeypatch.setattr(BudgetedLLMClient, "_dispatch_provider", _fake_dispatch)

    try:
        async with _client() as c:
            # 1. Start from the seeded default team.
            res = await c.get("/api/researchers")
            assert {r["agent_id"] for r in res.json()["researchers"]} == DEFAULT_IDS

            # 2. Add the new team first (the API forbids dropping below a runnable team).
            for aid, (name, role, zone) in CUSTOM_TEAM.items():
                created = await c.post(
                    "/api/researchers",
                    json={
                        "agent_id": aid,
                        "name": name,
                        "role_title": f"Custom {role}",
                        "specialty": "Casimir physics and zeta regularization",
                        "role": role,
                        "home_zone": zone,
                        "initials": aid[:2].upper(),
                    },
                )
                assert created.status_code == 200, created.text

            # 3. Delete every default researcher.
            for aid in sorted(DEFAULT_IDS):
                deleted = await c.delete(f"/api/researchers/{aid}")
                assert deleted.status_code == 200, f"{aid}: {deleted.text}"

            active = (await c.get("/api/researchers")).json()["researchers"]
            assert {r["agent_id"] for r in active} == set(CUSTOM_TEAM)
            presets_roster = (await c.get("/api/presets")).json()["roster"]
            assert {r["agent_id"] for r in presets_roster} == set(CUSTOM_TEAM)

            # 4. Solve a custom problem through the session API, phase by phase.
            created_session = await c.post(
                "/api/sessions",
                json={
                    "problem": PROBLEM,
                    "scenario_key": "custom",
                    "budget_per_agent": 20,
                    "max_generations": 2,
                    "search_mode": "standard",
                    "auto_run": False,
                    "llm_config": {
                        "provider": "openai",
                        "model": "gpt-4o",
                        "api_key": "sk-test-custom-team",
                    },
                },
            )
            assert created_session.status_code == 200, created_session.text
            sid = created_session.json()["session_id"]

            phase = "idle"
            steps = 0
            while phase != "completed" and steps < 20:
                adv = await c.post(f"/api/sessions/{sid}/advance")
                assert adv.status_code == 200, adv.text
                phase = adv.json()["phase"]
                steps += 1
            assert phase == "completed"

            snap: dict[str, Any] = (await c.get(f"/api/sessions/{sid}")).json()
            events_body = (await c.get(f"/api/sessions/{sid}/events")).text
            report_md = (await c.get(f"/api/sessions/{sid}/report.md")).text
    finally:
        set_persistence_store(prev_store, clear_cache=True)
        store.close()

    # --- Only the new team took part --------------------------------------------------------
    assert {a["profile"]["agent_id"] for a in snap["agents"]} == set(CUSTOM_TEAM)
    assert set(snap["budgets"]) == set(CUSTOM_TEAM)
    assert all(stats["max"] == 20 and stats["used"] <= 20 for stats in snap["budgets"].values())
    assert {p["author_id"] for p in snap["proposals"]} <= {"ada", "grace", "hedy"}
    assert not unexpected, f"Unexpected prompts: {unexpected}"
    assert not any(name in sp for sp in system_prompts for name in DEFAULT_NAMES)
    seen_agent_ids: set[str] = set()
    for line in events_body.splitlines():
        if line.startswith("data: "):
            ev = json.loads(line[len("data: ") :])
            agent_id = (ev.get("payload") or {}).get("agent_id")
            if agent_id is not None:
                seen_agent_ids.add(agent_id)
    assert seen_agent_ids, "expected agent events in the SSE replay"
    assert seen_agent_ids <= set(CUSTOM_TEAM)

    # --- Each stage was routed to the right role (with fallbacks where a role is empty) -----
    assert answered_by["proposal"] <= {"Ada Lovelace", "Grace Hopper", "Hedy Lamarr"}
    assert answered_by["audit"] == {"Alan Turing"}  # referee
    assert answered_by["manuscript_signoff"] == {"Alan Turing"}  # referee
    assert answered_by["bridge"] == {"Hedy Lamarr"}  # scholar
    assert answered_by["synthesis"] == {"Grace Hopper"}  # formal theorist
    assert answered_by["paper"] == {"Grace Hopper"}  # formal theorist
    assert answered_by["ste100"] == {"Hedy Lamarr"}  # phenomenologist -> repair_scholar -> scholar
    assert "final_verification_signoff" not in answered_by  # nobody holds the computational role

    # --- Report ------------------------------------------------------------------------------
    assert "Multi-Model Decorrelation:" in report_md
    assert not any(name in report_md for name in DEFAULT_NAMES)
    assert snap["decorrelation"]["agent_assignments"].keys() == set(CUSTOM_TEAM)
