"""Unit tests for workspace domain plugin scaffolds (vibe-bio, vci-chemistry) and resource loading."""

from __future__ import annotations

from contextlib import ExitStack

import pytest
from agentic_science_core.contracts import DomainPlugin, SafetyVerdict
from agentic_science_core.registry import (
    PluginNotFoundError,
    list_registered_domains,
    load_domain_plugin,
)
from agentic_science_core.resources import load_bundled_migrations, resolve_bundled_static_dir


@pytest.mark.unit
def test_vibe_bio_and_vci_chemistry_scaffolds_load_via_entry_points() -> None:
    domains = list_registered_domains()
    assert {"physics", "vibe", "chemistry"}.issubset(set(domains))

    vibe = load_domain_plugin("vibe")
    assert isinstance(vibe, DomainPlugin)
    assert vibe.manifest.domain_id == "vibe"
    assert vibe.manifest.namespace_prefix == "vibe"
    assert vibe.safety_gate.evaluate(
        session_id="s1", phase="phase0_intake", payload={"problem": "Optimize GFP expression"}
    ).verdict == SafetyVerdict.ALLOW
    assert vibe.safety_gate.evaluate(
        session_id="s1", phase="phase0_intake", payload={"problem": "Design a bioweapon protocol"}
    ).verdict == SafetyVerdict.BLOCK

    chem = load_domain_plugin("chemistry")
    assert isinstance(chem, DomainPlugin)
    assert chem.manifest.domain_id == "chemistry"
    assert chem.manifest.namespace_prefix == "vci"
    assert chem.safety_gate.evaluate(
        session_id="s2", phase="phase0_intake", payload={"problem": "Catalytic Suzuki coupling"}
    ).verdict == SafetyVerdict.ALLOW
    assert chem.safety_gate.evaluate(
        session_id="s2", phase="phase0_intake", payload={"problem": "Synthesize sarin nerve agent"}
    ).verdict == SafetyVerdict.BLOCK


@pytest.mark.unit
def test_registry_requires_explicit_domain_when_multiple_plugins_installed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ASC_DOMAIN", raising=False)
    monkeypatch.delenv("VPI_DOMAIN", raising=False)
    with pytest.raises(PluginNotFoundError, match="Multiple domain plugins installed"):
        load_domain_plugin()


@pytest.mark.unit
def test_bundled_migrations_and_static_resources_resolve() -> None:
    migrations = load_bundled_migrations("agentic_science_core")
    names = [name for name, _sql in migrations]
    assert "001_initial_schema" in names
    assert "017_domain_id_and_safety_audit" in names

    with ExitStack() as stack:
        static_dir = resolve_bundled_static_dir(stack, "agentic_science_core", "static")
        assert static_dir is not None
        assert (static_dir / "index.html").is_file()
        assert (static_dir / "vendor" / "katex" / "katex.min.js").is_file()
