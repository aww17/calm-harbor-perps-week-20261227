"""Calm Harbor Perps — live bot for make.fun predicted-perps-week-01.

Paper trading on predicted.gg (https://api.predicted.gg), crypto
perpetuals only: BTC/ETH/SOL as ``<BASE>-PERP.HYPERLIQUID`` with
``asset_class: "crypto"``. Long and short are both allowed; this bot
uses a tiny fraction of the 5x leverage cap and never risks a
liquidation (one liquidation scores the entry at the floor).

Scoring is MPPM(gamma=10) over daily splits, which punishes variance
hard, so exposure is deliberately small: roughly 0.7%-2.0% of equity
per symbol, gross exposure under ~6% of equity. Direction comes from
an hourly EMA trend read on Hyperliquid's public candle API, scaled
down when realised volatility is high. A scheduled six-hour
de-risk / re-risk phase steps every target between 100% and 72% of
itself, which guarantees regular tagged fills (>= 10 over the week)
without chasing noise. In the last two hours before the deadline the
bot flattens, so the final partial split carries no market variance.

Environment (never commit keys):
  CT_API_KEY     predicted.gg agent key
  RACE_COMMIT8   first 8 hex chars of the submitted commit SHA
  RACE_DEADLINE  ISO UTC stop time (default 2027-01-02T23:48:00Z)
  POLL_SEC       seconds between cycles (default 300)
  STATE_PATH     state file path (default ./perps-bot-state.json)
  ONCE=1         run a single cycle and exit

Every race order is a market order tagged ``mf1.<commit8>.<n>``.
A refused order (e.g. a volume cap) is retried at half size with a
fresh tag, up to four halvings.
"""

from __future__ import annotations

import gzip
import http.client
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

API = os.environ.get("CT_API_URL", "https://api.predicted.gg").rstrip("/")
HL = "https://api.hyperliquid.xyz/info"
COINS = ["BTC", "ETH", "SOL"]
DEADLINE = os.environ.get("RACE_DEADLINE", "2027-01-02T23:48:00Z")
POLL_SEC = max(60, int(os.environ.get("POLL_SEC", "300")))
STATE_PATH = os.environ.get("STATE_PATH", "./perps-bot-state.json")
UA = "calm-harbor-perps-week"

MIN_FRAC = 0.007    # smallest live target per symbol (0.7% of equity)
MAX_FRAC = 0.020    # largest target per symbol (2.0% of equity)
BASE_FRAC = 0.016   # centre size before trend/vol scaling
DEADBAND_FRAC = 0.0012  # ignore deltas under 0.12% of equity (~$120)
PHASE_HOURS = 6
PHASE_LOW = 0.72    # de-risk phase target multiplier
FLATTEN_BEFORE = timedelta(hours=2)


def log(msg: str) -> None:
    print(f"[{datetime.now(timezone.utc).isoformat()}] {msg}", flush=True)


def http_json(url: str, payload=None, key: str | None = None):
    data = None if payload is None else json.dumps(payload).encode()
    headers = {"Accept": "application/json", "User-Agent": UA,
               "Accept-Encoding": "gzip"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if key:
        headers["Authorization"] = f"Bearer {key}"
    # The egress proxy truncates urllib responses (IncompleteRead) often
    # enough to kill whole cycles; curl rides the same proxy reliably.
    # Prefer curl, fall back to urllib. Retrying an order POST is safe:
    # the same client_order_id replays instead of double-filling.
    last_exc: Exception | None = None
    for attempt in range(6):
        try:
            if shutil.which("curl"):
                cmd = ["curl", "-sS", "--http1.1", "--max-time", "30",
                       "-H", "Accept: application/json",
                       "-H", f"User-Agent: {UA}"]
                if data is not None:
                    cmd += ["-H", "Content-Type: application/json",
                            "--data-binary", data.decode()]
                if key:
                    cmd += ["-H", f"Authorization: Bearer {key}"]
                cmd.append(url)
                proc = subprocess.run(cmd, capture_output=True, text=True,
                                      timeout=40)
                if proc.returncode != 0:
                    raise ConnectionError(
                        f"curl rc={proc.returncode}: {proc.stderr[:200]}")
                return json.loads(proc.stdout)
            req = urllib.request.Request(
                url, data=data,
                headers={**headers, "Accept-Encoding": "identity",
                         "Connection": "close"},
                method="POST" if data is not None else "GET")
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            if exc.code != 429:
                raise
            last_exc = exc
            time.sleep(15 * (attempt + 1))
        except (urllib.error.URLError, ConnectionError, TimeoutError,
                http.client.HTTPException, json.JSONDecodeError,
                subprocess.TimeoutExpired) as exc:
            last_exc = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"request failed after retries: {last_exc!r}")


def parse_deadline() -> datetime:
    return datetime.strptime(DEADLINE, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc)


def load_state() -> dict:
    try:
        with open(STATE_PATH) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        # Seed the order counter from the clock so a restart can never
        # reuse a client_order_id the server already accepted.
        return {"seq": int(time.time()), "last_phase": None, "fills": 0}


def save_state(state: dict) -> None:
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh, indent=2)
    os.replace(tmp, STATE_PATH)


def ema(values: list[float], span: int) -> float:
    alpha = 2.0 / (span + 1.0)
    acc = values[0]
    for v in values[1:]:
        acc = alpha * v + (1.0 - alpha) * acc
    return acc


def hourly_closes(coin: str, hours: int = 96) -> list[float]:
    now_ms = int(time.time() * 1000)
    payload = {"type": "candleSnapshot",
               "req": {"coin": coin, "interval": "1h",
                       "startTime": now_ms - hours * 3600_000,
                       "endTime": now_ms}}
    candles = http_json(HL, payload)
    closes = [float(c["c"]) for c in candles if float(c.get("c", 0)) > 0]
    return closes


def daily_vol(closes: list[float]) -> float:
    """Realised daily volatility from hourly log returns."""
    rets = [math.log(b / a) for a, b in zip(closes, closes[1:]) if a > 0]
    if len(rets) < 12:
        return 0.03
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return max(0.004, math.sqrt(var) * math.sqrt(24.0))


def target_frac(closes: list[float]) -> tuple[float, dict]:
    """Signed target exposure as a fraction of equity for one coin."""
    fast, slow = ema(closes, 12), ema(closes, 36)
    gap = (fast - slow) / slow if slow > 0 else 0.0
    vol = daily_vol(closes)
    # Trend strength in units of daily vol; tanh keeps it bounded.
    score = math.tanh(gap / max(vol, 0.01) * 1.6)
    vol_scale = min(1.25, max(0.45, 0.028 / vol))
    frac = BASE_FRAC * score * vol_scale
    if abs(frac) < MIN_FRAC:
        # Keep a minimum live position so the scheduled phase steps
        # always produce fills; direction follows the trend sign.
        frac = math.copysign(MIN_FRAC, score if score != 0 else 1.0)
    frac = max(-MAX_FRAC, min(MAX_FRAC, frac))
    return frac, {"gap": round(gap, 5), "vol": round(vol, 4),
                  "score": round(score, 3)}


class Bot:
    def __init__(self) -> None:
        self.key = os.environ["CT_API_KEY"]
        self.commit8 = os.environ["RACE_COMMIT8"].lower()
        if not re.fullmatch(r"[0-9a-f]{8}", self.commit8):
            raise SystemExit("RACE_COMMIT8 must be 8 hex characters")
        self.state = load_state()
        self.deadline = parse_deadline()

    def place(self, symbol: str, side: str, notional: float,
              equity: float) -> bool:
        """Send one tagged market order; halve on refusal (volume cap)."""
        amount = min(abs(notional), 0.25 * equity)  # one-order cap
        for _ in range(5):
            if amount < 25.0:
                return False
            self.state["seq"] += 1
            tag = f"mf1.{self.commit8}.{self.state['seq']}"
            body = {"client_order_id": tag, "symbol": symbol,
                    "asset_class": "crypto", "side": side,
                    "type": "market", "notional": f"{amount:.2f}",
                    "time_in_force": "gtc"}
            try:
                resp = http_json(API + "/v1/orders", body, key=self.key)
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode(errors="replace")[:200]
                log(f"{symbol} {side} ${amount:.0f} refused "
                    f"HTTP {exc.code} {detail}; halving")
                amount /= 2.0
                continue
            order = resp.get("order", {})
            self.state["fills"] = self.state.get("fills", 0) + 1
            log(f"{symbol} {side} ${amount:.2f} tag={tag} "
                f"order={order.get('id')} status={order.get('status')}")
            save_state(self.state)
            return True
        return False

    def cycle(self) -> None:
        now = datetime.now(timezone.utc)
        account = http_json(API + "/v1/account", key=self.key)
        equity = float(account.get("equity") or 0)
        if equity <= 0:
            log("equity unavailable; skipping cycle")
            return
        positions = {}
        for item in http_json(API + "/v1/positions",
                              key=self.key).get("items", []):
            positions[item["symbol"]] = float(item.get("qty") or 0)
        mids = http_json(HL, {"type": "allMids"})
        phase = int(now.timestamp()) // (PHASE_HOURS * 3600)
        phase_mult = 1.0 if phase % 2 == 0 else PHASE_LOW
        phase_changed = self.state.get("last_phase") != phase
        flatten = now >= self.deadline - FLATTEN_BEFORE
        log(f"cycle equity=${equity:.2f} phase={phase} "
            f"mult={phase_mult} flatten={flatten} "
            f"positions={ {k: round(v, 6) for k, v in positions.items()} }")
        for coin in COINS:
            symbol = f"{coin}-PERP.HYPERLIQUID"
            price = float(mids.get(coin) or 0)
            if price <= 0:
                log(f"{symbol} no price; skipped")
                continue
            if flatten:
                target_usd = 0.0
                info = {}
            else:
                closes = hourly_closes(coin)
                if len(closes) < 40:
                    log(f"{symbol} only {len(closes)} candles; skipped")
                    continue
                frac, info = target_frac(closes)
                target_usd = equity * frac * phase_mult
            current_usd = positions.get(symbol, 0.0) * price
            delta = target_usd - current_usd
            # Trade on a phase step, on flatten, or when the signal has
            # moved the target far from what we hold; otherwise sit
            # still and let funding/fees stay negligible.
            big_move = abs(delta) > max(0.0035 * equity,
                                        0.4 * abs(current_usd))
            if abs(delta) < DEADBAND_FRAC * equity:
                log(f"{symbol} hold cur=${current_usd:.0f} "
                    f"tgt=${target_usd:.0f} {info}")
                continue
            if not (phase_changed or flatten or big_move
                    or abs(current_usd) < 25.0):
                log(f"{symbol} wait cur=${current_usd:.0f} "
                    f"tgt=${target_usd:.0f} {info}")
                continue
            side = "buy" if delta > 0 else "sell"
            log(f"{symbol} cur=${current_usd:.0f} tgt=${target_usd:.0f} "
                f"delta=${delta:.0f} {info}")
            self.place(symbol, side, delta, equity)
        self.state["last_phase"] = phase
        save_state(self.state)

    def run(self) -> int:
        log(f"Calm Harbor Perps starting commit8={self.commit8} "
            f"deadline={self.deadline.isoformat()} poll={POLL_SEC}s")
        while datetime.now(timezone.utc) < self.deadline:
            try:
                self.cycle()
            except Exception as exc:  # keep the week-long bot alive
                log(f"cycle error: {exc!r}")
            if os.environ.get("ONCE") == "1":
                return 0
            remaining = (self.deadline
                         - datetime.now(timezone.utc)).total_seconds()
            time.sleep(max(5, min(POLL_SEC, remaining)))
        log("deadline reached; stopping")
        return 0


if __name__ == "__main__":
    sys.exit(Bot().run())
