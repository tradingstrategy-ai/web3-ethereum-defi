"""Strategy classifications for Morpho vaults."""

from eth_typing import HexAddress

from eth_defi.vault.strategy_tag import StrategyTag, lookup_strategy_tags

#: Morpho MetaMorpho vaults supply assets to Morpho lending markets by definition.
DEFAULT_STRATEGY_TAGS: frozenset[StrategyTag] = frozenset({StrategyTag.lending})

#: Address-specific classifications maintained by the vault categorisation skill.
STRATEGY_TAGS: dict[str, set[StrategyTag]] = {
    #: Vault: Presto USDC Forte (chain 1).
    #: Added: 2026-10-21.
    #: Decision material: Morpho live API identifies the curator; published collateral strategy supplies the additional tags.
    #: Sources:
    #: - https://app.morpho.org/ethereum/vault/0x68a65f315bcd3c3456d1368ff88bc661856548e1
    #: - https://www.linkedin.com/posts/presto-official_were-proud-to-announce-that-presto-is-now-activity-7488515573493190656-QRRJ
    "0x68a65f315bcd3c3456d1368ff88bc661856548e1": {StrategyTag.rwa, StrategyTag.rwa_lending},
    #: Vault: Birch Hill RWA USDC (chain 8453).
    #: Added: 2026-10-21.
    #: Decision material: Morpho live API identifies the curator; published collateral strategy supplies the additional tags.
    #: Sources:
    #: - https://app.morpho.org/base/vault/0xb038cf3e233b78225f6d350ac8319bec8457db4a
    #: - https://research.birchhill.io/p/birch-hills-first-onchain-product
    "0xb038cf3e233b78225f6d350ac8319bec8457db4a": {StrategyTag.rwa, StrategyTag.rwa_lending},
    #: Vault: SharpByte USDC High Yield (chain 143).
    #: Added: 2026-10-21.
    #: Decision material: Morpho live API identifies the curator; published collateral strategy supplies the additional tags.
    #: Sources:
    #: - https://app.morpho.org/monad/vault/0xf57e9898575fab80b0f2acde5443276bec8c542d
    "0xf57e9898575fab80b0f2acde5443276bec8c542d": {StrategyTag.rwa, StrategyTag.rwa_lending},
    #: Vault: Tenbin USDC (chain 1).
    #: Added: 2026-10-21.
    #: Decision material: Morpho live API identifies the curator; published collateral strategy supplies the additional tags.
    #: Sources:
    #: - https://app.morpho.org/ethereum/vault/0x7d4741ba166b21cf3168a9a0ea71388531c52ff7
    "0x7d4741ba166b21cf3168a9a0ea71388531c52ff7": {StrategyTag.fx, StrategyTag.rwa, StrategyTag.rwa_lending},
    #: Vault: syrupUSDC/USDC Morpho Looper (chain 1).
    #: Added: 2026-10-21.
    #: Decision material: Exact Yearn strategy address from the current official yvUSD report; underlying protocol names do not establish management.
    #: Sources:
    #: - https://curation.yearn.fi/report/yearn-yvusd/
    "0xf28dc8b6ded7e45f8cf84b9972487c8e1857a442": {StrategyTag.lending_looping},
    #: Vault: syrupUSDC/USDC Morpho Looper (chain 1).
    #: Added: 2026-10-21.
    #: Decision material: Exact Yearn strategy address from the current official yvUSD report; underlying protocol names do not establish management.
    #: Sources:
    #: - https://curation.yearn.fi/report/yearn-yvusd/
    "0x59b6c75eeb7dfe417505919c3e5a919b7c1b0773": {StrategyTag.lending_looping},
    #: Vault: stcUSD/USDC Pawn Broker Looper (chain 1).
    #: Added: 2026-10-21.
    #: Decision material: Exact Yearn strategy address from the current official yvUSD report; underlying protocol names do not establish management.
    #: Sources:
    #: - https://curation.yearn.fi/report/yearn-yvusd/
    "0xd362efc75ef1879f37a900823495f402cfdb0986": {StrategyTag.lending_looping},
    #: Vault: USDC Mix Yield Token (chain 1).
    #: Added: 2026-10-21.
    #: Decision material: Official chain-specific deployment table confirms the MYT address; DAO selects and rebalances yield strategies.
    #: Sources:
    #: - https://docs.alchemix.fi/dev/indexer-api
    #: - https://docs.alchemix.fi/user/tutorials/use-passive-myt
    "0x9b44efca3e2a707b63dc00ce79d646e5e5d24ba5": {StrategyTag.multistrategy},
    #: Vault: Arbitrum USDC Mix Yield Token (chain 42161).
    #: Added: 2026-10-21.
    #: Decision material: Official chain-specific deployment table confirms the MYT address; DAO selects and rebalances yield strategies.
    #: Sources:
    #: - https://docs.alchemix.fi/dev/indexer-api
    #: - https://docs.alchemix.fi/user/tutorials/use-passive-myt
    "0xeba62b842081cef5a8184318dc5c4e4aaca9f651": {StrategyTag.multistrategy},
    #: Vault: USDC Mix Yield Token (chain 8453).
    #: Added: 2026-10-21.
    #: Decision material: Official chain-specific deployment table confirms the MYT address; DAO selects and rebalances yield strategies.
    #: Sources:
    #: - https://docs.alchemix.fi/dev/indexer-api
    #: - https://docs.alchemix.fi/user/tutorials/use-passive-myt
    "0xb8befe5a6941ca4022a52042075ff269c3c67467": {StrategyTag.multistrategy},
    #: Vault: 3F x Steakhouse USDC on Ethereum.
    #: Added: 2026-08-24.
    #: Decision material: 3F describes its Morpho-powered lending vaults as
    #: lending stablecoins against RWAs.
    #: Sources:
    #: - https://3f.xyz/
    #: - https://app.morpho.org/ethereum/vault/0xBEEf3f3A04e28895f3D5163d910474901981183D/3f-x-steakhouse-usdc
    "0xbeef3f3a04e28895f3d5163d910474901981183d": {StrategyTag.rwa, StrategyTag.rwa_lending},
    #: Vault: Morini RLUSD Emerging Yield on Ethereum.
    #: Added: 2026-09-11 from the public vault metadata database.
    "0x810b29d043eb851ba4cf80b1b194ed5177e70958": {StrategyTag.fx},
    #: Vault: Morini USDC Emerging Yield on Ethereum.
    #: Added: 2026-09-11 from the public vault metadata database.
    "0x58e0f0b81576f23c5f002d949b2bb11a5d2714d6": {StrategyTag.fx},
}


#: Additional classifications restricted to reviewed deployments.
CHAIN_STRATEGY_TAGS: dict[tuple[int, str], set[StrategyTag]] = {
    #: Vault: Bitwise Premium RWA USDC (Arc).
    #: Added: 2026-12-24.
    #: Decision material: Preset collateral eligibility gives borrowers access
    #: to USDC against tokenised real-world assets.
    #: - https://bitwiseinvestments.com/newsroom/the-bitwise-premium-rwa-vault-papy-expands-to-arc-with-usdc-deposits
    (5042, "0x7610094b846657dcf166d59e42973db52c7015f9"): {StrategyTag.rwa, StrategyTag.rwa_lending},
    #: Vault: Dialectic RWA USDC (Arc).
    #: Added: 2026-12-24.
    #: Decision material: USDC lending against selected short-duration
    #: tokenised credit and other real-world asset collateral.
    #: - https://app.morpho.org/arc/vault/0x6bdfE1165D5165808d02dE05969c9a19e9b7cf30/dialectic-rwa-usdc
    (5042, "0x6bdfe1165d5165808d02de05969c9a19e9b7cf30"): {StrategyTag.rwa, StrategyTag.rwa_lending},
    #: Vault: sigmaETH (Morpho V2).
    #: Added: 2026-11-20.
    #: Decision material: The governance paper identifies this deployment
    #: and documents automated WETH allocation across Morpho Blue markets
    #: based on risk-adjusted yield and the allocation's effect on rates.
    #: Sources:
    #: - https://www.sigmalabs.fi/papers/lagoon-governance.pdf
    #: - https://app.morpho.org/ethereum/vault/0x6B833881A9f083aD2CCACF8c10ABC0dc151cBF32
    (1, "0x6b833881a9f083ad2ccacf8c10abc0dc151cbf32"): {
        StrategyTag.algorithmic_trading,
        StrategyTag.lending_optimisation,
    },
    #: Vault: Murmurr USDC Blue-Chip (chain 1).
    #: Added: 2026-11-10.
    #: Decision material: The official book links this exact diversified sleeve.
    #: Curator expertise selects markets alongside scored, rules-driven allocation.
    #: The allocator rotates lending exposure under liquidity and concentration limits.
    #: Sources:
    #: - https://murmurr.xyz/
    #: - https://docs.murmurr.xyz/how-it-works/allocator
    (1, "0x845339546d90e6e21fdb9638cc7d8d15ebb5e4ac"): {StrategyTag.discretionary_trading, StrategyTag.algorithmic_trading, StrategyTag.lending_optimisation},
    #: Vault: Murmurr USDC Frontier (chain 1).
    #: Added: 2026-11-10.
    #: Decision material: The official book links this exact diversified sleeve.
    #: Curator expertise selects markets alongside scored, rules-driven allocation.
    #: The allocator rotates lending exposure under liquidity and concentration limits.
    #: Sources:
    #: - https://murmurr.xyz/
    #: - https://docs.murmurr.xyz/how-it-works/allocator
    (1, "0x29ca54dd3ae9e43abb10880f5e08da439bf25f99"): {StrategyTag.discretionary_trading, StrategyTag.algorithmic_trading, StrategyTag.lending_optimisation},
    #: Vault: Murmurr USDC cbAssets (chain 8453).
    #: Added: 2026-11-10.
    #: Decision material: The official book links this exact diversified sleeve.
    #: Curator expertise selects markets alongside scored, rules-driven allocation.
    #: The allocator rotates lending exposure under liquidity and concentration limits.
    #: Sources:
    #: - https://murmurr.xyz/
    #: - https://docs.murmurr.xyz/how-it-works/allocator
    (8453, "0xcda5dbf58a016158ecd4a226109752cc3a627ec8"): {StrategyTag.discretionary_trading, StrategyTag.algorithmic_trading, StrategyTag.lending_optimisation},
}


def get_strategy_tags(address: HexAddress, chain_id: int | None = None) -> set[StrategyTag]:
    """Return automatic Morpho lending and any address-specific tags.

    Combine the lending default with reviewed mappings. Chain-scoped additions
    require a chain ID; legacy address-only callers retain their prior behaviour.

    :param address:
        Morpho vault address.
    :param chain_id:
        Deployment chain, required to include chain-scoped classifications.
    :return:
        A copy of the default lending tag plus any manually maintained tags.
    """
    return set(DEFAULT_STRATEGY_TAGS) | (lookup_strategy_tags(STRATEGY_TAGS, address) or set()) | CHAIN_STRATEGY_TAGS.get((chain_id, address.lower()), set())
