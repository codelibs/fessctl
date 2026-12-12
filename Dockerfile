# The builder runs on the build host's own architecture: uv segfaults under QEMU.
FROM --platform=$BUILDPLATFORM python:3.13-slim AS builder

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
    curl \
    build-essential \
    && curl -LsSf https://astral.sh/uv/install.sh | sh \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build

ENV PATH="/root/.local/bin:$PATH"

COPY pyproject.toml ./
COPY src/ src/
# Fetch the wheels for the target architecture, not the one uv is running on.
ARG TARGETARCH
RUN case "$TARGETARCH" in \
        amd64) arch=x86_64 ;; \
        arm64) arch=aarch64 ;; \
        *) echo "unsupported TARGETARCH: $TARGETARCH" >&2; exit 1 ;; \
    esac && \
    uv pip install . --system --target /build/python --python-platform "${arch}-manylinux_2_28"

COPY README.md ./

FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN addgroup --system fessctl && adduser --system --group fessctl

WORKDIR /app

COPY --from=builder /build/python /app/

RUN chown -R fessctl:fessctl /app

USER fessctl

ENTRYPOINT ["python", "-m", "fessctl.cli"]
