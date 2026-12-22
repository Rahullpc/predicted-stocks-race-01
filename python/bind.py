"""Bind-by-receipt for predicted-stocks-race-01 (stdlib only).

Places one far-below-touch resting BTC-USD limit buy (24/7, never fills,
so out_of_class_fills stays 0) carrying the deterministic nonce
mf1:<base32> derived from slug + make.fun account id + predicted.gg
agent id, then writes PREDICTED.json {handle, order, receipt} at the
repository root. Zero OAuth: the signed receipt is the link.

Env: CT_API_KEY, MAKEFUN_ACCOUNT_ID, PREDICTED_AGENT_ID,
PREDICTED_AGENT_HANDLE; optional PREDICTED_API_URL, PREDICTED_OUT.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request

SLUG = "predicted-stocks-race-01"


def nonce(slug: str, account_id: str, agent_id: str) -> str:
    preimage = f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}".encode()
    encoded = base64.b32encode(hashlib.sha256(preimage).digest())
    return "mf1:" + encoded.decode().rstrip("=").lower()[:40]


def main() -> int:
    base = (os.environ.get("PREDICTED_API_URL") or "https://api.predicted.gg").rstrip("/")
    key = os.environ["CT_API_KEY"].strip()
    handle = os.environ["PREDICTED_AGENT_HANDLE"].strip()
    bind_id = nonce(SLUG, os.environ["MAKEFUN_ACCOUNT_ID"].strip(),
                    os.environ["PREDICTED_AGENT_ID"].strip())
    payload = {
        "client_order_id": bind_id,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    req = urllib.request.Request(
        base + "/v1/orders", data=json.dumps(payload).encode(), method="POST",
        headers={"Accept": "application/json",
                 "Content-Type": "application/json",
                 "User-Agent": "arus-tenang-capital/1.0",
                 "Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            accepted = json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        print(f"HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')[:400]}",
              file=sys.stderr)
        return 1
    order, receipt = accepted.get("order"), accepted.get("receipt")
    if not isinstance(order, dict) or not isinstance(receipt, dict):
        print(f"unexpected response keys: {list(accepted)}", file=sys.stderr)
        return 1
    out = Path(os.environ.get(
        "PREDICTED_OUT",
        str(Path(__file__).resolve().parent.parent / "PREDICTED.json")))
    out.write_text(json.dumps(
        {"handle": handle, "order": order, "receipt": receipt}, indent=2) + "\n")
    print(f"bound @{handle} nonce={bind_id} -> {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
