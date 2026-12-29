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

export function renderMechanismDagSvg(dag) {
  const nodes = Object.values(dag?.nodes ?? {});
  if (nodes.length === 0) {
    return '<p class="vibe-empty-dag">No mechanism steps recorded.</p>';
  }
  const width = 640;
  const rowHeight = 64;
  const height = Math.max(80, nodes.length * rowHeight + 24);
  const items = nodes.map((node, idx) => {
    const y = 16 + idx * rowHeight;
    const title = escapeHtml(node?.title ?? node?.step_id ?? "Step");
    const grade = escapeHtml(node?.evidence_grade ?? "HYPOTHESIZED");
    return [
      `<rect x="16" y="${y}" width="608" height="44" rx="6" fill="#1e293b" stroke="#475569" />`,
      `<text x="28" y="${y + 20}" fill="#f8fafc" font-size="13">${title}</text>`,
      `<text x="28" y="${y + 36}" fill="#94a3b8" font-size="11">${grade}</text>`,
    ].join("");
  });
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}" class="vibe-mechanism-dag">${items.join("")}</svg>`;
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

export function initDomainModule(manifest) {
  state.domainModule = {
    domainId: DOMAIN_ID,
    manifest,
    brandIcon: BRAND_ICON,
    faviconUrl: FAVICON_URL,
    proverLabels: PROVER_LABELS,
    kbProvenanceLabels: KB_PROVENANCE_LABELS,
    zoneIcons: ZONE_ICONS,
    extractKbProvenanceFromCheck,
    renderKbProvenanceBadge,
    renderEntityBadge,
    renderMechanismDagSvg,
    safeHttpUrl,
  };
  applyBrandIconAndFavicon();
  applyVibeLaunchConsoleLabels();
}
