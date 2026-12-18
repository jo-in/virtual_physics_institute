"""Unit tests: pure OIDC helpers (configuration validation, PKCE, redirect safety, claim mapping)."""

from __future__ import annotations

import base64
import hashlib

import pytest

from backend import oidc
from backend.oidc import (
    OIDCAccessDeniedError,
    OIDCConfig,
    OIDCConfigError,
    OIDCError,
    load_oidc_config,
    new_pkce_pair,
    principal_from_claims,
    safe_next_path,
    validate_oidc_settings,
)

_ENV = {
    "VPI_OIDC_ISSUER": "https://idp.example.com/realms/vpi/",
    "VPI_OIDC_CLIENT_ID": "vpi-web",
    "VPI_OIDC_REDIRECT_URI": "https://vpi.example.com/api/auth/oidc/callback",
}


def _set_env(monkeypatch: pytest.MonkeyPatch, **overrides: str | None) -> None:
    for name in (
        "VPI_OIDC_ISSUER", "VPI_OIDC_CLIENT_ID", "VPI_OIDC_CLIENT_SECRET", "VPI_OIDC_REDIRECT_URI",
        "VPI_OIDC_SCOPES", "VPI_OIDC_USER_ID_CLAIM", "VPI_OIDC_GROUPS_CLAIM", "VPI_OIDC_ADMIN_GROUPS",
        "VPI_OIDC_ALLOWED_GROUPS",
    ):
        monkeypatch.delenv(name, raising=False)
    for name, value in {**_ENV, **overrides}.items():
        if value is not None:
            monkeypatch.setenv(name, value)


@pytest.mark.unit
def test_load_config_defaults_and_trailing_slash(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch)
    cfg = load_oidc_config()
    assert cfg.issuer == "https://idp.example.com/realms/vpi"
    assert cfg.scopes == ("openid", "profile", "email")
    assert cfg.user_id_claim == "sub" and cfg.groups_claim == "groups"
    assert cfg.admin_groups == frozenset() and cfg.client_secret == ""


@pytest.mark.unit
def test_config_always_requests_the_openid_scope_and_parses_groups(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, VPI_OIDC_SCOPES="profile, groups", VPI_OIDC_ADMIN_GROUPS="a, b ,,c")
    cfg = load_oidc_config()
    assert cfg.scopes == ("openid", "profile", "groups")
    assert cfg.admin_groups == {"a", "b", "c"}


@pytest.mark.unit
@pytest.mark.parametrize(
    "overrides",
    [
        {"VPI_OIDC_CLIENT_ID": None},
        {"VPI_OIDC_REDIRECT_URI": None},
        {"VPI_OIDC_ISSUER": "http://idp.example.com/realms/vpi"},  # plain http to a remote IdP
        {"VPI_OIDC_ISSUER": "https://user:pw@idp.example.com"},
        {"VPI_OIDC_REDIRECT_URI": "http://vpi.example.com/api/auth/oidc/callback"},
        {"VPI_OIDC_REDIRECT_URI": "https://vpi.example.com/somewhere/else"},
        {"VPI_OIDC_REDIRECT_URI": "https://vpi.example.com/api/auth/oidc/callback?x=1"},
    ],
)
def test_unsafe_or_incomplete_config_is_rejected(
    monkeypatch: pytest.MonkeyPatch, overrides: dict[str, str | None]
) -> None:
    _set_env(monkeypatch, **overrides)
    with pytest.raises(OIDCConfigError):
        load_oidc_config()
    with pytest.raises(OIDCConfigError):
        validate_oidc_settings()


@pytest.mark.unit
def test_http_is_allowed_for_a_loopback_dev_idp(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(
        monkeypatch,
        VPI_OIDC_ISSUER="http://localhost:8080/realms/dev",
        VPI_OIDC_REDIRECT_URI="http://localhost:8090/api/auth/oidc/callback",
    )
    assert load_oidc_config().issuer == "http://localhost:8080/realms/dev"


@pytest.mark.unit
def test_validate_settings_is_a_noop_when_oidc_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VPI_OIDC_ISSUER", raising=False)
    assert oidc.oidc_is_configured() is False
    validate_oidc_settings()


@pytest.mark.unit
def test_config_repr_hides_the_client_secret() -> None:
    cfg = OIDCConfig(issuer="https://i", client_id="c", redirect_uri="https://r", client_secret="hunter2")
    assert "hunter2" not in repr(cfg)


@pytest.mark.unit
def test_pkce_pair_is_s256_and_random() -> None:
    verifier, challenge = new_pkce_pair()
    assert 43 <= len(verifier) <= 128
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert challenge == expected
    assert new_pkce_pair()[0] != verifier


@pytest.mark.unit
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("/", "/"),
        ("/#projects", "/#projects"),
        ("/static/x?y=1", "/static/x?y=1"),
        (None, "/"),
        ("", "/"),
        ("relative", "/"),
        ("//evil.example", "/"),
        ("https://evil.example", "/"),
        ("/\\evil.example", "/"),
        ("/ok\nSet-Cookie: x=1", "/"),
        ("/" + "a" * 600, "/"),
    ],
)
def test_safe_next_path(raw: str | None, expected: str) -> None:
    assert safe_next_path(raw) == expected


def _cfg(**kw: object) -> OIDCConfig:
    return OIDCConfig(issuer="https://i", client_id="c", redirect_uri="https://r/api/auth/oidc/callback", **kw)  # type: ignore[arg-type]


@pytest.mark.unit
def test_principal_is_namespaced_and_role_comes_from_groups() -> None:
    cfg = _cfg(admin_groups=frozenset({"vpi-admins"}))
    user = principal_from_claims(cfg, {"sub": "u1", "groups": ["staff"]})
    admin = principal_from_claims(cfg, {"sub": "u2", "groups": ["staff", "vpi-admins"]})
    assert (user.user_id, user.role) == ("oidc:u1", "user")
    assert (admin.user_id, admin.role) == ("oidc:u2", "admin")
    # A user cannot masquerade as the built-in "admin"/"local" principals or another auth mode's users.
    assert principal_from_claims(cfg, {"sub": "admin"}).user_id == "oidc:admin"


@pytest.mark.unit
def test_groups_claim_supports_dotted_paths_and_url_style_names() -> None:
    nested = _cfg(groups_claim="realm_access.roles", admin_groups=frozenset({"vpi-admins"}))
    assert principal_from_claims(nested, {"sub": "u", "realm_access": {"roles": ["vpi-admins"]}}).role == "admin"
    url_style = _cfg(groups_claim="https://example.com/groups", admin_groups=frozenset({"g"}))
    assert principal_from_claims(url_style, {"sub": "u", "https://example.com/groups": ["g"]}).role == "admin"
    single = _cfg(admin_groups=frozenset({"vpi-admins"}))
    assert principal_from_claims(single, {"sub": "u", "groups": "vpi-admins"}).role == "admin"
    assert principal_from_claims(single, {"sub": "u", "groups": 42}).role == "user"


@pytest.mark.unit
def test_allowed_groups_denies_when_no_overlap_or_no_groups() -> None:
    cfg = _cfg(allowed_groups=frozenset({"staff"}))
    assert principal_from_claims(cfg, {"sub": "u", "groups": ["staff"]}).role == "user"
    with pytest.raises(OIDCAccessDeniedError):
        principal_from_claims(cfg, {"sub": "u", "groups": ["interns"]})
    with pytest.raises(OIDCAccessDeniedError):
        principal_from_claims(cfg, {"sub": "u"})


@pytest.mark.unit
@pytest.mark.parametrize("claims", [{}, {"sub": ""}, {"sub": "   "}, {"sub": 7}, {"sub": "a" * 200}, {"sub": "a\nb"}])
def test_unusable_user_id_claim_is_rejected(claims: dict[str, object]) -> None:
    with pytest.raises(OIDCError):
        principal_from_claims(_cfg(), claims)
