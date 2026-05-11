# Equium mining bot

A headless, auto-restarting, notification-aware wrapper around the official
[Equium CLI miner](https://github.com/HannaPrints/equium/tree/main/clients/cli-miner).
Designed to run unattended on a VPS — AWS EC2, Lightsail, or any small
Linux box — and mine the `EQM` token on Solana.

**This does the real thing.** It builds the upstream Rust miner from a pinned
commit and runs it in a hardened Docker container. On top of that it adds:

- auto-restart with exponential backoff if the miner dies
- SOL / EQM balance polling via Solana JSON-RPC
- Telegram alerts for block wins, low-SOL warnings, and crashes
- log rotation, resource caps, read-only rootfs, non-root user
- one-shot wallet generator (pure-Python, no Solana CLI needed)
- Terraform to provision an AWS EC2 box, or a cloud-init script for any VPS

## What this is NOT

- **Not a scraper of equium.xyz** — it talks to the on-chain program directly
  via a Solana RPC node (Helius free tier is perfect).
- **Not a get-rich button.** Each mining attempt pays a Solana tx fee (paid in
  SOL), regardless of whether it wins. On a 2-core VPS against the global
  hashrate, expected revenue is modest — read [Tokenomics & economics](#economics)
  below before committing real money.
- **Not ASIC/GPU mining.** Equium is Equihash 96,5, memory-hard, CPU-only by
  design. A 32-core box has a linear edge, not an exponential one.

## Layout

```
.
├── bot/
│   ├── runner.py         # supervisor: spawns the miner, polls chain, alerts
│   └── requirements.txt
├── docker/
│   └── Dockerfile        # 2-stage: builds equium-miner, then minimal runtime
├── docker-compose.yml    # hardened container with resource caps
├── scripts/
│   ├── gen-wallet.sh     # creates ./wallet/id.json (Solana CLI format)
│   └── print-wallet.sh   # prints the base58 address so you know where to fund
├── deploy/
│   ├── cloud-init.sh           # bootstrap for any Debian/Ubuntu VPS
│   └── terraform/              # AWS EC2 provisioning
├── .env.example
└── README.md
```

## Quick start — local

```bash
git clone <this repo>
cd new

cp .env.example .env
$EDITOR .env                  # set RPC_URL (Helius free tier)

./scripts/gen-wallet.sh       # creates ./wallet/id.json (BACK THIS UP)
./scripts/print-wallet.sh     # prints the address to fund

# Send ~0.01 SOL to the printed address (Phantom, Backpack, CEX, whatever)

docker compose up -d --build
docker compose logs -f
```

## Quick start — AWS EC2

```bash
cd deploy/terraform
cp terraform.tfvars.example terraform.tfvars
$EDITOR terraform.tfvars      # paste your SSH pubkey + your /32 IP

terraform init
terraform apply               # ~90 seconds

ssh admin@$(terraform output -raw public_ip)
cd /opt/equium-bot
sudo cp .env.example .env && sudo $EDITOR .env
sudo ./scripts/gen-wallet.sh
sudo ./scripts/print-wallet.sh    # fund this address
sudo docker compose up -d --build
sudo docker compose logs -f
```

Monthly AWS cost estimate (us-east-1, on-demand):

| Instance      | vCPU / RAM      | $ / month | Notes                                  |
|---------------|-----------------|-----------|----------------------------------------|
| `t4g.small`   | 2 / 2 GB        | ~$12      | Cheapest. Fine for testing.            |
| `t4g.medium`  | 2 / 4 GB        | ~$24      | Recommended default.                   |
| `c7g.large`   | 2 / 4 GB (Gr3)  | ~$52      | Fastest per-$ if hashrate matters.     |

Add ~$2/mo for the 20 GB gp3 root volume.

> **Cheaper alternative:** Hetzner CAX11 (2-core ARM, 4 GB) is ~$4/mo and
> will outperform `t4g.small` by a wide margin. Just run
> `deploy/cloud-init.sh` on it as root.

## Configuration

All config is via environment variables — see [`.env.example`](.env.example)
for the full list. The ones you *must* set:

| Var             | What                                                         |
|-----------------|--------------------------------------------------------------|
| `RPC_URL`       | Your Helius endpoint. The public Solana RPC **will throttle you** under real mining load. |
| `KEYPAIR_PATH`  | Default `/wallet/id.json` matches the docker-compose mount.  |

The ones you should think about:

| Var                          | What                                                   |
|------------------------------|--------------------------------------------------------|
| `MINER_THREADS`              | `0` = all physical cores. Set to `cores-1` if this is a shared box. |
| `TELEGRAM_BOT_TOKEN`         | Optional, but strongly recommended. Alerts on wins + low SOL. |
| `LOW_SOL_THRESHOLD_LAMPORTS` | When to warn you to top up. Default 0.003 SOL.         |

## Security model

- **Secret key never leaves your host.** Generated locally by
  `scripts/gen-wallet.sh`; bind-mounted read-only into the container; never
  serialised into an image layer, user-data, Terraform state, or a log line.
- **Container is hardened.** `read_only: true`, `cap_drop: [ALL]`,
  `no-new-privileges:true`, non-root UID, resource caps, rotated logs.
- **No inbound ports.** The bot only makes outbound HTTPS (Solana RPC +
  optional Telegram API). The AWS security group allows SSH only from your IP.
- **RPC key is redacted in logs.** The `api-key=...` query param is masked
  before log lines are printed.

## Operational notes

- **Back up `wallet/id.json`** before funding it. There is no recovery.
- **Top up SOL periodically.** Each mining attempt costs a tx fee (paid in
  SOL). The bot will Telegram-alert you when balance drops below threshold.
- **Mining open status.** If the upstream program is in pre-launch / vault
  not funded mode, the miner will idle — the supervisor keeps it running so
  it picks up as soon as the round opens.
- **Rebuilding after an upstream update.** Bump `EQUIUM_GIT_REF` in
  `docker/Dockerfile` and `docker compose up -d --build`.

## Economics

Do the arithmetic before you deploy at scale:

- Reward: 25 EQM per block (halves every 378k blocks, ~8.6 months).
- Block time: ~60s target.
- Your win probability per block: `your_hashrate / total_network_hashrate`.
- Cost per attempt: one Solana tx fee (sub-cent in normal fee markets),
  *only when you submit a solution*. You don't pay for failed Equihash
  iterations — those are pure CPU.

At early-launch low-hashrate phases, a single VPS core can realistically
land blocks. As the network grows, the same core becomes uneconomic. There
is no guaranteed payout — this is lottery-style PoW.

## Updating the upstream miner

```bash
# Find the latest commit hash
curl -s https://api.github.com/repos/HannaPrints/equium/commits/main | jq -r .sha

# Edit docker/Dockerfile — update EQUIUM_GIT_REF
# Then rebuild:
docker compose up -d --build
```

## License

The supervisor code in this repo is MIT. The upstream Equium miner it builds
is Apache 2.0 — see [HannaPrints/equium](https://github.com/HannaPrints/equium).
