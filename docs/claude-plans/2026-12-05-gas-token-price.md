# Look up the USD price of an EVM chain’s gas token

Implement `eth_defi.gasd_price.get_current_gas_token_price(chain_id: int) -> USDollarPrice`. A successful call returns the USD market price of one whole native gas token. For example, Ethereum and Base both resolve to ETH and request the same asset. Use the requested spelling `gasd_price.py` for the public import.

## Chain and asset identity

Add `CHAIN_GAS_TOKEN_TICKERS: dict[int, str]` beside `CHAIN_NAMES` in the existing [chain metadata module](../../eth_defi/chain.py). Use the following allowlist for the initial implementation.

### Proposed mainnet coverage

Of the 47 entries in `CHAIN_NAMES`, 34 have a native gas token with a public USD quote. The table groups chains that share the same economic asset. Store each numeric chain ID separately in Python. Keep the ticker table limited to these 34 quoted mainnets. In `gasd_price.py`, map each ticker to the full provider key in `_DEFILLAMA_ASSET_KEYS: dict[str, str]`, adding the `coingecko:` prefix to each suffix below. All 15 keys returned quotes from DefiLlama on 5 December 2026. Sources include the [Ethereum chain metadata registry](https://chainid.network/chains.json) and the [DefiLlama price endpoint](https://coins.llama.fi/prices/current/coingecko:ethereum).

| Native ticker | Mainnets and chain IDs | DefiLlama key suffix |
| --- | --- | --- |
| ETH | Ethereum (1), Optimism (10), Unichain (130), ZKsync Era (324), GRVT (325), World Chain (480), Derive (957), Soneium (1868), Abstract (2741), MegaETH (4326), Robinhood (4663), Base (8453), Mode (34443), Arbitrum One (42161), Hemi (43111), Ink (57073), Linea (59144), Blast (81457), Katana (747474), Zora (7777777) | `ethereum` |
| BNB | BNB Smart Chain (56) | `binancecoin` |
| xDAI | Gnosis (100) | `xdai` |
| POL | Polygon PoS (137) | `polygon-ecosystem-token` |
| MON | Monad (143) | `monad` |
| S | Sonic (146) | `sonic-3` |
| TAC | TAC (239) | `tac` |
| HYPE | HyperEVM (999) | `hyperliquid` |
| MNT | Mantle (5000) | `mantle` |
| USDC | Arc (5042) | `usd-coin` |
| XPL | Plasma (9745) | `plasma` |
| CELO | Celo (42220) | `celo` |
| AVAX | Avalanche C-Chain (43114) | `avalanche-2` |
| BERA | Berachain (80094) | `berachain-bera` |
| PLUME | Plume (98866) | `plume` |

The repository uses ID 999 for HyperEVM. A numeric lookup in the public registry can also match a Wanchain testnet entry. Bind this ID explicitly to HYPE. Robinhood and Katana both document ETH as their gas token. GRVT’s registry entry lists ETH even though the exchange offers gas-free trading. The helper returns the asset price regardless of whether an application sponsors a transaction. [HyperEVM network details](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/hyperevm) · [Robinhood network configuration](https://docs.robinhood.com/chain/connecting/) · [Katana network information](https://docs.katana.network/katana/technical-reference/network-information/) · [GRVT exchange overview](https://help.grvt.io/en/articles/9588408-getting-started)

### Entries excluded from price resolution

| Registry entries | Reason |
| --- | --- |
| Tempo (4217) | Users pay fees in a selected stablecoin. The chain ID alone cannot identify the asset. [Tempo fee specification](https://docs.tempo.xyz/protocol/fees) |
| HyperEVM testnet (998), Ethereum Sepolia (11155111), Arbitrum Sepolia (421614), Base Sepolia (84532) | Test balances have no corresponding mainnet market price. |
| Hyperliquid legacy (645749) | The repository retains this historical ID. Use 999 for current HyperEVM pricing. |
| Solana (9992), Derive V3 (9993), Pacifica (9994), ApeX (9995), Hibachi (9997), Lighter (9998), Hypercore (9999) | These IDs identify the repository’s native datasets. Derive’s EVM chain has its own entry at 957. |

Reject unknown IDs before HTTP, including local development chains and Optimism Sepolia (11155420), which appears only in the sequencer configuration. Resolve provider keys from the curated mappings and avoid runtime discovery by ticker or numeric ID.

## Price request and failure behaviour

Add `USDollarPrice: TypeAlias = float` in [common types](../../eth_defi/types.py), with units documented. Have the public helper resolve the chain locally and delegate the single network read to a private `_fetch_gas_token_price` function. Use Requests with a 10-second timeout and call `raise_for_status()`. The [public DefiLlama Coins endpoint](https://coins.llama.fi/prices/current/coingecko:ethereum) accepts a provider asset key without credentials. A live ETH query returned a `coins` object keyed by that exact ID with numeric `price` and Unix-seconds `timestamp` fields.

Decode the body as JSON and validate that the root, `coins` and the entry for the exact requested ID are objects. Translate JSON decoding and payload validation failures into the documented contextual error. Require a finite positive numeric price and a valid observation timestamp. Define current as at most one hour old, allowing up to five minutes of forward clock skew. Compare Unix seconds directly using `time.time()`. Reject booleans and non-finite numbers in either numeric field before comparison, and return `float(price)`. Make these limits named module constants and document them in the Sphinx docstring. Fetch a fresh observation on each call. Use the market quote for stablecoin gas tokens as well.

Raise `ValueError` with the chain ID before HTTP for unsupported chains or assets. For a missing, malformed or stale quote, raise `ValueError` with the chain ID and provider asset key. Let Requests timeouts, connection errors and HTTP status errors propagate to the caller. Document these outcomes alongside the units and public endpoint.

## Verification and documentation

- Add focused tests in `tests/test_gasd_price.py` through the public helper. Patch the Requests call and the epoch clock at their use sites. Group cases with shared setup using pytest parametrisation. Assert the exact requested asset for Ethereum, Base and Polygon, and the USD value parsed from a representative provider response.
- Assert that a synthetic chain, testnet and unknown ID fail before HTTP. Exercise a non-JSON success response, malformed coins object, missing asset, invalid timestamp or price (including a boolean, zero and non-finite values), stale and future timestamps, HTTP 429 and a timeout.
- Check offline that every ticker-table chain belongs to `CHAIN_NAMES` and has a corresponding verified provider key. Check that the ticker table and the excluded chain IDs are disjoint.
- Add a Sphinx API stub under `docs/source/api/` and link it through the [API contents](../source/api/index.rst). Include an import example and describe supported chains by reference to the ticker table and its documented exceptions.
- Format the changed Python files and run `source .local-test.env && poetry run pytest tests/test_gasd_price.py`. Keep public REST availability outside the automated tests.
