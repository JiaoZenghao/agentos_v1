FROM python:3.12-slim-bookworm AS dependencies

WORKDIR /srv/agentos
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN --mount=type=secret,id=cloud_ca,target=/run/secrets/cloud_ca,mode=0444 \
    sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources && \
    ca=/etc/ssl/certs/ca-certificates.crt && \
    if [ -s /run/secrets/cloud_ca ]; then ca=/run/secrets/cloud_ca; fi && \
    apt-get -o Acquire::https::CaInfo="$ca" update && \
    apt-get -o Acquire::https::CaInfo="$ca" install -y --no-install-recommends tesseract-ocr-eng tesseract-ocr-chi-sim tesseract-ocr ffmpeg && \
    rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN --mount=type=secret,id=cloud_ca,target=/run/secrets/cloud_ca \
    if [ -s /run/secrets/cloud_ca ]; then export PIP_CERT=/run/secrets/cloud_ca; fi && \
    pip install --no-cache-dir -r requirements.txt

FROM dependencies
RUN useradd --system --uid 10001 --create-home agentos && install -d -o agentos /srv/agentos/.data
COPY --chown=agentos:agentos . .
USER 10001
CMD ["uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "8100"]
