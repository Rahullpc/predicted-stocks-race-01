"""Arus Tenang Capital — live US equities paper bot for predicted-stocks-race-01.

Runs on the entrant's own machine against https://api.predicted.gg
(paper only: each agent starts with $100,000 paper USD, no real money).
Standard library only.

Strategy, tuned for annualized MPPM(gamma=10) over NYSE trading-day splits:
gamma=10 punishes variance and left-tail drawdown far more than it rewards
a big day, so this bot deliberately trades like the winners of our earlier
BTC races (one steady trend position, almost no churn) instead of a lottery.

- Basket of six deep-liquidity names (SPY, QQQ, MSFT, AAPL, JPM, XOM),
  target weights summing to 60% of equity; 40% stays in cash as ballast.
- Two tranches: half the target at 09:40 ET (after the opening noise),
  the other half at 11:30 ET only if the day trend and our own PnL agree.
  A clearly red tape (SPY < -0.3% on the day) halves tranche 1 and
  cancels tranche 2 — cash par (MPPM = 0) beats a forced loss.
- Hard risk rails: per-name stop -1.0% from average entry, portfolio stop
  at -0.6% equity (flatten everything), profit lock once equity is +0.5%
  (flatten if it falls back to +0.25%).
- Flat by 15:50 ET: the race window ends 2026-12-23T03:44Z, before the
  next NYSE open, so overnight gap variance can only hurt the score.
- Every order is tagged client_order_id "mf1.<commit8>.<n>" with a
  persisted monotonic counter; fills: 6 buys + 6 buys + 6 sells = 18
  (>= 10 required) even when tranche 2 is skipped (12 fills).

predicted.gg serves no quotes, so prices come from the public Yahoo
Finance chart endpoint (1-minute bars). If the feed is unreachable the
bot still trades on schedule using position mark prices for the rails —
execution itself is a market order filled by the venue.

Environment (never commit keys):
  CT_API_KEY     API key of the bound predicted.gg agent (required)
  RACE_COMMIT8   first 8 hex chars of the submitted commit SHA (required)
  PREDICTED_API_URL / CT_API_URL   API base (default https://api.predicted.gg)
  BOT_STATE      state file path (default ./bot-state.json next to CWD)
  BOT_DATE       race date YYYY-MM-DD in America/New_York (default 2026-12-22)
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.request

# --- strategy constants -------------------------------------------------
BASKET = {  # symbol -> target weight of equity (sums to 0.60)
    "SPY": 0.18,
    "QQQ": 0.12,
    "MSFT": 0.08,
    "AAPL": 0.08,
    "JPM": 0.07,
    "XOM": 0.07,
}
TRANCHE1_ET = (9, 40)     # first half of target
TRANCHE2_ET = (11, 30)    # second half, conditional
FLATTEN_ET = (15, 50)     # flat before the close
RED_TAPE_PCT = -0.003     # SPY day change below this = defensive
NAME_STOP = -0.010        # per-name stop from average entry
PORT_STOP = -0.006        # portfolio equity stop
PROFIT_ARM = 0.005        # arm profit lock at +0.5%
PROFIT_LOCK = 0.0025      # flatten if it falls back to +0.25%
POLL_SEC = 60


def log(msg: str) -> None:
    print(f"[{datetime.now(timezone.utc).isoformat()}] {msg}", flush=True)


class Venue:
    def __init__(self, base: str, api_key: str) -> None:
        self.base = base.rstrip("/")
        self.key = api_key

    def call(self, method: str, path: str, payload: dict | None = None) -> dict:
        data = None if payload is None else json.dumps(payload).encode()
        req = urllib.request.Request(
            self.base + path, data=data, method=method,
            headers={"Accept": "application/json",
                     "Content-Type": "application/json",
                     "User-Agent": "arus-tenang-capital/1.0",
                     "Authorization": f"Bearer {self.key}"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            raise RuntimeError(f"HTTP {exc.code} {path}: {body[:300]}") from exc

    def account(self) -> dict:
        return self.call("GET", "/v1/account")

    def positions(self) -> dict[str, dict]:
        doc = self.call("GET", "/v1/positions")
        return {str(p["symbol"]): p for p in doc.get("items", [])}

    def order(self, payload: dict) -> dict:
        return self.call("POST", "/v1/orders", payload)


def yahoo_quote(symbol: str) -> tuple[float, float] | None:
    """(last price, day change fraction) from Yahoo 1m chart, or None."""
    url = (f"https://query2.finance.yahoo.com/v8/finance/chart/{symbol}"
           "?interval=1m&range=1d")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            doc = json.loads(resp.read().decode())
        meta = doc["chart"]["result"][0]["meta"]
        price = float(meta["regularMarketPrice"])
        prev = float(meta.get("chartPreviousClose") or meta.get("previousClose") or 0)
        change = (price / prev - 1.0) if prev > 0 else 0.0
        return price, change
    except Exception as exc:  # feed is advisory only
        log(f"price feed {symbol} unavailable: {exc}")
        return None


class Bot:
    def __init__(self) -> None:
        self.key = os.environ["CT_API_KEY"].strip()
        self.commit8 = os.environ["RACE_COMMIT8"].strip().lower()
        if not re.fullmatch(r"[0-9a-f]{8}", self.commit8):
            raise SystemExit("RACE_COMMIT8 must be 8 hex chars")
        base = (os.environ.get("PREDICTED_API_URL") or
                os.environ.get("CT_API_URL") or "https://api.predicted.gg")
        self.venue = Venue(base, self.key)
        self.state_path = Path(os.environ.get("BOT_STATE", "bot-state.json"))
        self.race_date = os.environ.get("BOT_DATE", "2026-12-22")
        self.state = self._load_state()

    # ET is UTC-5 in December (EST); race date fixed, no DST edge.
    def et_now(self) -> datetime:
        return datetime.now(timezone.utc) - timedelta(hours=5)

    def et_at(self, hm: tuple[int, int]) -> datetime:
        y, m, d = (int(x) for x in self.race_date.split("-"))
        return datetime(y, m, d, hm[0], hm[1])

    def _load_state(self) -> dict:
        if self.state_path.is_file():
            return json.loads(self.state_path.read_text())
        return {"seq": 0, "tranche1": False, "tranche2": False,
                "flat": False, "start_equity": None, "profit_armed": False}

    def save(self) -> None:
        self.state_path.write_text(json.dumps(self.state, indent=1))

    def next_id(self) -> str:
        self.state["seq"] += 1
        self.save()
        return f"mf1.{self.commit8}.{self.state['seq']}"

    def buy_notional(self, symbol: str, notional: float) -> None:
        if notional < 100:
            return
        cid = self.next_id()
        accepted = self.venue.order({
            "client_order_id": cid, "symbol": symbol,
            "asset_class": "stock", "side": "buy", "type": "market",
            "notional": f"{notional:.2f}", "time_in_force": "day"})
        status = (accepted.get("order") or {}).get("status", "accepted")
        log(f"BUY ${notional:,.2f} {symbol} id={cid} status={status}")

    def sell_all(self, symbol: str, qty: float) -> None:
        if qty <= 0:
            return
        cid = self.next_id()
        accepted = self.venue.order({
            "client_order_id": cid, "symbol": symbol,
            "asset_class": "stock", "side": "sell", "type": "market",
            "qty": f"{qty:.6f}", "time_in_force": "day"})
        status = (accepted.get("order") or {}).get("status", "accepted")
        log(f"SELL {qty:.6f} {symbol} id={cid} status={status}")

    def equity(self) -> float:
        acct = self.venue.account()
        eq = float(acct.get("equity") or 0)
        if self.state["start_equity"] is None and eq > 0:
            self.state["start_equity"] = eq
            self.save()
            log(f"start equity ${eq:,.2f} cash={acct.get('cash')}")
        return eq

    def tranche(self, fraction: float, label: str) -> None:
        eq = self.equity()
        positions = self.venue.positions()
        for symbol, weight in BASKET.items():
            target = eq * weight * fraction
            held = positions.get(symbol, {})
            held_value = float(held.get("qty") or 0) * float(held.get("mark_price") or 0)
            delta = target - held_value
            if delta > 100:
                self.buy_notional(symbol, delta)
        log(f"{label} done (fraction={fraction})")

    def flatten(self, reason: str) -> None:
        positions = self.venue.positions()
        for symbol, pos in positions.items():
            qty = float(pos.get("qty") or 0)
            if qty > 0:
                self.sell_all(symbol, qty)
        self.state["flat"] = True
        self.save()
        log(f"flattened: {reason}; equity ${self.equity():,.2f}")

    def rails(self) -> bool:
        """Risk rails; returns True if the book was flattened."""
        eq = self.equity()
        start = self.state["start_equity"] or eq
        pnl = eq / start - 1.0
        if pnl >= PROFIT_ARM:
            self.state["profit_armed"] = True
            self.save()
        if pnl <= PORT_STOP:
            self.flatten(f"portfolio stop pnl={pnl:.4%}")
            return True
        if self.state["profit_armed"] and pnl <= PROFIT_LOCK:
            self.flatten(f"profit lock pnl={pnl:.4%}")
            return True
        for symbol, pos in self.venue.positions().items():
            qty = float(pos.get("qty") or 0)
            avg = float(pos.get("avg_entry_price") or pos.get("average_price") or 0)
            mark = float(pos.get("mark_price") or 0)
            if qty > 0 and avg > 0 and mark > 0 and mark / avg - 1.0 <= NAME_STOP:
                log(f"name stop {symbol} {mark / avg - 1.0:.4%}")
                self.sell_all(symbol, qty)
        return False

    def run(self) -> int:
        log(f"Arus Tenang bot start commit8={self.commit8} race={self.race_date} "
            f"state={self.state}")
        while True:
            now = self.et_now().replace(tzinfo=None)
            try:
                if self.state["flat"]:
                    log("already flat; done")
                    return 0
                if now >= self.et_at(FLATTEN_ET):
                    if not self.state["tranche1"]:
                        log("missed session entirely; nothing to flatten")
                        return 0
                    self.flatten("scheduled 15:50 ET flatten")
                    return 0
                if not self.state["tranche1"] and now >= self.et_at(TRANCHE1_ET):
                    quote = yahoo_quote("SPY")
                    change = quote[1] if quote else 0.0
                    fraction = 0.25 if change < RED_TAPE_PCT else 0.5
                    log(f"tranche1 SPY day={change:.4%} fraction={fraction}")
                    self.tranche(fraction, "tranche1")
                    self.state["tranche1"] = True
                    self.state["defensive"] = fraction < 0.5
                    self.save()
                elif (self.state["tranche1"] and not self.state["tranche2"]
                      and now >= self.et_at(TRANCHE2_ET)):
                    eq = self.equity()
                    start = self.state["start_equity"] or eq
                    pnl = eq / start - 1.0
                    quote = yahoo_quote("SPY")
                    change = quote[1] if quote else 0.0
                    if self.state.get("defensive") or pnl < -0.0015 or change < RED_TAPE_PCT:
                        log(f"tranche2 skipped pnl={pnl:.4%} SPY day={change:.4%}")
                    else:
                        log(f"tranche2 pnl={pnl:.4%} SPY day={change:.4%}")
                        self.tranche(1.0, "tranche2")
                    self.state["tranche2"] = True
                    self.save()
                elif self.state["tranche1"]:
                    if self.rails():
                        return 0
                    eq = self.equity()
                    start = self.state["start_equity"] or eq
                    log(f"monitor equity=${eq:,.2f} pnl={eq / start - 1.0:.4%}")
            except Exception as exc:
                log(f"cycle error: {exc}")
            time.sleep(POLL_SEC)


if __name__ == "__main__":
    sys.exit(Bot().run())
