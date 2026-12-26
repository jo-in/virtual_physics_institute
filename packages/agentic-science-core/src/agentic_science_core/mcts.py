"""Domain-agnostic UCT / PUCT Monte Carlo Tree Search (MCTS) over Derivation Checkpoints."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from .schemas import MCTSNodeCheckpoint, Proposal, VerificationStatus

RewardScorer = Callable[[Proposal], float]


def compute_proposal_reward(proposal: Proposal) -> float:
    """Domain-agnostic baseline reward mapping spec pass rate, trust provenance, and rubric into [0, 1]."""
    if proposal.verification.status == "FAILED":
        return 0.12
    if proposal.verification.status == "UNAVAILABLE":
        base = (proposal.average_score / 10.0) if proposal.average_score > 0 else 0.50
        return round(min(1.0, max(0.0, base)), 4)

    rubric_base = (proposal.average_score / 10.0) if proposal.average_score > 0 else 0.80
    if (
        proposal.verification.spec_checks_total > 0
        and proposal.verification.spec_pass_rate is not None
    ):
        base = (0.65 * proposal.verification.spec_pass_rate) + (0.35 * rubric_base)
    else:
        base = rubric_base

    if proposal.verification.status == "WARNING":
        return round(min(1.0, max(0.15, base - 0.10)), 4)

    bonus = 0.0
    if proposal.generation >= 2:
        bonus += 0.03
    if proposal.verification.trust_level == "SPEC_VERIFIED":
        bonus += 0.09
    elif proposal.verification.trust_level == "TRIANGULATED_VERIFIED":
        bonus += 0.07
    elif proposal.verification.trust_level == "ADVERSARIALLY_VERIFIED":
        bonus += 0.04
    elif proposal.verification.trust_level == "SELF_VERIFIED_WEAK":
        return round(min(1.0, max(0.20, base + bonus - 0.06)), 4)

    return round(min(1.0, max(0.0, base + bonus)), 4)


class MCTSDerivationTree:
    """Manages hierarchical derivation checkpoints, UCT selection, expansion, and backpropagation.

    The tree does no I/O: every mutated node is recorded as dirty and the owner persists them in a
    batch via `drain_dirty()` (so a backpropagation touching many nodes costs one transaction).
    """

    def __init__(
        self,
        session_id: str,
        exploration_c: float = 1.14,
        reward_scorer: RewardScorer | None = None,
    ) -> None:
        self.session_id = session_id
        self.exploration_c = exploration_c
        self._reward_scorer: RewardScorer = reward_scorer or compute_proposal_reward
        self.nodes: dict[str, MCTSNodeCheckpoint] = {}
        self._dirty: dict[str, MCTSNodeCheckpoint] = {}

    def score_proposal(self, proposal: Proposal) -> float:
        """Compute reward in [0, 1] for `proposal` using the configured domain reward scorer."""
        return self._reward_scorer(proposal)

    def drain_dirty(self) -> list[MCTSNodeCheckpoint]:
        """Return (and forget) the nodes changed since the last drain."""
        dirty = list(self._dirty.values())
        self._dirty.clear()
        return dirty

    def ensure_root(self, problem: str, blackboard_snapshot: dict[str, Any]) -> MCTSNodeCheckpoint:
        if "root" in self.nodes:
            root = self.nodes["root"]
            root.blackboard_snapshot = blackboard_snapshot
            self._mark_dirty(root)
            return root

        root = MCTSNodeCheckpoint(
            node_id="root",
            session_id=self.session_id,
            parent_node_id=None,
            branch_label=f"Root: {problem[:72]}",
            depth=0,
            visits=1,
            total_value=0.5,
            mean_value=0.5,
            prior_score=1.0,
            uct_score=0.5,
            verification_status="VERIFIED",
            blackboard_snapshot=blackboard_snapshot,
        )
        self.nodes["root"] = root
        self._mark_dirty(root)
        return root

    def restore_nodes(self, saved_nodes: list[MCTSNodeCheckpoint]) -> None:
        self.nodes = {n.node_id: n for n in saved_nodes}
        self.recompute_all_uct()

    def add_child_checkpoint(
        self,
        *,
        node_id: str,
        parent_node_id: str,
        branch_label: str,
        proposal: Proposal | None,
        author_id: str | None,
        author_name: str,
        blackboard_snapshot: dict[str, Any],
        prior_score: float = 0.75,
        is_manual_fork: bool = False,
        fork_directive: str = "",
        reward_scorer: RewardScorer | None = None,
    ) -> MCTSNodeCheckpoint:
        if parent_node_id not in self.nodes:
            raise KeyError(f"Unknown parent MCTS checkpoint '{parent_node_id}'.")
        parent = self.nodes[parent_node_id]

        verif_status: VerificationStatus = (
            proposal.verification.status if proposal is not None else "PENDING"
        )
        pruned_flag = bool(proposal.pruned) if proposal is not None else False

        if node_id == parent_node_id:
            raise ValueError(f"MCTS self-loop rejected: node_id == parent_node_id ({node_id!r})")
        anc_seen: set[str] = set()
        anc_id: str | None = parent_node_id
        while anc_id is not None and anc_id in self.nodes and anc_id not in anc_seen:
            if anc_id == node_id:
                raise ValueError(
                    f"MCTS cycle rejected: {node_id!r} is an ancestor of {parent_node_id!r}"
                )
            anc_seen.add(anc_id)
            anc_id = self.nodes[anc_id].parent_node_id

        scorer = reward_scorer or self._reward_scorer
        node = MCTSNodeCheckpoint(
            node_id=node_id,
            session_id=self.session_id,
            parent_node_id=parent_node_id,
            branch_label=branch_label,
            proposal_id=proposal.proposal_id if proposal is not None else None,
            author_id=author_id,
            author_name=author_name,
            depth=parent.depth + 1,
            visits=0,
            total_value=0.0,
            mean_value=0.0,
            intrinsic_value=(scorer(proposal) if proposal is not None else None),
            prior_score=prior_score,
            verification_status=verif_status,
            pruned=pruned_flag,
            is_manual_fork=is_manual_fork,
            fork_directive=fork_directive,
            blackboard_snapshot=blackboard_snapshot,
            proposal_snapshot=proposal.model_dump() if proposal is not None else None,
        )
        self.nodes[node_id] = node
        if node_id not in parent.children_ids:
            parent.children_ids.append(node_id)

        self.recompute_all_uct()
        self._mark_dirty(parent)
        self._mark_dirty(node)
        return node

    def update_node_from_proposal(
        self,
        node_id: str,
        proposal: Proposal,
        blackboard_snapshot: dict[str, Any],
        *,
        reward_scorer: RewardScorer | None = None,
    ) -> MCTSNodeCheckpoint:
        scorer = reward_scorer or self._reward_scorer
        node = self.nodes[node_id]
        node.verification_status = proposal.verification.status
        node.pruned = proposal.pruned
        node.intrinsic_value = scorer(proposal)
        node.blackboard_snapshot = blackboard_snapshot
        node.proposal_snapshot = proposal.model_dump()
        self.recompute_all_uct()
        self._mark_dirty(node)
        return node

    def compute_uct_for_node(self, node: MCTSNodeCheckpoint) -> float:
        if node.parent_node_id is None or node.parent_node_id not in self.nodes:
            return round(node.mean_value, 4)
        if node.pruned:
            return -1.0

        parent = self.nodes[node.parent_node_id]
        q_val = node.mean_value if node.visits > 0 else node.prior_score
        explore = (
            self.exploration_c
            * node.prior_score
            * math.sqrt(math.log(max(1, parent.visits) + 1.0) / (node.visits + 1.0))
        )
        return round(q_val + explore, 4)

    def recompute_all_uct(self) -> None:
        for node in self.nodes.values():
            node.uct_score = self.compute_uct_for_node(node)

    def select_promising_node(self, max_depth: int = 5) -> MCTSNodeCheckpoint:
        """Traverse from root via UCT to select the highest-potential non-pruned leaf for rollout expansion."""
        if "root" not in self.nodes:
            raise RuntimeError("MCTS root node not initialized.")

        self.recompute_all_uct()
        curr = self.nodes["root"]

        while curr.children_ids and curr.depth < max_depth:
            viable_children = [
                self.nodes[cid]
                for cid in curr.children_ids
                if cid in self.nodes and not self.nodes[cid].pruned
            ]
            if not viable_children:
                break

            # Prefer unvisited viable children first by prior_score
            unvisited = [c for c in viable_children if c.visits == 0]
            if unvisited:
                unvisited.sort(key=lambda c: c.prior_score, reverse=True)
                return unvisited[0]

            # Progressive widening: allow widening visited non-root nodes before always descending.
            if curr.node_id != "root" and curr.visits > 0:
                max_children = max(1, int(math.ceil(curr.visits**0.5)))
                if len(viable_children) < max_children:
                    return curr

            viable_children.sort(key=lambda c: (c.uct_score, c.mean_value), reverse=True)
            curr = viable_children[0]

        return curr

    def backpropagate(self, node_id: str, reward: float) -> list[str]:
        """Propagate rollout reward from `node_id` up to `root` and persist updated checkpoints."""
        visited_path: list[str] = []
        seen: set[str] = set()
        curr_id: str | None = node_id

        while curr_id is not None and curr_id in self.nodes and curr_id not in seen:
            seen.add(curr_id)
            node = self.nodes[curr_id]
            node.visits += 1
            node.total_value = round(node.total_value + reward, 4)
            node.mean_value = round(node.total_value / node.visits, 4)
            visited_path.append(curr_id)
            curr_id = node.parent_node_id

        self.recompute_all_uct()
        for nid in visited_path:
            self._mark_dirty(self.nodes[nid])
        # Also persist sibling UCT updates whose parent visit count changed
        for node in self.nodes.values():
            if node.parent_node_id in visited_path and node.node_id not in visited_path:
                self._mark_dirty(node)

        return visited_path

    def best_verified_node(self) -> MCTSNodeCheckpoint | None:
        """Select highest-value verified derivation node across the entire MCTS tree."""
        candidates = [
            n
            for n in self.nodes.values()
            if n.node_id != "root"
            and not n.pruned
            and n.verification_status == "VERIFIED"
            and n.proposal_id is not None
        ]
        if not candidates:
            return None
        candidates.sort(
            key=lambda n: (
                n.intrinsic_value if n.intrinsic_value is not None else n.mean_value,
                n.mean_value,
                n.visits,
                n.depth,
            ),
            reverse=True,
        )
        return candidates[0]

    def summary_dict(self) -> dict[str, Any]:
        best = self.best_verified_node()
        ordered = sorted(self.nodes.values(), key=lambda n: (n.depth, n.created_at))
        return {
            "exploration_c": self.exploration_c,
            "total_nodes": len(self.nodes),
            "best_node_id": best.node_id if best else None,
            "best_proposal_id": best.proposal_id if best else None,
            "nodes": [n.model_dump() for n in ordered],
        }

    def _mark_dirty(self, node: MCTSNodeCheckpoint) -> None:
        self._dirty[node.node_id] = node
