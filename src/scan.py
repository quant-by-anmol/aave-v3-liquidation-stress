"""
Scan N recent Aave V3 borrowers, compute health factors and the ETH drop
each one could survive, and rank them by fragility.

    python src/scan.py --users 100
"""
from __future__ import annotations

import argparse
import json
import os

import pandas as pd

import aave
from health_factor import build_position, drop_to_liquidation, health_factor

OUT_DIR = os.path.join(os.path.dirname(__file__), "..", "data")


def build(users_wanted: int | None = 100,
          lookback_blocks: int = 40_000) -> tuple[pd.DataFrame, dict]:
    w3 = aave.connect()
    c = aave.contracts(w3)
    block = w3.eth.block_number - 5          # pin everything to one block
    print(f"[block] pinned at {block}")

    reserves = aave.get_reserves(w3, c, block)
    print(f"[reserves] {len(reserves)} listed, "
          f"{sum(r['is_eth'] for r in reserves)} ETH-correlated")

    totals = aave.protocol_totals(w3, c, reserves, block)
    print(f"[protocol] total debt outstanding ${totals['total_debt_usd']:,.0f}")

    # Over-fetch: many borrowers have repaid or hold no debt by the time we look.
    want = None if users_wanted is None else users_wanted * 3
    candidates = aave.recent_borrowers(w3, c, block, want=want,
                                       max_lookback=lookback_blocks)
    print(f"[users] {len(candidates):,} unique addresses from Borrow events")

    accounts = aave.fetch_accounts(w3, c, candidates, block)
    accounts = {u: a for u, a in accounts.items() if a["debt_usd"] > 1.0}
    if users_wanted is not None:
        accounts = dict(list(accounts.items())[:users_wanted])
    print(f"[users] {len(accounts):,} with open debt > $1")

    positions = aave.fetch_positions(w3, c, accounts, reserves, block)

    rows = []
    for u, a in accounts.items():
        pos = positions.get(u, [])
        if not pos:
            continue
        A, B, C, D, method = build_position(
            pos, a["hf_protocol"], a["liq_threshold_bps"] / aave.BPS)
        if C + D <= 0:
            continue
        d_liq = drop_to_liquidation(A, B, C, D)
        eth_collat = sum(p["collateral_usd"] for p in pos if p["is_eth"])
        rows.append({
            "user": u,
            "collateral_usd": a["collateral_usd"],
            "debt_usd": a["debt_usd"],
            "hf": a["hf_protocol"],
            "emode": a["emode"],
            "eth_collateral_usd": eth_collat,
            "eth_collateral_share": eth_collat / a["collateral_usd"] if a["collateral_usd"] else 0.0,
            "drop_to_liquidation": d_liq,
            "method": method,
            "hf_minus10": health_factor(A, B, C, D, 0.10),
            "hf_minus20": health_factor(A, B, C, D, 0.20),
            "hf_minus30": health_factor(A, B, C, D, 0.30),
            "A": A, "B": B, "C": C, "D": D,
        })

    df = pd.DataFrame(rows)
    # Fragile first: those liquidatable on the smallest ETH move.
    df = df.sort_values("drop_to_liquidation", na_position="last").reset_index(drop=True)

    os.makedirs(OUT_DIR, exist_ok=True)
    df.to_csv(os.path.join(OUT_DIR, "positions.csv"), index=False)
    meta = {"block": block, "total_protocol_debt_usd": totals["total_debt_usd"],
            "sample_debt_usd": float(df["debt_usd"].sum()), "n_users": len(df)}
    with open(os.path.join(OUT_DIR, "meta.json"), "w") as f:
        json.dump(meta, f, indent=2)
    return df, meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--users", type=int, default=100,
                    help="0 = every borrower found in the lookback window")
    ap.add_argument("--blocks", type=int, default=40_000,
                    help="how many blocks of Borrow history to scan")
    args = ap.parse_args()

    df, meta = build(args.users or None, args.blocks)
    pd.set_option("display.width", 200, "display.max_columns", 30)

    print(f"\n=== {len(df)} positions, ${df['debt_usd'].sum():,.0f} debt "
          f"({df['debt_usd'].sum()/meta['total_protocol_debt_usd']*100:.2f}% of protocol) ===")
    show = df[["user", "collateral_usd", "debt_usd", "hf", "emode",
               "eth_collateral_share", "drop_to_liquidation", "hf_minus20"]].head(20).copy()
    show["user"] = show["user"].str[:10] + "..."
    show["collateral_usd"] = show["collateral_usd"].map("${:,.0f}".format)
    show["debt_usd"] = show["debt_usd"].map("${:,.0f}".format)
    show["hf"] = show["hf"].map("{:.3f}".format)
    show["eth_collateral_share"] = (show["eth_collateral_share"] * 100).map("{:.0f}%".format)
    show["drop_to_liquidation"] = show["drop_to_liquidation"].map(
        lambda v: "already" if v == 0 else ("never" if pd.isna(v) else f"-{v*100:.1f}%"))
    show["hf_minus20"] = show["hf_minus20"].map(
        lambda v: "inf" if v == float("inf") else f"{v:.3f}")
    print("\n--- 20 most fragile (smallest ETH drop to liquidation) ---")
    print(show.to_string(index=False))
    print(f"\nsaved -> data/positions.csv")


if __name__ == "__main__":
    main()
