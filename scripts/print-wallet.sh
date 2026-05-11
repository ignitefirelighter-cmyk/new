#!/usr/bin/env bash
# Print the public address of ./wallet/id.json so you know where to fund.
set -euo pipefail
FILE="${1:-./wallet/id.json}"
[[ -f "$FILE" ]] || { echo "No wallet at $FILE" >&2; exit 1; }
python3 - "$FILE" <<'PY'
import json, sys
raw = json.load(open(sys.argv[1]))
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
