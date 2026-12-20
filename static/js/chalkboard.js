/* Chalkboard proposals, Compute Lab logs, Seminar rubric table, arXiv library, and Team roster views. */

import { escapeHtml, formatZoneName, safeHttpUrl, state, typesetMath } from "./state.js";

export function renderTeamPreview() {
  const el = document.getElementById("preview-team");
  if (!el) return;
  const all = Object.values(state.agents);
  const list = all.slice(0, 4);
  if (!all.length) {
    el.innerHTML = '<div class="subtitle">No active researchers</div>';
    return;
  }
  el.innerHTML =
    list
      .map((ag) => {
        const maxC = ag.max_calls || state.budgetPerAgent || 25;
        const pct = Math.min(100, Math.round((ag.calls_used / maxC) * 100));
        return `
        <div class="mini-quota-row">
          <span class="mini-quota-name">${escapeHtml(ag.profile.name)}</span>
          <div class="mini-quota-track"><div class="mini-quota-fill" style="width:${pct}%"></div></div>
          <span class="mini-quota-model">${ag.calls_used}/${maxC}</span>
        </div>
      `;
      })
      .join("") +
    (all.length > 4
      ? `<div class="subtitle">+${all.length - 4} more (${all.length} active researchers)</div>`
      : "");
}

export function renderChalkboardPreview() {
  const el = document.getElementById("preview-chalkboard");
  if (!el) return;
  const list = Object.values(state.proposals);
  const verified = list.filter((p) => p.verification?.status === "VERIFIED").length;
  const warning = list.filter((p) => p.verification?.status === "WARNING").length;
  const unavailable = list.filter((p) => p.verification?.status === "UNAVAILABLE").length;
  const failed = list.filter((p) => p.verification?.status === "FAILED").length;
  const nProp = list.length;
  const nCrit = state.critiques.length;
  el.innerHTML = `
    <div class="preview-row">
      <span class="badge">${nProp} ${nProp === 1 ? "proposal" : "proposals"}</span>
      <span class="status-pill status-VERIFIED">${verified} verified</span>
      ${warning ? `<span class="status-pill status-WARNING">${warning} warning</span>` : ""}
      ${unavailable ? `<span class="status-pill status-UNAVAILABLE">${unavailable} unavailable</span>` : ""}
      ${failed ? `<span class="status-pill status-FAILED">${failed} failed</span>` : ""}
      ${state.winningProposalId ? `<span class="badge">🏆 ${escapeHtml(state.winningProposalId)}</span>` : ""}
    </div>
    <div class="subtitle">${nCrit} step-pinned ${nCrit === 1 ? "critique" : "critiques"}</div>
  `;
}

export function renderLabPreview() {
  const el = document.getElementById("preview-lab");
  if (!el) return;
  const list = Object.values(state.proposals);
  const precedence = { FAILED: 4, UNAVAILABLE: 3, WARNING: 2, VERIFIED: 1, PENDING: 0 };
  const pills = [
    ["sympy", "SymPy"],
    ["cadabra2", "Cadabra2"],
    ["lean4", "Lean 4"],
  ]
    .map(([key, label]) => {
      const observed = [];
      list.forEach((p) => {
        const checks = p.verification?.checks;
        if (checks && checks.length) {
          checks.forEach((c) => {
            if (c.prover === key && c.status) observed.push(c.status);
          });
        } else if (key === "sympy" && p.verification?.status) {
          observed.push(p.verification.status);
        }
      });
      if (observed.length) {
        let worst = observed[0];
        for (const s of observed) {
          if ((precedence[s] ?? -1) > (precedence[worst] ?? -1)) worst = s;
        }
        return `<span class="status-pill status-${escapeHtml(worst)}">${label}</span>`;
      }
      if (state.provers?.[key]?.available === false) {
        return `<span class="status-pill status-UNAVAILABLE">${label}</span>`;
      }
      return `<span class="badge">${label}</span>`;
    })
    .join("");

  const verified = list.filter((p) => p.verification?.status === "VERIFIED").length;
  const unavailable = list.filter((p) => p.verification?.status === "UNAVAILABLE").length;
  const failed = list.filter((p) => p.verification?.status === "FAILED").length;
  let subtitle = "Verification runs in Phase 2";
  if (list.length) {
    subtitle = `${verified}/${list.length} verified`;
    if (unavailable) subtitle += ` · ${unavailable} unavailable`;
    if (failed) subtitle += ` · ${failed} failed`;
  }
  el.innerHTML = `
    <div class="preview-row">${pills}</div>
    <div class="subtitle">${subtitle}</div>
  `;
}

export function renderSeminarPreview() {
  const el = document.getElementById("preview-seminar");
  if (!el) return;
  const top = state.leaderboard[0];
  const prunedCount = state.leaderboard.filter((r) => r.pruned).length;
  const nEvents = state.eventCount;
  el.innerHTML = `
    <div class="preview-row">
      <span class="badge">${nEvents} ${nEvents === 1 ? "event" : "events"}</span>
      ${top ? `<span class="status-pill status-${escapeHtml(top.sympy_status || "VERIFIED")}">🏆 ${escapeHtml(top.proposal_id)}: ${top.final_score}</span>` : ""}
      ${prunedCount ? `<span class="status-pill status-FAILED">${prunedCount} pruned</span>` : ""}
    </div>
    <div class="subtitle">${top ? escapeHtml((top.title || "").slice(0, 48)) : "Live events stream here; rubric tallies in Phase 4"}</div>
  `;
}

function getCombinedPapers() {
  const pinned = state.projectReferences || [];
  const sessionPapers = state.papers || [];
  const seenUrls = new Set(pinned.map((p) => p.url));
  const seenIds = new Set(pinned.map((p) => p.arxiv_id).filter(Boolean));
  return [
    ...pinned,
    ...sessionPapers.filter((p) => !seenUrls.has(p.url) && (!p.arxiv_id || !seenIds.has(p.arxiv_id))),
  ];
}

export function renderLibraryPreview() {
  const el = document.getElementById("preview-library");
  if (!el) return;
  const papers = getCombinedPapers();
  const nPapers = papers.length;
  const cats = [...new Set(papers.map((p) => p.primary_category))].slice(0, 3);
  el.innerHTML = `
    <div class="preview-row">
      <span class="badge">${nPapers} ${nPapers === 1 ? "paper" : "papers"} pinned</span>
      ${cats.map((c) => `<span class="badge">${escapeHtml(c)}</span>`).join("")}
    </div>
    <div class="subtitle">${papers[0] ? escapeHtml((papers[0].title || "").slice(0, 54)) : "arXiv API fetches in Phase 1 or add by URL"}</div>
  `;
}

export function buildAgentOverrideMatrix() {
  const grid = document.getElementById("agent-model-grid");
  if (!grid) return;
  const providers = [
    "benchmark",
    "gemini",
    "anthropic",
    "openai",
    "deepseek",
    "ollama",
    "openai_compatible",
  ];
  grid.innerHTML = state.rosterList
    .map(
      (prof) => `
      <div class="agent-override-card">
        <div style="display:flex;justify-content:space-between;font-size:12px;">
          <strong>${escapeHtml(prof.name)}</strong>
          <span style="color:var(--text-muted);font-size:11px;">${escapeHtml(prof.role_title)}</span>
        </div>
        <div class="row-inline">
          <select id="ovr-prov-${prof.agent_id}" data-agent="${prof.agent_id}" class="ovr-prov">
            ${providers.map((p) => `<option value="${p}">${p}</option>`).join("")}
          </select>
          <input id="ovr-model-${prof.agent_id}" type="text" placeholder="model id" />
        </div>
        <input id="ovr-base-${prof.agent_id}" type="url" class="ovr-base hidden" maxlength="512" placeholder="Base URL (e.g. https://openrouter.ai/api/v1)" />
        <input id="ovr-key-${prof.agent_id}" type="password" placeholder="Optional per-agent API key" />
      </div>`
    )
    .join("");

  grid.querySelectorAll(".ovr-prov").forEach((el) => {
    el.addEventListener("change", () => {
      const aid = el.dataset.agent;
      const baseEl = document.getElementById(`ovr-base-${aid}`);
      if (baseEl) {
        baseEl.classList.toggle("hidden", el.value !== "openai_compatible" && el.value !== "ollama");
      }
    });
  });

  grid.querySelectorAll(".ovr-prov, input").forEach((el) => {
    el.addEventListener("change", () => {
      const sel = document.getElementById("decorrelation-select");
      if (sel) sel.value = "custom_per_agent";
    });
  });
}

export function applyDecorrelationPresetToMatrix(presetKey) {
  const spec = state.decorrelationPresets[presetKey] || {};
  const assignments = spec.assignments || {};
  const defaultProv = document.getElementById("provider-select")?.value || "benchmark";
  const defaultModel = document.getElementById("model-input")?.value.trim() || "";

  // Mirror backend resolve_agent_llm_configs: researchers the preset does not name
  // (e.g. newly added ones) cycle through its non-referee assignments; referees reuse the referee one.
  const pool = Object.entries(assignments)
    .filter(([id]) => id !== "referee")
    .map(([, cfg]) => cfg);
  const refereeAssignment = assignments.referee;
  let poolIndex = 0;

  const families = new Set();
  state.rosterList.forEach((prof) => {
    const aid = prof.agent_id;
    let assigned = assignments[aid];
    if (!assigned) {
      if (prof.role === "referee" && refereeAssignment) {
        assigned = refereeAssignment;
      } else if (pool.length) {
        assigned = pool[poolIndex % pool.length];
        poolIndex += 1;
      }
    }
    const prov = assigned ? assigned.provider : defaultProv;
    const mod = assigned ? assigned.model : defaultModel || (prov === "benchmark" ? "benchmark-sim" : "");
    const pEl = document.getElementById(`ovr-prov-${aid}`);
    const mEl = document.getElementById(`ovr-model-${aid}`);
    const bEl = document.getElementById(`ovr-base-${aid}`);
    if (pEl) pEl.value = prov;
    if (mEl) mEl.value = mod;
    if (bEl) bEl.classList.toggle("hidden", prov !== "openai_compatible" && prov !== "ollama");
    if (state.agents[aid]) {
      state.agents[aid].assigned_provider = prov;
      state.agents[aid].assigned_model = mod || prov;
    }
    families.add(assigned ? assigned.model_family : prov);
  });

  const decEl = document.getElementById("metric-decorrelation");
  if (decEl) {
    decEl.textContent =
      presetKey === "uniform"
        ? "Uniform (1 family)"
        : `${families.size} families (${presetKey.replace(/_/g, " ")})`;
  }
  renderAgentRoster();
  renderTeamPreview();
}

export function collectAgentOverridesFromMatrix(presetKey) {
  if (presetKey !== "custom_per_agent") {
    return {};
  }
  const out = {};
  state.rosterList.forEach((prof) => {
    const aid = prof.agent_id;
    const provider = document.getElementById(`ovr-prov-${aid}`)?.value || "benchmark";
    const model = document.getElementById(`ovr-model-${aid}`)?.value.trim() || "";
    const baseUrl = document.getElementById(`ovr-base-${aid}`)?.value.trim() || "";
    const apiKey = document.getElementById(`ovr-key-${aid}`)?.value.trim() || "";
    out[aid] = { provider, model, base_url: baseUrl, api_key: apiKey };
  });
  return out;
}

export function updateDecorrelationMetricBadge(decorr) {
  if (!decorr) return;
  const refBadge = decorr.referee_decorrelated ? " · Referee Indep ✓" : "";
  const decEl = document.getElementById("metric-decorrelation");
  if (decEl) {
    decEl.textContent = `${decorr.unique_families_count} families · Div ${decorr.pairwise_diversity_index}${refBadge}`;
  }
}

export function renderAgentRoster() {
  const container = document.getElementById("agent-roster");
  if (!container) return;
  container.innerHTML = "";
  const canModify = !state.sessionId || state.phase === "idle" || state.phase === "completed";
  Object.values(state.agents).forEach((ag) => {
    const prof = ag.profile;
    const maxC = ag.max_calls || state.budgetPerAgent || 25;
    const pct = Math.min(100, Math.round((ag.calls_used / maxC) * 100));
    const modelBadge = `${ag.assigned_provider || "benchmark"}:${ag.assigned_model || "sim"}`;
    const div = document.createElement("div");
    div.className = `agent-card ${prof.is_scholar ? "is-scholar" : ""}`;
    div.innerHTML = `
      <div class="agent-top">
        <span class="agent-name">
          <span class="dot" style="background:${escapeHtml(prof.avatar_color)}"></span>
          ${escapeHtml(prof.name)} ${prof.is_scholar ? '<span class="badge badge-scholar">PhD Wildcard</span>' : ""}
          ${prof.is_default ? '<span class="badge" style="font-size:10px;opacity:0.8;">Default</span>' : '<span class="badge" style="font-size:10px;background:var(--accent-dim);color:var(--accent);">Custom</span>'}
        </span>
        <div class="row-inline" style="gap:6px;align-items:center;">
          <strong>${ag.calls_used} / ${maxC} calls</strong>
          ${canModify ? `<button type="button" class="btn btn-ghost btn-xs btn-deactivate-agent" data-agent-id="${escapeHtml(prof.agent_id)}" title="Deactivate ${escapeHtml(prof.name)}" style="padding:2px 6px;font-size:11px;color:var(--text-muted);">✕</button>` : ""}
        </div>
      </div>
      <div class="agent-meta">
        <span>${escapeHtml(prof.role_title)} · <em>${escapeHtml(String(prof.role || "proposer").replace("_", " "))}</em></span>
        <span>📍 ${formatZoneName(ag.current_zone)}</span>
      </div>
      <div class="subtitle" style="margin-top:2px;font-size:11px;">${escapeHtml(prof.specialty)}</div>
      <div style="margin-top:4px;">
        <span class="model-tag">${escapeHtml(modelBadge)}</span>
      </div>
      <div class="budget-bar-track">
        <div class="budget-bar-fill" style="width:${pct}%"></div>
      </div>
    `;
    container.appendChild(div);
  });
}

export function renderArxivList() {
  const el = document.getElementById("arxiv-list");
  if (!el) return;
  const papers = getCombinedPapers();
  if (!papers.length) {
    el.innerHTML = `
      <div class="empty-state" style="grid-column:1 / -1;">
        <h3>arXiv Library Standing By</h3>
        <p>Relevant theoretical &amp; observational preprints and symmetry constraints will populate during Phase 1, or add a paper by URL above.</p>
      </div>`;
    return;
  }
  el.innerHTML = papers
    .map((p) => {
      const authorsText = Array.isArray(p.authors) && p.authors.length ? p.authors.join(", ") : "";
      const metaLine = [authorsText, p.published].filter(Boolean).join(" · ");
      const canRemove = Boolean(p.reference_id || state.sessionId);
      const removeBtn = canRemove
        ? `<button type="button" class="btn btn-ghost btn-sm"
            data-remove-paper="1"
            data-reference-id="${escapeHtml(p.reference_id || "")}"
            data-arxiv-id="${escapeHtml(p.arxiv_id || "")}"
            data-paper-url="${escapeHtml(p.url || "")}"
            data-paper-title="${escapeHtml(p.title || "")}"
            title="Remove citation from library">✕ Remove</button>`
        : "";
      return `
      <div class="arxiv-item">
        <div class="arxiv-item-head">
          <div style="min-width:0;flex:1;">
            <a href="${escapeHtml(safeHttpUrl(p.url))}" target="_blank" rel="noopener noreferrer">[${escapeHtml(p.arxiv_id)}]</a>
            <strong>${escapeHtml(p.title)}</strong>
            ${p.user_added ? '<span class="badge badge-scholar" style="margin-left:6px;">Pinned</span>' : ""}
          </div>
          ${removeBtn}
        </div>
        ${metaLine ? `<div style="font-size:11px;color:var(--text-muted);margin-top:3px;">${escapeHtml(metaLine)}</div>` : ""}
        <div style="color:var(--text-muted);margin-top:4px;">Constraint: ${escapeHtml(p.key_constraint || p.summary)}</div>
      </div>`;
    })
    .join("");
}

export function renderProverToolchains(provers) {
  const el = document.getElementById("prover-toolchains");
  if (!el) return;
  const labels = {
    sympy: "SymPy CAS",
    cadabra2: "Cadabra2 Tensor",
    lean4: "Lean 4 / PhysLean",
  };
  el.innerHTML = Object.entries(provers)
    .map(
      ([k, info]) =>
        `<span class="badge"><strong>${escapeHtml(labels[k] || k)}:</strong> ${escapeHtml(info.engine)}</span>`
    )
    .join("");
}

export function renderProverPills(verif) {
  if (!verif) return "";
  if (verif.checks && verif.checks.length > 0) {
    const names = { sympy: "SymPy", cadabra2: "Cadabra2", lean4: "Lean 4" };
    return verif.checks
      .map(
        (c) =>
          `<span class="status-pill status-${c.status}" title="${escapeHtml(c.engine_used)}">${escapeHtml(
            names[c.prover] || c.prover
          )}: ${c.status}</span>`
      )
      .join("");
  }
  return `<span class="status-pill status-${verif.status}">Suite: ${verif.status}</span>`;
}

export function renderProposals(winnerId = null) {
  const list = Object.values(state.proposals);
  const container = document.getElementById("proposals-container");
  if (!container || !list.length) return;

  container.innerHTML = list
    .slice()
    .reverse()
    .map((p) => {
      const pCritiques = state.critiques.filter((c) => c.target_proposal_id === p.proposal_id);
      const isWinner = winnerId && p.proposal_id === winnerId;
      const patchNote = p.verification.patched_by
        ? `<span class="badge badge-scholar">★ Patched by ${escapeHtml(p.verification.patched_by)}</span>`
        : "";

      return `
      <article class="proposal-card ${isWinner ? "winner" : ""} ${p.pruned ? "pruned" : ""}">
        <div class="proposal-header">
          <div>
            <strong>[${escapeHtml(p.proposal_id)} · Gen ${p.generation}] ${escapeHtml(p.title)}</strong>
            <div style="font-size:12px;color:var(--text-muted);">
              Author: <strong>${escapeHtml(p.author_name)}</strong>
              ${p.is_wildcard_scholar ? '<span class="badge badge-scholar">★ PhD Wildcard</span>' : ""}
              ${patchNote}
              · Regime: ${escapeHtml(p.physical_regime)}
            </div>
          </div>
          <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;justify-content:flex-end;">
            ${p.average_score ? `<span class="badge">Score: ${p.average_score}/10</span>` : ""}
            ${renderProverPills(p.verification)}
          </div>
        </div>

        <div class="ansatz-box math-target">$$${escapeHtml(p.core_ansatz_latex)}$$</div>

        <div class="step-list">
          ${p.steps
            .map(
              (s) => `
            <div class="step-item math-target">
              <strong>Step ${s.step_number}:</strong> ${escapeHtml(s.statement)}
              <div style="margin-top:4px;overflow-x:auto;">$$${escapeHtml(s.latex)}$$</div>
            </div>`
            )
            .join("")}
        </div>

        <div style="font-size:12px;margin-top:6px;">
          <strong>Falsifiable Prediction:</strong> ${escapeHtml(p.falsifiable_prediction)}
        </div>

        ${pCritiques
          .map(
            (c) => `
          <div class="critique-item ${c.is_scholar_interjection ? "scholar-idea" : ""} math-target">
            <strong>${escapeHtml(c.reviewer_name)} [${c.severity} · Step ${c.target_step_number}]:</strong>
            ${escapeHtml(c.objection)}
            ${c.suggested_fix_latex ? `<div style="margin-top:4px;">$$${escapeHtml(c.suggested_fix_latex)}$$</div>` : ""}
            ${c.rebuttal ? `<div style="margin-top:4px;color:var(--text-muted);"><em>Author Response:</em> ${escapeHtml(c.rebuttal)}</div>` : ""}
          </div>`
          )
          .join("")}
      </article>`;
    })
    .join("");

  if (state.activeModal === "chalkboard") {
    typesetMath(container);
  }
}

export function renderSympyConsole() {
  const el = document.getElementById("sympy-console");
  if (!el) return;
  const list = Object.values(state.proposals);
  if (!list.length) return;
  el.innerHTML = list
    .map((p) => {
      const checks =
        p.verification.checks && p.verification.checks.length
          ? p.verification.checks
          : [
              {
                prover: "sympy",
                engine_used: "sympy-ast-subprocess",
                code: p.verification.code,
                status: p.verification.status,
                stdout: p.verification.stdout,
                stderr: p.verification.stderr,
                duration_ms: p.verification.duration_ms,
              },
            ];
      const checkBlocks = checks
        .map(
          (c) => `
          <div style="margin-top:6px;">
            <div style="display:flex;justify-content:space-between;font-size:11px;color:var(--text-muted);margin-bottom:3px;">
              <span><strong>${escapeHtml(c.prover.toUpperCase())}</strong> via <code>${escapeHtml(c.engine_used)}</code> (${c.duration_ms} ms)</span>
              <span class="status-pill status-${c.status}">${c.status}</span>
            </div>
            <pre class="code-block">${escapeHtml(c.code)}\n# --- Output ---\n${escapeHtml(
            c.stdout || c.stderr || "(pending)"
          )}</pre>
          </div>`
        )
        .join("");

      return `
      <div style="margin-bottom:16px;padding-bottom:12px;border-bottom:1px solid var(--border);">
        <div style="display:flex;justify-content:space-between;margin-bottom:4px;font-size:12px;">
          <strong>${escapeHtml(p.proposal_id)} — ${escapeHtml(p.title)} (Total: ${p.verification.duration_ms} ms)</strong>
          <span class="status-pill status-${p.verification.status}">Suite: ${p.verification.status}</span>
        </div>
        ${checkBlocks}
      </div>`;
    })
    .join("");
}

export function renderLeaderboard(winnerId) {
  const el = document.getElementById("leaderboard-container");
  if (!el || !state.leaderboard.length) return;
  el.innerHTML = `
    <table class="rubric-table">
      <thead>
        <tr>
          <th>Proposal</th>
          <th>Author</th>
          <th>Suite</th>
          <th>Raw Avg</th>
          <th>Referee Penalty</th>
          <th>Final Score</th>
          <th>Outcome</th>
        </tr>
      </thead>
      <tbody>
        ${state.leaderboard
          .map(
            (r) => `
          <tr>
            <td><strong>${escapeHtml(r.proposal_id)}</strong></td>
            <td>${escapeHtml(r.author_name)}</td>
            <td><span class="status-pill status-${r.sympy_status}">${r.sympy_status}</span></td>
            <td>${r.raw_average}</td>
            <td>${r.referee_penalty > 0 ? `-${r.referee_penalty}` : "0.0"}</td>
            <td><strong>${r.final_score}</strong></td>
            <td>${r.proposal_id === winnerId ? "🏆 Winner" : r.pruned ? "⛔ Pruned" : "Active"}</td>
          </tr>`
          )
          .join("")}
      </tbody>
    </table>
  `;
}
