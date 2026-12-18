/* Virtual Physics Institute Frontend Entrypoint (ES Modules + Modals + Controls + Session Lifecycle). */

import {
  initAuthControls,
  installAuthFetch,
  refreshCompressedBlackboard,
  refreshSavedSessionsList,
} from "./api.js";
import {
  applyDecorrelationPresetToMatrix,
  buildAgentOverrideMatrix,
  collectAgentOverridesFromMatrix,
  renderAgentRoster,
  renderArxivList,
  renderChalkboardPreview,
  renderLabPreview,
  renderLibraryPreview,
  renderProposals,
  renderProverToolchains,
  renderSeminarPreview,
  renderSympyConsole,
  renderTeamPreview,
  updateDecorrelationMetricBadge,
} from "./chalkboard.js";
import { renderMapPreview, renderSpatialAvatars } from "./map.js";
import {
  forkSelectedCheckpoint,
  renderMctsPreview,
  renderMctsTree,
  runOneMctsRollout,
  setMctsControlsEnabled,
} from "./mcts.js";
import { renderFinalReport, renderReportPreview } from "./report.js";
import { connectSSE } from "./sse.js";
import {
  ACTIVE_PROJECT_STORAGE_KEY,
  TILE_META,
  appendFeedItem,
  clearTileUnread,
  composeProblemStatement,
  getActiveProject,
  markTileUnread,
  renderHeaderProject,
  renderLaunchPreview,
  renderProjectsList,
  renderSessionsPreview,
  setCancelButtonState,
  setLaunchError,
  state,
  typesetMath,
  updateLiveTicker,
  updatePhaseStepper,
} from "./state.js";

installAuthFetch();

document.addEventListener("DOMContentLoaded", async () => {
  captureEmptyStates();
  initTheme();
  initAuthControls();
  bindModalNavigation();
  bindControls();
  await loadPresets();
  await loadLatestSessionForActiveProject(switchSeq);
  handleHashNavigation();
});

/* --------------------------------------------------------------------------
 * Theme Switcher (Dark / Light)
 * -------------------------------------------------------------------------- */

function initTheme() {
  let theme = "dark";
  try {
    const saved = localStorage.getItem("vpi-theme");
    if (saved === "light" || saved === "dark") {
      theme = saved;
    } else if (window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches) {
      theme = "light";
    }
  } catch (_) {}
  applyTheme(theme);

  const btn = document.getElementById("theme-toggle");
  if (btn) {
    btn.addEventListener("click", () => {
      const curr = document.documentElement.dataset.theme === "light" ? "light" : "dark";
      applyTheme(curr === "light" ? "dark" : "light");
    });
  }
}

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  try {
    localStorage.setItem("vpi-theme", theme);
  } catch (_) {}
  const btn = document.getElementById("theme-toggle");
  if (btn) {
    btn.textContent = theme === "light" ? "🌙 Dark Mode" : "☀️ Light Mode";
  }
}

/* --------------------------------------------------------------------------
 * Modal Navigation & Hash Deep Linking
 * -------------------------------------------------------------------------- */

function bindModalNavigation() {
  document.addEventListener("click", (e) => {
    const trigger = e.target.closest("[data-open]");
    if (trigger) {
      openModal(trigger.dataset.open);
    }

    // Delegated handlers for dynamically rendered buttons (no inline `onclick`; ids stay data, never code).
    const switchBtn = e.target.closest("[data-switch-project]");
    if (switchBtn) {
      switchProject(switchBtn.dataset.switchProject);
      return;
    }
    const resumeBtn = e.target.closest("[data-resume-session]");
    if (resumeBtn) {
      resumeSessionById(resumeBtn.dataset.resumeSession);
      return;
    }
    const selectBtn = e.target.closest("[data-select-node]");
    if (selectBtn) {
      const sel = document.getElementById("fork-parent-select");
      if (sel) sel.value = selectBtn.dataset.selectNode;
    }
  });

  const overlay = document.getElementById("modal-overlay");
  const backBtn = document.getElementById("modal-back-btn");
  const closeBtn = document.getElementById("modal-close-btn");
  const prevBtn = document.getElementById("modal-prev-btn");
  const nextBtn = document.getElementById("modal-next-btn");

  if (backBtn) backBtn.addEventListener("click", closeModal);
  if (closeBtn) closeBtn.addEventListener("click", closeModal);
  if (prevBtn) prevBtn.addEventListener("click", () => stepModal(-1));
  if (nextBtn) nextBtn.addEventListener("click", () => stepModal(1));

  if (overlay) {
    overlay.addEventListener("click", (e) => {
      if (e.target === overlay) closeModal();
    });
  }

  document.addEventListener("keydown", (e) => {
    if (!state.activeModal) return;
    if (e.key === "Escape") {
      closeModal();
      return;
    }
    const tag = (document.activeElement && document.activeElement.tagName) || "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    if (e.key === "ArrowLeft") stepModal(-1);
    if (e.key === "ArrowRight") stepModal(1);
  });

  window.addEventListener("hashchange", handleHashNavigation);
}

function handleHashNavigation() {
  const raw = (window.location.hash || "").replace(/^#\/?/, "").trim();
  if (!raw) {
    if (state.activeModal) closeModal({ skipHash: true });
    return;
  }
  if (TILE_META.some((t) => t.id === raw)) {
    openModal(raw, { skipHash: true });
  }
}

function openModal(tileId, opts = {}) {
  const meta = TILE_META.find((t) => t.id === tileId);
  if (!meta) return;

  state.activeModal = tileId;
  clearTileUnread(tileId);

  const overlay = document.getElementById("modal-overlay");
  const crumb = document.getElementById("modal-crumb");
  const title = document.getElementById("modal-title");
  if (crumb) crumb.textContent = meta.title;
  if (title) title.textContent = `${meta.icon} ${meta.title}`;

  document.querySelectorAll(".modal-panel").forEach((panel) => {
    panel.classList.toggle("active", panel.dataset.modal === tileId);
  });

  if (overlay) overlay.classList.remove("hidden");
  document.body.classList.add("modal-open");

  if (!opts.skipHash) {
    try {
      history.replaceState(null, "", `#/${tileId}`);
    } catch (_) {
      window.location.hash = `#/${tileId}`;
    }
  }

  if (tileId === "chalkboard") {
    typesetMath(document.getElementById("proposals-container"));
  } else if (tileId === "report") {
    typesetMath(document.getElementById("report-container"));
  } else if (tileId === "help") {
    typesetMath(document.getElementById("help-content-container"));
  } else if (tileId === "lab") {
    refreshCompressedBlackboard();
  } else if (tileId === "sessions") {
    refreshSavedSessionsList();
  }
}

function closeModal(opts = {}) {
  state.activeModal = null;
  const overlay = document.getElementById("modal-overlay");
  if (overlay) overlay.classList.add("hidden");
  document.body.classList.remove("modal-open");
  document.querySelectorAll(".modal-panel").forEach((panel) => {
    panel.classList.remove("active");
  });

  if (!opts.skipHash) {
    try {
      history.replaceState(null, "", "#/");
    } catch (_) {
      window.location.hash = "";
    }
  }
}

function stepModal(delta) {
  const idx = TILE_META.findIndex((t) => t.id === state.activeModal);
  const nextIdx = (Math.max(0, idx) + delta + TILE_META.length) % TILE_META.length;
  openModal(TILE_META[nextIdx].id);
}

/* --------------------------------------------------------------------------
 * Controls & Session Lifecycle
 * -------------------------------------------------------------------------- */

function bindControls() {
  const problemInput = document.getElementById("problem-input");
  const providerSelect = document.getElementById("provider-select");
  const providerExtra = document.getElementById("provider-extra");
  const decorrSelect = document.getElementById("decorrelation-select");
  const budgetPreset = document.getElementById("budget-preset");
  const budgetInput = document.getElementById("budget-input");
  const searchModeSelect = document.getElementById("search-mode-select");
  const mctsRolloutsInput = document.getElementById("mcts-rollouts-input");

  if (problemInput) {
    problemInput.addEventListener("input", renderLaunchPreview);
  }

  if (providerSelect) {
    providerSelect.addEventListener("change", () => {
      if (providerExtra) {
        providerExtra.classList.toggle("hidden", providerSelect.value === "benchmark");
      }
      if (decorrSelect && decorrSelect.value === "uniform") {
        applyDecorrelationPresetToMatrix("uniform");
      }
      renderLaunchPreview();
    });
  }

  if (decorrSelect) {
    decorrSelect.addEventListener("change", () => {
      applyDecorrelationPresetToMatrix(decorrSelect.value);
    });
  }

  if (budgetPreset) {
    budgetPreset.addEventListener("change", () => {
      if (budgetPreset.value !== "custom" && budgetInput) {
        budgetInput.value = budgetPreset.value;
        updateBudgetHeaderPreview();
        renderLaunchPreview();
      }
    });
  }

  if (budgetInput) {
    budgetInput.addEventListener("input", () => {
      updateBudgetHeaderPreview();
      renderLaunchPreview();
    });
  }

  if (searchModeSelect) searchModeSelect.addEventListener("change", renderLaunchPreview);
  if (mctsRolloutsInput) mctsRolloutsInput.addEventListener("input", renderLaunchPreview);

  const bindClick = (id, fn) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("click", fn);
  };
  bindClick("start-btn", startNewSession);
  bindClick("step-btn", stepNextPhase);
  bindClick("cancel-btn", cancelActiveSession);
  bindClick("directive-btn", sendDirective);
  bindClick("mcts-rollout-btn", runOneMctsRollout);
  bindClick("fork-branch-btn", forkSelectedCheckpoint);
  bindClick("refresh-sessions-btn", refreshSavedSessionsList);
  bindClick("btn-toggle-new-project", () => {
    document.getElementById("new-project-drawer")?.classList.toggle("hidden");
  });
  bindClick("btn-cancel-new-project", closeNewProjectForm);
  bindClick("btn-save-project", createProject);

  const addDrawer = document.getElementById("add-researcher-drawer");
  const toggleAddBtn = document.getElementById("btn-toggle-add-researcher");
  if (toggleAddBtn && addDrawer) {
    toggleAddBtn.addEventListener("click", () => {
      addDrawer.classList.toggle("hidden");
    });
  }

  const cancelAddBtn = document.getElementById("btn-cancel-add-researcher");
  if (cancelAddBtn && addDrawer) {
    cancelAddBtn.addEventListener("click", () => {
      addDrawer.classList.add("hidden");
    });
  }

  const saveResearcherBtn = document.getElementById("btn-save-researcher");
  if (saveResearcherBtn) {
    saveResearcherBtn.addEventListener("click", async () => {
      const agent_id = document.getElementById("new-agent-id")?.value.trim().toLowerCase();
      const name = document.getElementById("new-agent-name")?.value.trim();
      const role_title = document.getElementById("new-agent-role")?.value.trim();
      const specialty = document.getElementById("new-agent-specialty")?.value.trim();
      const home_zone = document.getElementById("new-agent-zone")?.value || "chalkboard";
      const role = document.getElementById("new-agent-team-role")?.value || "proposer";
      const initials = document.getElementById("new-agent-initials")?.value.trim().toUpperCase() || (name ? name.slice(0, 2).toUpperCase() : "AG");
      const avatar_color = document.getElementById("new-agent-color")?.value || "#38bdf8";
      const is_scholar = Boolean(document.getElementById("new-agent-scholar")?.checked);

      if (!agent_id || !name || !role_title || !specialty) {
        window.alert("Please provide Agent ID, Full Name, Role Title, and Specialty.");
        return;
      }

      try {
        const resp = await fetch("/api/researchers", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            agent_id,
            name,
            role_title,
            specialty,
            home_zone,
            role,
            initials,
            avatar_color,
            is_scholar,
          }),
        });
        if (!resp.ok) {
          const err = await resp.json();
          window.alert(`Failed to add researcher: ${err.detail || resp.statusText}`);
          return;
        }
        if (addDrawer) addDrawer.classList.add("hidden");
        const idInput = document.getElementById("new-agent-id");
        if (idInput) idInput.value = "";
        const nameInput = document.getElementById("new-agent-name");
        if (nameInput) nameInput.value = "";
        const roleInput = document.getElementById("new-agent-role");
        if (roleInput) roleInput.value = "";
        const specInput = document.getElementById("new-agent-specialty");
        if (specInput) specInput.value = "";
        const initInput = document.getElementById("new-agent-initials");
        if (initInput) initInput.value = "";
        await loadPresets();
      } catch (err) {
        window.alert(`Error saving researcher: ${err.message}`);
      }
    });
  }

  const restoreRosterBtn = document.getElementById("btn-restore-roster");
  if (restoreRosterBtn) {
    restoreRosterBtn.addEventListener("click", async () => {
      if (!window.confirm("Restore canonical 6-agent default team?")) return;
      try {
        const resp = await fetch("/api/researchers/restore-defaults", { method: "POST" });
        if (!resp.ok) {
          const err = await resp.json();
          window.alert(`Failed to restore default team: ${err.detail || resp.statusText}`);
          return;
        }
        await loadPresets();
      } catch (err) {
        window.alert(`Error restoring defaults: ${err.message}`);
      }
    });
  }

  const rosterContainer = document.getElementById("agent-roster");
  if (rosterContainer) {
    rosterContainer.addEventListener("click", async (e) => {
      const btn = e.target.closest(".btn-deactivate-agent");
      if (!btn) return;
      const aid = btn.dataset.agentId;
      if (!aid) return;
      if (!window.confirm(`Deactivate researcher '${aid}'?`)) return;
      try {
        const resp = await fetch(`/api/researchers/${encodeURIComponent(aid)}`, { method: "DELETE" });
        if (!resp.ok) {
          const err = await resp.json();
          window.alert(`Failed to deactivate researcher: ${err.detail || resp.statusText}`);
          return;
        }
        await loadPresets();
      } catch (err) {
        window.alert(`Error deactivating researcher: ${err.message}`);
      }
    });
  }
}

function updateBudgetHeaderPreview() {
  const input = document.getElementById("budget-input");
  const b = Math.max(4, Math.min(250, parseInt((input && input.value) || "25", 10)));
  const qEl = document.getElementById("metric-quota");
  if (qEl) qEl.textContent = `${b} / agent`;
  if (!state.sessionId) {
    const agentCount = state.rosterList.length || 6;
    const tEl = document.getElementById("metric-total-calls");
    if (tEl) tEl.textContent = `0 / ${b * agentCount}`;
  }
}

async function loadPresets() {
  const resp = await fetch("/api/presets");
  const data = await resp.json();
  state.provers = data.provers || {};
  state.decorrelationPresets = data.decorrelation_presets || {};
  state.rosterList = data.roster || [];

  await loadProjects();

  renderProverToolchains(state.provers);
  if (data.storage && data.storage.backend) {
    const stText = data.storage.backend === "postgresql" ? "PostgreSQL" : "SQLite WAL";
    const stEl = document.getElementById("metric-storage");
    if (stEl) stEl.textContent = stText;
    const descEl = document.getElementById("sessions-storage-desc");
    if (descEl) {
      descEl.textContent = `Backend: ${stText} (${data.storage.location || ""}) — Rehydrate any session & budget ledger across restarts.`;
    }
  }

  resetAgentsFromRoster();
  buildAgentOverrideMatrix();
  applyDecorrelationPresetToMatrix("uniform");
  renderSpatialAvatars();
  renderAgentRoster();
  await refreshSavedSessionsList();
  updateAllTilePreviews();
}

async function startNewSession() {
  if (state.eventSource) {
    state.eventSource.close();
    state.eventSource = null;
  }

  const projectId = state.activeProjectId;
  if (!projectId) {
    window.alert("Select or create a project first.");
    return;
  }
  // Seeded projects share their id with the benchmark preset key. A new project uses its own id,
  // so the backend treats it as a custom problem instead of replaying a canned preset blueprint.
  const scenarioKey = projectId;
  const problem = document.getElementById("problem-input").value.trim();
  const budgetPerAgent = Math.max(4, Math.min(250, parseInt(document.getElementById("budget-input").value || "25", 10)));
  const maxGenerations = parseInt(document.getElementById("max-gen-input").value || "2", 10);
  const searchMode = document.getElementById("search-mode-select").value || "mcts";
  const mctsRollouts = Math.max(1, Math.min(30, parseInt(document.getElementById("mcts-rollouts-input").value || "3", 10)));
  const autoRun = document.getElementById("autorun-toggle").checked;
  const provider = document.getElementById("provider-select").value;
  const model = document.getElementById("model-input").value.trim();
  const apiKey = document.getElementById("apikey-input").value.trim();
  const decorrelationPreset = document.getElementById("decorrelation-select").value;
  const agentOverrides = collectAgentOverridesFromMatrix(decorrelationPreset);

  resetSessionUI(budgetPerAgent);

  const resp = await fetch("/api/sessions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      problem,
      scenario_key: scenarioKey,
      project_id: projectId,
      budget_per_agent: budgetPerAgent,
      max_generations: maxGenerations,
      search_mode: searchMode,
      mcts_rollouts: mctsRollouts,
      auto_run: autoRun,
      llm_config: { provider, model, api_key: apiKey },
      decorrelation_preset: decorrelationPreset,
      agent_llm_overrides: agentOverrides,
    }),
  });

  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const err = await resp.json();
      if (typeof err.detail === "string") detail = err.detail;
      else if (Array.isArray(err.detail)) detail = err.detail.map((d) => d.msg).join("; ");
    } catch (_) {}
    appendFeedItem("Session launch failed", detail, false);
    setLaunchError(`Session launch failed: ${detail}`);
    window.alert(`Session launch failed: ${detail}`);
    return;
  }

  const snap = await resp.json();
  hydrateUIFromSnapshot(snap, autoRun);
  await refreshSavedSessionsList();
  connectSSE(state.sessionId);

  if (autoRun && state.activeModal === "launch") {
    closeModal();
  }
}

function resetSessionUI(budgetPerAgent) {
  const agentCount = state.rosterList.length || 6;
  state.eventCount = 0;
  state.papers = [];
  state.proposals = {};
  state.critiques = [];
  state.leaderboard = [];
  state.winningProposalId = null;
  state.mctsTree = { total_nodes: 0, nodes: [], best_node_id: null };
  state.report = null;
  state.totalCallsUsed = 0;
  state.totalCapacity = budgetPerAgent * agentCount;

  document.getElementById("event-feed").innerHTML = "";
  document.getElementById("event-counter").textContent = "0 events";
  document.getElementById("metric-quota").textContent = `${budgetPerAgent} / agent`;
  document.getElementById("metric-total-calls").textContent = `0 / ${state.totalCapacity}`;
  document.getElementById("proposals-container").innerHTML = '<p class="empty-hint">Formulating ansätze...</p>';
  document.getElementById("sympy-console").innerHTML = '<p class="empty-hint">Waiting for Phase 2 verification...</p>';
  document.getElementById("leaderboard-container").innerHTML = '<p class="empty-hint">Waiting for Phase 4 rubric vote...</p>';
  document.getElementById("report-container").innerHTML =
    '<div class="empty-state"><h3>Dual-Format Publication Pending</h3><p>Report publishes upon Phase 5 completion.</p></div>';
  const tickerReportBtn = document.getElementById("ticker-report-btn");
  if (tickerReportBtn) tickerReportBtn.classList.add("hidden");
  setLaunchError(null);
  TILE_META.forEach((t) => clearTileUnread(t.id));
  updateAllTilePreviews();
}

async function cancelActiveSession() {
  if (!state.sessionId) return;
  const cancelBtn = document.getElementById("cancel-btn");
  if (cancelBtn) cancelBtn.disabled = true;
  const resp = await fetch(`/api/sessions/${state.sessionId}/cancel`, { method: "POST" });
  if (!resp.ok) {
    if (cancelBtn) cancelBtn.disabled = false;
    appendFeedItem("Cancel request failed", `HTTP ${resp.status}`, false);
    return;
  }
  const data = await resp.json();
  setCancelButtonState(false);
  const stepBtn = document.getElementById("step-btn");
  if (stepBtn && data.session && data.session.phase !== "completed") {
    stepBtn.disabled = false;
  }
  await refreshSavedSessionsList();
}

async function stepNextPhase() {
  if (!state.sessionId) return;
  const btn = document.getElementById("step-btn");
  btn.disabled = true;
  setLaunchError(null);
  const resp = await fetch(`/api/sessions/${state.sessionId}/advance`, { method: "POST" });
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const err = await resp.json();
      if (typeof err.detail === "string") detail = err.detail;
    } catch (_) {}
    appendFeedItem("Cannot advance phase manually", detail, false);
    setLaunchError(`Phase advance failed: ${detail}`);
    updateLiveTicker(`Phase advance failed: ${detail}`);
    markTileUnread("seminar");
    if (resp.status !== 409) btn.disabled = false;
    return;
  }
  const snap = await resp.json();
  if (snap.phase !== "completed") {
    btn.disabled = false;
  }
}

async function sendDirective() {
  if (!state.sessionId) return;
  const input = document.getElementById("directive-input");
  const val = input.value.trim();
  if (!val) return;
  input.value = "";
  await fetch(`/api/sessions/${state.sessionId}/directive`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ directive: val }),
  });
}

function hydrateUIFromSnapshot(snap, autoRun = false) {
  state.sessionId = snap.session_id;
  state.phase = snap.phase;
  state.generation = snap.generation;
  state.budgetPerAgent = snap.budget_per_agent;
  state.totalCallsUsed = snap.total_calls_used;
  state.totalCapacity = snap.total_session_capacity;
  state.papers = snap.papers || [];
  state.critiques = snap.critiques || [];
  state.proposals = {};
  (snap.proposals || []).forEach((p) => {
    state.proposals[p.proposal_id] = p;
  });
  state.winningProposalId = snap.winning_proposal_id || null;
  state.mctsTree = snap.mcts_tree || { total_nodes: 0, nodes: [], best_node_id: null };
  state.report = snap.report || null;

  document.getElementById("metric-gen").textContent = `Gen ${snap.generation}`;
  document.getElementById("metric-quota").textContent = `${snap.budget_per_agent} / agent`;
  document.getElementById("metric-total-calls").textContent = `${snap.total_calls_used} / ${snap.total_session_capacity}`;
  updatePhaseStepper(snap.phase);
  updateDecorrelationMetricBadge(snap.decorrelation);

  state.agents = {};
  (snap.agents || []).forEach((a) => {
    state.agents[a.profile.agent_id] = a;
  });
  renderSpatialAvatars();
  renderAgentRoster();
  renderArxivList();
  renderProposals(snap.winning_proposal_id);
  renderSympyConsole();
  renderMctsTree();
  if (state.report) {
    renderFinalReport();
    const tickerBtn = document.getElementById("ticker-report-btn");
    if (tickerBtn) tickerBtn.classList.remove("hidden");
  }

  const done = snap.phase === "completed";
  document.getElementById("step-btn").disabled = autoRun || done;
  setCancelButtonState(Boolean(autoRun && !done && !snap.failure_reason));
  setLaunchError(snap.failure_reason || null);
  document.getElementById("directive-input").disabled = false;
  document.getElementById("directive-btn").disabled = false;
  setMctsControlsEnabled(true);
  updateAllTilePreviews();
}

async function resumeSessionById(sid) {
  if (!sid) return;
  if (state.eventSource) {
    state.eventSource.close();
    state.eventSource = null;
  }
  const autorunEl = document.getElementById("autorun-toggle");
  const autoRun = autorunEl ? autorunEl.checked : false;
  const resp = await fetch(`/api/sessions/${sid}/resume?auto_run=${autoRun}`, { method: "POST" });
  if (!resp.ok) return;
  const snap = await resp.json();
  resetSessionUI(snap.budget_per_agent);
  hydrateUIFromSnapshot(snap, autoRun);
  connectSSE(sid);
  closeModal();
}

function updateAllTilePreviews() {
  renderLaunchPreview();
  renderMapPreview();
  renderTeamPreview();
  renderChalkboardPreview();
  renderMctsPreview();
  renderLabPreview();
  renderSeminarPreview();
  renderLibraryPreview();
  renderReportPreview();
  renderSessionsPreview();
}

/* --------------------------------------------------------------------------
 * Projects: loading, switching, creation
 * -------------------------------------------------------------------------- */

// Incremented on every project switch so slow responses from a previous switch can be discarded.
let switchSeq = 0;

// Containers whose renderers return early on empty data, so they never clear stale content themselves.
const EMPTY_STATE_IDS = [
  "speech-banner",
  "proposals-container",
  "mcts-tree-container",
  "mcts-status-note",
  "sympy-console",
  "compressed-preview",
  "event-feed",
  "leaderboard-container",
  "arxiv-list",
  "report-container",
  "fork-parent-select",
  "fork-author-select",
];
const emptyStates = {};

function captureEmptyStates() {
  EMPTY_STATE_IDS.forEach((id) => {
    const el = document.getElementById(id);
    if (el) emptyStates[id] = el.innerHTML;
  });
}

function restoreEmptyStates() {
  EMPTY_STATE_IDS.forEach((id) => {
    const el = document.getElementById(id);
    if (el && id in emptyStates) el.innerHTML = emptyStates[id];
  });
}

function resetAgentsFromRoster() {
  state.agents = {};
  state.rosterList.forEach((prof) => {
    state.agents[prof.agent_id] = {
      profile: prof,
      current_zone: prof.home_zone,
      status_text: "Standing by",
      calls_used: 0,
      max_calls: 25,
      assigned_provider: "benchmark",
      assigned_model: "benchmark-sim",
      model_family: "benchmark-sim",
    };
  });
}

async function loadProjects() {
  const resp = await fetch("/api/projects");
  if (!resp.ok) {
    appendFeedItem("Failed to load projects", `HTTP ${resp.status}`, false);
    return;
  }
  const data = await resp.json();
  state.projects = Array.isArray(data) ? data : data.projects || [];

  let stored = null;
  try {
    stored = localStorage.getItem(ACTIVE_PROJECT_STORAGE_KEY);
  } catch (_) {}
  const known = (id) => Boolean(id) && state.projects.some((p) => p.project_id === id);
  const activeId = [state.activeProjectId, stored].find(known) || (state.projects[0] && state.projects[0].project_id);

  if (activeId) {
    selectProject(activeId);
  } else {
    state.activeProjectId = null;
    renderHeaderProject();
    renderProjectsList();
  }
}

function selectProject(id) {
  state.activeProjectId = id;
  try {
    localStorage.setItem(ACTIVE_PROJECT_STORAGE_KEY, id);
  } catch (_) {}
  renderHeaderProject();
  renderProjectsList();
  const problemInput = document.getElementById("problem-input");
  if (problemInput) problemInput.value = composeProblemStatement(getActiveProject());
  renderLaunchPreview();
}

async function switchProject(id) {
  if (!id || !state.projects.some((p) => p.project_id === id)) return;
  const seq = ++switchSeq;
  if (state.eventSource) {
    state.eventSource.close();
    state.eventSource = null;
  }
  selectProject(id);
  clearSessionContext();
  if (state.activeModal === "projects") closeModal();
  await refreshSavedSessionsList();
  if (seq !== switchSeq) return;
  await loadLatestSessionForActiveProject(seq);
}

function clearSessionContext() {
  const budget = parseInt(document.getElementById("budget-input")?.value || "25", 10) || 25;
  state.sessionId = null;
  state.phase = "idle";
  state.generation = 1;
  state.budgetPerAgent = budget;
  state.lastEventSeq = 0;

  resetSessionUI(budget);
  restoreEmptyStates();
  resetAgentsFromRoster();

  const genEl = document.getElementById("metric-gen");
  if (genEl) genEl.textContent = "—";
  updatePhaseStepper("idle");
  const stepBtn = document.getElementById("step-btn");
  if (stepBtn) stepBtn.disabled = true;
  ["directive-input", "fork-directive-input"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.value = "";
  });
  const directiveInput = document.getElementById("directive-input");
  if (directiveInput) directiveInput.disabled = true;
  const directiveBtn = document.getElementById("directive-btn");
  if (directiveBtn) directiveBtn.disabled = true;
  setCancelButtonState(false);
  setMctsControlsEnabled(false);

  // Re-applying a preset would wipe a user-entered custom matrix, so only touch the badge in that case.
  const decorrSelect = document.getElementById("decorrelation-select");
  if (decorrSelect && decorrSelect.value === "custom_per_agent") {
    const decEl = document.getElementById("metric-decorrelation");
    if (decEl) decEl.textContent = "Custom (per-agent)";
  } else if (decorrSelect) {
    applyDecorrelationPresetToMatrix(decorrSelect.value);
  }

  renderSpatialAvatars();
  renderAgentRoster();
  const project = getActiveProject();
  updateLiveTicker(project ? `Project: ${project.title}` : "Select or create a project to begin.");
  updateAllTilePreviews();
}

async function loadLatestSessionForActiveProject(seq) {
  const latest = state.savedSessions[0];
  if (!latest) return;
  const resp = await fetch(`/api/sessions/${encodeURIComponent(latest.session_id)}`);
  if (!resp.ok || seq !== switchSeq) return;
  const snap = await resp.json();
  if (seq !== switchSeq) return;
  resetSessionUI(snap.budget_per_agent);
  hydrateUIFromSnapshot(snap, false);
  connectSSE(latest.session_id);
}

function closeNewProjectForm() {
  ["title", "question", "boundary", "symmetries", "constraints"].forEach((suffix) => {
    const el = document.getElementById(`new-project-${suffix}`);
    if (el) el.value = "";
  });
  const errEl = document.getElementById("new-project-error");
  if (errEl) {
    errEl.textContent = "";
    errEl.classList.add("hidden");
  }
  document.getElementById("new-project-drawer")?.classList.add("hidden");
}

async function createProject() {
  const val = (suffix) => document.getElementById(`new-project-${suffix}`)?.value.trim() || "";
  const errEl = document.getElementById("new-project-error");
  const saveBtn = document.getElementById("btn-save-project");
  const showError = (msg) => {
    if (!errEl) return;
    errEl.textContent = msg;
    errEl.classList.remove("hidden");
  };

  const title = val("title");
  const coreQuestion = val("question");
  if (!title || !coreQuestion) {
    showError("Title and core question are required.");
    return;
  }

  if (saveBtn) saveBtn.disabled = true;
  try {
    const resp = await fetch("/api/projects", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title,
        core_question: coreQuestion,
        boundary_conditions: val("boundary"),
        symmetries: val("symmetries"),
        known_constraints: val("constraints"),
      }),
    });
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try {
        const err = await resp.json();
        if (typeof err.detail === "string") detail = err.detail;
        else if (Array.isArray(err.detail)) detail = err.detail.map((d) => d.msg).join("; ");
      } catch (_) {}
      showError(`Could not create project: ${detail}`);
      return;
    }
    const created = await resp.json();
    closeNewProjectForm();
    await loadProjects();
    await switchProject(created.project.project_id);
  } catch (_) {
    showError("Could not create project: network error.");
  } finally {
    if (saveBtn) saveBtn.disabled = false;
  }
}
