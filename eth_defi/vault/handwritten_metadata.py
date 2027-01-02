"""Reviewed, address-scoped vault descriptions.

The mappings cover products with missing adapter metadata or descriptions that
need a researched explanation of their underlying exposure. Adapters use these
as address-scoped overrides, preserving their normal behaviour for other vaults.
"""

from dataclasses import dataclass
from typing import Final

from eth_typing import HexAddress


@dataclass(slots=True, frozen=True)
class HandwrittenVaultMetadata:
    """Curated display metadata for one known vault.

    Keep researched copy separate from mutable names and incomplete protocol
    metadata. Adapters use the descriptions while retaining their onchain name.
    """

    #: Research display name; does not replace the adapter's onchain name.
    name: str

    #: One-sentence strategy summary for listings.
    short_description: str

    #: Longer strategy explanation in Markdown, shown as "About the vault".
    #:
    #: Use paragraphs of two or three sentences separated by blank lines.
    #: Bold text, inline links and ``####`` subheadings are allowed; see
    #: ``docs/README-vault-description-formatting.md``.
    description: str

    #: Public vault page URL; use Trading Strategy unless explicitly requested otherwise.
    link: str


#: Nest AXI Vault on Plume (98866), reviewed on 2026-11-02.
#:
#: Plain-language replacement for Nest's payment-financing marketing copy.
#: The published explanation describes "fiat and stablecoin liquidity" delivered
#: where needed, but does not specify borrower costs or income sharing.
#: Use the verified public production page rather than its development mirror.
#: Scope this override to the reviewed vault entrypoint, not its share token.
#: Nest's first-party catalogue explicitly names "Axiym AXI" as the target
#: composition and maps the XUPL route to the Plume token below. The public
#: transparency panel reports XUPL holdings. This establishes product exposure,
#: not the complete legal lending chain or the identities of ultimate borrowers.
#: Research evidence and remaining gaps: docs/protocol-research/nest-axi-research.md.
#: https://api.nest.credit/v1/vaults/nest-axi-vault
#: https://www.axiym.io/terms-conditions
#: https://www.avalanche.com/about/blog/how-axiym-is-rewiring-global-payments-on-avalanche
#: https://www.wearefreemarket.com/news/freemarket-and-axiym-partner-to-unlock-instant-liquidity-for-businesses
#: https://tether.io/news/global-industrial-conglomerate-hyundai-completes-enterprise-treasury-pilot-on-tether-usdt-moving-corporate-funds-across-global-borders/
#: https://tradingstrategy.ai/vaults/nest-axi-vault
#: https://explorer.plume.org/address/0xe154b281bd9ef3bd94df2364799d0b22b1d4ebd0
#: https://app.plume.org/vaults/nest-axi-vault?section=transparency
NEST_VAULT_METADATA: Final[dict[tuple[int, HexAddress], HandwrittenVaultMetadata]] = {
    (98866, HexAddress("0xe154b281bd9ef3bd94df2364799d0b22b1d4ebd0")): HandwrittenVaultMetadata(
        name="Nest AXI Vault",
        short_description="Financing for payment businesses so they can send money without keeping as much cash parked in advance.",
        description=(
            "Nest AXI Vault aims to earn income by financing businesses that send money for customers. "
            "This gives those businesses money to make payments without keeping as much of their own cash in payment accounts beforehand.\n\n"
            "#### Business relationships\n\n"
            "The vault's planned investment is [Axiym AXI payment financing](https://api.nest.credit/v1/vaults/nest-axi-vault). "
            "Axiym provides [financing for licensed money-transfer and payment businesses](https://www.avalanche.com/about/blog/how-axiym-is-rewiring-global-payments-on-avalanche). "
            "Axiym's operator is [Axi Labs AG, a Swiss company](https://www.axiym.io/terms-conditions).\n\n"
            "#### Examples of Axiym services\n\n"
            "In April 2025, payment platform Freemarket announced [access to Axiym financing in US dollars and euros](https://www.wearefreemarket.com/news/freemarket-and-axiym-partner-to-unlock-instant-liquidity-for-businesses) for business customers through their Freemarket accounts.\n\n"
            "In July 2026, Hyundai Motor America and Hyundai Motor de México used Axiym for a [$20,000 cross-border payment pilot](https://tether.io/news/global-industrial-conglomerate-hyundai-completes-enterprise-treasury-pilot-on-tether-usdt-moving-corporate-funds-across-global-borders/). "
            "This demonstrated a payment service; the announcement did not describe a loan.\n\n"
            "#### Transparency\n\n"
            "In November 2026, the [vault's transparency dashboard](https://app.plume.org/vaults/nest-axi-vault?section=transparency) showed almost all its assets in XUPL, "
            "a token named [USDC PayFi Lending Vault](https://explorer.plume.org/token/0x72ee4fb6ed94436438e9c45c39660d7c2b4152f5). "
            "The dashboard does not name the **businesses borrowing the money**, and neither example above is confirmed to have used this vault's money.\n\n"
            "Public disclosures do not include the full lending agreements, what borrowers pay for financing or how income is shared with depositors."
        ),
        link="https://app.plume.org/vaults/nest-axi-vault?section=transparency",
    ),
}


#: Passivbot Canon on Hypercore (9999), reviewed on 2026-11-01.
#:
#: The project README links this exact vault as its reference long-only
#: configuration. Hyperliquid vaultDetails describes an unaltered template
#: configuration and reports a 10% leader commission. Current project defaults
#: do not prove the vault's running software version or exact settings.
#: https://github.com/enarjord/passivbot
#: https://github.com/enarjord/passivbot/blob/master/docs/config.bot.md
#: https://app.hyperliquid.xyz/vaults/0x490af7d4a048a81db0f677517ed6373565b42349
#: https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/vaults/for-vault-depositors-legacy
PASSIVBOT_VAULT_METADATA: Final[dict[tuple[int, str], HandwrittenVaultMetadata]] = {
    (9999, "0x490af7d4a048a81db0f677517ed6373565b42349"): HandwrittenVaultMetadata(
        name="Passivbot Canon",
        short_description="Automated long-only crypto futures trading using PassivBot's reference strategy.",
        description=(
            "Passivbot Canon pools USDC to trade cryptocurrency perpetual futures on Hyperliquid, contracts that follow crypto prices without an expiry date. "
            "The [PassivBot project](https://github.com/enarjord/passivbot) identifies this exact vault as a live example of its reference **long-only configuration**, which buys exposure to rising prices.\n\n"
            "#### How the strategy works\n\n"
            "PassivBot is open-source trading software that automatically places and manages orders. "
            "Its contrarian approach aims to buy during price falls and take profit on rebounds, adding to positions within configured exposure limits to lower their average entry price.\n\n"
            "The software supports staggered limit orders at different prices and trailing orders that wait for a price move and a reversal before acting. "
            "The vault describes its configuration as the unaltered project template; its running software version and exact settings have not been independently verified.\n\n"
            "Adding to a losing position increases the money exposed to further price falls. "
            "A sustained decline can leave positions at a large loss or cause liquidation, where the exchange closes positions because there is insufficient collateral; frequent small winning trades do not ensure an overall profit.\n\n"
            "#### Fees and withdrawals\n\n"
            "As checked on **1 November 2026**, the vault charges a **10% leader share of profits**. "
            "Hyperliquid's user-vault terms impose a **one-day lock-up after deposits**, and withdrawals can incur slippage when open positions are closed.\n\n"
            "#### Sources\n\n"
            "- [PassivBot strategy documentation](https://github.com/enarjord/passivbot/blob/master/docs/config.bot.md)\n"
            "- [Passivbot Canon on Hyperliquid](https://app.hyperliquid.xyz/vaults/0x490af7d4a048a81db0f677517ed6373565b42349)\n"
            "- [Hyperliquid user-vault fees and withdrawals](https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/vaults/for-vault-depositors-legacy)"
        ),
        link="https://app.hyperliquid.xyz/vaults/0x490af7d4a048a81db0f677517ed6373565b42349",
    ),
}


#: Agent RockSteady on Hypercore (9999), reviewed on 2026-10-31.
#:
#: The operator supplied the 30-market mean-reversion remit and holding periods
#: in the NuWealth.ai curator request on 2026-10-30. The official check and
#: record pages corroborate the vault identity, fixed-rule execution, launch
#: date, fees and withdrawal timing. Keep this override scoped to Hypercore.
#: On 2026-11-03 the operator supplied 4 February 2026 as the public live-record
#: start date; this display correction does not change discovery timestamps.
#: https://tradingstrategy.ai/vaults/agent-rocksteady
#: https://nuwealth.ai/check
#: https://nuwealth.ai/record
#: https://nuwealth.ai/risk
#: https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/vaults/for-vault-leaders-legacy
ROCKSTEADY_VAULT_METADATA: Final[dict[tuple[int, str], HandwrittenVaultMetadata]] = {
    (9999, "0xd321ad79041bdad719ba5ff42fe950e1977df439"): HandwrittenVaultMetadata(
        name="Agent RockSteady",
        short_description="Automated crypto futures strategy that mostly buys sharp dips and takes profit on rebounds.",
        description=("Agent RockSteady accepts USDC for a mean-reversion strategy run by [NuWealth.ai](https://nuwealth.ai/). It trades perpetual futures on Hyperliquid, contracts that follow cryptocurrency prices, using fixed rules rather than live AI decisions.\n\nNuWealth describes trading across **30 markets**, mostly buying sharp dips and taking profit when prices rebound, with occasional short positions that benefit from falling prices. Trades usually last hours, and the strategy aims for many small winning trades rather than a few large moves.\n\nThe vault has traded live since **4 February 2026**. Its [published vault details](https://nuwealth.ai/check) specify a **10% profit share** for the leader, with no management fee.\n\nEach deposit locks the depositor's whole vault position for **24 hours** before withdrawals are available. The leader must retain at least **5% of the vault's capital**; depositors can use Hyperliquid directly to withdraw without the NuWealth app."),
        link="https://tradingstrategy.ai/vaults/agent-rocksteady",
    ),
}


#: Systemic Strategies L/S Grids on Hypercore (9999), reviewed on 2026-11-06.
#:
#: The live Hyperliquid vaultDetails response confirms the exact address, the
#: low-inflation long/high-inflation short grid mandate and 10% commission.
#: The operator's 3 November post describes exposure readjustments across its
#: vaults, not this vault's numerical risk limits. Do not import HyperGrowth's
#: HYPE-specific mandate or infer a verified win rate from the maintained tags.
#: Source access, announcement context and evidence gaps:
#: docs/protocol-research/systemic-strategies-vault-research.md
#: https://api.hyperliquid.xyz/info
#: https://x.com/SystemicStratHL/status/2117599240150987067
#: https://tradingstrategy.ai/vaults/systemic-strategies-l-s-grids
SYSTEMIC_STRATEGIES_VAULT_METADATA: Final[dict[tuple[int, str], HandwrittenVaultMetadata]] = {
    (9999, "0x07fd993f0fa3a185f7207adccd29f7a87404689d"): HandwrittenVaultMetadata(
        name="[ Systemic Strategies ] L/S Grids",
        short_description="Crypto futures grid trading that bets on tokens with low inflation or few unlocks and against tokens with higher inflation or unlocks.",
        description=("Pools USDC to trade [perpetual futures](https://tradingstrategy.ai/glossary/perpetual-future), contracts that follow cryptocurrency prices without an expiry date. The strategy combines **long positions in tokens with low supply inflation or few unlocks** with **short positions in tokens with higher inflation or unlocks**. Longs benefit from rising prices and shorts from falling prices; supply inflation creates new tokens, while unlocks release previously restricted tokens.\n\n#### How the strategy works\n\nGrid trading places buy and sell orders at different price levels, seeking to capture repeated price moves. The supply-based selection adds a directional view: returns depend on which tokens rise or fall as well as the trades made within each grid.\n\nHolding both longs and shorts does not ensure that their market exposures cancel out. Sustained price moves against open positions can produce large losses, even if many individual grid trades are profitable."),
        link="https://tradingstrategy.ai/vaults/systemic-strategies-l-s-grids",
    ),
}


#: Morini Capital's canonical public overview of its curated vault strategies.
MORINI_VAULTS_OVERVIEW_URL: Final[str] = "https://morini.capital/"

#: Handwritten metadata for Morini Capital's curated vaults.
#:
#: Piku uses Accountable and Midas as issuance infrastructure. Their APIs do
#: not provide the strategy descriptions maintained by Morini, so key this map
#: by the Ethereum share-token address rather than by protocol-specific IDs.
MORINI_CAPITAL_VAULT_METADATA: Final[dict[tuple[int, HexAddress], HandwrittenVaultMetadata]] = {
    (1, HexAddress("0x99351baed3d8ab544ccb08af96a105910fda71e7")): HandwrittenVaultMetadata(
        name="Morini FXArbUSDTRY",
        short_description="Delta-neutral USD/TRY foreign-exchange arbitrage strategy.",
        description=("Morini Capital's strategy arbitrages spreads between USD/TRY rates on Turkish crypto exchanges and fiat rails. Its TRY positions are continuously hedged."),
        link="https://piku.co/vaults/detail/aFXArbUSDTRY",
    ),
    (1, HexAddress("0x827ce7e8e35861d9ac7fe002755767b695a5594a")): HandwrittenVaultMetadata(
        name="Morini StockMarketTRBasisTrade Vault",
        short_description="Turkish equity and single-stock-futures basis-trade strategy.",
        description=("Morini Capital's strategy captures pricing discrepancies between Turkish cash equities and their single-stock-futures counterparts on Borsa Istanbul."),
        link="https://piku.co/vaults/detail/StockMarketTRBasisTrade",
    ),
    (1, HexAddress("0x2bf11d2e04bc40daa95c24b8b90ec4f5c57dd326")): HandwrittenVaultMetadata(
        name="Morini CarryTradeUSDTRYLeverage Vault",
        short_description="Leveraged USD/TRY carry and futures-basis strategy.",
        description=("Morini Capital's strategy uses a leveraged carry trade to capture the TRY overnight interest rate and pricing discrepancies in USD/TRY futures."),
        link="https://piku.co/vaults/detail/CarryTradeUSDTRYLeverage",
    ),
}


#: Centaur's Ethereum-deployment Lighter pools, verified on 2026-10-26.
#:
#: Listing copy was supplied by the requester in the Centaur /add-curator request
#: on 2026-10-26 and lightly edited for publication. The supplied copy is the
#: source for the thematic/global equity remit of Post Fiat and the swing
#: trading across majors and memecoins described for Kole World; these
#: details are not quoted from the linked strategy pages. Official pages
#: corroborate identities, operator discretion, non-affiliation and fee use.
#: These are native pool identifiers on synthetic chain 9998, not EVM addresses.
#: The authoritative overview links each pool to its individual strategy page:
#: https://docs.centaur.io/strategies/lighter-pools/overview
CENTAUR_VAULT_METADATA: Final[dict[tuple[int, str], HandwrittenVaultMetadata]] = {
    (9998, "lighter-pool-281474976488848"): HandwrittenVaultMetadata(
        name="Post Fiat",
        short_description="Discretionary long/short equity and macro trading based on goodalexander's public posts.",
        description=("Discretionary long/short book across global equities and macro, built from @goodalexander's public posts. Thematic single-stock longs and shorts are held until he signals an exit or a level is hit. Operator fees fund [random, discretionary rebates](https://docs.centaur.io/strategies/lighter-pools/fees) for depositors with realised losses. Rebates are not insurance and do not guarantee recovery of losses or any return. No depositor has a right to a rebate; Centaur can alter, suspend or stop the programme at any time. @goodalexander is not affiliated with Centaur. See the [Post Fiat strategy](https://docs.centaur.io/strategies/lighter-pools/vaults/post-fiat)."),
        link="https://docs.centaur.io/strategies/lighter-pools/vaults/post-fiat",
    ),
    (9998, "lighter-pool-281474976488851"): HandwrittenVaultMetadata(
        name="Inverse 1000x",
        short_description="Takes the opposite side of Jonah's public crypto and US technology calls.",
        description=("A fade vault taking the opposite side of Jonah's (@jvb_xyz) calls on crypto and US technology, sourced from his X posts and the 1000x livestream and podcast. Market-wide index calls are excluded. Operator fees fund [random, discretionary rebates](https://docs.centaur.io/strategies/lighter-pools/fees) for depositors with realised losses. Rebates are not insurance and do not guarantee recovery of losses or any return. No depositor has a right to a rebate; Centaur can alter, suspend or stop the programme at any time. Jonah is not affiliated with Centaur. See the [Inverse 1000x strategy](https://docs.centaur.io/strategies/lighter-pools/vaults/inverse-1000x)."),
        link="https://docs.centaur.io/strategies/lighter-pools/vaults/inverse-1000x",
    ),
    (9998, "lighter-pool-281474976488853"): HandwrittenVaultMetadata(
        name="Serenity",
        short_description="Long exposure to semiconductors, memory and Korean technology based on aleabitoreddit's public thesis.",
        description=("Long book built from @aleabitoreddit's AI-bottleneck thesis: semiconductors, memory and Korean technology. Operator fees fund [random, discretionary rebates](https://docs.centaur.io/strategies/lighter-pools/fees) for depositors with realised losses. Rebates are not insurance and do not guarantee recovery of losses or any return. No depositor has a right to a rebate; Centaur can alter, suspend or stop the programme at any time. @aleabitoreddit is not affiliated with Centaur. See the [Serenity strategy](https://docs.centaur.io/strategies/lighter-pools/vaults/serenity)."),
        link="https://docs.centaur.io/strategies/lighter-pools/vaults/serenity",
    ),
    (9998, "lighter-pool-281474976488856"): HandwrittenVaultMetadata(
        name="Lazy Villager",
        short_description="Concentrated, high-conviction crypto trading based on The Giver's public posts.",
        description=("Concentrated, high-conviction crypto book built from The Giver's (@lazyvillager1) posts, taking contrarian positions. Operator fees fund [random, discretionary rebates](https://docs.centaur.io/strategies/lighter-pools/fees) for depositors with realised losses. Rebates are not insurance and do not guarantee recovery of losses or any return. No depositor has a right to a rebate; Centaur can alter, suspend or stop the programme at any time. The Giver is not affiliated with Centaur. See the [Lazy Villager strategy](https://docs.centaur.io/strategies/lighter-pools/vaults/lazy-villager)."),
        link="https://docs.centaur.io/strategies/lighter-pools/vaults/lazy-villager",
    ),
    (9998, "lighter-pool-281474976489166"): HandwrittenVaultMetadata(
        name="Kole World",
        short_description="Crypto swing trading across majors and memecoins based on Zoran Kole's public signals.",
        description=("Crypto swing book built from Zoran Kole's (@captain_kole) signals, spanning majors and memecoins. Operator fees fund [random, discretionary rebates](https://docs.centaur.io/strategies/lighter-pools/fees) for depositors with realised losses. Rebates are not insurance and do not guarantee recovery of losses or any return. No depositor has a right to a rebate; Centaur can alter, suspend or stop the programme at any time. Zoran Kole is not affiliated with Centaur. See the [Kole World strategy](https://docs.centaur.io/strategies/lighter-pools/vaults/kole-world)."),
        link="https://docs.centaur.io/strategies/lighter-pools/vaults/kole-world",
    ),
    (9998, "lighter-pool-281474976489165"): HandwrittenVaultMetadata(
        name="Black Bull",
        short_description="Crypto and crypto-adjacent equity longs based on Ansem's public posts.",
        description=("Long book built from Ansem's (@blknoiz06) posts: high-conviction core holdings plus rotational positions across crypto and crypto-adjacent equities. Operator fees buy and permanently burn $ANSEM on Solana. Ansem is not affiliated with Centaur or the buy-and-burn programme. See the [Black Bull strategy](https://docs.centaur.io/strategies/lighter-pools/vaults/black-bull)."),
        link="https://docs.centaur.io/strategies/lighter-pools/vaults/black-bull",
    ),
}


#: Official Travessia page for the reviewed Avalanche USDT vault.
TRAVESSIA_TAURI_VAULT_URL: Final[str] = "https://www.travessiacredit.com/vaults/43114/tauri/0x9c3da70cD7feDEAeF528d060ea99AcE133E08Fd2"

#: Handwritten strategy metadata for Travessia's Avalanche deployment.
#:
#: Accountable's public listing omits Travessia. The manager's vault page and
#: https://docs.travessiacredit.com/pages/tauri-case-study.html describe the
#: underlying business; https://www.travessiacredit.com/ names its relationships.
TRAVESSIA_TAURI_VAULT_METADATA: Final[dict[tuple[int, HexAddress], HandwrittenVaultMetadata]] = {
    (43114, HexAddress("0x9c3da70cd7fedeaef528d060ea99ace133e08fd2")): HandwrittenVaultMetadata(
        name="Travessia Tauri Vault",
        short_description="USDT loans funding Tauri Agrícola's grain purchases and transport in Brazil.",
        description=("Travessia's Tauri Vault lends USDT to Tauri Agrícola, a Brazilian grain trader. The loans pay for grain purchases and transport while Tauri waits for buyers to pay their invoices. Tauri supplies soy, grain and rice to animal-feed producers, poultry farmers and industrial buyers. Returns come from Tauri's profits on these trades. Travessia says a typical trade takes 5 to 15 days, allowing the money to fund successive purchases. Under the published terms, Tauri must repay the loans, absorb initial losses and manage the risk of exchange-rate changes. Delayed payments or problems with Tauri's business could cause investor losses or delay withdrawals. Travessia names Rabobank, Avalanche, RedStone, Accountable and Royco among the organisations it works with."),
        link=TRAVESSIA_TAURI_VAULT_URL,
    ),
}

#: Source-linked descriptive note, without investment-backing or guarantee claims.
TRAVESSIA_TAURI_VAULT_NOTE: Final[str] = f"""The [Travessia Tauri Vault]({TRAVESSIA_TAURI_VAULT_URL}) lends USDT to Tauri Agrícola to pay for grain purchases and transport until buyers pay their invoices. Returns come from Tauri's profits on these trades. Travessia says a typical trade takes 5 to 15 days, allowing the money to fund successive purchases. Under the published terms, Tauri must repay the loans, absorb initial losses and manage the risk of exchange-rate changes. Delayed payments or problems with Tauri's business could cause investor losses or delay withdrawals.

Travessia's [Tauri case study](https://docs.travessiacredit.com/pages/tauri-case-study.html) describes a Brazilian grain trader supplying soy, grain and rice to animal-feed producers, poultry farmers and industrial buyers.

On its [homepage](https://www.travessiacredit.com/), Travessia names Rabobank, Avalanche, RedStone, Accountable and Royco among the organisations it works with.
"""


#: Shared business description for Tauri's other reviewed deposit assets.
TRAVESSIA_TAURI_STRATEGY_DESCRIPTION: Final[str] = "Travessia's Tauri Vault lends depositors' money to Tauri Agrícola, a Brazilian grain trader. The loans pay for grain purchases and transport while Tauri waits for buyers to pay their invoices. Tauri supplies soy, grain and rice to animal-feed producers, poultry farmers and industrial buyers. Returns come from Tauri's profits on these trades. Travessia says a typical trade takes 5 to 15 days, allowing the money to fund successive purchases. Under the published terms, Tauri must repay the loans, absorb initial losses and manage the risk of exchange-rate changes. Delayed payments or problems with Tauri's business could cause investor losses or delay withdrawals. Travessia names Rabobank, Avalanche, RedStone, Accountable and Royco among the organisations it works with."

#: The official application's deployment catalogue confirms each chain, address
#: and deposit asset: https://www.travessiacredit.com/vaults.
TRAVESSIA_TAURI_VAULT_METADATA.update(
    {
        (chain_id, HexAddress(address.lower())): HandwrittenVaultMetadata(
            name=name,
            short_description=f"{denomination} deposits funding loans for Tauri Agrícola's grain purchases and transport in Brazil.",
            description=TRAVESSIA_TAURI_STRATEGY_DESCRIPTION,
            link=f"https://www.travessiacredit.com/vaults/{chain_id}/tauri/{address}",
        )
        for chain_id, address, denomination, name in (
            (1, "0x4C18E2bb9942b12b28e780acF2D9EC2DDA126df9", "AUSD", "Travessia Tauri Vault"),
            (1, "0xf84A37545e313E8177d80039158ed478C7Dc9079", "USDC", "Travessia Tauri Vault - USDC"),
            (1, "0xe4EE0fe4B09021FCdF76B165AA1e8eAF7d447c35", "USDT", "Travessia Tauri Vault - USDT"),
            (143, "0x8D24B48Cb736addb5B7069565F192A052F42Ba61", "AUSD", "Travessia Tauri Vault"),
        )
    }
)

#: Protocol-level background, not a claim about a particular vault's holdings.
NOON_YIELD_ENGINE_DESCRIPTION: Final[str] = "Across its products, Noon earns income from short-term US government debt, other loans and debt investments, lending through crypto platforms, and trading designed to reduce exposure to market price movements. Its sUSN token gives holders access to this mix of investments. Individual vaults can follow different strategies and withdrawal rules. Noon's public documents describe its wider business; they do not establish this vault's current investments."

#: Official public sources for Noon's yield model and vault-specific scope.
NOON_YIELD_ENGINE_SOURCES: Final[str] = "Noon explains its [sources of investment income](https://docs.noon.capital/1.-noon-the-basics/how-it-works) and the distinction between [individual vault strategies and sUSN](https://docs.noon.capital/1.-noon-the-basics/vaults)."

#: Accountable's launch announcement identifies SharpByte and Mu Digital as the
#: Asia-credit vault partners, and names staked AZND, muBOND and liquidity positions.
ASIA_CREDIT_STRATEGY_DESCRIPTION: Final[str] = "The Asia Credit Yield Vault accepts USDC to invest in Asian debt markets and provide funds for trading on crypto platforms. Accountable launched it with SharpByte Capital and Mu Digital. The launch announcement names staked AZND and muBOND among its investments, alongside funds supplied to trading pools. The aim is to earn income from debt investments and trading activity. Borrower defaults, software failures or difficulty selling investments could cause losses or delay withdrawals."

#: Neutral Trade's Solana Autopilot vault, the destination of its EVM feeder vaults.
NEUTRAL_AUTOPILOT_URL: Final[str] = "https://www.neutral.trade/strategies/neutral-autopilot"

#: Neutral Trade's update confirming the Ethereum feeder, Accountable's role and custody.
NEUTRAL_TRADE_UPDATE_URL: Final[str] = "https://www.neutral.trade/blog/september-october-2026-update"


#: Accountable vault pages for the Neutral Trade Autopilot feeders, keyed by
#: network name. Accountable uses the loan address, not the share-token address.
NEUTRAL_AUTOPILOT_ACCOUNTABLE_URLS: Final[dict[str, str]] = {
    "Ethereum": "https://yield.accountable.capital/vaults/0x56B935Fe5183cC0DE489233d032F9A4B8ec2f9Ff",
    "Monad": "https://yield.accountable.capital/vaults/0x5ee57E42DF67e5707F0CAE1a18DfeaDB4F0Df86c",
}


def _make_neutral_autopilot_metadata(network: str, other_network: str) -> HandwrittenVaultMetadata:
    """Build the reviewed copy for one Neutral Trade Autopilot feeder vault.

    Neutral Trade's Ethereum and Monad vaults, built with Accountable, are
    entry points to the same Solana Autopilot vault. Sharing one template keeps
    the explanation of that cross-linked capital identical on both networks,
    and each description links to the other network's vault. The description
    is Markdown with short paragraphs and ``####`` subheadings, following
    ``docs/README-vault-description-formatting.md``. Sources are recorded in
    ``docs/protocol-research/neutral-trade-autopilot-2026-10-29.md``.

    :param network: Network of the described feeder vault.
    :param other_network: Network of the other Accountable feeder vault.
    :return: Display metadata for the deployment.
    """
    link = NEUTRAL_AUTOPILOT_ACCOUNTABLE_URLS[network]
    other_link = NEUTRAL_AUTOPILOT_ACCOUNTABLE_URLS[other_network]
    description = f"""This {network} vault, built with [Accountable]({link}), is an entry point to [Neutral Autopilot]({NEUTRAL_AUTOPILOT_URL}), Neutral Trade's multi-strategy vault on Solana. It accepts USDC and passes it into the Solana vault, where Neutral Trade says most of the strategy's money is held. Accountable [calculates the vault's value independently](https://x.com/accountabledata/status/2106036446503047195) of Neutral Trade.

#### How the strategy works

Autopilot spreads deposits across strategies run by Neutral Trade and by outside trading firms, such as arbitrage between exchanges, collecting funding payments between futures traders, market making and options trading. It shifts the mix as results change.

Most of these strategies balance their trades to limit their dependence on whether prices rise or fall. Neutral Trade [caps strategies that bet on price direction](https://www.neutral.trade/blog/neutral-autopilot-launch) at **5% of the portfolio**.

#### Shared capital and custody

**This vault and a matching [{other_network} vault]({other_link}) both feed the same Solana vault.** Depositors on all three networks therefore share the same positions and the same centralised exchange accounts. Neutral Trade says this exchange capital is [held by the custodians Ceffu or Copper]({NEUTRAL_TRADE_UPDATE_URL}), and that trading firms can trade but cannot withdraw deposits.

#### Fees, withdrawals and risks

As of 29 October 2026, the vault's onchain fee settings charge **no management fee and a 3% performance fee** on gains, all of which goes to Accountable. Neutral Trade does not state whether its own Autopilot fees also apply to money arriving through these vaults.

Withdrawals are not instant: since 12 October 2026, Neutral Autopilot has settled withdrawal requests **weekly on Saturdays**. Depositors can still lose money through trading losses or the failure of an exchange or custodian, and withdrawals can be delayed.

#### Company

Neutral Trade was founded in 2024. Its [FAQ](https://www.neutral.trade/faq) names Solana Labs, YZi Labs, DRW Labs, Skyland Ventures, BlackPine and Monke Ventures as investors in the company; they do not guarantee vault returns."""
    return HandwrittenVaultMetadata(
        name="Neutral Trade Autopilot",
        short_description=f"{network} entry point to Neutral Trade's Solana-based Autopilot vault, which spreads USDC across several trading strategies designed to limit exposure to market direction.",
        description=description,
        link=link,
    )


#: Neutral Trade Autopilot feeder vaults built with Accountable.
NEUTRAL_AUTOPILOT_VAULT_METADATA: Final[dict[tuple[int, HexAddress], HandwrittenVaultMetadata]] = {
    (1, HexAddress("0x909dadbca7955614a455d9e7447ad4adb4902c8e")): _make_neutral_autopilot_metadata("Ethereum", "Monad"),
    (143, HexAddress("0xaabab7598be3c4fe58c593e73c2f5934b73b573e")): _make_neutral_autopilot_metadata("Monad", "Ethereum"),
}

#: Source-linked note explaining the cross-linked Autopilot feeder vaults.
NEUTRAL_AUTOPILOT_NOTE: Final[str] = f"This Accountable vault is a wrapper, or entry point, for Neutral Trade's Solana-based [Neutral Autopilot]({NEUTRAL_AUTOPILOT_URL}) vault, where Neutral Trade says the main capital is held. Neutral Trade's Ethereum and Monad Autopilot vaults are cross-linked: both feed the same Solana vault, so their depositors share its positions and its centralised exchange accounts. Neutral Trade says exchange capital is held in off-exchange custody with Ceffu or Copper and that trading firms cannot withdraw deposits, in its [September and October 2026 update]({NEUTRAL_TRADE_UPDATE_URL}). Accountable [calculates the vault's value independently](https://x.com/accountabledata/status/2106036446503047195). Neutral Trade's [FAQ](https://www.neutral.trade/faq) describes its redemption schedule and company investors."

#: Saturn PT-USDat on Monad, reviewed on 2026-11-02.
#:
#: Accountable's cached strategy describes the loop and withdrawal policy.
#: Saturn's current homepage distinguishes USDat from the separate sUSDat product.
#: See ``docs/protocol-research/saturn-pt-usdat-description.md`` for evidence limits.
SATURN_PT_USDAT_VAULT_METADATA: Final[dict[tuple[int, HexAddress], HandwrittenVaultMetadata]] = {
    (143, HexAddress("0x1a5b77cef5e4b6f806aeac6f6ea9213a617dc7e3")): HandwrittenVaultMetadata(
        name="Saturn PT-USDat Loop Vault",
        short_description="This vault invests USDC in tokens redeemable at a future date and borrows money to increase the investment, magnifying potential gains and losses.",
        description="""#### What the vault invests in

This vault invests USDC in PT-USDat and borrows more USDC to increase the investment. It aims to earn more from the tokens than it pays in borrowing costs, while taking on the risk of larger losses.

[USDat](https://tradingstrategy.ai/glossary/usdat) is Saturn's digital dollar: a [stablecoin](https://tradingstrategy.ai/glossary/stablecoin), meaning a token intended to keep a stable price. USDat is [backed by PayPal USD through PYUSDx](https://saturn.credit/), a token representing that backing. USDat is distinct from sUSDat, Saturn's separate investment product that receives income from company securities.

[Pendle](https://tradingstrategy.ai/glossary/pendle) is a marketplace that separates a token's future income or rewards from its redemption value. A [principal token](https://tradingstrategy.ai/glossary/principal-token), or PT, represents the redemption part; PT-USDat is the version associated with USDat. Its [maturity](https://tradingstrategy.ai/glossary/maturity) is the date when that redemption becomes available.

#### How it earns returns

The vault buys principal tokens below their redemption value and aims to earn the difference by holding them until maturity. Redemption is [measured in the asset specified by each market](https://docs.pendle.finance/pendle-v2/ProtocolMechanics/YieldTokenization/PT), rather than a guaranteed cash payment in US dollars. Selling before maturity can produce a different return because the market price changes.

The vault uses its tokens as [collateral](https://tradingstrategy.ai/glossary/collateral), assets pledged to secure a loan, and borrows USDC through [Morpho](https://tradingstrategy.ai/glossary/morpho), a lending platform. It invests the borrowed money in more PT-USDat and can repeat this process, known as [recursive looping](https://tradingstrategy.ai/glossary/recursive-looping). This creates [leverage](https://tradingstrategy.ai/glossary/leverage): a larger investment than depositors' money alone could buy.

Returns depend on the gain from buying tokens below their redemption value, after borrowing costs and fees. **The vault's return is not fixed:** borrowing rates can rise, reducing profits or causing losses, and borrowed money magnifies the effect. The strategy involves moving into tokens with a later maturity as the existing ones approach redemption, so the vault does not have a single end date.

#### What can cause losses

USDat can fall below its intended dollar value, and problems with its backing or redemption process can affect the tokens the vault holds. PT prices can also fall before maturity, while borrowing interest increases the debt. If the collateral no longer sufficiently covers the loan, [liquidation](https://tradingstrategy.ai/glossary/liquidation), a forced sale to repay lenders, can cause losses.

[Morpho's lending markets](https://docs.morpho.org/learn/concepts/blue/) rely on an [oracle](https://tradingstrategy.ai/glossary/oracle), a price feed used to value collateral. Incorrect prices, unsuitable market settings, mistakes by the manager or failures in the software controlling the funds can cause losses. Limited [liquidity](https://tradingstrategy.ai/glossary/liquidity), meaning too little money available to trade or repay borrowing, can make it harder to reduce the investment or return deposits.

#### Withdrawals

**Withdrawals are not immediate.** Under the [published withdrawal terms](https://yield.accountable.capital/vaults/0x593784188369E5e5f484025A1940cf437620C3Fe), requests made near the tokens' maturity can be settled through redemption, avoiding a sale of those tokens on the market. Otherwise, the vault sells tokens on Pendle in smaller batches as buyers and trading funds become available; selling early can reduce the amount returned.

The stated processing time is one to two weeks in most cases, with a stated limit of the earlier of maturity or two months. However, shortages of USDC in the Morpho market or buyers for PT-USDat can delay processing. Treat these as the operator's stated timings, not a guaranteed payment deadline.""",
        link="https://yield.accountable.capital/vaults/0x593784188369E5e5f484025A1940cf437620C3Fe",
    ),
}


#: Other reviewed Accountable deployments with manually researched descriptions.
#:
#: Sources and the limits of deployment-specific evidence are recorded in
#: ``docs/protocol-research/accountable-description-fill-2026-10-28.md``.
ACCOUNTABLE_HANDWRITTEN_VAULT_METADATA: Final[dict[tuple[int, HexAddress], HandwrittenVaultMetadata]] = {
    (42161, HexAddress("0x9fe29a3fec55414f70454e2dbe6522f48ced3e85")): HandwrittenVaultMetadata(
        name="Noon Symphony Yield Vault",
        short_description="USDC vault linked to Symphony's savings and rewards app, with investments provided by Noon.",
        description=("The Noon Symphony Yield Vault accepts USDC and is associated with Symphony's savings app. Symphony offers investment returns alongside travel and lifestyle rewards, and names Noon as a provider of the investments that generate those returns. " + NOON_YIELD_ENGINE_DESCRIPTION),
        link="https://www.symphony.io/blog/symphony-is-live-get-rewarded-for-saving-not-spending",
    ),
    (1, HexAddress("0xa73424f1ac94b3ef0d0c9af4f2967c87d4af25d9")): HandwrittenVaultMetadata(
        name="sUSN Delta Neutral Yield Vault",
        short_description="USDC vault associated with Noon's sUSN investment products.",
        description=("The sUSN Delta Neutral Yield Vault accepts USDC and is associated with Noon's sUSN investment products. Its name refers to trading that aims to reduce the effect of market price movements on returns. " + NOON_YIELD_ENGINE_DESCRIPTION),
        link="https://docs.noon.capital/1.-noon-the-basics/vaults",
    ),
    (1, HexAddress("0x0963c0f17d77e336ff75ed36c27d3a1522847615")): HandwrittenVaultMetadata(
        name="Noon Sophon Yield Vault",
        short_description="USDC vault from Noon's earlier Sophon offering.",
        description=("The Noon Sophon Yield Vault accepts USDC and takes its name from Noon's earlier Sophon offering. " + NOON_YIELD_ENGINE_DESCRIPTION),
        link="https://docs.noon.capital/6.-resources/contract-addresses-and-oracles",
    ),
    (143, HexAddress("0x4c0d041889281531ff060290d71091401caa786d")): HandwrittenVaultMetadata(
        name="Asia Credit Yield Vault",
        short_description="USDC investments in Asian debt markets and trading pools, launched with SharpByte Capital and Mu Digital.",
        description=ASIA_CREDIT_STRATEGY_DESCRIPTION,
        link="https://www.linkedin.com/posts/accountablecapital_verifiable-yield-arrives-on-monad-foundation-activity-7398798395642982401-6WqP",
    ),
    **NEUTRAL_AUTOPILOT_VAULT_METADATA,
    **SATURN_PT_USDAT_VAULT_METADATA,
}

#: Source citations for reviewed Accountable vaults. These descriptive notes
#: do not introduce exclusionary vault flags.
ACCOUNTABLE_HANDWRITTEN_VAULT_NOTES: Final[dict[tuple[int, HexAddress], str]] = {key: (f"{metadata.description}\n\nSee the [official Tauri vault page]({metadata.link}), [operator case study](https://docs.travessiacredit.com/pages/tauri-case-study.html) and [Travessia's reported relationships](https://www.travessiacredit.com/).") for key, metadata in TRAVESSIA_TAURI_VAULT_METADATA.items()}
ACCOUNTABLE_HANDWRITTEN_VAULT_NOTES.update(
    {
        key: f"{metadata.description}\n\n{NOON_YIELD_ENGINE_SOURCES}"
        for key, metadata in ACCOUNTABLE_HANDWRITTEN_VAULT_METADATA.items()
        if key
        in {
            (42161, "0x9fe29a3fec55414f70454e2dbe6522f48ced3e85"),
            (1, "0xa73424f1ac94b3ef0d0c9af4f2967c87d4af25d9"),
            (1, "0x0963c0f17d77e336ff75ed36c27d3a1522847615"),
        }
    }
)
ACCOUNTABLE_HANDWRITTEN_VAULT_NOTES[42161, HexAddress("0x9fe29a3fec55414f70454e2dbe6522f48ced3e85")] += " Symphony identifies Noon in its [launch announcement](https://www.symphony.io/blog/symphony-is-live-get-rewarded-for-saving-not-spending)."
ACCOUNTABLE_HANDWRITTEN_VAULT_NOTES[1, HexAddress("0x0963c0f17d77e336ff75ed36c27d3a1522847615")] += " Noon lists its separate Sophon-network tokens as discontinued in its [token directory](https://docs.noon.capital/6.-resources/contract-addresses-and-oracles). This [vault is on Ethereum](https://etherscan.io/address/0x0963c0f17d77e336ff75ed36c27d3a1522847615#code); that notice does not establish whether this vault is still operating."
ACCOUNTABLE_HANDWRITTEN_VAULT_NOTES[143, HexAddress("0x4c0d041889281531ff060290d71091401caa786d")] = f"{ASIA_CREDIT_STRATEGY_DESCRIPTION}\n\nAccountable's [Monad launch announcement](https://www.linkedin.com/posts/accountablecapital_verifiable-yield-arrives-on-monad-foundation-activity-7398798395642982401-6WqP) names the partners and investments. [SharpByte Capital](https://www.sharpbyte.xyz/) describes its investment management business."
ACCOUNTABLE_HANDWRITTEN_VAULT_NOTES.update(dict.fromkeys(NEUTRAL_AUTOPILOT_VAULT_METADATA, NEUTRAL_AUTOPILOT_NOTE))
# Use the dedicated source-linked Avalanche note instead of the generic Tauri note.
ACCOUNTABLE_HANDWRITTEN_VAULT_NOTES[43114, HexAddress("0x9c3da70cd7fedeaef528d060ea99ace133e08fd2")] = TRAVESSIA_TAURI_VAULT_NOTE


def _make_alphaping_morpho_metadata(
    chain_id: int,
    address: HexAddress,
    name: str,
    asset: str,
    *,
    short_description: str,
    strategy: str,
    additional_risks: str = "",
) -> HandwrittenVaultMetadata:
    """Build source-linked copy for one reviewed AlphaPing Morpho deployment.

    The strategy text describes the published mandate rather than promising
    that current collateral allocations or liquidity remain constant.

    :param chain_id: Deployment chain ID.
    :param address: Reviewed share-token address.
    :param name: Research display name; adapters retain their onchain names.
    :param asset: Denomination token symbol.
    :param short_description: One-sentence listing summary.
    :param strategy: Researched explanation of the vault's lending exposure.
    :param additional_risks: Strategy-specific risks beyond ordinary lending.
    :return: Source-linked display metadata.
    """
    chain = {1: "ethereum", 8453: "base", 42161: "arbitrum", 999: "hyperevm"}[chain_id]
    link = f"https://app.morpho.org/{chain}/vault/{address}"
    risks = "Risks include collateral price changes, oracle errors, smart contract failures and insufficient liquidation liquidity."
    if additional_risks:
        risks = f"{risks} {additional_risks}"
    return HandwrittenVaultMetadata(
        name=name,
        short_description=short_description,
        description=(f"This AlphaPing-associated [Morpho lending vault]({link}) is denominated in {asset}. {strategy}\n\nDepositors earn interest paid by borrowers who post collateral to access loans. {risks} Withdrawals depend on available {asset} liquidity."),
        link=link,
    )


#: AlphaPing deployment inventory reviewed on 2026-10-28.
#:
#: Frozen from the union of Morpho V1/V2 owner and curator matches for
#: 0x6788c8ad65e85cca7224a0b46d061ef7d81f9da5 and
#: 0xeb4af6fa3afa08b10d593ec8ff87efb03bc04645. Excludes two ``zzzz``
#: deployments, ``(Deployer)`` and two installer contracts. Wallet association
#: establishes involvement, not a guarantee of unchanged curation or mandate.
#: Sources, aliases, exclusions and the allocation snapshot are recorded in
#: ``docs/protocol-research/alphaping.md``.
ALPHAPING_MORPHO_VAULT_METADATA: Final[dict[tuple[int, HexAddress], HandwrittenVaultMetadata]] = {
    (chain_id, address): _make_alphaping_morpho_metadata(chain_id, address, name, asset, short_description=summary, strategy=strategy, additional_risks=risks)
    for chain_id, address, name, asset, summary, strategy, risks in (
        (1, HexAddress("0x0bf0164d17469241b6e086da4016dcc54feaa334"), "Alpha USDC Delta V2", "USDC", "USDC lending with exposure to hedged carry, basis and arbitrage strategies.", "Its published Delta mandate targets hedged strategies, including funding spreads, basis trades and arbitrage across spot and derivatives markets.", "Hedges can fail and underlying strategies may use leverage or depend on offchain counterparties."),
        (1, HexAddress("0x153bd1abe60104bd46aa05a27fa12d1346d64a57"), "Alpha USDC Forex V2 / Acuto", "USDC", "USDC lending against tokenised Turkish currency and equity strategies.", "It lends USDC against tokens representing [Morini/Piku investment strategies](https://morini.capital/). At the October 2026 review, its configured markets accepted tokens for leveraged USD/TRY carry, Turkish equity basis trading and hedged currency arbitrage, as well as Piku's yield-bearing USP token. [Piku describes](https://piku.co/blog/alphaping-piku-morpho-usp-vault) how borrowers may use the loans to increase their underlying strategy exposure.", "These exposures add collateral valuation, offchain counterparty and leverage risks."),
        (999, HexAddress("0x242572d6f1af7111bca807ecdd0f74108ceaed5d"), "Alpha USDT Prime", "USD₮0", "USD₮0 lending across AlphaPing-selected credit markets on HyperEVM.", "Its published Prime mandate allocates across selected lending markets and strategies, with allocations adjusted as market conditions change.", ""),
        (1, HexAddress("0x35cbe8542e70fa2f7f9cdf129f19e593f4b4f560"), "Alpha USDC Asia V2", "USDC", "USDC lending with exposure to Asia-linked real-world asset strategies.", "Its published Asia mandate targets overcollateralised credit backed by Asia-linked real-world assets, potentially including private credit, trade finance and asset-backed strategies.", "Real-world assets add valuation, counterparty and legal enforcement risks."),
        (8453, HexAddress("0x44dd77d51629987d9555c762bf09903928c70206"), "Alpha USDC Prime V2", "USDC", "USDC lending across AlphaPing-selected credit markets on Base.", "Its published Prime mandate allocates across selected lending markets and strategies, with allocations adjusted as market conditions change.", ""),
        (1, HexAddress("0x610f5b68bd1eed68af649a3fd3dc2caa1ee4ae7e"), "Alpha LINK Enhanced V2", "LINK", "LINK lending with exposure to structured credit and liquidity strategies.", "Its published Enhanced mandate supplies LINK to strategy-driven credit and liquidity venues, including structured borrowing and incentive-supported markets. AlphaPing describes its [Enhanced mandates](https://alphaping.ch/enhanced-vaults) as allowing broader collateral and more complex exposures than Core.", "Structured exposures can add leverage and counterparty risks."),
        (1, HexAddress("0x951a9f4a2ce19b9dea6b37e691d076a345b6c0f8"), "Alpha USDC Enhanced V2", "USDC", "USDC lending against structured and strategy-based onchain assets.", "Its published mandate lends against a broader range of structured and strategy-based assets. AlphaPing's [Enhanced framework](https://alphaping.ch/enhanced-vaults) permits broader collateral eligibility and more complex exposure structures within mandate limits.", "Structured assets can add valuation, leverage and counterparty risks."),
        (1, HexAddress("0x9f39b13bb472126d6937bf25a39338e664eefa82"), "Alpha USDC Prime V2", "USDC", "USDC lending across AlphaPing-selected credit markets on Ethereum.", "Its published Prime mandate allocates across selected lending markets and strategies, with allocations adjusted as market conditions change.", ""),
        (1, HexAddress("0xbb5ad5d522684de9dd3f545fa6d6ac5bbca4710e"), "Alpha WETH Core V2", "WETH", "WETH lending through AlphaPing's Core vault range on Ethereum.", "It supplies WETH to selected Morpho lending markets. AlphaPing's published [Core framework](https://alphaping.ch/core-vaults) prioritises established liquid assets and overcollateralised credit; its eligible collateral is not detailed in public documentation.", ""),
        (1, HexAddress("0xd0634bf57921ef4068f284f5e78a3f2623e20129"), "Chaince USDC Yield", "USDC", "USDC lending operated in cooperation with Chaince Research and AlphaPing.", "The published vault description identifies Chaince Research LLC, a subsidiary of Chaince Digital, as operating the product in cooperation with AlphaPing. The mandate supplies USDC across a diversified set of overcollateralised lending markets.", ""),
        (1, HexAddress("0xd8cd72a2eb7a4312404c00aed5172c0026da0c27"), "Alpha Frax USD Enhanced V2", "frxUSD", "frxUSD lending across structured credit and liquidity strategies.", "Its published mandate deploys frxUSD across structured borrowing markets, incentive-supported pools and credit venues associated with the Frax ecosystem. AlphaPing's [Enhanced framework](https://alphaping.ch/enhanced-vaults) allows broader collateral and more complex exposures.", "Underlying structured strategies can add valuation, leverage and counterparty risks."),
        (1, HexAddress("0xeb6719c14ba01bf1d6bfb78a65f63f12fabf202c"), "Alpha APXUSD V2", "apxUSD", "apxUSD lending across selected overcollateralised credit markets.", "Its published mandate allocates apxUSD across overcollateralised lending opportunities based on risk, liquidity and market conditions.", ""),
        (1, HexAddress("0xf1ca44eea3a4effcb195a970a2f1d8553f76f9a1"), "Alpha USDC Core V2", "USDC", "USDC lending under AlphaPing's conservative Core credit mandate.", "Its published mandate targets short-duration, overcollateralised credit. AlphaPing's [Core framework](https://alphaping.ch/core-vaults) prioritises established liquid assets, conservative collateral thresholds and constrained market allocations.", ""),
        (1, HexAddress("0xfa7ed49eb24a6117d8a3168eee69d26b45c40c63"), "Alpha ZCHF Vault", "ZCHF", "ZCHF lending across selected liquid-collateral markets.", "Its published mandate supplies ZCHF across liquid-collateral markets and rebalances lending allocations as conditions change.", ""),
        (1, HexAddress("0xf9b85b19f6885511165505299648e6d052e8d4c8"), "AlphaPing USDC Core", "USDC", "USDC lending with a published focus on capital preservation and market liquidity.", "Its published Core mandate prioritises capital preservation, income from lending and market liquidity, with monitoring of collateral quality, utilisation and counterparty exposure.", ""),
        (8453, HexAddress("0xea47a35aaa60302b4816d920856ddc708ad181f6"), "Alpha wETH Core", "WETH", "WETH lending through AlphaPing's Core vault range on Base.", "It supplies WETH to selected Morpho lending markets. Public documentation does not identify this deployment's eligible collateral.", ""),
        (1, HexAddress("0xda4d1a3187eba9ecaa137867bd4541f78d51638e"), "Alpha MUSD Core", "MUSD", "MUSD-denominated lending through AlphaPing's Morpho Core vault.", "Its published mandate seeks lending returns denominated in Mezo's MUSD stablecoin. Its public description does not specify the eligible collateral.", ""),
        (1, HexAddress("0xce22b5fb17ccbc0c5d87dc2e0df47dd71e3adc0a"), "USDU Core", "USDU", "USDU lending through curated Morpho borrowing markets.", "Its published mandate allocates to USDU lending markets with curated borrower access and monitored credit exposures, supporting liquidity in the USDU ecosystem.", ""),
        (1, HexAddress("0xb0f05e4de970a1aaf77f8c2f823953a367504ba9"), "ALPHA USDC Core / Hawkwood", "USDC", "USDC lending through the AlphaPing deployment originally named ALPHA USDC Core.", "Originally published as ALPHA USDC Core and subsequently named Hawkwood, this deployment supplies USDC to selected Morpho markets. Its original mandate described lending to strategy-based assets and supporting market liquidity.", ""),
        (1, HexAddress("0x89610f2125a54547a7fb2a1b7926be734a632255"), "Nova WETH Vault", "WETH", "WETH lending through an AlphaPing-associated Nova vault.", "It supplies WETH to Morpho borrowing markets. Public documentation does not identify this deployment's eligible collateral.", ""),
        (1, HexAddress("0x874e7fb1abb4c27a7bbeeefa39e888b63181939c"), "AlphaPing USDC Prime", "USDC", "USDC lending combining AlphaPing's Core and Frontier credit opportunities.", "Its published Prime mandate combines Core lending exposures with higher-risk Frontier opportunities, adjusting allocations with liquidity, counterparty exposure and market conditions.", "Frontier exposures can introduce less liquid collateral and additional counterparty risks."),
        (1, HexAddress("0x6701957aaa39e9352a42729cc65436a4c945cb90"), "AlphaPing PT Frontier", "USDC", "USDC lending targeting higher-yield Frontier credit opportunities.", "Its published Frontier mandate targets emerging-market yield opportunities with monitoring of liquidity, counterparty exposure and protocol performance. Its public description does not identify the principal-token positions.", "Emerging credit markets can have less liquid collateral and additional counterparty risks."),
        (1, HexAddress("0x6619f92861c760ad11ba0d56e8ed63a33ecce22b"), "Alpha ZCHF Safe Vault", "ZCHF", "ZCHF lending under a published Bitcoin-only collateral mandate.", "Its published mandate describes a Bitcoin-only lending and borrowing environment denominated in ZCHF. The product name does not imply protection from loss.", ""),
        (1, HexAddress("0x52317a47585a6acdfbd7a29b494c3e2baae96abc"), "Alpha MUSD", "MUSD", "MUSD-denominated lending through AlphaPing's Morpho vault.", "Its published mandate seeks lending returns denominated in Mezo's MUSD stablecoin. Its public description does not specify the eligible collateral.", ""),
        (1, HexAddress("0x47fe8ab9ee47dd65c24df52324181790b9f47efc"), "Alpha WETH Core / Villandrando", "WETH", "WETH lending through the AlphaPing deployment originally named Alpha WETH Core.", "Originally published as Alpha WETH Core and subsequently named Villandrando, this deployment supplies WETH to selected Morpho markets. [AlphaPing's product page](https://alphaping.ch/vaults/0x47fe8ab9ee47dd65c24df52324181790b9f47efc) describes an overcollateralised lending mandate.", ""),
        (1, HexAddress("0x3c124fb80e6eedd88d108c2f04013ae5cd571abc"), "Falcon USDf Core", "USDf", "USDf lending against synthetic yield-bearing stablecoins and other selected collateral.", "Its published mandate lends Falcon's USDf against synthetic yield-bearing stablecoins and other selected assets.", "Synthetic stablecoins and their underlying strategies add issuer, hedging and valuation risks."),
        (1, HexAddress("0xa79a5fb6f619da3ed71087fb5cd33b16a5b666b5"), "Nova fxUSD Vault", "fxUSD", "fxUSD lending through an AlphaPing-associated Nova vault.", "It supplies fxUSD to Morpho borrowing markets. Public documentation does not identify this deployment's eligible collateral.", ""),
        (1, HexAddress("0x76dedaf4ec78777716bdeba484037c9d5fbf5d11"), "Alpha USDT Core", "USDT", "USDT lending through AlphaPing's Core vault range on Ethereum.", "It supplies USDT to selected Morpho lending markets. Public documentation does not identify this deployment's eligible collateral.", ""),
        (42161, HexAddress("0x4c289073eb6679393890b85eec9d604271c18c28"), "Alpha USDC Core", "USDC", "USDC lending through AlphaPing's Core vault range on Arbitrum.", "It supplies USDC to selected Morpho lending markets. Public documentation does not identify this deployment's eligible collateral.", ""),
        (8453, HexAddress("0x4a4de4757d2a04d1e12bcc21068288caad6e19a7"), "Alpha cbBTC Core", "cbBTC", "cbBTC lending through AlphaPing's Core vault range on Base.", "It supplies Coinbase Wrapped BTC to selected Morpho lending markets. Public documentation does not identify this deployment's eligible collateral.", "The denomination token also depends on its wrapped-Bitcoin issuer and redemption arrangements."),
        (42161, HexAddress("0x23faff4f253b85834d9d37f97ea807ec46d1ec9e"), "Alpha wETH Core", "WETH", "WETH lending through AlphaPing's Core vault range on Arbitrum.", "It supplies WETH to selected Morpho lending markets. Public documentation does not identify this deployment's eligible collateral.", ""),
        (8453, HexAddress("0x2365975ca06f99d5da5acfc70f2581b8d194f8aa"), "Alpha USDC Core", "USDC", "USDC lending through AlphaPing's Core vault range on Base.", "It supplies USDC to selected Morpho lending markets. Public documentation does not identify this deployment's eligible collateral.", ""),
        (42161, HexAddress("0x0f841bd670eaeb6be0a173c06efefbad09abb0f4"), "Alpha USDT Core", "USDT0", "USDT0 lending through AlphaPing's Core vault range on Arbitrum.", "It supplies USDT0 to selected Morpho lending markets. Public documentation does not identify this deployment's eligible collateral.", ""),
    )
}


def _make_alphaping_ipor_metadata(address: HexAddress, name: str, asset: str, strategy: str, *, deprecated: bool = False) -> HandwrittenVaultMetadata:
    """Build copy for one AlphaPing-labelled IPOR Fusion deployment.

    IPOR's public app configuration supplies the strategy and atomist identity,
    including the explicitly deprecated deployment. The review snapshot is
    documented alongside the Morpho inventory.

    :param address: Reviewed Ethereum vault address.
    :param name: IPOR configuration display name.
    :param asset: Denomination token symbol.
    :param strategy: Published borrowing-loop mechanics.
    :param deprecated: Whether IPOR explicitly labels this deployment deprecated.
    :return: Source-linked description and one-sentence summary.
    """
    link = f"https://app.ipor.io/fusion/ethereum/{address}"
    status = "IPOR labels this deployment deprecated. " if deprecated else ""
    summary = "Deprecated sUSDf borrowing loop managed by AlphaPing on IPOR Fusion." if deprecated else f"Leveraged {asset} strategy using Falcon assets and Morpho borrowing loops."
    return HandwrittenVaultMetadata(
        name=name,
        short_description=summary,
        description=(f"{status}This AlphaPing-managed [IPOR Fusion vault]({link}) is denominated in {asset}. {strategy}\n\nReturns depend on the underlying Falcon yield exceeding borrowing and execution costs. Repeated borrowing amplifies losses as well as gains. Risks include liquidation, Falcon counterparty and stablecoin risks, oracle errors, smart contract failures and insufficient exit liquidity."),
        link=link,
    )


#: Ethereum IPOR deployments labelled ``atomist: Alphaping`` in the public app
#: configuration reviewed on 2026-10-28. All three were hidden from its public
#: listing; only the middle deployment was explicitly labelled deprecated.
ALPHAPING_IPOR_VAULT_METADATA: Final[dict[tuple[int, HexAddress], HandwrittenVaultMetadata]] = {
    (1, HexAddress("0xb4790cfdf1df71c2e4ac2f5c43dbcb975ad447ae")): _make_alphaping_ipor_metadata(
        HexAddress("0xb4790cfdf1df71c2e4ac2f5c43dbcb975ad447ae"),
        "Leveraged Falcon USDC Core",
        "USDC",
        "The published strategy deposits USDC into Falcon USDC Core and uses the resulting vault shares as Morpho collateral to borrow USDC. Borrowed USDC is exchanged for USDf and staked for sUSDf, which is also used as collateral for further USDC borrowing and reinvestment.",
    ),
    (1, HexAddress("0x29d322dd088e9b9d1416f43188954f08748fafbb")): _make_alphaping_ipor_metadata(
        HexAddress("0x29d322dd088e9b9d1416f43188954f08748fafbb"),
        "Leveraged sUSDf (Deprecated)",
        "sUSDf",
        "The published strategy posts sUSDf as Morpho collateral, borrows USDC, exchanges it for USDf and stakes it for more sUSDf. The new sUSDf is supplied as collateral and the borrowing cycle repeats.",
        deprecated=True,
    ),
    (1, HexAddress("0xb530a1b5259a71187f1d69acf0488f102637a3ed")): _make_alphaping_ipor_metadata(
        HexAddress("0xb530a1b5259a71187f1d69acf0488f102637a3ed"),
        "Leveraged sUSDf",
        "sUSDf",
        "The published strategy posts sUSDf as Morpho collateral, borrows USDC, exchanges it for USDf and stakes it for more sUSDf. The new sUSDf is supplied as collateral and the borrowing cycle repeats.",
    ),
}

#: Reviewed AlphaPing copy shared by live adapters and the metadata-only repair.
ALPHAPING_VAULT_METADATA: Final[dict[tuple[int, HexAddress], HandwrittenVaultMetadata]] = {
    **ALPHAPING_MORPHO_VAULT_METADATA,
    **ALPHAPING_IPOR_VAULT_METADATA,
}


#: Unified avUSDC vault on Base, reviewed on 2026-11-05.
#:
#: The fee-allocation table and announcement agree on the 70% LP share;
#: the documentation's introductory 100% claim conflicts with its own table.
#: Liquidity limits are established by the reviewed implementations, not a
#: promise of current exit availability. Protocol and curator copy is separate.
#: https://docs.veranta.xyz/liquidity-providers/veranta-lp-vault-avusdc
#: https://docs.veranta.xyz/liquidity-providers/risk-management
#: https://www.veranta.xyz/blog/systematic-avnt-buybacks-and-burns
#: docs/protocol-research/veranta-0x944766f715b51967e56afde5f0aa76ceacc9e7f9.md
VERANTA_VAULT_METADATA: Final[dict[tuple[int, HexAddress], HandwrittenVaultMetadata]] = {
    (8453, HexAddress("0x944766f715b51967e56afde5f0aa76ceacc9e7f9")): HandwrittenVaultMetadata(
        name="Avantis USDC Vault",
        short_description="USDC supplied to back trading positions and earn a share of trading fees.",
        description=(
            "Deposits back traders' positions in cryptocurrency, currency, commodity and index markets. "
            "Depositors receive avUSDC tokens representing their share of the pool and earn "
            "[trading fee income](https://docs.veranta.xyz/liquidity-providers/veranta-lp-vault-avusdc).\n\n"
            "Idle capital may also be placed in other investments to earn income. "
            "The current investments, if any, have not been confirmed.\n\n"
            "#### Trading income\n\n"
            "- Vault depositors receive **70% of fees collected on opening, closing and profitable trades** under the "
            "protocol's [fee allocation](https://www.veranta.xyz/blog/systematic-avnt-buybacks-and-burns).\n"
            "- Vault depositors also receive **100% of margin fees**, which traders pay for using the pool's capital.\n"
            "- The remaining **30% of fees on opening, closing and profitable trades** buys the protocol's AVNT token "
            "and permanently removes it from circulation.\n"
            "- Fees from forced closures of underfunded trading positions go to the protocol treasury to fund operations.\n\n"
            "#### Payouts and withdrawals\n\n"
            "Trader losses build a reserve used to pay trader profits before drawing on deposited capital. "
            "Depositors earn trading fees rather than receiving those losses directly, and **deposits can lose value** if the reserve runs out.\n\n"
            "Withdrawals depend on money being available in the pool and limits on how much capital can be removed while backing trading positions. "
            "The displayed withdrawal fee is **0.5%**. "
            "The actual withdrawal fee is **dynamic** and follows the "
            "[reserve-based fee schedule](https://docs.veranta.xyz/liquidity-providers/risk-management)."
        ),
        link="https://tradingstrategy.ai/vaults/veranta-usdc-vault",
    ),
}


#: AlphaPrimer USDC Vault on Arbitrum, reviewed on 2026-12-15.
#:
#: Sources: the verified version 3.5.2 contract and the published bot source.
#: The timelock delay and the Safe's 4-of-5 threshold were read onchain.
ALPHAPRIMER_VAULT_METADATA: Final[dict[tuple[int, HexAddress], HandwrittenVaultMetadata]] = {
    (42161, HexAddress("0x87ef5c25203886b1026ad907e7f84fbaabdf1fa9")): HandwrittenVaultMetadata(
        name="AlphaPrimer USDC Vault",
        short_description="The vault lends deposits on Aave, Compound or Fluid and switches markets only if another offers at least two percentage points more interest.",
        description=(
            "#### Vault's trading strategy\n\n"
            "The vault earns interest by lending deposits to borrowers on "
            "[Aave V3](https://aave.com/), [Compound V3](https://compound.finance/) or [Fluid](https://fluid.io/). "
            "It lends in **one market at a time** and does not borrow to increase returns.\n\n"
            "The vault's software [checks lending rates every 30 minutes](https://github.com/alphaprimer-research/defi-autopilot/blob/main/bot/run.py). "
            "It switches automatically to the [highest-paying market](https://github.com/alphaprimer-research/defi-autopilot/blob/main/bot/yield_monitor.py) "
            "if its rate exceeds the current rate by at least **two percentage points**. "
            "Transfers take place only during hours when transaction costs are usually low.\n\n"
            "#### Withdrawals and control\n\n"
            "The vault draws on the active lending market to pay withdrawals. "
            "If borrowers have used most of the available funds, depositors may have to wait for loans to be repaid.\n\n"
            "The software can move deposits between the three markets but cannot withdraw them for the operator. "
            "[Changes to the vault's code](https://github.com/alphaprimer-research/defi-autopilot#roles) require approval from four of five keyholders and a 24-hour wait.\n\n"
            "The operator has published **no independent audit**. "
            "The [security review](https://github.com/alphaprimer-research/defi-autopilot/blob/main/security/SECURITY_REVIEW.md) does not name its reviewer."
        ),
        link="https://tradingstrategy.ai/vaults/alphaprimer-usdc-vault",
    ),
}


#: Both publicly documented Birch Hill deployments on Base, reviewed 2026-11-06.
#: Exact identities: each vault book's technical appendix / onchain references.
#: The platform also shows unnamed coming-soon products without deployment addresses.
BIRCH_HILL_VAULT_METADATA: Final[dict[tuple[int, HexAddress], HandwrittenVaultMetadata]] = {
    (8453, HexAddress("0xb038cf3e233b78225f6d350ac8319bec8457db4a")): HandwrittenVaultMetadata(
        name="Birch Hill Groma Ecosystem USDC",
        short_description="USDC loans secured by tokenised shares in a residential property portfolio, earning interest from borrowers.",
        description=(
            "Deposited USDC funds loans to GromaCorp and verified holders of GRO, a token representing shares in GromaREIT's residential properties in Boston and Providence. "
            "Borrowers pledge their GRO shares as security and pay interest, which increases the value of depositors' vault shares after fees. "
            "The [vault book](https://docs.birchhill.io/vault-books/birch-hill-groma-ecosystem-usdc-vault) also describes a smaller allocation to loans secured by cbBTC, Coinbase's bitcoin-backed token, to help meet withdrawals.\n\n"
            "#### Access and fees\n\n"
            "**Direct deposits do not require identity verification**; the [October 2026 launch announcement](https://research.birchhill.io/p/introducing-birch-hill-ecosystem) distinguishes this from access through the operator's app, which requires identity checks. "
            "The vault charges [**10% of investment gains**](https://tradingstrategy.ai/vaults/birch-hill-rwa-usdc) as a [performance fee](https://tradingstrategy.ai/glossary/performance-fee) and no management fee.\n\n"
            "#### Withdrawals and losses\n\n"
            "Withdrawals depend on USDC being available rather than lent out. "
            "Most lending is secured by one issuer's property shares, so falling property values or insufficient recoveries from a default can reduce depositors' capital. "
            "GRO shares have transfer restrictions and limited quarterly redemptions, which can delay recovery when loans are not repaid."
        ),
        link="https://tradingstrategy.ai/vaults/birch-hill-rwa-usdc",
    ),
    (8453, HexAddress("0xa5afd3a598ef000a5edd96ed65929ac7a6feea39")): HandwrittenVaultMetadata(
        name="Birch Hill RWA USDC",
        short_description="USDC allocated to lending vaults backed by tokenised real-world assets, for verified accredited and institutional investors.",
        description=(
            "Deposited USDC is allocated to lending vaults that finance asset issuers and token holders. "
            "The [investment mandate](https://docs.birchhill.io/vault-books/birch-hill-rwa-usdc/1.-strategy-mandate) combines positions in Birch Hill Ecosystem vaults with uninvested USDC; borrowers' interest flows through those positions into the value of depositors' shares.\n\n"
            "The [current platform](https://birchhill.io/platforms) identifies this as the Flagship allocation product advised by BH Digital Asset Management. "
            "Its [Groma Ecosystem investment](https://tradingstrategy.ai/vaults/birch-hill-rwa-usdc) lends against GRO, shares in a residential property portfolio, with a smaller allocation to loans secured by cbBTC, Coinbase's bitcoin-backed token.\n\n"
            "#### Access and fees\n\n"
            "**Access is restricted to verified accredited and institutional investors.** "
            "The [access requirements](https://docs.birchhill.io/vault-books/birch-hill-rwa-usdc/4.-access-and-monitoring) include identity checks, investor eligibility verification and wallet screening, with approval checked before deposits and withdrawals. "
            "The [published Flagship fee](https://docs.birchhill.io/vault-books/birch-hill-rwa-usdc/2.-structure-and-loan-flow) is **10% of interest earned**; underlying Ecosystem vaults also publish their own fees, so this figure should not be read as a combined cost.\n\n"
            "#### Withdrawals and losses\n\n"
            "Uninvested USDC and the underlying vaults' available funds support withdrawals between borrower repayments; access approval does not guarantee immediate liquidity. "
            "Losses in the lending vaults reduce the value of this vault's shares, including shortfalls when assets pledged by defaulting borrowers cannot cover their debt."
        ),
        link="https://tradingstrategy.ai/vaults/birch-hill-rwa-usdc-2",
    ),
}


#: GLV [USDG-USDG] on Arbitrum (42161), marketed as the GMX Dollar Vault.
#: Reviewed on 2026-11-12 against GMX's own announcements and documentation.
#:
#: The seven-market list and the launch-boost terms are dated because GMX
#: plans to add markets and publish later boost rates. The GLV holds GM pool
#: tokens whose pools hold only USDG; depeg and issuer risk are our reading of
#: that structure, not a GMX statement. The Morpho post says shares can be pledged to borrow USDG in a
#: Gauntlet-curated market; its 28% looped-yield estimate is omitted.
#: No migration is needed: each successful GMX catalogue sync, run on every
#: Arbitrum scan cycle, rewrites the description fields of the products it returns.
#: https://gmxio.substack.com/p/deposit-dollars-earn-dollars-the
#: https://x.com/GMX_IO/status/2107456878548570618
#: https://x.com/GMX_IO/status/2118496905760272473
#: https://x.com/GMX_IO/status/2120494428213420489
#: https://docs.gmx.io/docs/providing-liquidity/
#: https://docs.gmx.io/docs/usdg-launch-boost/
#: https://tradingstrategy.ai/vaults/glv-usdg-usdg
GMX_VAULT_METADATA: Final[dict[tuple[int, str], HandwrittenVaultMetadata]] = {
    (42161, "0x4cd5a94a30876320ac65f2e192493ee476f13866"): HandwrittenVaultMetadata(
        name="GLV [USDG-USDG]",
        short_description="The vault supplies USDG, a dollar stablecoin, to pools that back leveraged crypto traders across several markets, earning fees and gaining when traders lose but paying out when they win.",
        description=(
            "#### Vault's trading strategy\n\n"
            "Deposits fund the pools that pay winning traders on [GMX](https://gmx.io/), an exchange for [perpetual futures](https://tradingstrategy.ai/glossary/perpetual-future), contracts with no expiry date that let traders bet on prices using borrowed money. "
            "The vault owns shares in several of these pools, one for each market, and every pool holds only **USDG**, a dollar stablecoin issued by Paxos. "
            "Deposits made in USDC are converted to USDG first.\n\n"
            "The vault takes the [other side of every trade](https://gmxio.substack.com/p/deposit-dollars-earn-dollars-the): it gains when traders lose and pays out when they win. "
            "In return, its pools keep 63% of the fees traders pay for opening and closing trades, for borrowing and on [liquidations](https://tradingstrategy.ai/glossary/liquidation), forced closures of losing bets. "
            "The fees are added to the share price instead of being paid out, and the rest goes to the exchange.\n\n"
            "#### How the money is allocated\n\n"
            "No manager picks trades. "
            "The vault, which GMX markets as the Dollar Vault, [opened in October 2026](https://x.com/GMX_IO/status/2107456878548570618) backing Bitcoin, ether and Solana markets, and one deposit was [spread across seven markets by November 2026](https://x.com/GMX_IO/status/2118496905760272473): Bitcoin, ether, Solana, NEAR, XRP, Zcash and HYPE. "
            "Software [shifts money between the pools automatically](https://docs.gmx.io/docs/providing-liquidity/), following how heavily each market is used, within limits per market that GMX's risk team sets.\n\n"
            "#### Risks\n\n"
            "The pools hold dollars instead of crypto assets, but the share price is still **exposed to crypto price moves through traders' winnings**. "
            "When bets lean heavily one way and the market moves in their favour, the payouts lower the share price.\n\n"
            "The exchange limits the total size of bets in each market, charges the more crowded side a [funding fee](https://tradingstrategy.ai/glossary/funding-rate) to pull bets back into balance, and can automatically shrink highly profitable positions. "
            "The vault also depends entirely on USDG keeping its dollar value and on Paxos honouring redemptions.\n\n"
            "#### Launch boost\n\n"
            "A **temporary** [launch boost](https://docs.gmx.io/docs/usdg-launch-boost/), funded by Arbitrum's USDG programme together with GMX, is added to the share price on top of trading fees. "
            "It targets 8% a year or more until the end of November 2026, and rates for later periods had not been published in November 2026. "
            "Returns during the boost are higher than trading fees alone would produce.\n\n"
            "#### Borrowing against vault shares\n\n"
            "Since November 2026, vault shares [can be pledged](https://x.com/GMX_IO/status/2120494428213420489) as [collateral](https://tradingstrategy.ai/glossary/collateral), assets securing a loan, to borrow USDG on the lending platform [Morpho](https://tradingstrategy.ai/glossary/morpho), in a market managed by Gauntlet. "
            "Borrowing to buy more shares multiplies both the returns and the losses described above."
        ),
        link="https://tradingstrategy.ai/vaults/glv-usdg-usdg",
    ),
}


#: K3 wrappers reviewed against the official deployment registry.
#: https://github.com/K3-Capital/k3-vault-contracts/tree/main/deployments
K3_VAULT_METADATA: Final[dict[tuple[int, str], HandwrittenVaultMetadata]] = {
    (5042, "0x56fb80282bb565de67c196924dda0138e30323be"): HandwrittenVaultMetadata(
        name="K3 cirBTC Vault",
        short_description="Borrows USDC against cirBTC to fund lending and other permitted investments, aiming to earn more than the borrowing cost and pay the difference in cirBTC.",
        description=(
            "Deposited [cirBTC](https://www.circle.com/cirbtc), Circle's token backed one-for-one by bitcoin, "
            "secures USDC loans used to fund income-producing investments. "
            "It targets [returns paid in cirBTC](https://x.com/k3_capital/status/2119852350034895084) through a "
            "[delta-neutral](https://tradingstrategy.ai/glossary/delta-neutral) approach, aiming to earn income without an additional bet on market direction. "
            "**Depositors retain bitcoin price exposure**: both the deposit and any returns can lose dollar value.\n\n"
            "#### How income is earned\n\n"
            "The [borrowing strategy](https://x.com/k3_capital/status/2119852361879556335) uses cirBTC as "
            "[collateral](https://tradingstrategy.ai/glossary/collateral), assets pledged to secure a loan, on Morpho or Aave. "
            "Borrowed USDC funds investments whose income is intended to exceed the loan interest; the difference is converted into cirBTC. "
            "The target health factor is **1.3**, a measure of the buffer between the pledged assets and the point at which lenders can sell them to repay debt.\n\n"
            "The [investment mandate](https://x.com/k3_capital/status/2119852385367740877) permits borrowing only through separate markets, each with its own collateral and loan rules, "
            "lending to established lending markets, and holding selected "
            "[principal tokens](https://tradingstrategy.ai/glossary/principal-token), which represent an investment's redemption value at a future date. "
            "The launch allocation included USDC lending on Aave and Morpho, where borrowers pledge assets to secure their loans. "
            "Principal tokens may be harder to sell before their redemption date.\n\n"
            "#### Borrowing risk and withdrawals\n\n"
            "Borrowing costs above investment income, or losses on the funded investments, can reduce the cirBTC returned to depositors. "
            "A fall in the value of the pledged cirBTC can trigger "
            "[liquidation](https://tradingstrategy.ai/glossary/liquidation), a forced sale to repay lenders.\n\n"
            "Deposits and withdrawals require **settlement by the manager** before users can claim shares or cirBTC. "
            "The [settlement terms](https://github.com/K3-Capital/k3-vault-contracts/blob/main/ARCHITECTURE.md) "
            "rely on the manager's investment valuations and do not allow pending requests to be cancelled. "
            "There is no fixed withdrawal time, and management and performance fee rates are not publicly specified for this vault."
        ),
        link="https://app.k3.capital/",
    ),
    (1, "0x009c02a73706a68e0ae0209235408206e4f53709"): HandwrittenVaultMetadata(
        name="K3 cbBTC Vault",
        short_description="Borrows USDC against cbBTC to fund permitted investments, aiming to earn more than the borrowing cost and convert the difference into cbBTC.",
        description=(
            "Deposited [cbBTC](https://www.coinbase.com/cbbtc), a token backed one-for-one by bitcoin held by Coinbase, "
            "secures USDC loans used to fund income-producing investments. "
            "The [investment strategy](https://docs.k3.capital/vault-infra/introduction/cbbtc-vault.html) "
            "aims to earn more than the loan interest and convert the difference into cbBTC, increasing the cbBTC value of each share. "
            "**Depositors retain bitcoin price exposure**, so a gain in cbBTC terms can still be a loss in dollars.\n\n"
            "#### How income is earned\n\n"
            "The manager pledges cbBTC as [collateral](https://tradingstrategy.ai/glossary/collateral), assets securing a loan, "
            "and selects a permitted lending market based on borrowing costs while targeting a buffer against a forced sale. "
            "Borrowed USDC can fund fixed-rate investments, stablecoin products and lending through approved venues, "
            "including Pendle, Morpho and Euler; these are permitted investments rather than a list of current holdings.\n\n"
            "The strategy aims to earn income by accepting investment risks and collecting incentives paid for supplying capital to eligible markets. "
            "Borrowing costs above investment income, losses on those investments or a stablecoin losing its dollar value can reduce the cbBTC returned. "
            "A fall in the pledged cbBTC's value can trigger [liquidation](https://tradingstrategy.ai/glossary/liquidation), a forced sale to repay lenders.\n\n"
            "The manager sets investment valuations and monitors compliance with the investment mandate through operating policies. "
            "The vault contract does not independently verify those valuations or enforce the permitted investment list.\n\n"
            "#### Fees and withdrawals\n\n"
            "Published default fees are **0% management and 5% performance**, with vault-specific terms taking precedence. "
            "There is [no separate protocol-level fee](https://docs.k3.capital/vault-infra/introduction/faq.html), "
            "but borrowing and other investment costs still reduce returns.\n\n"
            "Deposits and withdrawals settle in batches using the manager's investment valuations, with a target schedule of **Mondays and Fridays**. "
            "This is not a guaranteed withdrawal time: settlement cannot proceed unless all withdrawals due in that batch can be fully funded. "
            "Requests cannot be cancelled once submitted, and users must wait for settlement before claiming shares or cbBTC."
        ),
        link="https://app.k3.capital/",
    ),
    (1, "0x333333c5def8368c3fcc9c378cedc0f709fa5ecb"): HandwrittenVaultMetadata(
        name="USDe Enhanced Yield",
        short_description="Pools USDe in a managed investment account whose allocations and sources of income are not publicly specified.",
        description=("Deposited [USDe](https://docs.ethena.fi/overview/ethena-overview), Ethena's token designed to track the US dollar, is pooled in a managed investment account. Depositors receive [USDe+ shares](https://github.com/K3-Capital/k3-vault-contracts/blob/main/deployments/1/0x333333c5DEF8368C3fCc9c378cedc0f709Fa5ECB/deployment.json) representing their claim on that account. **How the vault earns income is not publicly specified**, including whether the vault lends, borrows or invests in other products.\n\n[Deposits and withdrawals settle in batches](https://github.com/K3-Capital/k3-vault-contracts/blob/main/ARCHITECTURE.md), using investment values reported by the manager. Pending requests cannot be cancelled, and users must wait for settlement before claiming shares or USDe. There is no fixed withdrawal time, and management and performance fee rates are not publicly specified for this vault."),
        link="https://app.k3.capital/",
    ),
    (8453, "0xf508f0096b966f657a6bee55b341e9309d5871fb"): HandwrittenVaultMetadata(
        name="K3 USDC",
        short_description="Pools USDC in an underlying investment vault whose allocations and sources of income are not publicly specified.",
        description=("Deposited USDC buys a claim on a separate investment vault, represented by smvUSDC shares. The [vault terms](https://basescan.org/address/0x8c4f97ce5b2eea713728729aec08e48bce588216#code) make the value of these shares depend on the underlying vault's investments. **The underlying strategy is not publicly specified**, including the assets it holds, whether it borrows and how it earns income.\n\nDeposits and withdrawals require a request followed by a claim after the underlying vault settles. Pending requests may be reduced subject to that vault's rules, and the owner can block individual accounts. Share values reflect the last settlement; withdrawal times and management and performance fee rates are not publicly specified."),
        link="https://app.k3.capital/",
    ),
    (143, "0x37aef9d5b058382024ffb5c08e2f4c9ca4978751"): HandwrittenVaultMetadata(
        name="K3 AUSD",
        short_description="Pools AUSD in an underlying investment vault whose allocations and sources of income are not publicly specified.",
        description=("Deposited [AUSD](https://www.agora.finance/), Agora's dollar stablecoin, buys a claim on a separate investment vault, represented by k3AUSD shares. The [vault terms](https://monadscan.com/address/0x1cca0fc4ce416893fe5e74039c4c81a4d10e6806#code) make the value of these shares depend on the underlying vault's investments. **The underlying strategy is not publicly specified**, including the assets it holds, whether it borrows and how it earns income.\n\nDeposits and withdrawals require a request followed by a claim after the underlying vault settles. Pending requests may be reduced subject to that vault's rules, and the owner can block individual accounts. Share values reflect the last settlement; withdrawal times and management and performance fee rates are not publicly specified."),
        link="https://app.k3.capital/",
    ),
}


#: RockawayX Liminal USDC on HyperEVM (999), reviewed on 2026-11-10.
#: The live Morpho page identifies USDC lending against limUSD at 86% LLTV.
#: Borrower leverage and collateral trading do not make this vault a trading
#: or looping strategy; the Morpho adapter supplies its lending tag.
#: Sources:
#: - https://app.morpho.org/hyperevm/vault/0x83107E84F9C5EAAf31F6D2e2B06e0aa14121370e/rockawayx-liminal-usdc
#: - https://x.com/RockawayX/status/2119837798052098499
#: - https://docs.liminal.money/tokenized/limusd
#: - https://docs.liminal.money/tokenized/xtokens
#: - https://docs.liminal.money/tokenized/flows
#: - https://docs.liminal.money/tokenized/risks
ROCKAWAYX_LIMINAL_VAULT_METADATA: Final[dict[tuple[int, HexAddress], HandwrittenVaultMetadata]] = {
    (999, HexAddress("0x83107e84f9c5eaaf31f6d2e2b06e0aa14121370e")): HandwrittenVaultMetadata(
        name="RockawayX Liminal USDC",
        short_description="Lends USDC to borrowers who pledge Liminal's yield-bearing limUSD token as security for their loans.",
        description=(
            "Deposited USDC funds loans to holders of limUSD, a token representing Liminal's pooled trading and lending investments. "
            "Borrowers pledge limUSD as [collateral](https://tradingstrategy.ai/glossary/collateral), assets securing their loans, "
            "so they can borrow USDC without selling their tokens. "
            "Depositors earn the interest paid by these borrowers through the "
            "[lending market](https://app.morpho.org/hyperevm/vault/0x83107E84F9C5EAAf31F6D2e2B06e0aa14121370e/rockawayx-liminal-usdc).\n\n"
            "#### Collateral and risks\n\n"
            "The [limUSD portfolio](https://docs.liminal.money/tokenized/limusd) earns income from lending and trading on Hyperliquid. "
            "Its [trading strategies](https://docs.liminal.money/tokenized/xtokens) buy assets such as bitcoin or Hyperliquid's HYPE token and open matching short "
            "[perpetual futures](https://tradingstrategy.ai/glossary/perpetual-future), contracts that follow the asset's price without an expiry date.\n\n"
            "The short positions aim to offset losses when asset prices fall. When funding rates are positive, they also collect "
            "[funding payments](https://tradingstrategy.ai/glossary/funding-rate) from traders holding long positions, which gain when prices rise.\n\n"
            "Lenders depend on the pledged limUSD retaining enough value to cover the loans, but its value can fall if the investments lose money. "
            "The [collateral risks](https://docs.liminal.money/tokenized/risks) include trading losses, failures by firms holding the assets and disruption to Hyperliquid, which can reduce that value or delay recovery. "
            "Selling the pledged tokens to repay a loan may not recover the full amount owed.\n\n"
            "Exchanging the collateral token itself for USDC follows Liminal's "
            "[redemption process](https://docs.liminal.money/tokenized/flows). "
            "Queued limUSD redemptions normally take up to three days, with longer waits possible for large exits. "
            "Instant limUSD redemption requires available reserves and costs 0.3%; these terms apply to the pledged token rather than to USDC deposits in this vault.\n\n"
            "#### Vault fees and withdrawals\n\n"
            "The vault charges a [performance fee](https://tradingstrategy.ai/glossary/performance-fee) of **10% of interest earned**, "
            "with no [management fee](https://tradingstrategy.ai/glossary/management-fee), a recurring charge for managing deposits. "
            "USDC available for withdrawal may be limited while funds are lent out to borrowers."
        ),
        link="https://app.morpho.org/hyperevm/vault/0x83107E84F9C5EAAf31F6D2e2B06e0aa14121370e/rockawayx-liminal-usdc",
    ),
}


#: Reviewed Lagoon vaults, and the Morpho vaults of the same curators.
#:
#: Lagoon copy was last checked against current sources on 2027-01-01. Sources,
#: gaps and the outcome for vaults without copy are recorded in
#: docs/protocol-research/lagoon-descriptions-2027-01-01.md. The original curator
#: review is docs/protocol-research/lagoon-curator-onboarding-2026-11-10.md.
LAGOON_CURATOR_VAULT_METADATA: Final[dict[tuple[int, HexAddress], HandwrittenVaultMetadata]] = {
    (1, HexAddress("0x2746f31096f23670caf4043f8b30d8d02405a257")): HandwrittenVaultMetadata(
        name="stETH Redemption Carry",
        short_description="Algorithmic stETH discount carry between Curve and Lido's withdrawal queue",
        description="""#### Vault's trading strategy

[Algorithmic carry trade](https://www.sigmalabs.fi/papers/lagoon-governance.pdf) in stETH, the staked ether token of Lido. Discounted stETH is bought on [Curve](https://curve.finance/) and redeemed for ether at par through [Lido's withdrawal queue](https://docs.lido.fi/contracts/withdrawal-queue-erc721/). The return is the discount captured over the queue time.

Entry requires the expected gain after transaction costs to exceed the lending yield by a minimum margin. Idle capital is lent as wrapped ether through sigmaETH on [Morpho Blue](https://morpho.org/).

#### Risks

A longer withdrawal queue lowers the annualised carry and delays redemptions.""",
        link="",
    ),
    (1, HexAddress("0x401550bc1ce4fb0ffdd86015f49142bbaad29ad8")): HandwrittenVaultMetadata(
        name="VOLTA90 MULTI ASSET STRATEGY",
        short_description="Discretionary multi-asset directional trading on Hyperliquid, covering equities, commodities, indices, FX and crypto",
        description="""#### Vault's trading strategy

Discretionary directional trading across [five market groups](https://docs.volta90.trade/overview/trading-universe): crypto, metals and commodities, indices and ETFs, equities, and rates and FX. Positions are taken through perpetual futures and spot markets on [Hyperliquid](https://hyperliquid.xyz/).

#### How trading decisions are made

Algorithmic screeners and alerts flag opportunities continuously, and every position is approved by the managers. Execution and risk controls are automated. Exposure is trimmed or hedged as conditions change, within caps on sector concentration, total exposure and [leverage](https://tradingstrategy.ai/glossary/leverage).

#### Risks

Returns depend on directional calls, and leveraged positions face [liquidation](https://tradingstrategy.ai/glossary/liquidation) in adverse moves. Equity and commodity perpetuals can gap when the underlying market is closed.

#### Access and charging basis

**Deposits are by invitation only.** The [performance fee](https://docs.volta90.trade/economics/fees) is charged above a high-water mark that resets each quarter, so gains that only recover an earlier loss can be charged again.""",
        link="https://tradingstrategy.ai/vaults/volta90-multi-asset-strategy-2",
    ),
    (1, HexAddress("0x4cb280e63251b9ab24a54def74bf5995d82ff398")): HandwrittenVaultMetadata(
        name="Rho X Liquidity Provider",
        short_description="Market making and liquidity provision in crypto interest rate futures on Rho X",
        description="""#### Vault's trading strategy

[Liquidity provision and market making](https://x.rho.trading/vault) on Rho X, a derivatives exchange for crypto interest rates. Its [rate markets](https://docs.rho.trading/) reference [funding rates](https://tradingstrategy.ai/glossary/funding-rate) for bitcoin, ether and SOL perpetual futures and the CESR ether staking rate. Returns come from trading fees and bid-ask spreads.

Exposure is spread across Rho products. The allocation between them and the quoting rules are not disclosed.

#### Risks

Inventory built up while quoting loses value when rates move against it, and funding rates can reprice sharply during market stress.""",
        link="https://tradingstrategy.ai/vaults/rho-x-liquidity-provider",
    ),
    (1, HexAddress("0x59b7942f7d2afd085691ce65c152e0d38d4eff22")): HandwrittenVaultMetadata(
        name="Gami lvlUSD",
        short_description="lvlUSD yield from money markets, leveraged fixed-income positions and incentive programmes",
        description="""#### Vault's trading strategy

[Stablecoin yield strategy](https://app.lagoon.finance/vault/1/0x59b7942f7d2afd085691ce65c152e0d38d4eff22) centred on lvlUSD, the US dollar stablecoin of [Level](https://www.level.money/). Capital is lent on money markets, used in leveraged fixed-income positions and placed where points and governance incentives are available. A further aim is to deepen lvlUSD market liquidity.

Allocation is managed jointly by Gami Capital and Stake Capital. The venues are not disclosed.

#### Risks

Holding lvlUSD adds exposure to its peg beyond the deposit asset. [Leverage](https://tradingstrategy.ai/glossary/leverage) magnifies losses when fixed-income positions are marked down, and points may never convert into tokens of value.""",
        link="https://tradingstrategy.ai/vaults/gami-capital-lvlusd",
    ),
    (1, HexAddress("0x7d2c2f54792ad72cb834d298f542145b06b703cb")): HandwrittenVaultMetadata(
        name="Murmurr USDC One",
        short_description="Rules-based USDC lending across curated Morpho vaults on Ethereum, Base, HyperEVM and Monad",
        description="""#### Vault's trading strategy

USDC lending through a set of Morpho Vault V2 sleeves, placed by a [risk-adjusted allocator](https://docs.murmurr.xyz/how-it-works/allocator) on [Morpho](https://morpho.org/). Other loan assets and directional positions are excluded.

Diversified sleeves cover established crypto collateral, Coinbase-wrapped assets such as cbXRP and a wider range of markets. Two single-collateral sleeves lend against WHYPE, the wrapped form of Hyperliquid's HYPE, and [aHYPER](https://defillama.com/rwa/asset/aHYPER), the share token of a delta-neutral fund run by Hyperithm.

#### How trading decisions are made

Markets in the diversified sleeves are ranked by expected yield and collateral quality. Position size is limited to a share of each market's exit liquidity, and [published limits](https://transparency.murmurr.xyz/) cap exposure to each collateral and set a minimum share on Ethereum. Capital moves between networks only as native USDC through [Circle CCTP](https://developers.circle.com/cctp).

Positions that breach these limits are trimmed automatically, and capital is withdrawn from overheated markets ahead of scheduled reallocations.

#### Risks

Lenders bear any bad debt left when collateral is sold below the loan value, and less liquid collateral raises that risk. High utilisation can delay exits.""",
        link="https://tradingstrategy.ai/vaults/detrade-morpho-x-chain-usdc",
    ),
    (1, HexAddress("0x9a458370556a68bdc130a80c35b294d0ad947a6a")): HandwrittenVaultMetadata(
        name="Hub Capital crvUSD Vault",
        short_description="Stablecoin yield from established DeFi protocols, excluding points and other illiquid rewards",
        description="""#### Vault's trading strategy

[Yield mandate](https://app.lagoon.finance/vault/1/0x9a458370556a68bdc130a80c35b294d0ad947a6a) restricted to established protocols, strategies and tokens, with returns targeted above the [Aave](https://aave.com/) USDC lending rate. Incentives count only when paid in liquid tokens; points programmes and other illiquid rewards are excluded.

The instruments and venues are not disclosed.""",
        link="https://tradingstrategy.ai/vaults/hub-capital-crvusd-vault",
    ),
    (1, HexAddress("0xca790385506b790554571cbc9da73f0130cdcfd5")): HandwrittenVaultMetadata(
        name="Hub Capital USDC vault",
        short_description="Stablecoin yield from established DeFi protocols, excluding points and other illiquid rewards",
        description="""#### Vault's trading strategy

[Yield mandate](https://app.lagoon.finance/vault/1/0xca790385506b790554571cbc9da73f0130cdcfd5) restricted to established protocols, strategies and tokens, with returns targeted above the [Aave](https://aave.com/) USDC lending rate. Incentives count only when paid in liquid tokens; points programmes and other illiquid rewards are excluded.

Holdings in January 2027 were stablecoin liquidity staked through [Stake DAO](https://www.stakedao.org/), lending and borrowing on [Morpho](https://morpho.org/), and msUSD, the US dollar stablecoin of [Metronome](https://metronome.io/).""",
        link="https://tradingstrategy.ai/vaults/hub-capital-usdc-vault",
    ),
    (1, HexAddress("0xf02030ab0d7385ce4cc2f7f64b7b44430fb44c89")): HandwrittenVaultMetadata(
        name="Cross-chain USDC Lending",
        short_description="Algorithmic cross-chain USDC lending on Morpho Blue across seven networks",
        description="""#### Vault's trading strategy

Direct lending on [Morpho Blue](https://morpho.org/), with capital moved between Ethereum, Optimism, Base, Arbitrum, Polygon, Monad and HyperEVM under a published [allocation and governance paper](https://www.sigmalabs.fi/papers/cross-chain-usdc-lending-governance.pdf). Borrower interest is the only source of return.

#### How trading decisions are made

Allocation is algorithmic. Each market is sized on its marginal rate, accounting for how far additional supply would push that rate down. Transfers through [Circle CCTP](https://developers.circle.com/cctp) take place only when the extra yield covers the transfer cost over the expected holding period.

Eligible markets lend against established [collateral](https://tradingstrategy.ai/glossary/collateral). Limits apply to the share of each market supplied, to concentration in any one market and to market utilisation.

#### Risks

High utilisation can delay withdrawals from a lending market, and collateral sold below the value of a loan leaves lenders with bad debt. Capital in transit between networks earns no interest.""",
        link="https://tradingstrategy.ai/vaults/cross-chain-usdc-lending",
    ),
    (143, HexAddress("0xe95074a86fead8647edff36af2f3f1dd7e8f7adb")): HandwrittenVaultMetadata(
        name="DeTrade Core AUSD",
        short_description="Rotation between incentivised AUSD, USDC and USDT campaigns",
        description="""#### Vault's trading strategy

[Incentive farming](https://app.lagoon.finance/vault/143/0xe95074a86fead8647edff36af2f3f1dd7e8f7adb) across stablecoin campaigns in AUSD, USDC and USDT distributed through [Merkl](https://merkl.xyz/). Rewards are claimed every eight hours and compounded into one of the active campaigns.

The underlying lending and liquidity venues are not disclosed.

#### Risks

Returns fall when campaigns end or reward tokens lose value. Rotation into other stablecoins adds peg exposure beyond AUSD.""",
        link="https://tradingstrategy.ai/vaults/detrade-core-ausd",
    ),
    (8453, HexAddress("0x0a63471da694fc822f5a0a0b65978dda8c8edbe5")): HandwrittenVaultMetadata(
        name="DeTrade Applefarm USDC",
        short_description="USDC and USDT liquidity provision on Curve on Etherlink with Merkl incentives",
        description="""#### Vault's trading strategy

[Stablecoin liquidity provision](https://app.lagoon.finance/vault/8453/0x0a63471da694fc822f5a0a0b65978dda8c8edbe5) in USDC and USDT on [Curve](https://curve.finance/) on Etherlink, a Tezos layer 2 network. Returns combine swap fees with incentive tokens distributed through [Merkl](https://merkl.xyz/).

#### Risks

The pool accumulates the weaker stablecoin when USDC and USDT diverge. Income falls when incentive programmes are reduced or end.""",
        link="https://tradingstrategy.ai/vaults/detrade-applefarm-usdc-2",
    ),
    (8453, HexAddress("0x4efc07dca8697792119484af33549f33ab11bf3c")): HandwrittenVaultMetadata(
        name="MoneyFi FlowForge Vault",
        short_description="Stablecoin pool allocation on Aptos guided by a credit scoring model",
        description="""#### Vault's trading strategy

[Stablecoin yield allocation](https://app.lagoon.finance/vault/8453/0x4efc07dca8697792119484af33549f33ab11bf3c) across DeFi pools on Aptos and other networks, run by MoneyFi. Pools were ranked by a proprietary credit score covering yield, risk, pool size and liquidity, and capital was moved towards the higher-ranked ones.

The individual venues and the split between lending interest, swap fees and incentives were not disclosed.""",
        link="https://tradingstrategy.ai/vaults/moneyfi-flowforge-vault",
    ),
    (8453, HexAddress("0x8092ca384d44260ea4feaf7457b629b8dc6f88f0")): HandwrittenVaultMetadata(
        name="DeTrade Core USDC",
        short_description="Actively managed stablecoin lending on Morpho with Merkl incentives and opportunistic looping",
        description="""#### Vault's trading strategy

Actively managed US dollar stablecoin [allocation across Morpho curated vaults and markets](https://app.detrade.fund/vault/8453/0x8092ca384d44260ea4feaf7457b629b8dc6f88f0), with further deployment on [Aave](https://aave.com/) and [Pendle](https://pendle.finance/) as opportunities change. Returns combine borrower interest with incentive tokens distributed through [Merkl](https://merkl.xyz/), which are compounded.

From September to December 2026, part of the portfolio was held in Sentora Protected RWA, a vault on Upshift. In January 2027 that vault held [leveraged positions in the credit tokens PRIME and PST](https://app.upshift.finance/pools/1/0xd000E6BcAd5457E8F4de67eDdeFe50BCC4B3d743). PRIME is backed by US home equity credit lines, and PST is issued by [Huma](https://huma.finance/), a payment financing platform.

Allocation is discretionary. [Recursive looping](https://tradingstrategy.ai/glossary/recursive-looping) is used when the carry over borrowing costs justifies the added [leverage](https://tradingstrategy.ai/glossary/leverage). Positions are held on Base and selectively on Ethereum.

#### Risks

A rise in borrowing rates can turn looped positions negative, and a fall in collateral value can trigger [liquidation](https://tradingstrategy.ai/glossary/liquidation). Allocation through third-party curated vaults adds exposure to the market selection of those curators. Credit tokens add the default risk of offchain borrowers, which leverage magnifies.""",
        link="https://tradingstrategy.ai/vaults/detrade-core-usdc",
    ),
    (8453, HexAddress("0x9b97bfdfe44d1b113ecd4bf2f243ed36aca34523")): HandwrittenVaultMetadata(
        name="DeTrade Core ETH",
        short_description="Staked ether collateral borrowed against on Morpho and Aave to fund stablecoin yield",
        description="""#### Vault's trading strategy

[Ether-denominated carry strategy](https://detrade.fund/) with staked ether tokens posted as [collateral](https://tradingstrategy.ai/glossary/collateral) on [Morpho](https://morpho.org/) and [Aave](https://aave.com/). Borrowed stablecoins fund further positions, including [DeTrade Core USDC](https://tradingstrategy.ai/vaults/detrade-core-usdc). Returns combine staking rewards, the spread between stablecoin yields and borrowing costs, and reinvested [Merkl](https://merkl.xyz/) incentives.

Allocation is managed by DeTrade. Borrowing limits are not disclosed.

#### Risks

A fall in the ether price can trigger [liquidation](https://tradingstrategy.ai/glossary/liquidation), and the spread turns negative when borrowing costs exceed the stablecoin yield.""",
        link="",
    ),
    (8453, HexAddress("0xb09f761cb13baca8ec087ac476647361b6314f98")): HandwrittenVaultMetadata(
        name="722Capital-USDC",
        short_description="Actively rotated stablecoin yield from lending, liquidity provision, basis trades and leveraged looping",
        description="""#### Vault's trading strategy

[Multi-strategy stablecoin yield](https://app.lagoon.finance/vault/8453/0xb09f761cb13baca8ec087ac476647361b6314f98) combining [delta-neutral](https://tradingstrategy.ai/glossary/delta-neutral) positions, basis trades and [leveraged looping](https://tradingstrategy.ai/glossary/recursive-looping), with capital rotated between [yield farms](https://722.capital/) on venues including [Morpho](https://morpho.org/) and [Pendle](https://pendle.finance/), a market for trading future yield. Early positions in newer protocols are taken for incentive tokens.

Allocation is discretionary. The full venue list and the venues used for hedges and basis trades are not disclosed.

#### Risks

Basis and hedged positions lose money when their legs diverge. Looped positions carry [liquidation](https://tradingstrategy.ai/glossary/liquidation) risk and lose money when borrowing costs exceed the yield, while newer protocols add smart contract risk.""",
        link="https://tradingstrategy.ai/vaults/722capital-usdc",
    ),
    (8453, HexAddress("0xb725f2277f3f62ad017a6dc418433b326a9f6334")): HandwrittenVaultMetadata(
        name="MSA - Portefeuille Défensif",
        short_description="Bitcoin-concentrated discretionary portfolio with ether and selected sector tokens",
        description="""#### Vault's trading strategy

[Discretionary long-only portfolio](https://app.lagoon.finance/vault/8453/0xb725f2277f3f62ad017a6dc418433b326a9f6334) concentrated in bitcoin, complemented by ether and tokens from selected sectors. Assets are selected by MySeedAdvisor. Most tokens are held idle, although USDC, bitcoin and ether can be placed in DeFi for yield.

Weights are reviewed twice a month and changed only when necessary. Profits taken are held in yield-bearing positions until redeployed. Holdings in January 2027 were mainly [Gami](https://gamilabs.io/) vaults in wrapped bitcoin, USDC and ether, with other tokens held directly.

#### Risks

Returns depend mainly on the bitcoin price. The defensive label refers to asset selection and does not limit [drawdowns](https://tradingstrategy.ai/glossary/drawdown).""",
        link="https://tradingstrategy.ai/vaults/msa-portefeuille-defensif",
    ),
    (8453, HexAddress("0xbe7db44f4ce20dac83b578b94fd35087f66e9754")): HandwrittenVaultMetadata(
        name="TruMarket",
        short_description="Trade finance for Latin American agricultural exporters shipping to Europe, the US, Asia and the UAE",
        description="""#### Vault's trading strategy

[Short-term trade finance](https://app.lagoon.finance/vault/8453/0xbe7db44f4ce20dac83b578b94fd35087f66e9754) for agricultural exporters in Latin America, including Peru and Chile, selling to buyers in Europe, the US, Asia and the UAE. Funding is released when goods ship and repaid after delivery. Returns come from the financing charges on each shipment.

Deals are originated and structured by TruMarket. Each one is [scored before funding](https://www.trumarket.tech/) on counterparty, product, trade route and transaction structure.

Eligible receivables are covered by [Coface](https://www.coface.com/) trade credit insurance against buyer non-payment. **The insurance protects the receivable, not depositors' capital directly.** Individual borrowers and loan pricing are not disclosed.

#### Risks

Delayed shipments, rejected goods or unpaid invoices can postpone redemptions or cause losses. Insurance does not extend to receivables outside its eligibility terms.""",
        link="https://tradingstrategy.ai/vaults/trumarket-2",
    ),
    (8453, HexAddress("0xd4401d8bea82e4e6c40bb26ae3a04d2fb7ca4550")): HandwrittenVaultMetadata(
        name="DeTrade Core EURC",
        short_description="Euro-collateralised borrowing on Aave recycled into US dollar stablecoin yield",
        description="""#### Vault's trading strategy

[Euro-denominated carry strategy](https://app.detrade.fund/vault/8453/0xd4401d8bea82e4e6c40bb26ae3a04d2fb7ca4550) with EURC posted as [collateral](https://tradingstrategy.ai/glossary/collateral) on money markets such as [Aave](https://aave.com/) to fund US dollar stablecoin positions. Borrowed capital is allocated mainly to [DeTrade Core USDC](https://tradingstrategy.ai/vaults/detrade-core-usdc), alongside euro lending vaults on [Morpho](https://morpho.org/). The return is the spread between those yields and the borrowing rate, plus incentive tokens.

Allocation is discretionary. [Recursive looping](https://tradingstrategy.ai/glossary/recursive-looping) is used when it adds carry, and a spot balance is held for withdrawals. Dollar liabilities offset dollar assets, so the net asset value remains exposed to the euro.

#### Risks

The spread turns negative when borrowing costs exceed the yield on the dollar positions. A fall in EUR/USD lowers the value of the collateral against the dollar debt and can lead to [liquidation](https://tradingstrategy.ai/glossary/liquidation).""",
        link="https://tradingstrategy.ai/vaults/detrade-core-eurc",
    ),
    (8453, HexAddress("0xd5c22fa3f7ee979ed7c28e36669b29797ab277e4")): HandwrittenVaultMetadata(
        name="GUSDC",
        short_description="Market-neutral stablecoin yield from lending, liquidity provision and delta-neutral positions",
        description="""#### Vault's trading strategy

[Market-neutral multi-strategy allocation](https://app.lagoon.finance/vault/8453/0xd5c22fa3f7ee979ed7c28e36669b29797ab277e4) combining stablecoin lending, liquidity provision and [delta-neutral](https://tradingstrategy.ai/glossary/delta-neutral) positions across several networks. Returns come from borrower interest, trading fees and the carry on hedged positions. The instruments, venues and split between strategies are not disclosed.

#### Risks

Hedged positions lose money when their legs diverge, and lending carries borrower default risk.""",
        link="https://tradingstrategy.ai/vaults/gusdc",
    ),
    (8453, HexAddress("0xf56bfe07b8d6e6d74258cdb6969a633629b06b08")): HandwrittenVaultMetadata(
        name="MSA - Portefeuille Dynamique",
        short_description="Actively managed bitcoin and ether portfolio with satellite positions in DeFi, AI and consumer tokens",
        description="""#### Vault's trading strategy

[Discretionary long-only portfolio](https://app.lagoon.finance/vault/8453/0xf56bfe07b8d6e6d74258cdb6969a633629b06b08) built on bitcoin and ether, with satellite positions in tokens from DeFi, AI and mass-market applications. Assets are selected by MySeedAdvisor. Tokens are placed in DeFi to earn additional yield where possible.

The portfolio is reallocated twice a month towards its target weights. Performance is monitored continuously, and profits taken are held in yield-bearing USDC positions until redeployed. Holdings in January 2027 were mainly [Gami](https://gamilabs.io/) vaults in wrapped bitcoin, USDC and ether, with other tokens held directly or on [Hyperliquid](https://hyperliquid.xyz/).

#### Risks

Returns depend mainly on token prices, and smaller tokens can fall further and be harder to sell than bitcoin or ether.""",
        link="https://tradingstrategy.ai/vaults/msa-portefeuille-dynamique",
    ),
    (42161, HexAddress("0x9e6de1f581d63129af453fe1ea7253b280b4dca8")): HandwrittenVaultMetadata(
        name="Volta90 Multi-asset trading strategy",
        short_description="Former Arbitrum share class of a discretionary multi-asset trading strategy on Hyperliquid",
        description="""#### Vault's trading strategy

Discretionary directional trading in equities, commodities, indices and crypto, executed on [Hyperliquid](https://hyperliquid.xyz/). Positions flagged by algorithmic screeners were approved by the managers.

#### Share migration

Settlement moved to a new Ethereum share token, [VOLTA90 multi asset strategy](https://tradingstrategy.ai/vaults/volta90-multi-asset-strategy-2), in September 2026 while the trading book continued. **The remaining Arbitrum shares are [deprecated and have no value](https://volta90.trade/blog/volta90-ethereum-migration)**, and the two share price histories are separate.""",
        link="https://tradingstrategy.ai/vaults/volta90-multi-asset-trading-strategy",
    ),
    (1, HexAddress("0x845339546d90e6e21fdb9638cc7d8d15ebb5e4ac")): HandwrittenVaultMetadata(
        name="Murmurr USDC Blue-Chip",
        short_description="The vault earns interest on USDC loans backed by established crypto assets.",
        description="#### Vault's trading strategy\n\nThe vault lends on [Morpho](https://morpho.org/) to earn interest from borrowers who pledge assets as security. Its [published mandate](https://murmurr.xyz/) focuses on loans backed by established crypto assets.\n\nMurmurr ranks markets using expected interest income and the quality of pledged assets, subject to concentration and available-liquidity limits. The allocator combines automated checks with curator selection.\n\nWithdrawals depend on money available in the lending markets. If borrowers fail to repay, selling pledged assets may recover less than the amount owed.",
        link="",
    ),
    (1, HexAddress("0x29ca54dd3ae9e43abb10880f5e08da439bf25f99")): HandwrittenVaultMetadata(
        name="Murmurr USDC Frontier",
        short_description="The vault earns interest by lending USDC across selected Morpho markets.",
        description="#### Vault's trading strategy\n\nThe vault lends on [Morpho](https://morpho.org/) to earn interest from borrowers who pledge assets as security. Its [published mandate](https://murmurr.xyz/) covers a diversified selection of lending markets; the complete criteria for selecting pledged assets are not disclosed.\n\nMurmurr ranks markets using expected interest income and the quality of pledged assets, subject to concentration and available-liquidity limits. The allocator combines automated checks with curator selection.\n\nWithdrawals depend on money available in the lending markets. If borrowers fail to repay, selling pledged assets may recover less than the amount owed.",
        link="",
    ),
    (8453, HexAddress("0xcda5dbf58a016158ecd4a226109752cc3a627ec8")): HandwrittenVaultMetadata(
        name="Murmurr USDC cbAssets",
        short_description="The vault earns interest by lending USDC across a diversified selection of Morpho markets.",
        description="#### Vault's trading strategy\n\nThe vault lends on [Morpho](https://morpho.org/) to earn interest from borrowers who pledge assets as security. Its [published mandate](https://murmurr.xyz/) covers a diversified selection of lending markets; the complete criteria for selecting pledged assets are not disclosed.\n\nMurmurr ranks markets using expected interest income and the quality of pledged assets, subject to concentration and available-liquidity limits. The allocator combines automated checks with curator selection.\n\nWithdrawals depend on money available in the lending markets. If borrowers fail to repay, selling pledged assets may recover less than the amount owed.",
        link="",
    ),
    (143, HexAddress("0x9f209b43559b13b783eaa0a6686921c7b174f269")): HandwrittenVaultMetadata(
        name="Murmurr USDC aHYPER",
        short_description="The vault earns interest on USDC loans backed by a single token pledged by borrowers, aHYPER.",
        description="#### Vault's trading strategy\n\nThe vault lends on [Morpho](https://morpho.org/) to earn interest from borrowers who pledge assets as security. Its [published mandate](https://murmurr.xyz/) limits the portfolio to one pledged token, aHYPER, whose underlying investments are not explained in this mandate; losses affecting that token therefore concentrate the risk of non-repayment.\n\nMurmurr applies limits on the share of available market liquidity the portfolio can hold. Withdrawals depend on money available in the lending markets. If borrowers fail to repay, selling pledged assets may recover less than the amount owed.",
        link="",
    ),
    (999, HexAddress("0x3f78bdd48b363ec927dc227d6c80a6e4821c7e10")): HandwrittenVaultMetadata(
        name="Murmurr USDC WHYPE",
        short_description="The vault earns interest on USDC loans backed by a single token pledged by borrowers, WHYPE.",
        description="#### Vault's trading strategy\n\nThe vault lends on [Morpho](https://morpho.org/) to earn interest from borrowers who pledge assets as security. Its [published mandate](https://murmurr.xyz/) limits the portfolio to one pledged token, WHYPE, a transferable version of HYPE; losses affecting that token therefore concentrate the risk of non-repayment.\n\nMurmurr applies limits on the share of available market liquidity the portfolio can hold. Withdrawals depend on money available in the lending markets. If borrowers fail to repay, selling pledged assets may recover less than the amount owed.",
        link="",
    ),
    (1, HexAddress("0x16b85563902556d205f5c2b4485df3d26b153f96")): HandwrittenVaultMetadata(
        name="Gami D1",
        short_description="Actively managed DeFi yield and privately negotiated deals for the NVST community",
        description="""#### Vault's trading strategy

[Private multi-strategy yield mandate](https://app.lagoon.finance/vault/1/0x16b85563902556d205f5c2b4485df3d26b153f96) for members of the NVST community, formerly DayOne. Capital is allocated between DeFi lending markets, liquidity pools and structured yield strategies, alongside yield arrangements negotiated privately by Gami Labs.

Allocation is discretionary, and positions are selected and monitored by the Gami Labs curation team. The counterparties to the private deals are not disclosed.

Holdings in January 2027 were liquidity in VUSD, the US dollar stablecoin of [Vetro](https://vetro.org/), and crvUSD, the stablecoin of [Curve](https://curve.finance/), staked through [Stake DAO](https://www.stakedao.org/) and a deposit in [Gami USDC](https://tradingstrategy.ai/vaults/gami-usdc).

#### Risks

Private deals depend on the counterparty and can be harder to exit than onchain lending positions.

**Access is limited to NVST members.**""",
        link="https://tradingstrategy.ai/vaults/gami-d1",
    ),
    (1, HexAddress("0x23b27310451f2754de34d9c04aa24e8be367124a")): HandwrittenVaultMetadata(
        name="UEB3",
        short_description="Diversified onchain yield portfolio with exposure limits by strategy, asset, protocol and blockchain",
        description="""#### Vault's trading strategy

[Diversified yield portfolio](https://app.lagoon.finance/vault/1/0x23b27310451f2754de34d9c04aa24e8be367124a) with returns targeted above US Treasury bills. Risk is managed at portfolio level: exposure is capped by strategy, asset, protocol and blockchain, with the size of each cap set by its risk profile. Individual strategies may carry higher risk than the portfolio as a whole.

Holdings in January 2027 were spread across lending on [Morpho](https://morpho.org/), [Aave](https://aave.com/) and [Fluid](https://fluid.io/), yield tokens from [Yuzu Money](https://yuzu.money/) and fixed-yield positions on [Pendle](https://pendle.finance/). Smaller balances were held on [Hyperliquid](https://hyperliquid.xyz/) and the options venue [Rysk](https://rysk.finance/). The allocation rules are not disclosed.""",
        link="https://tradingstrategy.ai/vaults/ueb3-2",
    ),
    (1, HexAddress("0x33e1339567c183fbadcb43f72d11c47229d468ab")): HandwrittenVaultMetadata(
        name="Gami Stake DAO USDC",
        short_description="Stablecoin liquidity provision on Curve, Pendle and Balancer with Stake DAO boosted rewards",
        description="""#### Vault's trading strategy

[Stablecoin liquidity provision](https://app.lagoon.finance/vault/1/0x33e1339567c183fbadcb43f72d11c47229d468ab) staked through [Stake DAO](https://www.stakedao.org/curated-vaults), whose governance token holdings raise the reward rate on liquidity positions. Eligible venues are [Curve](https://curve.finance/), [Pendle](https://pendle.finance/), [Balancer](https://balancer.fi/), [f(x) Protocol](https://fx.aladdin.club/) and [Yearn](https://yearn.fi/). Lending forms a smaller part of the mandate.

Allocation is managed by Gami. Returns combine swap fees, borrower interest and boosted incentive tokens.

#### Risks

Pools accumulate the weaker asset when the stablecoins in them diverge. Income falls with the value of reward tokens or a loss of boost.""",
        link="https://tradingstrategy.ai/vaults/gami-stake-dao-usdc",
    ),
    (1, HexAddress("0x68c2243619760abe0982378197c8fef2f651bd31")): HandwrittenVaultMetadata(
        name="BOLD friendly forks Earn",
        short_description="Yield and airdrop farming across forks of the Liquity lending protocol",
        description="""#### Vault's trading strategy

[Incentive farming](https://app.lagoon.finance/vault/1/0x68c2243619760abe0982378197c8fef2f651bd31) across forks of [Liquity](https://www.liquity.org/), a protocol for borrowing stablecoins against crypto collateral, on several networks. Returns are sought from protocol yield and from token distributions by the forks.

The individual forks are not disclosed.

#### Risks

Token distributions are uncertain and may have little value. Forked protocols add smart contract risk and exposure to the pegs of their own stablecoins.""",
        link="https://tradingstrategy.ai/vaults/bold-friendly-forks-earn",
    ),
    (1, HexAddress("0x7895a046b26cc07272b022a0c9bafc046e6f6396")): HandwrittenVaultMetadata(
        name="Noon tacUSN",
        short_description="Staked USN yield with leveraged looping and TAC launch incentives",
        description="""#### Vault's trading strategy

[Pre-deposit yield strategy](https://app.lagoon.finance/vault/1/0x7895a046b26cc07272b022a0c9bafc046e6f6396) for the launch of TAC, a blockchain for Telegram applications. Base yield came from sUSN, the staked form of [Noon's](https://noon.capital/) USN stablecoin, with [delta-neutral](https://tradingstrategy.ai/glossary/delta-neutral) strategies and [leveraged looping](https://tradingstrategy.ai/glossary/recursive-looping) run by Tulipa Capital. TAC tokens and Noon points were paid as incentives.

The lending venues used for looping were not disclosed.

#### Risks

Looped positions carried [liquidation](https://tradingstrategy.ai/glossary/liquidation) risk and exposure to the USN peg. Points depended on a later token distribution.""",
        link="https://tradingstrategy.ai/vaults/noon-tacusn",
    ),
    (1, HexAddress("0x7f35dea44a192764aa50d50e5f0ece1d5a8b0e45")): HandwrittenVaultMetadata(
        name="Flint USD",
        short_description="Tokenised European real estate bonds funded in USDC with unhedged euro exposure",
        description="""#### Vault's trading strategy

Euro-denominated [real estate debt](https://flint-rwa.gitbook.io/flintrwa-docs/vaults/overview) funded with USDC and left unhedged against EUR/USD. Capital financed tokenised bonds originated through [lend.xyz](https://lend.xyz/), and returns came from the interest paid by property operators.

Positions moved to [a euro-denominated successor vault](https://tradingstrategy.ai/vaults/flint-eur) in October 2026.""",
        link="https://tradingstrategy.ai/vaults/flint-usd",
    ),
    (1, HexAddress("0x9e0db8f43bb91e2148b0db920e21370525cf3aab")): HandwrittenVaultMetadata(
        name="Kamui Boosted Vault",
        short_description="Tokenised private credit and reinsurance with a delta-neutral crypto allocation",
        description="""#### Vault's trading strategy

[Private credit and fixed income](https://app.kamui.finance/vaults/boosted-vault) combined with [delta-neutral](https://tradingstrategy.ai/glossary/delta-neutral) crypto strategies. Holdings in January 2027 were mainly SLP, a [Sivo](https://sivo.xyz/) token backed by lending against receivables, and ONyc, an [OnRe](https://onre.finance/) token earning reinsurance premiums. Returns come from loan interest and insurance premiums.

Composition is set by Kamui and rebalanced within the mandate under its [risk committee](https://docs.kamui.finance/risk-management). The venues for the delta-neutral allocation are not disclosed.

#### Risks

Concentration in two issuers ties returns to receivables defaults and insured catastrophe losses. The underlying assets are less liquid than Treasury bills, and redemptions **can take up to 35 days**.""",
        link="https://tradingstrategy.ai/vaults/boosted-vault-2",
    ),
    (1, HexAddress("0xa00f63e85b3d242568a9edecb48f5e2cf879b07b")): HandwrittenVaultMetadata(
        name="Moon Digital AM USDC",
        short_description="Market-neutral stablecoin yield from rate differentials and arbitrage",
        description="""#### Vault's trading strategy

Actively managed [market-neutral stablecoin yield](https://www.odysseydigitalam.com/), earned from rate differentials and arbitrage with little directional exposure. Allocation is discretionary and run by the Odyssey Digital AM investment team.

The instruments and venues are not disclosed.

#### Risks

Hedged positions lose money when their legs diverge, and returns shrink when rate differentials narrow.""",
        link="https://tradingstrategy.ai/vaults/moon-digital-am-usdc",
    ),
    (1, HexAddress("0xa5ae405242f42c47996a0c6857ff10a77f9bdee6")): HandwrittenVaultMetadata(
        name="Kamui Balanced Vault",
        short_description="Tokenised credit across receivables, home equity loans, corporate bonds and reinsurance",
        description="""#### Vault's trading strategy

[Tokenised credit portfolio](https://app.kamui.finance/vaults/balanced-vault) with an investment-grade target covering collateralised loan obligations, receivables finance, corporate bonds and commercial paper. Returns come from the coupon and interest income of the underlying funds and notes.

Holdings in January 2027 were:

- PRIME, a [Hastra](https://hastra.io/) token backed by US home equity credit lines originated through Figure
- USDY, [Ondo's](https://ondo.finance/usdy) note backed by US Treasuries and bank deposits
- HYB, a New York Life Investment Management [high-yield corporate bond fund](https://centrifuge.io/blog/nylim-centrifuge) issued through Centrifuge
- ONyc, an [OnRe](https://onre.finance/) token earning reinsurance premiums

Composition is set by Kamui and rebalanced within the mandate under its [risk committee](https://docs.kamui.finance/risk-management).

#### Risks

Borrower defaults, falling bond prices and insured catastrophe losses can reduce returns. Requests are carried over when liquidity is short and **can take up to 35 days**.""",
        link="https://tradingstrategy.ai/vaults/balanced-vault-3",
    ),
    (1, HexAddress("0xcda323c2df692d989b24ba51d0acca924cf9a344")): HandwrittenVaultMetadata(
        name="Kamui Stable Vault",
        short_description="Tokenised US Treasury bills and money-market funds",
        description="""#### Vault's trading strategy

Conservative allocation to [tokenised US Treasuries and money-market funds](https://app.kamui.finance/vaults/stable-vault). Holdings in January 2027 were USDY, [Ondo's](https://ondo.finance/usdy) note backed by US Treasuries and bank deposits, and USTBL, [Spiko's](https://www.spiko.io/) US Treasury bill fund. Returns come from the interest on those assets.

Composition is set by Kamui and rebalanced within the mandate under its risk committee. Underlying tokens are [subscribed and redeemed directly with their issuers](https://docs.kamui.finance/transparency).

#### Risks

Redemptions depend on the issuers' own processing and liquidity. Requests are carried over when liquidity is short and **can take up to 35 days**.""",
        link="https://tradingstrategy.ai/vaults/stable-vault-4",
    ),
    (1, HexAddress("0xe6189108823025af329e1d23c8898a7db144bd8e")): HandwrittenVaultMetadata(
        name="Vetro USD",
        short_description="Pooled reserve strategy behind the VUSD stablecoin across USDC, USDT and frxUSD",
        description="""#### Vault's trading strategy

[Pooled yield strategy](https://app.lagoon.finance/vault/1/0xe6189108823025af329e1d23c8898a7db144bd8e) for reserves backing VUSD, the US dollar stablecoin of [Vetro](https://vetro.org/). Capital arrives only from three feeder vaults in USDC, USDT and frxUSD, the Frax US dollar stablecoin, and is allocated to onchain yield venues.

Allocation is managed by Gami Labs, with liquidity kept in each asset that VUSD holders may redeem. The venues are not disclosed.

#### Risks

Losses at the yield venues reduce the reserves behind VUSD. Holding three stablecoins adds peg exposure to each of them.""",
        link="https://tradingstrategy.ai/vaults/vetro-usd",
    ),
    (56, HexAddress("0x2795f40bf9a20575125a8f42daa6461b4c0e5615")): HandwrittenVaultMetadata(
        name="Supro Vault",
        short_description="Short-term maritime private credit secured on assigned charter-hire payments",
        description="""#### Vault's trading strategy

Private credit mandate for short-term lending to shipowners against [assigned charter-hire payments](https://suprofinance.xyz/whitepaper.pdf). Under the mandate, each advance is limited to a share of the eligible net hire due under the charter and repaid as the hire is collected. Returns combine borrower interest with a **temporary subsidy paid by SUPRO**, which can be reduced or ended.

Credit decisions are made by SUPRO after reviewing the charter agreement, the charterer's ability to pay and the vessel's operating history. Part of the portfolio is kept liquid for redemptions. Loans can be denominated in USDC.

#### Risks

A charterer default, a dispute over the charter or a vessel out of service can interrupt the hire that repays a loan. There is no junior tranche to absorb losses first, and loan values are set offchain. The loans, their collateral and the valuation are [not independently verified](https://suprofinance.xyz/audit-report).

In December 2026 the share price fell sharply and recovered a day later, without a published explanation. Shares issued at the lower price diluted existing holders.

Redemptions join a [first-in, first-out queue](https://app.suprofinance.xyz/transparency) with weekly limits, so payment can take longer than the minimum notice period.""",
        link="https://tradingstrategy.ai/vaults/supro-vault-2",
    ),
    (999, HexAddress("0x706741d8b6934e3fa7195a55efd97305f9d9d0ef")): HandwrittenVaultMetadata(
        name="Dark Jedi Quant Night Stinger Vault",
        short_description="Systematic trading driven by market structure, momentum, liquidity and volatility signals",
        description="""#### Vault's trading strategy

Algorithmic [Night Stinger trading programme](https://app.lagoon.finance/vault/999/0x706741d8b6934e3fa7195a55efd97305f9d9d0ef) run by [Dark Jedi Quant](https://darkjedi.us/). Market structure, [momentum](https://tradingstrategy.ai/glossary/momentum), liquidity and volatility are assessed before each position is opened, and exposure limits apply.

No position is opened when market data, execution conditions or risk checks fail validation, leaving capital uninvested. The instruments and trading venues are not disclosed.

#### Risks

Returns depend on the signals continuing to work, and gaps in liquidity can worsen entry and exit prices.""",
        link="https://tradingstrategy.ai/vaults/dark-jedi-quant-night-stinger-vault",
    ),
    (999, HexAddress("0xb718bdaa857d5ab82c09c7f0c75bfba2f831090a")): HandwrittenVaultMetadata(
        name="Etesia Trend Following",
        short_description="Algorithmic trend following in crypto and real-world asset perpetual futures on Hyperliquid",
        description="""#### Vault's trading strategy

Algorithmic [trend following](https://tradingstrategy.ai/glossary/trend-following) in [perpetual futures on crypto and real-world assets](https://www.etesiar.com/) on [Hyperliquid](https://hyperliquid.xyz/). Long and short positions are held in the direction of established price trends across crypto sectors, metals, energy and equity indices.

Signals and orders are generated mechanically, without human approval of individual trades. Capital stays invested across the whole universe rather than waiting for selected setups.

#### Risks

Trend following loses money in range-bound markets through repeated reversals. Leveraged positions face [liquidation](https://tradingstrategy.ai/glossary/liquidation) in sudden moves.""",
        link="https://tradingstrategy.ai/vaults/etesia-multistrat-2",
    ),
    (999, HexAddress("0xc723add84ee4646044ff28e552808e0a3ac48b54")): HandwrittenVaultMetadata(
        name="HyperAI Vault",
        short_description="Algorithmic allocation across native Hyperliquid trading vaults",
        description="""#### Vault's trading strategy

[Vault-of-vaults allocation](https://tradingstrategy.ai/strategies/hyper-ai/description) across native trading vaults on [Hyperliquid](https://hyperliquid.xyz/). Returns are those of the underlying vaults.

#### How trading decisions are made

Selection is algorithmic and repeated every two days in two stages. A hand-picked group is ranked first by the strength and consistency of its share price trend. The remaining capital goes to other vaults ranked by trailing return and Sortino ratio, with the lowest-variance candidates funded first.

Both groups must pass a recent-return filter. Caps apply to each position and to the share held in any underlying vault, and capital that cannot be placed stays uninvested.

#### Risks

The underlying vaults can take leveraged directional positions, and past returns used for ranking may not persist. Redemption limits in an underlying vault can delay rotation.""",
        link="https://tradingstrategy.ai/vaults/hyperai-vault-3",
    ),
    (8453, HexAddress("0x06e8b5fde792d74fd2112ece0c2c3f1e5b42f394")): HandwrittenVaultMetadata(
        name="Jarvis FX Neutral",
        short_description="Market-neutral EUR/USD trading with offsetting long and short positions",
        description="""#### Vault's trading strategy

[Market-neutral FX strategy](https://app.lagoon.finance/vault/8453/0x06e8b5fde792d74fd2112ece0c2c3f1e5b42f394) holding offsetting long and short EUR/USD positions through spot, margin or derivatives markets. The venues are not disclosed.

#### Risks

Losses arise when the two legs diverge or when financing costs exceed the income earned. Margin and derivative legs can face [liquidation](https://tradingstrategy.ai/glossary/liquidation) if the offsetting gain sits on another venue.""",
        link="https://tradingstrategy.ai/vaults/jarvis-fx-neutral",
    ),
    (9745, HexAddress("0x0c1c83c9c203f6920726a0045ff1ea95e9698d0a")): HandwrittenVaultMetadata(
        name="TID Capital Plasma Yield",
        short_description="Leveraged yield farming balanced with lending and liquidity provision",
        description="""#### Vault's trading strategy

[Leveraged yield farming](https://app.lagoon.finance/vault/9745/0x0c1c83c9c203f6920726a0045ff1ea95e9698d0a) balanced with opportunistic lending and liquidity provision. The lending and liquidity positions are the more liquid part of the portfolio. Returns come from farming incentives, borrower interest and swap fees.

Holdings in January 2027 were syrupUSDC, the yield-bearing US dollar token of [Maple](https://maple.finance/), supplied to [Aave](https://aave.com/) as collateral to borrow GHO, Aave's own stablecoin.

#### Risks

[Leverage](https://tradingstrategy.ai/glossary/leverage) exposes farming positions to [liquidation](https://tradingstrategy.ai/glossary/liquidation) and to borrowing costs rising above the yield.""",
        link="https://tradingstrategy.ai/vaults/tid-capital-plasma-yield",
    ),
    (9745, HexAddress("0x5f264836ce02496ccf55d7f9aa5cb34e34319db5")): HandwrittenVaultMetadata(
        name="Plasma fxSAVE",
        short_description="Bridged USDT0 deposits in the fxSAVE stability pool strategy of f(x) Protocol",
        description="""#### Vault's trading strategy

[Single-strategy allocation](https://app.lagoon.finance/vault/9745/0x5f264836ce02496ccf55d7f9aa5cb34e34319db5) to fxSAVE, a token that reinvests [stability pool rewards](https://tidresearch.com/reports/fxsave) of [f(x) Protocol](https://fx.aladdin.club/). USDT0 is bridged from Plasma to Ethereum, swapped into USDC or fxUSD, the protocol's US dollar stablecoin, and deposited. The return is the pool income from trader fees, interest and incentives in FXN, the protocol's governance token.

The mandate, managed by 9Summits, permits only bridging, these swaps and fxSAVE deposits and withdrawals.

#### Risks

Conversion into fxUSD adds exposure to its peg beyond the deposit asset. Withdrawals need the reverse swap and bridge transfer, which adds [slippage](https://tradingstrategy.ai/glossary/slippage) and delay.""",
        link="https://tradingstrategy.ai/vaults/plasma-fxsave",
    ),
    (9745, HexAddress("0xff5ef6464896516c6ccf60da9e199680929fb01c")): HandwrittenVaultMetadata(
        name="Cassa Yen Carry & Divergence Trade",
        short_description="Yen-funded carry with tactical divergence trades around Bank of Japan and finance ministry events",
        description="""#### Vault's trading strategy

Systematic [carry trade](https://tradingstrategy.ai/glossary/carry-trade) funded in Japanese yen, [combined with tactical divergence positions](https://app.lagoon.finance/vault/9745/0xff5ef6464896516c6ccf60da9e199680929fb01c). The carry leg earns the spread between yen borrowing costs and higher-yielding assets. Divergence trades target spot prices that move away from fundamentals around Bank of Japan and Ministry of Finance decisions.

[Leverage](https://tradingstrategy.ai/glossary/leverage) is limited and reduced ahead of scheduled policy events. The instruments and venues are not disclosed.

#### Risks

Policy changes or currency intervention can strengthen the yen abruptly, causing losses on the funding leg that exceed the carry earned. Leverage magnifies those losses.""",
        link="https://tradingstrategy.ai/vaults/cassa-yen-carry-divergence-trade",
    ),
    (42161, HexAddress("0x28d6ca1fb1559ebe3023d668979aad1d477f0777")): HandwrittenVaultMetadata(
        name="Working USDC",
        short_description="Yield farming",
        description="""#### Vault's trading strategy

Farm Goldstein LP rewards on Robinhood. Deposits are bridged into USDG and paired with gAIX, gHOOD, gsAIX and gsHOOD in concentrated liquidity positions on [Uniswap v4](https://developers.uniswap.org/docs/protocols/v4/deployments#robinhood-chain-4663).

Positions are staked for GLDSTN incentives, and rewards are sold for USDG. See the [Goldstein G-fund documentation](https://goldsteingroup.mintlify.app/funds/what-is-a-g-fund), [LP reward terms](https://goldsteingroup.mintlify.app/liquidity/fees-vs-rewards) and [reward programme contracts](https://goldsteingroup.mintlify.app/reference/contracts).""",
        link="https://tradingstrategy.ai/vaults/working-usdc",
    ),
    (42161, HexAddress("0x647b5ad322c9173a8d3bdf8041b8bddfc456ddc4")): HandwrittenVaultMetadata(
        name="TID Capital Arbitrum Yield",
        short_description="Leveraged yield farming balanced with lending, sized to keep liquidity for withdrawals",
        description="""#### Vault's trading strategy

[Leveraged yield farming](https://app.lagoon.finance/vault/42161/0x647b5ad322c9173a8d3bdf8041b8bddfc456ddc4) balanced with lending and liquidity provision. Lending positions are sized to keep liquidity available for withdrawals and for unwinding leveraged positions.

The venues are not disclosed.

#### Risks

[Leverage](https://tradingstrategy.ai/glossary/leverage) exposes farming positions to [liquidation](https://tradingstrategy.ai/glossary/liquidation) and to borrowing costs rising above the yield.""",
        link="https://tradingstrategy.ai/vaults/tid-capital-arbitrum-yield",
    ),
    (42161, HexAddress("0x7c43710b240d1810d9799001ec0964512ffdb077")): HandwrittenVaultMetadata(
        name="Nutria",
        short_description="Discretionary multi-strategy trading in prediction markets, options, yield and crypto events",
        description="""#### Vault's trading strategy

[Discretionary multi-strategy trading](https://app.lagoon.finance/vault/42161/0x7c43710b240d1810d9799001ec0964512ffdb077) across prediction markets, yield trading, [options](https://tradingstrategy.ai/glossary/options) and directional crypto positions. Event-driven trades target governance decisions and other catalysts. The mandate has no fixed allocation, and the trading venues are not disclosed.

#### Risks

The mandate is explicitly high risk. Options and prediction market positions can expire worthless, and event trades can lose their full value on a single outcome.""",
        link="https://tradingstrategy.ai/vaults/nutria",
    ),
    (42161, HexAddress("0x92e07d29b9982d719dc0b38d1a096b52e089d97c")): HandwrittenVaultMetadata(
        name="Master Vault",
        short_description="Weekly momentum rotation across stablecoin vaults on Arbitrum",
        description="""#### Vault's trading strategy

[Vault-of-vaults allocation](https://tradingstrategy.ai/strategies/master-vault/description) across stablecoin vaults on Arbitrum. The universe includes vaults on [Gains Network](https://gains.trade/), [GMX](https://gmx.io/), [Morpho](https://morpho.org/) and [Euler](https://euler.finance/).

Selection is algorithmic and rebalanced weekly. Vaults are ranked by trailing 32-day return, and capital is spread across the highest-ranked ones that pass a minimum size filter. Caps apply to each position and to the share held in any underlying vault.

#### Risks

[Momentum](https://tradingstrategy.ai/glossary/momentum) ranking can rotate into a vault after its best returns have passed. Vaults on perpetual futures exchanges act as counterparty to traders and lose money when those traders win.""",
        link="https://tradingstrategy.ai/vaults/master-vault",
    ),
    (43114, HexAddress("0x3048925b3ea5a8c12eecccb8810f5f7544db54af")): HandwrittenVaultMetadata(
        name="Turtle Avalanche USDC",
        short_description="Curated stablecoin lending and yield positions, including a Silo lending vault",
        description="""#### Vault's trading strategy

Multi-protocol stablecoin yield, set up in October 2025 by 9Summits with Turtle and Tulipa Capital for an ecosystem liquidity campaign. One sub-strategy is a [9Summits-curated USDC vault on Silo](https://gov.silo.finance/t/vault-proposal-turtle-avalanche-usdc/586), an isolated lending market protocol. Returns come from borrower interest, and campaign incentives added to them until the campaign ended.

Most exposure is intended for established protocols and large-cap assets, with smaller positions in newer protocols that may distribute tokens. In the Silo sub-strategy, markets are approved on liquidity, oracle quality and collateral, and caps are adjusted to limit concentration. [Holdings in January 2027](https://app.lagoon.finance/vault/43114/0x3048925b3ea5a8c12eecccb8810f5f7544db54af) were mainly in a 9Summits USDC vault on [Euler](https://www.euler.finance/).

#### Risks

Isolated lending markets can become illiquid when utilisation is high, and bad debt falls on lenders. Positions held for possible token distributions may earn nothing.""",
        link="https://tradingstrategy.ai/vaults/turtle-avalanche-usdc",
    ),
    (43114, HexAddress("0xb8a14b03900828f863aedd9dd905363863bc31f4")): HandwrittenVaultMetadata(
        name="Excellion USDC Vault",
        short_description="US dollar stablecoin yield from liquidity provision, leveraged lending and yield farming",
        description="""#### Vault's trading strategy

[Actively managed stablecoin yield](https://app.lagoon.finance/vault/43114/0xb8a14b03900828f863aedd9dd905363863bc31f4) combining liquidity provision, leveraged lending and yield farming in US dollar-pegged assets. Established and newer protocols are both eligible. Incentive programmes, including points from stablecoin issuer [Avant](https://www.avantprotocol.com/), add to the return.

Holdings in January 2027 were almost entirely AUSD, the US dollar stablecoin of [Agora](https://www.agora.finance/), supplied to [Silo](https://www.silo.finance/), an isolated lending market protocol.

#### Risks

Exposure to several pegged assets adds depeg risk beyond the deposit stablecoin. Leveraged lending can face [liquidation](https://tradingstrategy.ai/glossary/liquidation), and points may never convert into tokens of value.""",
        link="https://tradingstrategy.ai/vaults/excellion-usdc-vault",
    ),
}


PEAR_VAULT_METADATA: Final[dict[tuple[int, HexAddress], HandwrittenVaultMetadata]] = {
    (999, HexAddress("0x65c9f4665c7d9ce96f53aafc67796dcad46f4096")): HandwrittenVaultMetadata(
        name="Agent Pear",
        short_description="Agent Pear automatically trades pairs of related assets, seeking gains when their prices move back towards their usual relationship.",
        description="#### Vault's trading strategy\n\nThe vault uses automated rules to trade pairs of related assets through perpetual futures on [Hyperliquid](https://hyperliquid.xyz/). It buys exposure to the cheaper asset and sells exposure to the dearer one when their price spread moves more than two standard deviations from its average. It closes the pair as the spread returns towards its average.\n\n[Agent Pear](https://docs.pear.garden/vaults#the-agent-pear-vault) sizes both positions to reduce exposure to broad market moves. The pair can still lose money if the price relationship breaks down.",
        link="https://vaults.pear.garden/0x65c9f4665c7d9ce96f53aafc67796dcad46f4096",
    ),
    (999, HexAddress("0xd38a67a4f54a9b4286d72f08440485a395ddfa70")): HandwrittenVaultMetadata(
        name="Emporium Ventures SPC",
        short_description="The vault seeks to profit from a basket of selected cryptoassets outperforming a basket it sells short.",
        description="#### Vault's trading strategy\n\nThe [vault mandate](https://vaults.pear.garden/0xd38a67a4f54a9b4286d72f08440485a395ddfa70) describes two baskets of perpetual futures on [Hyperliquid](https://hyperliquid.xyz/). The vault takes long positions in cryptoassets the strategy favours and short positions in less favoured alternative tokens. Its return depends on how those baskets perform relative to each other.\n\nThe mandate leaves the selection rules and rebalancing schedule undisclosed.",
        link="https://vaults.pear.garden/0xd38a67a4f54a9b4286d72f08440485a395ddfa70",
    ),
    (999, HexAddress("0xdf6917ee9a2d9b34075bb099a0a1e955bcfcdf84")): HandwrittenVaultMetadata(
        name="Valkyrie L/S",
        short_description="Valkyrie buys exposure to stronger cryptoassets and sells exposure to weaker ones using perpetual futures.",
        description="#### Vault's trading strategy\n\nValkyrie selects pairs of cryptoassets to trade through perpetual futures on [Hyperliquid](https://hyperliquid.xyz/). The manager seeks gains from stronger assets outperforming weaker ones and also trades around news and market themes.\n\nThe [vault mandate](https://vaults.pear.garden/0xdf6917ee9a2d9b34075bb099a0a1e955bcfcdf84) generally seeks to offset broad market exposure. The manager can take a directional position when they judge there is a trading opportunity.",
        link="https://vaults.pear.garden/0xdf6917ee9a2d9b34075bb099a0a1e955bcfcdf84",
    ),
    (999, HexAddress("0x69f2ed780a4cec49e552dbcd35a60f41368bc362")): HandwrittenVaultMetadata(
        name="Longevity Vault",
        short_description="Moritz trades long and short cryptoasset pairs across two time horizons on Hyperliquid.",
        description="#### Vault's trading strategy\n\nMoritz chooses long and short pairs of perpetual futures on [Hyperliquid](https://hyperliquid.xyz/). The strategy combines positions intended to capture longer price swings with shorter trades that the manager expects to hold for under seven days.\n\nThe [vault mandate](https://vaults.pear.garden/0x69f2ed780a4cec49e552dbcd35a60f41368bc362) sets exposure limits for both parts of the portfolio. Shorter trades can use up to 2.5 times leverage, which amplifies gains and losses.",
        link="https://vaults.pear.garden/0x69f2ed780a4cec49e552dbcd35a60f41368bc362",
    ),
}


#: Pallas Basis & Funding on Arbitrum, reviewed in December 2026.
#:
#: Sources read on 2026-12-21: the vault page, the strategy thesis dated
#: 23 October 2026, the homepage, the documentation version of 20 October 2026
#: and the @pallas_vault X posts since September 2026. The posts are
#: promotional videos; their only concrete claim, a gross weekly return during a
#: bitcoin fall, is not used because a social post does not establish a track
#: record. The thesis is a daily simulation that includes GRVT, which the
#: documentation lists as not yet integrated. Its figures (returns, position
#: count, rotation threshold, leverage per leg, stress-test loss) are left out
#: of the public copy because they change when the thesis is updated. The
#: homepage allows a spot leg; the thesis and the documentation's live venue
#: rows list perpetual futures only. Left out on the maintainer's instruction:
#: the two-of-five signer threshold of the trading Safe, read onchain, and
#: facts Pallas does not publish, such as live leverage and position limits.
#: The documentation's venue roadmap is also left out.
#: https://tradingstrategy.ai/vaults/pallas-basis-funding
#: https://app.pallas.fund/vault/basis-funding
#: https://app.pallas.fund/thesis/basis-funding
#: https://pallas.fund/docs/
PALLAS_VAULT_METADATA: Final[dict[tuple[int, HexAddress], HandwrittenVaultMetadata]] = {
    (42161, HexAddress("0xc1d4534bf9520c4a8383b6103cb35113cfdfa3c1")): HandwrittenVaultMetadata(
        name="Pallas Basis & Funding",
        short_description="Algorithmic, delta-neutral cross-venue basis and funding arbitrage in perpetual futures on Hyperliquid and Lighter",
        description=(
            "#### Vault's trading strategy\n\n"
            "Delta-neutral cross-venue basis and [funding](https://tradingstrategy.ai/glossary/funding-rate) arbitrage in perpetual futures, as set out in the [strategy thesis](https://app.pallas.fund/thesis/basis-funding). "
            "Each position is a long perpetual on the venue where the underlying is cheap against an equal short on the venue where it is rich, which keeps net exposure [delta neutral](https://tradingstrategy.ai/glossary/delta-neutral). "
            "Returns have two components: the funding differential between the legs, and spread P&L as the cross-venue basis converges.\n\n"
            "In the published simulation, the funding differential is the gross return source, which makes the position a [carry trade](https://tradingstrategy.ai/glossary/carry-trade), and price convergence, fees and forced closures are netted against it. "
            "**Net funding can turn negative** when the paid leg outweighs the received leg, and spot-versus-perpetual pairing is [also within the mandate](https://pallas.fund/).\n\n"
            "#### Venues and markets\n\n"
            "Perpetual futures on [Hyperliquid](https://hyperliquid.xyz/), including HIP-3 markets deployed by third-party builders, and on [Lighter](https://lighter.xyz/). "
            "The universe spans cryptoassets, commodities and US equities.\n\n"
            "#### How trading decisions are made\n\n"
            "Signal generation and execution are fully algorithmic, with the algorithm developed and operated by Pallas's team. "
            "For each underlying, every venue pair is ranked by expected funding differential and price convergence net of costs, and only the best pair is held. "
            "Rotation to a challenger pair requires a minimum improvement over the incumbent after costs, which keeps [turnover](https://tradingstrategy.ai/glossary/turnover) and fees low.\n\n"
            "Execution is passive: [limit orders](https://tradingstrategy.ai/glossary/limit-order) are posted and left to fill rather than crossing the spread, because aggressive execution consumes the edge. "
            "Position size is capped by each market's daily volume, which bounds strategy capacity, and [leverage](https://tradingstrategy.ai/glossary/leverage) is applied per leg in isolated margin. "
            "Pair selection in the published simulation is daily, while live execution is labelled [high-frequency trading](https://tradingstrategy.ai/glossary/high-frequency-trading) in the vault's [own listing](https://app.pallas.fund/vault/basis-funding).\n\n"
            "#### Risks\n\n"
            "Leg risk is the main exposure: the hedge holds **only while both legs stay open**. "
            "With isolated margin on each venue, an intraday price wick can force a [liquidation](https://tradingstrategy.ai/glossary/liquidation) of one leg while the offsetting gain sits on the other venue, which realises a loss and leaves the remaining leg unhedged. "
            "In the published simulation's stress test, the [drawdown](https://tradingstrategy.ai/glossary/drawdown) during the October 2025 liquidation cascade came from such forced closures, not from market direction.\n\n"
            "Further exposures are smart-contract, venue and market-liquidity risk, since margin is held on the trading venues. "
            "Redemptions are [processed asynchronously](https://pallas.fund/docs/#redemption) as capital is released from venue margin."
        ),
        link="https://tradingstrategy.ai/vaults/pallas-basis-funding",
    ),
}


#: Vault strategies documented by Sigma Labs after the original Lagoon curator review.
SIGMA_LABS_VAULT_METADATA: Final[dict[tuple[int, HexAddress], HandwrittenVaultMetadata]] = {
    (1, HexAddress("0x8595f5ee036e1f7c4f3ca66327ba5f38c21cb7fb")): HandwrittenVaultMetadata(
        name="Stablecoin Market Making",
        short_description="Algorithmic USDC/USDT market making with concentrated liquidity on Uniswap v3",
        description="""#### Vault's trading strategy

Algorithmic [market making](https://tradingstrategy.ai/glossary/market-making) in the USDC/USDT 0.01% pool on [Uniswap v3](https://app.uniswap.org/), set out in a [governance and operations paper](https://www.sigmalabs.fi/papers/stablecoin-market-making-governance.pdf). Concentrated liquidity is quoted in a tight band around parity, and swap fees are the source of return.

Position sizes and ranges are set by Lobster's algorithms, run in production by Coral Capital. The range is recentred as the pair drifts. Valuation and settlement are handled separately by Sigma Labs.

#### Risks

The position accumulates the weaker stablecoin when USDC and USDT diverge, and a lasting depeg would crystallise that loss. Frequent recentring realises small losses and [slippage](https://tradingstrategy.ai/glossary/slippage) that swap fees must cover.""",
        link="https://tradingstrategy.ai/vaults/stablecoin-market-making",
    ),
    (8453, HexAddress("0x79238962903c62865f319f660177e75652ee4780")): HandwrittenVaultMetadata(
        name="Fixed/Variable Rate Arbitrage USDC Lending",
        short_description="Fixed-rate cbBTC-backed USDC term loans on Morpho Midnight with variable-rate lending on Morpho Blue",
        description="""#### Vault's trading strategy

[Fixed and variable rate arbitrage](https://www.sigmalabs.fi/vault/0xd1373084d7c99d8c20c11371e2ea968a7b90e5d6) in lending markets. The fixed leg offered term loans against cbBTC, Coinbase's wrapped bitcoin, on [Morpho Midnight](https://docs.morpho.org/learn/concepts/midnight/). Until a term loan was taken, the same capital earned variable interest on [Morpho Blue](https://morpho.org/).

Pricing was algorithmic. Fixed rates were set from a forecast of the variable rate over the loan term plus a premium for rate certainty, and idle capital was reallocated between approved markets as rates changed. The return was the term premium on fixed loans plus the variable yield on waiting capital.

#### Risks

A rise in variable rates above the agreed fixed rate made term loans less profitable than variable lending. A sharp fall in bitcoin could leave collateral worth less than the loan.""",
        link="https://tradingstrategy.ai/vaults/fixed-rate-usdc-lending",
    ),
    (42161, HexAddress("0x0f30d4cc24024e51bee5e7805bc7f3e6a88ea59f")): HandwrittenVaultMetadata(
        name="Cross-Sectional Statistical Arbitrage",
        short_description="Weekly-rebalanced statistical arbitrage in real-world asset markets on Hyperliquid",
        description="""#### Vault's trading strategy

[Statistical arbitrage](https://tradingstrategy.ai/glossary/statistical-arbitrage) on [real-world asset markets](https://www.sigmalabs.fi/vault/0x0f30d4cc24024e51bee5e7805bc7f3e6a88ea59f), traded on [Hyperliquid](https://hyperliquid.xyz/) and rebalanced weekly. The current version has run since November 2026 and is classed as experimental by Sigma Labs, so sizing limits and parameters may change.

The signals and instrument list of the current version are not disclosed.

#### Risks

Losses arise when the statistical signals stop working or relative prices move against the positions. Leveraged positions can face [liquidation](https://tradingstrategy.ai/glossary/liquidation).""",
        link="https://tradingstrategy.ai/vaults/cross-sectional-statistical-arbitrage",
    ),
    (1, HexAddress("0x7d2bd5eb7066957c135585f0f055443451baadad")): HandwrittenVaultMetadata(
        name="wstETH Dynamic Leveraged",
        short_description="Algorithmic leveraged wstETH staking carry on Morpho with daily rebalancing",
        description="""#### Vault's trading strategy

[Leveraged staking carry](https://www.sigmalabs.fi/vault/0x7d2bd5eb7066957c135585f0f055443451baadad) in wstETH, the wrapped staked ether token of [Lido](https://lido.fi/). wstETH is posted as [collateral](https://tradingstrategy.ai/glossary/collateral) on [Morpho](https://morpho.org/) to borrow wrapped ether, which buys more wstETH. The return is the staking yield on the leveraged position less the borrowing cost.

Rebalancing is algorithmic. Each day at 13:00 UTC, after Lido updates its exchange rate, debt is added or repaid when the loan-to-value ratio leaves its target range.

#### Risks

Carry turns negative when the borrowing rate exceeds the staking yield. Collateral is valued at Lido's exchange rate, so a fall in the market price of wstETH alone does not trigger [liquidation](https://tradingstrategy.ai/glossary/liquidation).""",
        link="",
    ),
    (1, HexAddress("0x6b833881a9f083ad2ccacf8c10abc0dc151cbf32")): HandwrittenVaultMetadata(
        name="sigmaETH",
        short_description="The vault lends wrapped ether and moves it between markets as borrowing rates change.",
        description=("#### Vault's trading strategy\n\nThe vault earns interest from borrowers who pledge assets for loans on [Morpho Blue](https://morpho.org/). Its [lending rules](https://www.sigmalabs.fi/papers/lagoon-governance.pdf) automatically divide wrapped ether among approved markets, weighing the interest each pays against the risk of lending there.\n\nSupplying more ether to a market can lower the interest rate for lenders, so the software estimates the rate it would earn after moving the money. The stETH Redemption Carry vault uses sigmaETH to earn interest while it waits to trade."),
        link="",
    ),
}


#: Derive v3 mainnet descriptions, keyed by synthetic chain and subaccount.
#: Trading Strategy detail URLs returned 404 when reviewed on 2026-12-02.
DERIVE_V3_VAULT_METADATA: Final[dict[tuple[int, str], HandwrittenVaultMetadata]] = {
    (9993, "derive-v3-vault-117554"): HandwrittenVaultMetadata(
        name="fXRP Vault",
        short_description="The vault seeks income on XRP holdings by selling weekly XRP put options and covered calls.",
        description="""#### Vault's trading strategy

The vault holds **fXRP**, a token backed by XRP, and seeks income by selling weekly XRP [options](https://tradingstrategy.ai/glossary/options) on [Derive](https://www.derive.xyz/). Yuzu Money sells [puts sized at **5% of the vault's net asset value**](https://app.derive.xyz/vaults/117554), with exercise prices below XRP's price when the options are sold.

If a put is exercised, the vault takes on XRP exposure and sells covered calls against the extra exposure. The calls collect further premiums in exchange for giving up gains above the agreed price, while a fall in XRP can reduce the value of the vault's holdings by more than the premiums earned. The published strategy leaves the rule for choosing exercise prices unspecified.""",
        link="",
    ),
    (9993, "derive-v3-vault-122172"): HandwrittenVaultMetadata(
        name="Altcoin Options MM by OrderX",
        short_description="The vault quotes prices for altcoin options and automatically hedges its exposure as token prices move.",
        description="""#### Vault's trading strategy

The vault seeks trading income by [quoting buy and sell prices](https://app.derive.xyz/vaults/122172) for altcoin [options](https://tradingstrategy.ai/glossary/options) on [Derive](https://www.derive.xyz/). OrderX's software sets those prices using live estimates of how much each token might move across different exercise prices and expiry dates.

After an option trade, the [software adjusts the hedge](https://x.com/DeriveXYZ/status/2127432395175735674) as the token price moves to reduce the vault's exposure to small price changes. Rapid price moves and changes in expected volatility can still produce losses. Derive's public strategy description leaves the hedge instruments unspecified.""",
        link="",
    ),
    (9993, "derive-v3-vault-123282"): HandwrittenVaultMetadata(
        name="Re7 BTC Options Overlay",
        short_description="The vault holds wrapped bitcoin and seeks additional income by selling short-dated bitcoin calls and puts.",
        description="""#### Vault's trading strategy

The vault holds **wrapped bitcoin (WBTC)** and Re7 sells bitcoin [options](https://tradingstrategy.ai/glossary/options) on [Derive](https://www.derive.xyz/) with [**4 to 10 days** to expiry](https://app.derive.xyz/vaults/123282). Depositors retain exposure to bitcoin's price and receive the net result of selling both calls and puts.

The vault collects premiums upfront and may owe a payout at expiry. A call can give up some of the gains from rising bitcoin prices, while a put can deepen losses in a sell-off. The public strategy description gives the expiry range and leaves the choice of exercise prices unspecified.""",
        link="",
    ),
    (9993, "derive-v3-vault-123905"): HandwrittenVaultMetadata(
        name="Unified - Cash Secured US Indices",
        short_description="The vault earns premiums by selling cash-secured weekly put options on two US equity indices.",
        description="""#### Vault's trading strategy

The vault sells **cash-secured puts**, [options](https://tradingstrategy.ai/glossary/options) backed by funds set aside for potential payouts, on the US500 and US100 equity index markets on [Derive](https://www.derive.xyz/). The vault [holds the options to their Friday expiry](https://app.derive.xyz/vaults/123905) and then sells a new set for the following week.

The vault owes a payout if an index finishes below the option's exercise price. The published strategy leaves the choice of exercise price unspecified, and a sharp fall in either index can cost more than the premiums collected.""",
        link="",
    ),
    (9993, "derive-v3-vault-123984"): HandwrittenVaultMetadata(
        name="Stratos Tilt",
        short_description="The vault sells weekly options for income and seeks exposure to rising ether and bitcoin prices.",
        description="""#### Vault's trading strategy

The vault seeks gains from **rising ether and bitcoin prices** and earns premiums from weekly [options](https://tradingstrategy.ai/glossary/options) sold on [Derive](https://www.derive.xyz/). Stratos follows price trends and can take [up to 50% long exposure to each asset](https://app.derive.xyz/vaults/123984) when its price trends higher. The published strategy leaves the trend signal unspecified.

The vault sells puts backed by funds set aside for potential payouts and sells covered calls against its holdings. A price decline can cause losses on the puts, while a sharp rise can limit the vault's gains through payouts on the calls.""",
        link="",
    ),
    (9993, "derive-v3-vault-124028"): HandwrittenVaultMetadata(
        name="Flippening.bet",
        short_description="The vault holds ether and uses premiums from selling weekly bitcoin calls to buy more ether.",
        description="""#### Vault's trading strategy

The vault holds ether and sells weekly bitcoin call [options](https://tradingstrategy.ai/glossary/options) on [Derive](https://www.derive.xyz/). The vault sets each call's exercise price [**2% above bitcoin's price**](https://www.flippening.bet/) at the time of sale and sizes the calls to match the dollar value of the ether backing them.

The vault uses premiums to buy more ether. A large bitcoin rally can lead to payouts that exceed the premiums, especially if ether fails to rise alongside it.""",
        link="",
    ),
}

#: Ember deployments with reviewed strategy descriptions. The separate Ethereum
#: Bitwise Basis Arbitrage deployment has no verified investment mandate.
EMBER_VAULT_METADATA: Final[dict[tuple[int, HexAddress], HandwrittenVaultMetadata]] = {
    (1, HexAddress("0x953972ea0c1703c58f09fb6fd2477fdcf0fee074")): HandwrittenVaultMetadata(
        name="Ember Y10K",
        short_description="Seed and anchor liquidity for new DeFi markets, with stablecoin lending between launches",
        description="""#### Vault's trading strategy

Capital can be committed to [pre-deposit vaults](https://www.y10k.capital/thesis) before new DeFi markets open and held through launch as [seed and anchor liquidity](https://x.com/y10kcapital/status/2136571208510722520). Between private deals, [stablecoin lending](https://www.y10k.capital/) generates interest. The lending venues are not specified in the [eY10K vault terms](https://www.y10k.capital/legal/vault-terms).

Allocations and [rebalancing](https://tradingstrategy.ai/glossary/rebalance) are at the discretion of the independent curator. Risk is monitored by [RockawayX](https://www.y10k.capital/about).

#### Access and withdrawals

Participation requires prior approval and identity checks. If positions cannot be unwound in an orderly manner, withdrawals may be **delayed or settled in underlying assets**.""",
        link="https://tradingstrategy.ai/vaults/ember-y10k",
    ),
    (1, HexAddress("0xbc5d3722376d44f3bc316c6ea61c9bd553be8cbe")): HandwrittenVaultMetadata(
        name="Bitwise Premium+",
        short_description="The vault uses deposits and borrowed money to invest in credit selected by Bitwise.",
        description="""#### Vault's trading strategy

The vault borrows to increase the amount it can invest in credit. Bitwise [selects investments and recommends transactions](https://vaults.api.prod.ember.so/api/v2/vaults?chain=ethereum), and Ember oversees execution. The return depends on what the credit investments earn after borrowing costs.

Borrowing to invest is called [leverage](https://tradingstrategy.ai/glossary/leverage). It also increases losses if the investments fall in value. The published mandate does not name the lending platforms.""",
        link="https://tradingstrategy.ai/vaults/bitwise-premium",
    ),
    (42161, HexAddress("0x18e2e2de82de517a14d48d6da8ed3fc5ffc06227")): HandwrittenVaultMetadata(
        name="Bitget Bitwise Basis Arbitrage",
        short_description="The vault pairs offsetting trades in crypto and equity markets to earn funding payments and capture price differences.",
        description="""#### Vault's trading strategy

The vault takes [offsetting positions](https://vaults.api.prod.ember.so/api/v2/vaults?chain=arbitrum) to limit its exposure to rising or falling markets. It aims to earn periodic payments between traders, which depend on the [funding rate](https://tradingstrategy.ai/glossary/funding-rate), and to profit when prices for related positions converge.

Bitwise advises on the strategy. Positions change as funding rates and price differences change. The mandate does not name the exchanges used for either leg.""",
        link="https://tradingstrategy.ai/vaults/bitget-bitwise-basis-arbitrage",
    ),
    (1, HexAddress("0xaa1d6fa2bc21d5518dcbb0fa37e07b44c9899d26")): HandwrittenVaultMetadata(
        name="Ember TulipaPRWA",
        short_description="Tulipa spreads deposits across real estate investments and adjusts the vault share price as those investments earn income.",
        description="""#### Vault's trading strategy

Tulipa allocates deposits across a portfolio of [real estate strategies](https://vaults.api.prod.ember.so/api/v2/vaults?chain=ethereum). It uses a target return to price vault shares initially, then adjusts the price as the investments earn income. The mandate does not identify individual properties or specify how much income comes from rents or lending.

**Withdrawals can take longer when more capital is invested.** Tulipa targets 45 days and allows for up to 60 days during periods of high utilisation.""",
        link="https://tradingstrategy.ai/vaults/ember-tulipaprwa",
    ),
    (143, HexAddress("0x9d753059f0abdd90b197f3be9d3cbc49bc01d31a")): HandwrittenVaultMetadata(
        name="Ember Zodiac Treasury Plus",
        short_description="The vault invests in short-term bank and payment processing receivables and insured trade invoices through the TreasuryPlus fund.",
        description="""#### Vault's trading strategy

The vault buys [Zodiac’s token representing an interest in TreasuryPlus](https://vaults.api.prod.ember.so/api/v2/vaults?chain=monad). The fund earns income from short-term payments due on bank transactions, payments handled by processors and insured trade invoices.

Epoch Digital Credit’s [investment team manages the fund](https://epoch.credit/news/epoch-new-%5B). Investors depend on the underlying payments being collected. Insurance applies to the trade invoices and its protection depends on the policy terms.""",
        link="https://tradingstrategy.ai/vaults/ember-zodiac-treasury-plus-2",
    ),
    (1, HexAddress("0x9f00c771253fb8d231c08b8d57390a989d48c938")): HandwrittenVaultMetadata(
        name="Ember Hilbert",
        short_description="The vault earns interest on loans to borrowers who pledge digital assets worth more than they borrow.",
        description="""#### Vault's trading strategy

Deposits fund loans secured by digital assets. Hilbert Finance’s [lending team assesses each borrower and sets the loan terms](https://ir.hilbert.group/pressreleases/hilbert-finance-partners-with-ember-protocol-to-bring-new-capital-to-its-lending-desk). Borrowers pay interest and pledge assets worth more than the loan.

Independent custodians hold the pledged assets, known as [collateral](https://tradingstrategy.ai/glossary/collateral). A sharp fall in their value can leave too little to repay depositors if a borrower defaults. Depositors must complete Hilbert’s eligibility checks.""",
        link="https://tradingstrategy.ai/vaults/ember-hilbert",
    ),
    (1, HexAddress("0xc3aacb558afb635307b66fdb405188138576fc4c")): HandwrittenVaultMetadata(
        name="Ember Pharos Alpha",
        short_description="Pharos Alpha seeks income from asset-backed investments in consumer credit.",
        description="""#### Vault's trading strategy

The vault’s mandate covers [consumer credit](https://vaults.api.prod.ember.so/api/v2/vaults?chain=ethereum). It targets fixed and variable returns using [Axil’s risk framework](https://www.axil.pro/). The mandate does not identify the lenders, the assets securing the credit or who bears the first loss if borrowers miss payments.""",
        link="https://tradingstrategy.ai/vaults/ember-pharos-alpha",
    ),
}

#: Operator-published strategy for BTC DCA - Regime Vault on Base.
REGIME_VAULT_METADATA: Final[dict[tuple[int, HexAddress], HandwrittenVaultMetadata]] = {
    (8453, HexAddress("0x87b433543660001cf64ad50afc51cc2a27e73e1d")): HandwrittenVaultMetadata(
        name="BTC DCA - Regime Vault",
        short_description="Weekly bitcoin accumulation and distribution driven by an onchain valuation model",
        description="""#### Vault's trading strategy

Rules-based bitcoin allocation between cbBTC, Coinbase's wrapped bitcoin, and USDC, following a [five-zone market model](https://regimevault.com/strategy). Unallocated capital is supplied to [Aave V3](https://aave.com/) for lending yield. No leverage is used.

#### How trading decisions are made

Each week the market is classified from deep value to euphoria by a proprietary model using Bitcoin onchain data. Every zone has a fixed order: larger purchases in lower-valuation zones, sales in overheated ones. The zone is published onchain, and each order is approved by the operators before execution on [CoW Swap](https://cow.fi/).

#### Risks

Returns depend on the bitcoin price and on the model. Purchases continue through a falling market, which deepens [drawdowns](https://tradingstrategy.ai/glossary/drawdown) if the recovery is slow, and staged sales give up part of a prolonged rally.""",
        link="https://tradingstrategy.ai/vaults/btc-dca-regime-vault",
    ),
}

#: Infinite Trading Chamber pool descriptions reviewed on 2 January 2027.
#: The manager's poolDetails records contain contradictory holdings, obsolete
#: mandates or assurances of protection. Use the documented trading rules
#: without treating a mandate as evidence of a current position.
#: https://docs.chamberfi.com/build/data-api
#: No individual Trading Strategy pages were available before onboarding.
INFINITE_TRADING_VAULT_METADATA: Final[dict[tuple[int, HexAddress], HandwrittenVaultMetadata]] = {
    (8453, HexAddress("0xb1569ec05aba57fd9256ba3816ae9221f23306ee")): HandwrittenVaultMetadata(
        name="Bitcoin Yield",
        short_description="Automated tBTC/cbBTC concentrated liquidity on Aerodrome Slipstream",
        description="""#### Vault's trading strategy

Two tokens representing bitcoin, tBTC and cbBTC, are paired in a narrow price range on [Aerodrome Slipstream](https://basescan.org/tx/0x02bd0ac70b898c4f6f9138b1d6ee0b238e9b4a9c53229dc5756f905cfbaddd98). Trades within the range generate fees. Rewards in AERO, Aerodrome's incentive token, are collected weekly and exchanged for cbBTC.

Before the range is reset, prices averaged over two periods are checked to filter out brief price moves. If the two tokens diverge in value, the position can become concentrated in the weaker token.""",
        link="",
    ),
    (8453, HexAddress("0x54db076bfac96c02e9a2a66410d69f35ac481fe6")): HandwrittenVaultMetadata(
        name="Ethereum Yield",
        short_description="Automated cbETH/WETH concentrated liquidity on PancakeSwap",
        description="""#### Vault's trading strategy

Coinbase's wrapped staked ether (cbETH) is paired with wrapped ether (WETH) on [PancakeSwap](https://basescan.org/tx/0xd09086ae882330fa619e5a42422757f6da405c493f4034054a7b4135dee2dc92). The cbETH position earns staking rewards, and trades within the selected price range generate fees.

The price is checked automatically several times a day. When it moves outside the range, fees are collected and a new range is set. The position earns no trading fees while it is outside the range.""",
        link="",
    ),
    (10, HexAddress("0xe51af0ba747b9c464057b9099040f4df0b29a7de")): HandwrittenVaultMetadata(
        name="Bitcoin Yield",
        short_description="Automated WBTC/tBTC concentrated liquidity on Velodrome",
        description="""#### Vault's trading strategy

Two tokens representing bitcoin, WBTC and tBTC, are paired in a [Velodrome liquidity pool](https://optimistic.etherscan.io/tx/0xf084bfc8a4d44fd3aaded0a503c79d63398636215752e3cbfd90d4a3ffcc0e96). Trading fees accrue while the exchange rate between the tokens stays within the selected range.

The range is managed automatically. If one token falls in value against the other, the position can end up entirely in the weaker token.""",
        link="",
    ),
    (10, HexAddress("0xd1fcc6cfa3053c148d1f84424e47cefab45e0b8c")): HandwrittenVaultMetadata(
        name="Delta Neutral Strategy",
        short_description="Lido wstETH staking with a partial hedge in an inverse ether token",
        description="""#### Vault's trading strategy

Staking rewards increase the amount of staked ether represented by each unit of [Lido's wrapped staked ether (wstETH)](https://docs.lido.fi/contracts/wsteth/). The number of wstETH tokens held stays the same. Additional trading fees can be earned by pairing wstETH with wrapped ether in a liquidity pool.

An inverse ether token is used to offset part of the ether price exposure. Momentum signals can shift the balance towards a net long or short position. The trading venues for the liquidity pool and hedge are undisclosed.""",
        link="",
    ),
    (137, HexAddress("0xc3ffa8d537e31ebf83e7f5f43b481c8101545352")): HandwrittenVaultMetadata(
        name="USD Delta Neutral Yield",
        short_description="WETH/USDC liquidity with a partial hedge in an inverse ether token",
        description="""#### Vault's trading strategy

Trading fees are earned by supplying [wrapped ether (WETH)](https://ethereum.org/en/wrapped-eth/) and USDC to a liquidity pool. The share of the position exposed to ether changes as trades alter the pool balances.

An inverse ether token is used to offset part of that exposure. Momentum signals can leave the portfolio net long or short ether, and leveraged long positions are also permitted. The venues for the liquidity pool and hedge are undisclosed.""",
        link="",
    ),
    (137, HexAddress("0xe8f78aaa6ac51db0ea5fe64340cbe724c2fa0079")): HandwrittenVaultMetadata(
        name="HETHS",
        short_description="Algorithmic trading in leveraged long and inverse ether tokens",
        description="""#### Vault's trading strategy

Exposure to ether is adjusted algorithmically through leveraged long and inverse tokens. Opposing positions can be held at the same time to reduce net exposure. Leverage magnifies losses when the price moves against the larger position.

A separate discretionary allocation to SOL, the native token of Solana, is also described in the trading mandate. The execution venues and the rules for adjusting exposure are undisclosed.""",
        link="",
    ),
    (137, HexAddress("0x31e109968aa38542c4d9efb9a2daa34b442efa44")): HandwrittenVaultMetadata(
        name="DeFi 100X Gems",
        short_description="DeFi token basket with threshold rebalancing through 1inch and KyberSwap",
        description="""#### Vault's trading strategy

Tokens linked to decentralised finance projects are selected at the manager's discretion. Target weights can change as projects deliver on their plans. When allocations drift far enough from their targets, overweight holdings are sold and underweight holdings are bought.

Swaps have been routed through [1inch](https://polygonscan.com/tx/0x8eeee6628e937e7793bbf793e4e508622511b8c2d858eb49373dbede7df36ea6) and [KyberSwap](https://polygonscan.com/tx/0x6085e1cad7fb4be943800832354ff7379de070da8225e0edb4c14a5c406adec1). Rebalancing can increase exposure to a token that continues to fall.""",
        link="",
    ),
}


#: Ordered by lookup precedence for deployments covered by multiple catalogues.
_HANDWRITTEN_CATALOGUES = (
    INFINITE_TRADING_VAULT_METADATA,
    REGIME_VAULT_METADATA,
    EMBER_VAULT_METADATA,
    DERIVE_V3_VAULT_METADATA,
    SIGMA_LABS_VAULT_METADATA,
    LAGOON_CURATOR_VAULT_METADATA,
    K3_VAULT_METADATA,
    GMX_VAULT_METADATA,
    BIRCH_HILL_VAULT_METADATA,
    NEST_VAULT_METADATA,
    PASSIVBOT_VAULT_METADATA,
    ROCKSTEADY_VAULT_METADATA,
    SYSTEMIC_STRATEGIES_VAULT_METADATA,
    ALPHAPING_VAULT_METADATA,
    CENTAUR_VAULT_METADATA,
    MORINI_CAPITAL_VAULT_METADATA,
    TRAVESSIA_TAURI_VAULT_METADATA,
    ACCOUNTABLE_HANDWRITTEN_VAULT_METADATA,
    VERANTA_VAULT_METADATA,
    ALPHAPRIMER_VAULT_METADATA,
    ROCKAWAYX_LIMINAL_VAULT_METADATA,
    PEAR_VAULT_METADATA,
    PALLAS_VAULT_METADATA,
)


def get_handwritten_vault_metadata(chain_id: int, address: HexAddress | str) -> HandwrittenVaultMetadata | None:
    """Look up curated metadata for a vault.

    The address is normalised before lookup because scanner and Web3 code may
    supply either a checksum or lower-case address. Native pool identifiers
    retain their deployment-specific prefix to avoid cross-deployment matches.

    :param chain_id:
        EVM chain identifier or native protocol's synthetic chain identifier.
    :param address:
        Vault share-token address or native pool identifier.
    :return:
        Curated metadata when the vault is known, otherwise ``None``.
    """

    key = (chain_id, str(address).lower())
    for catalogue in _HANDWRITTEN_CATALOGUES:
        if metadata := catalogue.get(key):
            return metadata
    return None


def format_handwritten_vault_note(metadata: HandwrittenVaultMetadata) -> str:
    """Format a source-linked vault note for scanner exports.

    The note supplements the plain-text description and gives users a direct
    route to a published vault page and Morini's strategy overview.

    :param metadata:
        Curated metadata for a vault.
    :return:
        Markdown note suitable for ``_notes`` export.
    """

    return f"""{metadata.name} is curated by Morini Capital, the curation arm of Piku Finance.

**Summary:** {metadata.description}

The published vault details are available on the [Piku vault page]({metadata.link}). Morini provides a [portfolio overview]({MORINI_VAULTS_OVERVIEW_URL}).
"""
