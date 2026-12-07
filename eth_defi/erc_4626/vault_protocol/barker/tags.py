"""Maintained strategy classifications for Barker vaults."""

from eth_defi.vault.strategy_tag import StrategyTag

#: Reviewed Barker vaults keyed by chain ID and lowercase address.
CHAIN_STRATEGY_TAGS: dict[tuple[int, str], set[StrategyTag]] = {
    #: Vault: Barker H1 Vault on HyperEVM.
    #: Added: 2026-12-07.
    #: Decision material: Ten funded Hydromancer Reservoir snapshots showed a
    #: long HYPE spot position and an almost equal short HYPE perpetual position.
    #: Hyperliquid fills showed the short leg followed opposite spot fills within
    #: five seconds for 95% of perp fills. For the 3x tag, reconstruct both
    #: positions from Hyperliquid fills at 91 daily NAV checkpoints from
    #: 21 August to 6 December 2026. Mark each leg at its latest completed
    #: hourly close and divide gross exposure by vault NAV. The median is
    #: 2.83x. Eight Hydromancer snapshots in the same window use a different
    #: denominator, HyperCore account equity, and give a 2.77x median.
    #: The vault earned 2,238 USDC of net funding.
    #: Use the basis trade alias for carry trade. The spot and perpetual hedge earns
    #: funding carry, so omit the arbitrage and funding-rate arbitrage categories.
    #: On 7 December 2026, the Hyperliquid account reported 1,435.26 HYPE
    #: supplied as collateral and 1,135.22 USDC borrowed under portfolio margin.
    #: The lending tag describes the use of this borrowing facility.
    #: Staff pick added by maintainer request on 7 December 2026.
    #: Sources:
    #: - https://tradingstrategy.ai/vaults/barker-h1-vault?period=max
    #: - https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint
    #: - https://hyperliquid.gitbook.io/hyperliquid-docs/trading/portfolio-margin
    #: - https://hydromancer.xyz/docs/reservoir/schema-reference/snapshots
    (999, "0x54251e24e7e5dfc66c02ea02f41bcb2419380bad"): {
        StrategyTag.algorithmic_trading,
        StrategyTag.basis_trade,
        StrategyTag.delta_neutral,
        StrategyTag.lending,
        StrategyTag.leveraged_portfolio,
        StrategyTag.perpetual_futures,
        StrategyTag.portfolio_3x,
        StrategyTag.staff_pick,
    },
}


def get_strategy_tags(chain_id: int, address: str) -> set[StrategyTag] | None:
    """Resolve the reviewed Barker strategy by deployment.

    :param chain_id: Deployment chain ID.
    :param address: EVM vault address, accepting mixed case.
    :return: A fresh set of tags, or ``None`` for an unmapped deployment.
    """
    tags = CHAIN_STRATEGY_TAGS.get((chain_id, address.lower()))
    return set(tags) if tags is not None else None
