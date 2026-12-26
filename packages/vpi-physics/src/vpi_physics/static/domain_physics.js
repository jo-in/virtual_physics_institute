/* Physics domain UI module loaded dynamically from GET /api/domain/manifest. */

import { state } from "/static/js/state.js";

export const DOMAIN_ID = "physics";

export const PROVER_LABELS = {
  sympy: "SymPy",
  cadabra2: "Cadabra2",
  lean4: "Lean 4",
};

export const ZONE_ICONS = {
  library: "📚",
  chalkboard: "∑",
  scholars_commons: "★",
  compute_lab: "⚙️",
  podium: "⚖️",
};

export function initDomainModule(manifest) {
  state.domainModule = {
    domainId: DOMAIN_ID,
    manifest,
    proverLabels: PROVER_LABELS,
    zoneIcons: ZONE_ICONS,
  };
}
