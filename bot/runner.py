"""
Equium mining bot — supervisor process.

Responsibilities:
  1. Load config from env vars.
  2. Spawn the upstream `equium-miner` binary with the right flags.
  3. Stream its stdout/stderr to our log, detect block wins, and count them.
  4. Periodically poll the chain for SOL + EQM balances via JSON-RPC.
  5. Send Telegram notifications on (a) block wins, (b) low SOL, (c) crashes.
  6. Auto-restart the miner with exponential backoff on unexpected exits.

The actual Equihash solving, signing, and tx submission is done by the
upstream Rust binary — we are just the babysitter / notifier / metrics
layer around it.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import signal
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

EQM_MINT = os.environ.get("EQM_MINT", "1MhvZzEe8gQ8Rb9CrT3Dn26Gkn9QRErzLMGkkTwveqm")

LAMPORTS_PER_SOL = 1_000_000_000


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        logging.warning("Invalid int for %s=%r, using default %d", name, raw, default)
        return default


@dataclass
class Config:
    rpc_url: str
    keypair_path: str
    miner_threads: int
    max_blocks: int
    cu_limit: int
    telegram_token: str
    telegram_chat_id: str
    low_sol_threshold: int
    poll_interval: int

    @classmethod
    def from_env(cls) -> "Config":
        rpc = os.environ.get("RPC_URL", "").strip()
        if not rpc or "REPLACE_ME" in rpc:
            raise SystemExit(
                "RPC_URL is not configured. Set it in .env (see .env.example). "
                "Use a Helius key — the public endpoint will throttle you."
            )
        kp = os.environ.get("KEYPAIR_PATH", "/wallet/id.json")
        if not Path(kp).is_file():
            raise SystemExit(
                f"Keypair file not found at {kp}. Generate one with "
                "`./scripts/gen-wallet.sh` before starting."
            )
        return cls(
            rpc_url=rpc,
            keypair_path=kp,
            miner_threads=_env_int("MINER_THREADS", 0),
            max_blocks=_env_int("MAX_BLOCKS", 0),
            cu_limit=_env_int("CU_LIMIT", 1_400_000),
            telegram_token=os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(),
            telegram_chat_id=os.environ.get("TELEGRAM_CHAT_ID", "").strip(),
            low_sol_threshold=_env_int("LOW_SOL_THRESHOLD_LAMPORTS", 3_000_000),
            poll_interval=_env_int("POLL_INTERVAL_SECONDS", 300),
        )


# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------


class Notifier:
    """Tiny Telegram sender. No-op if not configured."""

    def __init__(self, token: str, chat_id: str, client: httpx.AsyncClient) -> None:
        self.enabled = bool(token and chat_id)
        self.token = token
        self.chat_id = chat_id
        self.client = client

    async def send(self, text: str) -> None:
        if not self.enabled:
            return
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        try:
            r = await self.client.post(
                url,
                json={
                    "chat_id": self.chat_id,
                    "text": text,
                    "parse_mode": "Markdown",
                    "disable_web_page_preview": True,
                },
                timeout=10.0,
            )
            if r.status_code >= 400:
                logging.warning("Telegram send failed: %s %s", r.status_code, r.text[:200])
        except Exception as exc:  # noqa: BLE001
            logging.warning("Telegram send error: %s", exc)


# ---------------------------------------------------------------------------
# Solana RPC (just the 3 calls we need — no dependency on solana-py)
# ---------------------------------------------------------------------------


class SolanaRpc:
    def __init__(self, url: str, client: httpx.AsyncClient) -> None:
        self.url = url
        self.client = client

    async def _call(self, method: str, params: list) -> dict:
        r = await self.client.post(
            self.url,
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            timeout=15.0,
        )
        r.raise_for_status()
        data = r.json()
        if "error" in data:
            raise RuntimeError(f"RPC error {method}: {data['error']}")
        return data["result"]

    async def get_sol_balance(self, pubkey: str) -> int:
        """Return lamports. 1 SOL = 1_000_000_000 lamports."""
        res = await self._call("getBalance", [pubkey])
        return int(res["value"])

    async def get_spl_balance(self, owner: str, mint: str) -> float:
        """Return token balance in UI units (not raw base units)."""
        res = await self._call(
            "getTokenAccountsByOwner",
            [owner, {"mint": mint}, {"encoding": "jsonParsed"}],
        )
        total = 0.0
        for acc in res.get("value", []):
            info = acc["account"]["data"]["parsed"]["info"]
            total += float(info["tokenAmount"]["uiAmountString"])
        return total


# ---------------------------------------------------------------------------
# Keypair helper — extract public key from a Solana CLI id.json
# ---------------------------------------------------------------------------


def pubkey_from_keypair(path: str) -> str:
    """Read a 64-byte Solana keypair (CLI id.json format) and return the
    base58-encoded public key (last 32 bytes)."""
    raw = json.loads(Path(path).read_text())
    if not isinstance(raw, list) or len(raw) != 64:
        raise ValueError(
            f"Keypair at {path} is not the 64-byte CLI format. "
            "Use scripts/gen-wallet.sh or `solana-keygen new -o id.json`."
        )
    pub_bytes = bytes(raw[32:])
    return _b58encode(pub_bytes)


_B58_ALPHABET = b"123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _b58encode(b: bytes) -> str:
    """Minimal base58 encoder so we don't need another dep."""
    n = int.from_bytes(b, "big")
    out = bytearray()
    while n > 0:
        n, rem = divmod(n, 58)
        out.append(_B58_ALPHABET[rem])
    # leading zero bytes -> leading '1's
    for byte in b:
        if byte == 0:
            out.append(_B58_ALPHABET[0])
        else:
            break
    return out[::-1].decode()


# ---------------------------------------------------------------------------
# Miner process supervisor
# ---------------------------------------------------------------------------


# Upstream miner log lines we care about. These regexes are defensive: if the
# upstream format changes we just stop counting wins but the process still runs.
WIN_PATTERNS = [
    re.compile(r"block\s+won", re.IGNORECASE),
    re.compile(r"reward.*25\s*eqm", re.IGNORECASE),
    re.compile(r"mine.*success", re.IGNORECASE),
]


@dataclass
class MinerStats:
    blocks_won: int = 0
    attempts: int = 0
    restarts: int = 0
    started_at: float = field(default_factory=time.time)


class MinerProcess:
    def __init__(self, cfg: Config, notifier: Notifier, stats: MinerStats) -> None:
        self.cfg = cfg
        self.notifier = notifier
        self.stats = stats
        self._proc: asyncio.subprocess.Process | None = None
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()
        if self._proc and self._proc.returncode is None:
            try:
                self._proc.send_signal(signal.SIGTERM)
            except ProcessLookupError:
                pass

    async def run_forever(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            rc = await self._run_once()
            if self._stop.is_set():
                return
            self.stats.restarts += 1
            msg = f"miner exited rc={rc}, restart #{self.stats.restarts} in {backoff:.0f}s"
            logging.warning(msg)
            await self.notifier.send(f"[equium-bot] {msg}")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=backoff)
                return
            except asyncio.TimeoutError:
                pass
            backoff = min(backoff * 2, 60.0)

    def _build_cmd(self) -> list[str]:
        cmd = [
            "equium-miner",
            "--rpc-url", self.cfg.rpc_url,
            "--keypair", self.cfg.keypair_path,
        ]
        if self.cfg.miner_threads > 0:
            cmd += ["--threads", str(self.cfg.miner_threads)]
        if self.cfg.max_blocks > 0:
            cmd += ["--max-blocks", str(self.cfg.max_blocks)]
        if self.cfg.cu_limit and self.cfg.cu_limit != 1_400_000:
            cmd += ["--cu-limit", str(self.cfg.cu_limit)]
        return cmd

    async def _run_once(self) -> int:
        cmd = self._build_cmd()
        # Redact the RPC URL (contains the Helius API key) in logs.
        safe = [re.sub(r"api-key=[^& ]+", "api-key=***", x) for x in cmd]
        logging.info("spawning: %s", " ".join(safe))

        self._proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        assert self._proc.stdout is not None
        async for raw in self._proc.stdout:
            line = raw.decode(errors="replace").rstrip()
            print(line, flush=True)
            await self._handle_line(line)
        return await self._proc.wait()

    async def _handle_line(self, line: str) -> None:
        if any(p.search(line) for p in WIN_PATTERNS):
            self.stats.blocks_won += 1
            await self.notifier.send(
                f"[equium-bot] *Block won!* total={self.stats.blocks_won} (+25 EQM)"
            )
        elif "attempt" in line.lower() or "nonce" in line.lower():
            self.stats.attempts += 1


# ---------------------------------------------------------------------------
# Balance monitor
# ---------------------------------------------------------------------------


async def balance_monitor(
    cfg: Config,
    rpc: SolanaRpc,
    notifier: Notifier,
    stats: MinerStats,
    pubkey: str,
    stop: asyncio.Event,
) -> None:
    low_sol_alerted = False
    while not stop.is_set():
        try:
            sol_lamports = await rpc.get_sol_balance(pubkey)
            eqm = await rpc.get_spl_balance(pubkey, EQM_MINT)
            uptime_h = (time.time() - stats.started_at) / 3600
            logging.info(
                "heartbeat: sol=%.6f eqm=%.2f wins=%d restarts=%d uptime=%.2fh",
                sol_lamports / LAMPORTS_PER_SOL,
                eqm,
                stats.blocks_won,
                stats.restarts,
                uptime_h,
            )
            if sol_lamports < cfg.low_sol_threshold and not low_sol_alerted:
                await notifier.send(
                    f"[equium-bot] *Low SOL* — balance={sol_lamports / LAMPORTS_PER_SOL:.6f} SOL. "
                    f"Fund `{pubkey}` or mining tx fees will start failing."
                )
                low_sol_alerted = True
            elif sol_lamports >= cfg.low_sol_threshold * 2:
                low_sol_alerted = False  # re-arm
        except Exception as exc:  # noqa: BLE001
            logging.warning("balance poll failed: %s", exc)
        try:
            await asyncio.wait_for(stop.wait(), timeout=cfg.poll_interval)
        except asyncio.TimeoutError:
            pass


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


async def amain() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stdout,
    )

    cfg = Config.from_env()
    pubkey = pubkey_from_keypair(cfg.keypair_path)
    logging.info("miner wallet: %s", pubkey)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)

    stats = MinerStats()
    async with httpx.AsyncClient() as client:
        notifier = Notifier(cfg.telegram_token, cfg.telegram_chat_id, client)
        rpc = SolanaRpc(cfg.rpc_url, client)

        await notifier.send(
            f"[equium-bot] starting. wallet=`{pubkey}` threads="
            f"{cfg.miner_threads or 'auto'}"
        )

        miner = MinerProcess(cfg, notifier, stats)
        monitor_task = asyncio.create_task(
            balance_monitor(cfg, rpc, notifier, stats, pubkey, stop)
        )
        miner_task = asyncio.create_task(miner.run_forever())

        await stop.wait()
        logging.info("shutdown requested")
        miner.stop()
        for t in (miner_task, monitor_task):
            t.cancel()
        await asyncio.gather(miner_task, monitor_task, return_exceptions=True)

        await notifier.send(
            f"[equium-bot] stopped. wins={stats.blocks_won} restarts={stats.restarts}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(amain()))
