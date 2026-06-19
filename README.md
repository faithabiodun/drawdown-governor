# Drawdown Governor

Autonomous BSC trading agent for the BNB Hack "Autonomous Trading Agents" track.
Built around one idea: **most entries get disqualified, not out-traded.** In a
one-week live window with a 30% drawdown disqualification gate, the prize goes to
whoever survives *and* posts a decent number. So the risk engine is the product;
the signal only needs to be net positive after costs.

## Layers (evaluated every cycle, in order)

1. **Signal** — cross-sectional momentum + trend filter + Fear & Greed switch.
   Decides direction and which tokens. (`agent/signal.py`)
2. **Vol target** — constant portfolio risk regardless of which token is held.
   (`agent/risk.py`)
3. **Drawdown governor** — scales everything by remaining loss budget. Aggressive
   while the buffer is full, convex taper, flat (kill switch) at the soft cap.
   (`agent/risk.py`)

```
weight = direction * vol_target_fraction * governor_k * conviction
```

Soft cap `D_soft = 0.22` trips the kill switch and a 6h cooldown. Hard gate
`D_hard = 0.30` is the contest disqualification line and is never approached.

## Layout

| Path | Role |
|------|------|
| `config.yaml` | the only control surface |
| `agent/risk.py` | EWMA vol, vol target, governor, stops, kill switch (pure, tested) |
| `agent/signal.py` | momentum, trend filter, fear-greed switch (pure, tested) |
| `agent/state.py` | SQLite: HWM, entries, trade count, telemetry (survives restarts) |
| `agent/data.py` | CMC MCP client (streamable-HTTP, `cryptoQuotesLatest`/`cryptoOhlcvHistorical`/`fearAndGreedLatest`) + mock |
| `agent/execution.py` | Trust Wallet Agent Kit CLI wrappers (`twak swap … --chain bsc --json`) + paper mode |
| `agent/registry.py` | BNB AI Agent SDK ERC-8004 on-chain registration (`bnbagent`) |
| `agent/loop.py` | scheduler + 30-min decision cycle orchestration |
| `dashboard/` | read-only FastAPI monitor (also the demo) |
| `scripts/dry_run.py` | 48h dry run, execution mocked |
| `scripts/inject_drawdown.py` | force ~22% DD, verify kill switch + cooldown |

## Quick start

```bash
python -m venv .venv && . .venv/Scripts/activate   # Windows; use bin/activate on *nix
pip install -r requirements.txt
npm i -g @trustwallet/cli                           # the TWAK CLI (separate from pip)
cp .env.example .env                                # then fill in keys (gitignored)

pytest -q                                          # prove the risk + signal engine (17 tests)
python -m scripts.dry_run --mock --cycles 96       # 48h paper run, asserts no path to 30%
python -m scripts.inject_drawdown --mock           # kill switch + cooldown test

uvicorn dashboard.server:app --host 0.0.0.0 --port 8080   # live monitor
```

## What is real vs. what still needs your inputs

**Built and wired against the live APIs:**

- `agent/data.py` — CMC MCP over streamable-HTTP via the `mcp` SDK, `X-CMC-MCP-API-KEY`
  auth, config-driven tool names. Returns come from the quotes call; OHLCV is pulled
  only for a ranked candidate pool (`cmc.candidate_pool`) to conserve API credits.
- `agent/execution.py` — `twak` CLI wrappers with `--chain bsc --json`; amounts in
  FROM units; password via env/keychain, never the command line.
- `agent/registry.py` — `bnbagent` ERC-8004 registration; secrets from env.

**Tested offline, deterministic:** risk engine, signal math, SQLite state, the loop,
dashboard, and scripts — all runnable via `--mock` (synthetic data + paper portfolio),
no network or keys.

**Your inputs before going live (none are code — they're config/secrets/verification):**

1. Fill `config.yaml` `universe:` with the **real 149 tokens** (current list is marked
   placeholders) and set the enforced `min_trade_count`.
2. Put real keys in `.env` (`CMC_MCP_API_KEY`, `PRIVATE_KEY`, `WALLET_PASSWORD`,
   `TWAK_WALLET_PASSWORD`).
3. Run `python -m scripts.check_cmc` once with the live key — it confirms the CMC tool
   names and JSON field paths and tells you if any `_parse_*` in `data.py` needs a tweak.
   Field shapes are marked `VERIFY-WITH-KEY` in the source.
4. Configure TWAK agent-wallet rule limits (per-asset cap, allowed token list, per-trade
   ceiling) in the TWAK dashboard.
5. Confirm whether the contest registers via the standard ERC-8004 registry the SDK
   targets or the custom contract `0x212c…aed5` (marked `VERIFY-WITH-DOCS` in
   `registry.py`), then run `python -m agent.registry` and verify on bsctrace.

## Pre-window checklist

See section 11 of the design doc. The load-bearing items: register the agent wallet
to `0x212c61b9b72c95d95bf29cf032f5e5635629aed5` and verify on bsctrace **before
June 22** (late registration is rejected); run the 48h dry run; test the kill switch;
test state recovery (kill mid-run, confirm HWM + positions rebuild).

> This agent signs and submits real trades in live mode. It is configured once and
> left to run headless. Tune `sigma_target`, `p`, `D_soft`, and `N` on the dry run.
> Do not touch the kill switch.
