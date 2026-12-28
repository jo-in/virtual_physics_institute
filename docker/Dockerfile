# Production multi-stage image for Virtual Physics Institute
FROM ghcr.io/astral-sh/uv:0.6.2@sha256:01ddc2a91588f1210396433c79c9f58848ad668ea05bda895f5a1a31f2e5b64f AS uv_bin

FROM python:3.11-slim@sha256:460ebf263e489b10d56154d7e3f4380623a3dbbb28c1c71d49a0a9766864801d AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY --from=uv_bin /uv /usr/local/bin/uv

COPY pyproject.toml uv.lock ./
COPY packages ./packages
RUN uv sync --frozen --all-packages --no-dev --extra postgres --extra metrics --extra scale


FROM python:3.11-slim@sha256:460ebf263e489b10d56154d7e3f4380623a3dbbb28c1c71d49a0a9766864801d AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ASC_DOMAIN=physics \
    VPI_ENV=production \
    VPI_LOG_FORMAT=json \
    PATH="/app/.venv/bin:$PATH"

# Shared UID/GID 65532 aligns with vpi-sandbox so 0640 mounted secret files are readable by both.
RUN groupadd -r -g 65532 vpi && useradd -r -u 65532 -g 65532 -m vpi

WORKDIR /app

COPY --from=builder /app/.venv /app/.venv
COPY packages ./packages
COPY backend ./backend
COPY static ./static
COPY migrations ./migrations

RUN mkdir -p /app/data && chown -R vpi:vpi /app/data

USER vpi

EXPOSE 8090

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/healthz', timeout=3)"

# Documented exception to the "never bind 0.0.0.0" rule: inside a container, loopback is unreachable
# from the proxy, so uvicorn must listen on the container interface. Port 8090 is never published
# (compose uses `expose`; only the nginx service on the private `vpi_net` network can reach it).
# Only the addresses in VPI_FORWARDED_ALLOW_IPS may set X-Forwarded-* headers; compose narrows it to nginx.
CMD ["sh", "-c", "exec uvicorn backend.app:app --host 0.0.0.0 --port 8090 --proxy-headers --forwarded-allow-ips \"${VPI_FORWARDED_ALLOW_IPS:-127.0.0.1}\""]
