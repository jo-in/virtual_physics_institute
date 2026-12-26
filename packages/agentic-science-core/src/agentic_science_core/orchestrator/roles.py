"""Role-based agent resolution so any researcher team composition can run a deliberation."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from ..schemas import AgentProfile, ResearcherRole

# Ordered fallback roles consulted when no active researcher holds the requested role.
ROLE_FALLBACKS: Mapping[ResearcherRole, tuple[ResearcherRole, ...]] = {
    "formal_theorist": (
        "proposer",
        "computational",
        "phenomenologist",
        "scholar",
        "repair_scholar",
    ),
    "scholar": ("repair_scholar", "formal_theorist"),
    "repair_scholar": ("scholar",),
    "phenomenologist": ("repair_scholar", "scholar", "formal_theorist", "proposer"),
    "computational": (),
    "referee": (),
    "proposer": (),
}


def role_candidates(
    profiles: Iterable[AgentProfile],
    role: ResearcherRole,
    *,
    fallbacks: Mapping[str, tuple[str, ...]] | None = None,
) -> list[str]:
    """Return agent ids best-suited for `role`: exact holders first, then fallback roles in order."""
    plist = list(profiles)
    fallback_map = fallbacks if fallbacks is not None else ROLE_FALLBACKS
    ordered: list[str] = []
    for r in (role, *fallback_map.get(role, ())):
        for prof in plist:
            if prof.role == r and prof.agent_id not in ordered:
                ordered.append(prof.agent_id)
    return ordered


def missing_required_roles(profiles: Iterable[AgentProfile]) -> str | None:
    """Return a human-readable reason if the team cannot run a deliberation, else None."""
    plist = list(profiles)
    if len(plist) < 2:
        return "minimum 2 active researchers required."
    if not any(p.role != "referee" for p in plist):
        return "at least one non-referee researcher is required to author proposals."
    return None
