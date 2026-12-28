/* Shared client state, room metadata, escaping, markdown/KaTeX helpers, and status banners. */

export const ROOM_SLOTS = {
  library: [
    { x: 60, y: 92 }, { x: 104, y: 92 }, { x: 148, y: 92 },
    { x: 60, y: 118 }, { x: 104, y: 118 }, { x: 148, y: 118 },
  ],
  chalkboard: [
    { x: 352, y: 92 }, { x: 396, y: 92 }, { x: 440, y: 92 },
    { x: 352, y: 118 }, { x: 396, y: 118 }, { x: 440, y: 118 },
  ],
  scholars_commons: [
    { x: 215, y: 230 }, { x: 285, y: 230 }, { x: 250, y: 230 },
    { x: 195, y: 230 }, { x: 305, y: 230 }, { x: 250, y: 216 },
  ],
  compute_lab: [
    { x: 60, y: 356 }, { x: 104, y: 356 }, { x: 148, y: 356 },
    { x: 60, y: 382 }, { x: 104, y: 382 }, { x: 148, y: 382 },
  ],
  podium: [
    { x: 352, y: 356 }, { x: 396, y: 356 }, { x: 440, y: 356 },
    { x: 352, y: 382 }, { x: 396, y: 382 }, { x: 440, y: 382 },
  ],
};

export const ZONE_LABELS = {
  library: "Literature Library",
  chalkboard: "Chalkboard Hall",
  compute_lab: "Compute Lab",
  podium: "Seminar Podium",
  scholars_commons: "Scholars' Commons",
};

export const PHASE_ORDER = [
  "spec_formalization",
  "grounding_and_brainstorm",
  "formalize_and_verify",
  "adversarial_debate",
  "referee_gate_and_vote",
  "synthesize_and_publish",
];

export const ACTIVE_PROJECT_STORAGE_KEY = "vpi-active-project";

export const DEFAULT_AI_DISCLAIMER =
  "AI can make mistakes. Automated physics derivations, interpretations, citations, and self-authored verification scripts (even those marked Script Passed) may contain subtle errors, unstated assumptions, or hallucinations. Independently verify all equations, physical limits, and code before relying on or citing these results.";

export const DEFAULT_SIMULATED_NOTICE =
  "Simulated benchmark results: this session ran with the keyless benchmark simulator replaying a pre-seeded demonstration scenario rather than live LLM reasoning. Although prover scripts execute in the sandbox, the proposals, critiques, and report prose are simulated.";

export const TILE_META = [
  { id: "projects", icon: "📁", title: "Projects" },
  { id: "help", icon: "📖", title: "User Guide & Research Playbook" },
  { id: "launch", icon: "🚀", title: "Launch Console" },
  { id: "map", icon: "🗺️", title: "Institute Spatial Map" },
  { id: "team", icon: "👥", title: "Research Team & Models" },
  { id: "chalkboard", icon: "∑", title: "Chalkboard Derivation Graph" },
  { id: "mcts", icon: "🌳", title: "MCTS Tree & Checkpoints" },
  { id: "lab", icon: "⚙️", title: "Compute Lab" },
  { id: "seminar", icon: "⚖️", title: "Seminar & Rubric" },
  { id: "library", icon: "📚", title: "Literature Library" },
  { id: "report", icon: "📄", title: "Final Publication" },
  { id: "sessions", icon: "💾", title: "Run History" },
];

export const state = {
  domainManifest: null,
  domainModule: null,
  projects: [],
  activeProjectId: null,
  isAdmin: true,
  decorrelationPresets: {},
  provers: {},
  savedSessions: [],
  rosterList: [],
  projectReferences: [],
  sessionId: null,
  eventSource: null,
  eventCount: 0,
  lastEventSeq: 0,
  agents: {},
  papers: [],
  directives: [],
  arxivFetchError: null,
  proposals: {},
  critiques: [],
  auditFlags: [],
  leaderboard: [],
  winningProposalId: null,
  convergenceStatus: "NOT_CONVERGED",
  failureReason: null,
  safetyBlocked: false,
  enablePhase0Spec: false,
  constraintSpec: null,
  triangulationSummary: null,
  lemmaGraph: null,
  scratchpadSteps: [],
  referenceExtractions: {},
  openExtractions: {},
  mctsTree: { total_nodes: 0, nodes: [], best_node_id: null },
  report: null,
  isSimulated: false,
  simulatedNotice: "",
  phase: "idle",
  phaseRunning: false,
  failedPhase: null,
  generation: 1,
  budgetPerAgent: 25,
  totalCallsUsed: 0,
  totalCapacity: 150,
  activeModal: null,
  lastSpeech: { speaker: "Institute Ready", text: "Click Launch Console to start a physics deliberation." },
};

export function getActiveProject() {
  return state.projects.find((p) => p.project_id === state.activeProjectId) || null;
}

/* The session `problem` carries the full project definition: core question plus any non-empty sections. */
export function composeProblemStatement(project) {
  if (!project) return "";
  const sections = [
    ["Boundary conditions", project.boundary_conditions],
    ["Symmetries", project.symmetries],
    ["Known constraints", project.known_constraints],
  ]
    .filter(([, text]) => text && text.trim())
    .map(([label, text]) => `${label}: ${text.trim()}`);
  return [project.core_question.trim(), ...sections].join("\n\n");
}

export function renderHeaderProject() {
  const project = getActiveProject();
  const el = document.getElementById("header-session-sub");
  if (el) {
    el.textContent = project ? project.title : "No project selected";
    el.title = project ? project.core_question : "";
  }
  const launchEl = document.getElementById("launch-project-display");
  if (launchEl) {
    launchEl.textContent = project ? project.title : "No project selected";
    launchEl.title = project ? project.core_question : "";
  }
}

export function formatSearchMode(mode) {
  const labels = {
    mcts: "UCT MCTS",
    beam_search: "Beam Search",
    sequential_halving: "Sequential Halving",
    standard: "Linear Multi-Gen",
  };
  return labels[mode] || mode || "UCT MCTS";
}

export function renderProjectsList() {
  const container = document.getElementById("projects-list");
  if (!container) return;
  if (!state.projects.length) {
    container.innerHTML = '<p class="empty-hint">No projects yet. Create one to get started.</p>';
    return;
  }
  const modeOptions = [
    ["mcts", "UCT MCTS Tree"],
    ["beam_search", "Beam Search"],
    ["sequential_halving", "Sequential Halving"],
    ["standard", "Linear Multi-Gen"],
  ];
  container.innerHTML = state.projects
    .map((p) => {
      const active = p.project_id === state.activeProjectId;
      const mode = p.search_mode || "mcts";
      const optsHtml = modeOptions
        .map(
          ([val, label]) =>
            `<option value="${val}"${mode === val ? " selected" : ""}>${escapeHtml(label)}</option>`
        )
        .join("");
      return `
      <div class="saved-session-card project-card ${active ? "active" : ""}">
        <div style="min-width:0;flex:1;">
          <div style="font-size:13px;">
            <strong>${escapeHtml(p.title)}</strong>
            ${p.is_default ? '<span class="badge">Default</span>' : ""}
            ${p.requires_live_llm ? '<span class="badge" style="background:var(--accent-soft);color:var(--accent);">Live LLM Only</span>' : ""}
            ${active ? '<span class="badge badge-scholar">Active</span>' : ""}
          </div>
          <div class="subtitle project-excerpt">${escapeHtml(p.core_question)}</div>
        </div>
        <div class="row-inline" style="gap:8px;align-items:center;flex-shrink:0;">
          ${
            state.isAdmin
              ? `<select class="project-search-select" data-project-search-mode="${escapeHtml(p.project_id)}" aria-label="Default search strategy for ${escapeHtml(p.title)}">
            ${optsHtml}
          </select>`
              : `<span class="badge">${escapeHtml(formatSearchMode(mode))}</span>`
          }
          ${
            active
              ? ""
              : `<button type="button" class="btn btn-secondary" data-switch-project="${escapeHtml(p.project_id)}">Open →</button>`
          }
          ${
            p.is_default || !state.isAdmin
              ? ""
              : `<button type="button" class="btn btn-ghost btn-sm"
                  data-delete-project="${escapeHtml(p.project_id)}"
                  data-delete-project-title="${escapeHtml(p.title)}"
                  title="Delete project ${escapeHtml(p.title)}"
                  style="color:var(--failed);">✕ Delete</button>`
          }
        </div>
      </div>`;
    })
    .join("");
}

export function escapeHtml(val) {
  return String(val ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/* Only http(s) URLs may reach an href; anything else (e.g. `javascript:` or control chars) becomes "#". */
export function safeHttpUrl(val) {
  const raw = String(val ?? "").trim();
  if (!raw || /[\u0000-\u001F\u007F]/.test(raw)) return "#";
  try {
    const u = new URL(raw, window.location.origin);
    return u.protocol === "https:" || u.protocol === "http:" ? u.href : "#";
  } catch (_) {
    return "#";
  }
}

export function applyDomainManifest(manifest) {
  if (!manifest || typeof manifest !== "object") return;
  state.domainManifest = manifest;
  if (Array.isArray(manifest.zones) && manifest.zones.length > 0) {
    manifest.zones.forEach((z) => {
      if (!z || typeof z.zone_id !== "string") return;
      if (z.label) ZONE_LABELS[z.zone_id] = String(z.label);
      if (Array.isArray(z.slots) && z.slots.length > 0) {
        ROOM_SLOTS[z.zone_id] = z.slots
          .filter((s) => s && typeof s.x === "number" && typeof s.y === "number")
          .map((s) => ({ x: s.x, y: s.y }));
      }
    });
  }
  if (manifest.display_name && typeof document !== "undefined") {
    const titleText = String(manifest.display_name);
    document.title = titleText;
    const h1 = document.querySelector(".brand h1");
    if (h1) h1.textContent = titleText;
    const icon = document.querySelector(".brand-icon");
    if (icon && manifest.domain_id !== "physics" && manifest.short_name) {
      icon.textContent = String(manifest.short_name);
    }
  }
}

export function formatZoneName(z) {
  return ZONE_LABELS[z] || z;
}

export function renderActiveDirectives(directives) {
  state.directives = Array.isArray(directives) ? directives.slice() : [];
  if (typeof document === "undefined") return;
  const listEl = document.getElementById("active-directives-list");
  if (!listEl) return;
  if (!state.directives.length) {
    listEl.classList.add("hidden");
    listEl.innerHTML = "";
    return;
  }
  listEl.classList.remove("hidden");
  listEl.innerHTML = `<div class="subtitle" style="font-weight:600;">Active Chair Directives (${state.directives.length}):</div>${state.directives
    .map(
      (d, idx) =>
        `<div style="font-size:11px;padding:4px 8px;border:1px solid var(--border);border-radius:6px;background:var(--bg-input);color:var(--text-main);">${idx + 1}. ${escapeHtml(d)}</div>`,
    )
    .join("")}`;
}

export function formatPhaseName(p) {
  const names = {
    idle: "Idle",
    spec_formalization: "0. Constraint Spec",
    grounding_and_brainstorm: "1. Brainstorm",
    formalize_and_verify: "2. Formalize & Verify",
    adversarial_debate: "3. Adversarial Debate",
    referee_gate_and_vote: "4. Referee Gate & Vote",
    synthesize_and_publish: "5. Publish",
    completed: "Completed ✓",
  };
  return names[p] || p;
}

export function typesetMath(element) {
  if (!element || !window.renderMathInElement) return;
  try {
    window.renderMathInElement(element, {
      delimiters: [
        { left: "$$", right: "$$", display: true },
        { left: "$", right: "$", display: false },
      ],
      throwOnError: false,
    });
  } catch (_) {}
}

export function formatInlineMd(str) {
  const codeSpans = [];
  const inlineMath = [];
  const sentinel = `VPIINLINE${Math.random().toString(36).slice(2, 10)}X`;
  // 1. Extract backtick code spans first so `$VAR` inside code is never treated as math.
  let text = String(str ?? "").replace(/`([^`\n]+)`/g, (_, code) => {
    const token = `${sentinel}C${codeSpans.length}_`;
    codeSpans.push(`<code>${escapeHtml(code)}</code>`);
    return token;
  });
  // 2. Protect inline $...$ math using Pandoc/KaTeX boundary rules (unescaped $,
  //    no leading/trailing space inside $...$, closing $ not followed by a digit).
  text = text.replace(
    /(?<![\\$])\$(?!\$)(?!\s)((?:\\.|[^$\\\n])*?(?<!\s))\$(?!\d)(?!\$)/g,
    (m) => {
      const token = `${sentinel}M${inlineMath.length}_`;
      inlineMath.push(escapeHtml(m));
      return token;
    }
  );
  let s = escapeHtml(text);
  s = s.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
  inlineMath.forEach((mathHtml, idx) => {
    s = s.replace(`${sentinel}M${idx}_`, () => mathHtml);
  });
  codeSpans.forEach((codeHtml, idx) => {
    s = s.replace(`${sentinel}C${idx}_`, () => codeHtml);
  });
  return s;
}

/* Lightweight Markdown + Math Preserving Renderer */
export function renderMarkdownToHtml(md) {
  if (!md) return "";
  const mathBlocks = [];
  const sentinel = `VPIMATH${Math.random().toString(36).slice(2, 10)}X`;
  const tokenExactRe = new RegExp(`^${sentinel}(\\d+)$`);
  const text = md.replace(/\$\$([\s\S]*?)\$\$/g, (_, expr) => {
    const token = `${sentinel}${mathBlocks.length}`;
    mathBlocks.push(`<div class="ansatz-box">$$${escapeHtml(expr)}$$</div>`);
    return `\n${token}\n`;
  });

  const lines = text.split("\n");
  const out = [];
  let inList = false;

  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line) {
      if (inList) {
        out.push("</ul>");
        inList = false;
      }
      continue;
    }
    if (tokenExactRe.test(line)) {
      if (inList) {
        out.push("</ul>");
        inList = false;
      }
      out.push(line);
      continue;
    }
    if (line.startsWith("### ")) {
      if (inList) {
        out.push("</ul>");
        inList = false;
      }
      out.push(`<h3>${formatInlineMd(line.slice(4))}</h3>`);
    } else if (line.startsWith("* ") || line.startsWith("- ") || /^\d+\.\s/.test(line)) {
      if (!inList) {
        out.push("<ul>");
        inList = true;
      }
      const cleaned = line.replace(/^(\*|-|\d+\.)\s+/, "");
      out.push(`<li>${formatInlineMd(cleaned)}</li>`);
    } else {
      if (inList) {
        out.push("</ul>");
        inList = false;
      }
      out.push(`<p>${formatInlineMd(line)}</p>`);
    }
  }
  if (inList) out.push("</ul>");

  let html = out.join("\n");
  mathBlocks.forEach((block, idx) => {
    html = html.replace(`${sentinel}${idx}`, () => block);
  });
  return html;
}

export function updatePhaseStepper(phase, opts = {}) {
  if (phase === "idle" || phase === "completed") {
    state.phaseRunning = false;
    state.failedPhase = null;
  } else {
    if ("running" in opts) state.phaseRunning = Boolean(opts.running);
    if ("failedPhase" in opts) state.failedPhase = opts.failedPhase || null;
  }
  const mEl = document.getElementById("metric-phase");
  if (mEl) mEl.textContent = formatPhaseName(phase);
  const currentIdx = PHASE_ORDER.indexOf(phase);
  document.querySelectorAll(".phase-step").forEach((el) => {
    const idx = PHASE_ORDER.indexOf(el.dataset.phase);
    el.classList.remove("active", "done", "running", "failed", "skipped");
    el.removeAttribute("aria-current");
    if (state.failedPhase && el.dataset.phase === state.failedPhase) {
      el.classList.add("failed");
      el.setAttribute("aria-current", "step");
    } else if (idx === currentIdx) {
      el.classList.add("active");
      if (state.phaseRunning) el.classList.add("running");
      el.setAttribute("aria-current", "step");
    } else if (currentIdx > idx || phase === "completed") {
      if (
        el.dataset.phase === "spec_formalization" &&
        !state.enablePhase0Spec &&
        !state.constraintSpec
      ) {
        el.classList.add("skipped");
      } else {
        el.classList.add("done");
      }
    }
  });
}

export function updateSpeechBanner(speaker, speech) {
  const banner = document.getElementById("speech-banner");
  if (banner) {
    banner.innerHTML = `<span class="speech-speaker">${escapeHtml(speaker)}:</span> <span class="speech-text">${escapeHtml(speech)}</span>`;
  }
}

export function updateLiveTicker(text) {
  const el = document.getElementById("live-ticker-text");
  if (el) el.textContent = text;
}

const MAX_FEED_ITEMS = 200;

export function appendFeedItem(title, body, isScholar) {
  const feed = document.getElementById("event-feed");
  if (!feed) return;
  const item = document.createElement("div");
  item.className = `feed-item ${isScholar ? "scholar-event" : ""}`;
  const now = new Date().toLocaleTimeString();
  item.innerHTML = `
    <div class="feed-meta">
      <strong>${escapeHtml(title)}</strong>
      <span>${now}</span>
    </div>
    <div>${escapeHtml((body || "").slice(0, 240))}</div>
  `;
  feed.prepend(item);
  while (feed.children.length > MAX_FEED_ITEMS) {
    feed.lastElementChild.remove();
  }
}

export function markTileUnread(tileId) {
  if (state.activeModal === tileId) return;
  const dot = document.getElementById(`unread-${tileId}`);
  if (dot) dot.classList.remove("hidden");
}

export function clearTileUnread(tileId) {
  const dot = document.getElementById(`unread-${tileId}`);
  if (dot) dot.classList.add("hidden");
}

export function setCancelButtonState(activeRunning) {
  const cancelBtn = document.getElementById("cancel-btn");
  if (cancelBtn) {
    cancelBtn.classList.toggle("hidden", !activeRunning);
    cancelBtn.disabled = !activeRunning;
  }
  updateRecoveryControls(activeRunning);
}

export function updateRecoveryControls(activeRunning = false) {
  const hasSession = Boolean(state.sessionId);
  const notCompleted = Boolean(state.phase && state.phase !== "completed");
  const notBlocked = !state.safetyBlocked;
  const canResume = hasSession && notCompleted && notBlocked && !activeRunning;
  const hasProposals = Object.keys(state.proposals || {}).length > 0;
  const canCompilePartial = hasSession && notCompleted && notBlocked && !activeRunning && hasProposals;

  const resumeBtn = document.getElementById("resume-btn");
  if (resumeBtn) {
    resumeBtn.classList.toggle("hidden", !(canResume && state.failureReason));
    resumeBtn.disabled = !canResume;
  }
  const tickerResumeBtn = document.getElementById("ticker-resume-btn");
  if (tickerResumeBtn) {
    tickerResumeBtn.classList.toggle("hidden", !(canResume && state.failureReason));
    tickerResumeBtn.disabled = !canResume;
  }
  const partialBtn = document.getElementById("partial-report-btn");
  if (partialBtn) {
    partialBtn.classList.toggle("hidden", !canCompilePartial);
    partialBtn.disabled = !canCompilePartial;
  }
}

export function renderLaunchPreview() {
  const el = document.getElementById("preview-launch");
  if (!el) return;
  const budget = document.getElementById("budget-input")?.value || state.budgetPerAgent || 25;
  const rawMode = document.getElementById("search-mode-select")?.value || "mcts";
  const modeLabel = formatSearchMode(rawMode);
  const rollouts = document.getElementById("mcts-rollouts-input")?.value || 3;
  const beamWidth = document.getElementById("beam-width-input")?.value || 2;
  const modeDetail =
    rawMode === "mcts"
      ? ` · ${escapeHtml(rollouts)} rollouts`
      : rawMode === "beam_search"
        ? ` · width ${escapeHtml(beamWidth)}`
        : "";
  const rawProv = document.getElementById("provider-select")?.value || "benchmark";
  const prov = rawProv === "openai_compatible" ? "OpenAI-Compatible" : rawProv;
  const budgetPolicy = document.getElementById("budget-policy-select")?.value || "equal";
  const derivMode = document.getElementById("derivation-mode-select")?.value || "monolithic";
  const phase0On = Boolean(document.getElementById("phase0-spec-toggle")?.checked);
  const triOn = Boolean(document.getElementById("triangulation-toggle")?.checked);
  const featureBadges = [];
  if (phase0On) featureBadges.push('<span class="badge">Phase 0 Spec</span>');
  if (triOn) featureBadges.push('<span class="badge">Triangulation</span>');
  if (derivMode === "lemma_dag") featureBadges.push('<span class="badge">Lemma DAG</span>');
  if (budgetPolicy === "compute_heavy") featureBadges.push('<span class="badge">Compute-Heavy</span>');
  const problem = document.getElementById("problem-input")?.value.trim() || "No active project selected — switch or create one via 📁 Projects";
  el.innerHTML = `
    <div style="font-size:14px;color:var(--text-main);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
      ${escapeHtml(problem)}
    </div>
    <div class="preview-row">
      <span class="badge">B = ${escapeHtml(budget)} / agent</span>
      <span class="badge">${escapeHtml(modeLabel)}${modeDetail}</span>
      <span class="badge">Backend: ${escapeHtml(prov)}</span>
      ${featureBadges.join("")}
      <span class="badge">${state.sessionId ? `Active: ${escapeHtml(state.sessionId)}` : "Ready to launch"}</span>
    </div>
  `;
}

export function renderSessionsPreview() {
  const el = document.getElementById("preview-sessions");
  if (!el) return;
  const list = state.savedSessions || [];
  const latest = list[0];
  el.innerHTML = `
    <div class="preview-row">
      <span class="badge">${list.length} ${list.length === 1 ? "run" : "runs"}</span>
      ${latest ? `<span class="badge">Last: ${escapeHtml(latest.session_id)} (${escapeHtml(formatPhaseName(latest.phase))})</span>` : ""}
    </div>
    <div class="subtitle">${latest ? `${latest.total_calls_used}/${latest.total_capacity} calls · ${latest.mcts_nodes_count} MCTS nodes` : "Project run history appears here"}</div>
  `;
}

export function renderSavedSessionsList(list) {
  const container = document.getElementById("saved-sessions-list");
  if (!container) return;
  if (!list.length) {
    container.innerHTML = '<p class="empty-hint">No sessions in this project yet. Launch a deliberation to create one.</p>';
    return;
  }
  container.innerHTML = list
    .map(
      (s) => `
      <div class="saved-session-card">
        <div style="min-width:0;flex:1;">
          <div style="font-size:13px;">
            <strong>[${escapeHtml(s.session_id)}]</strong>
            <span class="badge">${escapeHtml(s.phase)}</span>
            <span class="badge">Gen ${s.generation}</span>
            <span class="badge">Calls ${s.total_calls_used}/${s.total_capacity}</span>
            <span class="badge">MCTS ${s.mcts_nodes_count} nodes</span>
          </div>
          <div class="subtitle" style="margin-top:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
            ${escapeHtml(s.problem)}
          </div>
        </div>
        <button type="button" class="btn btn-secondary" data-resume-session="${escapeHtml(s.session_id)}">
          Resume / Open →
        </button>
      </div>`
    )
    .join("");
}

export function setLaunchError(message) {
  const el = document.getElementById("launch-error-banner");
  if (!el) return;
  if (!message) {
    el.textContent = "";
    el.classList.add("hidden");
  } else {
    el.textContent = message;
    el.classList.remove("hidden");
  }
}
