FROM ghcr.io/astral-sh/uv:0.13.9@sha256:d3b601f0c7b118bc1753febf7c41cc80981df678445e0254284eecf84db79a7d AS uv
FROM alpine:3.23 AS trust
FROM debian:bookworm-slim AS dependencies

WORKDIR /srv/agentos
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN --mount=from=trust,source=/etc/ssl/certs/ca-certificates.crt,target=/tmp/bootstrap-ca.crt \
    --mount=type=secret,id=cloud_ca,target=/run/secrets/cloud_ca,mode=0444 \
    sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources && \
    ca=/tmp/bootstrap-ca.crt && \
    if [ -s /run/secrets/cloud_ca ]; then ca=/run/secrets/cloud_ca; fi && \
    apt-get -o Acquire::https::CaInfo="$ca" update && \
    apt-get -o Acquire::https::CaInfo="$ca" install -y --no-install-recommends ca-certificates tesseract-ocr-eng tesseract-ocr-chi-sim tesseract-ocr ffmpeg && \
    rm -rf /var/lib/apt/lists/*
COPY .python-version pyproject.toml uv.lock ./
ENV PATH="/opt/agentos-venv/bin:${PATH}" \
    UV_PYTHON_INSTALL_DIR=/opt/uv-python UV_PROJECT_ENVIRONMENT=/opt/agentos-venv
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    --mount=type=secret,id=cloud_ca,target=/run/secrets/cloud_ca \
    if [ -s /run/secrets/cloud_ca ]; then export SSL_CERT_FILE=/run/secrets/cloud_ca; fi && \
    uv python install --no-bin && \
    uv sync --locked --managed-python --no-default-groups --no-install-project --no-python-downloads --no-cache

FROM dependencies
RUN useradd --system --uid 10001 --create-home agentos && install -d -o agentos /srv/agentos/.data
COPY --chown=agentos:agentos . .
USER 10001
CMD ["uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "8100"]
