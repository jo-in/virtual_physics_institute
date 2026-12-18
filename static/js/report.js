/* Dual-format publication viewer (ASD-STE100 + Technical Physics Paper) and preview tile. */

import { escapeHtml, renderMarkdownToHtml, state, typesetMath } from "./state.js";

export function renderReportPreview() {
  const el = document.getElementById("preview-report");
  if (!el) return;
  if (state.report) {
    const vStatus = state.report.final_verification?.status;
    const pillMap = {
      VERIFIED: ["status-VERIFIED", "Published · Verified ✓"],
      WARNING: ["status-WARNING", "Published · Warning"],
      UNAVAILABLE: ["status-UNAVAILABLE", "Published · Unverified"],
      FAILED: ["status-FAILED", "Published · Failed"],
    };
    const [pillCls, pillText] = pillMap[vStatus] || ["status-PENDING", "Published"];
    el.innerHTML = `
      <div class="preview-row">
        <span class="status-pill ${pillCls}">${pillText}</span>
        <span class="badge">STE-100 + Technical Paper</span>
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

  container.innerHTML = `
    <div class="report-header-bar">
      <div>
        <h2>${escapeHtml(r.title)}</h2>
        <div style="font-size:12px;color:var(--text-muted);">
          Co-Authors: ${escapeHtml(r.contributors.join(", "))} ·
          Generations: ${r.generations_completed} ·
          Total Budgeted LLM Calls: ${r.total_llm_calls_used} ·
          Final Verification Suite: <strong style="color:var(--verified)">${r.final_verification.status}</strong>
        </div>
      </div>
      <a href="${downloadUrl}" class="btn btn-primary" style="text-decoration:none;">⬇ Download Full .md Report</a>
    </div>

    <div class="report-section-card ste100-card math-target">
      <span class="section-tag tag-ste">Part I · Plain Simplified Technical English (ASD-STE100)</span>
      <div class="markdown-body">${renderMarkdownToHtml(r.ste100_plain_english_markdown)}</div>
    </div>

    <div class="report-section-card paper-card math-target">
      <span class="section-tag tag-paper">Part II · Full Technical Physics Paper (Mathematics &amp; Derivations)</span>
      <div class="markdown-body">${renderMarkdownToHtml(r.technical_paper_markdown)}</div>
      <h3 style="margin-top:16px;margin-bottom:6px;font-size:14px;">Appendix: Final Automated Multi-Prover Verification (SymPy + Cadabra2 + Lean 4 / PhysLean)</h3>
      ${
        r.final_verification_caveat
          ? `<div class="empty-hint" style="border-left:3px solid #f59e0b;padding:6px 10px;margin-bottom:8px;"><strong>Caveat:</strong> ${escapeHtml(r.final_verification_caveat)}</div>`
          : ""
      }
      ${
        r.final_verification.checks && r.final_verification.checks.length
          ? r.final_verification.checks
              .map(
                (c) => `
                <div style="margin-top:10px;">
                  <div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:4px;">
                    <strong>${escapeHtml(c.prover.toUpperCase())} (${escapeHtml(c.engine_used)}, ${c.duration_ms} ms)</strong>
                    <span class="status-pill status-${c.status}">${c.status}</span>
                  </div>
                  <pre class="code-block">${escapeHtml(c.code)}\n\n# Output:\n${escapeHtml(
                  c.stdout || c.stderr || "(verified)"
                )}</pre>
                </div>`
              )
              .join("")
          : `<pre class="code-block">${escapeHtml(r.final_verification.code)}\n\n# Execution Output (${r.final_verification.status}, ${r.final_verification.duration_ms} ms):\n${escapeHtml(r.final_verification.stdout)}</pre>`
      }
    </div>
  `;

  if (state.activeModal === "report") {
    typesetMath(container);
  }
}
