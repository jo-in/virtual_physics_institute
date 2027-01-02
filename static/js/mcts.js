/* MCTS tree renderer, preview tile, rollout requests, and manual checkpoint branch forking. */

import { formatVerificationStatus } from "./chalkboard.js";
import { escapeHtml, state, updateRecoveryControls } from "./state.js";

export function setMctsControlsEnabled(enabled) {
  ["mcts-rollout-btn", "fork-parent-select", "fork-author-select", "fork-directive-input", "fork-branch-btn"].forEach(
    (id) => {
      const el = document.getElementById(id);
      if (el) el.disabled = !enabled;
    }
  );
}

export function renderMctsPreview() {
  const el = document.getElementById("preview-mcts");
  if (!el) return;
  const nodes = state.mctsTree?.nodes || [];
  const forks = nodes.filter((n) => n.is_manual_fork).length;
  const best = nodes.find((n) => n.node_id === state.mctsTree?.best_node_id);
  el.innerHTML = `
    <div class="preview-row">
      <span class="badge">${nodes.length} ${nodes.length === 1 ? "checkpoint" : "checkpoints"}</span>
      ${best ? `<span class="status-pill status-VERIFIED">best Q ${best.mean_value.toFixed(2)}</span>` : ""}
      ${forks ? `<span class="badge badge-scholar">⑂ ${forks} ${forks === 1 ? "fork" : "forks"}</span>` : ""}
    </div>
    <div class="subtitle">${best ? `Leading: ${escapeHtml(best.node_id)}` : "Tree initializes in Phase 1"}</div>
  `;
}

const DEFAULT_FORK_PARENT_HTML = '<option value="root">Parent: root</option>';
const DEFAULT_MCTS_EMPTY_HTML =
  '<div class="empty-state"><h3>MCTS Derivation Tree Standing By</h3>' +
  "<p>Nodes appear as proposals are formalized, verified, and expanded via UCT rollouts.</p></div>";

export function renderMctsTree() {
  const tree = state.mctsTree || { nodes: [], best_node_id: null };
  const nodes = tree.nodes || [];

  const parentSel = document.getElementById("fork-parent-select");
  if (parentSel) {
    if (!nodes.length) {
      parentSel.innerHTML = DEFAULT_FORK_PARENT_HTML;
    } else {
      const prev = parentSel.value;
      parentSel.innerHTML = nodes
        .filter((n) => !n.pruned)
        .map(
          (n) =>
            `<option value="${escapeHtml(n.node_id)}">${escapeHtml(n.node_id)} (d=${n.depth}, Q=${n.mean_value.toFixed(
              2
            )})</option>`
        )
        .join("");
      if ([...parentSel.options].some((o) => o.value === prev)) {
        parentSel.value = prev;
      }
    }
  }

  const authorSel = document.getElementById("fork-author-select");
  const authors = Object.values(state.agents || {}).filter((ag) => ag.profile.role !== "referee");
  if (authorSel && authors.length) {
    const prevAuthor = authorSel.value;
    authorSel.innerHTML =
      '<option value="">Auto (wildcard scholar)</option>' +
      authors
        .map((ag) => `<option value="${escapeHtml(ag.profile.agent_id)}">${escapeHtml(ag.profile.name)}</option>`)
        .join("");
    if ([...authorSel.options].some((o) => o.value === prevAuthor)) {
      authorSel.value = prevAuthor;
    }
  }

  const container = document.getElementById("mcts-tree-container");
  if (!container) return;
  if (!nodes.length) {
    container.innerHTML = DEFAULT_MCTS_EMPTY_HTML;
    return;
  }

  container.innerHTML = nodes
    .map((n) => {
      const indentPx = Math.min(120, n.depth * 24);
      const isBest = tree.best_node_id && n.node_id === tree.best_node_id;
      return `
      <div class="mcts-node-card ${isBest ? "best-node" : ""} ${n.is_manual_fork ? "fork-node" : ""}" style="margin-left:${indentPx}px;">
        <div>
          <div style="font-size:13px;">
            <strong>[${escapeHtml(n.node_id)}]</strong> ${escapeHtml(n.branch_label)}
            ${isBest ? '<span class="badge" style="color:var(--verified)">🏆 Best MCTS Branch</span>' : ""}
            ${n.is_manual_fork ? '<span class="badge badge-scholar">⑂ Manual Fork</span>' : ""}
            ${n.pruned ? '<span class="badge" style="color:var(--failed)">⛔ Pruned</span>' : ""}
          </div>
          <div style="font-size:11px;color:var(--text-muted);margin-top:2px;">
            Parent: <code>${escapeHtml(n.parent_node_id || "—")}</code>
            ${n.author_name ? ` · Researcher: <strong>${escapeHtml(n.author_name)}</strong>` : ""}
            ${n.fork_directive ? ` · Directive: <em>${escapeHtml(n.fork_directive)}</em>` : ""}
          </div>
        </div>
        <div class="mcts-stats">
          <span class="badge">N=${n.visits}</span>
          <span class="badge">Q=${n.mean_value.toFixed(3)}</span>
          <span class="badge">UCT=${n.uct_score >= 0 ? n.uct_score.toFixed(3) : "pruned"}</span>
          <span class="status-pill status-${escapeHtml(n.verification_status)}">${escapeHtml(
            formatVerificationStatus(
              n.verification_status,
              (n.proposal_id && state.proposals[n.proposal_id]?.verification?.trust_level) || ""
            )
          )}</span>
          ${
            !n.pruned
              ? `<button type="button" class="btn btn-ghost" style="padding:3px 8px;font-size:11px;" data-select-node="${escapeHtml(
                  n.node_id
                )}">Select</button>`
              : ""
          }
        </div>
      </div>`;
    })
    .join("");
}

export async function runOneMctsRollout() {
  const targetSessionId = state.sessionId;
  if (!targetSessionId || state.safetyBlocked) return;
  const btn = document.getElementById("mcts-rollout-btn");
  btn.disabled = true;
  try {
    const resp = await fetch(`/api/sessions/${targetSessionId}/mcts-rollout`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rollouts: 1 }),
    });
    if (state.sessionId !== targetSessionId) return;
    if (!resp.ok) {
      let detail = `Rollout blocked (HTTP ${resp.status})`;
      let errorCode = null;
      try {
        const err = await resp.json();
        if (err?.detail) detail = err.detail;
        if (typeof err?.error_code === "string") errorCode = err.error_code;
      } catch (_) {}
      if (state.sessionId !== targetSessionId) return;
      if (resp.status === 403 && errorCode === "safety_blocked") {
        state.safetyBlocked = true;
        state.failureReason = detail;
        setMctsControlsEnabled(false);
        ["step-btn", "directive-input", "directive-btn"].forEach((elId) => {
          const el = document.getElementById(elId);
          if (el) el.disabled = true;
        });
        updateRecoveryControls(false);
      }
      const prefix = resp.status === 429 || /quota|budget/i.test(detail) ? "Quota Guard" : "Error";
      document.getElementById("mcts-status-note").textContent = `${prefix}: ${detail}`;
    } else {
      const data = await resp.json();
      if (state.sessionId !== targetSessionId) return;
      state.mctsTree = data.mcts_tree;
      renderMctsTree();
      renderMctsPreview();
    }
  } finally {
    if (state.sessionId === targetSessionId && !state.safetyBlocked) {
      btn.disabled = false;
    }
  }
}

export async function forkSelectedCheckpoint() {
  const targetSessionId = state.sessionId;
  if (!targetSessionId || state.safetyBlocked) return;
  const parentId = document.getElementById("fork-parent-select").value || "root";
  const authorId = document.getElementById("fork-author-select").value || null;
  const directive = document.getElementById("fork-directive-input").value.trim();
  const btn = document.getElementById("fork-branch-btn");
  btn.disabled = true;
  try {
    const resp = await fetch(`/api/sessions/${targetSessionId}/fork`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        parent_node_id: parentId,
        branch_directive: directive,
        author_id: authorId,
      }),
    });
    if (state.sessionId !== targetSessionId) return;
    if (!resp.ok) {
      let detail = `Fork blocked (HTTP ${resp.status})`;
      let errorCode = null;
      try {
        const err = await resp.json();
        if (err?.detail) detail = err.detail;
        if (typeof err?.error_code === "string") errorCode = err.error_code;
      } catch (_) {}
      if (state.sessionId !== targetSessionId) return;
      if (resp.status === 403 && errorCode === "safety_blocked") {
        state.safetyBlocked = true;
        state.failureReason = detail;
        setMctsControlsEnabled(false);
        ["step-btn", "directive-input", "directive-btn"].forEach((elId) => {
          const el = document.getElementById(elId);
          if (el) el.disabled = true;
        });
        updateRecoveryControls(false);
      }
      const prefix = resp.status === 429 || /quota|budget/i.test(detail) ? "Quota Guard" : "Error";
      document.getElementById("mcts-status-note").textContent = `${prefix}: ${detail}`;
    } else {
      const data = await resp.json();
      if (state.sessionId !== targetSessionId) return;
      state.mctsTree = data.mcts_tree;
      document.getElementById("fork-directive-input").value = "";
      const forkTrust =
        (data.forked_node.proposal_id &&
          state.proposals[data.forked_node.proposal_id]?.verification?.trust_level) ||
        "";
      document.getElementById("mcts-status-note").textContent =
        `Forked ${data.forked_node.node_id} from ${parentId} (Status: ${formatVerificationStatus(
          data.forked_node.verification_status,
          forkTrust
        )}).`;
      renderMctsTree();
      renderMctsPreview();
    }
  } finally {
    if (state.sessionId === targetSessionId && !state.safetyBlocked) {
      btn.disabled = false;
    }
  }
}
