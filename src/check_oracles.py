"""
Check what price feed Aave actually uses for each ETH-correlated asset.

This matters more than it sounds. If the ETH-loop positions are priced from the
*market*, a secondary-market discount on an LST liquidates them. If they are
priced from the on-chain redemption rate, the market can dislocate all it likes
and the oracle never sees it -- so the depeg scenario in the README is exposure
sitting behind the oracle, not a forecast.

    python src/check_oracles.py
"""
from __future__ import annotations

from eth_abi import decode as abi_decode
from eth_abi import encode as abi_encode
from web3 import Web3

import aave

# Probing these tells us whether a feed is a capped exchange-rate oracle (CAPO):
# it reads a ratio from a provider contract rather than from a market.
CAPO_PROBES = [
    ("getSnapshotRatio()", ("uint256",)),
    ("getMaxRatioGrowthPerSecond()", ("uint256",)),
    ("RATIO_PROVIDER()", ("address",)),
]


def raw_call(w3: Web3, to: str, sig: str, block: int,
             argtypes=(), args=(), outtypes=("string",)):
    data = aave.selector(sig) + (abi_encode(list(argtypes), list(args)) if argtypes else b"")
    try:
        r = w3.eth.call({"to": Web3.to_checksum_address(to), "data": data},
                        block_identifier=block)
        return abi_decode(list(outtypes), r)
    except Exception:
        return None


def main():
    w3 = aave.connect()
    c = aave.contracts(w3)
    block = w3.eth.block_number - 5
    reserves = aave.get_reserves(w3, c, block)

    targets = [r for r in reserves if r["is_eth"]]
    print(f"[oracle] AaveOracle at {c['oracle_addr']}")
    print(f"[oracle] checking {len(targets)} ETH-correlated reserves at block {block}\n")

    print(f"{'asset':<8} {'feed':<44} {'exch-rate?':<11} description")
    print("-" * 108)
    for r in targets:
        src = raw_call(w3, c["oracle_addr"], "getSourceOfAsset(address)", block,
                       ("address",), (r["address"],), ("address",))
        if not src:
            print(f"{r['symbol']:<8} <no source>")
            continue
        src = Web3.to_checksum_address(src[0])
        desc = raw_call(w3, src, "description()", block, outtypes=("string",))
        desc = desc[0] if desc else "(no description)"
        is_capo = any(raw_call(w3, src, sig, block, outtypes=out) is not None
                      for sig, out in CAPO_PROBES)
        print(f"{r['symbol']:<8} {src:<44} {'YES' if is_capo else 'no':<11} {desc}")

    print("\nexch-rate = YES means the feed derives price from the token's on-chain")
    print("redemption rate, not from a market. A secondary-market discount on that")
    print("asset does not reach Aave, and will not trigger liquidations.")


if __name__ == "__main__":
    main()
