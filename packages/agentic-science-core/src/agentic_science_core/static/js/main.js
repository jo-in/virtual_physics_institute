/* Virtual Physics Institute Frontend Entrypoint (ES Modules + Modals + Controls + Session Lifecycle). */

import {
  downloadAuthenticatedFile,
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
  renderConstraintSpecPanel,
  renderLabPreview,
  renderLeaderboard,
  renderLemmaGraphPanel,
  renderLibraryPreview,
  renderProposals,
  renderProverToolchains,
  renderScratchpadConsole,
  renderSeminarPreview,
  renderSimulatedBanner,
  renderSympyConsole,
  renderTeamPreview,
  renderTriangulationPanel,
  restoreModelMatrixFromStorage,
  saveModelMatrixToStorage,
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
  applyDomainManifest,
  clearTileUnread,
  composeProblemStatement,
  escapeHtml,
  getActiveProject,
  markTileUnread,
  renderActiveDirectives,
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
  updateRecoveryControls,
} from "./state.js";

installAuthFetch();

async function loadDomainManifest() {
  try {
    const resp = await fetch("/api/domain/manifest");
    if (!resp.ok) return;
    const manifest = await resp.json();
    applyDomainManifest(manifest);
    const modUrl = manifest?.frontend_module_url;
    if (typeof modUrl === "string" && /^\/static\/[a-zA-Z0-9_./-]+\.js$/.test(modUrl)) {
      const mod = await import(modUrl);
      if (typeof mod.initDomainModule === "function") {
        mod.initDomainModule(manifest);
      }
    }
  } catch (_) {
    // Domain manifest loading is best-effort; fallback defaults remain active.
  }
}

document.addEventListener("DOMContentLoaded", async () => {
  captureEmptyStates();
  initTheme();
  await loadDomainManifest();
  await initAuthControls();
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
    const deleteProjBtn = e.target.closest("[data-delete-project]");
    if (deleteProjBtn) {
      openDeleteProjectDialog(
        deleteProjBtn.dataset.deleteProject,
        deleteProjBtn.dataset.deleteProjectTitle || deleteProjBtn.dataset.deleteProject
      );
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
    const approveSpecBtn = e.target.closest("[data-approve-spec]");
    if (approveSpecBtn) {
      approveConstraintSpec(approveSpecBtn);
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
    const deleteDialog = document.getElementById("delete-project-dialog");
    if (e.key === "Escape" && deleteDialog && !deleteDialog.classList.contains("hidden")) {
      closeDeleteProjectDialog();
      return;
    }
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
    typesetMath(document.getElementById("chalkboard-insights"));
    typesetMath(document.getElementById("proposals-container"));
  } else if (tileId === "library") {
    typesetMath(document.getElementById("arxiv-list"));
  } else if (tileId === "report") {
    typesetMath(document.getElementById("report-container"));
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
  const beamWidthInput = document.getElementById("beam-width-input");

  if (problemInput) {
    problemInput.addEventListener("input", renderLaunchPreview);
  }

  if (providerSelect) {
    const syncProviderFields = () => {
      const val = providerSelect.value;
      if (providerExtra) {
        providerExtra.classList.toggle("hidden", val === "benchmark");
      }
      const baseWrap = document.getElementById("baseurl-wrap");
      if (baseWrap) {
        baseWrap.classList.toggle("hidden", val !== "openai_compatible" && val !== "ollama");
      }
      updateBenchmarkSimNote();
    };
    syncProviderFields();
    providerSelect.addEventListener("change", () => {
      syncProviderFields();
      clearTestConnectionStatus();
      if (decorrSelect && decorrSelect.value === "uniform") {
        applyDecorrelationPresetToMatrix("uniform");
      }
      renderLaunchPreview();
    });
    syncProviderFields();
  }

  ["model-input", "apikey-input", "baseurl-input"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("input", clearTestConnectionStatus);
  });

  if (decorrSelect) {
    decorrSelect.addEventListener("change", () => {
      clearTestConnectionStatus();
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

  if (searchModeSelect) {
    searchModeSelect.addEventListener("change", () => {
      syncSearchModeParamControls();
      renderLaunchPreview();
    });
  }
  if (mctsRolloutsInput) mctsRolloutsInput.addEventListener("input", renderLaunchPreview);
  if (beamWidthInput) beamWidthInput.addEventListener("input", renderLaunchPreview);
  [
    "budget-policy-select",
    "derivation-mode-select",
    "scratchpad-turns-input",
    "phase0-spec-toggle",
    "triangulation-toggle",
    "skip-ste100-toggle",
  ].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("change", renderLaunchPreview);
  });
  syncSearchModeParamControls();

  const projectsListEl = document.getElementById("projects-list");
  if (projectsListEl) {
    projectsListEl.addEventListener("change", async (e) => {
      const sel = e.target.closest("[data-project-search-mode]");
      if (!sel) return;
      const pid = sel.dataset.projectSearchMode;
      const nextMode = sel.value;
      const prevProj = state.projects.find((p) => p.project_id === pid);
      const prevMode = (prevProj && prevProj.search_mode) || "mcts";
      try {
        const resp = await fetch(`/api/projects/${encodeURIComponent(pid)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ search_mode: nextMode }),
        });
        if (!resp.ok) {
          sel.value = prevMode;
          let detail = `HTTP ${resp.status}`;
          try {
            const err = await resp.json();
            if (typeof err.detail === "string") detail = err.detail;
          } catch (_) {}
          appendFeedItem("Failed to update project search strategy", detail, false);
          return;
        }
        const data = await resp.json();
        if (data.project) {
          state.projects = state.projects.map((p) => (p.project_id === pid ? data.project : p));
          if (pid === state.activeProjectId) {
            const launchMode = document.getElementById("search-mode-select");
            if (launchMode) {
              launchMode.value = data.project.search_mode || "mcts";
              syncSearchModeParamControls();
              renderLaunchPreview();
            }
          }
        }
      } catch (_) {
        sel.value = prevMode;
        appendFeedItem("Failed to update project search strategy", "Network error", false);
      }
    });
  }

  const bindClick = (id, fn) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("click", fn);
  };
  bindClick("start-btn", startNewSession);
  bindClick("resume-btn", resumeActiveSession);
  bindClick("ticker-resume-btn", resumeActiveSession);
  bindClick("partial-report-btn", compilePartialReport);
  bindClick("test-connection-btn", testLLMConnection);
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
  bindClick("btn-cancel-delete-project", closeDeleteProjectDialog);
  bindClick("btn-confirm-delete-project", confirmDeleteProject);
  bindClick("btn-add-paper-url", addReferencePaperByUrl);

  const deleteDialogEl = document.getElementById("delete-project-dialog");
  if (deleteDialogEl) {
    deleteDialogEl.addEventListener("click", (e) => {
      if (e.target === deleteDialogEl) closeDeleteProjectDialog();
    });
  }

  const addPaperInput = document.getElementById("add-paper-url-input");
  if (addPaperInput) {
    addPaperInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        addReferencePaperByUrl();
      }
    });
  }

  const arxivListEl = document.getElementById("arxiv-list");
  if (arxivListEl) {
    arxivListEl.addEventListener("click", (e) => {
      const inspectBtn = e.target.closest("[data-inspect-extraction]");
      if (inspectBtn) {
        inspectReferenceExtraction(inspectBtn.dataset.inspectExtraction);
        return;
      }
      const extractBtn = e.target.closest("[data-extract-latex]");
      if (extractBtn) {
        extractReferenceLatex(extractBtn.dataset.extractLatex, extractBtn);
        return;
      }
      const btn = e.target.closest("[data-remove-paper]");
      if (btn) removeLibraryPaper(btn.dataset);
    });
  }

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
        await refreshRosterOnly();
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
        await refreshRosterOnly();
      } catch (err) {
        window.alert(`Error restoring defaults: ${err.message}`);
      }
    });
  }

  const reportContainer = document.getElementById("report-container");
  if (reportContainer) {
    reportContainer.addEventListener("click", async (e) => {
      const resumeBtn = e.target.closest("[data-resume-active-session]");
      if (resumeBtn) {
        await resumeActiveSession();
        return;
      }
      const btn = e.target.closest("[data-download-report]");
      if (!btn) return;
      const url = btn.dataset.downloadReport;
      const filename = btn.dataset.downloadFilename || "report.md";
      if (!url) return;
      btn.disabled = true;
      try {
        await downloadAuthenticatedFile(url, filename);
      } catch (err) {
        appendFeedItem("Report Download Failed", err?.message || "Could not download report.", false);
      } finally {
        btn.disabled = false;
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
        await refreshRosterOnly();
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

async function refreshRosterOnly() {
  let resp;
  try {
    resp = await fetch("/api/presets");
  } catch (_) {
    return;
  }
  if (!resp.ok) return;
  let data;
  try {
    data = await resp.json();
  } catch (_) {
    return;
  }
  state.decorrelationPresets = data.decorrelation_presets || state.decorrelationPresets;
  const newRoster = data.roster || [];

  // Snapshot active decorrelation preset and per-agent overrides before rebuilding the matrix.
  const sel = document.getElementById("decorrelation-select");
  const activePreset = sel?.value || "uniform";
  const savedOverrides = {};
  state.rosterList.forEach((prof) => {
    const aid = prof.agent_id;
    const pEl = document.getElementById(`ovr-prov-${aid}`);
    const mEl = document.getElementById(`ovr-model-${aid}`);
    const bEl = document.getElementById(`ovr-base-${aid}`);
    const kEl = document.getElementById(`ovr-key-${aid}`);
    if (pEl || mEl || bEl || kEl) {
      savedOverrides[aid] = {
        provider: pEl?.value || "",
        model: mEl?.value || "",
        base_url: bEl?.value || "",
        api_key: kEl?.value || "",
      };
    }
  });

  state.rosterList = newRoster;

  // Preserve active/completed call counts and zone positions for surviving agents.
  const prevAgents = state.agents || {};
  const nextAgents = {};
  newRoster.forEach((prof) => {
    const existing = prevAgents[prof.agent_id];
    if (existing) {
      nextAgents[prof.agent_id] = { ...existing, profile: prof };
    } else {
      nextAgents[prof.agent_id] = {
        profile: prof,
        current_zone: prof.home_zone,
        status_text: "Standing by",
        calls_used: 0,
        max_calls: state.budgetPerAgent || 25,
        assigned_provider: "benchmark",
        assigned_model: "benchmark-sim",
        model_family: "benchmark-sim",
      };
    }
  });
  state.agents = nextAgents;

  buildAgentOverrideMatrix();
  if (sel) sel.value = activePreset;
  if (activePreset === "custom_per_agent") {
    const defaultProv = document.getElementById("provider-select")?.value || "benchmark";
    const defaultModel = document.getElementById("model-input")?.value.trim() || "";
    const families = new Set();
    state.rosterList.forEach((prof) => {
      const aid = prof.agent_id;
      const ovr = savedOverrides[aid];
      const pEl = document.getElementById(`ovr-prov-${aid}`);
      const mEl = document.getElementById(`ovr-model-${aid}`);
      const bEl = document.getElementById(`ovr-base-${aid}`);
      const kEl = document.getElementById(`ovr-key-${aid}`);
      const prov = ovr?.provider || defaultProv;
      const mod = ovr ? ovr.model : defaultModel || (prov === "benchmark" ? "benchmark-sim" : "");
      if (pEl && Array.from(pEl.options).some((opt) => opt.value === prov)) pEl.value = prov;
      if (mEl) mEl.value = mod;
      if (bEl) {
        bEl.value = ovr?.base_url || "";
        bEl.classList.toggle("hidden", (pEl?.value || prov) !== "openai_compatible" && (pEl?.value || prov) !== "ollama");
      }
      if (kEl && ovr?.api_key) kEl.value = ovr.api_key;
      if (state.agents[aid]) {
        state.agents[aid].assigned_provider = pEl?.value || prov;
        state.agents[aid].assigned_model = mEl?.value.trim() || pEl?.value || prov;
      }
      families.add(pEl?.value || prov);
    });
    const decEl = document.getElementById("metric-decorrelation");
    if (decEl) decEl.textContent = `${families.size} families (custom per agent)`;
    saveModelMatrixToStorage();
  } else {
    applyDecorrelationPresetToMatrix(activePreset, { persist: true });
  }

  renderSpatialAvatars();
  renderAgentRoster();
  renderTeamPreview();
  updateBudgetHeaderPreview();
}

async function loadPresets() {
  let resp;
  try {
    resp = await fetch("/api/presets");
  } catch (_) {
    return;
  }
  if (!resp.ok) return;
  let data;
  try {
    data = await resp.json();
  } catch (_) {
    return;
  }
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
      const loc = data.storage.location ? ` (${data.storage.location})` : "";
      descEl.textContent = `Backend: ${stText}${loc} — Rehydrate any session & budget ledger across restarts.`;
    }
  }

  resetAgentsFromRoster();
  buildAgentOverrideMatrix();
  if (!restoreModelMatrixFromStorage()) {
    applyDecorrelationPresetToMatrix("uniform", { persist: false });
  }
  renderSpatialAvatars();
  renderAgentRoster();
  await refreshSavedSessionsList();
  updateAllTilePreviews();
}

function clearTestConnectionStatus() {
  const statusEl = document.getElementById("test-connection-status");
  if (!statusEl) return;
  statusEl.innerHTML = "";
  statusEl.classList.add("hidden");
}

async function testLLMConnection() {
  const btn = document.getElementById("test-connection-btn");
  const statusEl = document.getElementById("test-connection-status");
  if (!statusEl) return;

  const provider = document.getElementById("provider-select")?.value || "benchmark";
  const model = document.getElementById("model-input")?.value.trim() || "";
  const baseUrl = document.getElementById("baseurl-input")?.value.trim() || "";
  const apiKey = document.getElementById("apikey-input")?.value.trim() || "";
  const decorrelationPreset = document.getElementById("decorrelation-select")?.value || "uniform";
  const agentOverrides = collectAgentOverridesFromMatrix(decorrelationPreset);
  const testTeam = decorrelationPreset !== "uniform";

  if (btn) btn.disabled = true;
  statusEl.textContent = testTeam ? "Testing team LLM connections…" : "Testing LLM connection…";
  statusEl.style.color = "var(--text-muted)";
  statusEl.classList.remove("hidden");

  try {
    const resp = await fetch("/api/llm/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        llm_config: { provider, model, base_url: baseUrl, api_key: apiKey },
        decorrelation_preset: decorrelationPreset,
        agent_llm_overrides: agentOverrides,
        test_team: testTeam,
      }),
    });
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try {
        const err = await resp.json();
        if (typeof err.detail === "string") detail = err.detail;
        else if (Array.isArray(err.detail)) detail = err.detail.map((d) => d.msg).join("; ");
      } catch (_) {}
      statusEl.textContent = `✗ Connection test failed: ${detail}`;
      statusEl.style.color = "var(--failed)";
      return;
    }
    const data = await resp.json();
    const results = Array.isArray(data.results) ? data.results : [];
    statusEl.style.color = data.ok ? "var(--verified)" : "var(--failed)";
    statusEl.innerHTML = results
      .map((r) => {
        const icon = r.ok ? "✓" : "✗";
        const agents =
          Array.isArray(r.agent_ids) && r.agent_ids.length
            ? ` [${r.agent_ids.join(", ")}]`
            : "";
        const latency = typeof r.latency_ms === "number" && r.latency_ms > 0 ? ` (${r.latency_ms} ms)` : "";
        return `<div>${icon} <strong>${escapeHtml(r.provider)}:${escapeHtml(r.model)}</strong>${escapeHtml(agents)}${escapeHtml(latency)} — ${escapeHtml(r.detail || (r.ok ? "Connected" : "Failed"))}</div>`;
      })
      .join("");
  } catch (_) {
    statusEl.textContent = "✗ Connection test failed: network error.";
    statusEl.style.color = "var(--failed)";
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function startNewSession() {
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
  const beamWidth = Math.max(1, Math.min(6, parseInt(document.getElementById("beam-width-input")?.value || "2", 10)));
  const budgetPolicy = document.getElementById("budget-policy-select")?.value || "equal";
  const derivationMode = document.getElementById("derivation-mode-select")?.value || "monolithic";
  const rawScratchTurns = parseInt(document.getElementById("scratchpad-turns-input")?.value ?? "3", 10);
  const maxScratchpadTurns = Math.max(0, Math.min(6, Number.isNaN(rawScratchTurns) ? 3 : rawScratchTurns));
  const enablePhase0Spec = Boolean(document.getElementById("phase0-spec-toggle")?.checked);
  const enableTriangulation = Boolean(document.getElementById("triangulation-toggle")?.checked);
  const skipSte100 = Boolean(document.getElementById("skip-ste100-toggle")?.checked);
  const autoRun = document.getElementById("autorun-toggle").checked;
  const provider = document.getElementById("provider-select").value;
  const model = document.getElementById("model-input").value.trim();
  const baseUrl = document.getElementById("baseurl-input")?.value.trim() || "";
  const apiKey = document.getElementById("apikey-input").value.trim();
  const decorrelationPreset = document.getElementById("decorrelation-select").value;
  const agentOverrides = collectAgentOverridesFromMatrix(decorrelationPreset);

  const seq = switchSeq;
  const startBtn = document.getElementById("start-btn");
  if (startBtn) startBtn.disabled = true;
  try {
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
        beam_width: beamWidth,
        budget_policy: budgetPolicy,
        derivation_mode: derivationMode,
        max_scratchpad_turns: maxScratchpadTurns,
        enable_phase0_spec: enablePhase0Spec,
        enable_triangulation: enableTriangulation,
        skip_ste100: skipSte100,
        auto_run: autoRun,
        llm_config: { provider, model, base_url: baseUrl, api_key: apiKey },
        decorrelation_preset: decorrelationPreset,
        agent_llm_overrides: agentOverrides,
      }),
    });
    if (seq !== switchSeq) return;

    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try {
        const err = await resp.json();
        if (typeof err.detail === "string") detail = err.detail;
        else if (Array.isArray(err.detail)) detail = err.detail.map((d) => d.msg).join("; ");
      } catch (_) {}
      if (seq !== switchSeq) return;
      appendFeedItem("Session launch failed", detail, false);
      setLaunchError(`Session launch failed: ${detail}`);
      window.alert(`Session launch failed: ${detail}`);
      return;
    }

    const snap = await resp.json();
    if (seq !== switchSeq) return;
    if (state.eventSource) {
      state.eventSource.close();
      state.eventSource = null;
    }
    resetSessionUI(budgetPerAgent);
    state.enablePhase0Spec = enablePhase0Spec;
    hydrateUIFromSnapshot(snap, autoRun);
    await refreshSavedSessionsList();
    if (seq !== switchSeq) return;
    if (snap.phase !== "completed" && !snap.failure_reason) {
      connectSSE(state.sessionId, snap.last_event_seq || 0);
    }

    if (autoRun && state.activeModal === "launch") {
      closeModal();
    }
  } catch (err) {
    if (seq !== switchSeq) return;
    const detail = err?.message || "Network error while launching session.";
    appendFeedItem("Session launch failed", detail, false);
    setLaunchError(`Session launch failed: ${detail}`);
  } finally {
    if (startBtn) startBtn.disabled = false;
  }
}

function resetSessionUI(budgetPerAgent) {
  const agentCount = state.rosterList.length || 6;
  state.eventCount = 0;
  state.safetyBlocked = false;
  state.papers = [];
  renderActiveDirectives([]);
  state.arxivFetchError = null;
  state.proposals = {};
  state.critiques = [];
  state.leaderboard = [];
  state.winningProposalId = null;
  state.enablePhase0Spec = false;
  state.constraintSpec = null;
  state.triangulationSummary = null;
  state.lemmaGraph = null;
  state.scratchpadSteps = [];
  state.mctsTree = { total_nodes: 0, nodes: [], best_node_id: null };
  state.report = null;
  state.isSimulated = false;
  state.simulatedNotice = "";
  state.totalCallsUsed = 0;
  state.totalCapacity = budgetPerAgent * agentCount;
  state.lastSpeech = { speaker: "Institute Ready", text: "Launch a session to watch researchers move across rooms in real time." };
  updatePhaseStepper("idle", { running: false, failedPhase: null });

  renderSimulatedBanner();
  renderConstraintSpecPanel();
  renderTriangulationPanel();
  renderLemmaGraphPanel();
  renderScratchpadConsole();
  renderMctsTree();

  ["speech-banner", "mcts-tree-container", "fork-parent-select", "mcts-status-note", "compressed-preview"].forEach((id) => {
    const el = document.getElementById(id);
    if (!el) return;
    if (id in emptyStates) {
      el.innerHTML = emptyStates[id];
    } else if (id === "mcts-status-note") {
      el.textContent = "";
    } else if (id === "compressed-preview") {
      el.textContent = "No active session.";
    } else if (id === "speech-banner") {
      el.innerHTML =
        '<span class="speech-speaker">Institute Ready:</span> ' +
        '<span class="speech-text">Launch a session to watch researchers move across rooms in real time.</span>';
    }
  });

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
  try {
    const resp = await fetch(`/api/sessions/${state.sessionId}/cancel`, { method: "POST" });
    if (!resp.ok) {
      if (cancelBtn) cancelBtn.disabled = false;
      appendFeedItem("Cancel request failed", `HTTP ${resp.status}`, false);
      return;
    }
    const data = await resp.json();
    setCancelButtonState(false);
    updatePhaseStepper(data.session ? data.session.phase : state.phase, { running: false });
    const stepBtn = document.getElementById("step-btn");
    if (stepBtn && data.session && data.session.phase !== "completed") {
      stepBtn.disabled = false;
    }
    await refreshSavedSessionsList();
  } catch (err) {
    if (cancelBtn) cancelBtn.disabled = false;
    appendFeedItem("Cancel request failed", err?.message || "Network error", false);
  }
}

async function stepNextPhase() {
  if (!state.sessionId) return;
  const targetSessionId = state.sessionId;
  const btn = document.getElementById("step-btn");
  if (btn) btn.disabled = true;
  setLaunchError(null);
  if (state.phase !== "idle") {
    updatePhaseStepper(state.phase, { running: true, failedPhase: null });
  }
  try {
    const resp = await fetch(`/api/sessions/${targetSessionId}/advance`, { method: "POST" });
    if (state.sessionId !== targetSessionId) return;
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      let errorCode = null;
      try {
        const err = await resp.json();
        if (typeof err.detail === "string") detail = err.detail;
        if (typeof err.error_code === "string") errorCode = err.error_code;
      } catch (_) {}
      if (state.sessionId !== targetSessionId) return;
      if (resp.status === 403 && errorCode === "safety_blocked") {
        state.safetyBlocked = true;
        state.failureReason = detail;
        state.report = null;
        const reportEl = document.getElementById("report-container");
        if (reportEl) {
          reportEl.innerHTML =
            '<div class="empty-state">Report suppressed: session blocked by safety policy gate.</div>';
        }
        const tickerReportBtn = document.getElementById("ticker-report-btn");
        if (tickerReportBtn) tickerReportBtn.classList.add("hidden");
        renderReportPreview();
        appendFeedItem("🛑 Blocked by Safety Policy Gate", detail, true);
        setLaunchError(detail);
        updateLiveTicker(`Safety gate blocked: ${detail}`);
        updatePhaseStepper(state.phase, { running: false, failedPhase: state.phase });
        updateRecoveryControls(false);
        document.getElementById("directive-input").disabled = true;
        document.getElementById("directive-btn").disabled = true;
        setMctsControlsEnabled(false);
        markTileUnread("seminar");
        return;
      }
      appendFeedItem("Cannot advance phase manually", detail, false);
      setLaunchError(`Phase advance failed: ${detail}`);
      updateLiveTicker(`Phase advance failed: ${detail}`);
      let rehydrated = false;
      let rehydratedRunning = false;
      try {
        const snapResp = await fetch(`/api/sessions/${encodeURIComponent(targetSessionId)}`);
        if (state.sessionId !== targetSessionId) return;
        if (snapResp.ok) {
          const snap = await snapResp.json();
          if (state.sessionId !== targetSessionId) return;
          rehydratedRunning = Boolean(snap.is_running);
          hydrateUIFromSnapshot(snap, rehydratedRunning);
          rehydrated = true;
          if (!snap.is_running && !snap.failure_reason && !snap.safety_blocked) {
            state.failureReason = detail;
            updatePhaseStepper(state.phase, { running: false, failedPhase: state.phase });
            updateRecoveryControls(false);
          }
          if (!rehydratedRunning) {
            setLaunchError(`Phase advance failed: ${snap.failure_reason || detail}`);
          }
        }
      } catch (_) {}
      if (!rehydrated) {
        state.failureReason = detail;
        updatePhaseStepper(state.phase, { running: false, failedPhase: state.phase });
        updateRecoveryControls(false);
      }
      markTileUnread("seminar");
      if (btn && resp.status !== 409 && !rehydratedRunning && !state.safetyBlocked && state.phase !== "completed") {
        btn.disabled = false;
      }
      return;
    }
    const snap = await resp.json();
    if (state.sessionId !== targetSessionId) return;
    hydrateUIFromSnapshot(snap, false);
    if (
      snap.phase !== "completed" &&
      !snap.failure_reason &&
      (!state.eventSource || state.eventSource.readyState === EventSource.CLOSED)
    ) {
      connectSSE(state.sessionId, Math.max(snap.last_event_seq || 0, state.lastEventSeq || 0));
    }
  } catch (err) {
    if (state.sessionId !== targetSessionId) return;
    const detail = err?.message || "Network error";
    appendFeedItem("Cannot advance phase manually", detail, false);
    setLaunchError(`Phase advance failed: ${detail}`);
    updatePhaseStepper(state.phase, { running: false });
    if (btn) btn.disabled = false;
  }
}

async function sendDirective() {
  const targetSessionId = state.sessionId;
  if (!targetSessionId || state.safetyBlocked) return;
  const input = document.getElementById("directive-input");
  const btn = document.getElementById("directive-btn");
  const val = input.value.trim();
  if (!val) return;
  input.value = "";
  if (btn) btn.disabled = true;
  try {
    const resp = await fetch(`/api/sessions/${targetSessionId}/directive`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ directive: val }),
    });
    if (state.sessionId !== targetSessionId) return;
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      let errorCode = null;
      try {
        const err = await resp.json();
        if (typeof err.detail === "string") detail = err.detail;
        if (typeof err.error_code === "string") errorCode = err.error_code;
      } catch (_) {}
      if (state.sessionId !== targetSessionId) return;
      if (resp.status === 403 && errorCode === "safety_blocked") {
        state.safetyBlocked = true;
        state.failureReason = detail;
        input.disabled = true;
        const stepBtn = document.getElementById("step-btn");
        if (stepBtn) stepBtn.disabled = true;
        setMctsControlsEnabled(false);
        updateRecoveryControls(false);
        setLaunchError(detail);
        appendFeedItem("🛑 Blocked by Safety Policy Gate", detail, true);
        return;
      }
      input.value = val;
      appendFeedItem("Directive failed", detail, false);
    } else {
      try {
        const data = await resp.json();
        if (Array.isArray(data.directives)) {
          renderActiveDirectives(data.directives);
        }
      } catch (_) {}
    }
  } catch (err) {
    if (state.sessionId !== targetSessionId) return;
    input.value = val;
    appendFeedItem("Directive failed", err?.message || "Network error", false);
  } finally {
    if (btn && state.sessionId === targetSessionId && !state.safetyBlocked) btn.disabled = false;
  }
}

async function approveConstraintSpec(btn) {
  if (!state.sessionId) return;
  const targetSessionId = state.sessionId;
  if (btn) btn.disabled = true;
  try {
    const resp = await fetch(`/api/sessions/${encodeURIComponent(targetSessionId)}/constraint-spec/approve`, {
      method: "POST",
    });
    if (state.sessionId !== targetSessionId) return;
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try {
        const err = await resp.json();
        if (typeof err.detail === "string") detail = err.detail;
      } catch (_) {}
      if (state.sessionId !== targetSessionId) return;
      appendFeedItem("Failed to approve Phase 0 spec", detail, false);
      if (btn) btn.disabled = false;
      return;
    }
    const snap = await resp.json();
    if (state.sessionId !== targetSessionId) return;
    const cancelBtn = document.getElementById("cancel-btn");
    const isAutoRunning = Boolean(
      cancelBtn &&
      !cancelBtn.classList.contains("hidden") &&
      snap.phase !== "completed" &&
      !snap.failure_reason
    );
    hydrateUIFromSnapshot(snap, isAutoRunning);
  } catch (_) {
    if (state.sessionId !== targetSessionId) return;
    appendFeedItem("Failed to approve Phase 0 spec", "Network error", false);
    if (btn) btn.disabled = false;
  }
}

function hydrateUIFromSnapshot(snap, autoRun = false) {
  const isSameSession = state.sessionId === snap.session_id;
  state.sessionId = snap.session_id;
  state.phase = snap.phase;
  state.generation = snap.generation;
  state.budgetPerAgent = snap.budget_per_agent;
  state.totalCallsUsed = snap.total_calls_used;
  state.totalCapacity = snap.total_session_capacity;
  state.papers = snap.papers || [];
  state.arxivFetchError = snap.arxiv_fetch_error || null;
  state.critiques = snap.critiques || [];
  state.auditFlags = snap.audit_flags || [];
  state.lastEventSeq = isSameSession
    ? Math.max(state.lastEventSeq || 0, Number(snap.last_event_seq || 0))
    : Number(snap.last_event_seq || 0);
  state.proposals = {};
  (snap.proposals || []).forEach((p) => {
    state.proposals[p.proposal_id] = p;
  });
  state.leaderboard = (snap.proposals || [])
    .filter((p) => p.average_score || p.pruned)
    .map((p) => ({
      proposal_id: p.proposal_id,
      title: p.title || "",
      author_name: p.author_name,
      sympy_status: p.verification?.status || "PENDING",
      raw_average: Number(((p.average_score || 0) + (p.referee_gate_penalty || 0)).toFixed(2)),
      referee_penalty: p.referee_gate_penalty || 0,
      final_score: p.average_score || 0,
      pruned: Boolean(p.pruned),
    }))
    .sort((a, b) => b.final_score - a.final_score);
  state.winningProposalId = snap.winning_proposal_id || null;
  state.convergenceStatus = snap.convergence_status || "NOT_CONVERGED";
  state.failureReason = snap.failure_reason || null;
  state.enablePhase0Spec = Boolean(snap.enable_phase0_spec || snap.constraint_spec);
  state.constraintSpec = snap.constraint_spec || null;
  state.triangulationSummary = snap.triangulation_summary || null;
  state.lemmaGraph = snap.lemma_graph || null;
  if (!isSameSession) {
    state.scratchpadSteps = [];
  }
  state.mctsTree = snap.mcts_tree || { total_nodes: 0, nodes: [], best_node_id: null };
  state.report = snap.report || null;
  state.isSimulated = Boolean(snap.is_simulated);
  state.simulatedNotice = snap.simulated_notice || snap.benchmark_only_notice || "";

  document.getElementById("metric-gen").textContent = `Gen ${snap.generation}`;
  document.getElementById("metric-quota").textContent = `${snap.budget_per_agent} / agent`;
  document.getElementById("metric-total-calls").textContent = `${snap.total_calls_used} / ${snap.total_session_capacity}`;
  const modeSel = document.getElementById("search-mode-select");
  if (modeSel && snap.search_mode) modeSel.value = snap.search_mode;
  const beamIn = document.getElementById("beam-width-input");
  if (beamIn && snap.beam_width) beamIn.value = String(snap.beam_width);
  const bpSel = document.getElementById("budget-policy-select");
  if (bpSel && snap.budget_policy) bpSel.value = snap.budget_policy;
  const dmSel = document.getElementById("derivation-mode-select");
  if (dmSel && snap.derivation_mode) dmSel.value = snap.derivation_mode;
  const spIn = document.getElementById("scratchpad-turns-input");
  if (spIn && snap.max_scratchpad_turns !== undefined) spIn.value = String(snap.max_scratchpad_turns);
  const p0El = document.getElementById("phase0-spec-toggle");
  if (p0El && snap.enable_phase0_spec !== undefined) p0El.checked = Boolean(snap.enable_phase0_spec);
  const triEl = document.getElementById("triangulation-toggle");
  if (triEl && snap.enable_triangulation !== undefined) triEl.checked = Boolean(snap.enable_triangulation);
  const steEl = document.getElementById("skip-ste100-toggle");
  if (steEl && snap.skip_ste100 !== undefined) steEl.checked = Boolean(snap.skip_ste100);
  syncSearchModeParamControls();
  updatePhaseStepper(snap.phase, {
    running: Boolean(autoRun && snap.phase !== "completed" && snap.phase !== "idle" && !snap.failure_reason),
    failedPhase: snap.failure_reason ? snap.phase : null,
  });
  updateDecorrelationMetricBadge(snap.decorrelation);
  renderActiveDirectives(snap.directives || []);

  state.agents = {};
  (snap.agents || []).forEach((a) => {
    state.agents[a.profile.agent_id] = a;
  });
  renderSpatialAvatars();
  renderAgentRoster();
  renderArxivList();
  renderSimulatedBanner();
  renderConstraintSpecPanel();
  renderTriangulationPanel();
  renderLemmaGraphPanel();
  renderProposals(snap.winning_proposal_id);
  renderLeaderboard(snap.winning_proposal_id);
  renderSympyConsole();
  renderScratchpadConsole();
  renderMctsTree();
  if (state.report) {
    renderFinalReport();
    const tickerBtn = document.getElementById("ticker-report-btn");
    if (tickerBtn) {
      tickerBtn.textContent = state.report.is_incomplete
        ? "Open Incomplete Report →"
        : "Open Final Report →";
      tickerBtn.classList.remove("hidden");
    }
  }

  state.safetyBlocked = Boolean(snap.safety_blocked);
  const done = snap.phase === "completed";
  const blocked = state.safetyBlocked;
  if (blocked) {
    state.report = null;
    const reportEl = document.getElementById("report-container");
    if (reportEl) {
      reportEl.innerHTML =
        '<div class="empty-state">Report suppressed: session blocked by safety policy gate.</div>';
    }
    const tickerReportBtn = document.getElementById("ticker-report-btn");
    if (tickerReportBtn) tickerReportBtn.classList.add("hidden");
  }
  document.getElementById("step-btn").disabled = autoRun || done || blocked;
  setCancelButtonState(Boolean(autoRun && !done && !blocked && !snap.failure_reason));
  setLaunchError(snap.failure_reason || null);
  updateRecoveryControls(Boolean(autoRun && !done && !blocked && !snap.failure_reason));
  document.getElementById("directive-input").disabled = blocked;
  document.getElementById("directive-btn").disabled = blocked;
  setMctsControlsEnabled(!blocked);
  updateAllTilePreviews();
}

let resumingActiveSession = false;

async function resumeActiveSession() {
  if (!state.sessionId || state.phase === "completed" || resumingActiveSession) return;
  const seq = switchSeq;
  const targetSessionId = state.sessionId;
  const resumeBtn = document.getElementById("resume-btn");
  const tickerResumeBtn = document.getElementById("ticker-resume-btn");
  resumingActiveSession = true;
  if (resumeBtn) resumeBtn.disabled = true;
  if (tickerResumeBtn) tickerResumeBtn.disabled = true;
  let resumed = false;
  try {
    setLaunchError(null);
    const resp = await fetch(`/api/sessions/${encodeURIComponent(targetSessionId)}/resume?auto_run=true`, {
      method: "POST",
    });
    if (seq !== switchSeq || state.sessionId !== targetSessionId) return;
    if (!resp.ok) {
      let detail = `Resume failed (HTTP ${resp.status})`;
      try {
        const err = await resp.json();
        if (err && typeof err.detail === "string") detail = err.detail;
      } catch (_) {}
      if (seq !== switchSeq || state.sessionId !== targetSessionId) return;
      setLaunchError(detail);
      return;
    }
    const snap = await resp.json();
    if (seq !== switchSeq || state.sessionId !== targetSessionId) return;
    state.failureReason = null;
    resumed = true;
    hydrateUIFromSnapshot(snap, true);
    connectSSE(
      state.sessionId,
      Math.max(Number(snap.last_event_seq || 0), Number(state.lastEventSeq || 0))
    );
    updateLiveTicker("Resuming deliberation from preserved checkpoint...");
    closeModal();
  } catch (err) {
    if (seq !== switchSeq || state.sessionId !== targetSessionId) return;
    setLaunchError(err?.message || "Network error while resuming session.");
  } finally {
    resumingActiveSession = false;
    if (seq === switchSeq && state.sessionId === targetSessionId && !resumed) {
      updateRecoveryControls(false);
    }
  }
}

async function compilePartialReport() {
  if (!state.sessionId) return;
  const btn = document.getElementById("partial-report-btn");
  if (btn) btn.disabled = true;
  try {
    const resp = await fetch(`/api/sessions/${state.sessionId}/partial-report`, {
      method: "POST",
    });
    if (!resp.ok) {
      let detail = `Could not compile partial report (HTTP ${resp.status})`;
      try {
        const err = await resp.json();
        if (err && typeof err.detail === "string") detail = err.detail;
      } catch (_) {}
      setLaunchError(detail);
      return;
    }
    const data = await resp.json();
    if (data.report) {
      state.report = data.report;
      renderFinalReport();
      renderReportPreview();
      const tickerBtn = document.getElementById("ticker-report-btn");
      if (tickerBtn) {
        tickerBtn.textContent = "Open Incomplete Report →";
        tickerBtn.classList.remove("hidden");
      }
      openModal("report");
    }
  } catch (err) {
    setLaunchError(err?.message || "Network error while compiling partial report.");
  } finally {
    updateRecoveryControls(false);
  }
}

async function resumeSessionById(sid) {
  if (!sid) return;
  const seq = switchSeq;
  const autorunEl = document.getElementById("autorun-toggle");
  const autoRun = autorunEl ? autorunEl.checked : false;
  try {
    const resp = await fetch(`/api/sessions/${encodeURIComponent(sid)}/resume?auto_run=${autoRun}`, {
      method: "POST",
    });
    if (seq !== switchSeq) return;
    if (!resp.ok) {
      let detail = `Resume failed (HTTP ${resp.status})`;
      try {
        const err = await resp.json();
        if (err && typeof err.detail === "string") detail = err.detail;
      } catch (_) {}
      if (seq !== switchSeq) return;
      setLaunchError(detail);
      appendFeedItem("Resume session failed", detail, false);
      return;
    }
    const snap = await resp.json();
    if (seq !== switchSeq) return;
    if (state.eventSource) {
      state.eventSource.close();
      state.eventSource = null;
    }
    resetSessionUI(snap.budget_per_agent);
    hydrateUIFromSnapshot(snap, autoRun);
    if (snap.phase !== "completed" && !snap.failure_reason && !snap.safety_blocked) {
      connectSSE(sid, snap.last_event_seq || 0);
    }
    closeModal();
  } catch (err) {
    const detail = err?.message || "Network error while resuming session.";
    setLaunchError(detail);
    appendFeedItem("Resume session failed", detail, false);
  }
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
    await loadProjectReferences(activeId, switchSeq);
  } else {
    state.activeProjectId = null;
    state.projectReferences = [];
    renderHeaderProject();
    renderProjectsList();
  }
}

function syncSearchModeParamControls() {
  const mode = document.getElementById("search-mode-select")?.value || "mcts";
  const mctsWrap = document.getElementById("mcts-rollouts-wrap");
  const beamWrap = document.getElementById("beam-width-wrap");
  if (mctsWrap) mctsWrap.classList.toggle("hidden", mode !== "mcts");
  if (beamWrap) beamWrap.classList.toggle("hidden", mode !== "beam_search");
}

function selectProject(id) {
  state.activeProjectId = id;
  try {
    localStorage.setItem(ACTIVE_PROJECT_STORAGE_KEY, id);
  } catch (_) {}
  renderHeaderProject();
  renderProjectsList();
  const project = getActiveProject();
  const problemInput = document.getElementById("problem-input");
  if (problemInput) problemInput.value = composeProblemStatement(project);
  const modeSelect = document.getElementById("search-mode-select");
  if (modeSelect && project?.search_mode) {
    modeSelect.value = project.search_mode;
    syncSearchModeParamControls();
  }
  updateBenchmarkSimNote();
  renderLaunchPreview();
}

function updateBenchmarkSimNote() {
  const simNote = document.getElementById("benchmark-sim-note");
  const providerSelect = document.getElementById("provider-select");
  if (!simNote || !providerSelect) return;
  const isBench = providerSelect.value === "benchmark";
  const project = getActiveProject();
  if (!isBench) {
    simNote.classList.add("hidden");
    return;
  }
  simNote.classList.remove("hidden");
  if (project?.requires_live_llm) {
    simNote.innerHTML =
      "<strong>⚠ Live LLM Required:</strong> This Tier 2 benchmark project has no bundled simulated solution. Switch the provider above from <em>Benchmark</em> to a live LLM (Anthropic, Gemini, OpenAI, DeepSeek, Ollama, or OpenAI-Compatible) before launching.";
  } else {
    simNote.innerHTML =
      "<strong>⚠ Simulated Benchmark Mode:</strong> Replays pre-seeded demonstration scenarios with live sandbox provers (no live LLM reasoning). Switch to a live provider for real research runs.";
  }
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
  await Promise.all([refreshSavedSessionsList(id), loadProjectReferences(id, seq)]);
  if (seq !== switchSeq) return;
  await loadLatestSessionForActiveProject(seq);
}

function clearSessionContext() {
  const budget = parseInt(document.getElementById("budget-input")?.value || "25", 10) || 25;
  state.sessionId = null;
  state.savedSessions = [];
  state.safetyBlocked = false;
  state.phase = "idle";
  state.generation = 1;
  state.budgetPerAgent = budget;
  state.lastEventSeq = 0;

  resetSessionUI(budget);
  restoreEmptyStates();
  resetAgentsFromRoster();

  const genEl = document.getElementById("metric-gen");
  if (genEl) genEl.textContent = "—";
  updatePhaseStepper("idle", { running: false, failedPhase: null });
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
  hydrateUIFromSnapshot(snap, Boolean(snap.is_running));
  if (snap.phase !== "completed" && !snap.failure_reason && !snap.safety_blocked) {
    connectSSE(latest.session_id, snap.last_event_seq || 0);
  }
}

function closeNewProjectForm() {
  ["title", "question", "boundary", "symmetries", "constraints"].forEach((suffix) => {
    const el = document.getElementById(`new-project-${suffix}`);
    if (el) el.value = "";
  });
  const modeEl = document.getElementById("new-project-search-mode");
  if (modeEl) modeEl.value = "mcts";
  const errEl = document.getElementById("new-project-error");
  if (errEl) {
    errEl.textContent = "";
    errEl.classList.add("hidden");
  }
  document.getElementById("new-project-drawer")?.classList.add("hidden");
}

async function loadProjectReferences(projectId, seq) {
  state.referenceExtractions = {};
  state.openExtractions = {};
  if (!projectId) {
    state.projectReferences = [];
    renderArxivList();
    renderLibraryPreview();
    return;
  }
  try {
    const resp = await fetch(`/api/projects/${encodeURIComponent(projectId)}/references`);
    if (!resp.ok || (seq !== undefined && seq !== switchSeq)) return;
    const data = await resp.json();
    if (seq !== undefined && seq !== switchSeq) return;
    state.projectReferences = data.references || [];
    renderArxivList();
    renderLibraryPreview();
  } catch (_) {}
}

async function inspectReferenceExtraction(referenceId) {
  const projectId = state.activeProjectId;
  if (!projectId || !referenceId) return;
  const nextOpen = !state.openExtractions[referenceId];
  state.openExtractions[referenceId] = nextOpen;
  if (!nextOpen) {
    renderArxivList();
    return;
  }
  if (!(referenceId in state.referenceExtractions)) {
    state.referenceExtractions[referenceId] = "loading";
    renderArxivList();
    try {
      const resp = await fetch(
        `/api/projects/${encodeURIComponent(projectId)}/references/${encodeURIComponent(referenceId)}/extraction`
      );
      if (resp.ok) {
        const data = await resp.json();
        state.referenceExtractions[referenceId] = data.extraction || null;
      } else {
        state.referenceExtractions[referenceId] = null;
      }
    } catch (_) {
      state.referenceExtractions[referenceId] = null;
    }
  }
  renderArxivList();
}

async function extractReferenceLatex(referenceId, btn) {
  const projectId = state.activeProjectId;
  if (!projectId || !referenceId) return;
  if (btn) btn.disabled = true;
  const isBioDomain = state.domainModule?.domainId === "vibe";
  setAddPaperStatus(
    isBioDomain
      ? "Extracting biological literature sections, claims & entities…"
      : "Extracting arXiv LaTeX equations & conventions…",
    false
  );
  try {
    const resp = await fetch(
      `/api/projects/${encodeURIComponent(projectId)}/references/${encodeURIComponent(referenceId)}/extract`,
      { method: "POST" }
    );
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try {
        const err = await resp.json();
        if (typeof err.detail === "string") detail = err.detail;
      } catch (_) {}
      setAddPaperStatus(`Source extraction failed: ${detail}`, true);
      return;
    }
    const data = await resp.json();
    state.referenceExtractions[referenceId] = data.extraction || null;
    state.openExtractions[referenceId] = true;
    const ext = data.extraction || {};
    if (Array.isArray(ext.equations)) {
      const eqCount = ext.equations.length;
      const convCount = ext.conventions?.length || 0;
      setAddPaperStatus(`Extracted ${eqCount} equations and ${convCount} conventions from arXiv LaTeX.`, false);
    } else {
      const secCount = ext.sections && typeof ext.sections === "object" ? Object.keys(ext.sections).length : 0;
      const claimCount = Array.isArray(ext.quantitative_claims) ? ext.quantitative_claims.length : 0;
      const entCount = Array.isArray(ext.extracted_entities) ? ext.extracted_entities.length : 0;
      setAddPaperStatus(
        `Extracted ${secCount} section(s), ${claimCount} quantitative claim(s), and ${entCount} canonical ID(s).`,
        false
      );
    }
    renderArxivList();
  } catch (_) {
    setAddPaperStatus("Source extraction failed: network error.", true);
  } finally {
    if (btn) btn.disabled = false;
  }
}

function setAddPaperStatus(message, isError = false) {
  const el = document.getElementById("add-paper-status");
  if (!el) return;
  if (!message) {
    el.textContent = "";
    el.classList.add("hidden");
    return;
  }
  el.textContent = message;
  el.style.color = isError ? "var(--failed)" : "var(--text-muted)";
  el.classList.remove("hidden");
}

async function addReferencePaperByUrl() {
  const projectId = state.activeProjectId;
  const seq = switchSeq;
  const input = document.getElementById("add-paper-url-input");
  const btn = document.getElementById("btn-add-paper-url");
  const url = input ? input.value.trim() : "";
  if (!projectId) {
    setAddPaperStatus("Select or create a project first.", true);
    return;
  }
  if (!url) {
    setAddPaperStatus("Paste a paper URL (arXiv, PubMed, Europe PMC, bioRxiv, or DOI).", true);
    return;
  }
  if (btn) btn.disabled = true;
  setAddPaperStatus("Resolving paper metadata from URL…", false);
  try {
    const resp = await fetch(`/api/projects/${encodeURIComponent(projectId)}/references`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, session_id: state.sessionId || null }),
    });
    if (seq !== switchSeq) return;
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try {
        const err = await resp.json();
        if (typeof err.detail === "string") detail = err.detail;
      } catch (_) {}
      if (seq !== switchSeq) return;
      setAddPaperStatus(`Could not add paper: ${detail}`, true);
      return;
    }
    const data = await resp.json();
    if (seq !== switchSeq) return;
    state.projectReferences = data.references || [];
    if (input) input.value = "";
    setAddPaperStatus(data.paper ? `Pinned: ${data.paper.title}` : "Paper pinned.", false);
    renderArxivList();
    renderLibraryPreview();
  } catch (_) {
    if (seq !== switchSeq) return;
    setAddPaperStatus("Could not add paper: network error.", true);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function removeLibraryPaper({ referenceId, arxivId, paperUrl, paperTitle }) {
  const label = paperTitle || arxivId || paperUrl || "this paper";
  if (
    !window.confirm(
      `Remove "${label}" from the library? This will permanently remove the citation from the system.`
    )
  ) {
    return;
  }

  const projectId = state.activeProjectId;
  try {
    if (referenceId && projectId) {
      const qs = state.sessionId ? `?session_id=${encodeURIComponent(state.sessionId)}` : "";
      const resp = await fetch(
        `/api/projects/${encodeURIComponent(projectId)}/references/${encodeURIComponent(referenceId)}${qs}`,
        { method: "DELETE" }
      );
      if (!resp.ok) {
        let detail = `HTTP ${resp.status}`;
        try {
          const err = await resp.json();
          if (typeof err.detail === "string") detail = err.detail;
        } catch (_) {}
        setAddPaperStatus(`Could not remove paper: ${detail}`, true);
        return;
      }
      const data = await resp.json();
      state.projectReferences = data.references || [];
      state.papers = (state.papers || []).filter(
        (p) =>
          p.reference_id !== referenceId &&
          (!paperUrl || p.url !== paperUrl) &&
          (!arxivId || p.arxiv_id !== arxivId)
      );
    } else if (state.sessionId) {
      const params = new URLSearchParams();
      if (arxivId) params.set("arxiv_id", arxivId);
      if (paperUrl) params.set("url", paperUrl);
      const resp = await fetch(
        `/api/sessions/${encodeURIComponent(state.sessionId)}/papers?${params.toString()}`,
        { method: "DELETE" }
      );
      if (!resp.ok) {
        let detail = `HTTP ${resp.status}`;
        try {
          const err = await resp.json();
          if (typeof err.detail === "string") detail = err.detail;
        } catch (_) {}
        setAddPaperStatus(`Could not remove paper: ${detail}`, true);
        return;
      }
      const data = await resp.json();
      state.papers = data.papers || [];
    } else {
      return;
    }

    renderArxivList();
    renderLibraryPreview();
    if (state.sessionId) refreshCompressedBlackboard();
    setAddPaperStatus(`Removed: ${label}`, false);
  } catch (_) {
    setAddPaperStatus("Could not remove paper: network error.", true);
  }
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
  const searchMode = document.getElementById("new-project-search-mode")?.value || "mcts";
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
        search_mode: searchMode,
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

let pendingDeleteProject = null;

function openDeleteProjectDialog(projectId, title) {
  if (!projectId) return;
  pendingDeleteProject = { projectId, title: title || projectId };
  const nameEl = document.getElementById("delete-project-name");
  if (nameEl) nameEl.textContent = pendingDeleteProject.title;
  const cascadeEl = document.getElementById("delete-project-cascade-toggle");
  if (cascadeEl) cascadeEl.checked = false;
  const errEl = document.getElementById("delete-project-error");
  if (errEl) {
    errEl.textContent = "";
    errEl.classList.add("hidden");
  }
  const confirmBtn = document.getElementById("btn-confirm-delete-project");
  if (confirmBtn) confirmBtn.disabled = false;
  document.getElementById("delete-project-dialog")?.classList.remove("hidden");
}

function closeDeleteProjectDialog() {
  pendingDeleteProject = null;
  const errEl = document.getElementById("delete-project-error");
  if (errEl) {
    errEl.textContent = "";
    errEl.classList.add("hidden");
  }
  const confirmBtn = document.getElementById("btn-confirm-delete-project");
  if (confirmBtn) confirmBtn.disabled = false;
  document.getElementById("delete-project-dialog")?.classList.add("hidden");
}

async function confirmDeleteProject() {
  if (!pendingDeleteProject) return;
  const { projectId, title } = pendingDeleteProject;
  const cascade = Boolean(document.getElementById("delete-project-cascade-toggle")?.checked);
  const confirmBtn = document.getElementById("btn-confirm-delete-project");
  const errEl = document.getElementById("delete-project-error");
  const showErr = (msg) => {
    if (!errEl) return;
    errEl.textContent = msg;
    errEl.classList.remove("hidden");
  };

  if (confirmBtn) confirmBtn.disabled = true;
  if (errEl) {
    errEl.textContent = "";
    errEl.classList.add("hidden");
  }
  try {
    const resp = await fetch(
      `/api/projects/${encodeURIComponent(projectId)}?cascade=${cascade ? "true" : "false"}`,
      { method: "DELETE" }
    );
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try {
        const err = await resp.json();
        if (typeof err.detail === "string") detail = err.detail;
      } catch (_) {}
      showErr(`Could not delete project: ${detail}`);
      if (confirmBtn) confirmBtn.disabled = false;
      return;
    }
    const data = await resp.json();
    const wasActive = projectId === state.activeProjectId;
    closeDeleteProjectDialog();
    state.projects = data.projects || [];
    if (wasActive) {
      const nextId = state.projects[0]?.project_id;
      if (nextId) {
        await switchProject(nextId);
      } else {
        state.activeProjectId = null;
        clearSessionContext();
      }
    } else {
      renderProjectsList();
    }
    const summary = cascade
      ? `Deleted project "${title}" and ${data.deleted_sessions || 0} session(s), ${data.deleted_references || 0} reference(s).`
      : `Deleted project "${title}" (${data.reassigned_sessions || 0} session(s), ${data.reassigned_references || 0} reference(s) preserved in Unassigned Sessions).`;
    appendFeedItem("Project Deleted", summary, false);
    updateLiveTicker(summary);
  } catch (_) {
    showErr("Could not delete project: network error.");
    if (confirmBtn) confirmBtn.disabled = false;
  }
}
