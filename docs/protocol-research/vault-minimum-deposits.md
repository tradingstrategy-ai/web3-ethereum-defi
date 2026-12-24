# Vault minimum deposit source review

The manager reads the latest value through the vault adapter. The scanner's
30-day metadata tier reads the same accessor at its observation block when
the minimum is due. Amounts use the denomination token's units.
Zero records a source-proven absence of a
vault-wide floor. An unknown result is published as `null`.
JSON also exposes `minimum_deposit_raw` and `deposit_manager.min_deposit_raw`
as exact smallest-unit integer strings. Positive amounts require recorded
token decimals.

The review follows the deployed deposit entry point, including inherited
checks and configured routes. An explicit rejection of deposits that mint
zero shares can produce a rate-dependent floor. Account admission, available
capacity and successful transaction execution have separate checks.

## Native vault exports

Native collectors supply `minimum_deposit` and `minimum_deposit_raw` in the same
JSON as onchain vaults. Their verified investor app minimums use existing
collector data. Migration 112 also fills known values for legacy catalogue rows
from saved metadata, without additional API or RPC calls.

The official app bundles were inspected on 2 December 2026. A zero TVL on a
legacy Hyperliquid row can stand for missing data, so migration 112 skips those
rows and the next native merge uses the new observation. The CoreWriter
encoder's 5 USDC validation is a lower bound. The 10 USDC tier was verified in
the investor app.

| Protocol | Exported minimum | Source |
|---|---|---|
| Hyperliquid | 5 USDC, or 10 USDC when the saved TVL exceeds 100 million USD. Internal HLP child vaults and rows missing TVL export `null`. | [Official vault deposit form](https://app.hyperliquid.xyz/assets/VaultWithdrawModal-BSZuC2yf.js), [vault details API](https://hyperliquid.gitbook.io/Hyperliquid-docs/for-developers/api/info-endpoint) |
| Lighter | The investor app requires 5 USDC on Ethereum and 5 USDG on Robinhood. LLP uses the same deposit form with a separate staking-based capacity check. The signed mint route calculates principal from pool value and share supply. | [Ethereum investor form](https://app.lighter.xyz/assets/public-pool-DioaCbQ5.js), [Robinhood investor form](https://robinhoodchain.lighter.xyz/assets/public-pool-k0_i_aSp.js), [public pool rules](https://docs.lighter.xyz/trading/public-pools), [L2 mint circuit](https://github.com/elliottech/lighter-prover/blob/f323a76b95004f6aa41b2a28af525036393c3537/circuit/src/transactions/l2_mint_shares.rs#L150-L228) |
| GRVT | `null`. The vault facet requires a positive LP-token mint, which depends on strategy equity and supply. Published information on investment sizes leaves the exact USDT floor for each strategy unestablished. | [Vault facet](https://github.com/gravity-technologies/exchange-contract/blob/ba2bdc22b0b5e32cc10a170a8ee0a41b72ceef8b/contracts/exchange/facets/VaultFacet.sol#L197-L261), [Invest FAQ](https://grvt.io/exchange/strategies), [litepaper](https://help.grvt.io/en/articles/15942962-grvt-litepaper) |
| Hibachi | `null`. The protocol allows vault-specific minima and omits the amounts from public vault information. | [Vault rules](https://docs.hibachi.xyz/hibachi-docs/vaults/how-vaults-work), [vault information](https://data-api.hibachi.xyz/vault/info) |
| Derive | `null`. Requests use the configured deposit token and the shareholder schema leaves the amount floor unspecified. The shared dataset uses synthetic USD for accounting. | [Shareholder request](https://docs.derive.xyz/api-reference/vault-shareholders/privaterequest_vault_deposit), [vault creation](https://docs.derive.xyz/vaults/create-a-vault) |

## Verified coverage

| Protocol | Result and verified scope | Implementation and source links |
|---|---|---|
| 3Jane | One-share floor for the reviewed Ethereum sUSD3 implementations. The USD3 senior rule depends on the receiver. | [3Jane vault reader](../../eth_defi/erc_4626/vault_protocol/threejane/vault.py) |
| aarnâ | `minDeposit()` for the reviewed, directly deployed âtvPTmax vault. | [aarnâ vault reader](../../eth_defi/erc_4626/vault_protocol/aarna/vault.py) |
| Aave | Share floor for five reviewed Ethereum V4 Spokes and their Hubs. Eleven V3 wrappers use the amount that clears both wrapper and reserve share rounding. | [Aave vault reader](../../eth_defi/erc_4626/vault_protocol/aave/vault.py) |
| Accountable | The greater of the vault and strategy thresholds. Confirmed across 27 reviewed vaults on Ethereum, Monad, Arbitrum, Avalanche and Robinhood. | [Accountable vault reader](../../eth_defi/erc_4626/vault_protocol/accountable/vault.py) |
| Aera | One-share floor for the reviewed Ethereum WBTC strategy with the verified Yearn receiver and Aera hooks. | [Aera vault reader](../../eth_defi/erc_4626/vault_protocol/aera/vault.py) |
| AlphaPrimer | Fixed `MIN_DEPOSIT()` of 1 USDC for the reviewed Arbitrum implementation. | [AlphaPrimer vault reader](../../eth_defi/erc_4626/vault_protocol/alphaprimer/vault.py) |
| Altura | Zero for the directly deployed HyperEVM NavVault. | [Altura vault reader](../../eth_defi/erc_4626/vault_protocol/altura/vault.py) |
| Antarctic | Configurable USDT floor from the AMLP and AHLP managers. | [Antarctic vault reader](../../eth_defi/erc_4626/vault_protocol/antarctic/vault.py) |
| Arcadia | Synced one-share floor for the reviewed direct and wrapped senior tranches on Base, Optimism, Unichain and Robinhood. | [Arcadia vault reader](../../eth_defi/erc_4626/vault_protocol/arcadia/vault.py) |
| Asseto | Configurable ipUSD floor for the reviewed Soneium IP Vault queue. The reviewed HashKey AoABT manager exposes its USDT subscription threshold to connected clients. | [IP Vault reader](../../eth_defi/tokenised_fund/asseto/royalty.py), [AoABT reader](../../eth_defi/tokenised_fund/asseto/vault.py) |
| Atoma | `MIN_DEPOSIT()` returns 100 USDC for both Arbitrum vaults under five reviewed versions, including the upgrade observed at block 529403969. | [Atoma vault reader](../../eth_defi/erc_4626/vault_protocol/atoma/vault.py) |
| AUTO Finance | Rate-dependent amount for one raw share on the reviewed Arbitrum implementation. | [Autopool vault reader](../../eth_defi/erc_4626/vault_protocol/autopool/vault.py) |
| Avant | Amount that mints at least one raw share and satisfies the verified Avalanche savUSD vault's minimum total share supply. | [Avant vault reader](../../eth_defi/erc_4626/vault_protocol/avant/vault.py) |
| Axis | One-share floor for the reviewed Ethereum V2 proxy. The reviewed Plasma vault also requires total supply of at least one sUSDx after deposit. | [Axis vault reader](../../eth_defi/erc_4626/vault_protocol/axis/vault.py) |
| BaseVol | Fixed USDC entry cost for the four reviewed Base deposit-request routes when no fee-free ClearingHouse is configured. | [BaseVol vault reader](../../eth_defi/erc_4626/vault_protocol/basevol/vault.py) |
| Brink | Weighted raw USDe floor for the reviewed Mantle vault and Lendle strategies. Inactive, paused or frozen reserves have an unknown floor. | [Brink vault reader](../../eth_defi/erc_4626/vault_protocol/brink/vault.py) |
| Bulla Network | Zero for admitted callers of the reviewed Arbitrum PYUSD vault when its original redemption queue is empty. | [Bulla vault reader](../../eth_defi/erc_4626/vault_protocol/bulla/vault.py) |
| Buoy | `minDepositUsdc()` for verified HyperEVM clones with a reviewed request policy. | [Buoy vault reader](../../eth_defi/erc_4626/vault_protocol/buoy/vault.py) |
| CAP | Positive-share floor for the Ethereum AaveV3Lender and the reserve vault when it uses its reviewed Aave allocation. The older Morpho-first route remains unknown. | [CAP vault reader](../../eth_defi/erc_4626/vault_protocol/cap/vault.py) |
| Centrifuge | Zero for Base SPXA and deSPXA onchain deposit requests through the reviewed manager and hooks. | [Centrifuge vault reader](../../eth_defi/erc_4626/vault_protocol/centrifuge/vault.py) |
| cSigma | `minimumInvestmentLimit()` for the reviewed Ethereum V2 pool implementation. | [cSigma vault reader](../../eth_defi/erc_4626/vault_protocol/csigma/vault.py) |
| Curvance | One-share floor after simulating interest accrual for the reviewed Monad cAUSD vault. | [Curvance vault reader](../../eth_defi/erc_4626/vault_protocol/curvance/vault.py) |
| D2 Finance | Zero for the reviewed non-proxy Arbitrum `VaultV1Whitelisted` deployment. | [D2 vault reader](../../eth_defi/erc_4626/vault_protocol/d2/vault.py) |
| Deltr | Amount that mints positive shares and clears the minimum total supply for the reviewed Ethereum StakeddUSD implementation. | [Deltr vault reader](../../eth_defi/erc_4626/vault_protocol/deltr/vault.py) |
| Domination Finance | Zero for the earlier Base dfUSDC implementation and one-share floor for the reviewed upgrade. | [Domination Finance vault reader](../../eth_defi/erc_4626/vault_protocol/gains/vault.py) |
| Ember | One-share floor for four verified Ethereum implementations, including Ember YN, Pharos Alpha and Ember ETH. | [Ember vault reader](../../eth_defi/erc_4626/vault_protocol/ember/vault.py) |
| Ethena | Amount that mints positive shares and clears the minimum total supply for Ethereum sUSDe. | [Ethena vault reader](../../eth_defi/erc_4626/vault_protocol/ethena/vault.py) |
| ETH Strategy | Zero for the direct Ethereum ESPN vault, denominated in USDS. | [ETH Strategy vault reader](../../eth_defi/erc_4626/vault_protocol/eth_strategy/vault.py) |
| Euler | One-share floor on eleven verified EVK factory routes when the deposit operation has no hook. EulerEarn routes deposits through strategies with independent acceptance rules. | [Euler vault reader](../../eth_defi/erc_4626/vault_protocol/euler/vault.py) |
| Flying Tulip | Configurable ftUSD wrapper floor for reviewed sftUSD routes on Ethereum, BNB Chain and Sonic. The Ethereum ssftUSD route also requires positive shares. | [Flying Tulip vault reader](../../eth_defi/erc_4626/vault_protocol/flying_tulip/vault.py) |
| Fluid | Liquidity rounding floor for 18 direct lending tokens across six chains and the Ethereum Lite vault. The reader also accounts for the one-share rule where it applies. | [Fluid vault reader](../../eth_defi/erc_4626/vault_protocol/fluid/vault.py) |
| 40acres | Zero for the reviewed direct Base and Optimism vaults and the verified Avalanche Pharaoh and Blackhole proxy implementations. | [40acres vault reader](../../eth_defi/erc_4626/vault_protocol/forty_acres/vault.py) |
| ForgeYields | One-share floor for the reviewed Ethereum fyUSDC, fyETH and fyWBTC gateways. | [ForgeYields vault reader](../../eth_defi/erc_4626/vault_protocol/forgeyields/vault.py) |
| Frankencoin | Zero for four reviewed savings wrappers. Ethereum FCS reads the ZCHF amount needed to reach 1,000 ZCHF of reserve equity after depositing. | [Savings reader](../../eth_defi/erc_4626/vault_protocol/frankencoin/vault.py), [FCS reader](../../eth_defi/erc_4626/vault_protocol/frankencoin/shares.py) |
| Frax | Zero for three reviewed Fraxlend pairs and a one-share floor for the two direct sFRAX vaults. Ethereum sfrxUSD uses a quoted cross-chain deposit route. | [Frax vault readers](../../eth_defi/erc_4626/vault_protocol/frax/vault.py) |
| Gains Network | Zero for ten reviewed GToken proxies on Arbitrum, Polygon, Base and MegaETH when their verified implementation is active. | [Gains vault reader](../../eth_defi/erc_4626/vault_protocol/gains/vault.py) |
| Gearbox | Zero for eleven direct PoolV3 deployments and a one-share floor for nine others. The unmatched Base deployment remains unknown. | [Gearbox vault reader](../../eth_defi/erc_4626/vault_protocol/gearbox/vault.py) |
| Goat Protocol | Zero for nine verified Arbitrum deployments across Multistrategy and ReaperVaultERC4626. | [Goat vault reader](../../eth_defi/erc_4626/vault_protocol/goat/vault.py) |
| Harvest Finance | Zero for the verified Base USDC vault and 40 Acres strategy with invest-on-deposit disabled. The pausable Arbitrum vault delegates part of its deposit checks to its strategy. | [Harvest vault reader](../../eth_defi/erc_4626/vault_protocol/harvest/vault.py) |
| Hyperdrive | Zero for the verified HYPED staking proxy on HyperEVM. Five other registered vaults have unverified deposit implementations. | [Hyperdrive vault reader](../../eth_defi/erc_4626/vault_protocol/hyperdrive_hl/vault.py) |
| Hyperlend | Zero for the direct HyperEVM USDT0 lending pair backed by WHLP collateral. | [Hyperlend vault reader](../../eth_defi/erc_4626/vault_protocol/hyperlend/vault.py) |
| HypurrFi | Zero for thirteen verified direct HyperEVM Fraxlend pairs. | [HypurrFi vault reader](../../eth_defi/erc_4626/vault_protocol/hypurrfi/vault.py) |
| infiniFi | Zero for the reviewed immutable Ethereum siUSD vault. | [infiniFi vault reader](../../eth_defi/erc_4626/vault_protocol/infinifi/vault.py) |
| Infinit | Zero for the reviewed Arbitrum Apex manager, vault and receipt implementations. | [Infinit vault reader](../../eth_defi/erc_4626/vault_protocol/infinit/vault.py) |
| Inverse Finance | Amount that mints positive shares and clears the minimum total supply for Ethereum sDOLA. | [Inverse Finance vault reader](../../eth_defi/erc_4626/vault_protocol/inverse_finance/vault.py) |
| IPOR Fusion | One-share floor for the reviewed restricted Ethereum USDC clone without a deposit pre-hook, votes plugin or management fees. | [IPOR vault reader](../../eth_defi/erc_4626/vault_protocol/ipor/vault.py) |
| Kiln | One-share floor for the reviewed Ethereum DAI and Arbitrum USDC vaults with their verified connectors, zero deposit fee and sufficient existing share supply. | [Kiln vault reader](../../eth_defi/erc_4626/vault_protocol/kiln/vault.py) |
| K3 Capital | Zero for three reviewed direct wrappers and the reviewed Base MetaVault route. The Monad MetaVault's target remains unresolved. | [K3 vault reader](../../eth_defi/erc_4626/vault_protocol/k3/vault.py) |
| Lagoon | Zero for verified direct-proxy and beacon implementations across eight chains, including the historical Ethereum v0.5.2 route. The Base v1 compatibility fixture uses unverified code. | [Lagoon vault reader](../../eth_defi/erc_4626/vault_protocol/lagoon/vault.py) |
| Liquid Royalty | Zero for the verified Berachain ALAR SailOut, Junior and both reviewed Senior implementations. | [Liquid Royalty vault reader](../../eth_defi/erc_4626/vault_protocol/liquid_royalty/vault.py) |
| Llama Lend | The missing amount to reach 10,000 raw borrowed-token units for reviewed V1 clones. The verified Ethereum V2 wstGBP/crvUSD vault also requires a positive share mint. | [Llama Lend vault reader](../../eth_defi/erc_4626/vault_protocol/llama_lend/vault.py) |
| MAAT | Configurable USD₮0 floor for the reviewed public Arbitrum vault. The restricted strategy held assets with zero share supply and rounded deposits to zero. | [MAAT vault readers](../../eth_defi/erc_4626/vault_protocol/maat/vault.py) |
| Mainstreet Finance | Amount that mints positive shares and clears the minimum supply for two reviewed Ethereum msY implementations. The legacy Sonic rule remains unresolved. | [Mainstreet vault reader](../../eth_defi/erc_4626/vault_protocol/mainstreet/vault.py) |
| Maple | Positive-share floor for the reviewed Ethereum syrupUSDC and syrupUSDT pools, accounting for the pool's first-deposit share allocation. | [Maple vault reader](../../eth_defi/erc_4626/vault_protocol/maple/vault.py) |
| Morpho V1 | Zero for vaults created by eleven verified MetaMorpho factories across nine chains. | [Morpho V1 vault reader](../../eth_defi/erc_4626/vault_protocol/morpho/vault_v1.py) |
| Morpho V2 | Zero for vaults created by twelve verified factories when the liquidity adapter is unset. A configured adapter can impose its own rules. | [Morpho V2 vault reader](../../eth_defi/erc_4626/vault_protocol/morpho/vault_v2.py) |
| Nara | One-share floor and the minimum resulting share supply for the reviewed Ethereum NaraUSD+ proxy. | [Nara vault reader](../../eth_defi/erc_4626/vault_protocol/nara/vault.py) |
| NashPoint | Zero for the reviewed Arbitrum Node with swing pricing disabled or using the verified quoter. | [NashPoint vault reader](../../eth_defi/erc_4626/vault_protocol/nashpoint/vault.py) |
| Nest | One-share floor including deposit fees on the reviewed Avalanche, Base, Monad, Robinhood and Plume implementations. The World Chain previews reverted with `Paused()`. Arc remains unverified. | [Nest vault reader](../../eth_defi/erc_4626/vault_protocol/nest/vault.py) |
| Nova Markets | Zero for the Arbitrum Conviction Pool while the reproduced GToken runtime is active. | [Nova vault reader](../../eth_defi/erc_4626/vault_protocol/nova_markets/vault.py) |
| Ostium | Zero for the reviewed legacy direct deposit and V1.5 request routes on Arbitrum. | [Ostium vault reader](../../eth_defi/erc_4626/vault_protocol/gains/vault.py) |
| Pallas | Configurable USDT0 request floor for the reviewed HyperEVM Basis Trading HIP-3 and Directional Volatility vaults. | [Pallas vault reader](../../eth_defi/erc_4626/vault_protocol/pallas/vault.py) |
| Panoptic | Zero for the reviewed Base POPT-V1.1 USDC collateral-tracker clone. | [Panoptic vault reader](../../eth_defi/erc_4626/vault_protocol/panoptic/vault.py) |
| Peapods | Zero on the reviewed Ethereum USDC pair while its external vault is unset. The LendingAssetVault families have a stateful share floor. | [Generic ERC-4626 reader](../../eth_defi/erc_4626/vault.py) |
| Plutus | Zero for the two reviewed Arbitrum Hedge vault proxies while a verified implementation is active. | [Plutus vault reader](../../eth_defi/erc_4626/vault_protocol/plutus/vault.py) |
| Renalta | Zero for the direct Base USDC vault while it uses the reviewed MetaMorpho V1.1 child. | [Renalta vault reader](../../eth_defi/erc_4626/vault_protocol/renalta/vault.py) |
| Reserve Protocol | Zero for both reviewed implementations of the Ethereum Vote-Locked Reserve Rights vault. | [Generic ERC-4626 reader](../../eth_defi/erc_4626/vault.py) |
| Resolv | Smallest USR amount that mints a positive stUSR share in the reviewed Ethereum wstUSR route. An accepted amount can round down to zero wstUSR shares. | [Resolv vault reader](../../eth_defi/erc_4626/vault_protocol/resolv/vault.py) |
| Return Finance | Zero for the directly deployed Optimism USDC vault. The Ethereum Spark vault depends on a Uniswap swap after deposit, so its floor stays unknown. | [Return Finance vault reader](../../eth_defi/erc_4626/vault_protocol/panoptic/vault.py) |
| Rysk Premium | Zero for eight reviewed pools on Ethereum and HyperEVM. The current pool and accounting modules are checked before reporting the amount. | [Rysk vault reader](../../eth_defi/erc_4626/vault_protocol/rysk/vault.py) |
| Satoshi | Zero for the verified tBTC vault on its reviewed EVM deployments. The ratio between tracked assets and share supply ensures positive inputs mint shares. | [Generic ERC-4626 reader](../../eth_defi/erc_4626/vault.py) |
| sBOLD | Zero for the directly deployed Ethereum sBOLD vault. Small inputs may round to zero shares or be consumed by the deposit fee. | [sBOLD vault reader](../../eth_defi/erc_4626/vault_protocol/sbold/vault.py) |
| Secured Finance | One-share floor in JPYC when the Ethereum vault uses either reviewed TokenVault, controller and lending-market implementation tuple. | [Secured Finance vault reader](../../eth_defi/erc_4626/vault_protocol/secured_finance/vault.py) |
| Sentiment | One-share floor including simulated accrual for the reviewed HyperEVM SuperPool and Pool implementation. | [Sentiment vault reader](../../eth_defi/erc_4626/vault_protocol/sentiment/vault.py) |
| Shift | Configured base-token floor for three verified deposits. A sender's approved TVL and supply snapshot may require a higher amount to mint positive shares. | [Shift vault reader](../../eth_defi/erc_4626/vault_protocol/shift/vault.py) |
| Shift DeFi | `minDepositAmount()` for the reviewed Liquid USDC implementation. | [Shift DeFi vault reader](../../eth_defi/erc_4626/vault_protocol/shift_defi/vault.py) |
| Silo | One-share floor for the reviewed Arbitrum borrowable deposit route when no relevant custom hook applies. | [Silo vault reader](../../eth_defi/erc_4626/vault_protocol/silo/vault.py) |
| Singularity Finance | The Base USDC DynaVault accepts amounts strictly above `minDepositLimit()`. A positive limit needs one additional raw USDC unit. | [Singularity vault reader](../../eth_defi/erc_4626/vault_protocol/singularity/vault.py) |
| Sky | Zero for the reviewed Ethereum sDAI, sUSDS and stUSDS routes, including their denomination tokens and active proxy implementations. | [Sky vault reader](../../eth_defi/erc_4626/vault_protocol/sky/vault.py) |
| Spark | Zero for verified Savings V2 routes on Ethereum, Avalanche and Robinhood, and the reviewed legacy Ethereum sUSDC route through PSM and sUSDS. | [Spark vault reader](../../eth_defi/erc_4626/vault_protocol/spark/vault.py) |
| Spectra | One-share floor for the Ethereum USDN wrapper and the Monad EarnAUSD wrapper's verified Upshift deposit route. | [Spectra vault reader](../../eth_defi/erc_4626/vault_protocol/spectra/erc4626_wrapper_vault.py) |
| Static Aave USDC | One-share floor for the exact Arbitrum static aToken wrapper using its two reviewed Aave Pool versions. | [Generic ERC-4626 reader](../../eth_defi/erc_4626/vault.py) |
| Summer.fi | Zero for the directly deployed Arbitrum USDC FleetCommander and its constructor-created buffer. | [Summer.fi vault reader](../../eth_defi/erc_4626/vault_protocol/summer/vault.py) |
| Superform | Zero for requests through the reviewed WETH and USDC MetaVaults on Base. The shared reader covers the reviewed Arbitrum static aToken separately. | [Superform vault reader](../../eth_defi/erc_4626/vault_protocol/superform/vault.py) |
| Symbiotic | Zero for the reviewed Ethereum Keyrock USDC vault, delegator and adapter versions. | [Symbiotic vault reader](../../eth_defi/erc_4626/vault_protocol/symbiotic/vault.py) |
| Teller | Zero for activated pools using reviewed beacon implementations on Ethereum, Arbitrum, BNB Chain, Base, HyperEVM and Katana. The owner-only activation floor remains unknown. | [Teller vault reader](../../eth_defi/erc_4626/vault_protocol/teller/vault.py) |
| Tori Finance | Positive-share floor and the minimum resulting share supply for the two reviewed Ethereum strUSD implementations. | [Tori vault reader](../../eth_defi/erc_4626/vault_protocol/tori/vault.py) |
| TrueFi | One-share floor for the reviewed Arbitrum line of credit and its verified deposit controller while the line is active. The controller checks receiver eligibility separately. | [TrueFi vault reader](../../eth_defi/erc_4626/vault_protocol/truefi/vault.py) |
| Umami | One-share floor for the reviewed BTC-backed gmUSDC when deposits are enabled, the deposit hook is disabled, and the fee-aware preview confirms the amount. The ETH-backed preview reverted. | [Umami vault reader](../../eth_defi/erc_4626/vault_protocol/umami/vault.py) |
| Untangle Finance | Zero for the verified direct Arbitrum and Polygon deployments. | [Untangle vault reader](../../eth_defi/erc_4626/vault_protocol/untangle/vault.py) |
| Upshift | One-share floor for thirteen verified single-asset implementations across Ethereum, BNB Chain, Monad and Avalanche. Multi-asset routes depend on the input asset and configured converter. | [Upshift vault reader](../../eth_defi/erc_4626/vault_protocol/upshift/vault.py) |
| USDai | One-share floor for three verified Arbitrum sUSDai implementations, including any initial locked share allocation. | [USDai vault reader](../../eth_defi/erc_4626/vault_protocol/usdai/vault.py) |
| USDD | Zero for three reviewed Ethereum and BNB Chain savings contracts with immutable deposit dependencies. | [USDD vault reader](../../eth_defi/erc_4626/vault_protocol/usdd/vault.py) |
| USDX Money | One-share floor and the minimum resulting share supply for the verified StakedUSDX deployments on Ethereum, BNB Chain and Arbitrum. | [USDX Money vault reader](../../eth_defi/erc_4626/vault_protocol/usdx_money/vault.py) |
| VaultMorpho | Zero for the four reviewed Ethereum proxies that allocate through Morpho Blue. Their caps and market queues limit available capacity. | [VaultMorpho vault reader](../../eth_defi/erc_4626/vault_protocol/vault_morpho/vault.py) |
| Vault Street | `minMintRequestAmount()` in USDC for approved providers using the verified Ethereum primeUSD request manager. | [Vault Street vault reader](../../eth_defi/vault_street/vault.py) |
| Veranta | Zero for the reviewed Base Tranche implementations. The deposit cap limits available capacity. | [Veranta vault reader](../../eth_defi/erc_4626/vault_protocol/veranta/vault.py) |
| Wildcat | Scaled-mint floor and any minimum from a verified Ethereum V2 open-term or fixed-term deposit hook. | [Wildcat market reader](../../eth_defi/erc_4626/vault_protocol/wildcat/vault.py) |
| wstGBP | `mintcost()` for the reviewed Ethereum deployment, in tGBP. | [wstGBP vault reader](../../eth_defi/wstgbp/vault.py) |
| Yearn V3 | One-share floor for seven verified direct deployments and reviewed clone implementations across ten chains. Active automatic strategy allocation or an amount-aware deposit hook leaves the floor unresolved. | [Yearn vault reader](../../eth_defi/erc_4626/vault_protocol/yearn/vault.py) |
| YieldFi | Rate-dependent floor for the reviewed fee-free yUSD and vyUSD contracts on Ethereum, Base and Arbitrum. Wrappers must also clear the underlying token's share floor. | [YieldFi vault reader](../../eth_defi/erc_4626/vault_protocol/yieldfi/vault.py) |
| YieldNest | Zero for the reviewed Ethereum ynRWAx implementation with no hook or the verified pause-only hook. | [YieldNest vault reader](../../eth_defi/erc_4626/vault_protocol/yieldnest/vault.py) |
| Yo | Zero for yoUSD on Ethereum, Base, Arbitrum and Katana with a reviewed proxy implementation. | [Yo vault reader](../../eth_defi/erc_4626/vault_protocol/yo/vault.py) |
| Yuzu Money | Zero for the reviewed Plasma yzPP V1 and V2 implementations. V3 reads the configured `minDeposit()` in USDT0. | [Yuzu Money vault reader](../../eth_defi/erc_4626/vault_protocol/yuzu_money/vault.py) |
| ZeroLend | One-share USDC floor for the reviewed Ethereum Royco wrapper and StaticATokenLM route when the lending reserve can accept it. | [ZeroLend vault reader](../../eth_defi/erc_4626/vault_protocol/zerolend/vault.py) |

## Unresolved rules

- ApeX Omni's [Protocol Vault launch terms](https://www.apex.exchange/ar-SA/blog/detail/Introducing-Protocol-Vaults-on-ApeX-Omni-Stable-Returns-Backed-by-Real-Fees)
  stated that purchases must exceed 10 USDT for the first official vault.
  The [official listing API](https://omni.apex.exchange/api/v3/vault/official-vaults)
  leaves the live minimum field blank. The native integration exports platform
  rows without an onchain deposit manager or an established minimum increment.
- The reviewed Astrolab Base strategy delegates deposits to verified
  [`StrategyV5Agent`](https://basescan.org/address/0xa8973d3a983157163e58c02683ed18ae0c7f990a#code).
  Its deposit preview and capacity reads reverted because the strategy's
  balance was below its claimable fees at the checked blocks. The exposed
  `minLiquidity` setting applies to seeding and withdrawals.
- Arcus BTC and HOOD share a verified Robinhood beacon. Neither observed
  pToken implementation has verified deposit source, so the floor remains
  unknown. [Arcus vault reader](../../eth_defi/erc_4626/vault_protocol/arcus/vault.py)
- Athena Finance's historical catalogue classification uses the vault's name.
  The reviewed Metis staking and governance contracts do not identify the
  deployed vault behind that record. Its denomination-token floor is unknown.
  [Metis launch documentation](https://www.metis.io/blog/introducing-athena-finance-on-metis-a-next-gen-defi-yield-aggregator)
- Baklava's reviewed Base vault had deposits disabled, zero assets and
  nonzero supply at the checked blocks. Its deposit preview divided by
  zero. The current amount floor remains unknown.
  [Verified AerodromeStrategyVault](https://basescan.org/address/0x1547be4771200084a8e361f80fbf7ab1b6c640fd#code)
- Barker H1 uses an implementation whose verified source is unavailable.
  The published Barker contracts cover a different product and leave
  H1's request floor unresolved. [Barker H1 reader](../../eth_defi/erc_4626/vault_protocol/barker/vault.py)
- CrystalClear exposes `minDeposit()`. The exact source for the shared
  HyperEVM implementation was unavailable for checking all the deposit
  validation branches. [CrystalClear vault reader](../../eth_defi/erc_4626/vault_protocol/crystalclear/vault.py)
- Fidelity FDIT is a supply-only share token. Its distributor applies a
  waivable initial subscription minimum offchain. The verified dispatcher
  exposes no asset-denominated deposit route.
  [FDIT reader](../../eth_defi/tokenised_fund/fdit/vault.py)
- Foxify's Sonic vault disables public ERC-4626 deposits. Its verified
  restricted route takes a caller-selected share bound.
  [Foxify vault reader](../../eth_defi/erc_4626/vault_protocol/foxify/vault.py)
- Franklin issues BENJI and iBENJI shares through authorised managers.
  The fund applies minimum investment terms through its offchain
  subscription workflow.
  [Franklin fund reader](../../eth_defi/tokenised_fund/franklin/vault.py)
- KAIO CASHx applies investor-specific holdings and top-up checks in the
  active subscription modules. The share-token adapter has no denomination
  token for that route. [KAIO vault reader](../../eth_defi/tokenised_fund/kaio/vault.py)
- Kinexys JLTXX and MONY use an issuer-only mint for subscriptions processed
  through Morgan Money. JLTXX's published initial minimum is waivable and
  applies to opening the account. [Kinexys vault reader](../../eth_defi/tokenised_fund/kinexys/vault.py)
- KiloEx's four registered BNB Chain and Base vaults share two implementation
  bytecodes. Available sources describe earlier audited code and the live
  proxy wrappers. Both matching deposit implementations remain unverified.
  [KiloEx vault reader](../../eth_defi/erc_4626/vault_protocol/kiloex/vault.py)
- The generic ERC-7540 reader has no deployment-independent floor.
  Implementations control deposit-request amounts and claim-share conversion.
  [ERC-7540 specification](https://eips.ethereum.org/EIPS/eip-7540)
- Generic ERC-4626 deposit paths require deployment-specific validation.
  This standard exposes an upper capacity limit and a share quote.
  [ERC-4626 specification](https://eips.ethereum.org/EIPS/eip-4626)
- Gyroscope’s official sGYD vaults transfer GYD before minting shares.
  The reviewed Ethereum, Arbitrum and Optimism GYD implementations pause
  all token transfers, so those vaults have no usable floor at the observed
  blocks. The older Arbitrum entry belongs to a test deployment.
  [Official deployments](https://github.com/gyrostable/sgyd/blob/19717fcd783ee295e677c5d3bbc1d92c0e5cba7d/docs/deployed-addresses.md), [paused Ethereum token](https://etherscan.io/address/0x511cc903377ef0fffc10434a8eaa06e63e563471#code), [paused Arbitrum token](https://arbiscan.io/address/0xe3d633fbbd137c78e188d3e8358d4e7747361645#code), [paused Optimism token](https://optimistic.etherscan.io/address/0x0f19cf6c3c7e480183dcfac919a0c6f90d667579#code), [test deployment commit](https://github.com/gyrostable/sgyd/commit/0ee5ecfe5566203e4ee48dc21e81f723500d0726)
- Dolomite's reviewed Arbitrum deposit path requires a nonzero change in the
  receiver's principal balance after depositing. The positive asset check
  alone cannot establish one floor across receivers. [Dolomite vault reader](../../eth_defi/erc_4626/vault_protocol/dolomite/vault.py)
- GMX takes multiple input assets and can require a first deposit to mint
  a configured minimum in GM or GLV shares. Its USDC reporting denomination
  does not establish a common input floor. [GMX vault reader](../../eth_defi/gmx/vault.py)
- Enzyme Blue applies fund-specific fee and policy hooks before checking the
  user's share minimum. Enzyme Onyx's configured handlers can take assets
  other than the reporting token. [Blue vault reader](../../eth_defi/enzyme/blue_vault.py), [Onyx vault reader](../../eth_defi/enzyme/onyx_vault.py)
- Ondo's verified USDY and OUSG instant managers apply USD thresholds
  after converting each accepted payment token. The adapter reports synthetic
  USD NAV and has no common denomination-token amount for those subscriptions.
  [Ondo vault reader](../../eth_defi/tokenised_fund/ondo/vault.py)
- OpenEden TBILL reads a different threshold for a sender's first deposit
  from the fee manager. The observed rule depends on the sender's history.
  [OpenEden vault reader](../../eth_defi/tokenised_fund/openeden/vault.py)
- The verified Libeara ULTRA managers enforce a configurable amount in raw
  collateral units. The manager ABI does not expose the collateral address
  and the adapter has no denomination token for the route. [Libeara vault reader](../../eth_defi/tokenised_fund/libeara/vault.py)
- Mellow's reviewed Lido Earn USD deployment accepts positive USDC requests
  in its asynchronous queue and requires positive net shares in the
  synchronous queue. [Mellow vault reader](../../eth_defi/mellow/vault.py)
- Midas's reviewed Ethereum mTBILL and mBASIS issuance vaults apply
  account-dependent thresholds to minted tokens after pricing and fees. The
  floor depends on the payment route and the sender's first-deposit status or
  exemption. [Midas vault reader](../../eth_defi/midas/vault.py)
- Neutral Trade's reviewed EVM feeders use the Accountable adapter. The
  native Solana integration uses the provider data API, and its public SDK
  does not establish the deployed v1 program's deposit validation. [Neutral Trade SDK and IDL](https://docs.neutral.trade/for-distribution-partners/api-and-sdk-and-idl)
- IPOR BDUSD updates asset balances through a deposit pre-hook and realises
  management fees before calculating shares. Its regular preview does not
  reproduce those state changes. [IPOR vault reader](../../eth_defi/erc_4626/vault_protocol/ipor/vault.py)
- Pear's four reviewed vaults follow a shared HyperEVM beacon. The audit
  mentions 10 USDC, and a match to either deployed implementation remains
  unconfirmed. [Pear vault reader](../../eth_defi/erc_4626/vault_protocol/pear/vault.py)
- The available T3tris deployment documentation and frontend ABI leave the
  amount check unresolved. [T3tris source research](../../eth_defi/erc_4626/vault_protocol/t3tris/README-t3tris.md#minimum-deposit-research)
- Royco WrappedVault delegates to its underlying vault. Royco tranche
  deposits rely on caller admission and kernel allocation, so the reviewed
  share preview does not establish a common amount floor.
  [Royco vault readers](../../eth_defi/erc_4626/vault_protocol/royco/vault.py)
- Securitize's reviewed Ethereum BUIDL token issues shares through a
  compliance-gated issuer. This adapter has no denomination-token deposit
  route for the fund. [Securitize vault reader](../../eth_defi/tokenised_fund/securitize/vault.py)
- Spiko's reviewed tokens mint ERC-20 shares under issuer control. The
  prospectus states subscription minimums in dealing currencies, and the
  adapter exposes no denomination-token deposit route. [Spiko vault reader](../../eth_defi/tokenised_fund/spiko/vault.py)
- Superstate USTB rejects subscriptions that round down to zero shares. The
  amount depends on the selected stablecoin and its fee, and the adapter
  exposes no single denomination token. [Superstate vault reader](../../eth_defi/tokenised_fund/superstate/vault.py)
- Sygnum's reviewed FILQ tokens issue shares through permissioned contracts.
  The USD 100,000 initial investment applies to eBanking subscriptions. The
  adapter exposes no denomination-token deposit route. [Sygnum vault reader](../../eth_defi/tokenised_fund/sygnum/vault.py)
- The reviewed Term Finance strategy processes matured repo tokens and
  deposits idle assets into a Yearn vault. Its own share preview omits the
  nested deposit, whose amount depends on that cleanup.
  [Term Finance vault reader](../../eth_defi/erc_4626/vault_protocol/term_finance/vault.py)
- Theo thBILL applies a minimum share supply after basket deposits. At the
  reviewed blocks, USDC was the basket's accounting unit and a TToken was
  the sole accepted asset. [Theo vault reader](../../eth_defi/tokenised_fund/theo/vault.py)
- The registered Ethereum USYC Teller rejects deposits yielding zero shares.
  The fee deducted before share conversion depends on the caller's fee
  schedule and daily activity. [USYC vault reader](../../eth_defi/tokenised_fund/usyc/vault.py)
- The reviewed Velvet portfolio on Base accepts a basket of token amounts.
  Its batch route swaps the caller's selected asset into the basket and
  checks the requested share output. The adapter exposes no common
  denomination token. [Velvet vault reader](../../eth_defi/velvet/vault.py)
- WisdomTree WTGXX uses compliance-gated issuance by a registrar. Investors
  settle subscriptions with the issuer, and the adapter exposes no
  denomination-token deposit route. [WisdomTree vault reader](../../eth_defi/tokenised_fund/wisdomtree/vault.py)
- YieldBasis deposits depend on caller-selected debt and collateral, and the
  pool's post-deposit share supply. The adapter reports a synthetic USD
  denomination. [YieldBasis vault reader](../../eth_defi/yield_basis/vault.py)

## Refresh existing metadata

Use the [numbered migration runbook](../../.claude/docs/migration-scripts.md#production-runbook)
to preview and apply [migration 112](../../migration/scripts/112-vault-minimum-deposits.py)
with scanner writers stopped. The migration reads one block per chain and
updates the saved minimum for successful reads, including verified zeroes.
A successful read also starts the 30-day cache lifetime.
A completed read can clear a stale minimum when that route is unresolved.
Failed reads preserve the saved observation. Resume normal JSON publication
after applying the migration.
