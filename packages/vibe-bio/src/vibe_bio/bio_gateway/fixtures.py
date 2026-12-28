"""Deterministic offline CI fixtures for VIBE Bio Gateway verification tests.

Note: Fixture sequences are compact representative stubs keyed to real canonical accessions
for offline deterministic unit testing — live runs query the real public REST APIs.
"""

from __future__ import annotations

from typing import Any


def build_ebna1_offline_fixtures() -> dict[tuple[str, str], dict[str, Any]]:
    """Return deterministic offline fixtures covering EBNA1 BL vs. cHL pilot entities and sample citations."""
    return {
        ("uniprot", "P03211"): {
            "accession": "P03211",
            "entry_name": "EBNA1_EBVB9",
            "protein_name": "Epstein-Barr nuclear antigen 1 (B95-8)",
            "ncbi_taxid": 10376,
            "organism": "Epstein-Barr virus (strain B95-8)",
            # Compact stub for deterministic residue tests (pos 1='M', pos 4='G', pos 10='R').
            "sequence": "MSDEGPGTGPGNGLGEKGDTSGPEGSGGSGPQRRGGDNHGRGRGRGRGRGGGRPGAPGGSGSGPRHRDGVRRPQKRPSCIG",
            "is_fixture": True,
        },
        ("uniprot", "Q93009"): {
            "accession": "Q93009",
            "entry_name": "UBP7_HUMAN",
            "protein_name": "Ubiquitin carboxyl-terminal hydrolase 7",
            "ncbi_taxid": 9606,
            "organism": "Homo sapiens",
            "sequence": "MNHQQQQQQQKAGEQQLSEPEDMEMEAGDTDDPPRITQNPVINGNVALSDGHNNTEEEDMEDDTSWRSEATFQFTVERFSRL",
            "is_fixture": True,
        },
        ("uniprot", "P04637"): {
            "accession": "P04637",
            "entry_name": "P53_HUMAN",
            "protein_name": "Cellular tumor antigen p53",
            "ncbi_taxid": 9606,
            "organism": "Homo sapiens",
            "sequence": "MEEPQSDPSVEPPLSQETFSDLWKLLPENNVLSPLPSQAMDDLMLSPDDIEQWFTEDPGPDEAPRMPEAAPPVAPAPAAPT",
            "is_fixture": True,
        },
        ("hgnc", "HGNC:7553"): {
            "accession": "HGNC:7553",
            "symbol": "MYC",
            "name": "MYC proto-oncogene, bHLH transcription factor",
            "ncbi_taxid": 9606,
            "is_fixture": True,
        },
        ("ncbi_tax", "10376"): {
            "accession": "10376",
            "scientific_name": "Human gammaherpesvirus 4",
            "is_fixture": True,
        },
        ("ncbi_tax", "9606"): {
            "accession": "9606",
            "scientific_name": "Homo sapiens",
            "is_fixture": True,
        },
        ("pubmed", "30190596"): {
            "pmid": "30190596",
            "title": "Selective inhibition of EBNA1 in EBV-associated malignancies (fixture entry)",
            "resolved": True,
            "is_fixture": True,
        },
        ("doi", "10.1000/vibe-ebna1-fixture"): {
            "doi": "10.1000/vibe-ebna1-fixture",
            "title": "Comparative latency I vs II analysis fixture",
            "resolved": True,
            "is_fixture": True,
        },
    }
