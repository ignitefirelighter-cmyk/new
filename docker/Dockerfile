# syntax=docker/dockerfile:1.6
# ==============================================================================
# Equium mining bot image
#
# Stage 1: build `equium-miner` from the upstream source at a pinned commit.
# Stage 2: minimal runtime with Python supervisor + the miner binary.
# ==============================================================================

# ---- Stage 1: build the Rust miner -------------------------------------------
FROM rust:1.83-slim-bookworm AS miner-builder

# Pin to the commit that the wrapper was written against. Bump intentionally.
ARG EQUIUM_GIT_REF=56bb852b3dc4938042bd6e21d818de43f9efad92

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      git ca-certificates pkg-config libssl-dev build-essential \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /src
RUN git clone https://github.com/HannaPrints/equium.git \
 && git -C equium checkout "${EQUIUM_GIT_REF}"

WORKDIR /src/equium
# Build only the CLI miner package; the Anchor program crate needs the Solana
# toolchain which we don't want in the image.
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    --mount=type=cache,target=/src/equium/target \
    cargo build -p equium-cli-miner --release \
 && cp /src/equium/target/release/equium-miner /usr/local/bin/equium-miner \
 && strip /usr/local/bin/equium-miner

# ---- Stage 2: runtime --------------------------------------------------------
FROM python:3.12-slim-bookworm AS runtime

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates tini curl \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --shell /bin/bash --uid 10001 miner

COPY --from=miner-builder /usr/local/bin/equium-miner /usr/local/bin/equium-miner

WORKDIR /app
COPY bot/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY bot/ /app/

RUN mkdir -p /wallet && chown -R miner:miner /app /wallet
USER miner

# Wallet is mounted here by docker-compose; keep it out of the image.
VOLUME ["/wallet"]

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "-u", "/app/runner.py"]
