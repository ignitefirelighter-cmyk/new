#!/usr/bin/env bash
# =============================================================================
# Cloud-init / user-data bootstrap for a generic Linux VPS.
# Tested on Debian 12 and Ubuntu 22.04/24.04. Works on any provider
# (AWS EC2, Lightsail, DigitalOcean, Hetzner, Vultr, etc.).
#
# What it does:
#   1. Installs Docker Engine + compose plugin.
#   2. Clones this repo into /opt/equium-bot.
#   3. Does NOT start the bot — you still need to put your .env + wallet/id.json
#      on the box and run `docker compose up -d` manually. This is intentional:
#      your secret key should never be baked into an image or user-data.
# =============================================================================
set -euxo pipefail

# --- Packages --------------------------------------------------------------
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y ca-certificates curl gnupg git ufw

# --- Docker ----------------------------------------------------------------
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
. /etc/os-release
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
  https://download.docker.com/linux/${ID} ${VERSION_CODENAME} stable" \
  > /etc/apt/sources.list.d/docker.list
apt-get update
apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
systemctl enable --now docker

# --- Firewall (SSH only; the bot makes only outbound connections) ----------
ufw --force reset
ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp
ufw --force enable

# --- Clone the bot repo ----------------------------------------------------
# Override REPO_URL via user-data if you forked it.
REPO_URL="${REPO_URL:-https://github.com/ignitefirelighter-cmyk/new.git}"
git clone "$REPO_URL" /opt/equium-bot
chown -R root:root /opt/equium-bot

# --- Swap (helps on 1-2 GB RAM VPS nodes) ----------------------------------
if [[ ! -f /swapfile ]]; then
  fallocate -l 1G /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=1024
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

cat <<'MSG' > /etc/motd

  Equium miner host is ready.

  Next steps (do these over SSH):

    cd /opt/equium-bot
    cp .env.example .env
    $EDITOR .env                  # set RPC_URL + (optional) Telegram
    ./scripts/gen-wallet.sh       # creates ./wallet/id.json
    ./scripts/print-wallet.sh     # fund this address with ~0.01 SOL
    docker compose up -d --build
    docker compose logs -f

  Back up /opt/equium-bot/wallet/id.json immediately.
  There is no recovery if you lose it.

MSG
