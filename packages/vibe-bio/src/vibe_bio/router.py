"""VIBE-domain extra FastAPI router exposing bio health/toolchain status, scenarios, and reference extractions."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from typing import Annotated, Any

import httpx
from agentic_science_core.contracts import SafetyDecision, SafetyVerdict
from agentic_science_core.safety import SafetyAuditRecord
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi import Path as FastAPIPath

from .bio_gateway import BioGatewayCache, BioGatewayClient, BioGatewayError, build_ebna1_offline_fixtures
from .literature import extract_bio_reference_source
from .mechanism_dag import MechanismDAG, build_round2_continuation_plan, deserialize_mechanism_dag
from .safety import BiosafetyPolicyGate, build_default_biosafety_gate
from .sandbox_plugin import _probe_bio_compute
from .scenarios import get_preset_scenarios
from .schemas import BioConstraintSpec, BioEvidenceBundle, ExperimentOutcome
from .verifiers.suite import _default_gateway_allow_network

logger = logging.getLogger(__name__)

PROJECT_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"
SESSION_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$"
_SESSION_ID_RE = re.compile(SESSION_ID_PATTERN)
BUNDLE_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$"
AFDB_ACCESSION_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{1,35}$"


def build_vibe_router(
    *,
    get_store: Callable[[], Any],
    require_admin: Callable[[Any], None],
    require_api_access: Callable[..., Any],
    safety_gate: BiosafetyPolicyGate | None = None,
) -> APIRouter:
    """Create the VIBE-domain router with auth-protected bio diagnostics, scenarios, and reference extractions."""
    router = APIRouter(dependencies=[Depends(require_api_access)])
    alphafold_cache = BioGatewayCache(":memory:")
    alphafold_fixtures = build_ebna1_offline_fixtures()

    @router.get("/api/vibe/health")
    async def get_vibe_health() -> dict[str, Any]:
        return {
            "domain": "vibe",
            "status": "ok",
            "bio_compute": _probe_bio_compute(),
        }

    @router.get("/api/vibe/scenarios")
    async def list_vibe_scenarios() -> dict[str, Any]:
        return {
            "domain": "vibe",
            "scenarios": list(get_preset_scenarios().values()),
        }

    @router.get("/api/vibe/alphafold/{accession}")
    async def get_vibe_alphafold_entry(
        accession: Annotated[str, FastAPIPath(pattern=AFDB_ACCESSION_PATTERN)],
    ) -> dict[str, Any]:
        gateway = BioGatewayClient(
            cache=alphafold_cache,
            offline_fixtures=alphafold_fixtures,
            allow_network=_default_gateway_allow_network(),
        )
        try:
            entry = await gateway.get_alphafold_entry(accession)
        except httpx.HTTPStatusError as exc:
            if exc.response is not None and exc.response.status_code == 404:
                raise HTTPException(status_code=404, detail=f"AlphaFold DB entry not found for {accession!r}.") from exc
            logger.warning("AlphaFold DB upstream HTTP status error for %r: %s", accession, exc)
            raise HTTPException(status_code=502, detail="AlphaFold DB upstream request failed.") from exc
        except (BioGatewayError, httpx.HTTPError) as exc:
            logger.warning("AlphaFold DB lookup failed for %r: %s", accession, exc)
            raise HTTPException(status_code=502, detail="AlphaFold DB lookup failed.") from exc
        if entry is None:
            raise HTTPException(status_code=404, detail=f"AlphaFold DB entry not found for {accession!r}.")
        return {"ok": True, "entry": entry}

    @router.get("/api/projects/{project_id}/references/{reference_id}/extraction")
    async def get_vibe_reference_extraction(
        project_id: Annotated[str, FastAPIPath(pattern=PROJECT_ID_PATTERN)],
        reference_id: Annotated[str, FastAPIPath(pattern=r"^[a-f0-9]{10,32}$")],
        principal: Annotated[Any, Depends(require_api_access)],
    ) -> dict[str, Any]:
        del principal
        store = get_store()
        if not store:
            raise HTTPException(status_code=503, detail="Persistence store not available")
        project = await asyncio.to_thread(store.get_project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        refs = await asyncio.to_thread(store.list_project_references, project_id)
        if not any(r.reference_id == reference_id for r in refs):
            raise HTTPException(status_code=404, detail="Reference not found")
        extraction = await asyncio.to_thread(store.load_reference_extraction, reference_id)
        if extraction is None:
            raise HTTPException(status_code=404, detail="Reference extraction not found")
        return {"ok": True, "extraction": extraction.model_dump()}

    @router.post("/api/projects/{project_id}/references/{reference_id}/extract")
    async def extract_vibe_reference(
        project_id: Annotated[str, FastAPIPath(pattern=PROJECT_ID_PATTERN)],
        reference_id: Annotated[str, FastAPIPath(pattern=r"^[a-f0-9]{10,32}$")],
        principal: Annotated[Any, Depends(require_api_access)],
    ) -> dict[str, Any]:
        require_admin(principal)
        store = get_store()
        if not store:
            raise HTTPException(status_code=503, detail="Persistence store not available")
        project = await asyncio.to_thread(store.get_project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        refs = await asyncio.to_thread(store.list_project_references, project_id)
        target = next((r for r in refs if r.reference_id == reference_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail="Reference not found")
        extraction = await extract_bio_reference_source(target)
        if extraction is None:
            raise HTTPException(status_code=422, detail="Reference lacks extractable title or abstract text.")
        await asyncio.to_thread(store.save_reference_extraction, extraction)
        return {"ok": True, "extraction": extraction.model_dump()}

    effective_safety_gate = safety_gate if safety_gate is not None else build_default_biosafety_gate()

    async def _persist_safety_audit(
        store: Any,
        *,
        session_id: str,
        phase: str,
        decision: SafetyDecision,
    ) -> None:
        if store is not None and hasattr(store, "save_safety_audit"):
            record = SafetyAuditRecord(
                session_id=session_id,
                phase=phase,
                verdict=decision.verdict,
                rule_id=decision.rule_id,
                reason=decision.reason,
            )
            await asyncio.to_thread(store.save_safety_audit, record)

    @router.post("/api/vibe/evidence-bundles")
    async def ingest_vibe_evidence_bundle(
        bundle: BioEvidenceBundle,
        session_id: Annotated[str, Query(max_length=128)] = "",
        principal: Any = Depends(require_api_access),  # noqa: B008
    ) -> dict[str, Any]:
        require_admin(principal)
        clean_sid = session_id.strip()
        if clean_sid and _SESSION_ID_RE.fullmatch(clean_sid) is None:
            raise HTTPException(status_code=422, detail=f"Invalid session_id format: {clean_sid!r}.")
        audit_sid = clean_sid or f"bundle:{bundle.bundle_id}"
        decision = await asyncio.to_thread(
            effective_safety_gate.evaluate,
            session_id=audit_sid,
            phase="dbtl_evidence_ingest",
            payload=bundle.model_dump(),
        )
        store = get_store()
        await _persist_safety_audit(store, session_id=audit_sid, phase="dbtl_evidence_ingest", decision=decision)
        if decision.verdict == SafetyVerdict.BLOCK:
            raise HTTPException(
                status_code=403,
                detail=f"Blocked by VIBE biosafety gate [{decision.rule_id}]: {decision.reason}",
            )
        if clean_sid and store is not None:
            if hasattr(store, "load_session_record"):
                existing_sess = await asyncio.to_thread(store.load_session_record, clean_sid)
                if existing_sess is None:
                    raise HTTPException(status_code=404, detail=f"Session '{clean_sid}' not found.")
            elif hasattr(store, "get_session"):
                existing_sess = await asyncio.to_thread(store.get_session, clean_sid)
                if existing_sess is None:
                    raise HTTPException(status_code=404, detail=f"Session '{clean_sid}' not found.")

        persisted = False
        if store is not None and hasattr(store, "save_evidence_bundle"):
            if hasattr(store, "load_evidence_bundle"):
                existing_bundle = await asyncio.to_thread(
                    store.load_evidence_bundle, bundle.bundle_id, domain_id="*"
                )
                if existing_bundle is not None:
                    prev_sid = str(existing_bundle.get("session_id") or "")
                    if prev_sid and prev_sid != clean_sid:
                        raise HTTPException(
                            status_code=409,
                            detail=(
                                f"Evidence bundle '{bundle.bundle_id}' is already bound to session '{prev_sid}' "
                                "and cannot be reassigned."
                            ),
                        )
            await asyncio.to_thread(
                store.save_evidence_bundle,
                bundle.bundle_id,
                bundle.model_dump(),
                session_id=clean_sid,
                source_tool=bundle.source_tool,
                domain_id="vibe",
            )
            persisted = True
        return {
            "ok": True,
            "persisted": persisted,
            "bundle_id": bundle.bundle_id,
            "source_tool": bundle.source_tool,
            "readout_count": len(bundle.readouts),
            "table_count": len(bundle.tables),
            "dataset_hash_count": len(bundle.dataset_hashes),
            "bundle": bundle.model_dump(),
        }

    @router.get("/api/vibe/evidence-bundles/{bundle_id}")
    async def get_vibe_evidence_bundle(
        bundle_id: Annotated[str, FastAPIPath(pattern=BUNDLE_ID_PATTERN)],
    ) -> dict[str, Any]:
        store = get_store()
        if store is None or not hasattr(store, "load_evidence_bundle"):
            raise HTTPException(status_code=503, detail="Evidence bundle persistence store not available.")
        record = await asyncio.to_thread(store.load_evidence_bundle, bundle_id, domain_id="vibe")
        if record is None:
            raise HTTPException(status_code=404, detail=f"Evidence bundle '{bundle_id}' not found.")
        return {"ok": True, "record": record}

    @router.post("/api/vibe/sessions/{session_id}/outcomes")
    async def ingest_vibe_session_outcome(
        session_id: Annotated[str, FastAPIPath(pattern=SESSION_ID_PATTERN)],
        outcome: ExperimentOutcome,
        launch_round2: bool = False,
        principal: Any = Depends(require_api_access),  # noqa: B008
    ) -> dict[str, Any]:
        require_admin(principal)
        bound_outcome = outcome.model_copy(update={"session_id": session_id})
        decision = await asyncio.to_thread(
            effective_safety_gate.evaluate,
            session_id=session_id,
            phase="dbtl_outcome_ingest",
            payload=bound_outcome.model_dump(),
        )
        store = get_store()
        await _persist_safety_audit(store, session_id=session_id, phase="dbtl_outcome_ingest", decision=decision)
        if decision.verdict == SafetyVerdict.BLOCK:
            raise HTTPException(
                status_code=403,
                detail=f"Blocked by VIBE biosafety gate [{decision.rule_id}]: {decision.reason}",
            )

        session_record: dict[str, Any] | None = None
        if store is not None and hasattr(store, "load_session_record"):
            session_record = await asyncio.to_thread(store.load_session_record, session_id)
            if session_record is None:
                raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found.")
        elif store is not None and hasattr(store, "get_session"):
            existing_sess = await asyncio.to_thread(store.get_session, session_id)
            if existing_sess is None:
                raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found.")
            if isinstance(existing_sess, dict):
                session_record = existing_sess

        dag: MechanismDAG | None = None
        if store is not None and hasattr(store, "load_lemma_graph"):
            loaded = await asyncio.to_thread(store.load_lemma_graph, session_id)
            if isinstance(loaded, MechanismDAG):
                dag = loaded
            elif isinstance(loaded, dict):
                dag = deserialize_mechanism_dag(loaded)
        if dag is None:
            dag = MechanismDAG(session_id=session_id)

        target_step = bound_outcome.target_step_id.strip()
        if target_step and dag.node_count() > 0 and target_step not in dag.nodes:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Unknown target_step_id '{target_step}' for session '{session_id}' "
                    f"(known steps: {sorted(dag.nodes)})."
                ),
            )

        # Load persisted BioConstraintSpec (if present in session state) so bounds updates persist.
        raw_state = session_record.get("state") if isinstance(session_record, dict) else None
        raw_spec = raw_state.get("constraint_spec") if isinstance(raw_state, dict) else None
        bio_spec: BioConstraintSpec | None = None
        if isinstance(raw_spec, dict) and "title" in raw_spec and "physiological_bounds" in raw_spec:
            try:
                bio_spec = BioConstraintSpec.model_validate(raw_spec)
            except Exception:  # noqa: BLE001
                bio_spec = None

        continuation = build_round2_continuation_plan(dag, bound_outcome, spec=bio_spec)
        if store is not None and dag.node_count() > 0 and hasattr(store, "save_lemma_graph"):
            await asyncio.to_thread(store.save_lemma_graph, dag)

        if (
            bound_outcome.evidence_bundle is not None
            and store is not None
            and hasattr(store, "save_evidence_bundle")
        ):
            await asyncio.to_thread(
                store.save_evidence_bundle,
                bound_outcome.evidence_bundle.bundle_id,
                bound_outcome.evidence_bundle.model_dump(),
                session_id=session_id,
                source_tool=bound_outcome.evidence_bundle.source_tool,
                domain_id="vibe",
            )

        updated_spec_dict: dict[str, Any] | None = None
        if bio_spec is not None:
            updated_spec_dict = bio_spec.model_dump()
        elif isinstance(raw_spec, dict) and bound_outcome.updated_physiological_bounds:
            updated_spec_dict = dict(raw_spec)
            existing_bounds = dict(updated_spec_dict.get("physiological_bounds") or {})
            existing_bounds.update(bound_outcome.updated_physiological_bounds)
            updated_spec_dict["physiological_bounds"] = existing_bounds

        if (
            updated_spec_dict is not None
            and bound_outcome.updated_physiological_bounds
            and store is not None
            and hasattr(store, "update_session_state_json")
        ):
            await asyncio.to_thread(
                store.update_session_state_json,
                session_id,
                {"constraint_spec": updated_spec_dict},
            )

        round2_session: dict[str, Any] | None = None
        if launch_round2 and store is not None and hasattr(store, "create_round2_session_record"):
            owner_id = (
                str(principal.get("sub") or "local")
                if isinstance(principal, dict)
                else str(getattr(principal, "subject", None) or getattr(principal, "sub", None) or "local")
            )
            round2_session = await asyncio.to_thread(
                store.create_round2_session_record,
                session_id,
                redesign_prompt=continuation.redesign_prompt,
                updated_constraint_spec=updated_spec_dict,
                outcome_id=bound_outcome.outcome_id,
                owner_id=owner_id,
            )

        resp: dict[str, Any] = {
            "ok": True,
            "continuation": continuation.model_dump(),
            "mechanism_dag": dag.to_dict(),
        }
        if round2_session is not None:
            resp["round2_session"] = round2_session
        return resp

    return router
