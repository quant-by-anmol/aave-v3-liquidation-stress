"""
Aave V3 (Ethereum mainnet) on-chain data layer.

Keyless: talks to a public Ethereum RPC, no API key and no wallet required.
Override the endpoint with the AAVE_RPC_URL environment variable.

Two design choices worth knowing:

  1. Every protocol address is resolved at runtime from the canonical
     PoolAddressesProvider, so a redeployed Pool/Oracle can't silently
     give us stale data.

  2. We read each user's *configuration bitmap* (getUserConfiguration) to
     learn which reserves they actually touch, instead of querying all 67
     reserves per user. That turns ~67 calls/user into ~4, and everything
     is batched through Multicall3.
"""
from __future__ import annotations

import os
import time

from eth_abi import decode as abi_decode
from eth_abi import encode as abi_encode
from web3 import Web3

RPC_URLS = [
    os.environ.get("AAVE_RPC_URL"),
    "https://eth.drpc.org",               # serves eth_getLogs (needed to find users)
    "https://ethereum-rpc.publicnode.com",
]

POOL_ADDRESSES_PROVIDER = Web3.to_checksum_address("0x2f39d218133AFaB8F2B819B1066c7E434Ad94E9e")
MULTICALL3 = Web3.to_checksum_address("0xcA11bde05977b3631167028862bE2a173976CA11")

# Asset classification.
#
# The ETH and BTC families are read from the *oracle description* rather than a
# hand-kept symbol list. A symbol list silently rots: tETH was listed, was ETH
# collateral, and was being counted as non-ETH purely because nobody added the
# string. The oracle knows what it is pricing, so ask it.
#
# Two things the description cannot do, so symbols still handle them:
#   - LDO and GHO return an empty description
#   - PT-USDG-28MAY2026 is a PT token whose description never says "PT"
STABLE_SYMBOLS = {
    "USDC", "USDT", "DAI", "USDS", "LUSD", "FRAX", "GHO", "sDAI", "crvUSD",
    "PYUSD", "USDe", "sUSDe", "eUSDe", "USDtb", "RLUSD", "mUSD", "syrupUSDT",
    "USDG", "EURC",
}

# EURC is pegged, but to euros, so it carries FX risk against a book measured in
# dollars. Grouped with the stablecoins and called out separately in the report.
FX_STABLE_SYMBOLS = {"EURC"}


def asset_class(symbol: str, description: str) -> str:
    """One of ETH, BTC, STABLE, PT, OTHER."""
    if symbol.upper().startswith("PT-"):
        return "PT"                      # symbol wins: one PT feed omits "PT"
    d = (description or "").upper().replace(" ", "")
    if "(ETH)" in d or "/ETH/" in d or d.startswith("ETH/"):
        return "ETH"
    if "/BTC/" in d or d.startswith("BTC/"):
        return "BTC"
    if symbol in STABLE_SYMBOLS:
        return "STABLE"                  # covers GHO, whose description is empty
    return "OTHER"

ABI_ADDRESSES_PROVIDER = [
    {"inputs": [], "name": n, "outputs": [{"type": "address"}],
     "stateMutability": "view", "type": "function"}
    for n in ("getPool", "getPoolDataProvider", "getPriceOracle")
]

ABI_POOL = [
    {"inputs": [], "name": "getReservesList", "outputs": [{"type": "address[]"}],
     "stateMutability": "view", "type": "function"},
]

ABI_DATA_PROVIDER = [
    {"inputs": [], "name": "getAllReservesTokens",
     "outputs": [{"components": [{"name": "symbol", "type": "string"},
                                 {"name": "tokenAddress", "type": "address"}],
                  "name": "", "type": "tuple[]"}],
     "stateMutability": "view", "type": "function"},
]

ABI_ORACLE = [
    {"inputs": [{"name": "assets", "type": "address[]"}], "name": "getAssetsPrices",
     "outputs": [{"type": "uint256[]"}], "stateMutability": "view", "type": "function"},
    {"inputs": [], "name": "BASE_CURRENCY_UNIT", "outputs": [{"type": "uint256"}],
     "stateMutability": "view", "type": "function"},
]

ABI_MULTICALL3 = [
    {"inputs": [{"components": [{"name": "target", "type": "address"},
                                {"name": "allowFailure", "type": "bool"},
                                {"name": "callData", "type": "bytes"}],
                 "name": "calls", "type": "tuple[]"}],
     "name": "aggregate3",
     "outputs": [{"components": [{"name": "success", "type": "bool"},
                                 {"name": "returnData", "type": "bytes"}],
                  "name": "returnData", "type": "tuple[]"}],
     "stateMutability": "payable", "type": "function"},
]

PRICE_UNIT = 10 ** 8   # AaveOracle quotes USD with 8 decimals
BPS = 10_000
RAY_HF = 10 ** 18


def selector(sig: str) -> bytes:
    return Web3.keccak(text=sig)[:4]


SEL_USER_RESERVE = selector("getUserReserveData(address,address)")
SEL_RESERVE_CFG = selector("getReserveConfigurationData(address)")
SEL_ACCOUNT_DATA = selector("getUserAccountData(address)")
SEL_USER_CONFIG = selector("getUserConfiguration(address)")
SEL_USER_EMODE = selector("getUserEMode(address)")


def retry(fn, tries: int = 5, base: float = 0.7):
    """Public RPCs rate-limit. Back off rather than giving up."""
    for attempt in range(tries):
        try:
            return fn()
        except Exception:  # noqa: BLE001
            if attempt == tries - 1:
                raise
            time.sleep(base * (2 ** attempt))


def connect() -> Web3:
    for url in RPC_URLS:
        if not url:
            continue
        w3 = Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": 60}))
        try:
            if w3.is_connected() and w3.eth.block_number > 0:
                print(f"[rpc] {url} @ block {w3.eth.block_number}")
                return w3
        except Exception as e:  # noqa: BLE001
            print(f"[rpc] unusable {url}: {e}")
    raise RuntimeError("no working RPC endpoint")


def contracts(w3: Web3) -> dict:
    ap = w3.eth.contract(address=POOL_ADDRESSES_PROVIDER, abi=ABI_ADDRESSES_PROVIDER)
    pool = retry(lambda: ap.functions.getPool().call())
    dp = retry(lambda: ap.functions.getPoolDataProvider().call())
    oracle = retry(lambda: ap.functions.getPriceOracle().call())
    return {
        "pool": w3.eth.contract(address=pool, abi=ABI_POOL),
        "data_provider": w3.eth.contract(address=dp, abi=ABI_DATA_PROVIDER),
        "oracle": w3.eth.contract(address=oracle, abi=ABI_ORACLE),
        "pool_addr": pool, "dp_addr": dp, "oracle_addr": oracle,
        "multicall": w3.eth.contract(address=MULTICALL3, abi=ABI_MULTICALL3),
    }


def multicall(w3: Web3, c: dict, calls: list[tuple[str, bytes]],
              block: int, chunk: int = 200, label: str = "") -> list[tuple[bool, bytes]]:
    """calls = [(target, calldata)] -> [(success, returndata)], order preserved."""
    out: list[tuple[bool, bytes]] = []
    total = len(calls)
    for i in range(0, total, chunk):
        batch = [(t, True, d) for t, d in calls[i:i + chunk]]
        res = retry(lambda b=batch: c["multicall"].functions.aggregate3(b).call(
            block_identifier=block))
        out.extend((bool(s), bytes(r)) for s, r in res)
        if label and (i // chunk) % 25 == 0 and total > chunk:
            print(f"[{label}] {min(i + chunk, total):,}/{total:,} calls", flush=True)
    return out


def get_reserves(w3: Web3, c: dict, block: int) -> list[dict]:
    """Reserve metadata IN POOL INDEX ORDER -- the order the config bitmap uses."""
    addrs = retry(lambda: c["pool"].functions.getReservesList().call(block_identifier=block))
    addrs = [Web3.to_checksum_address(a) for a in addrs]

    tokens = retry(lambda: c["data_provider"].functions.getAllReservesTokens().call(
        block_identifier=block))
    symbols = {Web3.to_checksum_address(a): s for s, a in tokens}

    cfg_calls = [(c["dp_addr"], SEL_RESERVE_CFG + abi_encode(["address"], [a])) for a in addrs]
    cfg_res = multicall(w3, c, cfg_calls, block)
    prices = retry(lambda: c["oracle"].functions.getAssetsPrices(addrs).call(
        block_identifier=block))
    descriptions = oracle_descriptions(w3, c, addrs, block)

    reserves = []
    for idx, (addr, (ok, data), px) in enumerate(zip(addrs, cfg_res, prices)):
        if not ok:
            continue
        d = abi_decode(["uint256"] * 5 + ["bool"] * 5, data)
        sym = symbols.get(addr, addr[:8])
        desc = descriptions.get(addr, "")
        cls = asset_class(sym, desc)
        reserves.append({
            "index": idx, "address": addr, "symbol": sym,
            "decimals": d[0], "ltv_bps": d[1], "liq_threshold_bps": d[2],
            "liq_bonus_bps": d[3], "price_usd": px / PRICE_UNIT,
            "oracle_description": desc, "asset_class": cls,
            "is_eth": cls == "ETH",
        })
    return reserves


def decode_user_config(bitmap: int, n_reserves: int) -> dict[int, dict]:
    """Aave packs 2 bits per reserve: bit 2i = borrowing, bit 2i+1 = collateral."""
    used = {}
    for i in range(n_reserves):
        borrowing = bool((bitmap >> (2 * i)) & 1)
        collateral = bool((bitmap >> (2 * i + 1)) & 1)
        if borrowing or collateral:
            used[i] = {"borrowing": borrowing, "collateral": collateral}
    return used


def fetch_accounts(w3: Web3, c: dict, users: list[str], block: int) -> dict[str, dict]:
    """One batched pass: account data + config bitmap + eMode for every user."""
    calls = []
    for u in users:
        enc = abi_encode(["address"], [u])
        calls += [(c["pool_addr"], SEL_ACCOUNT_DATA + enc),
                  (c["pool_addr"], SEL_USER_CONFIG + enc),
                  (c["pool_addr"], SEL_USER_EMODE + enc)]
    res = multicall(w3, c, calls, block, chunk=450, label="accounts")

    out = {}
    for i, u in enumerate(users):
        ok_a, a = res[3 * i]
        ok_c, cf = res[3 * i + 1]
        ok_e, em = res[3 * i + 2]
        if not (ok_a and ok_c):
            continue
        acct = abi_decode(["uint256"] * 6, a)
        out[u] = {
            "collateral_usd": acct[0] / PRICE_UNIT,
            "debt_usd": acct[1] / PRICE_UNIT,
            "liq_threshold_bps": acct[3],
            "max_ltv_bps": acct[4],      # eMode aware, unlike per reserve config
            "hf_protocol": acct[5] / RAY_HF if acct[5] < 2 ** 255 else float("inf"),
            "config_bitmap": abi_decode(["uint256"], cf)[0],
            "emode": abi_decode(["uint8"], em)[0] if ok_e else 0,
        }
    return out


def fetch_positions(w3: Web3, c: dict, accounts: dict[str, dict],
                    reserves: list[dict], block: int) -> dict[str, list[dict]]:
    """Per-asset balances, only for the reserves each user's bitmap flags."""
    by_index = {r["index"]: r for r in reserves}
    calls, keys = [], []
    for u, a in accounts.items():
        for idx in decode_user_config(a["config_bitmap"], len(reserves)):
            r = by_index.get(idx)
            if not r:
                continue
            calls.append((c["dp_addr"], SEL_USER_RESERVE
                          + abi_encode(["address", "address"], [r["address"], u])))
            keys.append((u, idx))

    res = multicall(w3, c, calls, block, chunk=450, label="positions")

    positions: dict[str, list[dict]] = {u: [] for u in accounts}
    for (u, idx), (ok, data) in zip(keys, res):
        if not ok:
            continue
        d = abi_decode(["uint256"] * 7 + ["uint40", "bool"], data)
        r = by_index[idx]
        scale = 10 ** r["decimals"]
        supplied = d[0] / scale
        debt = (d[1] + d[2]) / scale
        if supplied == 0 and debt == 0:
            continue
        positions[u].append({
            "symbol": r["symbol"], "is_eth": r["is_eth"], "price_usd": r["price_usd"],
            "asset_class": r["asset_class"],
            "liq_threshold": r["liq_threshold_bps"] / BPS,
            "ltv": r["ltv_bps"] / BPS,
            "collateral_usd": supplied * r["price_usd"] if d[8] else 0.0,
            "debt_usd": debt * r["price_usd"],
        })
    return positions


SEL_RESERVE_DATA = selector("getReserveData(address)")
BORROW_TOPIC = "0x" + Web3.keccak(
    text="Borrow(address,address,address,uint256,uint8,uint256,uint16)").hex().replace("0x", "")


def protocol_totals(w3: Web3, c: dict, reserves: list[dict], block: int) -> dict:
    """Total borrowed across the whole market -- context for how big our sample is."""
    calls = [(c["dp_addr"], SEL_RESERVE_DATA + abi_encode(["address"], [r["address"]]))
             for r in reserves]
    res = multicall(w3, c, calls, block)
    total_debt = 0.0
    per_reserve = {}
    for r, (ok, data) in zip(reserves, res):
        if not ok:
            continue
        d = abi_decode(["uint256"] * 11 + ["uint40"], data)
        debt = (d[3] + d[4]) / 10 ** r["decimals"] * r["price_usd"]
        per_reserve[r["symbol"]] = debt
        total_debt += debt
    return {"total_debt_usd": total_debt, "per_reserve": per_reserve}


def recent_borrowers(w3: Web3, c: dict, block: int, want: int | None = None,
                     chunk: int = 10_000, max_lookback: int = 40_000) -> list[str]:
    """
    Unique addresses that borrowed recently, newest first.

    NOTE: this is a *recent-activity sample*, not the whole protocol. Users who
    borrowed long ago and never touched their position are invisible here.
    That bias is stated plainly in the README.
    """
    seen, users = set(), []
    end = block
    target = want if want is not None else float("inf")
    while len(users) < target and block - end < max_lookback:
        start = max(0, end - chunk)
        try:
            logs = retry(lambda: w3.eth.get_logs({
                "address": c["pool_addr"], "fromBlock": start, "toBlock": end,
                "topics": [BORROW_TOPIC]}))
        except Exception as e:  # noqa: BLE001
            print(f"[logs] {start}-{end} failed: {e}")
            end = start - 1
            continue
        for lg in reversed(logs):
            addr = Web3.to_checksum_address("0x" + lg["topics"][2].hex()[-40:])
            if addr not in seen:
                seen.add(addr)
                users.append(addr)
        done = block - start
        print(f"[logs] -{done:>9,} blocks | {len(logs):>5} events | "
              f"{len(users):>7,} unique borrowers", flush=True)
        end = start - 1
    return users[:want] if want is not None else users


SEL_SOURCE_OF_ASSET = selector("getSourceOfAsset(address)")
SEL_DESCRIPTION = selector("description()")


def oracle_descriptions(w3: Web3, c: dict, addrs: list[str], block: int) -> dict[str, str]:
    """asset address -> its price feed's description string ('' if the feed has none)."""
    src_calls = [(c["oracle_addr"], SEL_SOURCE_OF_ASSET + abi_encode(["address"], [a]))
                 for a in addrs]
    sources = []
    for ok, data in multicall(w3, c, src_calls, block):
        try:
            sources.append(Web3.to_checksum_address(abi_decode(["address"], data)[0])
                           if ok else None)
        except Exception:  # noqa: BLE001
            sources.append(None)

    desc_calls = [(s or c["oracle_addr"], SEL_DESCRIPTION) for s in sources]
    out = {}
    for addr, (ok, data) in zip(addrs, multicall(w3, c, desc_calls, block)):
        try:
            out[addr] = abi_decode(["string"], data)[0] if ok else ""
        except Exception:  # noqa: BLE001
            out[addr] = ""      # LDO and GHO land here
    return out
