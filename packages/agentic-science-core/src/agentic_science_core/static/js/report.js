/* Dual-format publication viewer (ASD-STE100 + Technical Physics Paper) and preview tile. */

import {
  DEFAULT_AI_DISCLAIMER,
  DEFAULT_SIMULATED_NOTICE,
  escapeHtml,
  renderMarkdownToHtml,
  state,
  typesetMath,
} from "./state.js";

function isSimulatedReport(r) {
  if (!r) return false;
  if (r.is_simulated || r.simulated_notice || state.isSimulated) return true;
  const assignments = r.decorrelation?.agent_assignments;
  if (assignments && typeof assignments === "object") {
    const entries = Object.values(assignments);
    if (entries.length > 0 && entries.every((a) => a && a.provider === "benchmark")) {
      return true;
    }
  }
  return false;
}

export function renderReportPreview() {
  const el = document.getElementById("preview-report");
  if (!el) return;
  if (state.report) {
    const vStatus = state.report.final_verification?.status;
    const vTrust = state.report.final_verification?.trust_level;
    const isSpecVerified = vStatus === "VERIFIED" && vTrust === "SPEC_VERIFIED";
    const simulated = isSimulatedReport(state.report);
    const pillMap = {
      VERIFIED: [
        "status-VERIFIED",
        isSpecVerified ? "Published · Spec Verified ✓" : "Published · Script Passed",
      ],
      WARNING: ["status-WARNING", "Published · Warning"],
      UNAVAILABLE: ["status-UNAVAILABLE", "Published · Unverified"],
      FAILED: ["status-FAILED", "Published · Failed"],
    };
    const [pillCls, pillText] = state.report.is_incomplete
      ? ["status-WARNING", "Incomplete · Partial Work Saved"]
      : pillMap[vStatus] || ["status-PENDING", "Published"];
    el.innerHTML = `
      <div class="preview-row">
        <span class="status-pill ${pillCls}">${pillText}</span>
        ${simulated ? '<span class="status-pill status-WARNING">Simulated</span>' : ""}
        <span class="badge">${state.report.is_incomplete ? "Partial Draft" : "STE-100 + Technical Paper"}</span>
        <span class="badge">⬇ .md ready</span>
      </div>
      <div style="font-size:14px;color:var(--text-strong);font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
        ${escapeHtml(state.report.title)}
      </div>
    `;
  } else {
    el.innerHTML = `
      <div class="preview-row">
        <span class="status-pill status-PENDING">Pending · Phase 5</span>
        <span class="badge">STE-100 + LaTeX Paper + Prover Appendix</span>
      </div>
    `;
  }
}

export function renderFinalReport() {
  if (!state.report) return;
  const r = state.report;
  const container = document.getElementById("report-container");
  if (!container) return;
  const downloadUrl = `/api/sessions/${state.sessionId}/report.md`;

  const headers = {
    ...(state.domainManifest?.report_section_headers || {}),
    ...(r.report_section_headers || {}),
  };
  const specHeader = headers.spec || "Phase 0 Constraint Spec";
  const part1Header = headers.part1 || "Part I · Plain Simplified Technical English (ASD-STE100)";
  const part2Header = headers.part2 || "Part II · Full Technical Paper (Derivations & Analysis)";
  const downloadPrefix = state.domainManifest?.namespace_prefix || "vpi";
  const proverLabels = state.domainModule?.proverLabels || {};

  const isSpecVerified =
    r.final_verification.status === "VERIFIED" &&
    r.final_verification.trust_level === "SPEC_VERIFIED";
  const statusLabel =
    r.final_verification.status === "VERIFIED"
      ? isSpecVerified
        ? "Spec Verified ✓"
        : "Script Passed (Self-Check)"
      : r.final_verification.status;
  const scopeNote =
    r.final_verification.status === "VERIFIED" && !isSpecVerified
      ? `<div class="empty-hint" style="border-left:3px solid var(--border);padding:6px 10px;margin-bottom:8px;"><strong>Verification Scope:</strong> Automated self-authored scripts passed, but no user-written or user-approved ${escapeHtml(specHeader)} verified this result.</div>`
      : "";

  const simulated = isSimulatedReport(r);
  const incompleteBanner = r.is_incomplete
    ? `<div class="notice-banner notice-banner-warning" role="alert" style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
        <div><strong>⚠ Incomplete Run Report:</strong> ${escapeHtml(
          r.incomplete_notice ||
            "This session stopped before completing all phases. Partial proposals, verification logs, and critiques are preserved below."
        )}</div>
        ${
          state.phase && state.phase !== "completed"
            ? '<button type="button" class="btn btn-primary btn-sm" data-resume-active-session="1">↻ Resume Run to Complete</button>'
            : ""
        }
      </div>`
    : "";
  const convStatus = r.convergence_status || state.convergenceStatus || "NOT_CONVERGED";
  const convBadge =
    convStatus === "CONVERGED_SPEC_VERIFIED"
      ? '<span class="status-pill status-VERIFIED">Spec-Verified Convergence ✓</span>'
      : convStatus === "UNCONFIRMED_CONSENSUS"
        ? '<span class="status-pill status-WARNING">Unconfirmed (No Approved Spec)</span>'
        : "";
  const simulatedBanner = simulated
    ? `<div class="notice-banner notice-banner-warning" role="alert"><strong>⚠ Simulated Results:</strong> ${escapeHtml(
        r.simulated_notice || state.simulatedNotice || DEFAULT_SIMULATED_NOTICE
      )}</div>`
    : "";
  const aiDisclaimerBanner = `<div class="notice-banner notice-banner-ai" role="note"><strong>ℹ AI Can Make Mistakes:</strong> ${escapeHtml(
    r.ai_disclaimer || state.domainManifest?.ai_disclaimer || DEFAULT_AI_DISCLAIMER
  )}</div>`;

  container.innerHTML = `
    <div class="report-header-bar">
      <div>
        <h2>${r.is_incomplete ? "[INCOMPLETE] " : ""}${escapeHtml(r.title)}</h2>
        <div style="font-size:12px;color:var(--text-muted);">
          Co-Authors: ${escapeHtml(r.contributors.join(", "))} ·
          Generations: ${r.generations_completed} ·
          Total Budgeted LLM Calls: ${r.total_llm_calls_used} ·
          Final Check Status: <span class="status-pill status-${escapeHtml(r.final_verification.status)}">${escapeHtml(statusLabel)}</span>
          ${convBadge}
        </div>
      </div>
      <button type="button" class="btn btn-primary" data-download-report="${escapeHtml(downloadUrl)}" data-download-filename="${escapeHtml(downloadPrefix)}_${escapeHtml(state.sessionId || "session")}_report.md">⬇ Download Full .md Report</button>
    </div>

    ${incompleteBanner}
    ${simulatedBanner}
    ${aiDisclaimerBanner}

    <div class="report-section-card ste100-card math-target">
      <span class="section-tag tag-ste">${escapeHtml(part1Header)}</span>
      <div class="markdown-body">${renderMarkdownToHtml(r.ste100_plain_english_markdown)}</div>
    </div>

    <div class="report-section-card paper-card math-target">
      <span class="section-tag tag-paper">${escapeHtml(part2Header)}</span>
      <div class="markdown-body">${renderMarkdownToHtml(r.technical_paper_markdown)}</div>
      <h3 style="margin-top:16px;margin-bottom:6px;font-size:14px;">Appendix: ${
        isSpecVerified
          ? "Spec-Verified Multi-Prover Verification"
          : "Automated Verification Checks"
      }</h3>
      ${scopeNote}
      ${(() => {
        let renderedCaveat = r.final_verification_caveat || "";
        const marker = "### Referee Sign-Off Caveats";
        if (renderedCaveat && r.technical_paper_markdown && r.technical_paper_markdown.includes(marker)) {
          const tail = r.technical_paper_markdown.split(marker, 2)[1] || "";
          for (const line of tail.split(/\r?\n/)) {
            const stripped = line.trim();
            if (stripped.startsWith("- ")) {
              const bullet = stripped.slice(2).trim();
              if (bullet) {
                const escaped = bullet.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
                renderedCaveat = renderedCaveat.replace(new RegExp(`(?:^|\\s+)${escaped}(?=\\s|$)`, "g"), " ");
              }
            }
          }
          renderedCaveat = renderedCaveat.replace(/\s+/g, " ").trim();
        }
        return renderedCaveat
          ? `<div class="empty-hint" style="border-left:3px solid #f59e0b;padding:6px 10px;margin-bottom:8px;"><strong>Caveat:</strong> ${escapeHtml(renderedCaveat)}</div>`
          : "";
      })()}
      ${
        r.final_verification.checks && r.final_verification.checks.length
          ? r.final_verification.checks
              .map((c) => {
                const cLabel =
                  c.status === "VERIFIED"
                    ? isSpecVerified
                      ? "VERIFIED"
                      : "SCRIPT PASSED"
                    : c.status;
                const proverName = proverLabels[c.prover] || c.prover.toUpperCase();
                return `
                <div style="margin-top:10px;">
                  <div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:4px;">
                    <strong>${escapeHtml(proverName)} (${escapeHtml(c.engine_used)}, ${c.duration_ms} ms)</strong>
                    <span class="status-pill status-${escapeHtml(c.status)}">${escapeHtml(cLabel)}</span>
                  </div>
                  <pre class="code-block">${escapeHtml(c.code)}\n\n# Output:\n${escapeHtml(
                  c.stdout || c.stderr || "(no output)"
                )}</pre>
                </div>`;
              })
              .join("")
          : `<pre class="code-block">${escapeHtml(r.final_verification.code)}\n\n# Execution Output (${escapeHtml(statusLabel)}, ${r.final_verification.duration_ms} ms):\n${escapeHtml(r.final_verification.stdout || r.final_verification.stderr || "(no output)")}</pre>`
      }
    </div>
  `;

  if (state.activeModal === "report") {
    typesetMath(container);
  }
}
