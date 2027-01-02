"""Automated UCT MCTS rollout and manual checkpoint branch forking runners."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from ..logging_config import bind_session_id
from ..payloads import (
    LEMMA_PROOF_JSON_SCHEMA,
    LEMMA_PROOF_WITH_SCRATCHPAD_JSON_SCHEMA,
    MCTS_SCORE_JSON_SCHEMA,
    MCTSScorePayload,
    coerce_payload,
)
from ..schemas import MCTSNodeCheckpoint, PhaseId, VerificationArtifact, ZoneId
from .prompts import build_mcts_expansion_prompt, build_mcts_fork_prompt

if TYPE_CHECKING:
    from ..schemas import Proposal
    from .session import DeliberationSession


def checkpoint_fallback_template(
    session: DeliberationSession,
    node: MCTSNodeCheckpoint | None,
    default_title: str,
) -> dict[str, Any]:
    """Build a fallback template dict for MCTS/fork/Gen-2 expansion without QCD/BH bleed."""
    base_g2 = dict(session._blueprint["gen2_refined_proposal"])
    if session.is_preset_scenario or not session.llm.is_live_provider:
        base_g2["title"] = default_title
        return base_g2

    src: dict[str, Any] | None = None
    if node is not None and node.proposal_snapshot:
        src = node.proposal_snapshot
    elif session.proposals:
        valid_props = [p for p in session.proposals if not p.pruned]
        chosen = (
            max(valid_props, key=lambda p: (p.average_score, p.generation))
            if valid_props
            else session.proposals[-1]
        )
        src = chosen.model_dump()

    if src is None:
        base_g2["title"] = default_title
        return base_g2

    verif = src.get("verification") or {}
    fallback_author_id = session.role_agent("formal_theorist") or next(iter(session.agents))
    return {
        "proposal_id": src.get("proposal_id", "P-CUSTOM"),
        "author_id": src.get("author_id", fallback_author_id),
        "author_name": src.get("author_name", session.agents[fallback_author_id].profile.name),
        "is_wildcard_scholar": bool(src.get("is_wildcard_scholar", False)),
        "title": default_title,
        "physical_regime": src.get("physical_regime", "Custom problem regime"),
        "assumptions": list(src.get("assumptions") or []),
        "core_ansatz_latex": src.get("core_ansatz_latex", ""),
        "steps": list(src.get("steps") or []),
        "limiting_cases": list(src.get("limiting_cases") or []),
        "falsifiable_prediction": src.get("falsifiable_prediction", ""),
        "sympy_code": "" if session.llm.is_live_provider else verif.get("code", ""),
        "cadabra_code": "" if session.llm.is_live_provider else verif.get("cadabra_code", ""),
        "lean4_code": "" if session.llm.is_live_provider else verif.get("lean4_code", ""),
        "_from_parent_snapshot": True,
    }


async def _score_verified_branch(
    session: DeliberationSession,
    prop: Proposal,
    verif: VerificationArtifact,
    *,
    default_score: float,
    purpose: str,
    min_remaining: int = 0,
) -> float:
    """Evaluate a verified branch with the referee when spendable, else return default_score."""
    referee_id = session.role_agent("referee")
    if (
        referee_id is None
        or session.budget.remaining(referee_id) <= min_remaining
        or not session.budget.can_spend(referee_id, allow_reserve=False)
    ):
        return default_score

    referee_live = session.llm.is_live_for_agent(referee_id)
    referee = session.agents[referee_id]
    pid = prop.proposal_id
    session._move_agent(
        referee_id,
        ZoneId.PODIUM,
        f"Evaluating MCTS branch {pid}",
        f"Auditing MCTS branch {pid} limiting regimes and prover certificates.",
    )
    candidate_summary = {
        "proposal_id": pid,
        "title": prop.title,
        "physical_regime": prop.physical_regime,
        "core_ansatz_latex": prop.core_ansatz_latex,
        "steps": [s.model_dump() for s in prop.steps[:6]],
        "falsifiable_prediction": prop.falsifiable_prediction,
        "verification_status": verif.status,
        "prover_checks": [
            {
                "prover": c.prover,
                "status": c.status,
                "output": (c.stdout or c.stderr)[:240],
            }
            for c in verif.checks
        ],
    }
    score_fallback: dict[str, Any] = {
        "score": default_score,
        "rationale": f"Evaluated MCTS branch {pid} prover checks and limits.",
    }
    score_call = await session.llm.call_agent_json_ex(
        agent_id=referee_id,
        agent_Role_prompt=f"You are {referee.profile.name}, {referee.profile.role_title}.",
        phase=session.phase.value,
        generation=session.generation,
        purpose=purpose,
        user_prompt=(
            f"Compressed Blackboard: {json.dumps(session._blackboard_dict())}\n"
            f"Candidate MCTS Branch: {json.dumps(candidate_summary)}\n"
            "Score this MCTS branch from 1..10 on mathematical consistency, limiting regimes, "
            "and falsifiability. Return JSON: {score, rationale}."
        ),
        fallback_payload=score_fallback,
        allow_reserve=False,
        json_schema=MCTS_SCORE_JSON_SCHEMA,
        schema_name="vpi_mcts_score",
    )
    if referee_live and score_call.fallback_reason is not None:
        referee.status_text = f"Scoring failed ({score_call.fallback_reason})"
        session._check_live_llm_breaker("branch scoring")
        return prop.average_score if prop.average_score > 0 else default_score
    coerced_score = coerce_payload(
        score_call.data,
        MCTSScorePayload,
        score_fallback,
        context=f"mcts_score:{pid}",
    )
    base_score = session._clamp_score(coerced_score["score"])
    if referee_live and coerced_score.get("rationale"):
        referee.last_speech = f"MCTS {pid} ({base_score}/10): {coerced_score['rationale']}"
    return base_score


async def run_automated_mcts_search_batch(session: DeliberationSession) -> None:
    """Run remaining configured automated UCT MCTS rollouts before Phase 5 synthesis."""
    created = 0
    incremented_gen = False
    while session._can_run_more_mcts_rollouts():
        if created == 0 and session.generation < session.max_generations:
            session.generation += 1
            incremented_gen = True
        node = await execute_single_mcts_rollout(session)
        if node is None:
            if created == 0 and incremented_gen:
                session.generation = max(1, session.generation - 1)
            break
        created += 1
        await session._pause()
    if (
        created == 0
        and session.mcts_rollouts_completed > 0
        and session.generation < session.max_generations
    ):
        max_mcts_gen = max(
            (p.generation for p in session.proposals if p.proposal_id.startswith("P-MCTS-")),
            default=session.generation,
        )
        if max_mcts_gen > session.generation:
            session.generation = min(session.max_generations, max_mcts_gen)
    from .phases import has_eligible_phase4_voters

    has_mcts_work = created > 0 or session.mcts_rollouts_completed > 0
    if (
        session.llm.is_live_provider
        and has_mcts_work
        and has_eligible_phase4_voters(session)
    ):
        await session._run_phase4_referee_gate_and_vote()
    session._search_batch_completed = True
    top_prop = (
        next((p for p in session.proposals if p.proposal_id == session.winning_proposal_id), None)
        if session.winning_proposal_id
        else None
    )
    session.converged, session.convergence_status = session.evaluate_convergence(
        top_prop, allow_converge=session.generation >= 2
    )


async def execute_single_mcts_rollout(session: DeliberationSession) -> MCTSNodeCheckpoint | None:
    """Execute one full UCT MCTS iteration: Select -> Expand -> Verify -> Score -> Backprop."""
    if session.safety_blocked:
        from ..contracts import SafetyDecision, SafetyVerdict
        from ..safety import SafetyGateBlockedError

        raise SafetyGateBlockedError(
            SafetyDecision(
                verdict=SafetyVerdict.BLOCK,
                rule_id=session.safety_block_rule_id or "safety_blocked",
                reason=session.safety_block_reason
                or "Session already blocked by safety policy gate.",
            ),
            session_id=session.session_id,
            phase=session.phase.value,
        )
    available = [
        a for a in session.expander_ids() if session.budget.can_spend(a, allow_reserve=False)
    ]
    if not available:
        return None

    # Focused WS-4 lemma-level repair/proof rollout when running in lemma_dag mode with failing or ready lemmas.
    if (
        session.derivation_mode == "lemma_dag"
        and session.lemma_graph is not None
        and (session.lemma_graph.failing_lemmas() or session.lemma_graph.ready_lemmas())
        and session.llm.is_live_provider
    ):
        return await _execute_lemma_repair_rollout(session, available)

    # 1. SELECT via UCT
    selected = session.mcts.select_promising_node()
    session.active_node_id = selected.node_id
    author_id = available[session.mcts_rollouts_completed % len(available)]
    author = session.agents[author_id]

    r_idx = session.mcts_rollouts_completed + 1
    pid = f"P-MCTS-{r_idx}"
    nid = f"N-{pid}"

    session._emit(
        "mcts_node_selected",
        {
            "rollout": r_idx,
            "selected_node_id": selected.node_id,
            "selected_uct": selected.uct_score,
            "expander_id": author_id,
        },
    )

    # 2. EXPAND from selected checkpoint's BlackboardSnapshot
    author_live = session.llm.is_live_for_agent(author_id)
    session._move_agent(
        author_id,
        ZoneId.CHALKBOARD,
        f"MCTS Rollout #{r_idx} expanding {selected.node_id}",
        f"Expanding MCTS branch {pid} from checkpoint {selected.node_id} (UCT={selected.uct_score:.2f}).",
    )

    checkpoint_bb = json.dumps(selected.blackboard_snapshot or session._blackboard_dict())
    spec_contract = (
        session.constraint_spec.prompt_contract() if session.constraint_spec is not None else ""
    )
    domain_instr_fn = getattr(session.plugin, "proposal_prompt_instructions", None)
    domain_instructions = str(domain_instr_fn() or "") if callable(domain_instr_fn) else ""
    expansion_prompt = build_mcts_expansion_prompt(
        selected.node_id,
        selected.branch_label,
        checkpoint_bb,
        max_scratchpad_turns=session.max_scratchpad_turns,
        constraint_spec_contract=spec_contract,
        domain_instructions=domain_instructions,
    )
    if author_live:
        fallback_tpl = checkpoint_fallback_template(
            session, selected, default_title=f"MCTS Branch #{r_idx} from {selected.node_id}"
        )
        exp_res = await session._call_agent_with_scratchpad(
            agent_id=author_id,
            agent_role_prompt=f"You are {author.profile.name}, {author.profile.role_title}.",
            phase=session.phase.value,
            generation=session.generation,
            purpose=f"MCTS Rollout #{r_idx} Expansion from {selected.node_id}",
            user_prompt=expansion_prompt,
            fallback_payload=fallback_tpl,
            allow_reserve=False,
        )
        if exp_res.fallback_reason is not None:
            author.status_text = f"MCTS rollout #{r_idx} failed ({exp_res.fallback_reason})"
            session._check_live_llm_breaker(f"MCTS rollout #{r_idx}")
            return None
        data = exp_res.data
    else:
        g2_tpl = session._blueprint["gen2_refined_proposal"]
        variant_titles = [
            g2_tpl["title"],
            f"MCTS Branch #{r_idx}: Non-Perturbative Subleading Worldsheet & Symmetry Refinement",
            f"MCTS Branch #{r_idx}: Asymptotic RG Crossover & Analytical Continuation Bound",
            f"MCTS Branch #{r_idx}: Dual Geometric-Entanglement Saddle Regularization",
        ]
        branch_title = variant_titles[(r_idx - 1) % len(variant_titles)]
        fallback_tpl = dict(g2_tpl)
        fallback_tpl["title"] = branch_title
        data, _ = await session.llm.call_agent_json(
            agent_id=author_id,
            agent_Role_prompt=f"You are {author.profile.name}, {author.profile.role_title}.",
            phase=session.phase.value,
            generation=session.generation,
            purpose=f"MCTS Rollout #{r_idx} Expansion from {selected.node_id}",
            user_prompt=expansion_prompt,
            fallback_payload=fallback_tpl,
            allow_reserve=False,
        )

    child_prop = session._build_proposal_from_data(
        proposal_id=pid,
        author_id=author_id,
        author_name=author.profile.name,
        is_scholar=author.profile.is_scholar,
        data=data,
        tpl=fallback_tpl,
    )
    session.evaluate_safety_gate(
        "formalize_and_verify",
        {
            "generation": session.generation,
            "proposals": [child_prop.model_dump()],
        },
    )

    # 3. VERIFY & SIMULATE (Tri-Prover Suite + Optional Referee Evaluation)
    session._move_agent(
        author_id,
        ZoneId.COMPUTE_LAB,
        f"MCTS Rollout #{r_idx} verifying {pid}",
        f"Running SymPy + Cadabra2 + Lean 4 verification on MCTS branch {pid}.",
    )
    verif = await session._run_verification(
        child_prop.verification.code,
        child_prop.verification.cadabra_code,
        child_prop.verification.lean4_code,
        None,
        0,
        None,
        proposal=child_prop,
    )
    child_prop.verification = session.apply_verification_strength(verif, child_prop.core_ansatz_latex)
    await session._apply_constraint_spec_check(child_prop)
    verif = child_prop.verification
    session.mcts_rollouts_completed += 1

    if verif.status == "VERIFIED":
        referee_id = session.role_agent("referee")
        referee_live = referee_id is not None and session.llm.is_live_for_agent(referee_id)
        default_score = (
            7.5 if referee_live else round(min(9.8, 9.1 + 0.12 * min(r_idx, 4)), 2)
        )
        child_prop.average_score = await _score_verified_branch(
            session,
            child_prop,
            verif,
            default_score=default_score,
            purpose=f"MCTS Rollout #{r_idx} Branch Value Simulation",
            min_remaining=3,
        )
    elif verif.status == "WARNING":
        child_prop.pruned = False
        child_prop.referee_gate_penalty = 1.0
        scored = await _score_verified_branch(
            session,
            child_prop,
            verif,
            default_score=6.5,
            purpose=f"MCTS Rollout #{r_idx} Branch Value Simulation",
            min_remaining=3,
        )
        child_prop.average_score = round(max(0.0, scored - 1.0), 2)
    elif verif.status == "UNAVAILABLE":
        child_prop.pruned = False
        child_prop.referee_gate_penalty = 0.0
        child_prop.average_score = 6.0
    else:
        child_prop.pruned = True
        child_prop.referee_gate_penalty = 3.5
        child_prop.average_score = 2.5

    session.proposals.append(child_prop)
    session._emit("proposal_posted", {"proposal": child_prop.model_dump()})
    session._emit(
        "verification_completed",
        {"proposal_id": child_prop.proposal_id, "verification": verif.model_dump()},
    )

    # 4. CHECKPOINT & BACKPROPAGATE
    bb_now = session._blackboard_dict()
    node = session.mcts.add_child_checkpoint(
        node_id=nid,
        parent_node_id=selected.node_id,
        branch_label=f"{pid}: {child_prop.title[:58]}",
        proposal=child_prop,
        author_id=author_id,
        author_name=author.profile.name,
        blackboard_snapshot=bb_now,
        prior_score=0.88 if author.profile.is_scholar else 0.90,
    )
    reward = session.mcts.score_proposal(child_prop)
    path = session.mcts.backpropagate(nid, reward)
    session._backpropagated_proposals.add(pid)
    session.active_node_id = nid

    best = session.mcts.best_verified_node()
    if best and best.proposal_id:
        session.winning_proposal_id = best.proposal_id

    session._emit(
        "mcts_tree_updated",
        {
            "rollout": r_idx,
            "new_node_id": nid,
            "reward": reward,
            "backprop_path": path,
            "tree": session.mcts.summary_dict(),
        },
    )
    await session._flush_persistence()
    return node


async def fork_from_checkpoint(
    session: DeliberationSession,
    parent_node_id: str,
    branch_directive: str = "",
    author_id: str | None = None,
) -> MCTSNodeCheckpoint:
    """Manually fork a new derivation branch from any persisted checkpoint (sharing quota B)."""
    with bind_session_id(session.session_id):
        async with session._lock:
            if session.safety_blocked:
                from ..contracts import SafetyDecision, SafetyVerdict
                from ..safety import SafetyGateBlockedError

                raise SafetyGateBlockedError(
                    SafetyDecision(
                        verdict=SafetyVerdict.BLOCK,
                        rule_id=session.safety_block_rule_id or "safety_blocked",
                        reason=session.safety_block_reason
                        or "Session already blocked by safety policy gate.",
                    ),
                    session_id=session.session_id,
                    phase=session.phase.value,
                )
            session.evaluate_safety_gate(
                "mcts_fork_intake",
                {
                    "problem": session.problem,
                    "branch_directive": branch_directive,
                    "parent_node_id": parent_node_id,
                    "domain_id": session.plugin.manifest.domain_id,
                },
            )
            if author_id is None:
                author_id = session.role_agent("scholar") or next(iter(session.agents), None)
                if author_id is None:
                    raise KeyError("No active researcher available to author a fork.")
            session.mcts.ensure_root(session.problem, session._blackboard_dict())
            if parent_node_id not in session.mcts.nodes:
                raise KeyError(f"Checkpoint '{parent_node_id}' not found in MCTS tree.")
            if author_id not in session.agents:
                raise KeyError(f"Unknown researcher '{author_id}'.")

            parent = session.mcts.nodes[parent_node_id]
            author = session.agents[author_id]
            allow_res = session.phase == PhaseId.COMPLETED

            try:
                fork_num = sum(1 for n in session.mcts.nodes.values() if n.is_manual_fork) + 1
                pid = f"P-FORK-{fork_num}"
                nid = f"N-FORK-{fork_num}"

                directive_note = (
                    branch_directive.strip() or "Alternative analytical continuation & symmetry test"
                )
                fallback_tpl = checkpoint_fallback_template(
                    session,
                    parent,
                    default_title=f"Forked Branch ({parent_node_id}): {directive_note[:54]}",
                )
                author_live = session.llm.is_live_for_agent(author_id)

                session._move_agent(
                    author_id,
                    ZoneId.CHALKBOARD,
                    f"Forking checkpoint {parent_node_id}",
                    f"Forking new branch {pid} from {parent_node_id}: {directive_note}",
                )

                spec_contract = (
                    session.constraint_spec.prompt_contract()
                    if session.constraint_spec is not None
                    else ""
                )
                domain_instr_fn = getattr(session.plugin, "proposal_prompt_instructions", None)
                domain_instructions = str(domain_instr_fn() or "") if callable(domain_instr_fn) else ""
                fork_prompt = build_mcts_fork_prompt(
                    parent_node_id,
                    json.dumps(parent.blackboard_snapshot),
                    directive_note,
                    max_scratchpad_turns=session.max_scratchpad_turns,
                    constraint_spec_contract=spec_contract,
                    domain_instructions=domain_instructions,
                )
                if author_live:
                    fork_res = await session._call_agent_with_scratchpad(
                        agent_id=author_id,
                        agent_role_prompt=f"You are {author.profile.name}, {author.profile.role_title}.",
                        phase=session.phase.value,
                        generation=session.generation,
                        purpose=f"Manual Checkpoint Fork from {parent_node_id}",
                        user_prompt=fork_prompt,
                        fallback_payload=fallback_tpl,
                        allow_reserve=allow_res,
                    )
                    if fork_res.fallback_reason is not None:
                        from .session import PhaseExecutionError

                        raise PhaseExecutionError(
                            f"Checkpoint fork aborted: live LLM failed ({fork_res.fallback_reason})."
                        )
                    data = fork_res.data
                else:
                    data, _ = await session.llm.call_agent_json(
                        agent_id=author_id,
                        agent_Role_prompt=f"You are {author.profile.name}, {author.profile.role_title}.",
                        phase=session.phase.value,
                        generation=session.generation,
                        purpose=f"Manual Checkpoint Fork from {parent_node_id}",
                        user_prompt=fork_prompt,
                        fallback_payload=fallback_tpl,
                        allow_reserve=allow_res,
                    )

                fork_prop = session._build_proposal_from_data(
                    proposal_id=pid,
                    author_id=author_id,
                    author_name=author.profile.name,
                    is_scholar=author.profile.is_scholar,
                    data=data,
                    tpl=fallback_tpl,
                )
                session.evaluate_safety_gate(
                    "formalize_and_verify",
                    {
                        "generation": session.generation,
                        "proposals": [fork_prop.model_dump()],
                    },
                )

                session._move_agent(
                    author_id,
                    ZoneId.COMPUTE_LAB,
                    f"Verifying forked branch {pid}",
                    f"Executing SymPy + Cadabra2 + Lean 4 verification on forked branch {pid}.",
                )
                verif = await session._run_verification(
                    fork_prop.verification.code,
                    fork_prop.verification.cadabra_code,
                    fork_prop.verification.lean4_code,
                    None,
                    0,
                    None,
                    proposal=fork_prop,
                )
                fork_prop.verification = session.apply_verification_strength(
                    verif, fork_prop.core_ansatz_latex
                )
                await session._apply_constraint_spec_check(fork_prop)
                verif = fork_prop.verification
                if verif.status == "VERIFIED":
                    fork_prop.average_score = await _score_verified_branch(
                        session,
                        fork_prop,
                        verif,
                        default_score=7.5,
                        purpose=f"Manual Fork {pid} Branch Value Simulation",
                    )
                elif verif.status == "WARNING":
                    fork_prop.referee_gate_penalty = 1.0
                    scored = await _score_verified_branch(
                        session,
                        fork_prop,
                        verif,
                        default_score=6.5,
                        purpose=f"Manual Fork {pid} Branch Value Simulation",
                    )
                    fork_prop.average_score = round(max(0.0, scored - 1.0), 2)
                elif verif.status == "UNAVAILABLE":
                    fork_prop.average_score = 6.0
                else:
                    fork_prop.referee_gate_penalty = 3.5
                    fork_prop.average_score = 2.5
                fork_prop.pruned = verif.status == "FAILED"

                session.proposals.append(fork_prop)
                session._emit("proposal_posted", {"proposal": fork_prop.model_dump()})
                session._emit(
                    "verification_completed",
                    {"proposal_id": fork_prop.proposal_id, "verification": verif.model_dump()},
                )

                bb_fork = dict(parent.blackboard_snapshot or session._blackboard_dict())
                bb_fork["fork_directive"] = directive_note

                node = session.mcts.add_child_checkpoint(
                    node_id=nid,
                    parent_node_id=parent_node_id,
                    branch_label=f"⑂ {pid}: {directive_note[:48]}",
                    proposal=fork_prop,
                    author_id=author_id,
                    author_name=author.profile.name,
                    blackboard_snapshot=bb_fork,
                    prior_score=0.90,
                    is_manual_fork=True,
                    fork_directive=directive_note,
                )
                reward = session.mcts.score_proposal(fork_prop)
                path = session.mcts.backpropagate(nid, reward)
                session._backpropagated_proposals.add(pid)
                session.active_node_id = nid

                best = session.mcts.best_verified_node()
                if best and best.proposal_id:
                    session.winning_proposal_id = best.proposal_id

                session._emit(
                    "mcts_branch_forked",
                    {
                        "node": node.model_dump(),
                        "reward": reward,
                        "backprop_path": path,
                        "tree": session.mcts.summary_dict(),
                    },
                )
                return node
            finally:
                await session._flush_persistence()


async def _execute_lemma_repair_rollout(
    session: DeliberationSession,
    available: list[str],
) -> MCTSNodeCheckpoint | None:
    """WS-4: Focused lemma-level MCTS rollout targeting the first failing or ready pending lemma."""
    graph = session.lemma_graph
    if graph is None:
        return None
    candidates = graph.failing_lemmas() or graph.ready_lemmas()
    if not candidates:
        return None

    target_node = candidates[0]
    is_repair = target_node.verification_status == "FAILED"
    lid = target_node.lemma_id
    r_idx = session.mcts_rollouts_completed + 1
    pid = f"P-MCTS-{r_idx}"
    nid = f"N-{pid}"
    author_id = available[session.mcts_rollouts_completed % len(available)]
    author = session.agents[author_id]

    session._move_agent(
        author_id,
        ZoneId.CHALKBOARD,
        f"MCTS Lemma {'Repair' if is_repair else 'Proof'} #{r_idx} targeting {lid}",
        f"{'Repairing failing' if is_repair else 'Proving ready'} lemma {lid} using its bounded dependency context.",
    )
    dep_ctx = graph.build_dependency_context(lid)
    prove_prompt_fn = getattr(session.plugin, "build_lemma_prove_prompt", None)
    verify_node_fn = getattr(session.plugin, "verify_lemma_node_async", None)
    if not callable(prove_prompt_fn) or not callable(verify_node_fn):
        return None
    base_prompt = prove_prompt_fn(
        session.problem,
        target_node,
        dep_ctx,
        max_scratchpad_turns=session.max_scratchpad_turns,
    )
    if is_repair:
        prompt = (
            f"{base_prompt}\n\n"
            f"Prior failed lemma attempt:\nCode:\n{target_node.sympy_code}\nError:\n{target_node.stderr}\n"
            "Return JSON: {latex, sympy_code, explanation}."
        )
    else:
        prompt = f"{base_prompt}\n\nReturn JSON: {{latex, sympy_code, explanation}}."
    res = await session._call_agent_with_scratchpad(
        agent_id=author_id,
        agent_role_prompt=f"You are {author.profile.name}, {author.profile.role_title}.",
        phase=session.phase.value,
        generation=session.generation,
        purpose=f"MCTS Lemma Repair #{r_idx} ({lid})",
        user_prompt=prompt,
        fallback_payload={},
        allow_reserve=False,
        json_schema=LEMMA_PROOF_JSON_SCHEMA,
        scratchpad_json_schema=LEMMA_PROOF_WITH_SCRATCHPAD_JSON_SCHEMA,
        schema_name="vpi_lemma_proof",
    )
    if res.fallback_reason is not None or not isinstance(res.data, dict):
        session._check_live_llm_breaker(f"MCTS lemma repair {lid}")
        return None

    target_node.author_id = author_id
    if res.data.get("latex"):
        target_node.latex = str(res.data["latex"])
    if res.data.get("sympy_code"):
        target_node.sympy_code = str(res.data["sympy_code"])

    session.evaluate_safety_gate(
        "formalize_and_verify",
        {
            "generation": session.generation,
            "lemma_id": lid,
            "sympy_code": target_node.sympy_code,
            "latex": target_node.latex,
        },
    )

    await verify_node_fn(
        graph, lid, timeout_seconds=session.verification_timeout_seconds
    )
    session._emit(
        "lemma_verified",
        {"lemma": target_node.model_dump(), "lemma_graph": graph.model_dump()},
    )

    from ..schemas import DerivationStep, Proposal

    order = graph.topological_order()
    verified_nodes = [
        graph.nodes[k] for k in order if graph.nodes[k].verification_status == "VERIFIED"
    ]
    unverified_ids = [
        k for k in order if graph.nodes[k].verification_status != "VERIFIED"
    ]
    all_verified = (
        target_node.verification_status == "VERIFIED"
        and bool(order)
        and not unverified_ids
    )
    core_ansatz_latex = verified_nodes[-1].latex if verified_nodes else target_node.latex
    if all_verified:
        composed_code = graph.compose_final_proposal_code(require_all_verified=True)
        session.evaluate_safety_gate(
            "formalize_and_verify",
            {
                "generation": session.generation,
                "lemma_id": lid,
                "composed_code": composed_code,
                "latex": core_ansatz_latex,
            },
        )
        verif = await session._run_verification(composed_code, "", "", None, 0, None)
        verif = session.apply_verification_strength(verif, core_ansatz_latex)
    else:
        verif = VerificationArtifact(
            code="",
            status=(
                "UNAVAILABLE"
                if target_node.verification_status == "UNAVAILABLE"
                else "FAILED"
            ),
            trust_level="UNVERIFIED",
            stderr=(
                target_node.stderr
                or f"Incomplete lemma DAG: unverified lemmas remain ({', '.join(unverified_ids)})."
            ),
        )

    steps = [
        DerivationStep(
            step_number=i,
            statement=f"[{n.lemma_id}] {n.title}: {n.statement}",
            latex=n.latex or n.statement,
        )
        for i, n in enumerate(verified_nodes or [target_node], start=1)
    ]
    child_prop = Proposal(
        proposal_id=pid,
        title=(
            f"MCTS Lemma-Repaired DAG ({lid} rescued)"
            if target_node.verification_status == "VERIFIED"
            else f"MCTS Lemma-Repair Attempt ({lid} incomplete)"
        ),
        author_id=author_id,
        author_name=author.profile.name,
        is_wildcard_scholar=author.profile.is_scholar,
        generation=session.generation,
        methodology_track="lemma_dag",
        physical_regime=graph.conventions.units or "Verified Lemma DAG",
        assumptions=[f"{k}: {v}" for k, v in graph.conventions.conventions.items()],
        core_ansatz_latex=core_ansatz_latex,
        steps=steps,
        limiting_cases=[n.title for n in verified_nodes],
        falsifiable_prediction=(verified_nodes[-1].statement if verified_nodes else target_node.statement),
        verification=verif,
    )
    if child_prop.verification.status in ("VERIFIED", "WARNING"):
        await session._apply_constraint_spec_check(child_prop)
    verif = child_prop.verification
    child_prop.pruned = verif.status == "FAILED"
    if verif.status == "VERIFIED":
        child_prop.average_score = await _score_verified_branch(
            session,
            child_prop,
            verif,
            default_score=8.8,
            purpose=f"MCTS Lemma Repair #{r_idx} Scoring",
            min_remaining=1,
        )
    elif verif.status == "WARNING":
        child_prop.referee_gate_penalty = 1.0
        scored = await _score_verified_branch(
            session,
            child_prop,
            verif,
            default_score=7.0,
            purpose=f"MCTS Lemma Repair #{r_idx} Scoring",
            min_remaining=1,
        )
        child_prop.average_score = round(max(0.0, scored - 1.0), 2)
    elif verif.status == "UNAVAILABLE":
        child_prop.average_score = 6.0
    else:
        child_prop.referee_gate_penalty = 3.5
        child_prop.average_score = 2.5

    session.proposals.append(child_prop)
    session.mcts_rollouts_completed += 1
    parent_nid = "N-P-DAG-1" if "N-P-DAG-1" in session.mcts.nodes else "root"
    node = session.mcts.add_child_checkpoint(
        node_id=nid,
        parent_node_id=parent_nid,
        branch_label=f"{pid}: Rescued {lid}",
        proposal=child_prop,
        author_id=author_id,
        author_name=author.profile.name,
        blackboard_snapshot=session._blackboard_dict(),
        prior_score=0.92,
    )
    reward = session.mcts.score_proposal(child_prop)
    path = session.mcts.backpropagate(nid, reward)
    session._backpropagated_proposals.add(pid)
    session.active_node_id = nid
    best = session.mcts.best_verified_node()
    if best and best.proposal_id:
        session.winning_proposal_id = best.proposal_id

    session._emit("proposal_posted", {"proposal": child_prop.model_dump()})
    session._emit(
        "mcts_tree_updated",
        {
            "rollout": r_idx,
            "new_node_id": nid,
            "reward": reward,
            "backprop_path": path,
            "tree": session.mcts.summary_dict(),
        },
    )
    await session._flush_persistence()
    return node
