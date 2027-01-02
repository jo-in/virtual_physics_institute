"""Phase 1-5 execution runners for DeliberationSession."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

from ..llm_provider import (
    BRIDGE_BLOCK_FIELDS,
    CRITIQUE_BLOCK_FIELDS,
    LEMMA_PROOF_BLOCK_FIELDS,
    PROPOSAL_BLOCK_FIELDS,
    REPAIR_BLOCK_FIELDS,
    STE100_BLOCK_FIELDS,
    TECHNICAL_PAPER_BLOCK_FIELDS,
)
from ..payloads import (
    BALLOTS_JSON_SCHEMA,
    BRIDGE_JSON_SCHEMA,
    COMP_SIGNOFF_JSON_SCHEMA,
    CONSTRAINT_SPEC_JSON_SCHEMA,
    CRITIQUE_JSON_SCHEMA,
    LEMMA_PLAN_JSON_SCHEMA,
    LEMMA_PROOF_JSON_SCHEMA,
    LEMMA_PROOF_WITH_SCRATCHPAD_JSON_SCHEMA,
    PHASE2_AUDIT_JSON_SCHEMA,
    PROPOSAL_JSON_SCHEMA,
    REBUTTAL_JSON_SCHEMA,
    REFEREE_SIGNOFF_JSON_SCHEMA,
    REPAIR_PATCH_JSON_SCHEMA,
    STE100_JSON_SCHEMA,
    TECHNICAL_PAPER_JSON_SCHEMA,
    AuditPayload,
    BridgePayload,
    CompSignoffPayload,
    CritiquePayload,
    RebuttalPayload,
    RepairPatchPayload,
    SignoffPayload,
    build_ballots_json_schema,
    coerce_adversarial_checks,
    coerce_ballots,
    coerce_payload,
    coerce_script_assessments,
)
from ..schemas import (
    DEFAULT_AI_DISCLAIMER,
    DerivationStep,
    DualFormatReport,
    PhaseId,
    Proposal,
    ProverCheckResult,
    RubricVote,
    StepCritique,
    VerificationArtifact,
    ZoneId,
)
from .mcts_runner import checkpoint_fallback_template
from .prompts import (
    NO_FORMAT_INSTRUCTION,
    build_critique_prompt,
    build_manuscript_lint_rewrite_prompt,
    build_phase1_proposal_prompt,
    build_phase2_audit_prompt,
    build_rebuttal_prompt,
    build_repair_patch_prompt,
    build_rubric_ballot_prompt,
)
from .report_fallback import build_custom_paper_fallback, build_custom_ste100_fallback
from .report_lint import (
    ReportLintIssue,
    has_blocking_lint_issues,
    lint_report_markdown,
    sanitize_caveat_text,
    sanitize_markdown_hygiene,
)

if TYPE_CHECKING:
    from .session import DeliberationSession


async def _ensure_literature_grounded(session: DeliberationSession) -> str:
    """Populate pinned refs, arXiv papers, and WS-5 LaTeX extractions once per session."""
    import agentic_science_core.orchestrator as orch_pkg

    if session.store and session.project_id and not session.paper_extractions:
        session.paper_extractions = session.store.list_project_reference_extractions(
            session.project_id
        )

    if not session._literature_grounded and not session.papers:
        session._literature_grounded = True
        librarian_id = next(
            (aid for aid, ag in session.agents.items() if ag.profile.home_zone == ZoneId.LIBRARY),
            next(iter(session.agents.keys())),
        )
        session._move_agent(
            librarian_id,
            ZoneId.LIBRARY,
            "Querying arXiv preprints & empirical bounds",
            "Pulling arXiv constraints so every ansatz respects known symmetries and lattice/observational data.",
        )
        pinned_refs = (
            session.store.list_project_references(session.project_id)
            if session.store and session.project_id
            else []
        )
        fetch_error: str | None = None
        fetched = []
        if session._arxiv_fetcher is not None:
            try:
                fetched = await session._arxiv_fetcher(session.problem, 4)
            except Exception as exc:  # noqa: BLE001
                fetch_error = type(exc).__name__
        elif orch_pkg.fetch_arxiv_papers is not None:
            try:
                fetched = await orch_pkg.fetch_arxiv_papers(session.problem, max_results=4)
            except Exception as exc:  # noqa: BLE001
                fetch_error = type(exc).__name__
        elif hasattr(session.plugin, "fetch_literature_ex"):
            res = await session.plugin.fetch_literature_ex(session.problem, max_results=4)
            fetched = res.papers
            fetch_error = res.error
        elif hasattr(session.plugin, "fetch_literature"):
            try:
                fetched = await session.plugin.fetch_literature(session.problem, max_results=4)
            except Exception as exc:  # noqa: BLE001
                fetch_error = type(exc).__name__

        session.arxiv_fetch_error = fetch_error
        seen_urls = {p.url for p in pinned_refs}
        seen_ids = {p.arxiv_id for p in pinned_refs if p.arxiv_id}
        merged = list(pinned_refs) + [
            p for p in fetched if p.url not in seen_urls and p.arxiv_id not in seen_ids
        ]
        session.papers = merged
        if fetch_error is not None:
            session._emit(
                "arxiv_fetch_failed",
                {"reason": fetch_error, "pinned_count": len(pinned_refs)},
            )
        session._emit(
            "arxiv_loaded",
            {"papers": [p.model_dump() for p in session.papers], "fetch_error": fetch_error},
        )
        session.mcts.ensure_root(session.problem, session._blackboard_dict())
        await session._pause()

    fmt_lit = getattr(session.plugin, "format_literature_grounding", None)
    return fmt_lit(session.paper_extractions, session.problem) if callable(fmt_lit) else ""


async def run_phase0_spec_formalization(session: DeliberationSession) -> None:
    """Phase 0: Safety intake gate + Literature grounding + Frozen Constraint Spec formalization."""
    session._set_phase(PhaseId.SPEC_FORMALIZATION)
    if not session._intake_safety_checked:
        session.evaluate_safety_gate(
            "phase0_intake",
            {
                "problem": session.problem,
                "scenario_key": session.scenario_key,
                "domain_id": session.plugin.manifest.domain_id,
            },
        )
        session._intake_safety_checked = True
    session.mcts.ensure_root(session.problem, session._blackboard_dict())

    lit_block = await _ensure_literature_grounded(session)

    if (
        session.constraint_spec is None
        and session.enable_phase0_spec
        and session.llm.is_live_provider
    ):
        spec_author_id = session.role_agent("formal_theorist", spendable=True, allow_reserve=False)
        if spec_author_id is not None:
            spec_author = session.agents[spec_author_id]
            session._move_agent(
                spec_author_id,
                ZoneId.CHALKBOARD,
                "Formalizing Phase 0 frozen physics constraint spec",
                "Compiling frozen dimensional, symmetry, and limiting-case checks before brainstorming.",
            )
            build_spec_prompt = getattr(session.plugin, "build_phase0_spec_prompt", None)
            parse_spec_fn = getattr(session.plugin, "parse_constraint_spec", None)
            if not callable(build_spec_prompt) or not callable(parse_spec_fn):
                return
            build_spec_sys = getattr(session.plugin, "build_phase0_spec_system_prompt", None)
            spec_role_prompt = (
                build_spec_sys(spec_author.profile.name, spec_author.profile.role_title)
                if callable(build_spec_sys)
                else (
                    f"You are {spec_author.profile.name}, {spec_author.profile.role_title}. "
                    "Formalize an independent, executable Constraint Spec."
                )
            )
            spec_res = await session.llm.call_agent_json_ex(
                agent_id=spec_author_id,
                agent_Role_prompt=spec_role_prompt,
                phase=session.phase.value,
                generation=session.generation,
                purpose="Phase-0 Frozen Constraint Spec",
                user_prompt=build_spec_prompt(
                    session.problem,
                    session.directives,
                    session.papers,
                    literature_grounding=lit_block,
                ),
                fallback_payload={},
                allow_reserve=False,
                json_schema=session._plugin_json_schema("constraint_spec", CONSTRAINT_SPEC_JSON_SCHEMA),
                schema_name="vpi_constraint_spec",
            )
            if spec_res.fallback_reason is None:
                parsed_spec = parse_spec_fn(
                    spec_res.data, authored_by=spec_author.profile.name
                )
                if parsed_spec is not None:
                    session.constraint_spec = parsed_spec
                    session._emit(
                        "constraint_spec_frozen",
                        {"constraint_spec": parsed_spec.model_dump()},
                    )
            else:
                session._check_live_llm_breaker("Phase 0")
            await session._pause()
    elif session.constraint_spec is not None:
        session._emit(
            "constraint_spec_frozen",
            {"constraint_spec": session.constraint_spec.model_dump()},
        )


async def run_phase1_grounding_and_brainstorm(session: DeliberationSession) -> None:
    """Phase 1: Safety intake gate (if Phase 0 skipped) + literature grounding + parallel brainstorm."""
    session._set_phase(PhaseId.GROUNDING_BRAINSTORM)
    if not session._intake_safety_checked:
        session.evaluate_safety_gate(
            "phase0_intake",
            {
                "problem": session.problem,
                "scenario_key": session.scenario_key,
                "domain_id": session.plugin.manifest.domain_id,
            },
        )
        session._intake_safety_checked = True
    session.mcts.ensure_root(session.problem, session._blackboard_dict())

    # 1. Literature grounding in arXiv Library (idempotent when Phase 0 already ran)
    lit_block = await _ensure_literature_grounded(session)

    # 1c. Optional WS-4 Verified Lemma DAG decomposition & topological execution
    if session.derivation_mode == "lemma_dag" and session.llm.is_live_provider:
        dag_prop = await _run_phase1_lemma_dag(session)
        if dag_prop is not None:
            existing_idx = next(
                (i for i, p in enumerate(session.proposals) if p.proposal_id == dag_prop.proposal_id),
                None,
            )
            if existing_idx is not None:
                session.proposals[existing_idx] = dag_prop
            else:
                session.proposals.append(dag_prop)
            nid = f"N-{dag_prop.proposal_id}"
            if nid in session.mcts.nodes:
                session.mcts.update_node_from_proposal(nid, dag_prop, session._blackboard_dict())
            else:
                session.mcts.add_child_checkpoint(
                    node_id=nid,
                    parent_node_id="root",
                    branch_label=f"{dag_prop.proposal_id}: {dag_prop.title[:56]}",
                    proposal=dag_prop,
                    author_id=dag_prop.author_id,
                    author_name=dag_prop.author_name,
                    blackboard_snapshot=session._blackboard_dict(),
                    prior_score=0.88,
                )
            session._emit("proposal_posted", {"proposal": dag_prop.model_dump()})
            session._emit("mcts_tree_updated", {"tree": session.mcts.summary_dict()})
            await session._pause()
            return

    # 2. Isolated Parallel Brainstorm
    assign_tracks_fn = getattr(session.plugin, "assign_methodology_tracks", None)
    track_map = (
        assign_tracks_fn({aid: ag.profile.role for aid, ag in session.agents.items()})
        if session.enable_triangulation and callable(assign_tracks_fn)
        else {}
    )
    templates = session._blueprint["proposals_gen1"]
    custom_proposers = [
        aid for aid, ag in session.agents.items()
        if not ag.profile.is_default and ag.profile.role != "referee"
    ]
    template_aids = {t["author_id"] for t in templates}
    all_draft_targets: list[dict[str, Any]] = [t for t in templates if t["author_id"] in session.agents]
    used_ids = {p.proposal_id for p in session.proposals} | {
        str(t.get("proposal_id", "")) for t in all_draft_targets if t.get("proposal_id")
    }

    def _next_pid() -> str:
        n = 1
        while f"P{n}" in used_ids:
            n += 1
        pid = f"P{n}"
        used_ids.add(pid)
        return pid

    def _fallback_draft_target(proposal_id: str, aid: str, ag_prof: Any) -> dict[str, Any]:
        return {
            "proposal_id": proposal_id,
            "author_id": aid,
            "author_name": ag_prof.name,
            "is_wildcard_scholar": ag_prof.is_scholar,
            "title": f"Theoretical Formulation ({ag_prof.name})",
            "physical_regime": f"{ag_prof.role_title} formulation",
            "domain": ag_prof.role_title,
            "assumptions": ["Gauge invariance", "Unitarity", "Conservation laws"],
            "core_ansatz_latex": "\\mathcal{L}_{\\mathrm{eff}} = \\dots",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "State initial ansatz and symmetry algebra",
                    "latex": "\\mathcal{S} = \\int d^4x \\, \\mathcal{L}_{\\mathrm{eff}}",
                }
            ],
            "limiting_cases": ["Asymptotic weak-field limit"],
            "falsifiable_prediction": "Observable scaling behavior in asymptotic limit",
            "sympy_code": "import sympy as sp\nx = sp.Symbol('x', real=True)\nassert sp.simplify(sp.diff(x**2, x) - 2 * x) == 0\n",
            "cadabra_code": "",
            "lean4_code": "",
        }

    for aid in custom_proposers:
        if aid not in template_aids:
            all_draft_targets.append(
                _fallback_draft_target(_next_pid(), aid, session.agents[aid].profile)
            )

    if not all_draft_targets:
        for aid, ag in session.agents.items():
            if ag.profile.role != "referee":
                all_draft_targets.append(
                    _fallback_draft_target(_next_pid(), aid, ag.profile)
                )

    # Idempotent retry: skip authors who already drafted a proposal in this generation.
    existing_authors_this_gen = {
        p.author_id for p in session.proposals if p.generation == session.generation
    }
    all_draft_targets = [
        t for t in all_draft_targets if t["author_id"] not in existing_authors_this_gen
    ]

    async def _draft_one(tpl: dict[str, Any]) -> Proposal | None:
        aid = tpl["author_id"]
        if not session.budget.can_spend(aid, allow_reserve=False):
            return None

        agent = session.agents[aid]
        is_live = session.llm.is_live_for_agent(aid)
        if is_live:
            speech = (
                "Wildcard PhD idea: exploring a fresh cross-disciplinary ansatz in Chalkboard Hall..."
                if agent.profile.is_scholar
                else "Formulating independent ansatz for the posed problem..."
            )
        else:
            speech = (
                f"Wildcard PhD idea: introducing '{tpl['title']}' into Chalkboard Hall!"
                if agent.profile.is_scholar
                else f"Drafting independent ansatz: {tpl['title']}"
            )
        session._move_agent(aid, ZoneId.CHALKBOARD, "Formulating isolated ansatz", speech)

        track = track_map.get(aid, "")
        domain_prompt_hook = getattr(session.plugin, "proposal_prompt_instructions", None)
        domain_instructions = domain_prompt_hook() if callable(domain_prompt_hook) else ""
        user_prompt = build_phase1_proposal_prompt(
            session.problem,
            session.directives,
            session.papers,
            max_scratchpad_turns=session.max_scratchpad_turns,
            constraint_spec_contract=(
                session.constraint_spec.prompt_contract()
                if session.constraint_spec is not None
                else ""
            ),
            methodology_instruction=(
                getattr(session.plugin, "methodology_track_instruction", lambda _t: "")(track)
                if track
                else ""
            ),
            literature_grounding=lit_block,
            domain_instructions=domain_instructions,
        )
        call_res = await session._call_agent_with_scratchpad(
            agent_id=aid,
            agent_role_prompt=(
                f"You are {agent.profile.name}, {agent.profile.role_title}. "
                f"{agent.profile.specialty}"
            ),
            phase=session.phase.value,
            generation=session.generation,
            purpose="Isolated Phase-1 Ansatz Brainstorm",
            user_prompt=user_prompt,
            fallback_payload=tpl,
            allow_reserve=False,
        )
        if is_live and call_res.fallback_reason is not None:
            agent.status_text = f"Drafting failed ({call_res.fallback_reason})"
            return None

        prop = session._build_proposal_from_data(
            proposal_id=tpl["proposal_id"],
            author_id=aid,
            author_name=agent.profile.name,
            is_scholar=agent.profile.is_scholar,
            data=call_res.data,
            tpl=tpl,
        )
        if track:
            prop.methodology_track = track
        if is_live:
            post_speech = (
                f"Wildcard PhD idea: introducing '{prop.title}' into Chalkboard Hall!"
                if agent.profile.is_scholar
                else f"Drafted independent ansatz: {prop.title}"
            )
            session._move_agent(aid, ZoneId.CHALKBOARD, f"Posted {prop.proposal_id}", post_speech)
        return prop

    drafted = await asyncio.gather(*[_draft_one(t) for t in all_draft_targets])
    if (
        session.llm.is_live_provider
        and not any(p is not None for p in drafted)
        and not session.proposals
    ):
        from .session import PhaseExecutionError

        last_reason = (
            session.live_llm_failures[-1].get("reason", "provider error")
            if session.live_llm_failures
            else "provider error"
        )
        raise PhaseExecutionError(
            f"Phase 1 failed: no live agent produced a valid proposal ({last_reason})."
        )
    priors = {"P1": 0.86, "P2": 0.78, "P3": 0.62, "P4": 0.84}
    for prop in drafted:
        if prop is not None:
            session.proposals.append(prop)
            session.mcts.add_child_checkpoint(
                node_id=f"N-{prop.proposal_id}",
                parent_node_id="root",
                branch_label=f"{prop.proposal_id}: {prop.title[:56]}",
                proposal=prop,
                author_id=prop.author_id,
                author_name=prop.author_name,
                blackboard_snapshot=session._blackboard_dict(),
                prior_score=priors.get(prop.proposal_id, 0.75),
            )
            session._emit("proposal_posted", {"proposal": prop.model_dump()})
            await session._pause()

    session._emit("mcts_tree_updated", {"tree": session.mcts.summary_dict()})


async def run_phase2_formalize_and_verify(session: DeliberationSession) -> None:
    """Phase 2: Multi-prover verification suite, inner self-repair loop, and referee audit."""
    session._set_phase(PhaseId.FORMALIZE_VERIFY)

    tpl_by_id = {t["proposal_id"]: t for t in session._blueprint["proposals_gen1"]}
    active = [p for p in session.proposals if not p.pruned and p.generation == session.generation]

    session.evaluate_safety_gate(
        "formalize_and_verify",
        {
            "generation": session.generation,
            "proposals": [p.model_dump() for p in active],
        },
    )

    for prop in active:
        if prop.verification.checks and (
            prop.verification.status in ("VERIFIED", "WARNING")
            or (
                prop.verification.status == "FAILED"
                and prop.verification.repair_attempts >= session.max_repair_retries
            )
        ):
            continue
        if prop.methodology_track == "lemma_dag" and session.lemma_graph is not None:
            dag_nodes = list(session.lemma_graph.nodes.values())
            unverified_ids = [
                n.lemma_id for n in dag_nodes if n.verification_status != "VERIFIED"
            ]
            if unverified_ids or not dag_nodes:
                has_failed = any(n.verification_status == "FAILED" for n in dag_nodes)
                has_unavail = any(n.verification_status == "UNAVAILABLE" for n in dag_nodes)
                prop.verification.status = (
                    "UNAVAILABLE" if (has_unavail and not has_failed) else "FAILED"
                )
                prop.verification.trust_level = "UNVERIFIED"
                if not prop.verification.stderr:
                    prop.verification.stderr = (
                        f"Incomplete lemma DAG: unverified lemmas ({', '.join(unverified_ids)})."
                    )
                nid = f"N-{prop.proposal_id}"
                if nid in session.mcts.nodes:
                    session.mcts.update_node_from_proposal(nid, prop, session._blackboard_dict())
                session._emit(
                    "verification_completed",
                    {"proposal_id": prop.proposal_id, "verification": prop.verification.model_dump()},
                )
                continue
        session._move_agent(
            prop.author_id,
            ZoneId.COMPUTE_LAB,
            f"Executing SymPy / Cadabra2 / Lean 4 checks for {prop.proposal_id}",
            f"Running multi-prover verification suite (SymPy, Cadabra2, Lean 4 / PhysLean) for {prop.proposal_id}.",
        )
        result = await session._run_verification(
            prop.verification.code,
            prop.verification.cadabra_code,
            prop.verification.lean4_code,
            None,
            prop.verification.repair_attempts,
            prop.verification.patched_by,
            proposal=prop,
        )
        prop.verification = session.apply_verification_strength(result, prop.core_ansatz_latex)
        await session._apply_constraint_spec_check(prop)
        nid = f"N-{prop.proposal_id}"
        if nid in session.mcts.nodes:
            session.mcts.update_node_from_proposal(nid, prop, session._blackboard_dict())
        session._emit(
            "verification_completed",
            {"proposal_id": prop.proposal_id, "verification": result.model_dump()},
        )
        if result.status == "UNAVAILABLE":
            session._emit(
                "verification_unavailable",
                {"proposal_id": prop.proposal_id, "reason": result.stderr},
            )
        await session._pause()

        # Inner Self-Repair Loop + PhD Scholar Rescue Hook (Emergence Fellow)
        if prop.verification.status == "FAILED":
            scholar_id = session.role_agent("repair_scholar")
            scholar_live = scholar_id is not None and session.llm.is_live_for_agent(scholar_id)
            author_live = session.llm.is_live_for_agent(prop.author_id)
            if scholar_live or author_live:
                for attempt in range(
                    prop.verification.repair_attempts + 1, session.max_repair_retries + 1
                ):
                    if prop.verification.status != "FAILED":
                        break
                    if (
                        scholar_id is not None
                        and scholar_live
                        and session.budget.can_spend(scholar_id, allow_reserve=False)
                    ):
                        repair_aid = scholar_id
                    elif author_live and session.budget.can_spend(prop.author_id, allow_reserve=False):
                        repair_aid = prop.author_id
                    else:
                        break

                    repair_agent = session.agents[repair_aid]
                    session._move_agent(
                        repair_aid,
                        ZoneId.COMPUTE_LAB,
                        f"Repairing {prop.proposal_id} (attempt {attempt}/{session.max_repair_retries})",
                        f"Diagnosing verification failure on {prop.proposal_id} (attempt {attempt}).",
                    )
                    compressed = json.dumps(session._blackboard_dict())
                    live_fallback = {
                        "explanation": f"Repair attempt {attempt} on {prop.proposal_id}",
                        "new_ansatz_latex": prop.core_ansatz_latex,
                        "patched_sympy_code": prop.verification.code or "assert False",
                        "patched_cadabra_code": prop.verification.cadabra_code,
                        "patched_lean4_code": prop.verification.lean4_code,
                    }
                    patch_call = await session.llm.call_agent_json_ex(
                        agent_id=repair_aid,
                        agent_Role_prompt=(
                            f"You are {repair_agent.profile.name}, {repair_agent.profile.role_title}. "
                            "Diagnose and repair broken symbolic/formal verification scripts."
                        ),
                        phase=session.phase.value,
                        generation=session.generation,
                        purpose=f"Inner Multi-Prover Self-Repair Patch on {prop.proposal_id} (Attempt {attempt})",
                        user_prompt=build_repair_patch_prompt(compressed, prop),
                        fallback_payload=live_fallback,
                        allow_reserve=False,
                        json_schema=session._plugin_json_schema("repair_patch", REPAIR_PATCH_JSON_SCHEMA),
                        schema_name="vpi_repair_patch",
                        block_fields=session._block_fields("repair", REPAIR_BLOCK_FIELDS),
                    )
                    if patch_call.fallback_reason is not None:
                        session._emit(
                            "repair_skipped",
                            {
                                "proposal_id": prop.proposal_id,
                                "scholar_name": repair_agent.profile.name,
                                "reason": patch_call.fallback_reason,
                                "attempt": attempt,
                            },
                        )
                        session._check_live_llm_breaker("Phase 2 repair")
                        await session._pause()
                        break

                    patch_data = coerce_payload(
                        patch_call.data,
                        RepairPatchPayload,
                        live_fallback,
                        context=f"repair:{prop.proposal_id}:attempt{attempt}",
                    )
                    prop.core_ansatz_latex = str(patch_data["new_ansatz_latex"])
                    session.evaluate_safety_gate(
                        "formalize_and_verify",
                        {
                            "generation": session.generation,
                            "proposal_id": prop.proposal_id,
                            "patch": dict(patch_data),
                        },
                    )
                    repaired = await session._run_verification(
                        str(patch_data["patched_sympy_code"]),
                        str(patch_data.get("patched_cadabra_code", prop.verification.cadabra_code)),
                        str(patch_data.get("patched_lean4_code", prop.verification.lean4_code)),
                        None,
                        prop.verification.repair_attempts + 1,
                        repair_agent.profile.name,
                        proposal=prop,
                    )
                    prop.verification = session.apply_verification_strength(repaired, prop.core_ansatz_latex)
                    await session._apply_constraint_spec_check(prop)
                    if nid in session.mcts.nodes:
                        session.mcts.update_node_from_proposal(nid, prop, session._blackboard_dict())
                    repair_agent.last_speech = (
                        f"Patch attempt {attempt} on {prop.proposal_id}: {patch_data['explanation']}"
                    )
                    session._emit(
                        "scholar_patch_applied",
                        {
                            "proposal": prop.model_dump(),
                            "scholar_name": repair_agent.profile.name,
                            "explanation": str(patch_data["explanation"]),
                            "attempt": attempt,
                        },
                    )
                    await session._pause()
                    if repaired.status == "VERIFIED":
                        break
            else:
                raw_tpl = tpl_by_id.get(prop.proposal_id, {})
                repair_patch = raw_tpl.get("repair_patch")
                if (
                    repair_patch
                    and scholar_id is not None
                    and session.budget.can_spend(scholar_id, allow_reserve=False)
                ):
                    scholar_profile = session.agents[scholar_id].profile
                    session._move_agent(
                        scholar_id,
                        ZoneId.COMPUTE_LAB,
                        f"Patching {prop.proposal_id} failure",
                        f"PhD Scholar rescue on {prop.proposal_id}: {repair_patch['explanation']}",
                    )
                    compressed = json.dumps(session._blackboard_dict())
                    patch_call = await session.llm.call_agent_json_ex(
                        agent_id=scholar_id,
                        agent_Role_prompt=(
                            f"You are {scholar_profile.name}, {scholar_profile.role_title}. "
                            "Repair broken derivations."
                        ),
                        phase=session.phase.value,
                        generation=session.generation,
                        purpose=f"Inner Multi-Prover Self-Repair Patch on {prop.proposal_id}",
                        user_prompt=(
                            f"Blackboard: {compressed}\n"
                            f"Failed code:\n{prop.verification.code}\nError:\n{result.stderr}\n"
                            "Return JSON: {explanation, new_ansatz_latex, patched_sympy_code}\n"
                            f"{NO_FORMAT_INSTRUCTION}"
                        ),
                        fallback_payload=repair_patch,
                        allow_reserve=False,
                        block_fields=session._block_fields("repair", REPAIR_BLOCK_FIELDS),
                    )
                    if patch_call.fallback_reason is not None:
                        session._emit(
                            "repair_skipped",
                            {
                                "proposal_id": prop.proposal_id,
                                "scholar_name": scholar_profile.name,
                                "reason": patch_call.fallback_reason,
                            },
                        )
                        await session._pause()
                        continue
                    patch_data = patch_call.data
                    prop.core_ansatz_latex = str(
                        patch_data.get("new_ansatz_latex", repair_patch["new_ansatz_latex"])
                    )
                    patched_code = str(
                        patch_data.get("patched_sympy_code", repair_patch["patched_sympy_code"])
                    )
                    patched_cdb = str(
                        patch_data.get(
                            "patched_cadabra_code",
                            repair_patch.get("patched_cadabra_code", prop.verification.cadabra_code),
                        )
                    )
                    patched_lean = str(
                        patch_data.get(
                            "patched_lean4_code",
                            repair_patch.get("patched_lean4_code", prop.verification.lean4_code),
                        )
                    )
                    repaired = await session._run_verification(
                        patched_code,
                        patched_cdb,
                        patched_lean,
                        None,
                        result.repair_attempts + 1,
                        scholar_profile.name,
                        proposal=prop,
                    )
                    prop.verification = session.apply_verification_strength(repaired, prop.core_ansatz_latex)
                    await session._apply_constraint_spec_check(prop)
                    if nid in session.mcts.nodes:
                        session.mcts.update_node_from_proposal(nid, prop, session._blackboard_dict())
                    session._emit(
                        "scholar_patch_applied",
                        {
                            "proposal": prop.model_dump(),
                            "scholar_name": scholar_profile.name,
                            "explanation": str(
                                patch_data.get("explanation", repair_patch["explanation"])
                            ),
                        },
                    )
                    await session._pause()

    audit_referee_id = session.role_agent("referee")
    if audit_referee_id is not None and session.budget.can_spend(
        audit_referee_id, allow_reserve=False
    ):
        audit_referee = session.agents[audit_referee_id]
        session._move_agent(
            audit_referee_id,
            ZoneId.COMPUTE_LAB,
            "Auditing multi-prover verification logs",
            "Inspecting SymPy, Cadabra2, and Lean 4 outputs for dimensional slips and broken symmetries.",
        )
        audit_digest = [
            {
                "proposal_id": p.proposal_id,
                "title": p.title[:120],
                "core_ansatz_latex": p.core_ansatz_latex[:400],
                "steps": [
                    {
                        "step": s.step_number,
                        "statement": s.statement[:180],
                        "latex": s.latex[:240],
                    }
                    for s in p.steps[:10]
                ],
                "sympy_code": p.verification.code[:1600],
                "stdout": p.verification.stdout[:800],
                "status": p.verification.status,
                "trust_level": p.verification.trust_level,
                "verification_warnings": list(p.verification.verification_warnings),
                "repair_attempts": p.verification.repair_attempts,
                "checks": [
                    {
                        "prover": c.prover,
                        "status": c.status,
                        "output": (c.stderr or c.stdout)[:240],
                    }
                    for c in p.verification.checks
                ],
            }
            for p in active
        ]
        default_flags = [
            f"{p.proposal_id} failed multi-prover verification: {(p.verification.stderr or 'unknown error')[:160]}"
            for p in active
            if p.verification.status == "FAILED"
        ]
        default_summary = (
            f"Audited {len(active)} proposals: "
            f"{sum(1 for p in active if p.verification.status == 'VERIFIED')} verified, "
            f"{sum(1 for p in active if p.verification.status == 'UNAVAILABLE')} unavailable, "
            f"{len(default_flags)} failed."
        )
        audit_fallback: dict[str, Any] = {
            "fatal_flags": default_flags,
            "summary": default_summary,
            "suspicious_proposal_ids": [],
        }
        fmt_lit = getattr(session.plugin, "format_literature_grounding", None)
        lit_block = (
            fmt_lit(session.paper_extractions, session.problem)
            if callable(fmt_lit)
            else ""
        )
        audit_referee_live = session.llm.is_live_for_agent(audit_referee_id)
        audit_call = await session.llm.call_agent_json_ex(
            agent_id=audit_referee_id,
            agent_Role_prompt=(
                f"You are {audit_referee.profile.name}, {audit_referee.profile.role_title}."
            ),
            phase=session.phase.value,
            generation=session.generation,
            purpose="Compute Lab Verification Audit",
            user_prompt=build_phase2_audit_prompt(
                audit_digest,
                literature_grounding=lit_block,
            ),
            fallback_payload=audit_fallback,
            allow_reserve=False,
            json_schema=PHASE2_AUDIT_JSON_SCHEMA,
            schema_name="vpi_phase2_audit",
        )
        if audit_referee_live and audit_call.fallback_reason is not None:
            audit_referee.status_text = f"Audit failed ({audit_call.fallback_reason})"
            session._check_live_llm_breaker("Phase 2 audit")
        else:
            audit_data = audit_call.data
            audit = coerce_payload(
                audit_data,
                AuditPayload,
                audit_fallback,
                context="phase2:referee_audit",
            )
            active_by_id = {p.proposal_id: p for p in active}
            adversarial_outcomes: list[dict[str, str]] = []

            # Execute independent adversarial SymPy checks authored by the Referee.
            for spec in coerce_adversarial_checks(audit_data.get("adversarial_checks")):
                target_pid = spec["target_proposal_id"]
                target_prop = active_by_id.get(target_pid)
                if target_prop is None or target_prop.verification.status not in ("VERIFIED", "WARNING"):
                    continue

                adv_artifact = await session._run_verification(
                    spec["sympy_code"],
                    "",
                    "",
                    None,
                    0,
                    audit_referee.profile.name,
                )
                adv_check = ProverCheckResult(
                    prover="sympy",
                    engine_used="referee-adversarial-sympy",
                    code=spec["sympy_code"],
                    status=adv_artifact.status,
                    stdout=adv_artifact.stdout,
                    stderr=adv_artifact.stderr,
                    duration_ms=adv_artifact.duration_ms,
                )

                if adv_artifact.status == "VERIFIED":
                    target_prop.verification.adversarial_check = adv_check
                    if (
                        target_prop.verification.status == "VERIFIED"
                        and target_prop.verification.trust_level != "SPEC_VERIFIED"
                    ):
                        target_prop.verification.trust_level = "ADVERSARIALLY_VERIFIED"
                    outcome = "CORROBORATED"
                elif (
                    adv_artifact.status == "FAILED"
                    and "AssertionError" in adv_artifact.stderr
                    and "AST Sandbox Rejection" not in adv_artifact.stderr
                ):
                    target_prop.verification.adversarial_check = adv_check
                    target_prop.verification.status = "FAILED"
                    target_prop.verification.trust_level = "UNVERIFIED"
                    falsif_note = (
                        f"[REFEREE ADVERSARIAL FALSIFICATION] {spec['rationale'] or 'Independent check failed'}: "
                        f"{adv_artifact.stderr[:240]}"
                    )
                    target_prop.verification.stderr = (
                        f"{target_prop.verification.stderr}\n{falsif_note}".strip()
                        if target_prop.verification.stderr
                        else falsif_note
                    )
                    if falsif_note not in session.audit_flags:
                        session.audit_flags.append(falsif_note)
                    outcome = "FALSIFIED"
                else:
                    adv_check.status = (
                        "UNAVAILABLE" if adv_artifact.status == "UNAVAILABLE" else "WARNING"
                    )
                    target_prop.verification.adversarial_check = adv_check
                    outcome = "SCRIPT_ERROR"

                nid = f"N-{target_prop.proposal_id}"
                if nid in session.mcts.nodes:
                    session.mcts.update_node_from_proposal(nid, target_prop, session._blackboard_dict())
                adversarial_outcomes.append(
                    {
                        "proposal_id": target_pid,
                        "outcome": outcome,
                        "status": target_prop.verification.status,
                        "trust_level": target_prop.verification.trust_level,
                    }
                )
                session._emit(
                    "adversarial_verification_completed",
                    {
                        "proposal_id": target_pid,
                        "referee_name": audit_referee.profile.name,
                        "rationale": spec["rationale"],
                        "outcome": outcome,
                        "proposal_status": target_prop.verification.status,
                        "trust_level": target_prop.verification.trust_level,
                        "adversarial_check": adv_check.model_dump(),
                    },
                )

            # Mechanically downgrade VERIFIED proposals flagged as weak/uncoupled by the Referee.
            suspicious_ids: list[str] = []
            for raw_pid in audit.get("suspicious_proposal_ids", []):
                pid = str(raw_pid).strip()
                target_prop = active_by_id.get(pid)
                if (
                    target_prop is not None
                    and target_prop.verification.status == "VERIFIED"
                    and target_prop.verification.trust_level
                    not in ("ADVERSARIALLY_VERIFIED", "SPEC_VERIFIED")
                ):
                    target_prop.verification.status = "WARNING"
                    target_prop.verification.trust_level = "SELF_VERIFIED_WEAK"
                    warn_msg = "Flagged by Adversarial Referee as weak or uncoupled self-verification."
                    if warn_msg not in target_prop.verification.verification_warnings:
                        target_prop.verification.verification_warnings.append(warn_msg)
                    flag_msg = f"{pid} downgraded to WARNING by Adversarial Referee ({warn_msg})"
                    if flag_msg not in session.audit_flags:
                        session.audit_flags.append(flag_msg)
                    nid = f"N-{target_prop.proposal_id}"
                    if nid in session.mcts.nodes:
                        session.mcts.update_node_from_proposal(
                            nid, target_prop, session._blackboard_dict()
                        )
                    suspicious_ids.append(pid)

            # Record explicit per-proposal Referee script-relevance assessments.
            script_assessments = coerce_script_assessments(audit_data.get("script_assessments"))
            for assess in script_assessments:
                target_prop = active_by_id.get(assess["target_proposal_id"])
                if target_prop is None:
                    continue
                target_prop.verification.script_tests_claim = assess["tests_claim"]
                target_prop.verification.script_relevance_rationale = assess["rationale"]
                if not assess["tests_claim"] and target_prop.verification.trust_level != "SPEC_VERIFIED":
                    if target_prop.verification.trust_level != "UNVERIFIED":
                        target_prop.verification.trust_level = "SELF_VERIFIED_WEAK"
                    rel_warn = (
                        f"Referee judged script does not test core claim"
                        f"{': ' + assess['rationale'] if assess['rationale'] else '.'}"
                    )
                    if rel_warn not in target_prop.verification.verification_warnings:
                        target_prop.verification.verification_warnings.append(rel_warn)
                    rel_flag = f"{assess['target_proposal_id']}: {rel_warn}"
                    if rel_flag not in session.audit_flags:
                        session.audit_flags.append(rel_flag)
                    nid = f"N-{target_prop.proposal_id}"
                    if nid in session.mcts.nodes:
                        session.mcts.update_node_from_proposal(
                            nid, target_prop, session._blackboard_dict()
                        )

            for flag in audit["fatal_flags"]:
                cleaned_flag = str(flag).strip()
                if cleaned_flag and cleaned_flag not in session.audit_flags:
                    session.audit_flags.append(cleaned_flag)
            audit_referee.last_speech = str(audit["summary"])
            session._emit(
                "verification_audited",
                {
                    "generation": session.generation,
                    "fatal_flags": list(audit["fatal_flags"]),
                    "suspicious_proposal_ids": suspicious_ids,
                    "script_assessments": script_assessments,
                    "adversarial_outcomes": adversarial_outcomes,
                    "summary": str(audit["summary"]),
                },
            )

    # Optional WS-3 Cross-Method Triangulation across surviving VERIFIED proposals
    run_tri_fn = getattr(session.plugin, "run_triangulation_async", None)
    if session.enable_triangulation and callable(run_tri_fn):
        expected_syms = (
            list(session.constraint_spec.expected_symbols)
            if session.constraint_spec is not None
            else None
        )
        sym_assumptions = (
            dict(session.constraint_spec.symbol_assumptions)
            if session.constraint_spec is not None
            else None
        )
        tri_summary = await run_tri_fn(
            active,
            expected_symbols=expected_syms,
            symbol_assumptions=sym_assumptions,
            timeout_seconds=session.verification_timeout_seconds,
        )
        session.triangulation_summary = tri_summary
        active_lookup = {p.proposal_id: p for p in active}
        for pid in tri_summary.triangulated_proposal_ids:
            tri_prop = active_lookup.get(pid)
            if (
                tri_prop is not None
                and tri_prop.verification.status == "VERIFIED"
                and tri_prop.verification.trust_level not in ("SPEC_VERIFIED", "SELF_VERIFIED_WEAK")
                and tri_prop.verification.script_tests_claim is not False
            ):
                tri_prop.verification.trust_level = "TRIANGULATED_VERIFIED"
                nid = f"N-{tri_prop.proposal_id}"
                if nid in session.mcts.nodes:
                    session.mcts.update_node_from_proposal(
                        nid, tri_prop, session._blackboard_dict()
                    )

        for idx, pair in enumerate(tri_summary.discrepancy_pairs, start=1):
            err_str = (
                f" (max_rel_error={pair.max_rel_error:.4g})"
                if pair.max_rel_error is not None
                else ""
            )
            obj_text = (
                f"Cross-method triangulation discrepancy between {pair.proposal_a_id} "
                f"({pair.track_a or 'track A'}) and {pair.proposal_b_id} "
                f"({pair.track_b or 'track B'}){err_str}: {pair.detail}"
            )
            critique = StepCritique(
                critique_id=f"C-TRI-G{session.generation}-{idx}",
                generation=session.generation,
                round_number=0,
                reviewer_id="triangulation",
                reviewer_name="Cross-Method Triangulation Gate",
                is_scholar_interjection=False,
                target_proposal_id=pair.proposal_a_id,
                target_step_number=1,
                severity="FATAL",
                objection=obj_text,
                suggested_fix_latex="",
                rebuttal="",
                resolved=False,
            )
            session.critiques.append(critique)
            session._emit("critique_posted", {"critique": critique.model_dump()})
            flag_text = f"[TRIANGULATION DISCREPANCY] {obj_text[:220]}"
            if flag_text not in session.audit_flags:
                session.audit_flags.append(flag_text)

        session._emit(
            "triangulation_completed",
            {"triangulation": tri_summary.model_dump()},
        )

    session.evaluate_safety_gate(
        "formalize_and_verify",
        {
            "generation": session.generation,
            "proposals": [p.model_dump() for p in active],
        },
    )
    session._emit("mcts_tree_updated", {"tree": session.mcts.summary_dict()})


def plan_debate_pairs(
    session: DeliberationSession,
    round_number: int,
) -> list[tuple[str, Proposal, dict[str, Any]]]:
    """Select (reviewer_id, target_proposal, fallback_template) pairs for a debate round."""
    active = [p for p in session.proposals if not p.pruned]
    if not active:
        return []

    if round_number == 1 and not session.llm.is_live_provider and session.is_preset_scenario:
        planned: list[tuple[str, Proposal, dict[str, Any]]] = []
        for ct in session._blueprint["critiques"]:
            rev_id = ct["reviewer_id"]
            if rev_id not in session.agents or not session.budget.can_spend(
                rev_id, allow_reserve=False
            ):
                continue
            target_prop = next(
                (p for p in active if p.proposal_id == ct["target_proposal_id"]),
                None,
            )
            if target_prop is not None:
                planned.append((rev_id, target_prop, ct))
        return planned

    status_rank = {"VERIFIED": 3, "WARNING": 2, "PENDING": 1, "UNAVAILABLE": 1, "FAILED": 0}
    critique_counts: dict[str, int] = {
        p.proposal_id: sum(
            1
            for c in session.critiques
            if c.generation == session.generation and c.target_proposal_id == p.proposal_id
        )
        for p in active
    }
    unresolved_counts: dict[str, int] = {
        p.proposal_id: sum(
            1
            for c in session.critiques
            if c.generation == session.generation
            and c.target_proposal_id == p.proposal_id
            and not c.resolved
        )
        for p in active
    }
    ranked_targets = sorted(
        active,
        key=lambda p: (
            status_rank.get(p.verification.status, 0),
            p.generation,
            -critique_counts[p.proposal_id],
        ),
        reverse=True,
    )
    prior_pairs = {
        (c.reviewer_id, c.target_proposal_id)
        for c in session.critiques
        if c.generation == session.generation
    }

    reviewer_order = sorted(
        session.agents.keys(),
        key=lambda aid: (
            0 if session.agents[aid].profile.role == "referee"
            or session.agents[aid].profile.home_zone == ZoneId.PODIUM
            else 1 if session.agents[aid].profile.is_scholar
            else 2
        ),
    )
    planned_dynamic: list[tuple[str, Proposal, dict[str, Any]]] = []
    selected_pairs: set[tuple[str, str]] = set()
    max_pairs = 3

    for rev_id in reviewer_order:
        if len(planned_dynamic) >= max_pairs:
            break
        if not session.budget.can_spend(rev_id, allow_reserve=False):
            continue
        eligible = [p for p in ranked_targets if p.author_id != rev_id]
        if not eligible:
            continue

        fresh = [
            p
            for p in eligible
            if (rev_id, p.proposal_id) not in prior_pairs
            and (rev_id, p.proposal_id) not in selected_pairs
        ]
        if fresh:
            target = fresh[0]
        else:
            remaining = [p for p in eligible if (rev_id, p.proposal_id) not in selected_pairs]
            pool = remaining or eligible
            target = max(pool, key=lambda p: unresolved_counts[p.proposal_id])

        selected_pairs.add((rev_id, target.proposal_id))
        default_sev = "SYNTHESIS_IDEA" if session.agents[rev_id].profile.is_scholar else "MAJOR"
        ct_fallback: dict[str, Any] = {
            "reviewer_id": rev_id,
            "target_proposal_id": target.proposal_id,
            "target_step_number": target.steps[0].step_number if target.steps else 1,
            "severity": default_sev,
            "objection": (
                f"Round {round_number} review of {target.proposal_id} "
                f"({target.title[:80]}): audit limiting regimes and assumptions."
            ),
            "suggested_fix_latex": target.core_ansatz_latex,
            "rebuttal": (
                f"Acknowledged Round {round_number} review on {target.proposal_id}; "
                "refining derivation."
            ),
            "resolved": False,
        }
        planned_dynamic.append((rev_id, target, ct_fallback))

    return planned_dynamic


async def run_phase3_adversarial_debate(session: DeliberationSession) -> None:
    """Phase 3: Multi-round adversarial critiques and author rebuttals."""
    session._set_phase(PhaseId.ADVERSARIAL_DEBATE)

    b_max = session.budget.max_calls_per_agent
    rounds = 1 if b_max < 12 else (2 if b_max < 60 else 3)

    # Idempotent retry: track critiques already posted per (reviewer, target, round) and per (reviewer, round) count.
    existing_pair_rounds: dict[tuple[str, str], set[int]] = {}
    existing_reviewer_round_counts: dict[tuple[str, int], int] = {}
    for c in session.critiques:
        if c.generation == session.generation:
            existing_pair_rounds.setdefault((c.reviewer_id, c.target_proposal_id), set()).add(
                c.round_number
            )
            if c.round_number > 0:
                key = (c.reviewer_id, c.round_number)
                existing_reviewer_round_counts[key] = existing_reviewer_round_counts.get(key, 0) + 1

    for r in range(1, rounds + 1):
        planned = plan_debate_pairs(session, r)
        planned_counts: dict[str, int] = {}
        for rev_id, _target_prop, _ct in planned:
            planned_counts[rev_id] = planned_counts.get(rev_id, 0) + 1
        for _idx, (rev_id, target_prop, ct) in enumerate(planned):
            if r in existing_pair_rounds.get((rev_id, target_prop.proposal_id), set()):
                continue
            if existing_reviewer_round_counts.get((rev_id, r), 0) >= planned_counts[rev_id]:
                continue
            if not session.budget.can_spend(rev_id, allow_reserve=False):
                continue

            reviewer = session.agents[rev_id]
            rev_live = session.llm.is_live_for_agent(rev_id)
            pre_rev_speech = "Auditing target proposal steps..." if rev_live else ct["objection"]
            session._move_agent(
                rev_id,
                ZoneId.PODIUM,
                f"Round {r} critique on {target_prop.proposal_id}",
                pre_rev_speech,
            )

            compressed = json.dumps(session._blackboard_dict())
            prior_for_target = [
                {
                    "round": c.round_number,
                    "reviewer": c.reviewer_name,
                    "step": c.target_step_number,
                    "severity": c.severity,
                    "objection": c.objection[:180],
                    "resolved": c.resolved,
                }
                for c in session.critiques
                if c.target_proposal_id == target_prop.proposal_id
            ][-4:]
            critique_prompt = build_critique_prompt(
                compressed, target_prop, r, prior_for_target
            )

            if rev_live:
                call_res = await session.llm.call_agent_json_ex(
                    agent_id=rev_id,
                    agent_Role_prompt=f"You are {reviewer.profile.name}, {reviewer.profile.role_title}.",
                    phase=session.phase.value,
                    generation=session.generation,
                    purpose=f"Gen-{session.generation} Round-{r} Critique on {target_prop.proposal_id}",
                    user_prompt=critique_prompt,
                    fallback_payload=ct,
                    allow_reserve=False,
                    json_schema=CRITIQUE_JSON_SCHEMA,
                    schema_name="vpi_critique",
                    block_fields=session._block_fields("critique", CRITIQUE_BLOCK_FIELDS),
                )
                if call_res.fallback_reason is not None:
                    reviewer.status_text = f"Critique failed ({call_res.fallback_reason})"
                    session._check_live_llm_breaker("Phase 3 critique")
                    continue
                raw_cdata = call_res.data
            else:
                raw_cdata, _ = await session.llm.call_agent_json(
                    agent_id=rev_id,
                    agent_Role_prompt=f"You are {reviewer.profile.name}, {reviewer.profile.role_title}.",
                    phase=session.phase.value,
                    generation=session.generation,
                    purpose=f"Gen-{session.generation} Round-{r} Critique on {target_prop.proposal_id}",
                    user_prompt=critique_prompt,
                    fallback_payload=ct,
                    allow_reserve=False,
                )

            cdata = coerce_payload(
                raw_cdata, CritiquePayload, ct, context=f"critique:{target_prop.proposal_id}"
            )
            objection_text = str(cdata.get("objection", ct["objection"]))
            severity_val = cdata.get("severity", ct["severity"])
            resolved_flag = bool(cdata.get("resolved", ct["resolved"]))
            if rev_live:
                session._move_agent(
                    rev_id,
                    ZoneId.PODIUM,
                    f"Posted Round {r} critique on {target_prop.proposal_id}",
                    objection_text,
                )

            rebuttal_text = str(cdata.get("rebuttal", "" if rev_live else ct["rebuttal"]))
            if (
                target_prop.author_id != rev_id
                and session.budget.can_spend(target_prop.author_id, allow_reserve=False)
            ):
                author = session.agents[target_prop.author_id]
                author_live = session.llm.is_live_for_agent(target_prop.author_id)
                pre_author_speech = (
                    "Drafting technical rebuttal..." if author_live else rebuttal_text
                )
                session._move_agent(
                    target_prop.author_id,
                    ZoneId.PODIUM,
                    f"Rebutting {reviewer.profile.name}",
                    pre_author_speech,
                )
                if author_live:
                    reb_call = await session.llm.call_agent_json_ex(
                        agent_id=target_prop.author_id,
                        agent_Role_prompt=f"You are {author.profile.name}, {author.profile.role_title}.",
                        phase=session.phase.value,
                        generation=session.generation,
                        purpose=f"Gen-{session.generation} Round-{r} Author Rebuttal for {target_prop.proposal_id}",
                        user_prompt=build_rebuttal_prompt(target_prop, severity_val, objection_text),
                        fallback_payload={},
                        allow_reserve=False,
                        json_schema=REBUTTAL_JSON_SCHEMA,
                        schema_name="vpi_rebuttal",
                    )
                    if reb_call.fallback_reason is not None:
                        author.status_text = f"Rebuttal failed ({reb_call.fallback_reason})"
                        rebuttal_text = ""
                        resolved_flag = False
                        session._check_live_llm_breaker("Phase 3 rebuttal")
                    else:
                        reb_data = coerce_payload(
                            reb_call.data,
                            RebuttalPayload,
                            {"rebuttal": "", "resolved": False},
                            context=f"rebuttal:{target_prop.proposal_id}",
                        )
                        rebuttal_text = str(reb_data.get("rebuttal", ""))
                        resolved_flag = bool(reb_data.get("resolved", False))
                        session._move_agent(
                            target_prop.author_id,
                            ZoneId.PODIUM,
                            f"Rebutted {reviewer.profile.name}",
                            rebuttal_text,
                        )
                else:
                    reb_data, _ = await session.llm.call_agent_json(
                        agent_id=target_prop.author_id,
                        agent_Role_prompt=f"You are {author.profile.name}, {author.profile.role_title}.",
                        phase=session.phase.value,
                        generation=session.generation,
                        purpose=f"Gen-{session.generation} Round-{r} Author Rebuttal for {target_prop.proposal_id}",
                        user_prompt=build_rebuttal_prompt(target_prop, severity_val, objection_text),
                        fallback_payload={"rebuttal": rebuttal_text, "resolved": resolved_flag},
                        allow_reserve=False,
                    )
                    reb_data = coerce_payload(
                        reb_data,
                        RebuttalPayload,
                        {"rebuttal": rebuttal_text, "resolved": resolved_flag},
                        context=f"rebuttal:{target_prop.proposal_id}",
                    )
                    rebuttal_text = str(reb_data.get("rebuttal", rebuttal_text))
                    resolved_flag = bool(reb_data.get("resolved", resolved_flag))

            existing_ids = {c.critique_id for c in session.critiques}
            next_num = (
                sum(
                    1
                    for c in session.critiques
                    if c.generation == session.generation and c.round_number == r
                )
                + 1
            )
            while f"C-G{session.generation}-R{r}-{next_num}" in existing_ids:
                next_num += 1
            critique = StepCritique(
                critique_id=f"C-G{session.generation}-R{r}-{next_num}",
                generation=session.generation,
                round_number=r,
                reviewer_id=rev_id,
                reviewer_name=reviewer.profile.name,
                is_scholar_interjection=reviewer.profile.is_scholar,
                target_proposal_id=target_prop.proposal_id,
                target_step_number=int(cdata.get("target_step_number", ct["target_step_number"])),
                severity=severity_val,
                objection=objection_text,
                suggested_fix_latex=str(
                    cdata.get("suggested_fix_latex", ct["suggested_fix_latex"])
                ),
                rebuttal=rebuttal_text,
                resolved=resolved_flag,
            )
            session.critiques.append(critique)
            existing_pair_rounds.setdefault((rev_id, target_prop.proposal_id), set()).add(r)
            session._emit("critique_posted", {"critique": critique.model_dump()})
            await session._pause()


def has_eligible_phase4_voters(session: DeliberationSession) -> bool:
    """Return True iff at least one agent has non-reserve budget and an unvoted non-self target."""
    active = [p for p in session.proposals if not p.pruned]
    if not active:
        return False
    already_voted_pairs = {
        (v.voter_id, v.target_proposal_id)
        for v in session.votes
        if v.generation == session.generation
    }
    for voter_id in session.agents:
        if not session.budget.can_spend(voter_id, allow_reserve=False):
            continue
        if any(
            p.author_id != voter_id and (voter_id, p.proposal_id) not in already_voted_pairs
            for p in active
        ):
            return True
    return False


async def run_phase4_referee_gate_and_vote(session: DeliberationSession) -> None:
    """Phase 4: Apply verification penalties, tally non-self rubric ballots, and update MCTS."""
    session._set_phase(PhaseId.REFEREE_GATE_VOTE)

    active = [p for p in session.proposals if not p.pruned]

    for prop in active:
        v = prop.verification
        if v.status == "FAILED":
            prop.referee_gate_penalty = 3.5
        elif v.script_tests_claim is False and v.trust_level != "SPEC_VERIFIED":
            prop.referee_gate_penalty = 3.0
        elif v.status == "WARNING":
            prop.referee_gate_penalty = 1.0
        elif v.status == "VERIFIED" and v.trust_level == "SELF_VERIFIED_WEAK":
            prop.referee_gate_penalty = 1.5
        elif v.status == "VERIFIED" and v.trust_level == "SELF_VERIFIED":
            prop.referee_gate_penalty = 0.5
        else:
            prop.referee_gate_penalty = 0.0

    compressed = json.dumps(session._blackboard_dict())

    # Idempotent retry: preserve ballots already cast in this generation and skip only
    # already-scored (voter, target) pairs so newly spawned Gen-1 search children are still voted on.
    gen_votes: list[RubricVote] = [
        v for v in session.votes if v.generation == session.generation
    ]
    already_voted_pairs = {(v.voter_id, v.target_proposal_id) for v in gen_votes}
    live_vote_failures = 0
    live_voters_attempted = 0
    manifest_axes = session.plugin.manifest.rubric_axes
    default_physics_axis_ids = {
        "mathematical_consistency",
        "limiting_case_recovery",
        "empirical_compatibility",
        "falsifiability",
    }
    custom_axes_enabled = bool(manifest_axes) and (
        {ax.axis_id for ax in manifest_axes} != default_physics_axis_ids
    )
    custom_axis_ids = [ax.axis_id for ax in manifest_axes] if custom_axes_enabled else []
    ballots_schema = (
        build_ballots_json_schema(custom_axis_ids) if custom_axes_enabled else BALLOTS_JSON_SCHEMA
    )
    prompt_axes = list(manifest_axes) if custom_axes_enabled else None

    for voter_id, voter in session.agents.items():
        eligible_targets = [
            p
            for p in active
            if p.author_id != voter_id and (voter_id, p.proposal_id) not in already_voted_pairs
        ]
        if not eligible_targets:
            continue
        if not session.budget.can_spend(voter_id, allow_reserve=False):
            continue

        session._move_agent(
            voter_id,
            ZoneId.PODIUM,
            "Scoring proposals on 4-axis rubric",
            f"Submitting formal rubric evaluation for Generation {session.generation}.",
        )

        voter_live = session.llm.is_live_for_agent(voter_id)
        default_ballot = {"ballots": [session._default_rubric_scores(p) for p in eligible_targets]}
        default_by_target = {b["target_proposal_id"]: b for b in default_ballot["ballots"]}
        if voter_live:
            live_voters_attempted += 1
            vote_call = await session.llm.call_agent_json_ex(
                agent_id=voter_id,
                agent_Role_prompt=f"You are {voter.profile.name}, {voter.profile.role_title}.",
                phase=session.phase.value,
                generation=session.generation,
                purpose=f"Gen-{session.generation} 4-Axis Rubric Ballot",
                user_prompt=build_rubric_ballot_prompt(
                    compressed, eligible_targets, rubric_axes=prompt_axes
                ),
                fallback_payload={},
                allow_reserve=False,
                json_schema=ballots_schema,
                schema_name="vpi_rubric_ballots",
            )
            if vote_call.fallback_reason is not None:
                live_vote_failures += 1
                voter.status_text = f"Ballot failed ({vote_call.fallback_reason})"
                session._check_live_llm_breaker("Phase 4 vote")
                await session._pause()
                continue
            vdata = vote_call.data
        else:
            vdata, _ = await session.llm.call_agent_json(
                agent_id=voter_id,
                agent_Role_prompt=f"You are {voter.profile.name}, {voter.profile.role_title}.",
                phase=session.phase.value,
                generation=session.generation,
                purpose=f"Gen-{session.generation} 4-Axis Rubric Ballot",
                user_prompt=build_rubric_ballot_prompt(
                    compressed, eligible_targets, rubric_axes=prompt_axes
                ),
                fallback_payload=default_ballot,
                allow_reserve=False,
            )

        by_target = coerce_ballots(
            vdata.get("ballots"),
            default_by_target,
            axis_ids=custom_axis_ids if custom_axes_enabled else None,
        )
        for target in eligible_targets:
            if target.author_id == voter_id:
                continue
            if voter_live and target.proposal_id not in by_target:
                continue
            default_for_target = default_by_target[target.proposal_id]
            b = by_target.get(target.proposal_id, default_for_target)
            custom_axes = (
                {
                    ax.axis_id: session._clamp_score(
                        b.get(ax.axis_id, default_for_target.get(ax.axis_id, 5.0))
                    )
                    for ax in manifest_axes
                }
                if custom_axes_enabled
                else {}
            )
            custom_weights = (
                {ax.axis_id: ax.weight for ax in manifest_axes}
                if custom_axes_enabled
                else {}
            )
            if custom_axes_enabled:
                vote = RubricVote(
                    voter_id=voter_id,
                    voter_name=voter.profile.name,
                    target_proposal_id=target.proposal_id,
                    generation=session.generation,
                    axes=custom_axes,
                    axis_weights=custom_weights,
                    rationale=str(b.get("rationale", "Evaluated against domain rubric axes.")),
                )
            else:
                vote = RubricVote(
                    voter_id=voter_id,
                    voter_name=voter.profile.name,
                    target_proposal_id=target.proposal_id,
                    generation=session.generation,
                    mathematical_consistency=session._clamp_score(b.get("mathematical_consistency", 8.0)),
                    limiting_case_recovery=session._clamp_score(b.get("limiting_case_recovery", 8.0)),
                    empirical_compatibility=session._clamp_score(b.get("empirical_compatibility", 8.0)),
                    falsifiability=session._clamp_score(b.get("falsifiability", 8.0)),
                    rationale=str(b.get("rationale", "Evaluated on symbolic proof and limiting regimes.")),
                )
            session.votes.append(vote)
            gen_votes.append(vote)
        await session._pause()

    if (
        session.llm.is_live_provider
        and active
        and not gen_votes
        and (
            live_vote_failures > 0
            or (live_voters_attempted > 0 and any(p.verification.status != "FAILED" for p in active))
        )
    ):
        from .session import PhaseExecutionError

        last_reason = (
            session.live_llm_failures[-1].get("reason", "provider error")
            if session.live_llm_failures
            else "no live ballots submitted"
        )
        raise PhaseExecutionError(
            f"Phase 4 failed: no live agent submitted a valid rubric ballot ({last_reason})."
        )

    leaderboard: list[dict[str, Any]] = []
    bb_now = session._blackboard_dict()
    for prop in active:
        p_votes = [v for v in gen_votes if v.target_proposal_id == prop.proposal_id]
        if p_votes:
            raw_avg = sum(v.raw_total for v in p_votes) / len(p_votes)
        elif prop.verification.status == "VERIFIED" and prop.verification.trust_level == "SPEC_VERIFIED":
            raw_avg = 8.5
        elif prop.verification.status == "VERIFIED":
            raw_avg = 7.0
        elif prop.verification.status == "UNAVAILABLE":
            raw_avg = 6.0
        else:
            raw_avg = 3.5
        net_score = round(max(0.0, raw_avg - prop.referee_gate_penalty), 2)
        prop.average_score = net_score
        if prop.verification.status == "FAILED":
            prop.pruned = True

        nid = f"N-{prop.proposal_id}"
        if nid in session.mcts.nodes:
            session.mcts.update_node_from_proposal(nid, prop, bb_now)
            if prop.proposal_id not in session._backpropagated_proposals:
                session.mcts.backpropagate(nid, session.mcts.score_proposal(prop))
                session._backpropagated_proposals.add(prop.proposal_id)

        leaderboard.append(
            {
                "proposal_id": prop.proposal_id,
                "title": prop.title,
                "author_name": prop.author_name,
                "sympy_status": prop.verification.status,
                "raw_average": round(raw_avg, 2),
                "referee_penalty": prop.referee_gate_penalty,
                "final_score": net_score,
                "pruned": prop.pruned,
            }
        )

    leaderboard.sort(key=lambda item: item["final_score"], reverse=True)
    # A pruned or FAILED proposal can never win, even if it tops the (penalised) score table.
    contenders = [
        row for row in leaderboard if not row["pruned"] and row["sympy_status"] != "FAILED"
    ]
    if contenders:
        session.winning_proposal_id = contenders[0]["proposal_id"]
        top_prop = next(p for p in session.proposals if p.proposal_id == session.winning_proposal_id)
        session.converged, session.convergence_status = session.evaluate_convergence(
            top_prop, allow_converge=session.generation >= 2
        )
    else:
        session.winning_proposal_id = None
        session.converged = False
        session.convergence_status = "NOT_CONVERGED"

    session._emit(
        "vote_tallied",
        {
            "generation": session.generation,
            "winning_proposal_id": session.winning_proposal_id,
            "converged": session.converged,
            "convergence_status": session.convergence_status,
            "leaderboard": leaderboard,
        },
    )
    session._emit("mcts_tree_updated", {"tree": session.mcts.summary_dict()})


async def run_next_generation_evolution(session: DeliberationSession) -> None:
    """Standard linear Gen g+1 mutation (used when search_mode == 'standard')."""
    theorist_id = session.role_agent("formal_theorist")
    if theorist_id is None:
        return
    theorist = session.agents[theorist_id]
    session._set_phase(PhaseId.GROUNDING_BRAINSTORM)

    pid = f"P1-G{session.generation}"
    parent_nid = (
        f"N-{session.winning_proposal_id}"
        if f"N-{session.winning_proposal_id}" in session.mcts.nodes
        else "root"
    )
    parent_node = session.mcts.nodes.get(parent_nid)
    synth_tpl = checkpoint_fallback_template(
        session, parent_node, default_title=f"Generation {session.generation} Unified Framework"
    )

    compressed = json.dumps(session._blackboard_dict())
    open_critiques = [
        {
            "target": f"{c.target_proposal_id}#Step{c.target_step_number}",
            "severity": c.severity,
            "objection": c.objection[:200],
        }
        for c in session.critiques
        if not c.resolved
    ][-6:]

    scholar_id = session.role_agent("scholar")
    scholar_live = scholar_id is not None and session.llm.is_live_for_agent(scholar_id)
    pre_scholar_speech = (
        f"Designing Generation {session.generation} cross-derivation synthesis bridge..."
        if scholar_live
        else f"Bridging surviving derivations with worldsheet/replica corrections for Generation {session.generation}."
    )
    if scholar_id is not None:
        session._move_agent(
            scholar_id,
            ZoneId.CHALKBOARD,
            f"Co-designing Generation {session.generation} unified ansatz",
            pre_scholar_speech,
        )
    bridge_data: dict[str, Any] | None = None
    if scholar_id is not None and session.budget.can_spend(scholar_id, allow_reserve=False):
        scholar_profile = session.agents[scholar_id].profile
        bridge_fallback: dict[str, Any] = {
            "bridge_idea": (
                f"Unite top surviving Generation {session.generation - 1} derivations "
                "while addressing open critiques."
            ),
            "suggested_ansatz_latex": "",
        }
        bridge_call = await session.llm.call_agent_json_ex(
            agent_id=scholar_id,
            agent_Role_prompt=f"You are {scholar_profile.name}, {scholar_profile.role_title}.",
            phase=session.phase.value,
            generation=session.generation,
            purpose=f"Gen-{session.generation} Wildcard Synthesis Mutation",
            user_prompt=(
                f"Compressed Blackboard: {compressed}\n"
                f"Open Unresolved Critiques: {json.dumps(open_critiques)}\n"
                "Propose a hybrid bridge uniting top surviving Generation proposals and resolving "
                "open objections. Return JSON: {bridge_idea, suggested_ansatz_latex}."
            ),
            fallback_payload=bridge_fallback,
            allow_reserve=False,
            json_schema=BRIDGE_JSON_SCHEMA,
            schema_name="vpi_scholar_bridge",
            block_fields=session._block_fields("bridge", BRIDGE_BLOCK_FIELDS),
        )
        if scholar_live and bridge_call.fallback_reason is not None:
            session.agents[scholar_id].status_text = (
                f"Bridge failed ({bridge_call.fallback_reason})"
            )
            session._check_live_llm_breaker("Gen evolution bridge")
        else:
            coerced_bridge = coerce_payload(
                bridge_call.data,
                BridgePayload,
                bridge_fallback,
                context=f"gen{session.generation}:scholar_bridge",
            )
            bridge_data = coerced_bridge
            session.agents[scholar_id].last_speech = str(coerced_bridge["bridge_idea"])
            if scholar_live:
                session._move_agent(
                    scholar_id,
                    ZoneId.CHALKBOARD,
                    f"Proposed Gen-{session.generation} bridge",
                    str(coerced_bridge["bridge_idea"]),
                )

    theorist_live = session.llm.is_live_for_agent(theorist_id)
    pre_theorist_speech = (
        f"Synthesizing Generation {session.generation} unified framework ({pid})..."
        if theorist_live
        else f"Posting {synth_tpl['title']} ({pid}) incorporating Chief Referee's scale-crossover critique."
    )
    session._move_agent(
        theorist_id,
        ZoneId.CHALKBOARD,
        f"Posting Generation {session.generation} unified framework",
        pre_theorist_speech,
    )

    compressed = json.dumps(session._blackboard_dict())
    bridge_section = ""
    if bridge_data is not None:
        bridge_section = (
            f"Scholar Bridge Idea: {bridge_data['bridge_idea']}\n"
            f"Suggested Bridge Ansatz: {bridge_data['suggested_ansatz_latex']}\n"
        )
    spec_contract = (
        session.constraint_spec.prompt_contract() if session.constraint_spec is not None else ""
    )
    spec_block = f"\n{spec_contract}" if spec_contract else ""
    domain_instr_fn = getattr(session.plugin, "proposal_prompt_instructions", None)
    domain_instructions = str(domain_instr_fn() or "") if callable(domain_instr_fn) else ""
    domain_block = f"\n{domain_instructions}" if domain_instructions else ""
    synth_call = await session.llm.call_agent_json_ex(
        agent_id=theorist_id,
        agent_Role_prompt=f"You are {theorist.profile.name}, {theorist.profile.role_title}.",
        phase=session.phase.value,
        generation=session.generation,
        purpose=f"Gen-{session.generation} Unified Proposal Synthesis",
        user_prompt=(
            f"Compressed Blackboard: {compressed}\n"
            f"{bridge_section}"
            "Synthesize an upgraded evolutionary proposal resolving open MAJOR critiques. "
            "Return JSON: title, physical_regime, assumptions, core_ansatz_latex, steps, "
            "limiting_cases, falsifiable_prediction, sympy_code, cadabra_code, lean4_code.\n"
            f"{NO_FORMAT_INSTRUCTION}"
            f"{domain_block}"
            f"{spec_block}"
        ),
        fallback_payload=synth_tpl,
        allow_reserve=False,
        json_schema=session._plugin_json_schema("proposal", PROPOSAL_JSON_SCHEMA),
        schema_name="vpi_proposal",
        block_fields=session._block_fields("proposal", PROPOSAL_BLOCK_FIELDS),
        include_step_latex_blocks=True,
    )
    if theorist_live and synth_call.fallback_reason is not None:
        from .session import PhaseExecutionError

        theorist.status_text = f"Synthesis failed ({synth_call.fallback_reason})"
        session._check_live_llm_breaker("Gen evolution synthesis")
        raise PhaseExecutionError(
            f"Generation {session.generation} synthesis failed: {synth_call.fallback_reason}."
        )
    data = synth_call.data

    evolved = session._build_proposal_from_data(
        proposal_id=pid,
        author_id=theorist_id,
        author_name=theorist.profile.name,
        is_scholar=theorist.profile.is_scholar,
        data=data,
        tpl=synth_tpl,
    )
    if theorist_live:
        session._move_agent(
            theorist_id,
            ZoneId.CHALKBOARD,
            f"Posted {pid}",
            f"Posted {evolved.title} ({pid}).",
        )
    session.proposals.append(evolved)
    session.mcts.add_child_checkpoint(
        node_id=f"N-{pid}",
        parent_node_id=parent_nid,
        branch_label=f"{pid}: {evolved.title[:56]}",
        proposal=evolved,
        author_id=theorist_id,
        author_name=evolved.author_name,
        blackboard_snapshot=session._blackboard_dict(),
        prior_score=0.92,
    )
    session._emit("proposal_posted", {"proposal": evolved.model_dump()})
    session._emit("mcts_tree_updated", {"tree": session.mcts.summary_dict()})
    await session._pause()


async def run_phase5_synthesize_and_publish(session: DeliberationSession) -> None:
    """Produce Part I (ASD-STE100 Plain English) + Part II (Technical Physics Paper)."""
    session._set_phase(PhaseId.SYNTHESIZE_PUBLISH)

    if session.search_mode == "mcts" or not session.winning_proposal_id:
        best_mcts = session.mcts.best_verified_node()
        if best_mcts and best_mcts.proposal_id:
            mcts_prop = next(
                (p for p in session.proposals if p.proposal_id == best_mcts.proposal_id),
                None,
            )
            if mcts_prop is not None and not mcts_prop.pruned:
                session.winning_proposal_id = best_mcts.proposal_id

    winner = session._select_winner()
    session.winning_proposal_id = winner.proposal_id
    g2_tpl = session._blueprint["gen2_refined_proposal"]
    is_custom_live = session.llm.is_live_provider

    if is_custom_live:
        final_code = winner.verification.code
        final_cdb = winner.verification.cadabra_code
        final_lean = winner.verification.lean4_code
        appendix_subject = winner.proposal_id
        use_winner = winner.verification.status == "VERIFIED"
    else:
        use_winner = winner.verification.status == "VERIFIED" and (
            winner.generation >= 2 or winner.proposal_id.startswith(("P-MCTS-", "P-FORK-"))
        )
        final_code = winner.verification.code if use_winner else g2_tpl["sympy_code"]
        final_cdb = (
            winner.verification.cadabra_code
            if (use_winner and winner.verification.cadabra_code)
            else g2_tpl.get("cadabra_code", "")
        )
        final_lean = (
            winner.verification.lean4_code
            if (use_winner and winner.verification.lean4_code)
            else g2_tpl.get("lean4_code", "")
        )
        appendix_subject = winner.proposal_id if use_winner else "scenario-reference"

    caveat_parts: list[str] = []
    if session.benchmark_only_notice:
        caveat_parts.append(session.benchmark_only_notice)
    if winner.verification.status == "UNAVAILABLE":
        caveat_parts.append(
            "Verification sandbox unavailable; derivation was not checked."
        )
    elif winner.pruned or winner.verification.status == "FAILED":
        caveat_parts.append(
            "No proposal passed multi-prover verification; the highest-scoring proposal "
            f"({winner.proposal_id}) is reported as a fallback and is NOT a verified result."
        )
    if not is_custom_live and not use_winner and final_code != winner.verification.code:
        caveat_parts.append(
            f"Winning proposal {winner.proposal_id} is not a verified generation-2/MCTS derivation, "
            "so this appendix verifies the scenario reference derivation instead of the winner's own code."
        )

    ref_proposal = (
        winner
        if appendix_subject == winner.proposal_id
        else session._build_proposal_from_data(
            proposal_id=str(g2_tpl.get("proposal_id") or "REF"),
            author_id=str(g2_tpl.get("author_id") or winner.author_id),
            author_name=str(g2_tpl.get("author_name") or winner.author_name),
            is_scholar=bool(g2_tpl.get("is_wildcard_scholar", False)),
            data=g2_tpl,
            tpl=g2_tpl,
        )
    )
    final_verif = await session._run_verification(
        final_code,
        final_cdb,
        final_lean,
        None,
        0,
        None,
        proposal=ref_proposal,
    )
    session.apply_verification_strength(
        final_verif,
        winner.core_ansatz_latex if appendix_subject == winner.proposal_id else "",
    )
    if appendix_subject == winner.proposal_id and final_code == winner.verification.code:
        if winner.verification.adversarial_check is not None:
            final_verif.adversarial_check = winner.verification.adversarial_check.model_copy(deep=True)
        for w in winner.verification.verification_warnings:
            if w not in final_verif.verification_warnings:
                final_verif.verification_warnings.append(w)
        if winner.verification.spec_checks_total > 0:
            final_verif.spec_pass_rate = winner.verification.spec_pass_rate
            final_verif.spec_checks_passed = winner.verification.spec_checks_passed
            final_verif.spec_checks_total = winner.verification.spec_checks_total
            final_verif.spec_check_results = [
                r.model_copy(deep=True) for r in winner.verification.spec_check_results
            ]
        if winner.verification.script_tests_claim is not None:
            final_verif.script_tests_claim = winner.verification.script_tests_claim
            final_verif.script_relevance_rationale = winner.verification.script_relevance_rationale
        if winner.verification.status == "FAILED":
            final_verif.status = "FAILED"
            final_verif.trust_level = "UNVERIFIED"
            note = (
                "Preserved FAILED status from prior constraint-spec / adversarial verification."
            )
            if note not in final_verif.stderr:
                final_verif.stderr = f"{final_verif.stderr}\n{note}".strip()
        elif (
            winner.verification.status == "UNAVAILABLE"
            or any(r.status == "UNAVAILABLE" for r in winner.verification.spec_check_results)
        ):
            final_verif.status = "UNAVAILABLE"
            final_verif.trust_level = "UNVERIFIED"
            note = (
                "Preserved UNAVAILABLE status because prior constraint-spec / verifier checks "
                "could not be completed."
            )
            if note not in final_verif.stderr:
                final_verif.stderr = f"{final_verif.stderr}\n{note}".strip()
        elif winner.verification.status == "WARNING" and final_verif.status == "VERIFIED":
            final_verif.status = "WARNING"
            final_verif.trust_level = "SELF_VERIFIED_WEAK"
        elif (
            winner.verification.trust_level == "SPEC_VERIFIED"
            and final_verif.status == "VERIFIED"
        ):
            final_verif.trust_level = "SPEC_VERIFIED"
        elif (
            winner.verification.trust_level == "TRIANGULATED_VERIFIED"
            and final_verif.status == "VERIFIED"
        ):
            final_verif.trust_level = "TRIANGULATED_VERIFIED"
        elif (
            winner.verification.trust_level == "ADVERSARIALLY_VERIFIED"
            and final_verif.status == "VERIFIED"
        ):
            final_verif.trust_level = "ADVERSARIALLY_VERIFIED"
        elif (
            winner.verification.trust_level == "SELF_VERIFIED_WEAK"
            and final_verif.status == "VERIFIED"
        ):
            final_verif.trust_level = "SELF_VERIFIED_WEAK"
    if (
        not is_custom_live
        and final_verif.status not in ("VERIFIED", "UNAVAILABLE")
        and bool(g2_tpl["sympy_code"])
        and g2_tpl["sympy_code"] != final_code
    ):
        appendix_subject = "scenario-reference"
        caveat_parts.append(
            f"The final verification of winning proposal {winner.proposal_id} did not pass "
            f"({final_verif.status}); this appendix verifies the scenario reference derivation "
            "instead and does NOT validate the winner's own derivation."
        )
        final_verif = await session._run_verification(
            g2_tpl["sympy_code"],
            g2_tpl.get("cadabra_code", ""),
            g2_tpl.get("lean4_code", ""),
            5.0,
            0,
            None,
        )

    comp_id = session.role_agent("computational")
    if comp_id is not None and session.budget.can_spend(comp_id, allow_reserve=True):
        comp_agent = session.agents[comp_id]
        session._move_agent(
            comp_id,
            ZoneId.COMPUTE_LAB,
            "Reviewing final publication multi-prover verification",
            f"Reviewing final SymPy, Cadabra2, and Lean 4 outputs ({final_verif.status}) for {appendix_subject}.",
        )
        verif_digest = {
            "subject": appendix_subject,
            "status": final_verif.status,
            "checks": [
                {
                    "prover": c.prover,
                    "engine": c.engine_used,
                    "status": c.status,
                    "output": (c.stdout or c.stderr)[:240],
                }
                for c in final_verif.checks
            ],
            "stdout": final_verif.stdout[:300],
            "stderr": final_verif.stderr[:300],
        }
        comp_fallback: dict[str, Any] = {
            "verified": final_verif.status == "VERIFIED",
            "summary": f"Final multi-prover suite status: {final_verif.status}.",
        }
        comp_live = session.llm.is_live_for_agent(comp_id)
        comp_call = await session.llm.call_agent_json_ex(
            agent_id=comp_id,
            agent_Role_prompt=f"You are {comp_agent.profile.name}, {comp_agent.profile.role_title}.",
            phase=session.phase.value,
            generation=session.generation,
            purpose="Phase-5 Publication Appendix Multi-Prover Sign-off",
            user_prompt=(
                f"Final Verification Digest: {json.dumps(verif_digest)}\n"
                "Confirm whether the final verification outputs support the publication appendix. "
                "Return JSON: {verified (bool), summary (str)}."
            ),
            fallback_payload=comp_fallback,
            allow_reserve=True,
            json_schema=COMP_SIGNOFF_JSON_SCHEMA,
            schema_name="vpi_comp_signoff",
        )
        if comp_live and comp_call.fallback_reason is not None:
            comp_agent.status_text = f"Sign-off failed ({comp_call.fallback_reason})"
            session._check_live_llm_breaker("Phase 5 verification sign-off")
        else:
            comp_data = coerce_payload(
                comp_call.data,
                CompSignoffPayload,
                comp_fallback,
                context="phase5_comp_signoff",
            )
            comp_summary = str(comp_data["summary"])
            comp_agent.last_speech = comp_summary
            session._emit(
                "final_verification_signed_off",
                {
                    "subject": appendix_subject,
                    "status": final_verif.status,
                    "verified": bool(comp_data["verified"]),
                    "summary": comp_summary,
                },
            )

    ste_fallback = (
        build_custom_ste100_fallback(session, winner, final_verif)
        if is_custom_live
        else session._blueprint["ste100_report"]
    )
    ste100_md = ste_fallback
    ste_drafter = (
        None
        if session.skip_ste100
        else session.role_agent("phenomenologist", spendable=True, allow_reserve=True)
    )
    if ste_drafter is not None:
        drafter_profile = session.agents[ste_drafter].profile
        session._move_agent(
            ste_drafter,
            ZoneId.CHALKBOARD,
            "Authoring ASD-STE100 Plain Technical English report",
            "Writing Part I in strict ASD-STE100 Simplified Technical English (short active sentences, zero undefined jargon).",
        )
        compressed = json.dumps(session._blackboard_dict())
        ste_call = await session.llm.call_agent_json_ex(
            agent_id=ste_drafter,
            agent_Role_prompt=(
                f"You are {drafter_profile.name}. Write strictly in ASD-STE100 Simplified Technical English: "
                "one thought per sentence, active voice, max 20 words per sentence, clear everyday technical words."
            ),
            phase=session.phase.value,
            generation=session.generation,
            purpose="Phase-5 Part I ASD-STE100 Plain English Report",
            user_prompt=(
                f"Blackboard: {compressed}\nWinning Proposal: {winner.title}\n"
                "Return JSON: {ste100_markdown}"
            ),
            fallback_payload={"ste100_markdown": ste_fallback},
            allow_reserve=True,
            json_schema=STE100_JSON_SCHEMA,
            schema_name="vpi_ste100_report",
            block_fields=session._block_fields("ste100", STE100_BLOCK_FIELDS),
        )
        if ste_call.fallback_reason is not None:
            session._check_live_llm_breaker("Phase 5 STE-100 report")
        raw_ste = ste_call.data.get("ste100_markdown")
        if is_custom_live and (
            ste_call.fallback_reason is not None
            or not isinstance(raw_ste, str)
            or not raw_ste.strip()
        ):
            ste100_md = ste_fallback
            caveat_parts.append(
                "Part I (ASD-STE100) was assembled from session state because live drafting failed "
                f"({ste_call.fallback_reason or 'invalid output'})."
            )
        elif isinstance(raw_ste, str) and raw_ste.strip():
            ste100_md = raw_ste
    elif is_custom_live and not session.skip_ste100:
        caveat_parts.append(
            "Part I (ASD-STE100) was assembled from session state because no drafter had remaining budget."
        )
    await session._pause()

    paper_fallback = (
        build_custom_paper_fallback(session, winner, final_verif)
        if is_custom_live
        else session._blueprint["technical_paper"]
    )
    default_title = winner.title if is_custom_live else g2_tpl["title"]
    tech_paper_md = paper_fallback
    report_title = default_title
    paper_theorist_id = session.role_agent("formal_theorist")
    if paper_theorist_id is not None and session.budget.can_spend(
        paper_theorist_id, allow_reserve=True
    ):
        paper_theorist = session.agents[paper_theorist_id]
        session._move_agent(
            paper_theorist_id,
            ZoneId.CHALKBOARD,
            "Authoring Full Technical Physics Paper & LaTeX derivations",
            "Compiling Part II manuscript with complete governing equations, step-by-step derivations, and arXiv references.",
        )
        compressed = json.dumps(session._blackboard_dict())
        paper_call = await session.llm.call_agent_json_ex(
            agent_id=paper_theorist_id,
            agent_Role_prompt=(
                f"You are {paper_theorist.profile.name}, {paper_theorist.profile.role_title} "
                "authoring a rigorous, publication-ready theoretical physics paper. "
                "Never include inline self-corrections, backtracking (e.g. 'Wait, ...'), or unresolved working. "
                "Every stated intermediate expression, coefficient, and matrix element must be internally "
                "consistent and match the verified script and its stdout."
            ),
            phase=session.phase.value,
            generation=session.generation,
            purpose="Phase-5 Part II Full Technical Physics Paper",
            user_prompt=(
                f"Blackboard: {compressed}\n"
                f"Winning Proposal: {winner.model_dump_json()}\n"
                f"Verified Script Stdout:\n{final_verif.stdout[:1200]}\n"
                "Ensure every intermediate expression and final coefficient matches the verified script. "
                "Do not leave any scratchwork, backtracking, or self-corrections in the paper. "
                "Do NOT re-type or duplicate the SymPy verification script inside Part II — reference "
                "the Verification Appendix instead, which embeds the exact executed script verbatim. "
                "Include a References section if you cite prior literature by author and year.\n"
                "Return JSON: {title, technical_paper_markdown}"
            ),
            fallback_payload={
                "title": default_title,
                "technical_paper_markdown": paper_fallback,
            },
            allow_reserve=True,
            json_schema=TECHNICAL_PAPER_JSON_SCHEMA,
            schema_name="vpi_technical_paper",
            block_fields=session._block_fields("technical_paper", TECHNICAL_PAPER_BLOCK_FIELDS),
        )
        if paper_call.fallback_reason is not None:
            session._check_live_llm_breaker("Phase 5 technical paper")
        raw_paper = paper_call.data.get("technical_paper_markdown")
        raw_title = paper_call.data.get("title")
        if is_custom_live and (
            paper_call.fallback_reason is not None
            or not isinstance(raw_paper, str)
            or not raw_paper.strip()
        ):
            tech_paper_md = paper_fallback
            report_title = default_title
            caveat_parts.append(
                "Part II (Technical Paper) was assembled from session state because live drafting failed "
                f"({paper_call.fallback_reason or 'invalid output'})."
            )
        else:
            if isinstance(raw_paper, str) and raw_paper.strip():
                tech_paper_md = raw_paper
            if isinstance(raw_title, str) and raw_title.strip():
                report_title = raw_title.strip()
    elif is_custom_live:
        caveat_parts.append(
            "Part II (Technical Paper) was assembled from session state because the formal "
            "theorist had no remaining budget."
        )

    # Deterministic hygiene cleanup (literal \uXXXX escapes, consecutive duplicate words) before linting.
    if is_custom_live:
        ste100_md = sanitize_markdown_hygiene(ste100_md)
        tech_paper_md = sanitize_markdown_hygiene(tech_paper_md)

    # Deterministic pre-publication lint gate for Part I & Part II (catches inline self-corrections & bare LaTeX).
    ste_lint_issues: list[ReportLintIssue] = lint_report_markdown(ste100_md)
    if is_custom_live and has_blocking_lint_issues(ste_lint_issues):
        session._emit(
            "manuscript_lint_flagged",
            {
                "part": "part1",
                "issue_count": len(ste_lint_issues),
                "issues": [
                    {"code": i.code, "message": i.message, "excerpt": i.excerpt}
                    for i in ste_lint_issues[:6]
                ],
            },
        )
        caveat_parts.append(
            "Pre-publication lint gate flagged unresolved working or inline self-corrections in Part I."
        )

    paper_lint_issues: list[ReportLintIssue] = lint_report_markdown(tech_paper_md)
    if is_custom_live and has_blocking_lint_issues(paper_lint_issues):
        issue_lines = [f"[{i.code}] {i.message} Excerpt: {i.excerpt}" for i in paper_lint_issues[:6]]
        session._emit(
            "manuscript_lint_flagged",
            {
                "part": "part2",
                "issue_count": len(paper_lint_issues),
                "issues": [
                    {"code": i.code, "message": i.message, "excerpt": i.excerpt}
                    for i in paper_lint_issues[:6]
                ],
            },
        )
        if paper_theorist_id is not None and session.budget.can_spend(
            paper_theorist_id, allow_reserve=True
        ):
            paper_theorist = session.agents[paper_theorist_id]
            session._move_agent(
                paper_theorist_id,
                ZoneId.CHALKBOARD,
                "Cleaning manuscript after lint gate flagged unresolved working",
                "Removing inline self-corrections and aligning all intermediate steps with the verified script.",
            )
            rewrite_call = await session.llm.call_agent_json_ex(
                agent_id=paper_theorist_id,
                agent_Role_prompt=(
                    f"You are {paper_theorist.profile.name}, {paper_theorist.profile.role_title}. "
                    "Edit the manuscript into a clean, publication-ready paper with zero self-corrections "
                    "or unresolved working."
                ),
                phase=session.phase.value,
                generation=session.generation,
                purpose="Phase-5 Part II Lint Rewrite",
                user_prompt=build_manuscript_lint_rewrite_prompt(
                    report_title,
                    tech_paper_md,
                    issue_lines,
                    final_code,
                    final_verif.stdout,
                ),
                fallback_payload={
                    "title": report_title,
                    "technical_paper_markdown": tech_paper_md,
                },
                allow_reserve=True,
                json_schema=TECHNICAL_PAPER_JSON_SCHEMA,
                schema_name="vpi_technical_paper",
                block_fields=session._block_fields("technical_paper", TECHNICAL_PAPER_BLOCK_FIELDS),
            )
            if rewrite_call.fallback_reason is not None:
                session._check_live_llm_breaker("Phase 5 Part II lint rewrite")
            else:
                rewritten_md = rewrite_call.data.get("technical_paper_markdown")
                rewritten_title = rewrite_call.data.get("title")
                if isinstance(rewritten_md, str) and rewritten_md.strip():
                    tech_paper_md = sanitize_markdown_hygiene(rewritten_md)
                if isinstance(rewritten_title, str) and rewritten_title.strip():
                    report_title = rewritten_title.strip()
                paper_lint_issues = lint_report_markdown(tech_paper_md)
        if has_blocking_lint_issues(paper_lint_issues):
            caveat_parts.append(
                "Pre-publication lint gate flagged unresolved working or inline self-corrections "
                "in Part II that were not fully eliminated."
            )

    signoff_referee_id = session.role_agent("referee")
    if signoff_referee_id is not None and session.budget.can_spend(
        signoff_referee_id, allow_reserve=True
    ):
        signoff_referee = session.agents[signoff_referee_id]
        signoff_live = session.llm.is_live_for_agent(signoff_referee_id)

        async def _run_referee_signoff_pass(
            *,
            purpose_label: str,
            cur_paper_md: str,
            cur_paper_lint: list[ReportLintIssue],
        ) -> tuple[dict[str, Any] | None, str | None]:
            session._move_agent(
                signoff_referee_id,
                ZoneId.CHALKBOARD,
                "Signing off validity boundaries on final manuscript",
                "Reviewing manuscript validity boundaries, script-vs-prose consistency, and verification status.",
            )
            manuscript_digest = {
                "title": report_title,
                "winning_proposal_id": winner.proposal_id,
                "final_verification_status": final_verif.status,
                "ste100_excerpt": ste100_md[:2000],
                "technical_paper_excerpt": cur_paper_md[:20000],
                "verified_script_code": final_code[:2000],
                "verified_script_stdout": final_verif.stdout[:1200],
                "manuscript_lint_issues": [
                    f"[part1:{i.code}] {i.excerpt}" for i in ste_lint_issues[:4]
                ]
                + [
                    f"[part2:{i.code}] {i.excerpt}" for i in cur_paper_lint[:6]
                ],
                "unresolved_critiques": [
                    {
                        "target": f"{c.target_proposal_id}#Step{c.target_step_number}",
                        "severity": c.severity,
                        "objection": c.objection[:180],
                    }
                    for c in session.critiques
                    if not c.resolved
                ][-6:],
            }
            signoff_fallback: dict[str, Any] = {
                "approved": final_verif.status == "VERIFIED" and not has_blocking_lint_issues(cur_paper_lint),
                "caveats": [],
                "mismatches": [],
            }
            call = await session.llm.call_agent_json_ex(
                agent_id=signoff_referee_id,
                agent_Role_prompt=(
                    f"You are {signoff_referee.profile.name}, {signoff_referee.profile.role_title}."
                ),
                phase=session.phase.value,
                generation=session.generation,
                purpose=purpose_label,
                user_prompt=(
                    f"Manuscript Digest: {json.dumps(manuscript_digest)}\n"
                    "Confirm validity boundaries and perform a final consistency audit: "
                    "(1) compare every intermediate expression, matrix element, and coefficient stated "
                    "in technical_paper_excerpt against verified_script_code and verified_script_stdout, "
                    "listing EVERY disagreeing matrix element, coefficient, or equation in `mismatches` "
                    "(return [] if all match); "
                    "(2) set `approved=false` if `mismatches` is non-empty or if the manuscript contains "
                    "inline self-corrections or unresolved working; "
                    "(3) put physical validity-boundary notes in `caveats` in plain UTF-8 text (no raw "
                    "\\uXXXX escapes), kept separate from `mismatches`. "
                    "Return JSON: {approved (bool), caveats (list[str]), mismatches (list[str])}."
                ),
                fallback_payload=signoff_fallback,
                allow_reserve=True,
                json_schema=REFEREE_SIGNOFF_JSON_SCHEMA,
                schema_name="vpi_referee_signoff",
            )
            if signoff_live and call.fallback_reason is not None:
                return None, call.fallback_reason
            coerced = coerce_payload(
                call.data,
                SignoffPayload,
                signoff_fallback,
                context="phase5:referee_signoff",
            )
            return coerced, None

        signoff, signoff_err = await _run_referee_signoff_pass(
            purpose_label="Phase-5 Final Referee Sign-off",
            cur_paper_md=tech_paper_md,
            cur_paper_lint=paper_lint_issues,
        )
        if signoff is None:
            signoff_referee.status_text = f"Sign-off failed ({signoff_err})"
            caveat_parts.append(
                f"Final referee sign-off did not complete ({signoff_err})."
            )
            session._check_live_llm_breaker("Phase 5 referee sign-off")
        else:
            ref_mismatches = [
                cleaned
                for m in signoff.get("mismatches", [])
                if (cleaned := sanitize_caveat_text(str(m)))
            ]
            # If the Referee found Part II vs executed-script mismatches, send back ONCE for correction.
            if is_custom_live and ref_mismatches:
                session._emit(
                    "manuscript_referee_mismatches_flagged",
                    {"mismatches": ref_mismatches, "attempt": 1},
                )
                correction_ran = False
                recheck_ran = False
                if paper_theorist_id is not None and session.budget.can_spend(
                    paper_theorist_id, allow_reserve=True
                ):
                    paper_theorist = session.agents[paper_theorist_id]
                    session._move_agent(
                        paper_theorist_id,
                        ZoneId.CHALKBOARD,
                        "Correcting Part II equations flagged by Referee against executed script",
                        "Revising intermediate matrix elements and coefficients to match the verified script.",
                    )
                    fix_call = await session.llm.call_agent_json_ex(
                        agent_id=paper_theorist_id,
                        agent_Role_prompt=(
                            f"You are {paper_theorist.profile.name}, {paper_theorist.profile.role_title}. "
                            "Fix every discrepancy flagged by the Referee so every stated matrix element, "
                            "intermediate expression, and coefficient matches the executed script."
                        ),
                        phase=session.phase.value,
                        generation=session.generation,
                        purpose="Phase-5 Part II Referee Mismatch Correction",
                        user_prompt=build_manuscript_lint_rewrite_prompt(
                            report_title,
                            tech_paper_md,
                            [f"[referee_mismatch] {m}" for m in ref_mismatches],
                            final_code,
                            final_verif.stdout,
                        ),
                        fallback_payload={
                            "title": report_title,
                            "technical_paper_markdown": tech_paper_md,
                        },
                        allow_reserve=True,
                        json_schema=TECHNICAL_PAPER_JSON_SCHEMA,
                        schema_name="vpi_technical_paper",
                        block_fields=session._block_fields("technical_paper", TECHNICAL_PAPER_BLOCK_FIELDS),
                    )
                    if fix_call.fallback_reason is not None:
                        session._check_live_llm_breaker("Phase 5 Part II mismatch correction")
                    else:
                        correction_ran = True
                        fixed_md = fix_call.data.get("technical_paper_markdown")
                        fixed_title = fix_call.data.get("title")
                        if isinstance(fixed_md, str) and fixed_md.strip():
                            tech_paper_md = sanitize_markdown_hygiene(fixed_md)
                        if isinstance(fixed_title, str) and fixed_title.strip():
                            report_title = fixed_title.strip()
                        paper_lint_issues = lint_report_markdown(tech_paper_md)
                        if has_blocking_lint_issues(paper_lint_issues):
                            session._emit(
                                "manuscript_lint_flagged",
                                {
                                    "part": "part2",
                                    "issue_count": len(paper_lint_issues),
                                    "issues": [
                                        {"code": i.code, "message": i.message, "excerpt": i.excerpt}
                                        for i in paper_lint_issues[:6]
                                    ],
                                },
                            )
                            post_fix_lint_note = (
                                "Pre-publication lint gate flagged unresolved working or bare LaTeX "
                                "in Part II after Referee mismatch correction."
                            )
                            if post_fix_lint_note not in caveat_parts:
                                caveat_parts.append(post_fix_lint_note)
                        if session.budget.can_spend(signoff_referee_id, allow_reserve=True):
                            recheck, recheck_err = await _run_referee_signoff_pass(
                                purpose_label="Phase-5 Final Referee Re-check",
                                cur_paper_md=tech_paper_md,
                                cur_paper_lint=paper_lint_issues,
                            )
                            if recheck is not None:
                                recheck_ran = True
                                signoff = recheck
                                ref_mismatches = [
                                    cleaned
                                    for m in signoff.get("mismatches", [])
                                    if (cleaned := sanitize_caveat_text(str(m)))
                                ]
                            elif recheck_err:
                                caveat_parts.append(
                                    f"Referee re-check after mismatch correction did not complete ({recheck_err})."
                                )
                                session._check_live_llm_breaker("Phase 5 referee re-check")

                # If mismatches still remain after the single correction cycle, fail the verification.
                if ref_mismatches:
                    final_verif.status = "FAILED"
                    final_verif.trust_level = "UNVERIFIED"
                    mismatch_summary = "; ".join(ref_mismatches[:4])
                    if correction_ran and recheck_ran:
                        phase_detail = "after correction pass"
                    elif correction_ran:
                        phase_detail = "after correction pass (referee re-check could not complete)"
                    else:
                        phase_detail = "(correction pass could not run due to budget or LLM failure)"
                    fail_note = (
                        f"Manuscript rejected by Referee {phase_detail} due to remaining "
                        f"script-vs-derivation mismatches: {mismatch_summary}"
                    )
                    final_verif.stderr = (
                        f"{final_verif.stderr}\n{fail_note}".strip()
                        if final_verif.stderr
                        else fail_note
                    )
                    if fail_note not in caveat_parts:
                        caveat_parts.append(fail_note)

            ref_caveats = [
                cleaned
                for c in signoff["caveats"]
                if (cleaned := sanitize_caveat_text(str(c)))
            ]
            if ref_caveats:
                for cav in ref_caveats:
                    if cav not in caveat_parts:
                        caveat_parts.append(cav)
                bullets = "\n".join(f"- {cav}" for cav in ref_caveats)
                tech_paper_md = f"{tech_paper_md.rstrip()}\n\n### Referee Sign-Off Caveats\n{bullets}\n"
                status_word = "approved" if (signoff["approved"] and not ref_mismatches) else "rejected"
                signoff_referee.last_speech = (
                    f"Referee sign-off ({status_word}): {'; '.join(ref_caveats)[:220]}"
                )
            else:
                signoff_referee.last_speech = (
                    "Verified validity boundaries, limiting cases, and STE-100 clarity."
                    if (signoff["approved"] and not ref_mismatches)
                    else "Referee sign-off rejected manuscript due to unresolved mismatches."
                )
            session._emit(
                "manuscript_signed_off",
                {
                    "approved": bool(signoff["approved"]) and not bool(ref_mismatches),
                    "caveats": ref_caveats,
                    "mismatches": ref_mismatches,
                },
            )

    if session.live_llm_failures:
        reasons_seen: list[str] = []
        for entry in session.live_llm_failures:
            r_str = str(entry.get("reason") or "").strip()
            if r_str and r_str not in reasons_seen:
                reasons_seen.append(r_str)
        summary_reasons = "; ".join(reasons_seen[:3]) or "provider error"
        caveat_parts.append(
            f"{len(session.live_llm_failures)} live LLM call(s) failed during this session and were "
            f"skipped without substituting canned data ({summary_reasons})."
        )

    appendix_caveat = " ".join(p.strip() for p in caveat_parts if p.strip())

    if appendix_subject == winner.proposal_id:
        effective_winner = winner.model_copy(update={"verification": final_verif})
        session.converged, session.convergence_status = session.evaluate_convergence(
            effective_winner,
            allow_converge=True,
        )
    else:
        session.converged = False
        session.convergence_status = "NOT_CONVERGED"

    session.evaluate_safety_gate(
        "synthesize_and_publish",
        {
            "winning_proposal_id": winner.proposal_id,
            "title": report_title,
            "ste100_markdown": ste100_md,
            "technical_paper_markdown": tech_paper_md,
            "verification_status": final_verif.status,
        },
    )

    session.report = DualFormatReport(
        title=report_title,
        winning_proposal_id=winner.proposal_id,
        contributors=[a.profile.name for a in session.agents.values()],
        generations_completed=session.generation,
        total_llm_calls_used=session.budget.total_calls_used,
        ste100_plain_english_markdown=ste100_md,
        technical_paper_markdown=tech_paper_md,
        final_verification=final_verif,
        final_verification_subject=appendix_subject,
        final_verification_caveat=appendix_caveat,
        convergence_status=session.convergence_status,
        is_incomplete=False,
        is_simulated=not session.llm.is_live_provider,
        simulated_notice=session.simulated_notice(),
        ai_disclaimer=session.plugin.manifest.ai_disclaimer or DEFAULT_AI_DISCLAIMER,
        report_section_headers=dict(session.plugin.manifest.report_section_headers),
        decorrelation=session.llm.decorrelation_summary,
    )
    session._emit("synthesis_ready", {"report": session.report.model_dump()})
    await session._pause()

    session._set_phase(PhaseId.COMPLETED)
    session._emit(
        "session_completed",
        {
            "winning_proposal_id": session.winning_proposal_id,
            "generations_completed": session.generation,
            "total_calls_used": session.budget.total_calls_used,
        },
    )


async def _run_phase1_lemma_dag(session: DeliberationSession) -> Proposal | None:
    """WS-4: Plan a ConventionRegistry + LemmaGraph DAG and prove ready lemmas in topological order."""
    build_plan_prompt = getattr(session.plugin, "build_lemma_plan_prompt", None)
    parse_plan_fn = getattr(session.plugin, "parse_lemma_plan_payload", None)
    build_prove_prompt = getattr(session.plugin, "build_lemma_prove_prompt", None)
    verify_node_fn = getattr(session.plugin, "verify_lemma_node_async", None)
    if not (
        callable(build_plan_prompt)
        and callable(parse_plan_fn)
        and callable(build_prove_prompt)
        and callable(verify_node_fn)
    ):
        return None
    planner_id = session.role_agent("formal_theorist", spendable=True, allow_reserve=False)
    if planner_id is None:
        planner_id = session.role_agent("formal_theorist") or next(iter(session.agents), None)
        if planner_id is None:
            return None

    planner = session.agents[planner_id]
    if session.lemma_graph is not None and session.lemma_graph.nodes:
        graph: Any = session.lemma_graph
    else:
        if not session.budget.can_spend(planner_id, allow_reserve=False):
            return None
        session._move_agent(
            planner_id,
            ZoneId.CHALKBOARD,
            "Planning Verified Lemma DAG decomposition",
            "Decomposing problem into a dependency-ordered Lemma DAG and Convention Registry.",
        )
        spec_contract = (
            session.constraint_spec.prompt_contract() if session.constraint_spec is not None else ""
        )
        plan_res = await session.llm.call_agent_json_ex(
            agent_id=planner_id,
            agent_Role_prompt=(
                f"You are {planner.profile.name}, {planner.profile.role_title}. "
                "Decompose the physics problem into a verified Lemma DAG."
            ),
            phase=session.phase.value,
            generation=session.generation,
            purpose="WS-4 Lemma DAG Decomposition Plan",
            user_prompt=build_plan_prompt(
                session.problem,
                session.directives,
                session.papers,
                constraint_spec_contract=spec_contract,
            ),
            fallback_payload={},
            allow_reserve=False,
            json_schema=session._plugin_json_schema("lemma_plan", LEMMA_PLAN_JSON_SCHEMA),
            schema_name="vpi_lemma_plan",
        )
        if plan_res.fallback_reason is not None:
            session._check_live_llm_breaker("Phase 1 lemma plan")
            return None

        parsed_graph = parse_plan_fn(plan_res.data, session_id=session.session_id)
        if parsed_graph is None:
            return None

        graph = parsed_graph
        session.lemma_graph = graph
        session._emit("lemma_graph_planned", {"lemma_graph": graph.model_dump()})
        await session._pause()

    proposers = session.expander_ids()
    order = graph.topological_order()
    for idx, lid in enumerate(order):
        node = graph.nodes[lid]
        if node.verification_status == "VERIFIED":
            continue
        if any(graph.nodes[dep].verification_status != "VERIFIED" for dep in node.depends_on):
            continue

        spendable = [a for a in proposers if session.budget.can_spend(a, allow_reserve=False)]
        if not spendable:
            break
        aid = spendable[idx % len(spendable)]
        agent = session.agents[aid]
        dep_ctx = graph.build_dependency_context(lid)

        session._move_agent(
            aid,
            ZoneId.CHALKBOARD,
            f"Proving lemma {lid}: {node.title[:48]}",
            f"Deriving and verifying lemma {lid} using upstream verified dependencies.",
        )
        prove_res = await session._call_agent_with_scratchpad(
            agent_id=aid,
            agent_role_prompt=(
                f"You are {agent.profile.name}, {agent.profile.role_title}. "
                f"{agent.profile.specialty}"
            ),
            phase=session.phase.value,
            generation=session.generation,
            purpose=f"WS-4 Lemma Proof ({lid})",
            user_prompt=build_prove_prompt(
                session.problem,
                node,
                dep_ctx,
                max_scratchpad_turns=session.max_scratchpad_turns,
            ),
            fallback_payload={},
            allow_reserve=False,
            json_schema=session._plugin_json_schema("lemma_proof", LEMMA_PROOF_JSON_SCHEMA),
            scratchpad_json_schema=session._plugin_json_schema(
                "lemma_proof_with_scratchpad", LEMMA_PROOF_WITH_SCRATCHPAD_JSON_SCHEMA
            ),
            schema_name="vpi_lemma_proof",
        )
        if prove_res.fallback_reason is not None or not isinstance(prove_res.data, dict):
            node.verification_status = "FAILED"
            node.stderr = f"Provider failure: {prove_res.fallback_reason}"
            session._check_live_llm_breaker(f"Phase 1 lemma {lid}")
            continue

        node.author_id = aid
        node.latex = str(prove_res.data.get("latex") or node.latex)
        node.sympy_code = str(prove_res.data.get("sympy_code") or "")
        session.evaluate_safety_gate(
            "formalize_and_verify",
            {
                "generation": session.generation,
                "lemma_id": lid,
                "sympy_code": node.sympy_code,
                "latex": node.latex,
            },
        )
        await verify_node_fn(
            graph, lid, timeout_seconds=session.verification_timeout_seconds
        )

        # Targeted lemma-level repair retries if initial lemma verification failed
        for retry in range(1, session.max_repair_retries + 1):
            if node.verification_status in ("VERIFIED", "UNAVAILABLE"):
                break
            if not session.budget.can_spend(aid, allow_reserve=False):
                break
            repair_prompt = (
                f"{build_prove_prompt(session.problem, node, dep_ctx)}\n\n"
                f"Previous attempt failed verification:\nCode:\n{node.sympy_code}\n"
                f"Error:\n{node.stderr}\n"
                "Fix the lemma proof and return JSON: {latex, sympy_code, explanation}."
            )
            rep_res = await session.llm.call_agent_json_ex(
                agent_id=aid,
                agent_Role_prompt=f"You are {agent.profile.name}, {agent.profile.role_title}.",
                phase=session.phase.value,
                generation=session.generation,
                purpose=f"WS-4 Lemma Repair ({lid}, attempt {retry})",
                user_prompt=repair_prompt,
                fallback_payload={},
                allow_reserve=False,
                json_schema=session._plugin_json_schema("lemma_proof", LEMMA_PROOF_JSON_SCHEMA),
                schema_name="vpi_lemma_proof",
                block_fields=session._block_fields("lemma_proof", LEMMA_PROOF_BLOCK_FIELDS),
            )
            if rep_res.fallback_reason is not None or not isinstance(rep_res.data, dict):
                session._check_live_llm_breaker(f"Phase 1 lemma repair {lid}")
                break
            if rep_res.data.get("latex"):
                node.latex = str(rep_res.data["latex"])
            if rep_res.data.get("sympy_code"):
                node.sympy_code = str(rep_res.data["sympy_code"])
            session.evaluate_safety_gate(
                "formalize_and_verify",
                {
                    "generation": session.generation,
                    "lemma_id": lid,
                    "retry": retry,
                    "sympy_code": node.sympy_code,
                    "latex": node.latex,
                },
            )
            await verify_node_fn(
                graph, lid, timeout_seconds=session.verification_timeout_seconds
            )

        session._emit(
            "lemma_verified",
            {
                "lemma": node.model_dump(),
                "lemma_graph": graph.model_dump(),
            },
        )
        await session._pause()

    verified_nodes = [
        graph.nodes[lid] for lid in order if graph.nodes[lid].verification_status == "VERIFIED"
    ]
    all_nodes = [graph.nodes[lid] for lid in order]
    steps = [
        DerivationStep(
            step_number=i,
            statement=f"[{n.lemma_id}] {n.title}: {n.statement}",
            latex=n.latex or n.statement,
        )
        for i, n in enumerate(verified_nodes or all_nodes, start=1)
    ]
    composed_code = graph.compose_final_proposal_code(require_all_verified=True)
    terminal = verified_nodes[-1] if verified_nodes else all_nodes[-1]
    unverified_ids = [lid for lid in order if graph.nodes[lid].verification_status != "VERIFIED"]
    all_verified = bool(all_nodes) and not unverified_ids
    if all_verified:
        dag_verif = VerificationArtifact(
            code=composed_code,
            status="VERIFIED",
            trust_level="SELF_VERIFIED",
        )
    else:
        has_failed = any(n.verification_status == "FAILED" for n in all_nodes)
        has_unavail = any(n.verification_status == "UNAVAILABLE" for n in all_nodes)
        dag_verif = VerificationArtifact(
            code="",
            status="UNAVAILABLE" if (has_unavail and not has_failed) else "FAILED",
            trust_level="UNVERIFIED",
            stderr=(
                f"Incomplete lemma DAG: {len(verified_nodes)}/{len(all_nodes)} lemmas verified "
                f"(unverified: {', '.join(unverified_ids)})."
            ),
        )

    return Proposal(
        proposal_id="P-DAG-1",
        title=f"Verified Lemma DAG Derivation ({len(verified_nodes)}/{len(all_nodes)} lemmas)",
        author_id=planner_id,
        author_name=planner.profile.name,
        is_wildcard_scholar=planner.profile.is_scholar,
        generation=session.generation,
        methodology_track="lemma_dag",
        physical_regime=graph.conventions.units or "Verified Lemma DAG",
        assumptions=[
            f"{k}: {v}" for k, v in graph.conventions.conventions.items()
        ] or ["Structured lemma DAG conventions"],
        core_ansatz_latex=terminal.latex or terminal.statement,
        steps=steps,
        limiting_cases=[n.title for n in verified_nodes],
        falsifiable_prediction=terminal.statement,
        verification=dag_verif,
    )
