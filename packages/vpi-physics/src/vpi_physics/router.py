"""Physics-domain FastAPI router (arXiv LaTeX extraction endpoints)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Annotated, Any

from agentic_science_core.paper_resolver import PaperResolutionError
from fastapi import APIRouter, Depends, HTTPException
from fastapi import Path as FastAPIPath

from vpi_physics.arxiv_resolver import extract_arxiv_id
from vpi_physics.latex_extractor import LatexExtractionError, fetch_and_extract_arxiv_source

PROJECT_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"


def build_physics_router(
    *,
    get_store: Callable[[], Any],
    require_admin: Callable[[Any], None],
    require_api_access: Callable[..., Any],
) -> APIRouter:
    """Create the Physics-domain router for arXiv LaTeX extraction endpoints."""
    router = APIRouter(dependencies=[Depends(require_api_access)])

    @router.get("/api/projects/{project_id}/references/{reference_id}/extraction")
    async def get_project_reference_extraction(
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
    async def extract_project_reference_latex(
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
        arxiv_id = extract_arxiv_id(target.url)
        if not arxiv_id:
            raise HTTPException(
                status_code=422,
                detail="On-demand LaTeX extraction is only supported for arXiv reference URLs.",
            )
        try:
            extraction = await fetch_and_extract_arxiv_source(
                target.arxiv_id or arxiv_id,
                reference_id=target.reference_id,
            )
        except (LatexExtractionError, PaperResolutionError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await asyncio.to_thread(store.save_reference_extraction, extraction)
        return {"ok": True, "extraction": extraction.model_dump()}

    return router
