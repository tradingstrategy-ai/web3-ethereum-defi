# Vault minimum deposit source review

The manager reads the latest value through the vault adapter. The scanner
reads the same accessor at its observation block. Amounts use the
denomination token's units. Zero records a source-proven absence of a
vault-wide floor. An unknown result is published as `null`.

The review follows the deployed deposit entry point, including inherited
checks and configured routes. An explicit rejection of deposits that mint
zero shares can produce a rate-dependent floor. Account admission, available
capacity and successful transaction execution have separate checks.

## Verified coverage

| Protocol | Result and verified scope | Implementation and source links |
|---|---|---|
| aarnâ | `minDeposit()` for the reviewed, directly deployed âtvPTmax vault. | [aarnâ vault reader](../../eth_defi/erc_4626/vault_protocol/aarna/vault.py) |
| Aave | One-share floor for the reviewed Ethereum V4 Core USDC Spoke and Hub. V3 wrapper vaults remain unresolved. | [Aave vault reader](../../eth_defi/erc_4626/vault_protocol/aave/vault.py) |
| Accountable | The greatest available vault and strategy threshold, in denomination-token units. | [Accountable vault reader](../../eth_defi/erc_4626/vault_protocol/accountable/vault.py) |
| Altura | Zero for the directly deployed HyperEVM NavVault. | [Altura vault reader](../../eth_defi/erc_4626/vault_protocol/altura/vault.py) |
| Antarctic | Configurable USDT floor from the AMLP and AHLP managers. | [Antarctic vault reader](../../eth_defi/erc_4626/vault_protocol/antarctic/vault.py) |
| Arcadia | Synced one-share floor for the reviewed direct and wrapped Base senior tranches. | [Arcadia vault reader](../../eth_defi/erc_4626/vault_protocol/arcadia/vault.py) |
| Atoma | `MIN_DEPOSIT()` for the reviewed Arbitrum implementations. | [Atoma vault reader](../../eth_defi/erc_4626/vault_protocol/atoma/vault.py) |
| AUTO Finance | Rate-dependent amount for one raw share on the reviewed Arbitrum implementation. | [Autopool vault reader](../../eth_defi/erc_4626/vault_protocol/autopool/vault.py) |
| Avant | Amount that mints at least one raw share and satisfies the verified Avalanche savUSD vault's minimum total share supply. | [Avant vault reader](../../eth_defi/erc_4626/vault_protocol/avant/vault.py) |
| Buoy | `minDepositUsdc()` for verified HyperEVM clones with a reviewed request policy. | [Buoy vault reader](../../eth_defi/erc_4626/vault_protocol/buoy/vault.py) |
| cSigma | `minimumInvestmentLimit()` for the reviewed Ethereum V2 pool implementation. | [cSigma vault reader](../../eth_defi/erc_4626/vault_protocol/csigma/vault.py) |
| D2 Finance | Zero for the reviewed non-proxy Arbitrum `VaultV1Whitelisted` deployment. | [D2 vault reader](../../eth_defi/erc_4626/vault_protocol/d2/vault.py) |
| Ember | Rate-dependent floor for the reviewed Ethereum implementations that reject zero-share deposits. | [Ember vault reader](../../eth_defi/erc_4626/vault_protocol/ember/vault.py) |
| Ethena | Amount that mints positive shares and clears the minimum total supply for Ethereum sUSDe. | [Ethena vault reader](../../eth_defi/erc_4626/vault_protocol/ethena/vault.py) |
| Euler | One-share floor for the reviewed Ethereum and Base EVK implementations when no custom deposit hook applies. EulerEarn strategies can impose their own floors. | [Euler vault reader](../../eth_defi/erc_4626/vault_protocol/euler/vault.py) |
| Fluid | `minDeposit()` for reviewed Ethereum fUSDC and iUSDC lending tokens. | [Fluid vault reader](../../eth_defi/erc_4626/vault_protocol/fluid/vault.py) |
| Gearbox | Zero for the directly deployed Ethereum GHO PoolV3. | [Gearbox vault reader](../../eth_defi/erc_4626/vault_protocol/gearbox/vault.py) |
| Goat Protocol | Zero for the directly deployed Arbitrum Silo USDC Multistrategy vault. | [Goat vault reader](../../eth_defi/erc_4626/vault_protocol/goat/vault.py) |
| HypurrFi | Zero for the reviewed HyperEVM Fraxlend pair. | [HypurrFi vault reader](../../eth_defi/erc_4626/vault_protocol/hypurrfi/vault.py) |
| infiniFi | Zero for the reviewed immutable Ethereum siUSD vault. | [infiniFi vault reader](../../eth_defi/erc_4626/vault_protocol/infinifi/vault.py) |
| Infinit | Zero for the reviewed Arbitrum Apex manager, vault and receipt implementations. | [Infinit vault reader](../../eth_defi/erc_4626/vault_protocol/infinit/vault.py) |
| Inverse Finance | Amount that mints positive shares and clears the minimum total supply for Ethereum sDOLA. | [Inverse Finance vault reader](../../eth_defi/erc_4626/vault_protocol/inverse_finance/vault.py) |
| Lagoon | Zero for the reviewed v0.5.0 and v0.6.0 proxy implementations and legacy Base beacon routes. | [Lagoon vault reader](../../eth_defi/erc_4626/vault_protocol/lagoon/vault.py) |
| Maple | Positive-share floor for the reviewed Ethereum syrupUSDC and syrupUSDT pools, accounting for the pool's first-deposit share allocation. | [Maple vault reader](../../eth_defi/erc_4626/vault_protocol/maple/vault.py) |
| Morpho V1 | Zero for vaults created by the verified Ethereum, Base and Arbitrum MetaMorpho factories. | [Morpho V1 vault reader](../../eth_defi/erc_4626/vault_protocol/morpho/vault_v1.py) |
| Morpho V2 | Zero for reviewed Ethereum factory vaults without a liquidity adapter. A configured adapter needs its own verification. | [Morpho V2 vault reader](../../eth_defi/erc_4626/vault_protocol/morpho/vault_v2.py) |
| Return Finance | Zero for the directly deployed Optimism USDC vault, which uses the Panoptic adapter. | [Return Finance vault reader](../../eth_defi/erc_4626/vault_protocol/panoptic/vault.py) |
| Shift | `minDepositAmount()` for the reviewed Base and Arbitrum vaults. | [Shift vault reader](../../eth_defi/erc_4626/vault_protocol/shift/vault.py) |
| Shift DeFi | `minDepositAmount()` for the reviewed Liquid USDC implementation. | [Shift DeFi vault reader](../../eth_defi/erc_4626/vault_protocol/shift_defi/vault.py) |
| Silo | One-share floor for the reviewed Arbitrum borrowable deposit route when no relevant custom hook applies. | [Silo vault reader](../../eth_defi/erc_4626/vault_protocol/silo/vault.py) |
| Sky | Zero for the reviewed Ethereum sDAI, sUSDS and stUSDS deposit routes. | [Sky vault reader](../../eth_defi/erc_4626/vault_protocol/sky/vault.py) |
| Spark | Zero for the reviewed Ethereum spUSDC, spUSDT and spPYUSD V2 deposit route. | [Spark vault reader](../../eth_defi/erc_4626/vault_protocol/spark/vault.py) |
| Untangle Finance | Zero for the verified, directly deployed Arbitrum vault. | [Untangle vault reader](../../eth_defi/erc_4626/vault_protocol/untangle/vault.py) |
| Upshift | One-share floor for the reviewed Ethereum single-asset TokenizedAccount implementations. | [Upshift vault reader](../../eth_defi/erc_4626/vault_protocol/upshift/vault.py) |
| USDai | One-share floor including the initial locked allocation when applicable for reviewed Arbitrum sUSDai implementations. | [USDai vault reader](../../eth_defi/erc_4626/vault_protocol/usdai/vault.py) |
| Wildcat | Scaled-mint floor and any minimum from a verified Ethereum V2 open-term or fixed-term deposit hook. | [Wildcat market reader](../../eth_defi/erc_4626/vault_protocol/wildcat/vault.py) |
| wstGBP | `mintcost()` for the reviewed Ethereum deployment, in tGBP. | [wstGBP vault reader](../../eth_defi/wstgbp/vault.py) |
| Yearn V3 | One-share floor for clones of the reviewed implementation on Ethereum, Polygon, Base and Arbitrum. | [Yearn vault reader](../../eth_defi/erc_4626/vault_protocol/yearn/vault.py) |

## Unresolved rules

- CrystalClear and Singularity expose `minDeposit()` and `minDepositLimit()`
  in the bundled ABIs. The verified Solidity for the supported deployments'
  deposit validation was unavailable, so the getters alone do not establish
  their amount floors. [CrystalClear deployment](https://hyperscan.com/address/0x231f66c336512e897855420a2788B83e164C6Adf#code) · [Singularity deployment](https://basescan.org/address/0xdf71487381Ab5bD5a6B17eAa61FE2E6045A0e805#code)
- Dolomite's reviewed Arbitrum deposit path requires a nonzero change in the
  receiver's principal balance after depositing. The positive asset check
  alone cannot establish one floor across receivers. [Verified implementation](https://sourcify.dev/server/v2/contract/42161/0xf3Fc3C7dF2F4fbfC314C8f0dD2EAf96b03950a42?fields=all)
- OpenEden TBILL reads a different threshold for a sender's first deposit
  from the fee manager. The observed rule depends on the sender's history.
  [Verified TBILL implementation](https://sourcify.dev/server/v2/contract/1/0xc4545Bf80f935894CbE138D86b506923Dab7c048?fields=sources)
- The reviewed IPOR PlasmaVault realises management fees before it calculates
  deposit shares. Its pre-transaction preview alone does not establish the
  exact smallest amount that yields positive shares after that state change.
  [Verified PlasmaVault implementation](https://sourcify.dev/server/v2/contract/1/0x967fe60231ea5133f2c6516a3a14ae341c115286?fields=sources)
- The available T3tris deployment documentation and frontend ABI leave the
  amount check unresolved. [T3tris source research](../../eth_defi/erc_4626/vault_protocol/t3tris/README-t3tris.md#minimum-deposit-research)
- ERC-4626 and ERC-7540 describe deposit and request interfaces. Compatible
  deployments can impose different floors. [ERC-4626](https://eips.ethereum.org/EIPS/eip-4626) · [ERC-7540](https://eips.ethereum.org/EIPS/eip-7540)

## Other catalogue entries

These entries have no source-proven scalar minimum in the current catalogue.
Where a vault adapter is available, the common accessor returns `None`.

| Integration | Entries |
|---|---|
| ERC vault adapters | `aera`, `arcus`, `axis`, `barker`, `basevol`, `brink`, `bulla`, `cap`, `centrifuge`, `crystalclear`, `curvance`, `deltr`, `dolomite`, `domination_finance`, `eth_strategy`, `flying_tulip`, `forgeyields`, `forty_acres`, `foxify`, `frankencoin`, `frax`, `gains`, `harvest`, `hyperdrive_hl`, `hyperlend`, `ipor`, `k3`, `kiln`, `kiloex`, `liquid_royalty`, `llama_lend`, `maat`, `mainstreet`, `nara`, `nashpoint`, `nest`, `nova_markets`, `ostium`, `pallas`, `panoptic`, `pear`, `plutus`, `renalta`, `resolv`, `royco`, `rysk`, `sbold`, `secured_finance`, `sentiment`, `singularity`, `spectra`, `summer`, `superform`, `symbiotic`, `t3tris`, `teller`, `term_finance`, `threejane`, `tori`, `truefi`, `umami`, `usdd`, `usdx_money`, `vault_morpho`, `veranta`, `yieldfi`, `yieldnest`, `yo`, `yuzu_money`, `zerolend` |
| Tokenised funds | `asseto`, `fdit`, `franklin`, `kaio`, `kinexys`, `libeara`, `ondo`, `openeden`, `securitize`, `spiko`, `superstate`, `sygnum`, `theo`, `usyc`, `wisdomtree` |
| Other EVM adapters | `enzyme`, `gmx`, `mellow`, `midas`, `vault_street`, `velvet`, `yield_basis` |
| Detection entries | `astrolab`, `athena`, `baklava`, `gyroscope`, `peapods`, `reserve`, `sats_token` |
| Native venues and offchain adapters | `apex`, `derive`, `grvt`, `hibachi`, `hyperliquid`, `lighter`, `neutral_trade` |
| Generic standards | `generic_erc4626`, `generic_erc7540` |

## Refresh existing metadata

Use the [numbered migration runbook](../../.claude/docs/migration-scripts.md#production-runbook)
to preview and apply [migration 112](../../migration/scripts/112-vault-minimum-deposits.py)
with scanner writers stopped. The migration reads one block per chain and
updates the saved minimum for successful reads, including verified zeroes.
A completed read can clear a stale minimum when that route is unresolved.
Failed reads preserve the saved observation. Resume normal JSON publication
after applying the migration.
