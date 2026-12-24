# Measure Ethereum Multicall recovery

[Issue #1925](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1925) reports 2,988 historical eth_call attempts in cycle 1807. Its phase-wide gas counts mix operations. The 24 December log contains totals but no rejected payloads. Use the existing 21 December recorded batches at Ethereum blocks 26,677,808 (discovery) and 26,677,572 (prices) as a bounded experiment. They are failure-selected samples, insufficient to extrapolate cycle savings.

## Method

- Add an opt-in comparison script using the existing recovery check's log decoder, a user-supplied local log and JSON_RPC_ETHEREUM. Rebuild read-only Multicall3 requests on the original blocks. Never run shell snippets, emit raw inputs, endpoint information or unsanitised exception text. No database or production writes.
- On fresh equivalent providers per pass run the real reader at 100, 40, 32 and 16. Include setup and verification, failed attempts, rotation, fallback and time waiting in totals. Use RPCRequestStats and observe individual provider replies locally in this single-process script. Report anonymous provider index, aggregate size, accepted prefix, classified retry reason, elapsed time and totals. Distinguish RPC replies from accepted outputs. No synthetic failures in live measurements.
- Require identical input positions, block, success bits and successful bytes, allowing differences in revert payloads. Abort on discrepancies and count exhaustion as failure. Reuse Ethereum retry tests and add regression coverage for counters, comparison, safety, and scanner persistence (retained rows and cursor on success and exhaustion). Use isolated deterministic fixtures where the recorded calls lack scanner state.
- Inspect patterns across blocks and repeat any apparent win. Only isolate a target if reproducibly expensive across comparable blocks. Compare fixed limits against a targeted split if supported. Leave production grouping and retries unchanged unless total attempts fall with equivalent coverage and acceptable latency on representative workloads. No migration. Record the measurements, limits of the sample and operational next step here.

## Fable 5.2 review

Run 100 first, then reverse the order for the second pass to expose cache effects. If no rejection recurs, report only the fixed grouping overhead. Flag any success-bit change as a coverage difference that rules out equivalence, and fail closed on changed return values. Measure request and reply byte lengths alongside counts. Gas estimates would require additional RPCs and do not measure gas used by the recorded calls. The samples have three and 28 distinct targets respectively, with none shared. If they cannot support an isolation decision, collect sanitised shape summaries for accepted and rejected batches across a representative phase before tuning. Retain the issue's persistence check using existing scanner tests where possible.


## Repeated targets

The first decodable rejected 100-call group per recorded block from 15 to 22 December produced 22 discovery groups with the same three contracts. The 11 price groups (at least five totalAssets calls each) contained 112 targets. No target appeared in more than six of those price groups.

A supplementary live replay used the same reader and a fresh verified provider per case, including an explicit chain check and disabling generic transport retries. It reassembled outputs by original position. All success bits and successful bytes matched.

| Workload | Group sizes | Physical attempts | Of which eth_call | Seconds |
|---|---|---:|---:|---:|
| Discovery at 26,677,808 | 100 | 61 | 52 | 32.14 |
| Discovery grouped by target | 8, 56, 36 | 44 | 35 | 31.24 |
| Prices at 26,677,572 | 100 | 19 | 12 | 12.85 |
| Prices split by recurrence at 26,674,872 | 54, 46 | 28 | 19 | 22.98 |

The price split used the first 100-call rejection at each block and kept the 13 shared targets together. Grouping by recurrence increased cost. Discovery improved in this comparison, but still spent over 30 seconds in retries. Its three targets always appeared together in the recorded rejections. These counts cannot establish a single costly contract.


## Isolating one target

A second comparison selected one target at a time using the reader's existing greylist with a two-call limit. All errors remained strict. Each row compares total requests including setup with a fresh 100-call baseline.

| Block | Workload | Regular | Isolated | Seconds, regular to isolated | Outcome |
|---|---|---:|---:|---|---|
| 26,677,808 | Discovery | 61 | 33 | 32.95 to 0.97 | Same outputs |
| 26,674,908 | Discovery | 61 | 33 | 32.59 to 0.93 | Same outputs |
| 26,677,572 | Prices | 20 | 11 | 14.05 to 2.74 | Same outputs |
| 26,674,872 | Prices | 23 | 7 | 12.86 to 0.19 | One success bit changed |
| 26,674,872 | Prices, repeat | 37 | 7 | 21.10 to 0.18 | Same outputs |

The discovery candidate was [0xd566…be4e](https://etherscan.io/address/0xd5669cb7429be5c720975a5919105ec9a508be4e) with 56 probes. Test a discovery-only split at the next classification refresh, including healthy groups and worker setup. Changing shared classifier logic invalidates caches across chains. The current evidence does not justify this cost.

The price candidate was [0x7554…fe06](https://etherscan.io/address/0x7554f663bceeca262518dd701d9ba78d29e4fe06). At block 26,674,872 a different contract, [0x13f6…6d28](https://etherscan.io/address/0x13f6cb609959a43c3be29407766a683b42e26d28), reverted at zero-based position 7 (selector `0x402d267d`) in the first regular run. It succeeded in isolation, as a single Multicall input and on repeating the original group. Provider and gas effects remain unresolved. Do not change price grouping. A scanner greylist also changes how it treats failed required fields, so a transport comparison alone cannot establish equivalent publication behaviour.

## Fixed limits

Use the [comparison script](../../scripts/erc-4626/compare-ethereum-multicall.py) with the local scanner log. It checks both input fingerprints before the first RPC. The request counts include startup, verification and fallback. The times include backoff. Pairs below show forward and reverse order. Both passes agreed on every ordered success bit and successful value across the four limits, with two successful discovery probes and 94 successful price subcalls per sample.

| Phase | Limit | Total attempts | eth_call | RPC errors | Seconds |
|---|---:|---|---|---|---|
| Discovery | 100 | 61 / 61 | 52 / 52 | 5 / 5 | 32.70 / 32.57 |
| Discovery | 40 | 44 / 44 | 34 / 34 | 6 / 6 | 26.04 / 25.90 |
| Discovery | 32 | 46 / 46 | 36 / 36 | 6 / 6 | 25.95 / 25.72 |
| Discovery | 16 | 52 / 50 | 40 / 38 | 8 / 8 | 25.49 / 25.70 |
| Prices | 100 | 19 / 19 | 12 / 12 | 3 / 3 | 12.80 / 13.28 |
| Prices | 40 | 16 / 16 | 10 / 10 | 2 / 2 | 6.50 / 6.61 |
| Prices | 32 | 16 / 16 | 10 / 10 | 2 / 2 | 6.46 / 6.73 |
| Prices | 16 | 16 / 16 | 11 / 11 | 1 / 1 | 2.76 / 2.47 |

Keep the default of 100. A healthy 100-call group needs one aggregate. The smaller limits require at least three, four or seven respectively. Two healthy groups at 40 would already outweigh the three requests saved on the rejected price sample. The replay has no saved scanner context. The separate Parquet regression verifies that a later exhausted batch leaves the previous file and publication journal intact and the retry resumes without losing or duplicating rows. Nine healthy discovery groups at 40 would cost 18 extra requests against 17 saved. Neither comparison includes a representative mix of those healthy groups.

The comparison reports all JSON-RPC result envelopes, including setup replies, separately from accepted subcalls. It stops if the accepted prefix cannot be reconciled with complete aggregate replies. The processed results are read-only and the experiment never publishes price data.

Use the per-pass `outcome=complete` line for the attempt totals and the final `equivalent_outputs` line to confirm agreement across all four limits at that block. `outcome=exhausted` means the reader hit its recovery limit. Run the opt-in diagnostic separately from the live scanner.
