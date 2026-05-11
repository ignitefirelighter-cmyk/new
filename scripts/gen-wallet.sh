#!/usr/bin/env bash
# Generate a fresh Solana keypair at ./wallet/id.json.
#
# Uses a tiny Python stdlib-only script so you don't need the Solana CLI
# installed on the host. The output format is the 64-byte JSON array that
# `solana-keygen` produces — which is exactly what the Equium CLI miner
# expects via `--keypair`.
#
# SECURITY:
#   - This file IS your wallet. Losing it = losing the funds. There is no
#     recovery. Back it up to a password manager or offline storage before
#     you send any SOL to it.
#   - File mode is set to 600 (owner read/write only).
set -euo pipefail

OUT_DIR="${1:-./wallet}"
OUT_FILE="${OUT_DIR}/id.json"

if [[ -f "$OUT_FILE" ]]; then
  echo "Refusing to overwrite existing keypair at $OUT_FILE" >&2
  echo "Move or delete it first if you really want a new wallet." >&2
  exit 1
fi

mkdir -p "$OUT_DIR"

python3 - <<'PY' > "$OUT_FILE"
"""
Generate an ed25519 keypair in Solana CLI format: a JSON array of 64 bytes
where bytes [0:32] are the seed (secret scalar pre-image) and bytes [32:64]
are the public key. This matches what `solana-keygen new -o id.json` writes
and what the Equium CLI miner reads.
"""
import json
import os
import hashlib

# ---------- ed25519 from RFC 8032 (minimal, pure Python) ---------------------
# We only need the "secret bytes -> public key" direction. This avoids adding
# a cryptography dependency to the wallet-gen path (which should stay tiny
# and auditable). Signing itself is done by the Rust miner.
p = 2**255 - 19
d = -121665 * pow(121666, -1, p) % p
q = 2**252 + 27742317777372353535851937790883648493
B_Y = 4 * pow(5, -1, p) % p


def _recover_x(y: int, sign: int) -> int:
    xx = (y * y - 1) * pow(d * y * y + 1, -1, p) % p
    x = pow(xx, (p + 3) // 8, p)
    if (x * x - xx) % p != 0:
        x = x * pow(2, (p - 1) // 4, p) % p
    if x % 2 != sign:
        x = p - x
    return x


B = (_recover_x(B_Y, 0), B_Y, 1, (_recover_x(B_Y, 0) * B_Y) % p)


def _point_add(P, Q):
    x1, y1, z1, t1 = P
    x2, y2, z2, t2 = Q
    A = (y1 - x1) * (y2 - x2) % p
    B_ = (y1 + x1) * (y2 + x2) % p
    C = t1 * 2 * d * t2 % p
    D = z1 * 2 * z2 % p
    E, F, G, H = B_ - A, D - C, D + C, B_ + A
    return (E * F % p, G * H % p, F * G % p, E * H % p)


def _scalar_mult(k: int, P):
    Q = (0, 1, 1, 0)
    while k > 0:
        if k & 1:
            Q = _point_add(Q, P)
        P = _point_add(P, P)
        k >>= 1
    return Q


def _encode_point(P) -> bytes:
    x, y, z, _ = P
    zi = pow(z, -1, p)
    x = x * zi % p
    y = y * zi % p
    out = bytearray(y.to_bytes(32, "little"))
    if x & 1:
        out[31] |= 0x80
    return bytes(out)


def pubkey_from_seed(seed: bytes) -> bytes:
    h = bytearray(hashlib.sha512(seed).digest()[:32])
    h[0] &= 0xF8
    h[31] &= 0x7F
    h[31] |= 0x40
    s = int.from_bytes(h, "little")
    return _encode_point(_scalar_mult(s, B))


# ---------- generate and emit ------------------------------------------------
seed = os.urandom(32)
pub = pubkey_from_seed(seed)
print(json.dumps(list(seed) + list(pub)))
PY

chmod 600 "$OUT_FILE"

# Extract the pubkey (base58) for display. We re-use the same logic as the
# Python runner via a tiny inline snippet.
PUBKEY="$(python3 - <<PY
import json, sys
raw = json.load(open("$OUT_FILE"))
pub = bytes(raw[32:])
ALPH = b"123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
n = int.from_bytes(pub, "big")
out = bytearray()
while n > 0:
    n, r = divmod(n, 58)
    out.append(ALPH[r])
for b in pub:
    if b == 0: out.append(ALPH[0])
    else: break
print(out[::-1].decode())
PY
)"

cat <<EOF

--------------------------------------------------------------------
  Wallet generated: $OUT_FILE  (mode 600)
  Public address:   $PUBKEY

  FUND THIS ADDRESS with a small amount of SOL (0.01 SOL is enough
  for several hours of mining) before starting the bot.

  BACK UP $OUT_FILE NOW. If you lose it, the funds are gone.
  There is no recovery, no password reset, no support line.
--------------------------------------------------------------------
EOF
