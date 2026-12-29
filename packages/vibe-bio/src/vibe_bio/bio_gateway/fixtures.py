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
        # --- KRAS G12C Covalent Inhibition & Adaptive Reactivation (Molecular Biology) ---
        ("uniprot", "P01116"): {
            "accession": "P01116",
            "entry_name": "RASK_HUMAN",
            "protein_name": "GTPase KRas (KRAS4B)",
            "ncbi_taxid": 9606,
            "organism": "Homo sapiens",
            # Canonical N-terminal human KRAS4B sequence (pos 12='G', pos 68='R', pos 95='H', pos 96='Y').
            "sequence": (
                "MTEYKLVVVGAGGVGKSALTIQLIQNHFVDEYDPTIEDSYRKQVVIDGETCLLDILDTAGQEEYSAM"
                "RDQYMRTGEGFLCVFAINNTKSFEDIHHYREQIKRVKDSEDVPMVLVGNKCDLPSRTVDTKQAQDLAR"
            ),
            "is_fixture": True,
        },
        ("uniprot", "Q06124"): {
            "accession": "Q06124",
            "entry_name": "PTN11_HUMAN",
            "protein_name": "Tyrosine-protein phosphatase non-receptor type 11 (SHP2)",
            "ncbi_taxid": 9606,
            "organism": "Homo sapiens",
            "sequence": "MTSRRWFHPNITGVEAENLLLTRGVDGSFLARPSKSNPGDFTLSVRRNGAVTHIKIQNTGDYYDLYGGEKFATLAELVQY",
            "is_fixture": True,
        },
        ("uniprot", "Q07889"): {
            "accession": "Q07889",
            "entry_name": "SOS1_HUMAN",
            "protein_name": "Son of sevenless homolog 1 (SOS1)",
            "ncbi_taxid": 9606,
            "organism": "Homo sapiens",
            "sequence": "MQAQQLPYELFQEVKQKLQELQEVLEKQQQLEQELQQLQEVLEKQQQLEQELQQLQEVLEKQQQLEQELQQLQEVLEKQQ",
            "is_fixture": True,
        },
        ("uniprot", "P00533"): {
            "accession": "P00533",
            "entry_name": "EGFR_HUMAN",
            "protein_name": "Epidermal growth factor receptor (EGFR)",
            "ncbi_taxid": 9606,
            "organism": "Homo sapiens",
            "sequence": "MRPSGTAGAALLALLAALCPASRALEEKKVCQGTSNKLTQLGTFEDHFLSLQRMFNNCEVVLGNLEITYVQRNYDLSFLK",
            "is_fixture": True,
        },
        ("hgnc", "HGNC:6407"): {
            "accession": "HGNC:6407",
            "symbol": "KRAS",
            "name": "KRAS proto-oncogene, GTPase",
            "ncbi_taxid": 9606,
            "is_fixture": True,
        },
        ("pdb", "6OIM"): {
            "accession": "6OIM",
            "title": "Crystal structure of KRAS G12C covalently bound to AMG 510 (sotorasib) in GDP state",
            "is_fixture": True,
        },
        ("pubmed", "31658955"): {
            "pmid": "31658955",
            "title": "The clinical KRAS(G12C) inhibitor AMG 510 drives anti-tumour immunity (Canon et al., Nature 2019)",
            "resolved": True,
            "is_fixture": True,
        },
        ("pubmed", "32188941"): {
            "pmid": "32188941",
            "title": "Rapid nonuniform adaptation to conformation-specific KRAS(G12C) inhibition (Xue et al., Nature 2020)",
            "resolved": True,
            "is_fixture": True,
        },
        # --- E. coli K-12 Allosteric Feedback Relief in L-Tyrosine Biosynthesis (Biochemistry) ---
        ("ncbi_tax", "562"): {
            "accession": "562",
            "scientific_name": "Escherichia coli",
            "is_fixture": True,
        },
        ("uniprot", "P0AB91"): {
            "accession": "P0AB91",
            "entry_name": "AROG_ECOLI",
            "protein_name": "Phospho-2-dehydro-3-deoxyheptonate aldolase, Phe-sensitive (AroG)",
            "ncbi_taxid": 562,
            "organism": "Escherichia coli (strain K12)",
            # Representative K-12 sequence stub anchored so canonical pos 146='D' (for AroG:D146N).
            "sequence": (
                "MNYQNDDLRIKEIKELLPPVALLEKFPATENAANTVAHARKAIHKILKGNDDRLLVVIGPCSIHDP"
                "VAAKEYATRLLALREELKDELEIVMRVYFEKPRTTVGWKGLINDPHMDNSFQINDGLRIARKLLLD"
                "INDSGLPAAGEFLDM"
            ),
            "is_fixture": True,
        },
        ("uniprot", "P07023"): {
            "accession": "P07023",
            "entry_name": "TYRA_ECOLI",
            "protein_name": "T-protein (Chorismate mutase / prephenate dehydrogenase, TyrA)",
            "ncbi_taxid": 562,
            "organism": "Escherichia coli (strain K12)",
            # Representative K-12 sequence stub anchored so canonical pos 53='M' (for TyrA:M53I).
            "sequence": (
                "MVAELTALRDQIDEVDKALLNLLAKRLELVAEVGEVKSRFGLPIYVPEREASMLASRRAEAEA"
                "LGVPPDLIEDVLRRVMRESYSSENDKGFKTLCPSLRPVVIVGGGGQMGRLFENMLTLGYQVNRI"
            ),
            "is_fixture": True,
        },
        ("uniprot", "P00888"): {
            "accession": "P00888",
            "entry_name": "AROF_ECOLI",
            "protein_name": "Phospho-2-dehydro-3-deoxyheptonate aldolase, Tyr-sensitive (AroF)",
            "ncbi_taxid": 562,
            "organism": "Escherichia coli (strain K12)",
            "sequence": "MQKDALNNVHITDEQVLMTPEQLKAAFPLSLQQEAQIADSRKSISDIIAGRDPRLLVVCGPCSIHDPETALEYARRFKAL",
            "is_fixture": True,
        },
        ("pubmed", "20639857"): {
            "pmid": "20639857",
            "title": "Metabolic engineering of Escherichia coli for L-tyrosine production (Lutke-Eversloh & Stephanopoulos)",
            "resolved": True,
            "is_fixture": True,
        },
        # --- AlphaFold DB offline fixtures for pilot proteins ---
        ("alphafold", "P04637"): {
            "accession": "AF-P04637-F1",
            "uniprot_accession": "P04637",
            "entry_name": "P53_HUMAN",
            "gene": "TP53",
            "organism": "Homo sapiens",
            "ncbi_taxid": 9606,
            "sequence": "MEEPQSDPSVEPPLSQETFSDLWKLLPENNVLSPLPSQAMDDLMLSPDDIEQWFTEDPGPDEAPRMPEAAPPVAPAPAAPT",
            "sequence_start": 1,
            "sequence_end": 393,
            "global_plddt": 73.1,
            "fraction_plddt_very_low": 0.34,
            "fraction_plddt_low": 0.14,
            "fraction_plddt_confident": 0.19,
            "fraction_plddt_very_high": 0.33,
            "latest_version": 4,
            "cif_url": "https://alphafold.ebi.ac.uk/files/AF-P04637-F1-model_v4.cif",
            "pae_doc_url": "https://alphafold.ebi.ac.uk/files/AF-P04637-F1-predicted_aligned_error_v4.json",
            "is_isoform_fallback": False,
            "is_fragment": False,
            "is_fixture": True,
        },
        ("alphafold", "P01116"): {
            "accession": "AF-P01116-F1",
            "uniprot_accession": "P01116",
            "entry_name": "RASK_HUMAN",
            "gene": "KRAS",
            "organism": "Homo sapiens",
            "ncbi_taxid": 9606,
            "sequence": (
                "MTEYKLVVVGAGGVGKSALTIQLIQNHFVDEYDPTIEDSYRKQVVIDGETCLLDILDTAGQEEYSAM"
                "RDQYMRTGEGFLCVFAINNTKSFEDIHHYREQIKRVKDSEDVPMVLVGNKCDLPSRTVDTKQAQDLAR"
            ),
            "sequence_start": 1,
            "sequence_end": 189,
            "global_plddt": 92.4,
            "fraction_plddt_very_low": 0.04,
            "fraction_plddt_low": 0.05,
            "fraction_plddt_confident": 0.18,
            "fraction_plddt_very_high": 0.73,
            "latest_version": 4,
            "cif_url": "https://alphafold.ebi.ac.uk/files/AF-P01116-F1-model_v4.cif",
            "pae_doc_url": "https://alphafold.ebi.ac.uk/files/AF-P01116-F1-predicted_aligned_error_v4.json",
            "is_isoform_fallback": False,
            "is_fragment": False,
            "is_fixture": True,
        },
        ("alphafold", "P03211"): {
            "accession": "AF-P03211-F1",
            "uniprot_accession": "P03211",
            "entry_name": "EBNA1_EBVB9",
            "gene": "EBNA1",
            "organism": "Epstein-Barr virus (strain B95-8)",
            "ncbi_taxid": 10376,
            "sequence": "MSDEGPGTGPGNGLGEKGDTSGPEGSGGSGPQRRGGDNHGRGRGRGRGRGGGRPGAPGGSGSGPRHRDGVRRPQKRPSCIG",
            "sequence_start": 1,
            "sequence_end": 641,
            "global_plddt": 46.2,
            "fraction_plddt_very_low": 0.68,
            "fraction_plddt_low": 0.10,
            "fraction_plddt_confident": 0.12,
            "fraction_plddt_very_high": 0.10,
            "latest_version": 4,
            "cif_url": "https://alphafold.ebi.ac.uk/files/AF-P03211-F1-model_v4.cif",
            "pae_doc_url": "https://alphafold.ebi.ac.uk/files/AF-P03211-F1-predicted_aligned_error_v4.json",
            "is_isoform_fallback": False,
            "is_fragment": False,
            "is_fixture": True,
        },
        ("alphafold", "P0AB91"): {
            "accession": "AF-P0AB91-F1",
            "uniprot_accession": "P0AB91",
            "entry_name": "AROG_ECOLI",
            "gene": "aroG",
            "organism": "Escherichia coli (strain K12)",
            "ncbi_taxid": 562,
            "sequence": (
                "MNYQNDDLRIKEIKELLPPVALLEKFPATENAANTVAHARKAIHKILKGNDDRLLVVIGPCSIHDP"
                "VAAKEYATRLLALREELKDELEIVMRVYFEKPRTTVGWKGLINDPHMDNSFQINDGLRIARKLLLD"
                "INDSGLPAAGEFLDM"
            ),
            "sequence_start": 1,
            "sequence_end": 350,
            "global_plddt": 95.8,
            "fraction_plddt_very_low": 0.01,
            "fraction_plddt_low": 0.02,
            "fraction_plddt_confident": 0.09,
            "fraction_plddt_very_high": 0.88,
            "latest_version": 4,
            "cif_url": "https://alphafold.ebi.ac.uk/files/AF-P0AB91-F1-model_v4.cif",
            "pae_doc_url": "https://alphafold.ebi.ac.uk/files/AF-P0AB91-F1-predicted_aligned_error_v4.json",
            "is_isoform_fallback": False,
            "is_fragment": False,
            "is_fixture": True,
        },
    }


build_vibe_offline_fixtures = build_ebna1_offline_fixtures
