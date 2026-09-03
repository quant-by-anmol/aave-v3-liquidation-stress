"""
Pull the per asset legs for borrowers we already know about, at a fixed block.

`scan.py` collapses each borrower into four scalars (A, B, C, D) and discards the
individual collateral and debt legs. The bucket split needs those legs back, so
this refetches them for the users already in data/positions.csv, pinned to the
same block, and writes one row per user per asset.

Pinned rather than re-scanned on purpose: the split has to describe the same
book the published numbers describe, or the two cannot be shown side by side.

    python src/fetch_legs.py            # uses the block in data/meta.json
"""
from __future__ import annotations

import json
import os

import pandas as pd

import aave

DATA = os.path.join(os.path.dirname(__file__), "..", "data")


def main():
    meta = json.load(open(os.path.join(DATA, "meta.json")))
    block = meta["block"]
    users = pd.read_csv(os.path.join(DATA, "positions.csv"))["user"].tolist()
    print(f"[legs] {len(users):,} users, pinned to block {block}")

    w3 = aave.connect()
    c = aave.contracts(w3)
    try:
        reserves = aave.get_reserves(w3, c, block)
    except Exception as e:  # noqa: BLE001
        raise SystemExit(f"archive state unavailable at {block}: {e}\n"
                         "Set AAVE_RPC_URL to an archive endpoint.")
    accounts = aave.fetch_accounts(w3, c, users, block)
    positions = aave.fetch_positions(w3, c, accounts, reserves, block)

    rows = []
    for u, legs in positions.items():
        a = accounts[u]
        for p in legs:
            rows.append({
                "user": u, "symbol": p["symbol"], "asset_class": p["asset_class"],
                "collateral_usd": p["collateral_usd"], "debt_usd": p["debt_usd"],
                "liq_threshold": p["liq_threshold"], "ltv": p["ltv"],
                "emode": a["emode"],
                # base config LTV is 0 for eMode only assets, so carry the
                # protocol's own blended number as the honest ceiling
                "max_ltv_protocol": a["max_ltv_bps"] / aave.BPS,
            })
    df = pd.DataFrame(rows)
    out = os.path.join(DATA, "legs.csv")
    df.to_csv(out, index=False)
    print(f"[legs] {len(df):,} rows across {df.user.nunique():,} users -> data/legs.csv")
    print(f"[legs] collateral ${df.collateral_usd.sum():,.0f}  debt ${df.debt_usd.sum():,.0f}")


if __name__ == "__main__":
    main()
