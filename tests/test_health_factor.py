"""Maths checks with hand-computable numbers."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from health_factor import (split_position, health_factor, drop_to_liquidation,
                           close_factor, build_position)

def approx(a, b, tol=1e-6):
    assert abs(a - b) < tol, f"{a} != {b}"

def test_split_and_hf():
    pos = [
        {"is_eth": True,  "collateral_usd": 10_000, "debt_usd": 0,     "liq_threshold": 0.80},
        {"is_eth": False, "collateral_usd": 0,      "debt_usd": 5_000, "liq_threshold": 0.0},
    ]
    A, B, C, D = split_position(pos)
    approx(A, 8_000); approx(B, 0); approx(C, 0); approx(D, 5_000)
    approx(health_factor(A, B, C, D, 0.0), 1.6)          # 8000/5000
    approx(health_factor(A, B, C, D, 0.5), 0.8)          # ETH halves -> 4000/5000

def test_drop_to_liquidation_pure_eth():
    # $10k ETH collateral @80% vs $5k stable debt: liquidates when 8000*(1-d)=5000
    A, B, C, D = 8_000.0, 0.0, 0.0, 5_000.0
    approx(drop_to_liquidation(A, B, C, D), 1 - 5_000/8_000)   # 0.375

def test_stablecoin_position_never_liquidates_on_eth_drop():
    A, B, C, D = 0.0, 8_000.0, 0.0, 5_000.0
    assert drop_to_liquidation(A, B, C, D) is None

def test_eth_debt_reduces_risk():
    # Borrowing ETH against ETH collateral: debt falls with collateral.
    A, B, C, D = 8_000.0, 0.0, 5_000.0, 0.0
    assert drop_to_liquidation(A, B, C, D) is None

def test_already_underwater():
    A, B, C, D = 4_000.0, 0.0, 0.0, 5_000.0
    approx(drop_to_liquidation(A, B, C, D), 0.0)

def test_build_position_per_asset_branch():
    pos = [{"is_eth": True, "collateral_usd": 10_000, "debt_usd": 0, "liq_threshold": 0.80},
           {"is_eth": False, "collateral_usd": 0, "debt_usd": 5_000, "liq_threshold": 0.0}]
    A, B, C, D, m = build_position(pos, hf_protocol=1.6, blended_lt=0.80)
    assert m == "per-asset"
    approx(health_factor(A, B, C, D, 0.0), 1.6)

def test_build_position_emode_fallback():
    # syrupUSDT-style: base threshold 0.001, protocol really uses 0.92 via eMode.
    pos = [{"is_eth": False, "collateral_usd": 57_185, "debt_usd": 0, "liq_threshold": 0.001},
           {"is_eth": False, "collateral_usd": 0, "debt_usd": 48_604, "liq_threshold": 0.78}]
    A, B, C, D, m = build_position(pos, hf_protocol=1.0824, blended_lt=0.92)
    assert m == "blended", m
    approx(health_factor(A, B, C, D, 0.0), 1.0824, tol=1e-3)

def test_eth_debt_against_stables_never_liquidates_on_drop():
    # A=0 (no ETH collateral), C>0 (ETH debt), HF>1: a crash HELPS them.
    # This was the sign bug -- it used to report "already liquidatable".
    A, B, C, D = 0.0, 27_523.0, 24_282.0, 0.0
    assert health_factor(A, B, C, D, 0.0) > 1.0
    assert drop_to_liquidation(A, B, C, D) is None
    assert health_factor(A, B, C, D, 0.20) > health_factor(A, B, C, D, 0.0)

def test_close_factor():
    approx(close_factor(1.2), 0.0); approx(close_factor(0.98), 0.5); approx(close_factor(0.5), 1.0)

if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print(f"  PASS {f.__name__}")
    print(f"\n{len(fns)}/{len(fns)} passed")
