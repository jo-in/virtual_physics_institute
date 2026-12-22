"""Unit tests for backend.latex_extractor (zero network/subprocess)."""

from __future__ import annotations

import gzip
import io
import tarfile

import httpx
import pytest

from backend import latex_extractor as le
from backend.latex_extractor import (
    LatexExtractionError,
    PaperExtraction,
    extract_tex_from_archive_bytes,
    fetch_and_extract_arxiv_source,
    format_literature_grounding_block,
    parse_latex_source,
    query_reference_equations,
)


def _build_tar_gz(entries: list[tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in entries:
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@pytest.mark.unit
def test_extract_tar_gz_orders_main_first_and_skips_unsafe_or_non_tex() -> None:
    appendix_tex = b"\\section{Appendix}\nDetails in appendix.\n"
    main_tex = (
        b"\\documentclass{article}\n"
        b"\\begin{document}\n"
        b"\\section{Introduction}\nMain body text.\n"
        b"\\end{document}\n"
    )
    b_section_tex = b"\\section{Extra}\nExtra section.\n"
    archive = _build_tar_gz(
        [
            ("z_appendix.tex", appendix_tex),
            ("figure.png", b"\x89PNG\r\n\x1a\nfake-image"),
            ("refs.bib", b"@article{foo, title={Bar}}"),
            ("../evil.tex", b"\\section{Traversal}\nSHOULD_NOT_APPEAR\n"),
            ("/etc/passwd.tex", b"\\section{AbsPath}\nSHOULD_NOT_APPEAR_ABS\n"),
            ("main.tex", main_tex),
            ("b_extra.tex", b_section_tex),
        ]
    )

    tex, fmt = extract_tex_from_archive_bytes(archive)

    assert fmt == "tar_gz"
    assert "SHOULD_NOT_APPEAR" not in tex
    assert "SHOULD_NOT_APPEAR_ABS" not in tex
    assert "fake-image" not in tex
    assert "@article{foo" not in tex
    # main.tex (\begin{document}) must come first, then b_extra.tex, then z_appendix.tex
    pos_main = tex.index("Main body text.")
    pos_extra = tex.index("Extra section.")
    pos_appendix = tex.index("Details in appendix.")
    assert pos_main < pos_extra < pos_appendix


@pytest.mark.unit
def test_extract_single_gzip_tex() -> None:
    src = b"\\documentclass{article}\n\\begin{document}\n\\section{Model}\nHello world.\n\\end{document}\n"
    gz_bytes = gzip.compress(src)

    tex, fmt = extract_tex_from_archive_bytes(gz_bytes)

    assert fmt == "gzip_tex"
    assert "\\section{Model}" in tex
    assert "Hello world." in tex


@pytest.mark.unit
def test_extract_plain_tex_and_reject_non_tex() -> None:
    plain = b"\\section{Setup}\nWe consider a scalar field.\n\\[ \\mathcal{L} = \\frac{1}{2}(\\partial \\phi)^2 \\]\n"
    tex, fmt = extract_tex_from_archive_bytes(plain)
    assert fmt == "plain_tex"
    assert "\\mathcal{L}" in tex

    with pytest.raises(LatexExtractionError):
        extract_tex_from_archive_bytes(b"")

    with pytest.raises(LatexExtractionError):
        extract_tex_from_archive_bytes(b"%PDF-1.7\nrandom binary pdf payload without latex commands")


@pytest.mark.unit
def test_extract_rejects_oversized_archive() -> None:
    payload = b"\\section{A}\n" + b"x" * 2048
    with pytest.raises(LatexExtractionError, match="maximum allowed size"):
        extract_tex_from_archive_bytes(payload, max_archive_bytes=512)


@pytest.mark.unit
def test_extract_rejects_tar_bomb() -> None:
    # Highly compressible 100 KiB payload inside a small tar.gz, with a tight 8 KiB decompressed limit.
    big_tex = b"\\begin{document}\n" + (b"a" * 100_000) + b"\n\\end{document}\n"
    archive = _build_tar_gz([("main.tex", big_tex)])
    assert len(archive) < 8_192

    with pytest.raises(LatexExtractionError, match="maximum decompressed TeX size"):
        extract_tex_from_archive_bytes(archive, max_archive_bytes=64_000, max_decompressed_bytes=8_192)


@pytest.mark.unit
def test_extract_rejects_gzip_bomb() -> None:
    # Highly compressible 120 KiB payload in a single .gz stream, with a tight 8 KiB decompressed limit.
    big_tex = b"\\documentclass{article}\n" + (b"z" * 120_000)
    gz_bytes = gzip.compress(big_tex)
    assert len(gz_bytes) < 8_192

    with pytest.raises(LatexExtractionError, match="maximum decompressed TeX size"):
        extract_tex_from_archive_bytes(gz_bytes, max_archive_bytes=64_000, max_decompressed_bytes=8_192)


@pytest.mark.unit
def test_parse_latex_source_sections_equations_conventions_tables_and_comments() -> None:
    sample_tex = r"""
\documentclass{article}
\begin{document}
\section{Conventions and Setup}
We work in natural units where $\hbar = c = 1$ and adopt the mostly-plus metric signature $(-,+,+,+)$.
Our uncertainty budget is 5\% across all channels. % this trailing comment must be stripped

\subsection{Effective Action}
The low-energy effective action is written in the $\overline{\mathrm{MS}}$ renormalization scheme.
Consider the Einstein-Hilbert action coupled to a scalar field:
\begin{equation}
\label{eq:action}
S = \int d^4 x \sqrt{-g} \left( \frac{M_{\mathrm{Pl}}^2}{2} R - \frac{1}{2} g^{\mu\nu} \partial_\mu \phi \partial_\nu \phi - V(\phi) \right)
\end{equation}
Here $R$ denotes the Ricci scalar and $V(\phi)$ is the scalar potential.

\section{Numerical Benchmarks}
We summarize the benchmark couplings below. % another comment
\begin{align}
\label{eq:beta}
\beta_\lambda &= \frac{3 \lambda^2}{16 \pi^2} \\% comment after linebreak
\gamma_m &= \frac{\lambda}{16 \pi^2}
\end{align}
An unlabeled display relation also holds:
\[
m_{\mathrm{eff}}^2 = m_0^2 + \delta m^2
\]

\begin{table}[t]
\caption{Benchmark parameters at 95\% CL.}
\label{tab:bench}
\begin{tabular}{lcc}
Model & $\lambda$ & $m_0$ \\
A & 0.12 & 1.5 \\
\end{tabular}
\end{table}
\end{document}
"""
    extraction = parse_latex_source(
        sample_tex,
        arxiv_id="2501.01234",
        reference_id="ref-1",
        source_format="tar_gz",
    )

    assert extraction.arxiv_id == "2501.01234"
    assert extraction.reference_id == "ref-1"
    assert extraction.source_format == "tar_gz"
    assert extraction.sections == [
        "Conventions and Setup",
        "Effective Action",
        "Numerical Benchmarks",
    ]

    # Comments stripped, escaped \% preserved
    all_conv_text = " ".join(extraction.conventions)
    assert "trailing comment" not in all_conv_text
    assert r"5\%" in all_conv_text
    assert "mostly-plus metric signature" in all_conv_text
    assert any(r"\overline{\mathrm{MS}}" in c for c in extraction.conventions)

    # Equations
    assert len(extraction.equations) == 3
    eq1, eq2, eq3 = extraction.equations
    assert eq1.label == "eq:action"
    assert eq1.environment == "equation"
    assert eq1.section == "Effective Action"
    assert r"\label" not in eq1.latex
    assert "M_{\\mathrm{Pl}}^2" in eq1.latex
    assert "Einstein-Hilbert action" in eq1.context
    assert len(eq1.context) <= 280

    assert eq2.label == "eq:beta"
    assert eq2.environment == "align"
    assert eq2.section == "Numerical Benchmarks"
    assert "comment after linebreak" not in eq2.latex
    assert r"\\" in eq2.latex

    assert eq3.label == ""
    assert eq3.environment == "displaymath"
    assert eq3.section == "Numerical Benchmarks"
    assert "m_{\\mathrm{eff}}^2" in eq3.latex

    # Tables
    assert len(extraction.tables) == 1
    tbl = extraction.tables[0]
    assert tbl.label == "tab:bench"
    assert tbl.section == "Numerical Benchmarks"
    assert r"95\%" in tbl.caption
    assert "\\begin{tabular}" in tbl.content


@pytest.mark.unit
def test_query_reference_equations_and_format_grounding_block() -> None:
    tex_a = r"""
\begin{document}
\section{Metric Conventions}
We adopt natural units $\hbar = c = 1$ with signature $(-,+,+,+)$.

\section{Horizon Entropy}
The black hole entropy satisfies the Bekenstein-Hawking formula:
\begin{equation}
\label{eq:bh_entropy}
S_{\mathrm{BH}} = \frac{A}{4 G_N}
\end{equation}
where $A$ is the horizon area.

\section{Unrelated Lattice Details}
\begin{equation}
\label{eq:lattice}
Z_{\mathrm{lat}} = \sum_{\sigma} e^{-\beta H(\sigma)}
\end{equation}
\end{document}
"""
    ext = parse_latex_source(tex_a, arxiv_id="2405.99999", source_format="plain_tex")

    results = query_reference_equations([ext], "Bekenstein-Hawking horizon area entropy S_BH", top_k=3)
    assert results
    assert results[0]["kind"] == "equation"
    assert results[0]["label"] == "eq:bh_entropy"
    assert results[0]["arxiv_id"] == "2405.99999"
    assert results[0]["score"] > results[-1]["score"]

    block = format_literature_grounding_block([ext], "Bekenstein-Hawking horizon entropy", top_k=3)
    assert block.startswith("Extracted Literature Equations & Conventions (from pinned arXiv LaTeX sources):")
    assert "[arXiv:2405.99999 Eq.(eq:bh_entropy)]" in block
    assert "[arXiv:2405.99999 Convention]" in block

    # Empty or content-free extractions return ""
    assert format_literature_grounding_block([], "anything") == ""
    empty_ext = PaperExtraction(arxiv_id="2405.00001")
    assert format_literature_grounding_block([empty_ext], "anything") == ""


@pytest.mark.unit
async def test_fetch_and_extract_arxiv_source_with_mock_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fake_public_host(host: str) -> None:
        return None

    monkeypatch.setattr(le, "_assert_public_host", _fake_public_host)

    archive = _build_tar_gz(
        [
            (
                "main.tex",
                b"\\begin{document}\n\\section{Result}\n\\begin{equation}\\label{eq:main} E = m c^2 \\end{equation}\n\\end{document}\n",
            )
        ]
    )

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/e-print/2501.00001":
            return httpx.Response(302, headers={"Location": "https://arxiv.org/src/2501.00001"})
        if request.url.path == "/src/2501.00001":
            return httpx.Response(200, content=archive)
        return httpx.Response(404)

    transport = httpx.MockTransport(_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        ext = await fetch_and_extract_arxiv_source("2501.00001", reference_id="r1", http_client=client)

    assert ext.arxiv_id == "2501.00001"
    assert ext.reference_id == "r1"
    assert ext.source_format == "tar_gz"
    assert len(ext.equations) == 1
    assert ext.equations[0].label == "eq:main"
