"""Integration tests for WS-1: real scipy/mpmath sandbox execution and multi-turn Compute Lab REPL."""

from __future__ import annotations

import json

import pytest

from backend.orchestrator import DeliberationSession
from backend.provers import sandbox as sandbox_mod
from backend.provers.scratchpad import run_compute_step
from backend.schemas import ArxivPaper, LLMConfig, PhaseId


async def _no_arxiv(_problem: str, _max_results: int) -> list[ArxivPaper]:
    return []


@pytest.mark.integration
def test_real_sandbox_executes_mpmath_and_scipy_without_assertions() -> None:
    mp_res = run_compute_step(
        "import mpmath as mp\n"
        "mp.mp.dps = 25\n"
        "r = mp.findroot(lambda x: mp.cos(x) - x, 0.5)\n"
        "q = mp.quad(lambda t: mp.exp(-t**2), [0, mp.inf])\n"
        "print('ROOT=', mp.nstr(r, 12))\n"
        "print('GAUSS=', mp.nstr(q, 12))\n",
        timeout_seconds=15.0,
    )
    assert mp_res.status == "VERIFIED", mp_res.stderr
    assert "ROOT= 0.739085133215" in mp_res.stdout
    assert "GAUSS= 0.886226925453" in mp_res.stdout

    # Numerical physics check: 1D quantum harmonic oscillator eigenvalues via finite-difference + scipy.linalg.eigvalsh
    # and ODE check via scipy.integrate.solve_ivp + quadrature via scipy.integrate.quad.
    scipy_res = run_compute_step(
        "import numpy as np\n"
        "import scipy.integrate as spi\n"
        "import scipy.linalg as spl\n"
        "N = 200\n"
        "x = np.linspace(-8.0, 8.0, N)\n"
        "dx = x[1] - x[0]\n"
        "diag = 1.0 / dx**2 + 0.5 * x**2\n"
        "off = -0.5 / dx**2 * np.ones(N - 1)\n"
        "H = np.diag(diag) + np.diag(off, 1) + np.diag(off, -1)\n"
        "eigs = spl.eigvalsh(H)[:3]\n"
        "area, _ = spi.quad(lambda t: np.exp(-t), 0.0, np.inf)\n"
        "sol = spi.solve_ivp(lambda t, y: [-y[0]], [0.0, 1.0], [1.0], rtol=1e-8)\n"
        "print('QHO=', [round(float(e), 2) for e in eigs])\n"
        "print('AREA=', round(float(area), 6))\n"
        "print('ODE_END=', round(float(sol.y[0, -1]), 5))\n",
        timeout_seconds=15.0,
    )
    assert scipy_res.status == "VERIFIED", scipy_res.stderr
    assert "QHO= [0.5, 1.5, 2.5]" in scipy_res.stdout
    assert "AREA= 1.0" in scipy_res.stdout
    assert "ODE_END= 0.36788" in scipy_res.stdout


@pytest.mark.integration
def test_runtime_sandbox_blocks_scipy_io_even_if_ast_validator_bypassed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sandbox_mod, "validate_verification_ast", lambda *_a, **_kw: None)
    res = run_compute_step("import scipy.io\nprint(scipy.io)\n", timeout_seconds=10.0)
    assert res.status == "FAILED"
    assert "blocked" in res.stderr.lower()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_phase1_interactive_scratchpad_feeds_real_stdout_and_charges_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = DeliberationSession(
        problem="Compute the ground-state energy of the 1D quantum harmonic oscillator (hbar=m=omega=1).",
        scenario_key="custom_qho_repl",
        budget_per_agent=10,
        max_generations=1,
        search_mode="standard",
        max_scratchpad_turns=3,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-ws1-test"),
        pace_seconds=0.0,
        arxiv_fetcher=_no_arxiv,
    )

    noether_prompts: list[str] = []
    noether_turn = 0

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        nonlocal noether_turn
        if "Dr. Emmy Noether" in system_prompt:
            noether_prompts.append(user_prompt)
            noether_turn += 1
            if noether_turn == 1:
                return json.dumps(
                    {
                        "action": "compute",
                        "note": "Numerically diagonalize 1D harmonic oscillator Hamiltonian",
                        "code": (
                            "import numpy as np\n"
                            "import scipy.linalg as spl\n"
                            "x = np.linspace(-8.0, 8.0, 160)\n"
                            "dx = x[1] - x[0]\n"
                            "H = np.diag(1.0 / dx**2 + 0.5 * x**2) "
                            "+ np.diag(-0.5 / dx**2 * np.ones(159), 1) "
                            "+ np.diag(-0.5 / dx**2 * np.ones(159), -1)\n"
                            "e0 = float(spl.eigvalsh(H)[0])\n"
                            "print('NUM_E0=', round(e0, 2))\n"
                        ),
                    }
                )
            if noether_turn == 2:
                return json.dumps(
                    {
                        "action": "compute",
                        "note": "Verify symbolic Gaussian ground-state expectation value",
                        "code": (
                            "import sympy as sp\n"
                            "x = sp.Symbol('x', real=True)\n"
                            "psi = sp.exp(-x**2 / 2)\n"
                            "Hpsi = -sp.Rational(1, 2) * sp.diff(psi, x, 2) + sp.Rational(1, 2) * x**2 * psi\n"
                            "print('SYM_E0=', sp.simplify(Hpsi / psi))\n"
                        ),
                    }
                )
            return json.dumps(
                {
                    "title": "Exact & Numerical 1D Harmonic Oscillator Ground State",
                    "physical_regime": "1D non-relativistic quantum mechanics (hbar = m = omega = 1)",
                    "assumptions": ["V(x) = x^2 / 2", "Normalizable L^2(R) wavefunction"],
                    "core_ansatz_latex": r"E_0 = \frac{1}{2}, \quad \psi_0(x) = \pi^{-1/4} e^{-x^2/2}",
                    "steps": [
                        {
                            "step_number": 1,
                            "statement": "Diagonalize discretized Hamiltonian and verify eigenvalue E_0 = 1/2.",
                            "latex": r"\hat{H}\psi_0 = \frac{1}{2}\psi_0",
                        }
                    ],
                    "limiting_cases": ["Zero-point energy remains finite as n -> 0"],
                    "falsifiable_prediction": "Level spacing Delta E = 1 across all excited states.",
                    "sympy_code": (
                        "import sympy as sp\n"
                        "x = sp.Symbol('x', real=True)\n"
                        "psi = sp.exp(-x**2 / 2)\n"
                        "Hpsi = -sp.Rational(1, 2) * sp.diff(psi, x, 2) + sp.Rational(1, 2) * x**2 * psi\n"
                        "assert sp.simplify(Hpsi / psi - sp.Rational(1, 2)) == 0\n"
                    ),
                }
            )

        # Other proposers return immediately without scratchpad turns
        return json.dumps(
            {
                "title": "Ladder Operator QHO Ground State",
                "physical_regime": "1D quantum mechanics",
                "assumptions": ["[a, a^dag] = 1"],
                "core_ansatz_latex": r"E_0 = \frac{1}{2}",
                "steps": [{"step_number": 1, "statement": "a|0>=0", "latex": r"H = a^\dagger a + 1/2"}],
                "limiting_cases": ["n=0 gives E_0=1/2"],
                "falsifiable_prediction": "E_n = n + 1/2",
                "sympy_code": (
                    "import sympy as sp\n"
                    "n = sp.Symbol('n', integer=True, nonnegative=True)\n"
                    "E = n + sp.Rational(1, 2)\n"
                    "assert E.subs(n, 0) == sp.Rational(1, 2)\n"
                ),
            }
        )

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)

    # Phase 1: Noether runs 2 real sandbox compute turns + 1 final proposal turn = 3 calls
    await session.advance_one_phase()
    assert session.phase == PhaseId.GROUNDING_BRAINSTORM
    assert len(noether_prompts) == 3
    assert "NUM_E0= 0.5" in noether_prompts[1]
    assert "NUM_E0= 0.5" in noether_prompts[2]
    assert "SYM_E0= 1/2" in noether_prompts[2]

    scratch_events = [e for e in session.events if e.event_type == "scratchpad_executed"]
    assert len(scratch_events) == 2
    assert scratch_events[0].payload["agent_id"] == "theorist"
    assert scratch_events[0].payload["status"] == "VERIFIED"
    assert "NUM_E0= 0.5" in scratch_events[0].payload["stdout"]
    assert "SYM_E0= 1/2" in scratch_events[1].payload["stdout"]

    # BudgetGuard accurately charged 3 calls for theorist and 1 call each for the other proposers
    assert session.budget.used("theorist") == 3
    assert session.budget.used("computational") == 1
    assert session.budget.used("phenomenologist") == 1
    assert session.budget.used("scholar_1") == 1


@pytest.mark.asyncio
@pytest.mark.integration
async def test_scratchpad_respects_turn_cap_and_closing_reserve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Max turn cap stops an agent that keeps requesting action="compute".
    session = DeliberationSession(
        problem="Test scratchpad bounds.",
        scenario_key="custom_bounds",
        budget_per_agent=10,
        max_scratchpad_turns=2,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-ws1-test"),
        pace_seconds=0.0,
        arxiv_fetcher=_no_arxiv,
    )

    calls = 0

    async def _always_compute(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        nonlocal calls
        calls += 1
        return json.dumps({"action": "compute", "note": f"turn {calls}", "code": "print(42)"})

    monkeypatch.setattr(session.llm, "_dispatch_provider", _always_compute)
    res = await session._call_agent_with_scratchpad(
        agent_id="theorist",
        agent_role_prompt="You are Dr. Emmy Noether.",
        phase="grounding_and_brainstorm",
        generation=1,
        purpose="Test cap",
        user_prompt="Compute something.",
        fallback_payload={"title": "fallback"},
        allow_reserve=False,
    )
    # 1 initial turn + 2 follow-up turns = 3 total LLM calls (2 sandbox executions).
    assert calls == 3
    assert session.budget.used("theorist") == 3
    assert res.fallback_reason == "scratchpad_ended_without_final_payload"
    assert res.data == {}
    assert len([e for e in session.events if e.event_type == "scratchpad_executed"]) == 2

    # 2. BudgetGuard closing reserve prevents burning the reserved call on scratchpad loops.
    session2 = DeliberationSession(
        problem="Test reserve bound.",
        scenario_key="custom_reserve",
        budget_per_agent=4,
        max_scratchpad_turns=3,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-ws1-test"),
        pace_seconds=0.0,
        arxiv_fetcher=_no_arxiv,
    )
    # Burn 2 exploratory calls so only 1 exploratory call remains (closing_reserve=1).
    session2.budget.consume("theorist", "test", 1, "burn-1")
    session2.budget.consume("theorist", "test", 1, "burn-2")

    monkeypatch.setattr(session2.llm, "_dispatch_provider", _always_compute)
    await session2._call_agent_with_scratchpad(
        agent_id="theorist",
        agent_role_prompt="You are Dr. Emmy Noether.",
        phase="grounding_and_brainstorm",
        generation=1,
        purpose="Test reserve",
        user_prompt="Compute something.",
        fallback_payload={"title": "fallback"},
        allow_reserve=False,
    )
    # Used 1 exploratory call (total 3/4), stopped cleanly without touching closing reserve!
    assert session2.budget.used("theorist") == 3
    assert session2.budget.remaining("theorist") == 1
    assert len([e for e in session2.events if e.event_type == "scratchpad_executed"]) == 0
