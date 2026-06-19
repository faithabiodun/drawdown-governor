"""One-shot live check of the CMC MCP wiring. Run once with a real key BEFORE the
window to confirm tool names and JSON field paths, then adjust agent/data.py if the
parsed shapes look wrong.

    CMC_MCP_API_KEY=... python -m scripts.check_cmc
"""
import yaml
from dotenv import load_dotenv

from agent.data import CmcClient


def main() -> None:
    load_dotenv()
    with open("config.yaml") as f:
        cfg = yaml.safe_load(f)
    cm = cfg["cmc"]
    # Probe with a tiny slice of the universe to keep credit usage low.
    sample = [s for s in cfg["universe"] if s != cfg["execution"]["stable"]][:3]
    cmc = CmcClient(eligible=sample, mock=False, url=cm["url"],
                    quote_unit=cm["quote_unit"], tools=cm["tools"])

    snap, fng = cmc.market_snapshot()
    print(f"Fear & Greed: {fng}")
    for sym, q in snap.items():
        print(f"  {sym}: price={q['price']}  24h={q['pct_24h']}%  7d={q['pct_7d']}%")

    hourly = cmc.hourly_for(sample[:1], count=48)
    for sym, closes in hourly.items():
        print(f"  {sym}: {len(closes)} hourly closes, last={closes[-1] if closes else None}")

    assert snap and all(q["price"] > 0 for q in snap.values()), "quotes look empty/zero — check parsing"
    assert 0 <= fng <= 100, "fear & greed out of range — check parsing"
    print("OK: CMC MCP wiring returns sane data.")


if __name__ == "__main__":
    main()
