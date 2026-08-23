"""
Step 1: pull ONE real Aave V3 user and print the raw shape of the data.
No health-factor logic yet -- we just want to SEE what comes back.
"""
import json
from web3 import Web3
import aave

BORROW_TOPIC = Web3.keccak(
    text="Borrow(address,address,address,uint256,uint8,uint256,uint16)"
).hex()


def recent_borrower(w3, pool_addr, lookback=1500):
    latest = w3.eth.block_number
    logs = w3.eth.get_logs({
        "address": Web3.to_checksum_address(pool_addr),
        "fromBlock": latest - lookback, "toBlock": latest,
        "topics": ["0x" + BORROW_TOPIC.replace("0x", "")],
    })
    print(f"[logs] {len(logs)} Borrow events in last {lookback} blocks")
    # onBehalfOf is the 2nd indexed arg -> topics[2] (reserve is topics[1])
    for lg in reversed(logs):
        onBehalfOf = "0x" + lg["topics"][2].hex()[-40:]
        yield Web3.to_checksum_address(onBehalfOf)


def main():
    w3 = aave.connect()
    c = aave.contracts(w3)
    print("[addresses]", json.dumps(c["addresses"], indent=2))

    base_unit = c["oracle"].functions.BASE_CURRENCY_UNIT().call()
    print(f"[oracle] BASE_CURRENCY_UNIT = {base_unit} (prices are USD * this)")

    # find a borrower who actually has debt right now
    user = None
    acct = None
    for cand in recent_borrower(w3, c["addresses"]["pool"]):
        d = c["pool"].functions.getUserAccountData(cand).call()
        if d[1] > 0:  # totalDebtBase > 0
            user, acct = cand, d
            break
    if not user:
        raise SystemExit("no borrower with open debt found in window")

    print(f"\n=== USER {user} ===")
    print("--- getUserAccountData (raw ints) ---")
    labels = ["totalCollateralBase", "totalDebtBase", "availableBorrowsBase",
              "currentLiquidationThreshold", "ltv", "healthFactor"]
    print(json.dumps(dict(zip(labels, [str(x) for x in acct])), indent=2))

    # per-asset breakdown across all reserves
    tokens = c["data_provider"].functions.getAllReservesTokens().call()
    print(f"\n[reserves] {len(tokens)} reserves in this market")
    per_asset = []
    for sym, addr in tokens:
        ur = c["data_provider"].functions.getUserReserveData(addr, user).call()
        aTok, stableDebt, varDebt = ur[0], ur[1], ur[2]
        if aTok == 0 and stableDebt == 0 and varDebt == 0:
            continue  # user not in this reserve
        cfg = c["data_provider"].functions.getReserveConfigurationData(addr).call()
        price = c["oracle"].functions.getAssetPrice(addr).call()
        per_asset.append({
            "symbol": sym, "asset": addr,
            "currentATokenBalance": str(aTok),
            "currentStableDebt": str(stableDebt),
            "currentVariableDebt": str(varDebt),
            "usageAsCollateralEnabled": ur[8],
            "decimals": cfg[0], "ltv_bps": cfg[1], "liqThreshold_bps": cfg[2],
            "liqBonus_bps": cfg[3], "price_base": str(price),
        })
    print("--- per-asset positions (raw) ---")
    print(json.dumps(per_asset, indent=2))


if __name__ == "__main__":
    main()
