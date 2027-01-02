"""Verifier-guided Beam Search and Sequential Halving (Successive Elimination) runners."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from ..mcts import RewardScorer, compute_proposal_reward
from ..schemas import ZoneId
from .mcts_runner import _score_verified_branch, checkpoint_fallback_template
from .phases import has_eligible_phase4_voters
from .prompts import build_beam_expansion_prompt, build_halving_refinement_prompt

if TYPE_CHECKING:
    from ..schemas import Proposal
    from .session import DeliberationSession

_STATUS_RANK: dict[str, int] = {
    "VERIFIED": 3,
    "WARNING": 2,
    "UNAVAILABLE": 1,
    "PENDING": 1,
    "FAILED": 0,
}


def _proposal_search_rank(
    prop: Proposal,
    reward_scorer: RewardScorer = compute_proposal_reward,
) -> tuple[int, float, float, float]:
    """Best-first ordering: verification status, frozen spec pass rate, rubric score, then reward."""
    spec_score = (
        prop.verification.spec_pass_rate
        if (
            prop.verification.spec_checks_total > 0
            and prop.verification.spec_pass_rate is not None
        )
        else 1.0
    )
    return (
        _STATUS_RANK.get(prop.verification.status, 0),
        spec_score,
        prop.average_score,
        reward_scorer(prop),
    )


def _prune_proposal_and_node(session: DeliberationSession, prop: Proposal) -> None:
    """Mark a proposal and its corresponding checkpoint node as pruned."""
    prop.pruned = True
    nid = f"N-{prop.proposal_id}"
    node = session.mcts.nodes.get(nid)
    if node is not None and not node.pruned:
        node.pruned = True
        node.uct_score = -1.0
        session.mcts._mark_dirty(node)
        session.mcts.recompute_all_uct()


async def _expand_and_verify_candidate(
    session: DeliberationSession,
    *,
    parent_prop: Proposal,
    child_pid: str,
    author_id: str,
    prompt: str,
    fallback_title: str,
    purpose: str,
    move_summary: str,
    move_speech: str,
    prior_score: float,
    default_verified_score: float,
) -> Proposal | None:
    """Generate, verify, score, and checkpoint a child proposal from `parent_prop`."""
    author = session.agents[author_id]
    author_live = session.llm.is_live_for_agent(author_id)
    session._move_agent(author_id, ZoneId.CHALKBOARD, move_summary, move_speech)

    parent_nid = (
        f"N-{parent_prop.proposal_id}"
        if f"N-{parent_prop.proposal_id}" in session.mcts.nodes
        else "root"
    )
    parent_node = session.mcts.nodes.get(parent_nid)

    if author_live:
        fallback_tpl = checkpoint_fallback_template(
            session, parent_node, default_title=fallback_title
        )
        res = await session._call_agent_with_scratchpad(
            agent_id=author_id,
            agent_role_prompt=f"You are {author.profile.name}, {author.profile.role_title}.",
            phase=session.phase.value,
            generation=session.generation,
            purpose=purpose,
            user_prompt=prompt,
            fallback_payload=fallback_tpl,
            allow_reserve=False,
        )
        if res.fallback_reason is not None:
            author.status_text = f"{purpose} failed ({res.fallback_reason})"
            session._check_live_llm_breaker(purpose)
            return None
        data = res.data
    else:
        g2_tpl = session._blueprint["gen2_refined_proposal"]
        fallback_tpl = dict(g2_tpl)
        fallback_tpl["title"] = fallback_title
        data, _ = await session.llm.call_agent_json(
            agent_id=author_id,
            agent_Role_prompt=f"You are {author.profile.name}, {author.profile.role_title}.",
            phase=session.phase.value,
            generation=session.generation,
            purpose=purpose,
            user_prompt=prompt,
            fallback_payload=fallback_tpl,
            allow_reserve=False,
        )

    child_prop = session._build_proposal_from_data(
        proposal_id=child_pid,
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

    session._move_agent(
        author_id,
        ZoneId.COMPUTE_LAB,
        f"Verifying {child_pid}",
        f"Running SymPy + Cadabra2 + Lean 4 verification on {child_pid}.",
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

    if verif.status == "VERIFIED":
        child_prop.average_score = await _score_verified_branch(
            session,
            child_prop,
            verif,
            default_score=default_verified_score,
            purpose=f"{purpose} Scoring",
            min_remaining=2,
        )
    elif verif.status == "WARNING":
        child_prop.pruned = False
        child_prop.referee_gate_penalty = 1.0
        scored = await _score_verified_branch(
            session,
            child_prop,
            verif,
            default_score=max(6.0, default_verified_score - 1.0),
            purpose=f"{purpose} Scoring",
            min_remaining=2,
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

    child_nid = f"N-{child_pid}"
    bb_now = session._blackboard_dict()
    session.mcts.add_child_checkpoint(
        node_id=child_nid,
        parent_node_id=parent_nid,
        branch_label=f"{child_pid}: {child_prop.title[:58]}",
        proposal=child_prop,
        author_id=author_id,
        author_name=author.profile.name,
        blackboard_snapshot=bb_now,
        prior_score=prior_score,
    )
    reward = session.mcts.score_proposal(child_prop)
    session.mcts.backpropagate(child_nid, reward)
    session._backpropagated_proposals.add(child_pid)
    session.active_node_id = child_nid
    session._emit(
        "mcts_tree_updated",
        {
            "new_node_id": child_nid,
            "reward": reward,
            "tree": session.mcts.summary_dict(),
        },
    )
    return child_prop


def _allocate_unique_proposal_id(session: DeliberationSession, base_pid: str) -> str:
    """Return a proposal ID not already used by `session.proposals` or `session.mcts.nodes`."""
    existing_pids = {p.proposal_id for p in session.proposals}
    candidate = base_pid
    suffix = 2
    while candidate in existing_pids or f"N-{candidate}" in session.mcts.nodes:
        candidate = f"{base_pid}-r{suffix}"
        suffix += 1
    return candidate


async def run_beam_search_batch(session: DeliberationSession) -> None:
    """Verifier-guided Beam Search: maintain top-k verified branches across depths."""
    beam_width = max(1, min(6, session.beam_width))
    beam_depths = max(1, session.max_generations - 1)

    contenders = [
        p for p in session.proposals if not p.pruned and p.verification.status != "FAILED"
    ]
    contenders.sort(key=lambda p: _proposal_search_rank(p, session.mcts.score_proposal), reverse=True)
    active_beam = contenders[:beam_width]
    if len(contenders) > beam_width:
        for dropped in contenders[beam_width:]:
            _prune_proposal_and_node(session, dropped)

    created_total = 0
    for depth_idx in range(1, beam_depths + 1):
        if not active_beam:
            break
        if session.generation < session.max_generations:
            session.generation += 1

        session._emit(
            "beam_search_step",
            {
                "depth": depth_idx,
                "beam_width": beam_width,
                "beam_proposal_ids": [p.proposal_id for p in active_beam],
                "generation": session.generation,
            },
        )

        new_children: list[Proposal] = []
        for slot_idx, parent_prop in enumerate(active_beam, start=1):
            available = [
                a for a in session.expander_ids() if session.budget.can_spend(a, allow_reserve=False)
            ]
            if not available:
                break
            author_id = available[(slot_idx - 1) % len(available)]
            pid = _allocate_unique_proposal_id(session, f"P-BEAM-D{depth_idx}-{slot_idx}")
            parent_nid = f"N-{parent_prop.proposal_id}"
            parent_node = session.mcts.nodes.get(parent_nid)
            bb_json = json.dumps(
                (parent_node.blackboard_snapshot if parent_node else None)
                or session._blackboard_dict()
            )
            sibling_summaries = [
                f"{sib.proposal_id}: {sib.title[:60]}"
                for sib in active_beam
                if sib.proposal_id != parent_prop.proposal_id
            ]
            spec_contract = (
                session.constraint_spec.prompt_contract()
                if session.constraint_spec is not None
                else ""
            )
            domain_instr_fn = getattr(session.plugin, "proposal_prompt_instructions", None)
            domain_instructions = str(domain_instr_fn() or "") if callable(domain_instr_fn) else ""
            prompt = build_beam_expansion_prompt(
                parent_prop.proposal_id,
                parent_prop.title,
                depth_idx,
                beam_width,
                bb_json,
                sibling_summaries,
                max_scratchpad_turns=session.max_scratchpad_turns,
                constraint_spec_contract=spec_contract,
                domain_instructions=domain_instructions,
            )
            referee_id = session.role_agent("referee")
            referee_live = referee_id is not None and session.llm.is_live_for_agent(referee_id)
            default_score = 7.6 if referee_live else round(min(9.8, 9.0 + 0.15 * depth_idx), 2)

            child = await _expand_and_verify_candidate(
                session,
                parent_prop=parent_prop,
                child_pid=pid,
                author_id=author_id,
                prompt=prompt,
                fallback_title=f"Beam D{depth_idx}#{slot_idx}: {parent_prop.title[:48]}",
                purpose=f"Beam Search Depth {depth_idx} Branch {pid}",
                move_summary=f"Beam D{depth_idx} expanding {parent_prop.proposal_id}",
                move_speech=f"Refining beam branch {pid} from {parent_prop.proposal_id}.",
                prior_score=0.90,
                default_verified_score=default_score,
            )
            if child is not None:
                created_total += 1
                new_children.append(child)
            await session._pause()

        frontier = [
            p
            for p in (*active_beam, *new_children)
            if not p.pruned and p.verification.status != "FAILED"
        ]
        frontier.sort(key=lambda p: _proposal_search_rank(p, session.mcts.score_proposal), reverse=True)
        next_beam = frontier[:beam_width]
        dropped_beam = frontier[beam_width:]
        for dropped in dropped_beam:
            _prune_proposal_and_node(session, dropped)

        session._emit(
            "beam_pruned",
            {
                "depth": depth_idx,
                "beam_width": beam_width,
                "kept_ids": [p.proposal_id for p in next_beam],
                "pruned_ids": [p.proposal_id for p in dropped_beam],
            },
        )
        session._emit("mcts_tree_updated", {"tree": session.mcts.summary_dict()})
        active_beam = next_beam

    if active_beam:
        session.winning_proposal_id = active_beam[0].proposal_id
    else:
        best = session.mcts.best_verified_node()
        if best and best.proposal_id:
            session.winning_proposal_id = best.proposal_id

    if (
        session.llm.is_live_provider
        and created_total > 0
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
    await session._flush_persistence()


async def run_sequential_halving_batch(session: DeliberationSession) -> None:
    """Sequential Halving (Successive Elimination): escalate fidelity and halve contenders each round."""
    slots = [
        p for p in session.proposals if not p.pruned and p.verification.status != "FAILED"
    ]
    slots.sort(key=lambda p: _proposal_search_rank(p, session.mcts.score_proposal), reverse=True)

    round_num = 0
    created_total = 0
    while len(slots) > 1:
        round_num += 1
        if round_num == 1 and session.generation < session.max_generations:
            session.generation += 1

        keep = max(1, len(slots) // 2)
        fidelity = "sympy_dimensional_stress" if round_num == 1 else "deep_tri_prover_refinement"

        representatives: list[Proposal] = []
        replaced_contenders: list[Proposal] = []
        for idx, contender in enumerate(slots, start=1):
            available = [
                a for a in session.expander_ids() if session.budget.can_spend(a, allow_reserve=False)
            ]
            if not available:
                # Tight budget fallback: score contender directly if referee can spend, else keep rank.
                contender.average_score = await _score_verified_branch(
                    session,
                    contender,
                    contender.verification,
                    default_score=contender.average_score or 8.0,
                    purpose=f"Sequential Halving R{round_num} Scoring",
                    min_remaining=1,
                )
                representatives.append(contender)
                continue

            author_id = available[(idx - 1) % len(available)]
            pid = _allocate_unique_proposal_id(session, f"P-SH-R{round_num}-{idx}")
            parent_nid = f"N-{contender.proposal_id}"
            parent_node = session.mcts.nodes.get(parent_nid)
            bb_json = json.dumps(
                (parent_node.blackboard_snapshot if parent_node else None)
                or session._blackboard_dict()
            )
            spec_contract = (
                session.constraint_spec.prompt_contract()
                if session.constraint_spec is not None
                else ""
            )
            domain_instr_fn = getattr(session.plugin, "proposal_prompt_instructions", None)
            domain_instructions = str(domain_instr_fn() or "") if callable(domain_instr_fn) else ""
            prompt = build_halving_refinement_prompt(
                contender.proposal_id,
                contender.title,
                round_num,
                keep,
                bb_json,
                max_scratchpad_turns=session.max_scratchpad_turns,
                constraint_spec_contract=spec_contract,
                domain_instructions=domain_instructions,
            )
            referee_id = session.role_agent("referee")
            referee_live = referee_id is not None and session.llm.is_live_for_agent(referee_id)
            default_score = 7.7 if referee_live else round(min(9.8, 9.1 + 0.15 * round_num), 2)

            child = await _expand_and_verify_candidate(
                session,
                parent_prop=contender,
                child_pid=pid,
                author_id=author_id,
                prompt=prompt,
                fallback_title=f"Halving R{round_num}#{idx}: {contender.title[:48]}",
                purpose=f"Sequential Halving Round {round_num} Refinement {pid}",
                move_summary=f"Halving R{round_num} testing {contender.proposal_id}",
                move_speech=f"Stress-testing {contender.proposal_id} in Sequential Halving round {round_num}.",
                prior_score=0.90,
                default_verified_score=default_score,
            )
            if child is not None:
                created_total += 1
            if (
                child is not None
                and not child.pruned
                and child.verification.status != "FAILED"
                and _proposal_search_rank(child, session.mcts.score_proposal)
                >= _proposal_search_rank(contender, session.mcts.score_proposal)
            ):
                representatives.append(child)
                replaced_contenders.append(contender)
            else:
                if child is not None and not child.pruned:
                    _prune_proposal_and_node(session, child)
                representatives.append(contender)
            await session._pause()

        ranked = sorted(
            representatives,
            key=lambda p: _proposal_search_rank(p, session.mcts.score_proposal),
            reverse=True,
        )
        survivors = ranked[:keep]
        survivor_ids = {p.proposal_id for p in survivors}
        eliminated = ranked[keep:]
        for elim in eliminated:
            _prune_proposal_and_node(session, elim)
        for old in replaced_contenders:
            if old.proposal_id not in survivor_ids:
                _prune_proposal_and_node(session, old)

        session._emit(
            "halving_round_completed",
            {
                "round": round_num,
                "fidelity": fidelity,
                "input_count": len(ranked),
                "survivor_ids": [p.proposal_id for p in survivors],
                "eliminated_ids": [p.proposal_id for p in eliminated],
            },
        )
        session._emit("mcts_tree_updated", {"tree": session.mcts.summary_dict()})

        if survivors:
            session.winning_proposal_id = survivors[0].proposal_id
        slots = survivors

    if len(slots) == 1 and round_num == 0:
        session.winning_proposal_id = slots[0].proposal_id
        session._emit(
            "halving_round_completed",
            {
                "round": 1,
                "fidelity": "sympy_dimensional_stress",
                "input_count": 1,
                "survivor_ids": [slots[0].proposal_id],
                "eliminated_ids": [],
            },
        )

    if (
        session.llm.is_live_provider
        and created_total > 0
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
    await session._flush_persistence()
