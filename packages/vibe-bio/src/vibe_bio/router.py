"""VIBE-domain extra FastAPI router exposing bio health/toolchain status, scenarios, and reference extractions."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi import Path as FastAPIPath

from .literature import extract_bio_reference_source
from .sandbox_plugin import _probe_bio_compute
from .scenarios import get_preset_scenarios

PROJECT_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"


def build_vibe_router(
    *,
    get_store: Callable[[], Any],
    require_admin: Callable[[Any], None],
    require_api_access: Callable[..., Any],
) -> APIRouter:
    """Create the VIBE-domain router with auth-protected bio diagnostics, scenarios, and reference extractions."""
    router = APIRouter(dependencies=[Depends(require_api_access)])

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

    return router
