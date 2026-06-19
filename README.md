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
| `agent/data.py` | CMC AI Agent Hub (MCP) client — **stub + mock**, wire to live docs |
| `agent/execution.py` | Trust Wallet Agent Kit wrappers — **stub + paper mode**, wire to live docs |
| `agent/registry.py` | BNB AI Agent SDK on-chain registration — **stub**, wire to live docs |
| `agent/loop.py` | scheduler + 30-min decision cycle orchestration |
| `dashboard/` | read-only FastAPI monitor (also the demo) |
| `scripts/dry_run.py` | 48h dry run, execution mocked |
| `scripts/inject_drawdown.py` | force ~22% DD, verify kill switch + cooldown |

## Quick start

```bash
python -m venv .venv && . .venv/Scripts/activate   # Windows; use bin/activate on *nix
pip install -r requirements.txt

pytest -q                                          # prove the risk engine
python -m scripts.dry_run --mock --cycles 96       # 48h paper run, asserts no path to 30%
python -m scripts.inject_drawdown --mock           # kill switch + cooldown test

uvicorn dashboard.server:app --host 0.0.0.0 --port 8080   # live monitor
```

## What is real vs. what needs wiring

**Real and tested now (offline, deterministic):** the risk engine, the signal math,
SQLite state, the orchestration loop, the dashboard, and both scripts — all runnable
via `--mock` with synthetic data and a paper portfolio.

**Stubbed, must be wired against live docs before the window** (each raises
`NotImplementedError` outside mock mode, with a pointer to what to confirm):

- `agent/data.py` — CMC MCP tool names + auth.
- `agent/execution.py` — exact `twak` CLI flags / SDK calls; agent-wallet mode.
- `agent/registry.py` — BNB AI Agent SDK registration call + ABI.

Also fill in the real 149-token `universe:` list and the enforced `min_trade_count`
in `config.yaml`.

## Pre-window checklist

See section 11 of the design doc. The load-bearing items: register the agent wallet
to `0x212c61b9b72c95d95bf29cf032f5e5635629aed5` and verify on bsctrace **before
June 22** (late registration is rejected); run the 48h dry run; test the kill switch;
test state recovery (kill mid-run, confirm HWM + positions rebuild).

> This agent signs and submits real trades in live mode. It is configured once and
> left to run headless. Tune `sigma_target`, `p`, `D_soft`, and `N` on the dry run.
> Do not touch the kill switch.
