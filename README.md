# Aave V3 ETH Liquidation Stress Test

I tried to blow up Aave V3 with an ETH crash. It refused.

11,103 borrowers. $8.35B of debt. 85% of the protocol. Pulled straight off
Ethereum mainnet with no API key, no wallet, no subgraph.

![shock curves](docs/shock_curves.png)

## The number

| ETH falls | positions liquidated | debt at risk | share of book |
|---|---|---|---|
| 10% | 11 | $0.3M | 0.00% |
| 20% | 69 | $18.2M | **0.22%** |
| 30% | 189 | $140.0M | 1.68% |
| 40% | 485 | $358.0M | 4.29% |
| 50% | 1,180 | $1.25B | 14.99% |

A 20% ETH crash puts **0.22%** of the book underwater. Not 20%. Not 5%.
One dollar in 450.

## Why so boring

$6.10B of that debt, 73% of it, survives an ETH drop of **any size**. Not 50%.
Not 99%. Any.

ETH risk was never in those positions:

| what they hold | positions | debt | share |
|---|---|---|---|
| ETH collateral **and** ETH debt | 435 | $3.60B | 43.1% |
| no ETH anywhere | 5,761 | $2.64B | 31.6% |
| ETH collateral, dollar debt | 4,603 | $2.07B | 24.8% |
| dollar collateral, ETH debt | 304 | $0.04B | 0.5% |

The big cluster is leveraged staking. Post weETH, borrow WETH, repeat. Both legs
are priced in ETH, so the crash hits collateral and debt equally:

```
HF(d) = A(1 - d) / C(1 - d) = A / C
```

The shock cancels. ETH halves and the health factor does not twitch. Biggest one
in the book: $884M of WETH borrowed against $969M of weETH.

Only the 24.8% slice holding ETH against dollars is genuinely exposed, and it
sits at median health 2.41. It needs a **61% drawdown** before anything happens.

## The twist

Those staking loops run at 1.04 health. Four cents of headroom on the dollar.
So shock their collateral against ETH instead, ETH itself frozen:

| collateral slips vs ETH | positions | debt at risk | share of book |
|---|---|---|---|
| 1% | 7 | $31.6M | 0.4% |
| 2% | 31 | $164.5M | 2.0% |
| 3% | 107 | $510.7M | 6.1% |
| 5% | 165 | $3.33B | **39.9%** |

Looks like a 5% wobble vaporises 40% of the book. It does not. Run
`python src/check_oracles.py`:

```
WETH     ETH / USD                          market price
wstETH   Capped wstETH / stETH(ETH) / USD   redemption rate
weETH    Capped weETH / eETH(ETH) / USD     redemption rate
rETH     Capped rETH / ETH / USD            redemption rate
cbETH    Capped cbETH / ETH / USD           redemption rate
osETH    Capped osETH / ETH / USD           redemption rate
ETHx     Capped ethX / ETH / USD            redemption rate
rsETH    Capped rsETH / ETH / USD           redemption rate
ezETH    Capped ezETH / ezETH(ETH) / USD    redemption rate
```

All eight staking tokens are priced off the redemption rate read from the token
contract, times ETH/USD. **The market price never enters.** weETH could trade 5%
under ETH on Curve tomorrow and this oracle would shrug.

For that table to be real the actual staking rate has to fall. That means mass
validator slashing, not a bad Tuesday.

So: ETH risk cancelled by construction, market depeg cancelled by oracle design.
What is left is the staking token itself breaking, which is a smaller and very
different thing.

## Who actually borrows here

The crash test says almost nobody gets liquidated. It does not say why, so the
same 11,103 borrowers get split by what they put in against what they took out.

| bucket | what it is | positions | debt | share | LTV vs ceiling | median health |
|---|---|---|---|---|---|---|
| A | stable debt vs ETH or BTC collateral | 8,194 | $3.52B | 42.2% | 39% of 77% | 1.78 |
| B | ETH debt vs ETH collateral | 433 | $3.60B | 43.1% | 91% of 73% | 1.04 |
| C | stable debt vs stable or PT collateral | 861 | $1.03B | 12.3% | 86% of 90% | 1.03 |
| D | mixed, everything else | 1,615 | $0.20B | 2.4% | 37% of 73% | 1.79 |

Two groups, both safe, for opposite reasons.

**B is the leveraged staking cluster from above.** Levered to 91% of what it is
allowed to borrow, and safe anyway, because the ETH price cancels out of the
health factor. Contributes $0 to the 20% crash.

**A is the classic borrow, ETH or BTC pledged for dollars.** Genuinely exposed
to an ETH crash, and safe anyway, because it barely uses its room. Allowed to
borrow 77%, actually borrows 39%. It supplies essentially all $18M that does
liquidate at −20%.

So the crash test has one number and two different reasons behind it, split
almost exactly down the middle by dollars. By headcount it is not close: A is
74% of every borrower here, B is 4%. Whether this book looks conservative or
levered depends entirely on whether you are counting wallets or dollars, and
both answers are correct at once.

**Bucket C is the one the ETH test cannot see at all.** Stablecoin and yield
loops, no ETH on either side, sitting at a debt weighted health factor of 1.00
to 1.03. Immune to the crash, and closer to the edge than anything in the
crash table.

**Concentration is severe.** The top 10 positions are 41.5% of the $8.35B, the
top 20 are 55.1%. The single largest is the $884M weETH-into-WETH loop from
above. A median health factor is close to decorative when 20 wallets are more
than half the book.

**$1.06B, 131 positions, is sitting at or past what it is allowed to borrow.**
Solvent, not in danger, just capped. $0.75B of that, 54 positions, is capped
at exactly zero because governance froze new borrowing against that collateral
while leaving it usable. Not a risk finding, a live signal about how those
assets are being managed.

Run `python src/split.py` for the full table, the concentration list, and the
five checks that have to pass before it prints anything.

## Is this new? No

eMode exists *so that* correlated pairs cancel out. That is the design, not a
discovery. Chaos Labs and Gauntlet track this book publicly for Aave. The 2022
stETH depeg is one of the most chewed over events in DeFi, and capped rate
oracles are the answer the industry already built.

This is a replication. The point was measuring it myself instead of reading it.

## How it works

Aave liquidates when health factor drops below 1:

```
HF = sum(collateral * price * liquidationThreshold) / sum(debt * price)
```

Split each position into four numbers and the shock goes linear, so the killing
blow solves in one line instead of a search loop:

```
A = ETH collateral, threshold weighted    C = ETH debt
B = other collateral, threshold weighted  D = other debt

HF(d) = (A(1 - d) + B) / (C(1 - d) + D)      d* = 1 - (D - B) / (A - C)
```

Sign of `A - C` is the whole story. Only positions whose ETH collateral outweighs
their ETH debt get fragile as ETH falls. Borrowed ETH against stablecoins? A
crash *helps* you.

**Speed.** 67 reserves means 67 calls per borrower if you brute force it. Each
user's `getUserConfiguration` bitmap says which reserves they actually touch, two
bits each, so it drops to about 4. Batched through Multicall3, pinned to one block.

**eMode.** `syrupUSDT` has a base liquidation threshold of 10bps and only becomes
real collateral at 92% inside its eMode category. Trust the base config and you
understate that borrower by 1000x. So every position is reconciled against Aave's
own reported health factor. 10,628 agree. The 475 that do not fall back to Aave's
blended number.

## Run it

```bash
pip install -r requirements.txt
```

```bash
python src/explore_single_user.py
```
One borrower, raw output. Start here, see the shape before trusting maths.

```bash
python src/stress_test.py --users 0 --blocks 1500000
```
The full run behind every number above. About 10 minutes on a free public RPC.
Add `--cache` to redo the analysis with no network.

```bash
python src/check_oracles.py
```
Which feeds are market priced and which are not. Decides whether the depeg table
means anything.

```bash
python src/fetch_legs.py && python src/split.py
```
The bucket split above. `fetch_legs.py` pulls the individual collateral and debt
legs for the borrowers already in `data/positions.csv`, pinned to the same block
so it describes the same book. `split.py` groups them, checks itself five ways,
and only then prints the table.

```bash
python tests/test_health_factor.py
```

Set `AAVE_RPC_URL` for your own endpoint. Defaults to public ones.

## What might be wrong

* **Static single shock.** No cascades, no slippage, no liquidator capacity, no
  gas. Real crashes are reflexive. This is first order only.
* **Sample, not census.** Borrowers came from 1.5M blocks of Borrow events.
  Someone who borrowed in 2023 and never touched it since is invisible. That is
  why coverage is 85% and not 100%.
* **One block in time.** Rerun tomorrow, get different numbers.
* **Ethereum only.** No Arbitrum, no Base.
* **Stablecoins assumed pegged.**
* **The bucket split needs archive state.** `fetch_legs.py` re-reads the same
  block the crash test used, and most free public RPCs will not serve state
  that old. Point `AAVE_RPC_URL` at an archive endpoint to run it.
* Not investment advice. Personal side project.

## Two bugs I wrote and caught

Both produced believable output, which is the dangerous kind.

**Sign error.** I solved for the crossing point without checking the sign of
`A - C`, so positions that get *safer* in a crash read as already dead. Caught it
when the output insisted a borrower at 1.13 health was underwater.

**eMode threshold.** One borrower computed to 0.001 health against Aave's
reported 1.08. Exactly 1000x off. That was syrupUSDT, above.

Both have regression tests now.

## Layout

```
src/aave.py                  chain layer, address resolution, Multicall3 batching
src/health_factor.py         the maths, closed form, eMode reconciliation
src/explore_single_user.py   one borrower, raw
src/scan.py                  N borrowers into a ranked dataframe
src/stress_test.py           scenarios, cohorts, depeg
src/check_oracles.py         market priced or not
src/fetch_legs.py            per asset legs at the published block
src/split.py                 who borrows what against what, concentration
src/plot.py                  the chart
tests/                       maths tests including both bugs above
```

`data/` is generated and gitignored.
