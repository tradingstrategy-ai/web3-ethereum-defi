"""Maintained strategy classifications for Pallas vaults."""

from eth_defi.vault.strategy_tag import StrategyTag

#: Reviewed Pallas vaults keyed by chain ID and lowercase address.
#:
#: Pallas deployments are identified by chain and address, as in
#: :py:data:`eth_defi.erc_4626.vault_protocol.pallas.constants.PALLAS_VAULTS_BY_CHAIN`,
#: so a same-address contract on another chain never inherits a classification.
CHAIN_STRATEGY_TAGS: dict[tuple[int, str], set[StrategyTag]] = {
    #: Vault: Pallas Basis & Funding on Arbitrum.
    #: Added: 2026-12-21.
    #: Decision material: The strategy thesis describes one asset trading on
    #: several perpetual venues at different prices and funding rates, bought
    #: where it is cheap and sold where it is rich, with perpetual futures as
    #: the only instrument. The homepage states a target net delta of zero and
    #: names spread profit and net funding as the two return sources. The
    #: documentation lists perpetual futures on Hyperliquid and Lighter as the
    #: live venues and says the Pallas team develops the algorithm and manages
    #: trade execution. The same tag set is used for Vectis UltraX Arb in
    #: eth_defi/erc_4626/vault_protocol/accountable/tags.py, another
    #: cross-venue perpetual funding and basis strategy.
    #: Added by maintainer request on 21 December 2026:
    #: - Carry trade, through its basis trade alias. The vault is named Basis
    #:   & Funding, the thesis calls the strategy's earnings carry, and the
    #:   homepage pairs spot with a perpetual future as well as two perpetual
    #:   futures. No live spot venue is named.
    #: - Leveraged portfolio and its 3x tier. The thesis simulation runs three
    #:   times leverage on each side. The homepage example splits a deposit
    #:   equally between the long and the short venue, so gross exposure is
    #:   about 300% of equity. This is the simulated design and has not been
    #:   measured from live position snapshots, as the tags' definitions
    #:   normally require; Pallas does not publish the live vault's leverage.
    #: - Long/short portfolio. The simulated book holds about 11 assets, each
    #:   long on one venue and short on another. The enum normally omits this
    #:   tag for carry trades; it is kept here on the maintainer's instruction.
    #: Tags deliberately left out: rebalance cadence, because daily venue
    #: selection comes from the simulation and not from observed trading; high
    #: frequency, because the vault page's "HFT" label is a template shared
    #: with another vault and gives no trading pace; discretionary trading,
    #: because no source shows a person choosing or approving positions.
    #: Sources:
    #: - https://tradingstrategy.ai/vaults/pallas-basis-funding
    #: - https://app.pallas.fund/vault/basis-funding
    #: - https://app.pallas.fund/thesis/basis-funding
    #: - https://pallas.fund/
    #: - https://pallas.fund/docs/
    (42161, "0xc1d4534bf9520c4a8383b6103cb35113cfdfa3c1"): {
        StrategyTag.algorithmic_trading,
        StrategyTag.arbitrage,
        StrategyTag.basis_trade,
        StrategyTag.delta_neutral,
        StrategyTag.funding_rate_arbitrage,
        StrategyTag.leveraged_portfolio,
        StrategyTag.long_short_portfolio,
        StrategyTag.perpetual_futures,
        StrategyTag.portfolio_3x,
    },
}


def get_strategy_tags(chain_id: int, address: str) -> set[StrategyTag] | None:
    """Resolve the reviewed Pallas strategy by deployment.

    :param chain_id: Deployment chain ID.
    :param address: EVM vault address, accepting mixed case.
    :return: A fresh set of tags, or ``None`` for an unmapped deployment.
    """
    tags = CHAIN_STRATEGY_TAGS.get((chain_id, address.lower()))
    return set(tags) if tags is not None else None
