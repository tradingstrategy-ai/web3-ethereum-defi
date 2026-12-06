# Get vault gas estimates published on all six chains

Plan for [issue #1867](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1867).

## Goal

The published vault listing must carry entry and exit gas estimates for vaults
on Ethereum, Base, Arbitrum, Avalanche, HyperEVM and Monad. Today Base,
Avalanche and HyperEVM have none.

Only `gas_used` matters. Gas prices, native fees and USD costs are not part of
this work.

## Done when

The script below passes against the production listing. Nothing else counts
as done: not a merged PR, not a local run.

```python
import collections, json, sys, urllib.request

CHAINS = {1: "Ethereum", 8453: "Base", 42161: "Arbitrum", 43114: "Avalanche", 999: "HyperEVM", 143: "Monad"}
URL = "https://top-defi-vaults.tradingstrategy.ai/top_vaults_by_chain.json"
listing = json.load(urllib.request.urlopen(URL))
print(listing["generated_at"], listing["metadata"]["version"]["commit_hash"])

estimates = collections.Counter()
for vault in listing["vaults"]:
    routes = (vault.get("transaction_costs") or {}).get("default") or {}
    for direction in ("entry", "exit"):
        success = (routes.get(direction) or {}).get("last_success") or {}
        if sum(total["gas_used"] for total in success.get("totals", [])) > 0:
            estimates[int(vault["chain_id"]), direction] += 1

failed = False
for chain_id, name in CHAINS.items():
    entry, exit_ = estimates[chain_id, "entry"], estimates[chain_id, "exit"]
    failed |= entry == 0 or exit_ == 0
    print(f"{'ok  ' if entry and exit_ else 'FAIL'} {name:10} entry={entry:5} exit={exit_:5}")
sys.exit(failed)
```

## Where we are

From the public listing generated at 16:56 UTC on 6 December 2026:

| Chain | Vaults we could measure | With entry gas | With exit gas |
| --- | ---: | ---: | ---: |
| Ethereum | 1,600 | 869 | 706 |
| Arbitrum | 517 | 219 | 140 |
| Monad | 142 | 65 | 54 |
| Base | 606 | 0 | 0 |
| Avalanche | 110 | 0 | 0 |
| HyperEVM | 123 | 0 | 0 |

The three missing chains have plenty of vaults to measure. They are skipped
because the cost stage only measures a chain after the scanner has recorded a
"cost inventory" for it, and that has not happened for these three. #1865 was
meant to fix this, but nobody has checked whether it did.

## Steps

### 1. Find out why each chain is missing

Read-only, on the production host:

```bash
grep -E 'Cost inventory|Cost simulation interrupted|VAULT_JSON_PUBLISHED' scan-all-chains.log | tail -n 100
sqlite3 "$PIPELINE_DATA_DIR/vault-cost-simulations.sqlite" \
  "SELECT chain_id, refreshed, published, completed_at, json_array_length(candidates) FROM chain_inventory ORDER BY chain_id"
```

For Base, Avalanche and HyperEVM, the answer is one of:

- **It is already working.** There is an inventory and measurements are
  arriving. Nothing to fix; go to step 5.
- **The chain's scan is failing.** No `Cost inventory` line for the chain. An
  inventory is only recorded when the whole chain scan succeeds, including
  prices. Fix: record it when vault discovery succeeds, even if the price scan
  fails (`record_chain_success()` in `scan_all_chains.py`).
- **The inventory exists but nothing gets measured.** The fork or the
  simulation is failing. Step 2 will show how.

### 2. Run the three chains locally

Catches fork problems before we deploy. Uses the saved public listing, three
vaults per protocol:

```bash
source .local-test.env
mkdir -p /tmp/vault-cost-1867
curl -s -o /tmp/vault-cost-1867/top_vaults_by_chain.json https://top-defi-vaults.tradingstrategy.ai/top_vaults_by_chain.json
for chain in 8453 43114 999; do
  PIPELINE_DATA_DIR=/tmp/vault-cost-1867 VAULT_COST_CHAINS=$chain VAULT_COST_MAX_PER_GROUP=3 \
    VAULT_COST_PRICE_USD=false VAULT_COST_REPORT=/tmp/vault-cost-1867-$chain.json \
    poetry run python scripts/erc-4626/preview-vault-cost-simulations.py
done
```

Each chain must produce at least one successful entry and one successful exit.
The script exits with 1 if any single vault fails, so read the report instead
of the exit code.

Known suspect on HyperEVM: the simulator forks at the exact chain tip
(`VaultCostSimulator.fetch_fork_point()`). Everywhere else we fork HyperEVM a
few blocks behind the tip, because its RPCs often answer `Unknown block` for
the newest block. If the HyperEVM run fails to start its fork, apply the same
rule here.

For HyperEVM, also look at the gas numbers. They should resemble the same
protocols on Ethereum and Arbitrum (roughly 150,000 to 1,000,000 gas per
direction). Write the numbers down for the issue.

### 3. Fix what steps 1 and 2 found

Fix only what is actually broken. Do not fix things that might be broken.

### 4. Make coverage visible in the log

Add one log line per chain after each cost stage, so a chain with no estimates
is obvious without opening SQLite:

```
Vault cost coverage chain=Base inventory=published candidates=606 entry_gas=412 exit_gas=301 failed=37 unavailable=150 not_attempted=24
```

A chain without an inventory gets a line too, saying `inventory=missing`.
Code: a small summary function in `cost_worker.py`, called from
`scan_all_chains.py` after the cost stage. Add the same success and failure
counts to the chain table the preview script already prints. One test.

### 5. Deploy and check

1. Merge and deploy the scanner image. No migration.
2. Wait until Base, Avalanche and HyperEVM have each been scanned, then for
   one more listing upload. New measurements reach the public listing one
   upload late, because the cost stage runs after the upload.
3. Run the script from "Done when". If a chain still fails, go back to step 1
   for that chain.
4. Post the result on the issue.

## Not doing

- Gas prices, fees or USD costs.
- New protocol support.
- Chains outside the six.
- Fixing vaults that fail for their own reasons (closed deposits,
  whitelists). Roughly half the directions on Ethereum and Arbitrum fail and
  most of that is expected.

## One thing to decide

The most common failure is `funding_balance_slot_unavailable`: the simulator
cannot give its test account tokens such as USD₮0, USDC.e, AUSD and crvUSD.
This costs a few hundred vaults on the chains already measured and will cost
about 50 on HyperEVM. It does not stop any chain from being covered.

Suggestion: leave it for #1859, unless step 2 shows a chain with no successes
because of it.

## Results so far (6 December 2026)

**Step 2, local runs**, three vaults per protocol, listing of 16:56 UTC:

| Chain | Vaults tried | Entry gas | Exit gas | Entry gas min / median / max | Exit gas min / median / max |
| --- | ---: | ---: | ---: | --- | --- |
| Base | 46 | 29 | 25 | 154,212 / 214,869 / 738,003 | 100,623 / 206,223 / 1,103,436 |
| Avalanche | 22 | 8 | 5 | 177,830 / 326,851 / 1,467,060 | 207,477 / 224,601 / 3,349,959 |
| HyperEVM | 21 | 9 | 6 | 197,205 / 311,079 / 440,869 | 159,294 / 297,297 / 463,004 |

No chain-level errors. The simulator works on all three chains, so the
production gap is the missing inventory, which step 1 has to confirm.

HyperEVM forked at block 53196034 without problems, so the tip-pinning fix is
not needed. Its figures look sensible: approval about 55,000 gas, deposits
140,000 to 385,000 gas, same as other chains. Three Lagoon vaults failed
with `Web3RPCError`; that does not block coverage.

**Step 4** is done: `Vault cost coverage` log line per chain, the same counts
in the preview's chain table, one new test.

**Step 1, production** (`vitalik7`, read at 18:25 UTC): nothing is broken.
The cost database has inventories for Ethereum, Arbitrum, Monad, Polygon,
Plasma and Berachain, all published at 15:18 UTC. Base, Avalanche and
HyperEVM have no row because none of them has been scanned since #1865 was
deployed at 14:49 UTC. Their last scans, before the deploy, all succeeded.
They come due on their normal cycles: Base (8h) about 20:40 UTC, HyperEVM
(1d) about 23:50 UTC, Avalanche (1d) about 00:45 UTC on 7 December. Each
should be seeded on that scan and measured in the same tick; its estimates
reach the public listing on the following upload, about an hour later.
