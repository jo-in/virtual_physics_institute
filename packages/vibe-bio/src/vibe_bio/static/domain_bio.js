/* VIBE Bio Engineering domain UI module loaded dynamically from GET /api/domain/manifest. */

import { state } from "/static/js/state.js";

export const DOMAIN_ID = "vibe";
export const BRAND_ICON = ".: β :.";
export const FAVICON_URL = "/static/domain/favicon.svg";

export const PROVER_LABELS = {
  bio_compute: "Bio Compute & Sensitivity",
  bio_sensitivity: "Multi-Parameter Sensitivity Sweep",
  bio_offline_sanity: "Offline Bio & Assay Sanity",
  bio_kb: "KB & Residue Grounder",
  bio_expression: "GTEx / HPA Expression Context",
  bio_pathway_edges: "STRING / Reactome Pathway Edges",
  bio_rigor: "Citation, Confounder & Safety Gate",
};

export const PRIMARY_PROVERS = [
  "bio_compute",
  "bio_kb",
  "bio_rigor",
  "bio_sensitivity",
];

export function canExtractReference(paper) {
  return Boolean(paper && paper.reference_id);
}

export const KB_PROVENANCE_LABELS = {
  LIVE_KB: "Live KB",
  CACHED_KB: "Cached KB",
  OFFLINE_FIXTURE: "Offline Fixture",
  UNRESOLVED: "Unresolved KB",
};

export const ZONE_ICONS = {
  library: "PubMed",
  chalkboard: "DAG",
  scholars_commons: "Fellows",
  compute_lab: "Lab",
  podium: "IBC",
};

export function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function safeHttpUrl(rawUrl) {
  const value = String(rawUrl ?? "").trim();
  if (!value) return "";
  try {
    const parsed = new URL(value);
    if (parsed.protocol === "https:" || parsed.protocol === "http:") {
      return parsed.href;
    }
  } catch {
    return "";
  }
  return "";
}

export function extractKbProvenanceFromCheck(check) {
  const stdout = String(check?.stdout ?? "");
  const stdoutMatch = stdout.match(/\[KB_PROVENANCE=([^\]]+)\]/);
  if (stdoutMatch) return stdoutMatch[1].trim();
  const code = String(check?.code ?? "");
  const codeMatch = code.match(/(?:^|;)provenance=([^;\s]+)/);
  if (codeMatch) return codeMatch[1].trim();
  return "";
}

export function renderKbProvenanceBadge(provenance) {
  const raw = String(provenance ?? "").trim();
  if (!raw) return "";
  const key = raw.toUpperCase();
  const label = KB_PROVENANCE_LABELS[key] ?? raw;
  const safeKey = escapeHtml(key);
  const safeLabel = escapeHtml(label);
  return `<span class="vibe-kb-provenance-badge" data-kb-provenance="${safeKey}">${safeLabel}</span>`;
}

export function renderEntityBadge(entity) {
  const registry = escapeHtml(entity?.registry ?? "");
  const accession = escapeHtml(entity?.accession ?? "");
  const label = escapeHtml(entity?.symbol_or_name ?? accession);
  const status = escapeHtml(entity?.status ?? "DECLARED");
  const provBadge = entity?.kb_provenance ? ` ${renderKbProvenanceBadge(entity.kb_provenance)}` : "";
  return `<span class="vibe-entity-badge" data-registry="${registry}" data-accession="${accession}" data-status="${status}">${label} (${registry}:${accession})${provBadge}</span>`;
}

export function renderMechanismDagSvg(dag, bottleneckReport = null) {
  const nodes = Object.values(dag?.nodes ?? {});
  if (nodes.length === 0) {
    return '<p class="vibe-empty-dag">No mechanism steps recorded.</p>';
  }
  const bottleneck = bottleneckReport?.bottleneck_edge ?? null;
  const propagatedGrades = bottleneckReport?.propagated_node_grades ?? {};
  const bannerHeight = bottleneck ? 34 : 0;
  const width = 640;
  const rowHeight = 68;
  const height = Math.max(84, bannerHeight + nodes.length * rowHeight + 24);
  const parts = [];
  if (bottleneck) {
    const edgeLabel = escapeHtml(
      `Bottleneck edge: ${bottleneck.source_id ?? "?"} -> ${bottleneck.target_id ?? "?"} ` +
        `(${bottleneck.edge_evidence_grade ?? "HYPOTHESIZED"}, leverage=${bottleneck.leverage_score ?? 0})`,
    );
    parts.push(
      `<rect x="16" y="8" width="608" height="24" rx="4" fill="#451a03" stroke="#f59e0b" data-bottleneck-banner="true" />`,
      `<text x="28" y="24" fill="#fde68a" font-size="11">${edgeLabel}</text>`,
    );
  }
  nodes.forEach((node, idx) => {
    const y = 16 + bannerHeight + idx * rowHeight;
    const stepId = String(node?.step_id ?? "");
    const title = escapeHtml(node?.title ?? (stepId || "Step"));
    const grade = escapeHtml(node?.evidence_grade ?? "HYPOTHESIZED");
    const propGrade = propagatedGrades[stepId] ? escapeHtml(propagatedGrades[stepId]) : "";
    const status = String(node?.verification_status ?? "PENDING").toUpperCase();
    const isFalsified = status === "FALSIFIED";
    const isBottleneckTarget = Boolean(bottleneck && bottleneck.target_id === stepId);
    const negNotes = Array.isArray(node?.negative_result_notes) ? node.negative_result_notes.length : 0;

    let fill = "#1e293b";
    let stroke = "#475569";
    if (isFalsified) {
      fill = "#450a0a";
      stroke = "#ef4444";
    } else if (isBottleneckTarget) {
      fill = "#292524";
      stroke = "#f59e0b";
    } else if (status === "VERIFIED") {
      stroke = "#10b981";
    }

    const subtitleParts = [grade];
    if (propGrade && propGrade !== grade) {
      subtitleParts.push(`propagated: ${propGrade}`);
    }
    subtitleParts.push(`status: ${escapeHtml(status)}`);
    if (negNotes > 0) {
      subtitleParts.push(`negative notes: ${negNotes}`);
    }
    if (isBottleneckTarget) {
      subtitleParts.push("BOTTLENECK");
    }

    parts.push(
      `<g data-step-id="${escapeHtml(stepId)}" data-status="${escapeHtml(status)}" data-bottleneck="${isBottleneckTarget ? "true" : "false"}">`,
      `<rect x="16" y="${y}" width="608" height="48" rx="6" fill="${fill}" stroke="${stroke}" />`,
      `<text x="28" y="${y + 20}" fill="#f8fafc" font-size="13">${title}</text>`,
      `<text x="28" y="${y + 38}" fill="#cbd5e1" font-size="11">${subtitleParts.join(" | ")}</text>`,
      `</g>`,
    );
  });
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}" class="vibe-mechanism-dag">${parts.join("")}</svg>`;
}

export function renderRound2ContinuationCard(continuation, round2Session = null) {
  if (!continuation) {
    return "";
  }
  const priorSid = escapeHtml(continuation.prior_session_id ?? "");
  const verdict = escapeHtml(continuation.verdict ?? "");
  const falsified = (continuation.falsified_step_ids ?? []).map((id) => escapeHtml(id)).join(", ") || "None";
  const surviving = (continuation.surviving_step_ids ?? []).map((id) => escapeHtml(id)).join(", ") || "None";
  const bottleneck = escapeHtml(continuation.bottleneck_edge_summary ?? "");
  const negItems = (continuation.negative_result_memory ?? [])
    .slice(0, 5)
    .map((m) => `<li>${escapeHtml(m)}</li>`)
    .join("");
  const negBlock = negItems ? `<ul class="vibe-neg-memory">${negItems}</ul>` : "";
  const r2Action = round2Session?.session_id
    ? `<span class="vibe-round2-badge" data-round2-session-id="${escapeHtml(round2Session.session_id)}">Round ${escapeHtml(round2Session.dbtl_round_number ?? 2)} Session: ${escapeHtml(round2Session.session_id)}</span>`
    : `<button type="button" class="vibe-round2-launch-btn" data-action="launch-round2" data-prior-session-id="${priorSid}">Launch DBTL Round-2 Redesign</button>`;
  return [
    `<section class="vibe-round2-card" data-prior-session-id="${priorSid}" data-verdict="${verdict}">`,
    `<h4>DBTL Round-2 Continuation (${verdict})</h4>`,
    `<p><strong>Falsified:</strong> ${falsified} | <strong>Surviving:</strong> ${surviving}</p>`,
    bottleneck ? `<p class="vibe-bottleneck-note">${bottleneck}</p>` : "",
    negBlock,
    `<div class="vibe-round2-actions">${r2Action}</div>`,
    `</section>`,
  ].join("");
}

function applyBrandIconAndFavicon() {
  if (typeof document === "undefined") return;
  const iconEl = document.querySelector(".brand-icon");
  if (iconEl) iconEl.textContent = BRAND_ICON;
  let link = document.querySelector('link[rel="icon"]');
  if (!link) {
    link = document.createElement("link");
    link.setAttribute("rel", "icon");
    document.head.appendChild(link);
  }
  link.setAttribute("type", "image/svg+xml");
  link.setAttribute("href", FAVICON_URL);
}

function setCheckboxLabelText(checkboxId, text) {
  const input = document.getElementById(checkboxId);
  const label = input?.closest("label");
  if (!label) return;
  for (const node of label.childNodes) {
    if (node.nodeType === Node.TEXT_NODE && node.textContent.trim()) {
      node.textContent = ` ${text}`;
      return;
    }
  }
  label.appendChild(document.createTextNode(` ${text}`));
}

function applyVibeLaunchConsoleLabels() {
  if (typeof document === "undefined") return;
  const projectDisplay = document.getElementById("launch-project-display");
  const projectCard = projectDisplay?.closest(".control-card");
  if (projectCard) {
    const heading = projectCard.querySelector("h3");
    if (heading) {
      heading.textContent = "1. Current selected project";
    }
    const dupLabel = projectCard.querySelector("label");
    if (dupLabel && dupLabel.textContent.trim() === "Current Project") {
      dupLabel.remove();
    }
  }
  const advSummary = document.querySelector("#advanced-physics-controls > summary");
  if (advSummary) {
    advSummary.textContent = "Advanced Bio Engine (Phase 0 Bio Spec, Triangulation, Mechanism DAG, REPL)";
  }
  const dagOption = document.querySelector('#derivation-mode-select option[value="lemma_dag"]');
  if (dagOption) {
    dagOption.textContent = "Verified Mechanism DAG";
  }
  setCheckboxLabelText("phase0-spec-toggle", "Phase 0 Frozen Biological Constraint Spec");
  setCheckboxLabelText(
    "triangulation-toggle",
    "Cross-Method Triangulation (Kinetic / Structural / Systems / Wildcard)",
  );
  setCheckboxLabelText("skip-ste100-toggle", "Skip Part I (DBTL Decision Card) summary to save calls");
}

let _round2ListenerAttached = false;

function attachRound2ActionListener() {
  if (typeof document === "undefined" || _round2ListenerAttached) return;
  _round2ListenerAttached = true;
  document.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target.closest('[data-action="launch-round2"]') : null;
    if (!target) return;
    const priorSessionId = target.getAttribute("data-prior-session-id") || "";
    document.dispatchEvent(
      new CustomEvent("vibe:launch-round2", {
        bubbles: true,
        detail: { priorSessionId },
      }),
    );
  });
}

export function initDomainModule(manifest) {
  state.domainModule = {
    domainId: DOMAIN_ID,
    manifest,
    brandIcon: BRAND_ICON,
    faviconUrl: FAVICON_URL,
    proverLabels: PROVER_LABELS,
    primaryProvers: PRIMARY_PROVERS,
    kbProvenanceLabels: KB_PROVENANCE_LABELS,
    zoneIcons: ZONE_ICONS,
    canExtractReference,
    extractKbProvenanceFromCheck,
    renderKbProvenanceBadge,
    renderEntityBadge,
    renderMechanismDagSvg,
    renderRound2ContinuationCard,
    safeHttpUrl,
  };
  applyBrandIconAndFavicon();
  applyVibeLaunchConsoleLabels();
  attachRound2ActionListener();
}
