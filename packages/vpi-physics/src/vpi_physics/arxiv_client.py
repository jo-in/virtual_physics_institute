"""arXiv Atom API client with curated frontier-physics fallback library."""

from __future__ import annotations

import asyncio
import logging
import xml.etree.ElementTree as ET  # nosec B405
from dataclasses import dataclass
from urllib.parse import quote_plus

import httpx
from agentic_science_core.llm_provider import get_shared_http_client
from agentic_science_core.paper_resolver import PaperResolutionError, _read_response_bounded
from agentic_science_core.schemas import ArxivPaper

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ArxivFetchResult:
    """Outcome of a live arXiv Atom API query; `error` is set when the fetch failed."""

    papers: list[ArxivPaper]
    error: str | None = None

# The Atom feed is remote input. `xml.etree` does not resolve external entities, but internal entity
# expansion ("billion laughs") is still possible, so cap the size and refuse any DTD/entity declaration
# (a legitimate arXiv Atom response never contains one) instead of adding an unmaintained dependency.
_MAX_ATOM_BYTES = 1_000_000

ATOM_NS = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}

CURATED_LIBRARY: dict[str, list[ArxivPaper]] = {
    "qcd": [
        ArxivPaper(
            arxiv_id="hep-th/9503163",
            title="Dynamics of SU(N) Supersymmetric Gauge Theory",
            authors=["Michael R. Douglas", "Stephen H. Shenker"],
            published="1995-03-24",
            primary_category="hep-th",
            summary="Studies N=1 and N=2 SU(N) supersymmetric gauge theory, identifies a spectrum of different confining string tensions (the origin of the sine-law k-string scaling) and discusses the N -> infinity limit.",
            key_constraint="Any valid k-string tension formula MUST satisfy N-ality charge conjugation symmetry sigma_k = sigma_{N-k} and vanish at k = N.",
            url="https://arxiv.org/abs/hep-th/9503163",
        ),
        ArxivPaper(
            arxiv_id="hep-lat/0107007",
            title="Confining strings in SU(N) gauge theories",
            authors=["Biagio Lucini", "Michael Teper"],
            published="2001-07-05",
            primary_category="hep-lat",
            summary="Lattice calculation of k-string tensions in SU(N) gauge theories in 2+1 and 3+1 dimensions; in D=3+1 the k=2 to k=1 ratio is consistent with both the MQCD-inspired formula and Casimir scaling.",
            key_constraint="In the planar large-N limit (N -> infinity, k fixed), leading corrections to sigma_k / (k sigma_1) = 1 must scale as O(1/N) for Casimir or O(1/N^2) for Sine law.",
            url="https://arxiv.org/abs/hep-lat/0107007",
        ),
        ArxivPaper(
            arxiv_id="hep-lat/0006022",
            title="Casimir scaling of SU(3) static potentials",
            authors=["Gunnar S. Bali"],
            published="2000-06-22",
            primary_category="hep-lat",
            summary="Static potentials in eight SU(3) representations agree with Casimir scaling to within 5% for source separations up to 1 fm.",
            key_constraint="At intermediate separations (up to about 1 fm) static potentials V_R(r) must scale with the quadratic Casimir C_2(R) to within a few percent.",
            url="https://arxiv.org/abs/hep-lat/0006022",
        ),
        ArxivPaper(
            arxiv_id="1302.6257",
            title="The Effective Theory of Long Strings",
            authors=["Ofer Aharony", "Zohar Komargodski"],
            published="2013-02-25",
            primary_category="hep-th",
            summary="Low-energy effective theory of long confining strings: the energy levels of long closed strings are universal up to and including order 1/L^5 in the string length L.",
            key_constraint="Long confining flux tubes at separation R >> sigma^{-1/2} require universal Luscher term -pi(D-2)/(24 R).",
            url="https://arxiv.org/abs/1302.6257",
        ),
    ],
    "black_hole": [
        ArxivPaper(
            arxiv_id="1905.08255",
            title="Entanglement Wedge Reconstruction and the Information Paradox",
            authors=["Geoffrey Penington"],
            published="2019-05-20",
            primary_category="hep-th",
            summary="Shows that the entanglement wedge of the Hawking radiation undergoes a quantum-extremal-surface phase transition at the Page time, restoring unitary entropy decay.",
            key_constraint="Radiation von Neumann entropy S(R) must follow min(S_Hawking(t), S_BH(t)) across the Page transition.",
            url="https://arxiv.org/abs/1905.08255",
        ),
        ArxivPaper(
            arxiv_id="1905.08762",
            title="The entropy of bulk quantum fields and the entanglement wedge of an evaporating black hole",
            authors=["Ahmed Almheiri", "Netta Engelhardt", "Donald Marolf", "Henry Maxfield"],
            published="2019-05-21",
            primary_category="hep-th",
            summary="Studies quantum extremal surfaces of the generalized entropy A/(4 G_N) + S_bulk for an evaporating two-sided JT black hole and finds a QES phase transition at the Page time.",
            key_constraint="Both terms in S_gen must be dimensionless (or share identical k_B units); Area/(4 l_P^2) cannot mix unnormalized length dimensions.",
            url="https://arxiv.org/abs/1905.08762",
        ),
        ArxivPaper(
            arxiv_id="1911.12333",
            title="Replica Wormholes and the Entropy of Hawking Radiation",
            authors=[
                "Ahmed Almheiri",
                "Thomas Hartman",
                "Juan Maldacena",
                "Edgar Shaghoulian",
                "Amirhossein Tajdini",
            ],
            published="2019-11-27",
            primary_category="hep-th",
            summary="Shows that replica wormhole saddles in the gravitational path integral lead, as the replica number n -> 1, to the island rule for fine-grained gravitational entropy (worked out in JT gravity).",
            key_constraint="As t -> t_evap (M -> 0), Bekenstein-Hawking saddle vanishes so S_rad -> 0, preserving pure-state unitarity.",
            url="https://arxiv.org/abs/1911.12333",
        ),
        ArxivPaper(
            arxiv_id="gr-qc/9305007",
            title="Average Entropy of a Subsystem",
            authors=["Don N. Page"],
            published="1993-05-07",
            primary_category="gr-qc",
            summary="Computes the average entanglement entropy of a subsystem of a random pure state, which turns over when the subsystem and complement Hilbert-space dimensions match.",
            key_constraint="At t = 0, S_rad(0) = 0; turnover time t_Page occurs when S_thermal(t) = S_BH(t).",
            url="https://arxiv.org/abs/gr-qc/9305007",
        ),
    ],
    "qcd_dark_energy": [
        ArxivPaper(
            arxiv_id="2606.20036",
            title="Evolving Dark Energy Is Vacuum Energy After All",
            authors=[
                "Dong Ha Lee",
                "Carsten van de Bruck",
                "Eleonora Di Valentino",
                "Ludovic Van Waerbeke",
                "Ariel Zhitnitsky",
            ],
            published="2026-06-22",
            primary_category="astro-ph.CO",
            summary="Proposes that dynamical dark energy is a global response of the non-perturbative QCD vacuum to FLRW expansion, fitting DESI, CMB, and SNe data with effective phantom crossing and no new fields.",
            key_constraint="Effective w_eff(z) must arise from covariant conservation of the Zel'dovich-subtracted QCD vacuum response without introducing propagating ghost degrees of freedom.",
            url="https://arxiv.org/abs/2606.20036",
        ),
        ArxivPaper(
            arxiv_id="2506.14182",
            title="DESI results and Dark Energy from QCD topological sectors",
            authors=["Ludovic Van Waerbeke", "Ariel Zhitnitsky"],
            published="2025-06-17",
            primary_category="hep-ph",
            summary="Connects DESI dynamical dark energy evidence to non-perturbative QCD topological sectors and Veneziano ghost vacuum energy scaling rho_DE ~ H Lambda_QCD^3.",
            key_constraint="Vacuum energy density must vanish in the flat Minkowski limit H -> 0 and scale as O(H Lambda_QCD^3) in natural units.",
            url="https://arxiv.org/abs/2506.14182",
        ),
        ArxivPaper(
            arxiv_id="0906.2162",
            title="The cosmological constant from the QCD Veneziano ghost",
            authors=["Federico R. Urban", "Ariel R. Zhitnitsky"],
            published="2009-06-11",
            primary_category="astro-ph.CO",
            summary="Shows that the QCD Veneziano ghost in an expanding FLRW spacetime generates a vacuum energy density proportional to H Lambda_QCD^3 without new fundamental fields.",
            key_constraint="In natural units [rho_DE] = E^4 must match [H Lambda_QCD^3] = E * E^3, reproducing the ~ (2.3 meV)^4 observed scale.",
            url="https://arxiv.org/abs/0906.2162",
        ),
        ArxivPaper(
            arxiv_id="2503.14738",
            title="DESI DR2 Results II: Measurements of Baryon Acoustic Oscillations and Cosmological Constraints",
            authors=["DESI Collaboration"],
            published="2025-03-19",
            primary_category="astro-ph.CO",
            summary="Presents cosmological constraints from DESI DR2 baryon acoustic oscillations combined with CMB and Type Ia supernovae, finding preference for evolving dark energy.",
            key_constraint="Dynamical dark energy models must remain consistent with DESI BAO, CMB, and SNe distance-redshift bounds and approach w -> -1 at late times.",
            url="https://arxiv.org/abs/2503.14738",
        ),
    ],
}


def _select_fallback(problem: str) -> list[ArxivPaper]:
    lowered = problem.lower()
    if any(
        k in lowered
        for k in ("dark energy", "dark_energy", "desi", "phantom", "flrw", "hubble", "veneziano")
    ):
        return CURATED_LIBRARY["qcd_dark_energy"]
    if any(k in lowered for k in ("page", "black hole", "hawking", "island", "horizon", "spacetime", "gravity")):
        return CURATED_LIBRARY["black_hole"]
    return CURATED_LIBRARY["qcd"]


def _parse_atom(text: str) -> ET.Element:
    if len(text) > _MAX_ATOM_BYTES:
        raise ValueError("arXiv response too large")
    head = text.upper()
    if "<!DOCTYPE" in head or "<!ENTITY" in head:
        raise ValueError("arXiv response contains a DTD/entity declaration")
    # Guarded above (bandit B314).
    return ET.fromstring(text)  # nosec B314


def _describe_arxiv_error(exc: BaseException) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return "timeout"
    if isinstance(exc, httpx.HTTPError):
        return f"network error ({type(exc).__name__})"
    if isinstance(exc, ValueError):
        return str(exc)
    return type(exc).__name__


async def fetch_arxiv_papers_ex(
    problem: str,
    max_results: int = 4,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> ArxivFetchResult:
    """Query live arXiv Atom API; on failure return no papers and an explicit error reason."""
    cleaned = " ".join(w for w in problem.split() if len(w) > 2)[:140]
    url = (
        f"https://export.arxiv.org/api/query?search_query=all:{quote_plus(cleaned)}"
        f"&start=0&max_results={max_results}&sortBy=relevance"
    )
    try:
        client = http_client if http_client is not None else get_shared_http_client()
        # Redirects are never followed: the endpoint is a fixed https URL, so a 3xx is
        # unexpected and must not steer the shared client to another host.
        async with asyncio.timeout(3.5):
            async with client.stream(
                "GET",
                url,
                headers={"Accept-Encoding": "identity"},
                timeout=3.5,
                follow_redirects=False,
            ) as resp:
                resp.raise_for_status()
                content_length = resp.headers.get("content-length", "").strip()
                if content_length.isdigit() and int(content_length) > _MAX_ATOM_BYTES:
                    raise ValueError("arXiv response too large")
                try:
                    raw_bytes = await _read_response_bounded(resp, _MAX_ATOM_BYTES, truncate=False)
                except PaperResolutionError as exc:
                    msg = str(exc)
                    if "exceeds maximum" in msg.lower():
                        raise ValueError("arXiv response too large") from exc
                    raise ValueError(msg) from exc
                encoding = resp.encoding or "utf-8"
        try:
            body_text = raw_bytes.decode(encoding, errors="replace")
        except LookupError:
            body_text = raw_bytes.decode("utf-8", errors="replace")
        root = _parse_atom(body_text)
        papers: list[ArxivPaper] = []
        for entry in root.findall("atom:entry", ATOM_NS):
            raw_id = (entry.findtext("atom:id", default="", namespaces=ATOM_NS) or "").strip()
            arxiv_id = raw_id.rsplit("/abs/", 1)[-1] if "/abs/" in raw_id else raw_id
            title = " ".join(
                (entry.findtext("atom:title", default="", namespaces=ATOM_NS) or "").split()
            )
            summary = " ".join(
                (entry.findtext("atom:summary", default="", namespaces=ATOM_NS) or "").split()
            )
            published = (
                entry.findtext("atom:published", default="", namespaces=ATOM_NS) or ""
            )[:10]
            authors = [
                (a.findtext("atom:name", default="", namespaces=ATOM_NS) or "").strip()
                for a in entry.findall("atom:author", ATOM_NS)
            ]
            cat_el = entry.find("arxiv:primary_category", ATOM_NS)
            primary_cat = cat_el.attrib.get("term", "hep-th") if cat_el is not None else "hep-th"
            if title and arxiv_id:
                papers.append(
                    ArxivPaper(
                        arxiv_id=arxiv_id,
                        title=title,
                        authors=authors[:4],
                        published=published,
                        primary_category=primary_cat,
                        summary=summary[:360],
                        # The abstract is not a constraint: leave it empty so consumers fall
                        # back to the summary explicitly (see ArxivPaper.constraint_text).
                        key_constraint="",
                        url=raw_id or f"https://arxiv.org/abs/{arxiv_id}",
                    )
                )
        return ArxivFetchResult(papers=papers[:max_results], error=None)
    except Exception as exc:  # noqa: BLE001 - never silently substitute irrelevant papers
        reason = _describe_arxiv_error(exc)
        logger.warning("arXiv fetch failed (%s); returning no auto-fetched papers", reason)
        return ArxivFetchResult(papers=[], error=reason)


async def fetch_arxiv_papers(
    problem: str,
    max_results: int = 4,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> list[ArxivPaper]:
    """Query live arXiv Atom API; returns an empty list on failure (no irrelevant fallback)."""
    result = await fetch_arxiv_papers_ex(problem, max_results=max_results, http_client=http_client)
    return result.papers
