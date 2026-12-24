"""Maintained strategy classifications for Hyperliquid native vaults."""

from eth_defi.hyperliquid.constants import HYPERCORE_CHAIN_ID
from eth_defi.vault.podcast_tags import add_podcast_available_tag
from eth_defi.vault.strategy_tag import StrategyTag, combine_strategy_tags

#: Most Hyperliquid native vaults trade perpetual futures.
DEFAULT_STRATEGY_TAGS: frozenset[StrategyTag] = frozenset({StrategyTag.perpetual_futures})

#: These Hyperliquid products are documented as spot-only vaults, so the native
#: perpetual-futures default does not apply. Keep the exception explicit and
#: address-scoped.
NON_PERPETUAL_VAULTS: frozenset[str] = frozenset(
    {
        #: Vault: Stratwise Multi-Asset Public.
        #: Added: 2026-08-31.
        #: Decision material: Stratwise and the Trading Strategy vault page
        #: describe this as a spot-only, no-leverage strategy.
        #: Sources:
        #: - https://stratwise.ai/
        #: - https://tradingstrategy.ai/vaults/stratwise-multi-asset-public
        "0x0ff219ac20596b457558341bc410bc7a08a1394c",
    }
)

#: Address-specific strategy classifications maintained in addition to the
#: native perpetual-futures default. Addresses are lowercase.
STRATEGY_TAGS: dict[str, set[StrategyTag]] = {
    #: Vault: +convexity on Hypercore (9999).
    #: Added: 2026-11-15.
    #: Decision material: The maintainer explicitly assigned positive convexity,
    #: algorithmic trading and directional trading. The current Trading Strategy
    #: page and Hyperliquid vaultDetails response confirm this deployment's
    #: identity. vaultDetails describes it only as "+convexity", so the strategy
    #: classifications are maintainer-supplied, not inferred from its name.
    #: Updated: 2026-11-16. Maintainer explicitly assigned Bitcoin-only trading;
    #: identity reconfirmed on the current Trading Strategy vault page.
    #: Sources:
    #: - https://tradingstrategy.ai/vaults/convexity?period=max
    #: - https://app.hyperliquid.xyz/vaults/0x5661a070eb13c7c55ac3210b2447d4bea426cbf5
    #: - https://api.hyperliquid.xyz/info (vaultDetails, checked 2026-11-15)
    "0x5661a070eb13c7c55ac3210b2447d4bea426cbf5": {
        StrategyTag.btc_only,
        StrategyTag.positive_convexity,
        StrategyTag.algorithmic_trading,
        StrategyTag.directional_trading,
    },
    #: Vault: Bunny on Hypercore (9999).
    #: Added: 2026-11-09.
    #: Decision material: Maintainer requested the high-frequency, high-win-rate
    #: classification, paired with its required algorithmic trading tag.
    #: The current Hyperliquid vaultDetails response confirms this address is
    #: Bunny, described as "Bunny finance". No measured win rate or
    #: latency-based HFT capability is asserted.
    #: Updated: 2026-11-09. Maintainer assigned Bitcoin-only trading.
    #: Updated: 2026-11-13. Maintainer assigned Martingale-like trading.
    #: Sources:
    #: - https://app.hyperliquid.xyz/vaults/0x5ce0ce4387679de0335a3e8a1c9a7abb4f150a71
    #: - https://api.hyperliquid.xyz/info (vaultDetails, checked 2026-11-09)
    #: Updated: 2026-11-20. Selected by Trading Strategy staff.
    "0x5ce0ce4387679de0335a3e8a1c9a7abb4f150a71": {
        StrategyTag.staff_pick,
        StrategyTag.btc_only,
        StrategyTag.algorithmic_trading,
        StrategyTag.high_frequency_high_win_rate,
        StrategyTag.martingale_like,
    },
    #: Vault: PF1.
    #: Added: 2026-11-13.
    #: Decision material: Maintainer assigned Martingale-like and
    #: high-frequency, high-win-rate trading, paired with the required
    #: algorithmic trading tag; identity verified in the current Hyperliquid
    #: vault metadata database.
    #: Sources:
    #: - https://app.hyperliquid.xyz/vaults/0xa1b6d8efbcb2fb750a84dbc05649fa4968034f04
    #: - https://stats-data.hyperliquid.xyz/Mainnet/vaults
    #: Updated: 2026-11-20. Selected by Trading Strategy staff.
    "0xa1b6d8efbcb2fb750a84dbc05649fa4968034f04": {
        StrategyTag.staff_pick,
        StrategyTag.algorithmic_trading,
        StrategyTag.high_frequency_high_win_rate,
        StrategyTag.martingale_like,
    },
    #: Vault: Titan Vault on Hypercore (9999).
    #: Added: 2026-11-09.
    #: Decision material: Maintainer requested the high-frequency, high-win-rate
    #: classification, paired with its required algorithmic trading tag.
    #: The current Hyperliquid vaultDetails response confirms this address is
    #: Titan Vault. No measured win rate or latency-based HFT capability is asserted.
    #: Sources:
    #: - https://app.hyperliquid.xyz/tradeHistory/0x4b0eab9444a75a03f1ef340c8beac737afa5ab09
    #: - https://api.hyperliquid.xyz/info
    #: Updated: 2026-11-20. Selected by Trading Strategy staff.
    "0x4b0eab9444a75a03f1ef340c8beac737afa5ab09": {
        StrategyTag.staff_pick,
        StrategyTag.algorithmic_trading,
        StrategyTag.high_frequency_high_win_rate,
    },
    #: Vault: FuturAI Labs - High Sharpe, Low Volatility.
    #: Added: 2026-11-09. The operator documents an automated mean-reversion
    #: strategy. Hyperliquid vaultDetails specifies long-only exposure and
    #: a maximum of 1.5x leverage for this deployment.
    #: Updated: 2026-11-09. The maintainer requested high-frequency, high-win-rate
    #: classification; no measured win rate or latency-based HFT is asserted.
    #: Updated: 2026-11-13. Maintainer assigned Martingale-like trading.
    #: Sources:
    #: - https://www.futurailabs.xyz/#strategy
    #: - https://www.futurailabs.xyz/app.js?v=10
    #: - https://api.hyperliquid.xyz/info (vaultDetails for each address)
    #: Updated: 2026-11-20. Selected by Trading Strategy staff.
    "0xb65dd7c56afbf3b272ab5fc49be44b47dca18003": {
        StrategyTag.staff_pick,
        StrategyTag.algorithmic_trading,
        StrategyTag.high_frequency_high_win_rate,
        StrategyTag.mean_reversion,
        StrategyTag.directional_trading,
        StrategyTag.martingale_like,
    },
    #: Vault: FuturAI Labs - High Sharpe, Medium Volatility.
    #: Added: 2026-11-09. Selected by Trading Strategy staff on 2026-11-20.
    #: Updated: 2026-12-05. Both books reached at least 5% of equity in all 40
    #: archived snapshots from 5 to 12 November. Median gross exposure across
    #: 41 reconstructed checkpoints from 30 November to 5 December was 268%
    #: of equity. The live 5 December book held 18 longs and 21 shorts.
    #: The maintainer assigned Daily rebalance based on the recurring 08:01 UTC
    #: multi-market session. Additional sessions reduced the median gap across
    #: all qualifying bursts to 19.1 hours over 30 days.
    #: Sources:
    #: - https://tradingstrategy.ai/vaults/futurai-labs-high-sharpe-medium-volatility
    #: - https://api.hyperliquid.xyz/info (account state, fills and equity)
    #: - https://www.futurailabs.xyz/#strategy (automated execution)
    #: - docs/protocol-research/futurai-labs-curator.md
    "0x53375ca9a649f337d83d0834fec0db97640a2a06": {
        StrategyTag.staff_pick,
        StrategyTag.algorithmic_trading,
        StrategyTag.long_short_portfolio,
        StrategyTag.leveraged_portfolio,
        StrategyTag.daily_rebalance,
    },
    #: Vault: Breaking (closed), operated by the same FuturAI Labs leader.
    #: Added: 2026-11-09. Its vaultDetails describes catching breakouts on daily
    #: timeframes. This supports directional trend trading, but does not
    #: establish automation or the branded vaults' mean-reversion strategy.
    #: Sources:
    #: - https://stats-data.hyperliquid.xyz/Mainnet/vaults
    #: - https://api.hyperliquid.xyz/info (vaultDetails)
    #: Updated: 2026-11-20. Selected by Trading Strategy staff.
    "0xbefed76a71682b1dc48cca5a10f397cbc492a216": {
        StrategyTag.staff_pick,
        StrategyTag.directional_trading,
        StrategyTag.trend_following,
    },
    # The following position statistics use the Hyperliquid HF archive
    # (hyperliquid-vaults-hf.duckdb), 13 October to 11 November 2026 UTC.
    # Exposure and concentration figures are in the freqtrade-strategies
    # research output data/hyperliquid-ls-vault-pilot/snapshot-risk.csv.
    # The maintainer assigns algorithmic trading to all ten vaults in this review.
    #: Vault: HyperNeutral #1 on Hypercore (9999).
    #: Added: 2026-11-14.
    #: Updated: 2026-11-19. Added algorithmic trading, diversified low-exposure, unlevered portfolio and daily rebalance tags.
    #: Decision material: The maintainer originally assigned long-short portfolio.
    #: The operator describes a market-neutral strategy.
    #: In the 13 October to 11 November 2026 Hyperliquid snapshots, median
    #: gross exposure was 69% of equity across median books of 49 longs and
    #: 57 shorts. The five largest positions accounted for 28% of gross at the median.
    #: Daily rebalance: the median gap between multi-market rebalance starts was
    #: 24.00 hours across 31 bursts, within the inclusive 22 to 26 hour range.
    #: Sources:
    #: - docs/protocol-research/hyperliquid-long-short-vaults.md (rebalance timing, 13 October to 11 November 2026)
    #: - https://tradingstrategy.ai/vaults/hyperneutral-1
    #: - https://app.hyperliquid.xyz/vaults/0x8bb033130be354eed1110ce7228d7095f001d9fe
    #: - https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1794 (archived position comparison)
    #: Updated: 2026-11-20. Selected by Trading Strategy staff.
    "0x8bb033130be354eed1110ce7228d7095f001d9fe": {StrategyTag.staff_pick, StrategyTag.algorithmic_trading, StrategyTag.long_short_portfolio, StrategyTag.diversified_low_exposure_long_short_portfolio, StrategyTag.unlevered_portfolio, StrategyTag.daily_rebalance},
    #: Vault: Edge & Hedge on Hypercore (9999).
    #: Added: 2026-11-19.
    #: Decision material: The operator describes a quantitative
    #: delta-neutral long-short strategy. The archive shows simultaneous
    #: exposure throughout the 30-day review, with median books of 26 long
    #: and 28 short markets.
    #: Median gross exposure was 299% of equity from 13 October to 11 November 2026,
    #: within the 280% to 320% band for the 3x portfolio tag.
    #: The median gap between multi-market rebalance starts was 61.5 hours across 11 bursts.
    #: Sources:
    #: - docs/protocol-research/hyperliquid-long-short-vaults.md (rebalance timing)
    #: - https://app.hyperliquid.xyz/vaults/0x060d01aa996003b3731a992462d7f0ba68bf3b04
    #: - https://api.hyperliquid.xyz/info (vaultDetails and clearinghouseState)
    #: - https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1794#issuecomment-7010734163 (position comparison)
    #: Updated: 2026-11-20. Selected by Trading Strategy staff.
    "0x060d01aa996003b3731a992462d7f0ba68bf3b04": {StrategyTag.staff_pick, StrategyTag.algorithmic_trading, StrategyTag.long_short_portfolio, StrategyTag.leveraged_portfolio, StrategyTag.portfolio_3x, StrategyTag.two_and_half_days_rebalance},
    #: Vault: Quantitative Market Neutral Strategy on Hypercore (9999).
    #: Added: 2026-11-19.
    #: Decision material: The operator describes a systematic market-neutral
    #: mandate. The archive shows broad, near-balanced long and short books
    #: in every reviewed snapshot, with median exposures of 18% and 19% of
    #: equity. Median books held 74 longs and 94 shorts. At the median, the
    #: five largest positions accounted for 14% of gross exposure.
    #: Median gross exposure was 37% of equity over the review period.
    #: Daily rebalance: the median gap between multi-market rebalance starts was
    #: 24.02 hours across 15 bursts, within the inclusive 22 to 26 hour range.
    #: Bursts started on 15 of 30 days and the 90th-percentile gap was 64.8 hours.
    #: Sources:
    #: - docs/protocol-research/hyperliquid-long-short-vaults.md (rebalance timing, 13 October to 11 November 2026)
    #: - https://app.hyperliquid.xyz/vaults/0x14ecb3f4932522b8d508fa6e237e2746a4999feb
    #: - https://api.hyperliquid.xyz/info (vaultDetails and clearinghouseState)
    #: - https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1794 (archived position comparison)
    "0x14ecb3f4932522b8d508fa6e237e2746a4999feb": {StrategyTag.algorithmic_trading, StrategyTag.long_short_portfolio, StrategyTag.diversified_low_exposure_long_short_portfolio, StrategyTag.unlevered_portfolio, StrategyTag.daily_rebalance},
    #: Vault: Abs Return Sophon Quant on Hypercore (9999).
    #: Added: 2026-11-19.
    #: Decision material: The operator describes a long-short portfolio of
    #: liquid crypto assets. Both sides reached 5% of equity in 97% of the
    #: reviewed snapshots, with median books of nine long and 16 short
    #: markets.
    #: Median gross exposure was 41% of equity over the review period.
    #: Daily rebalance: the median gap between multi-market rebalance starts was
    #: 24.00 hours across 30 bursts, within the inclusive 22 to 26 hour range.
    #: Sources:
    #: - docs/protocol-research/hyperliquid-long-short-vaults.md (rebalance timing, 13 October to 11 November 2026)
    #: - https://app.hyperliquid.xyz/vaults/0x35d92bd6571d0bdc5413250b28692e6be905d67b
    #: - https://api.hyperliquid.xyz/info (vaultDetails and clearinghouseState)
    #: - https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1794#issuecomment-7010734163 (position comparison)
    "0x35d92bd6571d0bdc5413250b28692e6be905d67b": {StrategyTag.algorithmic_trading, StrategyTag.long_short_portfolio, StrategyTag.unlevered_portfolio, StrategyTag.daily_rebalance},
    #: Vault: AceVault Hyper01 on Hypercore (9999).
    #: Added: 2026-11-19.
    #: Decision material: The operator describes going long high-quality
    #: assets and shorting underperforming altcoins. The archived positions
    #: show material exposure on both sides throughout the review, with
    #: median books of eight long and 58 short markets.
    #: Median gross exposure was 202.25% of equity from 13 October to 11 November
    #: 2026, within the 180% to 220% band for the 2x portfolio tag.
    #: Sources:
    #: - docs/protocol-research/hyperliquid-long-short-vaults.md
    #: - https://app.hyperliquid.xyz/vaults/0x9e02aca9865e1859bb7865f6f64801e804a173df
    #: - https://api.hyperliquid.xyz/info (vaultDetails and clearinghouseState)
    #: - https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1794#issuecomment-7010734163 (position comparison)
    "0x9e02aca9865e1859bb7865f6f64801e804a173df": {StrategyTag.algorithmic_trading, StrategyTag.long_short_portfolio, StrategyTag.leveraged_portfolio, StrategyTag.portfolio_2x},
    #: Vault: Orbit Value Strategies on Hypercore (9999).
    #: Added: 2026-11-19.
    #: Decision material: The operator describes systematic value trading.
    #: The long-short classification comes from the persistent two-sided
    #: positions, with median exposures of 55% of equity long and 49% short.
    #: Median gross exposure was 102% of equity over the review period.
    #: The median gap between multi-market rebalance starts was 61.5 hours across 10 bursts.
    #: Sources:
    #: - docs/protocol-research/hyperliquid-long-short-vaults.md (rebalance timing, 13 October to 11 November 2026)
    #: - https://app.hyperliquid.xyz/vaults/0x115849ce84370f25cadcf0d348510d73837e1aa5
    #: - https://api.hyperliquid.xyz/info (vaultDetails and clearinghouseState)
    #: - https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1794#issuecomment-7010734163 (position comparison)
    "0x115849ce84370f25cadcf0d348510d73837e1aa5": {StrategyTag.algorithmic_trading, StrategyTag.long_short_portfolio, StrategyTag.unlevered_portfolio, StrategyTag.two_and_half_days_rebalance},
    #: Vault: Symphony on Hypercore (9999).
    #: Added: 2026-11-19.
    #: Decision material: The operator describes a multi-strategy
    #: market-neutral mandate. The archive shows sustained long and short
    #: exposure, with median books of 48 long and 92 short markets.
    #: At the median, five positions accounted for 49% of gross exposure.
    #: Median gross exposure was 79% of equity over the review period.
    #: Daily rebalance: the median gap between multi-market rebalance starts was
    #: 24.00 hours across 30 bursts, within the inclusive 22 to 26 hour range.
    #: Sources:
    #: - docs/protocol-research/hyperliquid-long-short-vaults.md (rebalance timing, 13 October to 11 November 2026)
    #: - https://app.hyperliquid.xyz/vaults/0x9114a5161f18739ced233190861ea275c8b3a99b
    #: - https://api.hyperliquid.xyz/info (vaultDetails and clearinghouseState)
    #: - https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1794#issuecomment-7010734163 (position comparison)
    "0x9114a5161f18739ced233190861ea275c8b3a99b": {StrategyTag.algorithmic_trading, StrategyTag.long_short_portfolio, StrategyTag.unlevered_portfolio, StrategyTag.daily_rebalance},
    #: Vault: Long HYPE & BTC | Short Garbage on Hypercore (9999).
    #: Added: 2026-11-19.
    #: Decision material: The operator describes a HYPE and BTC long book
    #: against a short basket of high-valuation, high-emission tokens. The
    #: observed portfolio consistently held both sides, with a median of 36
    #: short markets.
    #: Median gross exposure was 216.46% of equity from 13 October to 11 November
    #: 2026, within the 180% to 220% band for the 2x portfolio tag.
    #: Sources:
    #: - docs/protocol-research/hyperliquid-long-short-vaults.md
    #: - https://app.hyperliquid.xyz/vaults/0xac26cf5f3c46b5e102048c65b977d2551b72a9c7
    #: - https://api.hyperliquid.xyz/info (vaultDetails and clearinghouseState)
    #: - https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1794#issuecomment-7010734163 (position comparison)
    "0xac26cf5f3c46b5e102048c65b977d2551b72a9c7": {StrategyTag.algorithmic_trading, StrategyTag.long_short_portfolio, StrategyTag.leveraged_portfolio, StrategyTag.portfolio_2x},
    #: Vault: Buyback Spread Engine on Hypercore (9999).
    #: Added: 2026-11-19.
    #: Decision material: The operator describes trading valuation gaps
    #: among DeFi buyback tokens. The archive shows offsetting books with a
    #: median of five markets on each side and gross exposure of about four
    #: times equity.
    #: Median gross exposure was 391% of equity from 13 October to 11 November 2026.
    #: Sources:
    #: - https://app.hyperliquid.xyz/vaults/0xce71894b42f5c31a6ae6ca4fb77441c68ab15086
    #: - https://api.hyperliquid.xyz/info (vaultDetails and clearinghouseState)
    #: - https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1794#issuecomment-7010734163 (position comparison)
    #: Updated: 2026-11-20. Selected by Trading Strategy staff.
    "0xce71894b42f5c31a6ae6ca4fb77441c68ab15086": {StrategyTag.staff_pick, StrategyTag.algorithmic_trading, StrategyTag.long_short_portfolio, StrategyTag.leveraged_portfolio},
    #: Vault: Passivbot Canon on Hypercore (9999).
    #: Added: 2026-11-01.
    #: Decision material: The project README links this exact reference vault
    #: as running its long-only configuration. Its contrarian limit-order
    #: market making, grid/trailing entries and exits, and averaging into price
    #: falls support algorithmic, directional, mean-reversion and
    #: orderbook market-making tags. The maintainer explicitly requested the
    #: high-frequency, high-win-rate classification; no measured win rate or
    #: latency-based HFT capability is asserted.
    #: Updated: 2026-11-13. Maintainer assigned Martingale-like trading.
    #: Updated: 2026-11-14. Removed grid trading at the maintainer's request.
    #: Sources:
    #: - https://github.com/enarjord/passivbot
    #: - https://github.com/enarjord/passivbot/blob/master/docs/config.bot.md
    #: - https://tradingstrategy.ai/vaults/passivbot-canon
    #: - https://app.hyperliquid.xyz/vaults/0x490af7d4a048a81db0f677517ed6373565b42349
    #: - https://api.hyperliquid.xyz/info
    #: Updated: 2026-11-20. Selected by Trading Strategy staff.
    "0x490af7d4a048a81db0f677517ed6373565b42349": {
        StrategyTag.staff_pick,
        StrategyTag.algorithmic_trading,
        StrategyTag.high_frequency_high_win_rate,
        StrategyTag.directional_trading,
        StrategyTag.mean_reversion,
        StrategyTag.market_making,
        StrategyTag.market_making_clob,
        StrategyTag.martingale_like,
    },
    #: Vault: Agent RockSteady.
    #: Added: 2026-10-30.
    #: Decision material: NuWealth.ai identifies this vault and states that
    #: its perpetual futures strategies run by fixed rules. AI tools help build
    #: and test strategies but do not make live trading decisions.
    #: Sources:
    #: - https://nuwealth.ai/check
    #: - https://nuwealth.ai/risk
    #: - https://app.hyperliquid.xyz/vaults/0xd321ad79041bdad719ba5ff42fe950e1977df439
    "0xd321ad79041bdad719ba5ff42fe950e1977df439": {StrategyTag.algorithmic_trading},
    #: Vault: drkmttr.
    #: Added: 2026-08-30.
    #: Decision material: The public vault description calls the strategy
    #: hybrid and identifies market-making automation. This supports the
    #: algorithmic trading and market-making classifications.
    #: Sources:
    #: - https://tradingstrategy.ai/vaults/drkmttr
    #: - https://app.hyperliquid.xyz/vaults/0xc179e03922afe8fa9533d3f896338b9fb87ce0c8
    "0xc179e03922afe8fa9533d3f896338b9fb87ce0c8": {
        StrategyTag.algorithmic_trading,
        StrategyTag.liquidity_provider,
        StrategyTag.market_making,
        StrategyTag.market_making_clob,
        StrategyTag.multistrategy,
    },
    #: Vault: pmalt.
    #: Added: 2026-08-17.
    #: Decision material: Maintainer classification marks pmalt's former
    #: Hyperliquid strategy as algorithmic trading and pair trading.
    #: Updated: 2026-10-27. The latest 2,000 aggregated public fills cover
    #: 2026-07-15 to 2026-10-15. Reconstructing complete, gap-free, non-flipping
    #: position round trips gives 104 profitable closes out of 110 after trading
    #: fees, before funding, with a median holding time of about one hour. Typical
    #: wins are small relative to the largest losing position, supporting
    #: high-frequency, high-win-rate trading. Incomplete positions are excluded
    #: from that sample statistic; it is not an account-wide win rate.
    #: Updated: 2026-11-13. Maintainer removed the high-frequency, high-win-rate
    #: classification above and assigned discretionary trading.
    #: Sources:
    #: - eth_defi/data/feeds/curators/pmalt.yaml
    #: - https://app.hyperliquid.xyz/vaults/0x4dec0a851849056e259128464ef28ce78afa27f6
    #: - https://app.lighter.xyz/public-pools/281474976552918
    #: - https://api.hyperliquid.xyz/info
    #: - https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint
    "0x4dec0a851849056e259128464ef28ce78afa27f6": {
        StrategyTag.algorithmic_trading,
        StrategyTag.pair_trading,
        StrategyTag.discretionary_trading,
    },
    #: Vault: Hyperliquidity Provider (HLP).
    #: Added: 2026-08-17.
    #: Decision material: Hyperliquid describes HLP as a community-owned vault
    #: that provides liquidity through multiple market-making strategies.
    #: Sources:
    #: - https://app.hyperliquid.xyz/vaults/0xdfc24b077bc1425ad1dea75bcb6f8158e10df303
    #: - https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/vaults
    "0xdfc24b077bc1425ad1dea75bcb6f8158e10df303": {
        StrategyTag.liquidity_provider,
        StrategyTag.market_making,
        StrategyTag.market_making_clob,
    },
    #: Vault: Growi HF.
    #: Added: 2026-08-17.
    #: Decision material: The published vault description explicitly says it
    #: employs a quantitative, mean-reversion strategy and is fully automated.
    #: Updated: 2026-10-26. Maintainer assigned high-frequency, high-win-rate
    #: trading; identity verified in the current vault metadata database.
    #: Updated: 2026-11-13. Maintainer assigned Martingale-like trading.
    #: Sources:
    #: - https://app.hyperliquid.xyz/vaults/0x1e37a337ed460039d1b15bd3bc489de789768d5e
    #: - https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint
    "0x1e37a337ed460039d1b15bd3bc489de789768d5e": {
        StrategyTag.algorithmic_trading,
        StrategyTag.high_frequency_high_win_rate,
        StrategyTag.mean_reversion,
        StrategyTag.martingale_like,
    },
    #: Vault: Growi HF-2.
    #: Added: 2026-10-26.
    #: Decision material: Maintainer assigned high-frequency, high-win-rate
    #: trading to this live Growi variant; identity verified in current metadata.
    #: Sources:
    #: - ~/.tradingstrategy/vaults/vault-metadata-db.pickle
    #: - https://app.hyperliquid.xyz/vaults/0x9b5b1931fa5838a891973f9877c7648c93ee80cc
    "0x9b5b1931fa5838a891973f9877c7648c93ee80cc": {StrategyTag.algorithmic_trading, StrategyTag.high_frequency_high_win_rate},
    #: Vault: Cold Process.
    #: Added: 2026-10-26.
    #: Decision material: Maintainer assigned high-frequency, high-win-rate
    #: trading; identity verified in the current vault metadata database.
    #: Updated: 2026-11-13. Maintainer assigned Martingale-like trading.
    #: Sources:
    #: - ~/.tradingstrategy/vaults/vault-metadata-db.pickle
    #: - https://app.hyperliquid.xyz/vaults/0xc3b1bf1f1e6fb8161ef4dc2f34e2c56f70b94b11
    #: Updated: 2026-11-20. Selected by Trading Strategy staff.
    "0xc3b1bf1f1e6fb8161ef4dc2f34e2c56f70b94b11": {
        StrategyTag.staff_pick,
        StrategyTag.algorithmic_trading,
        StrategyTag.high_frequency_high_win_rate,
        StrategyTag.martingale_like,
    },
    #: Vault: BitRocket.
    #: Added: 2026-10-26.
    #: Decision material: Maintainer assigned high-frequency, high-win-rate
    #: trading; identity verified in the current vault metadata database.
    #: Updated: 2026-11-09. Maintainer assigned Bitcoin-only trading; the
    #: current Hyperliquid vaultDetails response confirms this vault identity.
    #: Updated: 2026-11-13. Maintainer assigned Martingale-like trading.
    #: Sources:
    #: - ~/.tradingstrategy/vaults/vault-metadata-db.pickle
    #: - https://app.hyperliquid.xyz/vaults/0xa415c4ded17cac76a1d81a54d9f4aeb48ffd4dd0
    #: - https://api.hyperliquid.xyz/info (vaultDetails, checked 2026-11-09)
    #: Updated: 2026-11-20. Selected by Trading Strategy staff.
    "0xa415c4ded17cac76a1d81a54d9f4aeb48ffd4dd0": {
        StrategyTag.staff_pick,
        StrategyTag.algorithmic_trading,
        StrategyTag.high_frequency_high_win_rate,
        StrategyTag.btc_only,
        StrategyTag.martingale_like,
    },
    #: Vault: Gen Wealth Algo.
    #: Added: 2026-08-17.
    #: Decision material: The Hyperliquid vault description explicitly says
    #: "Trend-following algo trading majors & alts".
    #: Sources:
    #: - https://app.hyperliquid.xyz/vaults/0xdda7f4805dfdf145a74cd68992d90780f73cf6c7
    #: - https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint
    "0xdda7f4805dfdf145a74cd68992d90780f73cf6c7": {
        StrategyTag.algorithmic_trading,
        StrategyTag.trend_following,
    },
    #: Vault: Opportunistic Fund 1.
    #: Added: 2026-08-17.
    #: Decision material: The Hyperliquid vault description explicitly says
    #: "Discretionary trend following with a contrarian twist".
    #: Sources:
    #: - https://app.hyperliquid.xyz/vaults/0xfb7b73ff7c93f5552541de37454ffa0f8b76462a
    #: - https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint
    "0xfb7b73ff7c93f5552541de37454ffa0f8b76462a": {
        StrategyTag.discretionary_trading,
        StrategyTag.trend_following,
    },
    #: Vault: S&P MA375 Alpha Vault.
    #: Added: 2026-08-17.
    #: Decision material: The Hyperliquid vault description explicitly says
    #: "MA375 Trend-Following" and describes automated execution.
    #: Sources:
    #: - https://app.hyperliquid.xyz/vaults/0x1b03878805333a0e13d7eea4abdfa2d97977c448
    #: - https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint
    "0x1b03878805333a0e13d7eea4abdfa2d97977c448": {
        StrategyTag.algorithmic_trading,
        StrategyTag.trend_following,
    },
    #: Vault: Super Trend Following.
    #: Added: 2026-08-17.
    #: Decision material: The Hyperliquid vault description explicitly says
    #: "Trend-Following Strategy".
    #: Sources:
    #: - https://app.hyperliquid.xyz/vaults/0x6b13de56131bfa2256e2dcd64b67c38272c72318
    #: - https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint
    "0x6b13de56131bfa2256e2dcd64b67c38272c72318": {StrategyTag.trend_following},
    #: Vault: Tera Liquid.
    #: Added: 2026-08-17.
    #: Decision material: The Hyperliquid vault description explicitly says it
    #: uses "systematic trend-following strategies" for major cryptocurrencies.
    #: Sources:
    #: - https://app.hyperliquid.xyz/vaults/0x15a141990fc6591838646467273c41c92999772f
    #: - https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint
    "0x15a141990fc6591838646467273c41c92999772f": {
        StrategyTag.algorithmic_trading,
        StrategyTag.trend_following,
    },
    #: Vault: SOL/BTC Neutral.
    #: Added: 2026-08-18.
    #: Decision material: The current Hyperliquid description calls this a
    #: market-neutral relative-value strategy and explicitly says it uses
    #: statistical mean-reversion signals. This supports statistical
    #: arbitrage classification.
    #: Sources:
    #: - https://app.hyperliquid.xyz/vaults/0xf085dbd3f4cda645be4884c9d4c1af9cd1303591
    #: - https://api.hyperliquid.xyz/info
    #: - https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint
    #: - eth_defi/hyperliquid/vault.py
    "0xf085dbd3f4cda645be4884c9d4c1af9cd1303591": {StrategyTag.statistical_arbitrage},
    #: Vault: [ Signal Fusion] Conservative Growth.
    #: Added: 2026-08-18.
    #: Decision material: The current Hyperliquid description explicitly
    #: describes a statistical long/short strategy with zero leverage. The
    #: statistical long/short construction supports statistical arbitrage
    #: classification.
    #: Sources:
    #: - https://app.hyperliquid.xyz/vaults/0xdb25411e42659d910136dbe9c0f8330d952b5df8
    #: - https://api.hyperliquid.xyz/info
    #: - https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint
    #: - eth_defi/hyperliquid/vault.py
    "0xdb25411e42659d910136dbe9c0f8330d952b5df8": {StrategyTag.statistical_arbitrage},
    #: Vault: ETHbotic.
    #: Added: 2026-08-18.
    #: Decision material: The current vault description explicitly says it
    #: uses advanced automation and smart grid strategies, supporting
    #: algorithmic grid trading.
    #: Sources:
    #: - https://app.hyperliquid.xyz/vaults/0x30f14b7169c657a03d0b6c722b969bee04b8f642
    #: - https://api.hyperliquid.xyz/info
    "0x30f14b7169c657a03d0b6c722b969bee04b8f642": {
        StrategyTag.algorithmic_trading,
        StrategyTag.grid_trading,
    },
    #: Vault: Gizbar Gird.
    #: Added: 2026-08-18.
    #: Decision material: The current vault description explicitly says it
    #: runs long-only grid strategies on trending assets, supporting
    #: directional grid trading.
    #: Sources:
    #: - https://app.hyperliquid.xyz/vaults/0xbe9ee55bc95b43b6a31bad63d5934492b99c6a87
    #: - https://api.hyperliquid.xyz/info
    "0xbe9ee55bc95b43b6a31bad63d5934492b99c6a87": {
        StrategyTag.directional_trading,
        StrategyTag.grid_trading,
    },
    #: Vault: Gucky_1coin_1dot5x.
    #: Added: 2026-08-18.
    #: Decision material: The current vault description explicitly calls the
    #: strategy reverse grid trading, using dollar-cost averaging and
    #: multiple re-entries.
    #: Sources:
    #: - https://app.hyperliquid.xyz/vaults/0xd2f03635901956b950737bbf02463dfad9f2e9e1
    #: - https://api.hyperliquid.xyz/info
    #: Updated: 2026-10-26. Maintainer assigned high-frequency, high-win-rate
    #: trading; identity verified in the current vault metadata database.
    "0xd2f03635901956b950737bbf02463dfad9f2e9e1": {StrategyTag.algorithmic_trading, StrategyTag.grid_trading, StrategyTag.high_frequency_high_win_rate},
    #: Vault: Gucky_2coin_1dot75x.
    #: Added: 2026-08-18.
    #: Decision material: The current vault description explicitly calls the
    #: strategy reverse grid trading, using dollar-cost averaging and
    #: multiple re-entries.
    #: Sources:
    #: - https://app.hyperliquid.xyz/vaults/0x3a6747c8e913085e243a2c22d188dafa8c6a612a
    #: - https://api.hyperliquid.xyz/info
    #: Updated: 2026-10-26. Maintainer assigned high-frequency, high-win-rate
    #: trading; identity verified in the current vault metadata database.
    "0x3a6747c8e913085e243a2c22d188dafa8c6a612a": {StrategyTag.algorithmic_trading, StrategyTag.grid_trading, StrategyTag.high_frequency_high_win_rate},
    #: Vault: Gucky_4coin_2dot5x.
    #: Added: 2026-08-18.
    #: Decision material: The current vault description explicitly calls the
    #: strategy reverse grid trading, using dollar-cost averaging and
    #: multiple re-entries.
    #: Sources:
    #: - https://app.hyperliquid.xyz/vaults/0x73f6553d3a6b570ab37957b32a75c7fc0ebff6e9
    #: - https://api.hyperliquid.xyz/info
    #: Updated: 2026-10-26. Maintainer assigned high-frequency, high-win-rate
    #: trading; identity verified in the current vault metadata database.
    "0x73f6553d3a6b570ab37957b32a75c7fc0ebff6e9": {StrategyTag.algorithmic_trading, StrategyTag.grid_trading, StrategyTag.high_frequency_high_win_rate},
    #: Vault: Hype $1 Club.
    #: Added: 2026-08-18.
    #: Decision material: The current vault description explicitly calls the
    #: strategy automated grid trading on HYPE, supporting algorithmic grid
    #: trading.
    #: Sources:
    #: - https://app.hyperliquid.xyz/vaults/0x7833b1d61c016fefaa52a1da509b6daa2fbfd71b
    #: - https://api.hyperliquid.xyz/info
    "0x7833b1d61c016fefaa52a1da509b6daa2fbfd71b": {
        StrategyTag.algorithmic_trading,
        StrategyTag.grid_trading,
    },
    #: Vault: Proven grid trading.
    #: Added: 2026-08-18.
    #: Decision material: The current vault description explicitly calls the
    #: strategy a proven grid strategy backed by four years of testing.
    #: Sources:
    #: - https://app.hyperliquid.xyz/vaults/0xa91dc75e17795cf4c0e4e5b4fc29d3f07432b895
    #: - https://api.hyperliquid.xyz/info
    "0xa91dc75e17795cf4c0e4e5b4fc29d3f07432b895": {StrategyTag.grid_trading},
    #: Vault: [ Systemic Strategies ] L/S Grids.
    #: Added: 2026-08-18.
    #: Decision material: The current vault description says it uses grids to
    #: go long assets with low inflation or unlocks and short assets with high
    #: inflation or unlocks. This explicitly supports grid-trading and
    #: directional long/short classifications.
    #: Updated: 2026-11-06. User-requested high-frequency, high-win-rate
    #: classification, with its required algorithmic-trading parent. The
    #: published description confirms the grid mandate, not a measured win rate.
    #: Updated: 2026-11-19. The separate asset selection rules for each side
    #: and simultaneous long and short baskets in every Hyperliquid HF
    #: archive snapshot from 13 October to 11 November 2026 UTC support the
    #: long-short portfolio tag.
    #: Median gross exposure was 290% of equity from 13 October to 11 November 2026,
    #: within the 280% to 320% band for the 3x portfolio tag.
    #: Sources:
    #: - https://tradingstrategy.ai/vaults/systemic-strategies-l-s-grids?period=max
    #: - https://app.hyperliquid.xyz/vaults/0x07fd993f0fa3a185f7207adccd29f7a87404689d
    #: - https://api.hyperliquid.xyz/info (vaultDetails and clearinghouseState)
    #: - https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1794#issuecomment-7010734163 (position comparison)
    "0x07fd993f0fa3a185f7207adccd29f7a87404689d": {
        StrategyTag.algorithmic_trading,
        StrategyTag.directional_trading,
        StrategyTag.grid_trading,
        StrategyTag.high_frequency_high_win_rate,
        StrategyTag.leveraged_portfolio,
        StrategyTag.portfolio_3x,
        StrategyTag.long_short_portfolio,
    },
    #: Vault: wmm.club | grid-hype-long-2x.
    #: Added: 2026-08-18.
    #: Decision material: The current vault description explicitly says this
    #: is an algorithm-managed infinite grid on HYPE with long-only exposure,
    #: supporting algorithmic directional grid trading.
    #: Sources:
    #: - https://app.hyperliquid.xyz/vaults/0x3dc8751d34ac4e5786e9cd1c52a001d2fe58dc37
    #: - https://api.hyperliquid.xyz/info
    "0x3dc8751d34ac4e5786e9cd1c52a001d2fe58dc37": {
        StrategyTag.algorithmic_trading,
        StrategyTag.directional_trading,
        StrategyTag.grid_trading,
    },
    #: Vault: Stratwise Multi-Asset Public.
    #: Added: 2026-08-31.
    #: Decision material: The current vault description says Stratwise uses an
    #: automated AI strategy trading multiple crypto assets, with volatility
    #: and squeeze forecasting through a dynamic grid. Stratwise's vault
    #: disclosure describes the strategy as directional and long-biased, using
    #: mean reversion to accumulate on pullbacks and take profit on reversion.
    #: Updated: 2026-10-26. Maintainer assigned high-frequency, high-win-rate
    #: trading; identity verified in the current vault metadata database.
    #: Updated: 2026-11-10. Maintainer explicitly requested sentiment trading.
    #: This is a manual classification: the current website and DDQ describe
    #: purely technical inputs without news-driven or narrative signals, so
    #: those publications do not substantiate sentiment-based trading.
    #: Updated: 2026-11-13. Maintainer assigned Martingale-like trading.
    #: Sources:
    #: - https://tradingstrategy.ai/vaults/stratwise-multi-asset-public
    #: - https://x.com/StratwiseAI/status/2090441910762553405
    #: - https://stratwise.ai/
    #: - https://stratwise.ai/ddq
    #: - https://stratwise.ai/research
    #: - eth_defi/data/feeds/curators/stratwise.yaml
    "0x0ff219ac20596b457558341bc410bc7a08a1394c": {
        StrategyTag.algorithmic_trading,
        StrategyTag.directional_trading,
        StrategyTag.grid_trading,
        StrategyTag.high_frequency_high_win_rate,
        StrategyTag.mean_reversion,
        StrategyTag.sentiment_trading,
        StrategyTag.martingale_like,
    },
    #: Vault: Wilkins Capital.
    #: Added: 2026-08-17.
    #: Decision material: The Hyperliquid vault description explicitly says
    #: it is a "Systematic trend-following portfolio".
    #: Sources:
    #: - https://app.hyperliquid.xyz/vaults/0x5048900eb10b569e77f515efe85f8da5cfd5fb3a
    #: - https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint
    "0x5048900eb10b569e77f515efe85f8da5cfd5fb3a": {
        StrategyTag.algorithmic_trading,
        StrategyTag.trend_following,
    },
}


def get_strategy_tags(address: str) -> set[StrategyTag]:
    """Get maintained strategy tags for a Hyperliquid native vault.

    :param address:
        Lowercase-compatible Hyperliquid vault address.
    :return:
        New tag set containing the native perpetual-futures default and any
        address-specific classifications.
    """
    normalised_address = address.lower()
    defaults = frozenset() if normalised_address in NON_PERPETUAL_VAULTS else DEFAULT_STRATEGY_TAGS
    tags = combine_strategy_tags(defaults, STRATEGY_TAGS, normalised_address)
    return add_podcast_available_tag(HYPERCORE_CHAIN_ID, normalised_address, tags) or set()
