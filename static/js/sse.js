/* Server-Sent Events (SSE) subscription client with sequence deduplication and event dispatch. */

import { refreshCompressedBlackboard, refreshSavedSessionsList } from "./api.js";
import {
  formatVerificationStatus,
  renderAgentRoster,
  renderArxivList,
  renderChalkboardPreview,
  renderConstraintSpecPanel,
  renderLabPreview,
  renderLeaderboard,
  renderLemmaGraphPanel,
  renderLibraryPreview,
  renderProposals,
  renderScratchpadConsole,
  renderSeminarPreview,
  renderSympyConsole,
  renderTeamPreview,
  renderTriangulationPanel,
} from "./chalkboard.js";
import { renderMapPreview, renderSpatialAvatars } from "./map.js";
import { renderMctsPreview, renderMctsTree } from "./mcts.js";
import { renderFinalReport, renderReportPreview } from "./report.js";
import {
  appendFeedItem,
  formatPhaseName,
  formatZoneName,
  markTileUnread,
  renderActiveDirectives,
  renderLaunchPreview,
  setCancelButtonState,
  setLaunchError,
  state,
  updateLiveTicker,
  updatePhaseStepper,
  updateRecoveryControls,
  updateSpeechBanner,
} from "./state.js";

export function connectSSE(sessionId, afterSeq = 0) {
  if (state.eventSource) {
    state.eventSource.close();
    state.eventSource = null;
  }
  if (state.phase === "completed" || state.failureReason || state.safetyBlocked) {
    return;
  }
  const startSeq = Math.max(0, Number(afterSeq) || 0);
  const url =
    startSeq > 0
      ? `/api/sessions/${sessionId}/events?after_seq=${encodeURIComponent(String(startSeq))}`
      : `/api/sessions/${sessionId}/events`;
  const es = new EventSource(url);
  state.eventSource = es;
  state.lastEventSeq = startSeq;

  // The server tags each event with `id: <seq>`, so the browser sends Last-Event-ID on
  // auto-reconnect. Dedupe by seq as well in case a replay overlaps already-handled events.
  es.onmessage = async (msg) => {
    if (state.eventSource !== es) return;
    let ev;
    try {
      ev = JSON.parse(msg.data);
    } catch (_) {
      return;
    }
    if (ev.seq <= state.lastEventSeq) return;
    state.lastEventSeq = ev.seq;
    handleWorldEvent(ev);
    if (
      ev.event_type === "session_completed" ||
      ev.event_type === "session_failed" ||
      ev.event_type === "session_cancelled" ||
      ev.event_type === "safety_gate_blocked"
    ) {
      es.close();
    }
  };

  es.onerror = () => {
    if (state.eventSource !== es) return;
    if (state.phase === "completed" || state.failureReason || state.safetyBlocked) {
      es.close();
    } else if (es.readyState === EventSource.CLOSED) {
      state.eventSource = null;
      updateLiveTicker("Live event stream disconnected (closed by server).");
    } else {
      updateLiveTicker("Live event stream reconnecting…");
    }
  };
}

export async function handleWorldEvent(ev) {
  state.eventCount += 1;
  document.getElementById("event-counter").textContent = `${state.eventCount} events`;
  state.generation = ev.generation;
  document.getElementById("metric-gen").textContent = `Gen ${ev.generation}`;

  const p = ev.payload || {};

  switch (ev.event_type) {
    case "phase_changed":
      state.phase = p.phase;
      updatePhaseStepper(p.phase, {
        running: p.phase !== "completed" && p.phase !== "idle",
        failedPhase: null,
      });
      appendFeedItem(`Phase → ${formatPhaseName(p.phase)} (Gen ${p.generation})`, "State transition", false);
      updateLiveTicker(`Phase ${formatPhaseName(p.phase)} · Generation ${p.generation}`);
      refreshCompressedBlackboard();
      renderLaunchPreview();
      break;

    case "agent_moved": {
      const ag = state.agents[p.agent_id];
      if (ag) {
        ag.current_zone = p.zone;
        ag.status_text = p.status_text;
        if (p.speech) ag.last_speech = p.speech;
      }
      renderSpatialAvatars();
      renderAgentRoster();
      renderMapPreview();
      if (p.speech) {
        state.lastSpeech = { speaker: p.agent_name, text: p.speech };
        updateSpeechBanner(p.agent_name, p.speech);
        updateLiveTicker(`${p.agent_name} → ${formatZoneName(p.zone)}: ${p.speech}`);
        appendFeedItem(
          `${p.agent_name} → ${formatZoneName(p.zone)}`,
          p.speech,
          Boolean(p.is_scholar)
        );
      }
      markTileUnread("map");
      break;
    }

    case "budget_updated": {
      const ag = state.agents[p.agent_id];
      if (ag) {
        ag.calls_used = p.calls_used;
        ag.max_calls = p.max_calls;
      }
      state.totalCallsUsed = p.total_calls_used;
      state.totalCapacity = p.total_session_capacity;
      document.getElementById("metric-total-calls").textContent = `${state.totalCallsUsed} / ${state.totalCapacity}`;
      renderAgentRoster();
      renderTeamPreview();
      break;
    }

    case "arxiv_fetch_failed":
      state.arxivFetchError = p.reason || "Library fetch unavailable";
      renderArxivList();
      renderLibraryPreview();
      markTileUnread("library");
      appendFeedItem(
        "⚠ Library Fetch Failed",
        `Could not fetch library papers (${state.arxivFetchError}); proceeding with ${p.pinned_count || 0} user-pinned paper(s) only.`,
        false
      );
      break;

    case "arxiv_loaded":
      state.papers = p.papers || [];
      if ("fetch_error" in p) {
        state.arxivFetchError = p.fetch_error || null;
      }
      renderArxivList();
      renderLibraryPreview();
      markTileUnread("library");
      if (!p.fetch_error) {
        appendFeedItem("Library Grounded", `Loaded ${state.papers.length} relevant reference(s) & constraints.`, false);
      }
      break;

    case "constraint_spec_approved":
      state.constraintSpec = p.constraint_spec || state.constraintSpec;
      if (p.convergence_status) {
        state.convergenceStatus = p.convergence_status;
        if (state.report) {
          state.report.convergence_status = p.convergence_status;
        }
      }
      (p.upgraded_proposal_ids || []).forEach((pid) => {
        if (state.proposals[pid]?.verification) {
          state.proposals[pid].verification.trust_level = "SPEC_VERIFIED";
        }
      });
      if (
        state.report?.final_verification &&
        (p.upgraded_proposal_ids || []).includes(state.winningProposalId)
      ) {
        state.report.final_verification.trust_level = "SPEC_VERIFIED";
      }
      renderConstraintSpecPanel();
      renderProposals(state.winningProposalId);
      renderSympyConsole();
      renderChalkboardPreview();
      renderLabPreview();
      renderFinalReport();
      renderReportPreview();
      appendFeedItem(
        "✓ Phase 0 Constraint Spec Approved",
        `Spec approved by user; ${(p.upgraded_proposal_ids || []).length} passing proposal(s) promoted to Spec Verified.`,
        false
      );
      break;

    case "constraint_spec_frozen": {
      state.enablePhase0Spec = true;
      state.constraintSpec = p.constraint_spec || null;
      const specCheckCount =
        state.constraintSpec?.checks?.length || state.constraintSpec?.frozen_checks?.length || 0;
      updatePhaseStepper(state.phase);
      renderConstraintSpecPanel();
      renderChalkboardPreview();
      markTileUnread("chalkboard");
      appendFeedItem(
        state.domainManifest?.report_section_headers?.spec || "Phase 0 Frozen Physics Constraint Spec",
        `${state.constraintSpec?.title || "Constraint spec"} (${specCheckCount} checks)`,
        false
      );
      updateLiveTicker(`Phase 0 Constraint Spec frozen (${specCheckCount} checks)`);
      break;
    }

    case "constraint_spec_evaluated": {
      const target = state.proposals[p.proposal_id];
      if (target && target.verification) {
        target.verification.spec_pass_rate = p.spec_pass_rate;
        target.verification.spec_checks_passed = p.checks_passed;
        target.verification.spec_checks_total = p.checks_total;
        if (Array.isArray(p.results)) {
          target.verification.spec_check_results = p.results;
        }
        if (p.proposal_status) target.verification.status = p.proposal_status;
        if (p.trust_level) target.verification.trust_level = p.trust_level;
      }
      renderProposals(state.winningProposalId);
      renderSympyConsole();
      renderChalkboardPreview();
      renderLabPreview();
      markTileUnread("chalkboard");
      const specSuffix = p.trust_level === "SPEC_VERIFIED" ? " · ✓ Spec Verified" : "";
      appendFeedItem(
        `Phase 0 Spec Evaluated (${p.proposal_id}) → ${p.checks_passed}/${p.checks_total} passed${specSuffix}`,
        p.required_all_passed
          ? "All required Phase 0 spec checks passed."
          : "One or more required Phase 0 spec checks failed.",
        false
      );
      break;
    }

    case "lemma_graph_planned":
      state.lemmaGraph = p.lemma_graph || null;
      renderLemmaGraphPanel();
      renderChalkboardPreview();
      markTileUnread("chalkboard");
      appendFeedItem(
        "Verified Lemma DAG Planned",
        `Decomposed problem into ${Object.keys(state.lemmaGraph?.nodes || {}).length} dependency-ordered lemmas.`,
        false
      );
      break;

    case "lemma_verified":
      if (p.lemma_graph) state.lemmaGraph = p.lemma_graph;
      renderLemmaGraphPanel();
      renderChalkboardPreview();
      markTileUnread("chalkboard");
      appendFeedItem(
        `Lemma ${p.lemma?.lemma_id || ""} → ${formatVerificationStatus(p.lemma?.verification_status || "UPDATED", p.lemma?.trust_level || "")}`,
        p.lemma?.title || "",
        false
      );
      break;

    case "scratchpad_executed":
      state.scratchpadSteps.push(p);
      if (state.scratchpadSteps.length > 40) {
        state.scratchpadSteps = state.scratchpadSteps.slice(-40);
      }
      renderScratchpadConsole();
      renderLabPreview();
      markTileUnread("lab");
      appendFeedItem(
        `Compute REPL (${p.agent_name || p.agent_id} · turn ${p.turn}/${p.max_turns}) → ${p.status === "VERIFIED" ? "PASSED" : p.status}`,
        p.note || (p.stdout || p.stderr || "").slice(0, 160),
        false
      );
      break;

    case "adversarial_verification_completed": {
      const target = state.proposals[p.proposal_id];
      if (target && target.verification) {
        if (p.proposal_status) target.verification.status = p.proposal_status;
        if (p.trust_level) target.verification.trust_level = p.trust_level;
        if (p.adversarial_check) target.verification.adversarial_check = p.adversarial_check;
      }
      renderProposals(state.winningProposalId);
      renderSympyConsole();
      renderChalkboardPreview();
      markTileUnread("lab");
      appendFeedItem(
        `Referee Adversarial Check (${p.proposal_id}) → ${p.outcome || p.proposal_status}`,
        `${p.referee_name || "Referee"}: ${p.rationale || ""}`,
        false
      );
      break;
    }

    case "verification_audited":
      if (Array.isArray(p.script_assessments)) {
        p.script_assessments.forEach((a) => {
          const prop = state.proposals[a.target_proposal_id];
          if (prop && prop.verification) {
            prop.verification.script_tests_claim = a.tests_claim;
            prop.verification.script_relevance_rationale = a.rationale || "";
            if (a.tests_claim === false && prop.verification.trust_level !== "SPEC_VERIFIED") {
              prop.verification.trust_level = "SELF_VERIFIED_WEAK";
            }
          }
        });
        renderProposals(state.winningProposalId);
        renderChalkboardPreview();
      }
      appendFeedItem(
        `Referee Audit (Gen ${p.generation || state.generation})`,
        `${p.summary || ""} (${(p.fatal_flags || []).length} fatal flags, ${(p.suspicious_proposal_ids || []).length} flagged weak)`,
        false
      );
      break;

    case "triangulation_completed": {
      state.triangulationSummary = p.triangulation || null;
      const triIds = state.triangulationSummary?.triangulated_proposal_ids || [];
      triIds.forEach((pid) => {
        if (
          state.proposals[pid]?.verification?.status === "VERIFIED" &&
          state.proposals[pid].verification.trust_level !== "SPEC_VERIFIED"
        ) {
          state.proposals[pid].verification.trust_level = "TRIANGULATED_VERIFIED";
        }
      });
      renderTriangulationPanel();
      renderProposals(state.winningProposalId);
      renderChalkboardPreview();
      markTileUnread("chalkboard");
      appendFeedItem(
        "Cross-Method Triangulation Completed",
        `${state.triangulationSummary?.agreement_count || 0} agreed · ${state.triangulationSummary?.disagreement_count || 0} discrepancies · Triangulated: ${triIds.join(", ") || "none"}`,
        false
      );
      updateLiveTicker(`Triangulation: ${triIds.length} corroborated, ${state.triangulationSummary?.disagreement_count || 0} discrepancies`);
      break;
    }

    case "proposal_posted":
      state.proposals[p.proposal.proposal_id] = p.proposal;
      renderProposals(state.winningProposalId);
      renderChalkboardPreview();
      markTileUnread("chalkboard");
      break;

    case "verification_completed": {
      if (state.proposals[p.proposal_id]) {
        state.proposals[p.proposal_id].verification = p.verification;
      }
      renderProposals(state.winningProposalId);
      renderSympyConsole();
      renderChalkboardPreview();
      renderLabPreview();
      markTileUnread("lab");
      const vLabel =
        p.verification.status === "VERIFIED"
          ? p.verification.trust_level === "SPEC_VERIFIED"
            ? "SPEC VERIFIED"
            : "SCRIPT PASSED"
          : p.verification.status;
      appendFeedItem(
        `Compute Lab Suite: ${p.proposal_id} → ${vLabel}`,
        (p.verification.status === "FAILED" || p.verification.status === "UNAVAILABLE")
          ? p.verification.stderr
          : p.verification.stdout,
        false
      );
      break;
    }

    case "verification_unavailable":
      appendFeedItem(
        `⚠ Verification Sandbox Unavailable (${p.proposal_id || "suite"})`,
        p.reason || "Verification check could not run due to sandbox service outage.",
        false
      );
      renderLabPreview();
      markTileUnread("lab");
      updateLiveTicker(`Verification sandbox unavailable: ${p.reason || "outage"}`);
      break;

    case "final_verification_signed_off":
      appendFeedItem(
        `Computational Sign-off (${p.subject || "appendix"}) → ${p.verified ? "APPROVED" : "NOTED"}`,
        p.summary || "",
        false
      );
      markTileUnread("lab");
      break;

    case "manuscript_signed_off": {
      const mismatches = Array.isArray(p.mismatches) ? p.mismatches.filter(Boolean) : [];
      const caveats = Array.isArray(p.caveats) ? p.caveats.filter(Boolean) : [];
      const statusLabel = mismatches.length
        ? "REJECTED (SCRIPT MISMATCHES)"
        : p.approved
          ? "APPROVED"
          : "WITH RESERVATIONS";
      const detailParts = [];
      if (mismatches.length) {
        detailParts.push(`Mismatches: ${mismatches.join(" · ")}`);
      }
      if (caveats.length) {
        detailParts.push(caveats.join(" · "));
      }
      appendFeedItem(
        `Referee Manuscript Sign-off → ${statusLabel}`,
        detailParts.length ? detailParts.join(" | ") : "Validity boundaries reviewed.",
        mismatches.length > 0
      );
      markTileUnread("report");
      break;
    }

    case "llm_fallback":
      appendFeedItem(
        `⚠ LIVE LLM CALL FAILED (${p.agent_name})`,
        `${p.provider}:${p.model} · ${p.purpose} · ${p.reason}`,
        false
      );
      markTileUnread("seminar");
      updateLiveTicker(`Live LLM failed (${p.agent_name}): ${p.reason || "provider error"}`);
      break;

    case "safety_gate_warning":
      appendFeedItem(
        "⚠ Safety Policy Warning",
        `${p.reason || "Safety warning recorded"} (rule: ${p.rule_id || "policy"}, phase: ${p.phase || state.phase}).`,
        false
      );
      markTileUnread("seminar");
      break;

    case "safety_gate_blocked":
      state.safetyBlocked = true;
      state.failureReason = p.reason || "Session blocked by domain safety policy gate";
      state.report = null;
      {
        const reportEl = document.getElementById("report-container");
        if (reportEl) {
          reportEl.innerHTML =
            '<div class="empty-state">Report suppressed: session blocked by safety policy gate.</div>';
        }
        const tickerReportBtn = document.getElementById("ticker-report-btn");
        if (tickerReportBtn) tickerReportBtn.classList.add("hidden");
        ["step-btn", "directive-input", "directive-btn", "mcts-rollout-btn", "fork-branch-btn"].forEach(
          (elId) => {
            const el = document.getElementById(elId);
            if (el) el.disabled = true;
          }
        );
      }
      renderReportPreview();
      setCancelButtonState(false);
      updatePhaseStepper(p.phase || state.phase, { running: false, failedPhase: p.phase || state.phase });
      updateRecoveryControls(false);
      setLaunchError(state.failureReason);
      appendFeedItem(
        "🛑 Blocked by Safety Policy Gate",
        `${state.failureReason} (rule: ${p.rule_id || "policy"}, phase: ${p.phase || state.phase}). Partial report suppressed.`,
        true
      );
      markTileUnread("seminar");
      updateLiveTicker(`Safety gate blocked: ${p.rule_id || "policy"}`);
      break;

    case "session_failed":
      state.failureReason = p.reason || "Session stopped by an internal error";
      setCancelButtonState(false);
      {
        const failedPhase = p.failed_in_phase || state.phase;
        updatePhaseStepper(failedPhase, { running: false, failedPhase });
        const stepBtn = document.getElementById("step-btn");
        if (stepBtn && state.phase !== "completed") stepBtn.disabled = false;
      }
      updateRecoveryControls(false);
      setLaunchError(p.reason || "Session stopped by an internal error");
      appendFeedItem(
        "⚠ Session stopped by an internal error",
        `${p.reason} (phase: ${p.failed_in_phase}). Use ↻ Resume Run to retry or open the incomplete report.`,
        true
      );
      markTileUnread("seminar");
      updateLiveTicker(`Session failed: ${p.reason || "internal error"}`);
      break;

    case "session_cancelled":
      state.failureReason = p.reason || "Cancelled by Seminar Chair";
      setCancelButtonState(false);
      updatePhaseStepper(state.phase, { running: false });
      {
        const sBtn = document.getElementById("step-btn");
        if (sBtn && state.phase !== "completed") sBtn.disabled = false;
      }
      updateRecoveryControls(false);
      appendFeedItem(
        "⏹ Session run cancelled",
        `${p.reason || "Cancelled by Seminar Chair"} (phase: ${p.cancelled_in_phase || state.phase}).`,
        true
      );
      updateLiveTicker("Session run cancelled");
      refreshSavedSessionsList();
      renderLaunchPreview();
      break;

    case "repair_skipped":
      appendFeedItem(
        `⚠ Repair skipped on ${p.proposal_id} (${p.scholar_name})`,
        `Live scholar call failed (${p.reason}); canned patch NOT applied.`,
        true
      );
      break;

    case "scholar_patch_applied":
      state.proposals[p.proposal.proposal_id] = p.proposal;
      renderProposals(state.winningProposalId);
      renderSympyConsole();
      renderChalkboardPreview();
      renderLabPreview();
      markTileUnread("chalkboard");
      appendFeedItem(
        `★ PhD Scholar Rescue (${p.scholar_name}) on ${p.proposal.proposal_id}`,
        `${p.explanation} → Status: ${formatVerificationStatus(p.proposal.verification.status, p.proposal.verification.trust_level || "")}`,
        true
      );
      break;

    case "critique_posted":
      if (!state.critiques.some((c) => c.critique_id === p.critique.critique_id)) {
        state.critiques.push(p.critique);
      }
      renderProposals(state.winningProposalId);
      renderChalkboardPreview();
      markTileUnread("chalkboard");
      appendFeedItem(
        `Critique [${p.critique.severity}] on ${p.critique.target_proposal_id} Step ${p.critique.target_step_number}`,
        `${p.critique.reviewer_name}: ${p.critique.objection}`,
        Boolean(p.critique.is_scholar_interjection)
      );
      break;

    case "vote_tallied":
      state.leaderboard = p.leaderboard || [];
      state.winningProposalId = p.winning_proposal_id;
      if (p.convergence_status) {
        state.convergenceStatus = p.convergence_status;
      }
      state.leaderboard.forEach((row) => {
        if (state.proposals[row.proposal_id]) {
          state.proposals[row.proposal_id].average_score = row.final_score;
          state.proposals[row.proposal_id].pruned = row.pruned;
        }
      });
      renderProposals(p.winning_proposal_id);
      renderLeaderboard(p.winning_proposal_id);
      renderSeminarPreview();
      markTileUnread("seminar");
      {
        const convNote =
          p.convergence_status === "CONVERGED_SPEC_VERIFIED"
            ? " · Spec-Verified Convergence ✓"
            : p.convergence_status === "UNCONFIRMED_CONSENSUS"
              ? " · Unconfirmed (no approved Phase 0 spec)"
              : "";
        appendFeedItem(
          `Gen ${p.generation} Rubric Tally Winner: ${p.winning_proposal_id || "none (no proposal passed verification)"}${convNote}`,
          p.leaderboard.map((r) => `${r.proposal_id}: ${r.final_score}`).join(" · "),
          false
        );
      }
      break;

    case "mcts_node_selected":
      appendFeedItem(
        `MCTS UCT Select → ${p.selected_node_id} (UCT=${p.selected_uct})`,
        `Rollout #${p.rollout} expanding from checkpoint ${p.selected_node_id} via ${p.expander_id}.`,
        false
      );
      break;

    case "mcts_tree_updated":
      state.mctsTree = p.tree || state.mctsTree;
      renderMctsTree();
      renderMctsPreview();
      markTileUnread("mcts");
      if (p.new_node_id) {
        appendFeedItem(
          `MCTS Backprop: ${p.new_node_id} (Reward=${p.reward})`,
          `Updated path: ${(p.backprop_path || []).join(" → ")}`,
          true
        );
      }
      break;

    case "beam_search_step":
      appendFeedItem(
        `Beam Search Depth ${p.depth} (width=${p.beam_width})`,
        `Expanding surviving branches: ${(p.beam_proposal_ids || []).join(", ")}`,
        false
      );
      updateLiveTicker(`Beam Search depth ${p.depth} (width ${p.beam_width})`);
      markTileUnread("mcts");
      break;

    case "beam_pruned":
      appendFeedItem(
        `Beam Search Depth ${p.depth} Pruned`,
        `Kept: ${(p.kept_ids || []).join(", ") || "none"} · Pruned: ${(p.pruned_ids || []).join(", ") || "none"}`,
        false
      );
      (p.pruned_ids || []).forEach((pid) => {
        if (state.proposals[pid]) state.proposals[pid].pruned = true;
      });
      renderProposals(state.winningProposalId);
      renderMctsTree();
      markTileUnread("chalkboard");
      break;

    case "halving_round_completed":
      appendFeedItem(
        `Sequential Halving Round ${p.round} (${p.fidelity})`,
        `Survivors: ${(p.survivor_ids || []).join(", ") || "none"} · Eliminated: ${(p.eliminated_ids || []).join(", ") || "none"}`,
        false
      );
      (p.eliminated_ids || []).forEach((pid) => {
        if (state.proposals[pid]) state.proposals[pid].pruned = true;
      });
      renderProposals(state.winningProposalId);
      renderMctsTree();
      updateLiveTicker(`Sequential Halving round ${p.round}: ${(p.survivor_ids || []).length} survivor(s)`);
      markTileUnread("mcts");
      break;

    case "mcts_branch_forked":
      state.mctsTree = p.tree || state.mctsTree;
      renderMctsTree();
      renderMctsPreview();
      markTileUnread("mcts");
      appendFeedItem(
        `⑂ Checkpoint Forked → ${p.node.node_id}`,
        `${p.node.branch_label} (Reward=${p.reward})`,
        true
      );
      break;

    case "partial_report_ready":
      state.report = p.report;
      renderFinalReport();
      renderReportPreview();
      markTileUnread("report");
      {
        const tickerBtn = document.getElementById("ticker-report-btn");
        if (tickerBtn) {
          tickerBtn.textContent = "Open Incomplete Report →";
          tickerBtn.classList.remove("hidden");
        }
      }
      appendFeedItem(
        "Incomplete Report Preserved",
        "Partial proposals, verifications, and critiques were compiled into a downloadable incomplete report.",
        true
      );
      break;

    case "synthesis_ready":
      state.report = p.report;
      renderFinalReport();
      renderReportPreview();
      markTileUnread("report");
      {
        const tickerBtn = document.getElementById("ticker-report-btn");
        if (tickerBtn) {
          tickerBtn.textContent = "Open Final Report →";
          tickerBtn.classList.remove("hidden");
        }
      }
      appendFeedItem(
        "Dual-Format Final Report Published",
        "Part I (ASD-STE100 Plain Simplified Technical English) + Part II (Full Technical Math Paper) ready.",
        false
      );
      updateLiveTicker(`Final Publication ready: ${p.report.title}`);
      break;

    case "session_completed":
      state.phase = "completed";
      state.failureReason = null;
      updatePhaseStepper("completed", { running: false, failedPhase: null });
      document.getElementById("metric-phase").textContent = "Completed ✓";
      setCancelButtonState(false);
      updateRecoveryControls(false);
      {
        const stepBtn = document.getElementById("step-btn");
        if (stepBtn) stepBtn.disabled = true;
      }
      refreshCompressedBlackboard();
      refreshSavedSessionsList();
      renderLaunchPreview();
      break;

    case "chair_directive_added":
      appendFeedItem("Seminar Chair Directive Injected", p.directive, false);
      updateLiveTicker(`Chair Directive: ${p.directive}`);
      if (p.directive && Array.isArray(state.directives) && !state.directives.includes(p.directive)) {
        renderActiveDirectives([...state.directives, p.directive]);
      }
      refreshCompressedBlackboard();
      break;
  }

  renderSeminarPreview();
}
