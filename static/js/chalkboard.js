/* Chalkboard proposals, Compute Lab logs, Seminar rubric table, arXiv library, and Team roster views. */

import {
  DEFAULT_SIMULATED_NOTICE,
  escapeHtml,
  formatZoneName,
  safeHttpUrl,
  state,
  typesetMath,
} from "./state.js";

export function renderSimulatedBanner() {
  const el = document.getElementById("chalkboard-simulated-banner");
  if (!el) return;
  if (state.isSimulated) {
    el.innerHTML = `<strong>⚠ Simulated Results:</strong> ${escapeHtml(
      state.simulatedNotice || DEFAULT_SIMULATED_NOTICE
    )}`;
    el.classList.remove("hidden");
  } else {
    el.innerHTML = "";
    el.classList.add("hidden");
  }
}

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

export function formatVerificationStatus(status, trustLevel = "") {
  if (status === "VERIFIED") {
    return trustLevel === "SPEC_VERIFIED" ? "VERIFIED" : "SCRIPT PASSED";
  }
  return status || "PENDING";
}

export function renderChalkboardPreview() {
  const el = document.getElementById("preview-chalkboard");
  if (!el) return;
  const list = Object.values(state.proposals);
  const specVerified = list.filter(
    (p) => p.verification?.status === "VERIFIED" && p.verification?.trust_level === "SPEC_VERIFIED"
  ).length;
  const scriptPassed = list.filter(
    (p) => p.verification?.status === "VERIFIED" && p.verification?.trust_level !== "SPEC_VERIFIED"
  ).length;
  const warning = list.filter((p) => p.verification?.status === "WARNING").length;
  const unavailable = list.filter((p) => p.verification?.status === "UNAVAILABLE").length;
  const failed = list.filter((p) => p.verification?.status === "FAILED").length;
  const nProp = list.length;
  const nCrit = state.critiques.length;
  const triCount = state.triangulationSummary?.triangulated_proposal_ids?.length || 0;
  const lemmaNodes = state.lemmaGraph ? Object.values(state.lemmaGraph.nodes || {}) : [];
  const lemmaVerified = lemmaNodes.filter((n) => n.verification_status === "VERIFIED").length;
  el.innerHTML = `
    <div class="preview-row">
      <span class="badge">${nProp} ${nProp === 1 ? "proposal" : "proposals"}</span>
      ${specVerified ? `<span class="status-pill status-VERIFIED">${specVerified} spec verified</span>` : ""}
      ${scriptPassed || !specVerified ? `<span class="status-pill status-VERIFIED">${scriptPassed} script passed</span>` : ""}
      ${warning ? `<span class="status-pill status-WARNING">${warning} warning</span>` : ""}
      ${unavailable ? `<span class="status-pill status-UNAVAILABLE">${unavailable} unavailable</span>` : ""}
      ${failed ? `<span class="status-pill status-FAILED">${failed} failed</span>` : ""}
      ${state.constraintSpec ? '<span class="spec-badge">Phase 0 Spec</span>' : ""}
      ${triCount ? `<span class="trust-badge trust-TRIANGULATED_VERIFIED">★ ${triCount} triangulated</span>` : ""}
      ${lemmaNodes.length ? `<span class="badge">DAG ${lemmaVerified}/${lemmaNodes.length}</span>` : ""}
      ${state.winningProposalId ? `<span class="badge">🏆 ${escapeHtml(state.winningProposalId)}</span>` : ""}
    </div>
    <div class="subtitle">${nCrit} step-pinned ${nCrit === 1 ? "critique" : "critiques"}</div>
  `;
}

const DEFAULT_PROVER_LABELS = {
  sympy: "SymPy",
  cadabra2: "Cadabra2",
  lean4: "Lean 4",
};

function getProverLabelMap() {
  const domainLabels = state.domainModule?.proverLabels;
  if (domainLabels && typeof domainLabels === "object" && Object.keys(domainLabels).length > 0) {
    return domainLabels;
  }
  return DEFAULT_PROVER_LABELS;
}

function getLabPreviewProverEntries(proposals) {
  const labelMap = getProverLabelMap();
  const keys = [];
  const addKey = (k) => {
    if (k && !keys.includes(k)) keys.push(k);
  };
  const primary = state.domainModule?.primaryProvers;
  if (Array.isArray(primary) && primary.length > 0) {
    primary.forEach(addKey);
  } else if (state.domainModule?.proverLabels && Object.keys(state.domainModule.proverLabels).length > 0) {
    Object.keys(state.domainModule.proverLabels).slice(0, 4).forEach(addKey);
  } else if (state.provers && Object.keys(state.provers).length > 0) {
    Object.keys(state.provers).forEach(addKey);
  } else {
    Object.keys(DEFAULT_PROVER_LABELS).forEach(addKey);
  }
  (proposals || []).forEach((p) => {
    (p.verification?.checks || []).forEach((c) => {
      if (c?.prover) addKey(c.prover);
    });
  });
  return keys.map((k) => [k, labelMap[k] || k]);
}

export function renderLabPreview() {
  const el = document.getElementById("preview-lab");
  if (!el) return;
  const list = Object.values(state.proposals);
  const precedence = { FAILED: 4, UNAVAILABLE: 3, WARNING: 2, VERIFIED: 1, PENDING: 0 };
  const proverEntries = getLabPreviewProverEntries(list);
  const primaryKey = proverEntries[0]?.[0] || "sympy";
  const pills = proverEntries
    .map(([key, label]) => {
      const safeLabel = escapeHtml(label);
      const observed = [];
      list.forEach((p) => {
        const checks = p.verification?.checks;
        if (checks && checks.length) {
          checks.forEach((c) => {
            if (c.prover === key && c.status) observed.push(c.status);
          });
        } else if (key === primaryKey && p.verification?.status) {
          observed.push(p.verification.status);
        }
      });
      if (observed.length) {
        let worst = observed[0];
        for (const s of observed) {
          if ((precedence[s] ?? -1) > (precedence[worst] ?? -1)) worst = s;
        }
        return `<span class="status-pill status-${escapeHtml(worst)}">${safeLabel}</span>`;
      }
      if (state.provers?.[key]?.available === false) {
        return `<span class="status-pill status-UNAVAILABLE">${safeLabel}</span>`;
      }
      return `<span class="badge">${safeLabel}</span>`;
    })
    .join("");

  const specVerified = list.filter(
    (p) => p.verification?.status === "VERIFIED" && p.verification?.trust_level === "SPEC_VERIFIED"
  ).length;
  const passed = list.filter((p) => p.verification?.status === "VERIFIED").length;
  const unavailable = list.filter((p) => p.verification?.status === "UNAVAILABLE").length;
  const failed = list.filter((p) => p.verification?.status === "FAILED").length;
  const replCount = state.scratchpadSteps.length;
  let subtitle = "Verification runs in Phase 2";
  if (list.length) {
    subtitle = specVerified
      ? `${specVerified}/${list.length} spec verified`
      : `${passed}/${list.length} script passed`;
    if (unavailable) subtitle += ` · ${unavailable} unavailable`;
    if (failed) subtitle += ` · ${failed} failed`;
  } else if (replCount) {
    subtitle = `${replCount} exploratory REPL ${replCount === 1 ? "turn" : "turns"}`;
  }
  el.innerHTML = `
    <div class="preview-row">
      ${pills}
      ${replCount ? `<span class="badge">REPL ×${replCount}</span>` : ""}
    </div>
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
  const fetchWarn = state.arxivFetchError
    ? `<span class="status-pill status-WARNING" title="${escapeHtml(state.arxivFetchError)}">Library fetch failed</span>`
    : "";
  el.innerHTML = `
    <div class="preview-row">
      <span class="badge">${nPapers} ${nPapers === 1 ? "paper" : "papers"} pinned</span>
      ${fetchWarn}
      ${cats.map((c) => `<span class="badge">${escapeHtml(c)}</span>`).join("")}
    </div>
    <div class="subtitle">${
      papers[0]
        ? escapeHtml((papers[0].title || "").slice(0, 54))
        : state.arxivFetchError
          ? `Library fetch failed (${escapeHtml(state.arxivFetchError)}); no auto-fetched papers used`
          : "Literature fetched in Phase 1 or add by URL"
    }</div>
  `;
}

function _modelMatrixStorageKey() {
  const domainId = state.domainModule?.domainId || "default";
  return `asc-model-matrix:${domainId}`;
}

export function saveModelMatrixToStorage() {
  try {
    const sel = document.getElementById("decorrelation-select");
    const overrides = {};
    state.rosterList.forEach((prof) => {
      const aid = prof.agent_id;
      const pEl = document.getElementById(`ovr-prov-${aid}`);
      const mEl = document.getElementById(`ovr-model-${aid}`);
      const bEl = document.getElementById(`ovr-base-${aid}`);
      if (pEl || mEl || bEl) {
        overrides[aid] = {
          provider: pEl?.value || "",
          model: mEl?.value.trim() || "",
          base_url: bEl?.value.trim() || "",
        };
      }
    });
    const payload = {
      decorrelation_preset: sel?.value || "uniform",
      overrides,
    };
    localStorage.setItem(_modelMatrixStorageKey(), JSON.stringify(payload));
  } catch {
    // Ignore storage quota or private-mode failures.
  }
}

export function restoreModelMatrixFromStorage() {
  let saved = null;
  try {
    const raw = localStorage.getItem(_modelMatrixStorageKey());
    if (!raw) return false;
    saved = JSON.parse(raw);
  } catch {
    return false;
  }
  if (!saved || typeof saved !== "object") return false;

  const presetKey = typeof saved.decorrelation_preset === "string" ? saved.decorrelation_preset : "uniform";
  const sel = document.getElementById("decorrelation-select");
  if (sel && Array.from(sel.options).some((opt) => opt.value === presetKey)) {
    sel.value = presetKey;
  }
  applyDecorrelationPresetToMatrix(sel?.value || "uniform", { persist: false });

  const overrides = saved.overrides && typeof saved.overrides === "object" ? saved.overrides : {};
  const families = new Set();
  state.rosterList.forEach((prof) => {
    const aid = prof.agent_id;
    const ovr = overrides[aid];
    if (ovr && typeof ovr === "object") {
      const pEl = document.getElementById(`ovr-prov-${aid}`);
      const mEl = document.getElementById(`ovr-model-${aid}`);
      const bEl = document.getElementById(`ovr-base-${aid}`);
      if (pEl && ovr.provider && Array.from(pEl.options).some((opt) => opt.value === ovr.provider)) {
        pEl.value = ovr.provider;
      }
      if (mEl && typeof ovr.model === "string") {
        mEl.value = ovr.model;
      }
      if (bEl && typeof ovr.base_url === "string") {
        bEl.value = ovr.base_url;
      }
      if (bEl && pEl) {
        bEl.classList.toggle("hidden", pEl.value !== "openai_compatible" && pEl.value !== "ollama");
      }
      if (state.agents[aid]) {
        state.agents[aid].assigned_provider = pEl?.value || state.agents[aid].assigned_provider;
        state.agents[aid].assigned_model = mEl?.value.trim() || pEl?.value || state.agents[aid].assigned_model;
      }
    }
    const pVal = document.getElementById(`ovr-prov-${aid}`)?.value;
    if (pVal) families.add(pVal);
  });

  const decEl = document.getElementById("metric-decorrelation");
  if (decEl) {
    const activePreset = sel?.value || "uniform";
    decEl.textContent =
      activePreset === "uniform"
        ? "Uniform (1 family)"
        : `${families.size} families (${activePreset.replace(/_/g, " ")})`;
  }
  renderAgentRoster();
  renderTeamPreview();
  return true;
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
          <select id="ovr-prov-${escapeHtml(prof.agent_id)}" data-agent="${escapeHtml(prof.agent_id)}" class="ovr-prov">
            ${providers.map((p) => `<option value="${p}">${p}</option>`).join("")}
          </select>
          <input id="ovr-model-${escapeHtml(prof.agent_id)}" type="text" placeholder="model id" />
        </div>
        <input id="ovr-base-${escapeHtml(prof.agent_id)}" type="url" class="ovr-base hidden" maxlength="512" placeholder="Base URL (e.g. https://openrouter.ai/api/v1)" />
        <input id="ovr-key-${escapeHtml(prof.agent_id)}" type="password" autocomplete="new-password" placeholder="Optional per-agent API key" />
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
      if (el.type === "password") return;
      const sel = document.getElementById("decorrelation-select");
      if (sel) sel.value = "custom_per_agent";
      const aid = el.id.replace(/^ovr-(?:prov|model|base)-/, "");
      const pEl = document.getElementById(`ovr-prov-${aid}`);
      const mEl = document.getElementById(`ovr-model-${aid}`);
      if (state.agents[aid] && pEl) {
        state.agents[aid].assigned_provider = pEl.value;
        state.agents[aid].assigned_model = mEl?.value.trim() || pEl.value;
      }
      saveModelMatrixToStorage();
    });
  });
}

export function applyDecorrelationPresetToMatrix(presetKey, { persist = true } = {}) {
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
  if (persist) {
    saveModelMatrixToStorage();
  }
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
  const canModify = state.isAdmin && (!state.sessionId || state.phase === "idle" || state.phase === "completed");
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
          ${prof.is_default ? '<span class="badge" style="font-size:10px;opacity:0.8;">Default</span>' : '<span class="badge" style="font-size:10px;background:var(--accent-soft);color:var(--accent);">Custom</span>'}
        </span>
        <div class="row-inline" style="gap:6px;align-items:center;">
          <strong>${ag.calls_used} / ${maxC} calls</strong>
          ${canModify ? `<button type="button" class="btn btn-ghost btn-xs btn-deactivate-agent" data-agent-id="${escapeHtml(prof.agent_id)}" title="Deactivate ${escapeHtml(prof.name)}" style="padding:2px 6px;font-size:11px;color:var(--text-muted);">✕</button>` : ""}
        </div>
      </div>
      <div class="agent-meta">
        <span>${escapeHtml(prof.role_title)} · <em>${escapeHtml(String(prof.role || "proposer").replace("_", " "))}</em></span>
        <span>📍 ${escapeHtml(formatZoneName(ag.current_zone))}</span>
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

function isArxivReference(p) {
  if (!p || !p.reference_id) return false;
  if (/arxiv\.org\//i.test(p.url || "")) return true;
  return Boolean(p.arxiv_id && !/^(doi:|ref:|pmid:|pmc|https?:)/i.test(p.arxiv_id));
}

function isExtractableReference(p) {
  if (!p || !p.reference_id) return false;
  if (typeof state.domainModule?.canExtractReference === "function") {
    return Boolean(state.domainModule.canExtractReference(p));
  }
  if (state.domainModule?.domainId === "vibe") {
    return true;
  }
  return isArxivReference(p);
}

function renderExtractionDrawer(refId) {
  if (!refId || !state.openExtractions[refId]) return "";
  const isBioDomain = state.domainModule?.domainId === "vibe";
  const entry = state.referenceExtractions[refId];
  if (entry === "loading") {
    return `<div class="extraction-drawer"><span class="subtitle">${
      isBioDomain
        ? "Loading extracted biological literature sections, claims &amp; entities…"
        : "Loading extracted LaTeX equations &amp; conventions…"
    }</span></div>`;
  }
  if (!entry) {
    return `<div class="extraction-drawer"><span class="subtitle">${
      isBioDomain
        ? "No cached extraction found for this reference yet. Click <strong>↻ Extract Source</strong> to extract sections, quantitative claims, and canonical IDs."
        : "No cached LaTeX extraction found for this paper yet. Click <strong>↻ Extract LaTeX</strong> to fetch and parse its arXiv source."
    }</span></div>`;
  }
  const hasBioFields =
    Boolean(entry.sections && typeof entry.sections === "object") ||
    Array.isArray(entry.quantitative_claims) ||
    Array.isArray(entry.extracted_entities) ||
    Boolean(entry.pmcid);
  if (hasBioFields && !Array.isArray(entry.equations)) {
    const sections = entry.sections && typeof entry.sections === "object" ? Object.entries(entry.sections) : [];
    const claims = Array.isArray(entry.quantitative_claims) ? entry.quantitative_claims : [];
    const entities = Array.isArray(entry.extracted_entities) ? entry.extracted_entities : [];
    const secHtml = sections.length
      ? sections
          .slice(0, 6)
          .map(
            ([secName, secText]) =>
              `<div class="extraction-section"><strong>${escapeHtml(secName)}:</strong> <span class="subtitle">${escapeHtml(
                String(secText || "").slice(0, 420)
              )}</span></div>`
          )
          .join("")
      : entry.summary
        ? `<div class="extraction-section"><strong>Abstract:</strong> <span class="subtitle">${escapeHtml(
            String(entry.summary).slice(0, 420)
          )}</span></div>`
        : '<div class="subtitle">No structured sections extracted.</div>';
    const claimsHtml = claims.length
      ? `<div class="extraction-section"><strong>Quantitative Claims (${claims.length}):</strong><ul style="margin:4px 0 0 16px;">${claims
          .slice(0, 8)
          .map((c) => `<li>${escapeHtml(c)}</li>`)
          .join("")}</ul></div>`
      : "";
    const entsHtml = entities.length
      ? `<div class="extraction-section"><strong>Extracted Entities (${entities.length}):</strong> ${entities
          .slice(0, 16)
          .map((ent) => `<span class="badge">${escapeHtml(ent)}</span>`)
          .join(" ")}</div>`
      : "";
    return `
      <div class="extraction-drawer">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
          <strong>Extracted Biological Literature Grounding</strong>
          <span class="badge">${escapeHtml(entry.source || "europepmc")}${
      entry.pmcid ? ` · ${escapeHtml(entry.pmcid)}` : ""
    } · ${sections.length} sections · ${claims.length} claims · ${entities.length} IDs</span>
        </div>
        ${secHtml}
        ${claimsHtml}
        ${entsHtml}
      </div>`;
  }
  const conventions = Array.isArray(entry.conventions) ? entry.conventions : [];
  const equations = Array.isArray(entry.equations) ? entry.equations : [];
  const tables = Array.isArray(entry.tables) ? entry.tables : [];
  const eqHtml = equations.length
    ? equations
        .slice(0, 12)
        .map(
          (eq) => `
          <div class="extraction-eq-item math-target">
            <div style="font-size:11px;color:var(--text-muted);margin-bottom:3px;">
              <strong>${escapeHtml(eq.label || eq.equation_id)}</strong>
              ${eq.section ? ` · ${escapeHtml(eq.section)}` : ""}
            </div>
            <div>$$${escapeHtml(eq.latex)}$$</div>
            ${eq.context ? `<div class="subtitle" style="margin-top:3px;">${escapeHtml(eq.context)}</div>` : ""}
          </div>`
        )
        .join("")
    : '<div class="subtitle">No display equations extracted.</div>';
  const convHtml = conventions.length
    ? `<div class="extraction-section"><strong>Conventions (${conventions.length}):</strong><ul style="margin:4px 0 0 16px;">${conventions
        .slice(0, 6)
        .map((c) => `<li>${escapeHtml(c)}</li>`)
        .join("")}</ul></div>`
    : "";
  const tblHtml = tables.length
    ? `<div class="extraction-section"><strong>Tables (${tables.length}):</strong> ${tables
        .slice(0, 4)
        .map((t) => `<span class="badge">${escapeHtml(t.label || t.table_id)}${t.caption ? `: ${escapeHtml(t.caption.slice(0, 60))}` : ""}</span>`)
        .join(" ")}</div>`
    : "";
  return `
    <div class="extraction-drawer">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
        <strong>Extracted arXiv LaTeX Grounding</strong>
        <span class="badge">${escapeHtml(entry.source_format || "tex")} · ${equations.length} eqs · ${conventions.length} conventions</span>
      </div>
      ${convHtml}
      <div class="extraction-section">
        <strong>Equations${equations.length > 12 ? ` (showing 12 of ${equations.length})` : ""}:</strong>
        ${eqHtml}
      </div>
      ${tblHtml}
    </div>`;
}

export function renderArxivList() {
  const el = document.getElementById("arxiv-list");
  if (!el) return;
  const papers = getCombinedPapers();
  const isBioDomain = state.domainModule?.domainId === "vibe";
  const fetchBanner = state.arxivFetchError
    ? `<div class="empty-hint" style="grid-column:1 / -1;border-left:3px solid #f59e0b;padding:8px 10px;margin-bottom:6px;">
        <strong>⚠ Library fetch failed (${escapeHtml(state.arxivFetchError)}):</strong>
        Proceeding without auto-fetched library papers (no fallback library substituted). You can still pin references by URL above.
      </div>`
    : "";
  if (!papers.length) {
    el.innerHTML =
      fetchBanner +
      `
      <div class="empty-state" style="grid-column:1 / -1;">
        <h3>${state.arxivFetchError ? "No Library Papers Loaded" : "Library Standing By"}</h3>
        <p>${
          state.arxivFetchError
            ? "Live literature search failed and no references are pinned to this project yet. Add a paper by URL above to ground future phases."
            : "Relevant literature references and constraints will populate during Phase 1, or add a paper by URL above."
        }</p>
      </div>`;
    return;
  }
  el.innerHTML =
    fetchBanner +
    papers
    .map((p) => {
      const authorsText = Array.isArray(p.authors) && p.authors.length ? p.authors.join(", ") : "";
      const metaLine = [authorsText, p.published].filter(Boolean).join(" · ");
      const canRemove = p.reference_id ? state.isAdmin : Boolean(state.sessionId);
      const canExtract = isExtractableReference(p);
      const isOpen = Boolean(p.reference_id && state.openExtractions[p.reference_id]);
      const inspectLabel = isBioDomain
        ? isOpen
          ? "▾ Hide Extraction"
          : "🧬 Extraction"
        : isOpen
          ? "▾ Hide Equations"
          : "📐 Equations";
      const extractLabel = isBioDomain ? "↻ Extract Source" : "↻ Extract LaTeX";
      const inspectTitle = isBioDomain
        ? "Inspect extracted sections, quantitative claims, and canonical IDs"
        : "Inspect extracted LaTeX equations and conventions";
      const extractTitle = isBioDomain
        ? "Fetch and extract biological sections, claims, and entities"
        : "Fetch and extract LaTeX equations from arXiv source";
      const extractBtns = canExtract
        ? `<button type="button" class="btn btn-ghost btn-sm"
            data-inspect-extraction="${escapeHtml(p.reference_id)}"
            title="${escapeHtml(inspectTitle)}">${inspectLabel}</button>${
            state.isAdmin
              ? `
           <button type="button" class="btn btn-ghost btn-sm"
            data-extract-latex="${escapeHtml(p.reference_id)}"
            title="${escapeHtml(extractTitle)}">${extractLabel}</button>`
              : ""
          }`
        : "";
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
          <div class="arxiv-item-actions">
            ${extractBtns}
            ${removeBtn}
          </div>
        </div>
        ${metaLine ? `<div style="font-size:11px;color:var(--text-muted);margin-top:3px;">${escapeHtml(metaLine)}</div>` : ""}
        <div style="color:var(--text-muted);margin-top:4px;">Constraint: ${escapeHtml(p.key_constraint || p.summary)}</div>
        ${canExtract ? renderExtractionDrawer(p.reference_id) : ""}
      </div>`;
    })
    .join("");
  if (state.activeModal === "library") {
    typesetMath(el);
  }
}

export function renderProverToolchains(provers) {
  const el = document.getElementById("prover-toolchains");
  if (!el) return;
  const domainLabels = state.domainModule?.proverLabels;
  const labels =
    domainLabels && typeof domainLabels === "object" && Object.keys(domainLabels).length > 0
      ? domainLabels
      : {
          sympy: "SymPy CAS",
          cadabra2: "Cadabra2 Tensor",
          lean4: "Lean 4",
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
  const trust = verif.trust_level || "";
  if (verif.checks && verif.checks.length > 0) {
    const names = getProverLabelMap();
    return verif.checks
      .map(
        (c) =>
          `<span class="status-pill status-${escapeHtml(c.status)}" title="${escapeHtml(c.engine_used)}">${escapeHtml(
            names[c.prover] || c.prover
          )}: ${escapeHtml(formatVerificationStatus(c.status, trust))}</span>`
      )
      .join("");
  }
  return `<span class="status-pill status-${escapeHtml(verif.status)}">Suite: ${escapeHtml(
    formatVerificationStatus(verif.status, trust)
  )}</span>`;
}

function formatTrustLevel(level) {
  const labels = {
    SPEC_VERIFIED: "✓ Spec Verified",
    TRIANGULATED_VERIFIED: "★ Script Passed · Triangulated",
    ADVERSARIALLY_VERIFIED: "✓ Script Passed · Referee Checked",
    SELF_VERIFIED: "Script Passed (Self-Check)",
    SELF_VERIFIED_WEAK: "⚠ Weak Self-Check",
    UNVERIFIED: "Unverified",
  };
  return labels[level] || level || "Unverified";
}

function formatMethodologyTrack(track) {
  const labels = {
    analytical_perturbative: "Track A: Analytical",
    orthogonal_formalism: "Track B: Formalism",
    direct_numerical: "Track C: Numerical",
  };
  return labels[track] || track || "";
}

export function renderConstraintSpecPanel() {
  const el = document.getElementById("constraint-spec-panel");
  if (!el) return;
  const spec = state.constraintSpec;
  if (!spec) {
    el.innerHTML = "";
    el.classList.add("hidden");
    return;
  }
  el.classList.remove("hidden");
  const conventions = Object.entries(spec.conventions || {});
  const symbols = Array.isArray(spec.expected_symbols) ? spec.expected_symbols : [];
  const assumptions = spec.symbol_assumptions || {};
  const checks = Array.isArray(spec.checks) ? spec.checks : [];
  const frozenChecks = Array.isArray(spec.frozen_checks) ? spec.frozen_checks : [];
  const isBioDomain = state.domainModule?.domainId === "vibe";
  const specHeading =
    state.domainManifest?.report_section_headers?.spec || "Phase 0 Frozen Physics Constraint Spec";
  const defaultTargetVar = isBioDomain ? "RESULT_METRIC" : "RESULT_EXPR";
  const specEntities = Array.isArray(spec.canonical_entities) ? spec.canonical_entities : [];
  const renderEntityBadgeFn =
    typeof state.domainModule?.renderEntityBadge === "function"
      ? state.domainModule.renderEntityBadge
      : null;
  const specEntitiesHtml =
    renderEntityBadgeFn && specEntities.length
      ? `<div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:6px;">${specEntities
          .map((ent) => renderEntityBadgeFn(ent))
          .join("")}</div>`
      : "";
  const totalChecksCount = checks.length || frozenChecks.length;

  el.innerHTML = `
    <div class="insight-head">
      <h4>🔒 ${escapeHtml(specHeading)}${spec.title ? `: ${escapeHtml(spec.title)}` : ""}</h4>
      <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
        ${spec.authored_by ? `<span class="badge">Author: ${escapeHtml(spec.authored_by)}</span>` : ""}
        <span class="spec-badge">Target: <code>${escapeHtml(spec.target_variable || defaultTargetVar)}</code></span>
        <span class="badge">${totalChecksCount} frozen ${totalChecksCount === 1 ? "check" : "checks"}</span>
        ${
          spec.approved_by_user
            ? '<span class="trust-badge trust-SPEC_VERIFIED">✓ User Approved</span>'
            : `<span class="badge">Draft (Unapproved)</span>
               ${
                 state.sessionId
                   ? '<button type="button" class="btn btn-primary btn-sm" data-approve-spec="1">✓ Approve Spec</button>'
                   : ""
               }`
        }
      </div>
    </div>
    ${spec.target_quantity ? `<div style="margin-bottom:4px;"><strong>Target Quantity:</strong> ${escapeHtml(spec.target_quantity)}</div>` : ""}
    ${specEntitiesHtml}
    ${
      symbols.length
        ? `<div style="margin-bottom:4px;"><strong>Expected Symbols:</strong> ${symbols
            .map((s) => `<code>${escapeHtml(s)}</code> (${escapeHtml(assumptions[s] || "real=True")})`)
            .join(", ")}</div>`
        : ""
    }
    ${
      conventions.length
        ? `<div style="margin-bottom:6px;"><strong>Conventions:</strong> ${conventions
            .map(([k, v]) => `<span class="badge">${escapeHtml(k)}: ${escapeHtml(v)}</span>`)
            .join(" ")}</div>`
        : ""
    }
    ${
      checks.length
        ? `<table class="insight-table">
            <thead><tr><th>Category</th><th>Check</th><th>Requirement</th><th>Description</th></tr></thead>
            <tbody>
              ${checks
                .map(
                  (c) => `<tr>
                    <td><span class="badge">${escapeHtml(c.category)}</span></td>
                    <td><strong>${escapeHtml(c.name)}</strong></td>
                    <td>${c.required ? "Required" : "Optional"}</td>
                    <td>${escapeHtml(c.description || "")}</td>
                  </tr>`
                )
                .join("")}
            </tbody>
          </table>`
        : frozenChecks.length
          ? `<table class="insight-table">
              <thead><tr><th>Category</th><th>Check</th><th>Severity</th><th>Rule / Description</th></tr></thead>
              <tbody>
                ${frozenChecks
                  .map((fc) => {
                    if (fc && typeof fc === "object") {
                      const desc = fc.description || fc.code_or_rule || "";
                      return `<tr>
                        <td><span class="badge">${escapeHtml(fc.category || "check")}</span></td>
                        <td><strong>${escapeHtml(fc.check_id || fc.name || "frozen_check")}</strong></td>
                        <td>${escapeHtml(fc.severity || "required")}</td>
                        <td>${escapeHtml(desc)}</td>
                      </tr>`;
                    }
                    return `<tr><td colspan="4">${escapeHtml(fc)}</td></tr>`;
                  })
                  .join("")}
              </tbody>
            </table>`
          : ""
    }
  `;
}

export function renderTriangulationPanel() {
  const el = document.getElementById("triangulation-panel");
  if (!el) return;
  const tri = state.triangulationSummary;
  if (!tri) {
    el.innerHTML = "";
    el.classList.add("hidden");
    return;
  }
  el.classList.remove("hidden");
  const triIds = Array.isArray(tri.triangulated_proposal_ids) ? tri.triangulated_proposal_ids : [];
  const pairs = Array.isArray(tri.pairs) ? tri.pairs : [];

  el.innerHTML = `
    <div class="insight-head">
      <h4>🔺 Cross-Method Triangulation Matrix</h4>
      <div style="display:flex;gap:6px;flex-wrap:wrap;">
        <span class="status-pill status-VERIFIED">${tri.agreement_count || 0} agreed</span>
        ${tri.disagreement_count ? `<span class="status-pill status-FAILED">${tri.disagreement_count} discrepancies</span>` : ""}
        ${triIds.map((id) => `<span class="trust-badge trust-TRIANGULATED_VERIFIED">★ ${escapeHtml(id)}</span>`).join("")}
      </div>
    </div>
    ${
      pairs.length
        ? `<table class="insight-table">
            <thead><tr><th>Proposal A</th><th>Proposal B</th><th>Method</th><th>Outcome</th><th>Detail</th></tr></thead>
            <tbody>
              ${pairs
                .map((pair) => {
                  const errText =
                    pair.max_rel_error !== null && pair.max_rel_error !== undefined
                      ? ` (rel err ${Number(pair.max_rel_error).toExponential(2)})`
                      : "";
                  const pill = pair.agreed
                    ? '<span class="status-pill status-VERIFIED">AGREED</span>'
                    : pair.method === "skipped"
                      ? '<span class="badge">SKIPPED</span>'
                      : '<span class="status-pill status-FAILED">DISCREPANCY</span>';
                  return `<tr>
                    <td><strong>${escapeHtml(pair.proposal_a_id)}</strong> ${pair.track_a ? `<span class="subtitle">(${escapeHtml(formatMethodologyTrack(pair.track_a))})</span>` : ""}</td>
                    <td><strong>${escapeHtml(pair.proposal_b_id)}</strong> ${pair.track_b ? `<span class="subtitle">(${escapeHtml(formatMethodologyTrack(pair.track_b))})</span>` : ""}</td>
                    <td><code>${escapeHtml(pair.method)}</code></td>
                    <td>${pill}</td>
                    <td>${escapeHtml((pair.detail || "") + errText)}</td>
                  </tr>`;
                })
                .join("")}
            </tbody>
          </table>`
        : '<div class="subtitle">No eligible orthogonal proposal pairs to compare yet.</div>'
    }
  `;
}

export function renderLemmaGraphPanel() {
  const el = document.getElementById("lemma-graph-panel");
  if (!el) return;
  const graph = state.lemmaGraph;
  if (!graph || !graph.nodes || !Object.keys(graph.nodes).length) {
    el.innerHTML = "";
    el.classList.add("hidden");
    return;
  }
  el.classList.remove("hidden");
  const nodes = Object.values(graph.nodes);
  const verifiedCount = nodes.filter((n) => n.verification_status === "VERIFIED").length;
  const conv = graph.conventions || {};
  const convPairs = Object.entries(conv.conventions || {});
  const symPairs = Object.entries(conv.symbol_definitions || {});
  const isBioDomain = state.domainModule?.domainId === "vibe";
  const dagHeading =
    state.domainManifest?.report_section_headers?.dag ||
    (isBioDomain ? "Verified Mechanism DAG" : "Verified Lemma DAG & Convention Registry");
  const itemNoun = isBioDomain ? "steps" : "lemmas";
  const dagSvgHtml =
    typeof state.domainModule?.renderMechanismDagSvg === "function"
      ? `<div class="vibe-dag-svg-wrap" style="margin-bottom:10px;overflow-x:auto;">${state.domainModule.renderMechanismDagSvg(
          graph,
          graph.bottleneck_report || null
        )}</div>`
      : "";

  el.innerHTML = `
    <div class="insight-head">
      <h4>🧩 ${escapeHtml(dagHeading)}</h4>
      <div style="display:flex;gap:6px;flex-wrap:wrap;">
        <span class="status-pill status-VERIFIED">${verifiedCount}/${nodes.length} ${escapeHtml(itemNoun)} passed</span>
        ${conv.metric_signature ? `<span class="badge">Metric: ${escapeHtml(conv.metric_signature)}</span>` : ""}
        ${conv.units ? `<span class="badge">Units: ${escapeHtml(conv.units)}</span>` : ""}
      </div>
    </div>
    ${dagSvgHtml}
    ${
      convPairs.length || symPairs.length
        ? `<div class="subtitle" style="margin-bottom:6px;">
            ${convPairs.map(([k, v]) => `<span><strong>${escapeHtml(k)}:</strong> ${escapeHtml(v)}</span>`).join(" · ")}
            ${symPairs.length ? ` · <strong>Symbols:</strong> ${symPairs.map(([k, v]) => `<code>${escapeHtml(k)}</code> (${escapeHtml(v)})`).join(", ")}` : ""}
          </div>`
        : ""
    }
    <div class="lemma-grid">
      ${nodes
        .map((n) => {
          const nodeId = n.lemma_id || n.step_id || "node";
          const deps = Array.isArray(n.depends_on) && n.depends_on.length
            ? `Depends on: ${n.depends_on.map((d) => `<code>${escapeHtml(d)}</code>`).join(", ")}`
            : isBioDomain
              ? "Root step"
              : "Root lemma";
          return `
          <div class="lemma-card math-target">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;">
              <strong>[${escapeHtml(nodeId)}] ${escapeHtml(n.title)}</strong>
              <span class="status-pill status-${escapeHtml(n.verification_status || "PENDING")}">${escapeHtml(formatVerificationStatus(n.verification_status || "PENDING", n.trust_level || ""))}</span>
            </div>
            <div class="subtitle">${deps}${n.evidence_grade ? ` · Grade: ${escapeHtml(n.evidence_grade)}` : ""}${n.exported_expr_name ? ` · Exports <code>${escapeHtml(n.exported_expr_name)}</code>` : ""}</div>
            <div>${escapeHtml(n.statement || n.description || "")}</div>
            ${n.latex ? `<div style="overflow-x:auto;">$$${escapeHtml(n.latex)}$$</div>` : ""}
            ${n.stderr && n.verification_status === "FAILED" ? `<div class="subtitle" style="color:var(--failed);">${escapeHtml(n.stderr.slice(0, 180))}</div>` : ""}
          </div>`;
        })
        .join("")}
    </div>
  `;
  if (state.activeModal === "chalkboard") {
    typesetMath(el);
  }
}

export function renderScratchpadConsole() {
  const el = document.getElementById("scratchpad-console");
  if (!el) return;
  const steps = state.scratchpadSteps || [];
  if (!steps.length) {
    el.innerHTML =
      '<p class="empty-hint">Exploratory symbolic &amp; numerical REPL steps will stream here when agents compute before committing proposals.</p>';
    return;
  }
  el.innerHTML = steps
    .slice()
    .reverse()
    .map(
      (s) => `
      <div style="margin-bottom:12px;padding-bottom:10px;border-bottom:1px solid var(--border);">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:12px;margin-bottom:4px;">
          <span><strong>${escapeHtml(s.agent_name || s.agent_id || "Agent")}</strong> · Turn ${escapeHtml(s.turn)}/${escapeHtml(s.max_turns || 3)} (${Math.round(Number(s.duration_ms || 0))} ms)</span>
          <span class="status-pill status-${escapeHtml(s.status || "VERIFIED")}">${escapeHtml(s.status === "VERIFIED" ? "PASSED" : s.status || "OK")}</span>
        </div>
        ${s.note ? `<div class="subtitle" style="margin-bottom:4px;">${escapeHtml(s.note)}</div>` : ""}
        <pre class="code-block">${escapeHtml(s.code || "")}\n# --- Output ---\n${escapeHtml(s.stdout || s.stderr || "(no output)")}</pre>
      </div>`
    )
    .join("");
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
      const trust = p.verification?.trust_level || "UNVERIFIED";
      const trustBadge =
        trust && trust !== "UNVERIFIED"
          ? `<span class="trust-badge trust-${escapeHtml(trust)}">${escapeHtml(formatTrustLevel(trust))}</span>`
          : "";
      const specTotal = Number(p.verification?.spec_checks_total || 0);
      const specPassed = Number(p.verification?.spec_checks_passed || 0);
      const specRate = p.verification?.spec_pass_rate;
      const specBadge =
        specTotal > 0
          ? `<span class="spec-badge">Spec: ${specPassed}/${specTotal}${specRate !== null && specRate !== undefined ? ` (${Math.round(specRate * 100)}%)` : ""}</span>`
          : "";
      const trackBadge = p.methodology_track
        ? `<span class="track-badge">${escapeHtml(formatMethodologyTrack(p.methodology_track))}</span>`
        : "";
      const advCheck = p.verification?.adversarial_check;
      const advBadge = advCheck
        ? `<span class="status-pill status-${escapeHtml(advCheck.status)}" title="Independent Referee adversarial SymPy check">Referee Check: ${escapeHtml(advCheck.status === "VERIFIED" ? "PASSED" : advCheck.status)}</span>`
        : "";
      const relVerdict = p.verification?.script_tests_claim;
      const relReason = p.verification?.script_relevance_rationale || "";
      const relBadge =
        relVerdict === true
          ? `<span class="status-pill status-VERIFIED" title="${escapeHtml(relReason || "Referee confirmed script tests the claimed physics")}">✓ Referee: Tests Claim</span>`
          : relVerdict === false
            ? `<span class="status-pill status-FAILED" title="${escapeHtml(relReason || "Referee judged script does not test the core claim")}">⚠ Referee: Does Not Test Claim</span>`
            : "";
      const warnings = Array.isArray(p.verification?.verification_warnings)
        ? p.verification.verification_warnings
        : [];
      const warningsHtml = warnings.length
        ? `<div class="verification-warnings"><strong>Verification Warnings:</strong><ul>${warnings
            .map((w) => `<li>${escapeHtml(w)}</li>`)
            .join("")}</ul></div>`
        : "";
      const specResults = Array.isArray(p.verification?.spec_check_results)
        ? p.verification.spec_check_results
        : [];
      const specStripHtml = specResults.length
        ? `<div class="spec-checks-strip">${specResults
            .map(
              (r) =>
                `<span class="status-pill status-${r.passed ? "VERIFIED" : "FAILED"}" title="${escapeHtml(r.detail || r.stderr || r.stdout || r.category || "")}">${r.passed ? "✓" : "✕"} ${escapeHtml(r.name)}</span>`
            )
            .join("")}</div>`
        : "";
      const canonicalEntities = Array.isArray(p.domain_payload?.canonical_entities)
        ? p.domain_payload.canonical_entities
        : [];
      const renderEntityBadgeFn =
        typeof state.domainModule?.renderEntityBadge === "function"
          ? state.domainModule.renderEntityBadge
          : null;
      const entitiesHtml =
        renderEntityBadgeFn && canonicalEntities.length
          ? `<div class="vibe-entities-strip" style="display:flex;gap:6px;flex-wrap:wrap;margin:6px 0;">${canonicalEntities
              .map((ent) => renderEntityBadgeFn(ent))
              .join("")}</div>`
          : "";

      return `
      <article class="proposal-card ${isWinner ? "winner" : ""} ${p.pruned ? "pruned" : ""}">
        <div class="proposal-header">
          <div>
            <strong>[${escapeHtml(p.proposal_id)} · Gen ${p.generation}] ${escapeHtml(p.title)}</strong>
            <div style="font-size:12px;color:var(--text-muted);">
              Author: <strong>${escapeHtml(p.author_name)}</strong>
              ${p.is_wildcard_scholar ? '<span class="badge badge-scholar">★ PhD Wildcard</span>' : ""}
              ${trackBadge}
              ${patchNote}
              · Regime: ${escapeHtml(p.physical_regime)}
            </div>
          </div>
          <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;justify-content:flex-end;">
            ${p.average_score ? `<span class="badge">Score: ${p.average_score}/10</span>` : ""}
            ${trustBadge}
            ${specBadge}
            ${relBadge}
            ${advBadge}
            ${renderProverPills(p.verification)}
          </div>
        </div>

        ${entitiesHtml}
        ${specStripHtml}
        ${warningsHtml}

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
            <strong>${escapeHtml(c.reviewer_name)} [${escapeHtml(c.severity)} · Step ${escapeHtml(c.target_step_number)}]:</strong>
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
  const proverLabels = getProverLabelMap();
  const fallbackProver = state.domainModule?.primaryProvers?.[0] || Object.keys(proverLabels)[0] || "sympy";
  el.innerHTML = list
    .map((p) => {
      const checks =
        p.verification.checks && p.verification.checks.length
          ? p.verification.checks
          : [
              {
                prover: fallbackProver,
                engine_used: fallbackProver === "sympy" ? "sympy-ast-subprocess" : fallbackProver,
                code: p.verification.code,
                status: p.verification.status,
                stdout: p.verification.stdout,
                stderr: p.verification.stderr,
                duration_ms: p.verification.duration_ms,
              },
            ];
      const trust = p.verification?.trust_level || "";
      const checkBlocks = checks
        .map(
          (c) => `
          <div style="margin-top:6px;">
            <div style="display:flex;justify-content:space-between;font-size:11px;color:var(--text-muted);margin-bottom:3px;">
              <span><strong>${escapeHtml(proverLabels[c.prover] || String(c.prover || "").toUpperCase())}</strong> via <code>${escapeHtml(c.engine_used)}</code> (${c.duration_ms} ms)</span>
              <span class="status-pill status-${escapeHtml(c.status)}">${escapeHtml(formatVerificationStatus(c.status, trust))}</span>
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
          <span class="status-pill status-${escapeHtml(p.verification.status)}">Suite: ${escapeHtml(formatVerificationStatus(p.verification.status, trust))}</span>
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
          .map((r) => {
            const prop = state.proposals[r.proposal_id];
            const trust = prop?.verification?.trust_level || "";
            return `
          <tr>
            <td><strong>${escapeHtml(r.proposal_id)}</strong></td>
            <td>${escapeHtml(r.author_name)}</td>
            <td><span class="status-pill status-${escapeHtml(r.sympy_status)}">${escapeHtml(formatVerificationStatus(r.sympy_status, trust))}</span></td>
            <td>${r.raw_average}</td>
            <td>${r.referee_penalty > 0 ? `-${r.referee_penalty}` : "0.0"}</td>
            <td><strong>${r.final_score}</strong></td>
            <td>${r.proposal_id === winnerId ? "🏆 Winner" : r.pruned ? "⛔ Pruned" : "Active"}</td>
          </tr>`;
          })
          .join("")}
      </tbody>
    </table>
  `;
}
