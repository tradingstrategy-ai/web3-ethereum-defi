"""Reviewed strategy tags for Shift DeFi deployments."""

from eth_defi.vault.strategy_tag import StrategyTag

SHIFT_DEFI_STRATEGY_TAGS: dict[str, set[StrategyTag]] = {
    #: Liquid USDC, reviewed 2026-12-01. Shift DeFi's Strategy Council
    #: approves allocation changes. The product lists Morpho stablecoin
    #: lending and Curve stablecoin liquidity strategies.
    #:
    #: - https://api.shiftdefi.com/vault-service/vault/1/0x1d71c888961c4600cf0e31f6196b4da7fe72e4b3
    #: - https://docs.shiftdefi.com/user-docs/governance-and-institutional-controls/the-strategy-council
    "0x1d71c888961c4600cf0e31f6196b4da7fe72e4b3": {
        StrategyTag.discretionary_trading,
        StrategyTag.multistrategy,
        StrategyTag.lending,
        StrategyTag.liquidity_provider,
        StrategyTag.market_making_amm,
        StrategyTag.amm_stablecoin,
    },
}
