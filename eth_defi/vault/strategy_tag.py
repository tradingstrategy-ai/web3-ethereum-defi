"""Vault investment strategy classifications.

Protocol-local ``STRATEGY_TAGS`` tables use plain lowercase ``str`` keys for
EVM addresses, for example ``"0x1234..."``.  Keeping address literals as
strings avoids noisy ``HexAddress(...)`` constructors while allowing the same
mapping convention to be used for native protocol identifiers.  The lookup
helper normalises adapter-supplied addresses before consulting these tables.

Risk premium harvesting
-----------------------

:attr:`StrategyTag.risk_premium_harvest` identifies a documented strategy that
seeks income as compensation for accepting investment risks. A risk premium is
the extra return investors require for bearing uncertainty, such as a borrower
failing to repay, being unable to sell an investment promptly, or having to pay
out during adverse market moves. Harvesting means repeatedly taking those
exposures to collect interest, fees or other payments. It does not mean that
the premium has been measured or that the compensation will cover losses.

The `K3 cirBTC vault on Arc
<https://app.k3.capital/earn/0x56fb80282BB565dE67c196924dda0138e30323BE?chainId=5042>`__
is an example. Its `launch announcement
<https://x.com/k3_capital/status/2119852350034895084>`__ explicitly describes
harvesting risk premium across DeFi. The `strategy explanation
<https://x.com/k3_capital/status/2119852361879556335>`__ describes pledging
cirBTC, a bitcoin-backed token, to borrow USDC, investing that USDC and
converting investment income less borrowing costs into cirBTC. Its
`investment mandate <https://x.com/k3_capital/status/2119852385367740877>`__
permits lending and selected principal tokens, claims on an investment's
redemption value at a future date. The launch allocation includes lending on
Aave and Morpho; permission to hold principal tokens does not establish a
current holding.

For example, over one hypothetical period, investing 100 USDC of borrowed
money might earn 6 USDC while borrowing costs 4 USDC, leaving 2 USDC before
fees and investment losses. A 10 USDC investment loss would turn that into an
8 USDC loss. These figures are illustrative, not the vault's rates or a return
on its depositors' capital. Rising borrowing costs, investment losses and a
forced sale of pledged cirBTC can reduce the amount returned to depositors.
Depositors also retain bitcoin's dollar-price exposure.

Use this tag only when product-specific evidence establishes both the
risk-premium mandate and the income-generating mechanism. Generic yield
marketing, token incentives or the mere presence of smart-contract risk is
insufficient. Lending alone does not establish this category, and its absence
does not imply that another vault has no credit or liquidity risk.
The category does not imply that every risk is compensated,
that capital is protected, or that the strategy is market-neutral.
Keep supported instrument and mechanism tags alongside it: ``lending``
covers interest from supplying assets and borrowing against collateral.
``carry_trade`` identifies income from holding or financing positions. K3 cirBTC retains both, together
with its documented ``delta_neutral`` objective in cirBTC terms.
"""

import enum
from collections.abc import Collection, Mapping
from typing import TypedDict


#: Public alias slug. StrategyTag.basis_trade.value is the canonical carry_trade slug.
BASIS_TRADE_ALIAS = "basis_trade"


class StrategyTag(str, enum.Enum):
    """Classify the investment strategies used by a vault.

    A vault may have more than one strategy tag. Tags describe its economic
    strategy, instrument, execution venue, or asset exposure rather than its
    smart-contract implementation, risk level, or current trading state.
    Staff picks and podcast coverage add editorial context.
    String values are stable identifiers suitable for persisted vault metadata
    and public data exports.
    """

    #: Research established that the vault's strategy is unknown.
    #: Example vault: none currently mapped.
    unknown = "unknown"

    #: Trading Strategy staff found the vault particularly interesting.
    staff_pick = "staff_pick"

    #: The Trading Strategy podcast covers this vault.
    podcast_available = "podcast_available"

    #: Takes directional exposure to one or more markets.
    #: Example vault: AllDeFi Quant Directional Strategy (GRVT).
    directional_trading = "directional_trading"

    #: Holds long positions in assets expected to rise and short positions in
    #: assets expected to fall, seeking returns from their relative performance.
    #: Market neutrality depends on how the two legs are sized and hedged.
    #: Omit this tag for strategies classified as :attr:`carry_trade`.
    long_short_portfolio = "long_short_portfolio"

    #: Spreads long and short positions across many markets, with a modest share
    #: in the largest holdings. Gross exposure usually stays below portfolio equity.
    #: Pair with :attr:`long_short_portfolio`. Example vault: HyperNeutral #1.
    diversified_low_exposure_long_short_portfolio = "diversified_low_exposure_long_short_portfolio"

    #: Portfolio strategies whose median gross exposure exceeds 120% of equity
    #: over the review period. Use complete position snapshots with positive equity,
    #: counting long and short positions at their absolute notionals. Example: Buyback Spread Engine.
    #: Pair with :attr:`portfolio_2x` or :attr:`portfolio_3x` when exposure falls within the corresponding tier.
    leveraged_portfolio = "leveraged_portfolio"

    #: Pair with :attr:`leveraged_portfolio` when the unrounded median gross exposure
    #: is between 180% and 220% of equity inclusive. Example: AceVault Hyper01.
    portfolio_2x = "portfolio_2x"

    #: Pair with :attr:`leveraged_portfolio` when the unrounded median gross exposure
    #: is between 280% and 320% of equity inclusive. Example: Edge & Hedge.
    portfolio_3x = "portfolio_3x"

    #: Portfolio strategies whose median gross exposure is strictly below 120% of equity
    #: in complete position snapshots with positive equity. Example: Orbit Value Strategies.
    unlevered_portfolio = "unlevered_portfolio"

    #: Tag a portfolio when the unrounded median gap between consecutive rebalance starts
    #: is 22 to 26 hours inclusive. On Hyperliquid, count bursts in at least two markets,
    #: splitting at gaps of more than 30 minutes between order starts. Days may be skipped.
    daily_rebalance = "daily_rebalance"

    #: The observed median gap between consecutive rebalance starts is about two
    #: and a half days. Use the same multi-market burst measure as :attr:`daily_rebalance`
    #: on Hyperliquid. Edge & Hedge and Orbit Value Strategies both had a median of 61.5 hours.
    two_and_half_days_rebalance = "two_and_half_days_rebalance"

    #: Maintains a fixed long or short exposure to one underlying asset using
    #: leverage. This is direct market exposure, not a trading signal,
    #: selection method, or other trade intelligence.
    #: Example vault: ADA 2x long (Lighter).
    directional_leverage = "directional_leverage"

    #: Takes directional positions that follow sustained market movements.
    #: Example vault: Gen Wealth Algo (Hyperliquid).
    trend_following = "trend_following"

    #: Seeks gains that accelerate with large market moves, potentially in
    #: either direction. Strategy-based convexity depends on the price path
    #: and time horizon; it does not require options or guarantee crash protection.
    #: Use documented payoff evidence and retain supported mechanism tags.
    #: See https://tradingstrategy.ai/glossary/positive-convexity.
    positive_convexity = "positive_convexity"

    #: Earns frequent small gains while exposing capital to losses that
    #: accelerate during large adverse market moves, for example by selling
    #: options or providing AMM liquidity. Classify the documented payoff profile,
    #: rather than inferring it from a high win rate alone.
    #: Retain supported mechanism tags alongside this payoff classification.
    #: See https://tradingstrategy.ai/glossary/negative-convexity.
    negative_convexity = "negative_convexity"

    #: Uses human judgement to select, approve or rebalance investments.
    #: Includes curator-selected yield allocations and credit deals, even
    #: when execution is automated; a curator identity alone is insufficient.
    #: Example vault: Rogue Trader Discretionary (GRVT).
    discretionary_trading = "discretionary_trading"

    #: Trades on signals derived from market sentiment, such as public social
    #: media posts, rather than from price data or fundamentals alone.
    #: Example vault: Centaur Strategies: Black Bull (Lighter).
    sentiment_trading = "sentiment_trading"

    #: Follows, or deliberately fades, the publicly shared calls of identified
    #: traders, for example their posts on X.
    #: Example vault: Centaur Strategies: Inverse 1000x (Lighter).
    social_trading = "social_trading"

    #: Uses programmed rules to select, execute, or manage positions.
    #: Example vault: Silentist BALANCE (GRVT).
    algorithmic_trading = "algorithmic_trading"

    #: High-frequency strategies with many small wins and potential severe
    #: drawdowns when positions cannot be closed profitably.
    #: Must always be paired with :attr:`algorithmic_trading`.
    #: Example vault: Growi HF (Hyperliquid).
    high_frequency_high_win_rate = "high_frequency_high_win_rate"

    #: The strategy trades only Bitcoin.
    #: Example vaults: Bunny and BitRocket (Hyperliquid).
    btc_only = "btc_only"

    #: Captures price differences between markets or related instruments.
    #: Use :attr:`carry_trade` for a position held to earn recurring carry.
    #: Example vault: Axis Origin (Upshift).
    arbitrage = "arbitrage"

    #: Seeks to offset market exposure while capturing non-directional returns.
    #: Pair with :attr:`long_short_portfolio` for relative-performance portfolios.
    #: Pair with :attr:`carry_trade` when offsetting positions earn recurring carry.
    #: Example vault: Grvt Liquidity Provider (GLP).
    delta_neutral = "delta_neutral"

    #: Trades quantitatively identified pricing patterns.
    #: Example vault: SOL/BTC Neutral (Hyperliquid).
    statistical_arbitrage = "statistical_arbitrage"

    #: Trades against price moves expected to return towards an average.
    #: Example vault: Growi HF (Hyperliquid).
    mean_reversion = "mean_reversion"

    #: Places orders at predefined price intervals to capture market ranges.
    #: Example vault: AI Grid Trading Strategy (GRVT).
    grid_trading = "grid_trading"

    #: Makes markets with a ladder of limit orders that adds to a losing
    #: position as price moves against it, in a Martingale-like manner.
    #: Pair with :attr:`high_frequency_high_win_rate`, because these strategies
    #: produce many small winning trades until a sustained adverse move. Omit it
    #: only when a vault has been explicitly observed to behave differently.
    #: Example vault: Passivbot Canon (Hyperliquid).
    martingale_like = "martingale_like"

    #: Trades the relative price of two related assets.
    #: Example vault: pmalt (Hyperliquid).
    pair_trading = "pair_trading"

    #: Trades foreign currencies.
    #: Example vault: Morini FXArbUSDTRY (Accountable).
    fx = "fx"

    #: Captures funding-rate differences, commonly between perpetual futures markets.
    #: Use :attr:`carry_trade` for spot and perpetual positions held to earn funding carry.
    #: Example vault: Atoma Index (Atoma).
    funding_rate_arbitrage = "funding_rate_arbitrage"

    #: Uses lending markets to earn interest or borrow against collateral.
    #: Example vault: Morpho Gauntlet USDC Prime (Morpho).
    lending = "lending"

    #: Allocates supplied assets between lending opportunities to improve yield.
    #: Example vault: TAU Base USDC LO (IPOR Fusion).
    lending_optimisation = "lending_optimisation"

    #: Borrows against supplied collateral to recursively increase lending exposure.
    #: Example vault: Prime HELOC Loop (IPOR Fusion).
    lending_looping = "lending_looping"

    #: Provides executable liquidity to buyers and sellers.
    #: Example vault: KPK USDC LiquidLane (Symbiotic).
    market_making = "market_making"

    #: Supplies capital to a venue or protocol as a liquidity provider.
    #: Example vault: Hyperliquidity Provider (HLP).
    liquidity_provider = "liquidity_provider"

    #: Supplies loss-bearing protocol equity and participates in net income.
    #: Example vault: Frankencoin Shares (FCS).
    protocol_equity = "protocol_equity"

    #: Actively makes markets by supplying liquidity through an automated
    #: market maker.
    #: Example vault: gTrade (Gains Network USDC).
    market_making_amm = "market_making_amm"

    #: Makes markets between stablecoins through an automated market maker.
    #: Every pool asset is a stablecoin, so volatility risk should be minimal
    #: while the pegs hold. Depeg risk remains, and a pool that also backs
    #: leveraged traders bears their net profit and loss. Normally paired with
    #: :attr:`market_making_amm`.
    #: Example vault: GLV [USDG-USDG] (GMX).
    amm_stablecoin = "amm_stablecoin"

    #: Provides liquidity through a central limit order book.
    #: Example vault: Pharos Market Maker (PMM) (GRVT).
    market_making_clob = "market_making_clob"

    #: Use for every vault that mixes distinct investment strategies.
    #: Keep each underlying strategy tag. For example, 3Jane's sUSD3 combines
    #: crypto credit lines and financing for real-world receivables.
    #: A single strategy can have several tags without qualifying as mixed.
    multistrategy = "multistrategy"

    #: Passively tracks a defined basket using equal weights, market
    #: capitalisation or a comparable weighting rule. Classify active
    #: strategies by how they trade.
    #: Example vault: Mantle Index Four (Securitize).
    index = "index"

    #: Trades perpetual futures contracts.
    #: Example vault: Grvt Liquidity Provider (GLP).
    perpetual_futures = "perpetual_futures"

    #: Uses options or option-like instruments as part of the strategy.
    #: Example vault: Staked Flying Tulip USD.
    options = "options"

    #: Uses an automated market maker as the liquidity venue, regardless of
    #: whether the vault itself runs a market-making strategy.
    #: Example vault: gTrade (Gains Network USDC).
    amm = "amm"

    #: Invests in real-world assets.
    #: Example vault: ynRWAx (YieldNest).
    rwa = "rwa"

    #: Provides credit backed by real-world assets.
    #: Example vault: Balanced Bundle (GRVT).
    rwa_credit = "rwa_credit"

    #: Lends against real-world assets.
    #: Example vault: ynRWAx (YieldNest).
    rwa_lending = "rwa_lending"

    #: Invests in real-world royalty streams.
    #: Example vault: ALAR SailOut Royalty (Liquid Royalty).
    rwa_royalties = "rwa_royalties"

    #: Funds loans that pay for a business's stock before it is sold,
    #: repaid from the sale proceeds. Normally paired with :attr:`rwa`.
    #: Example vault: USD3 (3Jane).
    inventory_financing = "inventory_financing"

    #: Lends without collateral, making the vault's depositors unsecured
    #: creditors of the borrower.
    #:
    #: An unsecured creditor is a lender whose claim is not backed by
    #: collateral: there are no pledged assets it can seize or sell if the
    #: borrower fails to pay. Repayment depends on the borrower's ability and
    #: willingness to pay. In a default or insolvency, unsecured creditors
    #: rank behind secured creditors and may recover little or nothing.
    #: Normally paired with :attr:`lending`.
    #: Example vault: Wintermute Trading USD Coin (Wildcat).
    unsecured_credit = "unsecured_credit"

    #: Invests in money-market instruments.
    #: Example vault: Spiko EU T-Bills Money Market Fund (Spiko).
    money_market_fund = "money_market_fund"

    #: Invests in early-stage companies or projects in a venture-capital style.
    #: Example vault: BCAP (Securitize).
    venture_funding = "venture_funding"

    #: Seeks return from the carry of an asset or position.
    #: Always add this tag with :attr:`basis_trade`, its public export alias.
    #: Example vault: Staked USDe (Ethena).
    carry_trade = "carry_trade"

    #: Alias for :attr:`carry_trade` when the strategy trades the basis between related instruments.
    basis_trade = "carry_trade"

    #: Seeks income as compensation for deliberately accepting investment risks.
    #: Requires a documented risk-premium mandate and an identifiable income
    #: mechanism; generic yield or exposure to software risk alone is insufficient.
    #: Complements instrument and mechanism tags such as lending and carry_trade. It neither
    #: guarantees positive returns nor implies that every risk is compensated.
    #: Example vault: K3 cirBTC on Arc, linked in the module's detailed explanation.
    risk_premium_harvest = "risk_premium_harvest"

    @classmethod
    def _missing_(cls, value: object) -> "StrategyTag | None":
        """Map alternate values to their canonical strategy tags.

        Retain read compatibility for prior metadata pickles and accept
        alternate strategy names without exporting duplicate categories.

        :param value:
            Unrecognised enum value being deserialised.
        :return:
            The canonical tag for a recognised alternate value, or ``None`` otherwise.
        """

        alternate_tags = {
            "market_maker": cls.market_making,
            BASIS_TRADE_ALIAS: cls.carry_trade,
        }
        if isinstance(value, str):
            return alternate_tags.get(value)
        return None


class StrategyTagMetadata(TypedDict):
    """Human-readable presentation metadata for one strategy category."""

    #: Human-readable category label without Markdown links.
    label: str

    #: Markdown description of the investment activity, including linked examples where useful.
    description: str


#: Public presentation labels and summaries for every strategy tag.
#:
#: Descriptions are normally brief. Selected categories include a fuller risk
#: explanation or linked example; exporters preserve the complete Markdown.
STRATEGY_TAG_METADATA: dict[StrategyTag, StrategyTagMetadata] = {
    StrategyTag.protocol_equity: {
        "label": "Protocol equity",
        "description": "Supplies loss-bearing capital to a protocol and participates in its net income and losses.",
    },
    StrategyTag.unknown: {
        "label": "Unknown strategy",
        "description": "The investment approach is unknown.",
    },
    StrategyTag.staff_pick: {
        "label": "Staff pick",
        "description": """Trading Strategy staff highlight vaults they find particularly interesting. There are no specific performance requirements or other selection criteria.

Follow the [Trading Strategy podcast](https://tradingstrategy.ai/podcast) for vault interviews.""",
    },
    StrategyTag.podcast_available: {
        "label": "Podcast available",
        "description": "Covered in an episode of the [Trading Strategy podcast](https://tradingstrategy.ai/podcast).",
    },
    StrategyTag.directional_trading: {
        "label": "Directional trading",
        "description": "Takes [long or short positions](https://tradingstrategy.ai/glossary/directional-strategy) to profit from rising or falling markets.",
    },
    StrategyTag.long_short_portfolio: {
        "label": "Long-short portfolio",
        "description": "Pairs [long and short positions](https://tradingstrategy.ai/glossary/directional-strategy), seeking returns from how they perform relative to each other. A [diversified low-exposure portfolio](https://tradingstrategy.ai/vaults/strategies/diversified-low-exposure-long-short-portfolio) spreads those positions across many markets and usually keeps their combined size below its equity.",
    },
    StrategyTag.diversified_low_exposure_long_short_portfolio: {
        "label": "Diversified low-exposure long–short portfolio",  # noqa: RUF001 - The public label uses an en dash.
        "description": """This [long-short portfolio](https://tradingstrategy.ai/vaults/strategies/long-short-portfolio) spreads positions across many markets, with a modest share in its largest holdings. **Gross exposure**, the value of longs and shorts added together, usually stays below portfolio equity. Losses can arise when longs underperform the assets sold short or when fees and funding costs outweigh trading gains.

For example, [HyperNeutral #1](https://tradingstrategy.ai/vaults/hyperneutral-1) held a median of 49 longs and 57 shorts from 13 October to 11 November 2026, with median gross exposure of 69% of equity.""",
    },
    StrategyTag.leveraged_portfolio: {
        "label": "Leveraged portfolio",
        "description": "During the period reviewed, median gross exposure exceeded 120% of portfolio equity. Gross exposure adds the sizes of long and short positions, counting both as positive. This [leverage](https://tradingstrategy.ai/glossary/leverage) can magnify gains and losses relative to the capital in the portfolio.",
    },
    StrategyTag.portfolio_2x: {
        "label": "2x portfolio",
        "description": "During the period reviewed, median gross exposure was 180% to 220% of portfolio equity, inclusive. For example, a portfolio with $100 of equity, $100 in long positions and $100 in short positions has 200% gross exposure.",
    },
    StrategyTag.portfolio_3x: {
        "label": "3x portfolio",
        "description": "During the period reviewed, median gross exposure was 280% to 320% of portfolio equity, inclusive. For example, a portfolio with $100 of equity, $150 in long positions and $150 in short positions has 300% gross exposure.",
    },
    StrategyTag.unlevered_portfolio: {
        "label": "Unlevered portfolio",
        "description": "During the period reviewed, median gross exposure was below 120% of portfolio equity. Gross exposure adds the sizes of long and short positions, counting both as positive. A portfolio can qualify even when its positions are worth slightly more than its equity.",
    },
    StrategyTag.daily_rebalance: {
        "label": "Daily rebalance",
        "description": "Typically rebalances daily (median gap of 22 to 26 hours), though some days may be skipped.",
    },
    StrategyTag.two_and_half_days_rebalance: {
        "label": "Two and half days rebalance",
        "description": "The observed median gap between rebalance starts is about two and a half days.",
    },
    StrategyTag.directional_leverage: {
        "label": "Directional leverage",
        "description": "Amplifies a fixed long or short position with borrowed capital.",
    },
    StrategyTag.trend_following: {
        "label": "Trend following",
        "description": "Rides [sustained price movements](https://tradingstrategy.ai/glossary/trend-following), buying strength or selling weakness.",
    },
    StrategyTag.positive_convexity: {
        "label": "Positive convexity",
        "description": "The strategy seeks [accelerating gains in large moves](https://tradingstrategy.ai/glossary/positive-convexity) but may lose in calm or choppy markets.",
    },
    StrategyTag.negative_convexity: {
        "label": "Negative convexity",
        "description": "The strategy earns frequent small gains but risks [accelerating losses in large market moves](https://tradingstrategy.ai/glossary/negative-convexity).",
    },
    StrategyTag.discretionary_trading: {
        "label": "Discretionary trading",
        "description": "A [human manager](https://tradingstrategy.ai/glossary/discretionary-investment-management) chooses trades, lending markets, yield strategies and credit deals.",
    },
    StrategyTag.sentiment_trading: {
        "label": "Sentiment trading",
        "description": "Trades on market sentiment read from public social media posts and other public commentary.",
    },
    StrategyTag.social_trading: {
        "label": "Social trading",
        "description": "Follows or fades the trades that identified traders share publicly, such as posts on X.",
    },
    StrategyTag.algorithmic_trading: {
        "label": "Algorithmic trading",
        "description": "[Software-driven rules](https://tradingstrategy.ai/glossary/algorithmic-trading) choose, execute and manage trades automatically.",
    },
    StrategyTag.high_frequency_high_win_rate: {
        "label": "High-frequency, high-win-rate trading",
        "description": "High-frequency trading, market making, grid strategies or similar approaches. Usually produces multiple small winning trades, but may suffer severe drawdowns if trapped in a position it cannot close profitably.",
    },
    StrategyTag.btc_only: {
        "label": "Bitcoin only",
        "description": "The strategy trades only Bitcoin",
    },
    StrategyTag.arbitrage: {
        "label": "Arbitrage",
        "description": "Buys where prices are lower and sells where they are higher.",
    },
    StrategyTag.delta_neutral: {
        "label": "Delta neutral",
        "description": "Balances [long and short exposure](https://tradingstrategy.ai/glossary/delta-neutral) to reduce the impact of market direction.",
    },
    StrategyTag.statistical_arbitrage: {
        "label": "Statistical arbitrage",
        "description": "Uses [statistical patterns](https://tradingstrategy.ai/glossary/statistical-arbitrage) to trade temporary pricing gaps between related markets.",
    },
    StrategyTag.mean_reversion: {
        "label": "Mean reversion",
        "description": "Trades on the expectation that [prices will return towards their usual range](https://tradingstrategy.ai/glossary/mean-reversion).",
    },
    StrategyTag.grid_trading: {
        "label": "Grid trading",
        "description": "Places staggered buy and sell orders across a price range.",
    },
    StrategyTag.martingale_like: {
        "label": "Martingale-like",
        "description": "A limit order ladder based market making strategy with Martingale-like behaviour.",
    },
    StrategyTag.pair_trading: {
        "label": "Pair trading",
        "description": "Trades one related asset against another to profit from relative price changes.",
    },
    StrategyTag.fx: {
        "label": "FX",
        "description": "Trading related to foreign currencies.",
    },
    StrategyTag.funding_rate_arbitrage: {
        "label": "Funding-rate arbitrage",
        "description": "Balances opposing futures positions to collect differences in recurring [funding payments](https://tradingstrategy.ai/glossary/funding-rate).",
    },
    StrategyTag.lending: {
        "label": "Lending",
        "description": "A strategy uses [lending markets](https://tradingstrategy.ai/glossary/lending-protocol) to earn interest or borrow against collateral.",
    },
    StrategyTag.lending_optimisation: {
        "label": "Lending optimisation",
        "description": "Moves capital between lending markets to pursue the best available yield.",
    },
    StrategyTag.lending_looping: {
        "label": "Looping",
        "description": "Repeatedly [borrows and resupplies assets](https://tradingstrategy.ai/glossary/recursive-looping) to amplify lending returns and risk.",
    },
    StrategyTag.market_making: {
        "label": "Market making",
        "description": "Continuously [offers to buy and sell](https://tradingstrategy.ai/glossary/market-making), earning from the spread between prices.",
    },
    StrategyTag.liquidity_provider: {
        "label": "Liquidity provider",
        "description": "[Supplies capital that others can trade against](https://tradingstrategy.ai/glossary/liquidity-provider), earning fees or rewards.",
    },
    StrategyTag.market_making_amm: {
        "label": "AMM market making",
        "description": "Supplies assets to automated trading pools and earns a share of trading fees.",
    },
    StrategyTag.amm_stablecoin: {
        "label": "Stablecoin AMM market making",
        "description": "Makes markets between stablecoins in automated trading pools. With no volatile pool assets, price volatility risk should be minimal while the stablecoins hold their pegs. For example, [GLV USDG-USDG](https://tradingstrategy.ai/vaults/glv-usdg-usdg) holds only USDG and earns fees from leveraged trading and swaps on GMX. A stablecoin losing its peg can cause losses, and pools that back leveraged traders also lose when those traders make net profits.",
    },
    StrategyTag.market_making_clob: {
        "label": "Orderbook market making",
        "description": "Posts buy and sell orders on an order book to earn trading spreads.",
    },
    StrategyTag.multistrategy: {
        "label": "Multi-strategy",
        "description": "Combines two or more investment strategies in one portfolio.",
    },
    StrategyTag.index: {
        "label": "Index",
        "description": "Passively tracks a basket with equal, market-capitalisation or other rule-based weights.",
    },
    StrategyTag.perpetual_futures: {
        "label": "Perpetual futures",
        "description": "Trades [futures contracts without an expiry date](https://tradingstrategy.ai/glossary/perpetual-future), often using leverage.",
    },
    StrategyTag.options: {
        "label": "Options",
        "description": "Uses [options or option-like instruments](https://tradingstrategy.ai/glossary/options) to create or manage investment exposure.",
    },
    StrategyTag.amm: {
        "label": "Automated market maker",
        "description": "Trades or supplies liquidity through [pools where prices adjust automatically](https://tradingstrategy.ai/glossary/amm).",
    },
    StrategyTag.rwa: {
        "label": "Real-world assets",
        "description": "Invests in [tokenised claims on assets and income from outside crypto markets](https://tradingstrategy.ai/glossary/rwa).",
    },
    StrategyTag.rwa_credit: {
        "label": "RWA credit",
        "description": "Finances loans secured by property, invoices or other real-world assets.",
    },
    StrategyTag.rwa_lending: {
        "label": "RWA lending",
        "description": "Lends money to real-world borrowers or against real-world collateral.",
    },
    StrategyTag.rwa_royalties: {
        "label": "RWA royalties",
        "description": "Buys rights to income from music, media or other royalty streams.",
    },
    StrategyTag.inventory_financing: {
        "label": "Inventory financing",
        "description": "Funds loans that pay for a business's stock before it is sold, repaid from the sale proceeds.",
    },
    StrategyTag.unsecured_credit: {
        "label": "Unsecured credit",
        "description": "Lends without collateral, so repayment depends on the borrower's ability and willingness to pay.",
    },
    StrategyTag.money_market_fund: {
        "label": "Money-market fund",
        "description": "Holds short-term, highly liquid debt instruments for steady income.",
    },
    StrategyTag.venture_funding: {
        "label": "Venture funding",
        "description": "Backs early-stage companies or projects in pursuit of long-term growth.",
    },
    StrategyTag.carry_trade: {
        "label": "Carry trade",
        "description": "A [carry trade](https://tradingstrategy.ai/glossary/carry-trade) earns recurring income from holding assets or offsetting positions.",
    },
    StrategyTag.risk_premium_harvest: {
        "label": "Risk premium harvesting",
        "description": "Pursues an explicit mandate to earn income for bearing investment risks, such as borrowers failing to repay or difficulty selling assets. For example, [K3 cirBTC](https://app.k3.capital/earn/0x56fb80282BB565dE67c196924dda0138e30323BE?chainId=5042) borrows USDC against cirBTC, a bitcoin-backed token, and lends the USDC, aiming to earn more than the borrowing cost. Losses can exceed the income earned. This describes the investment mandate, not a risk rating.",
    },
}


#: Morini Capital manages foreign-currency strategies across several vault
#: protocols. These chain-scoped addresses were reviewed from the public vault
#: metadata database on 2026-09-11.
MORINI_CAPITAL_STRATEGY_TAGS = frozenset({StrategyTag.fx})

#: Neutral Trade Autopilot feeder vaults on Ethereum and Monad, added 2026-10-29.
#: Both pass deposits into the Solana Autopilot vault, which allocates across
#: arbitrage, funding-rate, market-making and options strategies with a
#: market-neutral core and a 5% cap on directional strategies.
#: Sources:
#: - https://www.neutral.trade/blog/neutral-autopilot-launch
#: - https://www.neutral.trade/blog/september-october-2026-update
#: - https://www.neutral.trade/faq
NEUTRAL_AUTOPILOT_STRATEGY_TAGS = frozenset({StrategyTag.multistrategy, StrategyTag.delta_neutral})

#: Chain-scoped classifications that follow a curator across vault protocols.
CURATOR_STRATEGY_TAGS: dict[tuple[int, str], frozenset[StrategyTag]] = {
    #: Accountable: Neutral Trade Autopilot (Ethereum)
    (1, "0x909dadbca7955614a455d9e7447ad4adb4902c8e"): NEUTRAL_AUTOPILOT_STRATEGY_TAGS,
    #: Accountable: Neutral Trade Autopilot (Monad)
    (143, "0xaabab7598be3c4fe58c593e73c2f5934b73b573e"): NEUTRAL_AUTOPILOT_STRATEGY_TAGS,
    #: Accountable: https://piku.co/vaults/detail/aFXArbUSDTRY
    (1, "0x99351baed3d8ab544ccb08af96a105910fda71e7"): MORINI_CAPITAL_STRATEGY_TAGS,
    #: Midas: https://piku.co/vaults/detail/StockMarketTRBasisTrade
    (1, "0x827ce7e8e35861d9ac7fe002755767b695a5594a"): MORINI_CAPITAL_STRATEGY_TAGS,
    #: Midas: https://piku.co/vaults/detail/CarryTradeUSDTRYLeverage
    (1, "0x2bf11d2e04bc40daa95c24b8b90ec4f5c57dd326"): MORINI_CAPITAL_STRATEGY_TAGS,
    #: Morpho: Morini RLUSD Emerging Yield
    (1, "0x810b29d043eb851ba4cf80b1b194ed5177e70958"): MORINI_CAPITAL_STRATEGY_TAGS,
    #: Morpho: Morini USDC Emerging Yield
    (1, "0x58e0f0b81576f23c5f002d949b2bb11a5d2714d6"): MORINI_CAPITAL_STRATEGY_TAGS,
    #: T3tris: Morini StockMarketTRBasisTrade Vault
    (4663, "0x5b93dd3eb7fd224565498045f5e1a2ebda49e672"): MORINI_CAPITAL_STRATEGY_TAGS,
}


def lookup_curator_strategy_tags(chain_id: int, address: str) -> set[StrategyTag] | None:
    """Look up a cross-protocol curator classification.

    Curator classifications are chain-scoped because the same contract address
    can identify unrelated deployments on different EVM networks. Returning a
    fresh set prevents callers from mutating the maintained source mapping.

    :param chain_id:
        EVM chain identifier.
    :param address:
        Vault contract or share-token address.
    :return:
        Curator-maintained strategy tags, or ``None`` when no mapping exists.
    """

    tags = CURATOR_STRATEGY_TAGS.get((chain_id, address.lower()))
    return set(tags) if tags is not None else None


def lookup_strategy_tags(
    mapping: Mapping[str, Collection[StrategyTag]],
    address: str,
) -> set[StrategyTag] | None:
    """Look up a copy of the maintained tags for one EVM vault address.

    Maintained EVM mapping keys are plain lowercase strings rather than
    ``HexAddress`` constructor calls. Address inputs are normalised to
    lowercase before lookup. Returning a fresh set prevents scan consumers
    from mutating the protocol's source mapping; an absent key remains
    ``None`` so missing information is not confused with a deliberately empty
    classification.

    Mappings are intentionally keyed by address without a chain ID. An entry
    applies to every supported deployment at that address, so maintainers must
    confirm that same-address deployments use the same strategy before adding
    one. A genuinely chain-specific classification belongs in the protocol
    adapter's hook instead of this shared address mapping.

    :param mapping:
        Protocol-local lowercase string address-to-tag mapping.
    :param address:
        EVM vault address to look up.
    :return:
        A mutable copy of the maintained tags, or ``None`` when no entry exists.
    """
    tags = mapping.get(address.lower())
    return set(tags) if tags is not None else None


def combine_strategy_tags(
    defaults: Collection[StrategyTag],
    mapping: Mapping[str, Collection[StrategyTag]],
    address: str,
) -> set[StrategyTag]:
    """Combine default and address-specific tags for a native vault export.

    Native integrations use protocol-specific identifiers, which may be
    EVM-style addresses or synthetic IDs. The helper normalises those
    identifiers and always returns a fresh set so callers cannot mutate either
    source collection.

    :param defaults:
        Tags that apply to every vault in the native integration.
    :param mapping:
        Lowercase identifier-to-tag mapping.
    :param address:
        Native vault identifier.
    :return:
        Combined mutable tag set.
    """
    return set(defaults) | set(mapping.get(address.lower(), ()))
