"""Static assertions on Dockerfile, docker-compose, deployment guide, and CI workflow."""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.static
def test_dockerfile_is_multistage_nonroot_frozen_with_healthcheck() -> None:
    df = (ROOT / "docker" / "Dockerfile").read_text(encoding="utf-8")
    assert df.count("FROM ") >= 2
    assert "uv.lock" in df
    assert "--frozen" in df
    assert "USER vpi" in df
    assert "EXPOSE 8090" in df
    assert "HEALTHCHECK" in df and "/healthz" in df
    assert "--proxy-headers" in df


@pytest.mark.static
def test_compose_deployment_docs_and_ci_workflow_present() -> None:
    compose = (ROOT / "docker" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "postgres:16" in compose
    assert "VPI_API_TOKEN" in compose
    assert "Dockerfile.sandbox" in compose
    assert "vpi-sandbox" in compose

    deploy_doc = (ROOT / "docs" / "DEPLOYMENT.md").read_text(encoding="utf-8")
    assert "--proxy-headers" in deploy_doc
    assert "proxy_buffering off" in deploy_doc
    assert "VPI_API_TOKENS" in deploy_doc

    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "postgres-integration:" in ci
    assert "VPI_TEST_REAL_VERIFY" in ci


@pytest.mark.static
def test_secrets_come_from_dotenv_not_from_defaults_in_compose() -> None:
    compose = (ROOT / "docker" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "vpi_change_me" not in compose
    assert "${POSTGRES_PASSWORD:?" in compose  # compose refuses to start without it
    for secret in (
        "VPI_API_TOKEN",
        "VPI_API_TOKENS",
        "VPI_OIDC_CLIENT_SECRET",
        "GEMINI_API_KEY",
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "DEEPSEEK_API_KEY",
    ):
        assert f"{secret}: ${{{secret}:-}}" in compose, f"{secret} must default to empty, never to a value"


@pytest.mark.static
def test_dotenv_is_ignored_by_git_and_docker_and_an_example_is_shipped() -> None:
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in gitignore and ".env.*" in gitignore and "!.env.example" in gitignore
    assert ".env" in dockerignore and ".env.*" in dockerignore
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    for line in example.splitlines():
        key, sep, value = line.partition("=")
        if sep and not line.lstrip().startswith("#") and any(m in key for m in ("SECRET", "PASSWORD", "TOKEN", "API_KEY")):
            assert value.strip() == "", f"{key} in .env.example must be empty"


def _nginx_servers() -> tuple[str, str]:
    """Return the (plain HTTP, TLS) server blocks of nginx.conf (listening on 8080 / 8443)."""
    conf = (ROOT / "nginx.conf").read_text(encoding="utf-8")
    plain, _, tls = conf.partition("listen 8443 ssl")
    assert tls, "nginx.conf must define a TLS server"
    return plain, tls


@pytest.mark.static
def test_nginx_terminates_tls_12_plus_and_redirects_plain_http() -> None:
    plain, tls = _nginx_servers()
    assert "ssl_protocols       TLSv1.2 TLSv1.3;" in tls
    assert "TLSv1 " not in tls and "TLSv1.1" not in tls and "SSLv" not in tls
    ciphers = next(line for line in tls.splitlines() if line.strip().startswith("ssl_ciphers"))
    assert ciphers.count("GCM") == ciphers.count("ECDHE") and "CBC" not in ciphers and "RC4" not in ciphers
    assert "ssl_certificate     /etc/nginx/certs/tls.crt;" in tls
    assert "ssl_session_tickets off;" in tls
    # Plain HTTP serves only the health check and redirects everything else to HTTPS.
    assert "proxy_pass" not in plain
    assert "return 308 https://$http_host$request_uri;" in plain


@pytest.mark.static
def test_nginx_forwards_host_with_port_and_https_scheme_only_from_the_tls_server() -> None:
    plain, tls = _nginx_servers()
    assert "proxy_set_header Host $http_host;" in tls
    assert "proxy_set_header X-Forwarded-Host $http_host;" in tls
    assert "proxy_set_header Host $host;" not in tls
    assert "proxy_set_header X-Forwarded-Proto $scheme;" in tls  # always https in this server
    assert "X-Forwarded-Proto" not in plain
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in tls


@pytest.mark.static
def test_compose_publishes_tls_on_loopback_by_default_and_forces_secure_cookies() -> None:
    compose = (ROOT / "docker" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "VPI_COOKIE_SECURE: ${VPI_COOKIE_SECURE:-true}" in compose
    assert '"${VPI_BIND_ADDR:-127.0.0.1}:${VPI_HTTPS_PORT:-443}:8443"' in compose
    assert '"${VPI_BIND_ADDR:-127.0.0.1}:${VPI_HTTP_PORT:-80}:8080"' in compose
    assert "./certs:/etc/nginx/certs:ro" in compose
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "certs/" in gitignore and "certs/" in dockerignore


@pytest.mark.static
def test_deployment_guide_documents_tls_setup() -> None:
    guide = (ROOT / "docs" / "DEPLOYMENT.md").read_text(encoding="utf-8")
    assert "tls.crt" in guide and "tls.key" in guide
    assert "VPI_BIND_ADDR" in guide and "VPI_COOKIE_SECURE=true" in guide


def _compose_service(name: str) -> str:
    """Return the text of one top-level service block of docker-compose.yml."""
    compose = (ROOT / "docker" / "docker-compose.yml").read_text(encoding="utf-8")
    block = compose.split(f"\n  {name}:\n", 1)[1]
    return block.split("\n\n  ", 1)[0].split("\nnetworks:", 1)[0]


@pytest.mark.static
def test_nginx_runs_unprivileged_with_limits_and_no_version_banner() -> None:
    conf = (ROOT / "nginx.conf").read_text(encoding="utf-8")
    assert "server_tokens off;" in conf
    assert not any(line.strip().startswith("user ") for line in conf.splitlines())
    assert "pid        /tmp/nginx.pid;" in conf
    assert "listen 80;" not in conf and "listen 443" not in conf  # no privileged ports
    # Limits cover every /api/auth/* request and POST /api/sessions, and answer 429.
    assert "~^[A-Z]+:/api/auth/ $binary_remote_addr;" in conf
    assert '"POST:/api/sessions" $binary_remote_addr;' in conf
    assert "limit_req zone=vpi_auth" in conf and "limit_req zone=vpi_create" in conf
    assert "limit_req_status 429;" in conf

    service = _compose_service("nginx")
    assert 'user: "101:101"' in service
    assert "read_only: true" in service
    assert "cap_drop:" in service and "- ALL" in service
    assert "no-new-privileges:true" in service
    assert "http://127.0.0.1:8080/healthz" in service


@pytest.mark.static
def test_forwarded_headers_are_trusted_only_from_the_nginx_address() -> None:
    compose = (ROOT / "docker" / "docker-compose.yml").read_text(encoding="utf-8")
    assert (
        "VPI_FORWARDED_ALLOW_IPS: ${VPI_FORWARDED_ALLOW_IPS:-${VPI_NGINX_IP:-172.28.0.10}}" in compose
    )
    assert "ipv4_address: ${VPI_NGINX_IP:-172.28.0.10}" in compose
    assert "subnet: ${VPI_NET_SUBNET:-172.28.0.0/24}" in compose
    dockerfile = (ROOT / "docker" / "Dockerfile").read_text(encoding="utf-8")
    for private_range in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"):
        assert private_range not in dockerfile and private_range not in compose
    # The one remaining 0.0.0.0 bind is documented and never published.
    assert "Documented exception" in dockerfile
    assert "expose:" in _compose_service("vpi-app") and "ports:" not in _compose_service("vpi-app")


@pytest.mark.static
def test_cost_and_rate_limit_settings_are_wired_and_documented() -> None:
    compose = (ROOT / "docker" / "docker-compose.yml").read_text(encoding="utf-8")
    guide = (ROOT / "docs" / "DEPLOYMENT.md").read_text(encoding="utf-8")
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    for name in (
        "VPI_MAX_ACTIVE_RUNS_PER_USER",
        "VPI_MAX_ACTIVE_RUNS_GLOBAL",
        "VPI_DEFAULT_MAX_USD_BUDGET",
        "VPI_MAX_USD_BUDGET",
        "VPI_RATE_LIMIT_FAIL_MODE",
    ):
        assert f"{name}: ${{{name}:-}}" in compose, f"{name} must reach the app container"
        assert name in guide and name in example


@pytest.mark.static
def test_vibe_compose_override_is_hardened_and_targets_vibe_sandbox() -> None:
    override = (ROOT / "docker" / "docker-compose.vibe.yml").read_text(encoding="utf-8")
    vibe_dockerfile = (ROOT / "docker" / "Dockerfile.vibe-sandbox").read_text(encoding="utf-8")

    assert "ASC_DOMAIN: vibe" in override
    assert "ASC_SANDBOX_PLUGIN: vibe" in override
    assert "dockerfile: docker/Dockerfile.vibe-sandbox" in override
    assert "target: vibe-sandbox" in override
    assert "FROM ${BASE_IMAGE} AS vibe-sandbox" in vibe_dockerfile
    assert "image: vibe-sandbox:latest" in override
    assert "agentic_science_core.app:create_app --factory" in override
    assert '["CMD", "python", "-m", "agentic_science_sandbox", "--healthcheck"]' in override
    assert "VPI_SANDBOX_AUTH_TOKEN_FILE: /run/secrets/sandbox_token" in override
    assert "dockerfile: docker/Dockerfile.sandbox-base" in override


@pytest.mark.static
def test_vibe_k8s_sandbox_manifest_matches_hardening_invariants() -> None:
    manifest = (ROOT / "deploy" / "k8s" / "vibe-sandbox.yaml").read_text(encoding="utf-8")

    assert "namespace: vibe" in manifest
    assert "name: vibe-sandbox" in manifest
    assert "image: vibe-sandbox:latest" in manifest
    assert 'value: "vibe"' in manifest
    assert "runAsNonRoot: true" in manifest
    assert "runAsUser: 65532" in manifest
    assert "readOnlyRootFilesystem: true" in manifest
    assert "allowPrivilegeEscalation: false" in manifest
    assert "type: RuntimeDefault" in manifest
    assert "automountServiceAccountToken: false" in manifest
    assert "enableServiceLinks: false" in manifest
    assert "terminationGracePeriodSeconds: 195" in manifest
    assert "ephemeral-storage:" in manifest
    assert "VPI_SANDBOX_TLS_CERT_FILE" in manifest
    assert "VPI_SANDBOX_TLS_KEY_FILE" in manifest
    assert "agentic_science_sandbox" in manifest
    assert "--liveness" in manifest and "--readiness" in manifest
    assert "kind: NetworkPolicy" in manifest
    assert "values: [vibe-app, vibe-worker]" in manifest
    assert "egress: []" in manifest
    assert "kind: PodDisruptionBudget" in manifest
    assert "minAvailable: 1" in manifest
