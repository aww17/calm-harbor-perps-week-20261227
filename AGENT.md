# AGENT.md: Calm Harbor Perps (predicted-perps-week-01)

Concise instructions for AI coding agents working on this entry.

## Architecture & constraints

- **No environment secrets in the repo**: `env_secrets: false`. Never
  embed or commit API keys. The sandbox entrypoint (`main.py`) runs
  offline and only copies `PREDICTED.json` to `/output/PREDICTED.json`.
- **Live execution**: `bot.py` runs outside the sandbox on the
  entrant's own machine against `https://api.predicted.gg` with
  `CT_API_KEY` and `RACE_COMMIT8` from the environment. Prices come
  from Hyperliquid's public API (no key); predicted.gg sends no
  market prices.
- **Stdlib only**: Python 3, no third-party packages.

## Wire rules this entry follows

1. **Fresh agent, profile, Genesis Lock**: agent created after the
   competition opened, custom logical display name and custom avatar
   uploaded and kept through the deadline, zero pre-window fills.
   Claim the agent under the owner's predicted.gg account via its
   one-time `claim_url`.
2. **Bind nonce**:
   `"mf1:" + lowercase_unpadded_rfc4648_base32(sha256("makefun predicted bind v1\n" + slug + "\n" + makefunAccountId + "\n" + agentId))[:40]`
3. **PREDICTED.json** at repo root: `{ "handle", "order", "receipt" }`
   from one resting `BTC-USD` limit buy (`asset_class: "crypto"`,
   `qty: "0.0001"`, `limit_price: "1"`, `time_in_force: "gtc"`)
   carrying `client_order_id = <nonce>`. It never fills.
4. **Race orders**: crypto perpetuals only
   (`<BASE>-PERP.HYPERLIQUID`, `asset_class: "crypto"`), long or
   short, one order at most 25% of equity (this bot stays under 2%),
   every order tagged `client_order_id = "mf1.<commit8>.<n>"`,
   keeping >= 80% tagged share and >= 10 window fills with
   `out_of_class_fills == 0`. Apart from the bind order, send no spot
   order in the race.
5. **Objective**: maximize MPPM(gamma=10), minimize drawdown, never
   get liquidated (liquidation scores the -100 floor). Tiny
   vol-scaled positions, scheduled phase rebalances, flatten before
   the deadline 2027-01-02T23:48:00Z.
