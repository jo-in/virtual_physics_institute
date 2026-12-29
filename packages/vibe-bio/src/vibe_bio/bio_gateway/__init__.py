"""Read-only, SSRF-hardened, cached Bio Knowledge & Literature Gateway for VIBE."""

from .cache import BioGatewayCache
from .client import (
    ALLOWED_BIO_GATEWAY_HOSTS,
    BioGatewayClient,
    BioGatewayError,
    KBProvenance,
    assess_alphafold_residue_confidence,
    normalize_alphafold_uniprot_id,
    record_kb_provenance,
)
from .fixtures import build_ebna1_offline_fixtures

__all__ = [
    "ALLOWED_BIO_GATEWAY_HOSTS",
    "BioGatewayCache",
    "BioGatewayClient",
    "BioGatewayError",
    "KBProvenance",
    "assess_alphafold_residue_confidence",
    "build_ebna1_offline_fixtures",
    "normalize_alphafold_uniprot_id",
    "record_kb_provenance",
]
