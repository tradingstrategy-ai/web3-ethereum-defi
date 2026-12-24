"""Maintained strategy classifications for Derive v3 native vaults.

Derive vaults may use options, perpetuals, spot or lending. For each mainnet
entry, record the source supporting its classification in a nearby comment.
Do not add testnet vaults. A missing entry means the strategy is unclassified.
"""

from eth_defi.vault.strategy_tag import StrategyTag

#: Mainnet synthetic vault address to reviewed strategy tags.
STRATEGY_TAGS: dict[str, set[StrategyTag]] = {
    #: Vault: fXRP Vault.
    #: Added: 2026-12-02.
    #: Decision material: Sells weekly XRP puts and covered calls. Premiums
    #: are limited while adverse XRP moves can produce larger losses.
    #: Sources:
    #: - https://app.derive.xyz/vaults/117554
    #: - https://x.com/DeriveXYZ/status/2127432395175735674
    "derive-v3-vault-117554": {StrategyTag.options, StrategyTag.negative_convexity},
    #: Vault: Altcoin Options MM by OrderX.
    #: Added: 2026-12-02.
    #: Decision material: Quotes altcoin options using live volatility estimates.
    #: Derive confirms that OrderX software adjusts the hedge after a fill.
    #: Sources:
    #: - https://app.derive.xyz/vaults/122172
    #: - https://x.com/DeriveXYZ/status/2127432395175735674
    "derive-v3-vault-122172": {StrategyTag.options, StrategyTag.market_making, StrategyTag.algorithmic_trading},
    #: Vault: Re7 BTC Options Overlay.
    #: Added: 2026-12-02.
    #: Decision material: Holds WBTC and sells short-dated bitcoin calls and
    #: puts. A large bitcoin move can cost more than the premiums collected.
    #: Sources:
    #: - https://app.derive.xyz/vaults/123282
    #: - https://x.com/DeriveXYZ/status/2127432395175735674
    "derive-v3-vault-123282": {StrategyTag.options, StrategyTag.btc_only, StrategyTag.negative_convexity},
    #: Vault: Unified - Cash Secured US Indices.
    #: Added: 2026-12-02.
    #: Decision material: Sells cash-secured weekly puts on two US equity
    #: indices. Losses on a sell-off can exceed the premiums collected.
    #: Source: https://app.derive.xyz/vaults/123905
    "derive-v3-vault-123905": {StrategyTag.options, StrategyTag.negative_convexity},
    #: Vault: Stratos Tilt.
    #: Added: 2026-12-02.
    #: Decision material: Takes long exposure when ether or bitcoin trends
    #: higher and sells weekly puts and covered calls.
    #: Source: https://app.derive.xyz/vaults/123984
    "derive-v3-vault-123984": {StrategyTag.options, StrategyTag.trend_following, StrategyTag.negative_convexity},
    #: Vault: Flippening.bet.
    #: Added: 2026-12-02.
    #: Decision material: Holds ether and sells weekly bitcoin calls against
    #: it. A sharp bitcoin rally can cost more than the premium received.
    #: Sources:
    #: - https://app.derive.xyz/vaults/124028
    #: - https://www.flippening.bet/
    "derive-v3-vault-124028": {StrategyTag.options, StrategyTag.negative_convexity},
    #: Vault: OrderX RWA Options MM.
    #: Added: 2026-12-14.
    #: Decision material: Quotes options on real-world assets using volatility
    #: estimates from traditional exchanges and automatically hedges price exposure.
    #: Sources:
    #: - https://app.derive.xyz/vaults/125620
    #: - https://tradingstrategy.ai/vaults/orderx-rwa-options-mm
    "derive-v3-vault-125620": {StrategyTag.options, StrategyTag.market_making, StrategyTag.algorithmic_trading},
    #: Vault: Flippening.money.
    #: Added: 2026-12-14.
    #: Decision material: Holds ether and sells weekly bitcoin calls. A sharp
    #: rise in bitcoin can make the payouts larger than the premiums.
    #: Sources:
    #: - https://www.flippening.money/
    #: - https://app.derive.xyz/vaults/125699
    "derive-v3-vault-125699": {StrategyTag.options, StrategyTag.negative_convexity},
}


def get_strategy_tags(address: str) -> set[StrategyTag] | None:
    """Return a copy of maintained tags, or ``None`` for unknown strategy.

    :param address: Mainnet native vault synthetic address.
    :return: Strategy tags or ``None`` when source evidence is insufficient.
    """
    tags = STRATEGY_TAGS.get(address.lower())
    return set(tags) if tags is not None else None
