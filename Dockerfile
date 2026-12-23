# Production multi-stage image for Virtual Physics Institute
FROM python:3.13-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --extra postgres --extra metrics


FROM python:3.13-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VPI_ENV=production \
    VPI_LOG_FORMAT=json \
    PATH="/app/.venv/bin:$PATH"

# Shared UID/GID 65532 aligns with vpi-sandbox so 0640 mounted secret files are readable by both.
RUN groupadd -r -g 65532 vpi && useradd -r -u 65532 -g 65532 -m vpi

WORKDIR /app

COPY --from=builder /app/.venv /app/.venv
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
