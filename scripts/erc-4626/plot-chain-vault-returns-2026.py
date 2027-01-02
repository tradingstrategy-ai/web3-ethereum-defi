r"""Generate the 2026 stablecoin vault rankings of a chain or protocol for X.

Run from the repository root with the matched production snapshot files::

    EDITION=base \
    TOP_VAULTS_JSON=/path/to/top_vaults_by_chain.json \
    VAULT_PRICES_PARQUET=/path/to/cleaned-vault-prices-1h.parquet \
    OUTPUT_DIR=/tmp/base-vault-returns-2026 \
    poetry run python scripts/erc-4626/plot-chain-vault-returns-2026.py

`EDITION` selects one of :py:data:`EDITIONS`: `base`, `bnb`, `euler`,
`hyperevm`, `ipor`, `lagoon`, `lighter` or `morpho`.
The renderer writes a PNG, CSV and X draft for editorial review. It uses TVL
and status from the supplied snapshot and caps the return window at the end
of 2026. Set `CACHE_DIR` to override the shared report cache for Treasury yields
and the chain logo.
"""

import datetime
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

import cairosvg
import numpy as np
import pandas as pd
import pyarrow.compute as pc
import pyarrow.parquet as pq

from eth_defi.token import is_stablecoin_like
from eth_defi.utils import setup_console_logging
from eth_defi.vault_report.benchmarks import TREASURY_BILL, calculate_treasury_bill_index, fetch_treasury_bill_yields
from eth_defi.vault_report.branding import CHART_SCALE, compose_chart_panel
from eth_defi.vault_report.charts import PerformanceSeries, chart_renderer, create_performance_figure, render_figure_png
from eth_defi.vault_report.data import calculate_daily_share_prices, load_vault_report_data, read_vault_share_prices
from eth_defi.vault_report.logos import fetch_chain_logo_uri, load_benchmark_logo_uri, load_protocol_logo_path
from eth_defi.vault_report.panels import make_vault_properties
from eth_defi.vault_report.sections import ANNUAL_MIN_HISTORY, ReportCriteria, exclude_amm_pools, exclude_chart_risks, filter_eligible_vaults, select_comparable_vaults
from eth_defi.vault_report.theme import DARK_THEME

logger = logging.getLogger(__name__)

HYPEREVM_CHAIN_ID = 999

#: Synthetic chain ID of Lighter pools in the export
LIGHTER_CHAIN_ID = 9998

#: Chain names for the X post where the export uses another name
X_CHAIN_NAMES = {56: "BNB Chain", HYPEREVM_CHAIN_ID: "HyperEVM"}

START_AT = pd.Timestamp("2026-01-01")
STOP_AT = pd.Timestamp("2027-01-01")
# Fix the published edition's thresholds so newsletter defaults do not change
# a regenerated ranking.
CRITERIA = ReportCriteria(
    reporting_period="1Y",
    min_tvl=100_000,
    max_data_age=datetime.timedelta(days=7),
    performance_chart_vaults=8,
)


@dataclass(slots=True, frozen=True)
class RankingEdition:
    """Labels, vault selection and editorial choices for one annual ranking."""

    #: Chain or protocol name in the chart title, X draft and error messages
    name: str

    #: Output file name without an extension
    report_name: str

    #: Rank only vaults on this chain, or ``None`` for all chains
    chain_id: int | None = None

    #: Rank only vaults of this protocol, or ``None`` for all protocols
    protocol_slug: str | None = None

    #: Vault IDs left out because another listing holds the same portfolio, mapped to the listing that is kept
    duplicate_listings: dict[str, str] = field(default_factory=dict)

    #: Vault IDs left out by the investability review, mapped to the reason
    excluded_vaults: dict[str, str] = field(default_factory=dict)

    #: Vault IDs kept despite a withdrawal capacity warning, mapped to the evidence that depositors can leave.
    #: The warning marks any vault with less than 15% withdrawable at once, which includes working lending pools.
    accepted_warnings: dict[str, str] = field(default_factory=dict)

    #: Vault IDs that the snapshot lists under the wrong protocol, mapped to the slug and name of the right one
    protocol_corrections: dict[str, tuple[str, str]] = field(default_factory=dict)

    #: Vault IDs whose snapshot name differs from the protocol's own listing, mapped to the listed name
    name_corrections: dict[str, str] = field(default_factory=dict)

    #: Measure returns from the first observation with at least this TVL in US dollars, or ``None`` for all observations.
    #: Share prices of an almost empty vault can swing by over 10% within hours.
    min_opening_tvl: float | None = 50_000

    #: Current TVL in US dollars a vault needs to be ranked
    min_tvl: float = 50_000

    #: Leave out vaults with an active withdrawal capacity warning, except ``accepted_warnings``, and describe a protocol ranking as screened for exit liquidity
    screen_exit_liquidity: bool = False

    #: Leave out vaults that only accept deposits from approved addresses
    hide_private: bool = True

    #: Subtract the performance fee from gains. Set for protocols that charge it on withdrawal, so share prices do not include it.
    deduct_performance_fee: bool = False


# Investability review of the Morpho vaults ranked above the last published
# place, made on 29 December 2026 with the check-top-list-vaults skill. Morpho
# V2 positions and withdrawal liquidity came from the Morpho API and contracts,
# because probe-vault-positions.py does not read them.
MORPHO_EXCLUDED_VAULTS = {
    # M1 USDC. https://app.morpho.org/ethereum/vault/0xab5955eb671d150527f8e61a42b703832f86616c
    "1-0xab5955eb671d150527f8e61a42b703832f86616c": "Deposits are restricted to allowlisted participants",
    # Flowdesk AUSD Equity Strategy, since renamed to RWA Strategy.
    # https://docs.usd.ai/depositor/faq/usdai-and-susdai-101
    "1-0x32401b9fb79065bc15949de0bd43927492f02f0c": "68% lent against sUSDai, which has a 30-day redemption queue",
    # kpk USDC Yield V2. https://cryptonews.net/news/defi/33922975/
    "1-0xd5cce260e7a755ddf0fb9cdf06443d593aaeaa13": "24% lent against USD3, whose instant redemptions ended in December, and 6% withdrawable",
    # Steakhouse Confidential Prime USDC.
    # https://www.zama.org/post/earn-rewards-by-supplying-to-the-steakhouse-confidential-prime-usdc-v2-vault-on-morpho
    "1-0xbeef00a59b577423653a1526c7009bde103f542b": "Return includes a deposit promotion that ended on 15 September, and deposits are gated",
    # sky.money USDC Risk Capital and USDS Risk Capital.
    # https://bitquery.io/investigations/sky-stusds-rune-eth-loan
    # https://cryptoticker.io/en/stusds-withdrawals-frozen-sky-usds/
    "1-0x56bfa6f53669b836d1e0dfa5e99706b12c373ecf": "Lends only against stUSDS, whose withdrawals froze in November",
    "1-0xf42bca228d9bd3e2f8ee65fec3d21de1063882d4": "Lends only against stUSDS, whose withdrawals froze in November",
    # Re Ecosystem Vault. https://cryptonews.net/news/defi/33930881/
    "1-0xd1e9242e075db4bdd3f3c721d7d5fd4180a94a7e": "Lends only against reUSD, whose redemptions were strained in December",
    # ALPHA USDC Core, since renamed to Hawkwood.
    # https://etherscan.io/address/0xBe02E11FCa87e089C545B1A22467419828925fD0
    "1-0xb0f05e4de970a1aaf77f8c2f823953a367504ba9": "Not listed by Morpho, with 78% lent against secUSD, which has no DEX market",
    # Felix USDe. https://app.morpho.org/hyperevm/vault/0x835febf893c6dddee5cf762b0f8e31c5b06938ab
    "999-0x835febf893c6dddee5cf762b0f8e31c5b06938ab": "Not listed by Morpho",
    # Clearstar USDC Core. https://cryptonews.net/news/defi/33930881/
    "1-0x69a238ae7ebeb3c53ff3b544e48b96a2142fc284": "13% lent against reUSD, whose redemptions were strained in December",
    # Hyperithm USDC Degen, two deployments. See review_needed in eth_defi/vault/flag.py.
    "1-0x777791c4d6dc2ce140d00d2828a7c93503c67777": "Marked for review: lends only against the curator's own mHYPER fund token",
    "1-0x093272c07700d3ca5301c3bf9b3a392624179e2f": "No liquidity for ordinary withdrawals",
    # 3Jane Ecosystem Vault. https://cryptonews.net/news/defi/33922975/
    "1-0xe05fadf242331808f504661bea65972594869826": "Lends only against USD3, whose instant redemptions ended in December",
    # infiniFi x Steakhouse USDC. https://curation.yearn.fi/report/infinifi/
    "1-0xbeeff75262b2ec16a3c62a807f02ee7627654931": "Lends only against infiniFi tokens, which have almost no market liquidity",
    # Felix USDC (Frontier). https://app.morpho.org/hyperevm/vault/0x808f72b6ff632fba005c88b49c2a76ab01cab545
    "999-0x808f72b6ff632fba005c88b49c2a76ab01cab545": "Not listed by Morpho",
    # Edge UltraYield USDC. See review_needed in eth_defi/vault/flag.py.
    "8453-0x5435bc53f2c61298167cdb11cdf0db2bfa259ca0": "Marked for review: 67% lent against uniBTC, which has no DEX market on Base",
    # Flowmark fGenesis. https://app.morpho.org/ethereum/vault/0xfa5367bf43b9fc2a9764ed946b29f6e6150f6439
    "1-0xfa5367bf43b9fc2a9764ed946b29f6e6150f6439": "5% withdrawable",
    # Yearn OG USDC, two deployments. https://curation.yearn.fi/report/infinifi/
    "1-0xf9bddd4a9b3a45f980e11fdde96e16364ddbec49": "52% lent against infiniFi tokens, which have almost no market liquidity",
    "1-0xb885f6d448da7e2c642ec31190b629e40e87b069": "38% lent against infiniFi tokens, which have almost no market liquidity",
    # Gauntlet USDC RWA. https://cryptonews.net/news/defi/33930881/
    "1-0xa8875aaebc4f830524e35d57f9772ffacbdd6c45": "23% lent against reUSD, whose redemptions were strained in December",
}

# Investability review of the Euler vaults ranked above the last published place,
# made on 30 and 31 December 2026 with the collateral and exit rules in
# .claude/skills/monthly-vault-report/x-chain-rankings-template.md. Euler pools
# list every asset they accept, so the shares below come from the collateral that
# current borrowers posted, read with accountLiquidityFull(). Loan-to-value is the
# liquidation LTV divided by the borrower's health.
#
# Three accepted vaults lend against tokens with little or no market on their
# chain. Each token pays out through redemption or a market elsewhere:
# - InfiniFi Markets: liUSD-4w, loan at 59% of collateral value. In 150 days, 229
#   unlocks paid about $14M, and the three largest converted to USDC one for one.
#   https://etherscan.io/address/0x7092A43aE5407666C78dBEA657a1891f42b3dFcc
# - Clearstar Reactor: FXRP, loan at 54%. It is priced at the XRP market price,
#   redeems for XRP on Flare and has a $1.8M pool on Ethereum.
#   https://dev.flare.network/fassets/overview
# - Valos vUSD/AUSD Market: vUSD, largest loans at 57% and 77%. All five redemption
#   requests, about $15M, were paid in 1 to 23 days.
#   https://monadscan.com/address/0x8d3F9f9Eb2f5E8B48EFBB4074440D1E2A34Bc365
EULER_ACCEPTED_WARNINGS = {
    # Clearstar Prime. https://hyperevmscan.io/address/0xc200aab602cd7046389b5c8fb088884323f8dd0f
    "999-0xc200aab602cd7046389b5c8fb088884323f8dd0f": "44% of the vault was withdrawn in 30 days, and the main loan is at 49% of its HYPE collateral",
    # Valos vUSD/AUSD Market. https://monadscan.com/address/0x9e3500649e16ebe295277ec030e42fabacfa870e
    "143-0x9e3500649e16ebe295277ec030e42fabacfa870e": "$3.8M, as much as the vault holds, was withdrawn in 30 days",
    # K3 Capital USDai Market, USDai. https://plasmascan.to/address/0xaadea03f6d6f198bdc9229bd8113aced19031773
    "9745-0xaadea03f6d6f198bdc9229bd8113aced19031773": "15% withdrawable, with 91% of loans backed by USDT0",
    # K3 Capital RLUSD, RLUSD. https://etherscan.io/address/0xaf5372792a29dc6b296d6ffd4aa3386aff8f9bb2
    "1-0xaf5372792a29dc6b296d6ffd4aa3386aff8f9bb2": "70% of the vault was withdrawn in 30 days, and loans are backed by USDC",
}

EULER_EXCLUDED_VAULTS = {
    # YieldNest Max Vaults. See review_needed in eth_defi/vault/flag.py.
    "1-0x7fab04ff2717d9a6b71a51c56c29697179597d40": "No redeemable liquidity, and no return since September",
    # Clearstar Yield. https://hyperevmscan.io/address/0xf9bb65e113418292d1a3555515fbd64637a0be18
    "999-0xf9bb65e113418292d1a3555515fbd64637a0be18": "No loans outstanding, so depositors can leave but earn almost nothing",
    # HypurrFi Earn USDC. https://hyperevmscan.io/address/0xf868a2b30854fe13e26f7ab7a92609ccb6b9c0e1
    "999-0xf868a2b30854fe13e26f7ab7a92609ccb6b9c0e1": "Allocates only to Clearstar Yield, which has no loans outstanding",
    # Yuzu Money Cluster. https://app.euler.finance/vault/0x9d86b4fc23d8438fc4aba58642dc35d5f64fe941?network=plasma
    "9745-0x9d86b4fc23d8438fc4aba58642dc35d5f64fe941": "95% of loans are one loan at 86% of the value of syzUSD, which has no DEX market",
    # K3 Capital USDai Cluster. https://docs.usd.ai/depositor/faq/usdai-and-susdai-101
    "42161-0x6afb8d3f6d4a34e9cb2f217317f4dc8e05aa673b": "Loans average 79% of the value of sUSDai, which has 30-day redemption rounds and little trading",
    # AlphaGrowth Mainnet RWA. https://cryptonews.net/news/defi/33930881/
    "1-0x2a356443fee07703266066c6bb1b11b82d8246ad": "About 45% lent against reUSDe, whose issuer's redemptions were strained in December",
    # RockawayX PT Yield. See review_needed in eth_defi/vault/flag.py.
    "56-0xb5a30e1fa2cf3c8dea882124b3ab5a47a27c5dd2": "Marked for review: a Lista vault mislabelled as Euler",
    # Lista USDT Vault. https://bscscan.com/address/0x6d6783c146f2b0b2774c1725297f1845dc502525
    "56-0x6d6783c146f2b0b2774c1725297f1845dc502525": "A Lista vault mislabelled as Euler",
}

# Investability review of the BNB Chain vaults ranked above the last published
# place, made on 30 December 2026 with the check-top-list-vaults skill.
BNB_EXCLUDED_VAULTS = {
    # RockawayX PT Yield. See review_needed in eth_defi/vault/flag.py.
    "56-0xb5a30e1fa2cf3c8dea882124b3ab5a47a27c5dd2": "Marked for review, and no return since October",
    # kUSDT. https://bscscan.com/address/0x1c3f35f7883fc4ea8c4bca1507144dc6087ad0fb
    # collateralizationP() returned 97.75%. Withdraw events cover 30 days.
    "56-0x1c3f35f7883fc4ea8c4bca1507144dc6087ad0fb": "Reports 98% collateralisation, with about $600 withdrawn in 30 days from a $327k vault",
}

# These vaults lend through Lista's Moolah contract, returned by their MOOLAH() or
# MORPHO() getter, but the scanner classifies them as Euler Earn.
# https://bscscan.com/address/0x8F73b65B4caAf64FBA2aF91cC5D4a2A1318E5D8C
BNB_PROTOCOL_CORRECTIONS = {
    # Lista USDT Vault
    "56-0x6d6783c146f2b0b2774c1725297f1845dc502525": ("lista-dao", "Lista DAO"),
    # Pangolins USDT Vault
    "56-0xeb4f6ffb1038e1cca701e7d53083b37ec5b6ba33": ("lista-dao", "Lista DAO"),
}

# Rules of the editions published before the current RankingEdition defaults
PUBLISHED_RULES = {"min_tvl": 100_000, "min_opening_tvl": None, "screen_exit_liquidity": True, "hide_private": False}

EDITIONS = {
    "bnb": RankingEdition(
        "BNB Chain",
        "bnb-vault-returns-2026",
        chain_id=56,
        excluded_vaults=BNB_EXCLUDED_VAULTS,
        protocol_corrections=BNB_PROTOCOL_CORRECTIONS,
        screen_exit_liquidity=True,
    ),
    "euler": RankingEdition(
        "Euler",
        "euler-vault-returns-2026",
        protocol_slug="euler",
        # Clearstar Earn USDC allocates only to Clearstar Reactor. Keep the pool that makes the loans.
        duplicate_listings={"143-0xe1bca19baa63894d374578320551633320436523": "143-0x1905eddf5943ef6c92ccf1469bd40fc2cb4a77b0"},
        excluded_vaults=EULER_EXCLUDED_VAULTS,
        accepted_warnings=EULER_ACCEPTED_WARNINGS,
        screen_exit_liquidity=True,
    ),
    "hyperevm": RankingEdition("HyperEVM", "hyperevm-vault-returns-2026", chain_id=HYPEREVM_CHAIN_ID, **PUBLISHED_RULES),
    "base": RankingEdition(
        "Base",
        "base-vault-returns-2026",
        chain_id=8453,
        duplicate_listings={
            # SPXA and deSPXA, whose value follows SPXA, track the same S&P 500 fund.
            # Keep deSPXA, which has the longer observed price history.
            "8453-0x99e9092bae6d4394e54034ecb1e45441678323b9": "8453-0x2da40f061536c2f3a8f95f23a5f4c133d07d393a",
            # The wrapper holds shares of the senior tranche. Keep the tranche itself.
            "8453-0xbc10718571fcb3c3f67800e7c0887e450d2ff398": "8453-0xefe32813dba3a783059d50e5358b9e3661218dad",
        },
        **PUBLISHED_RULES,
    ),
    # Bitcoin Dollar USDC held about $400 on its first day, when its share price
    # swung by over 10% within hours. Counting from launch would show a 21% return.
    "ipor": RankingEdition("IPOR", "ipor-vault-returns-2026", protocol_slug="ipor-fusion"),
    # Lagoon redemptions are queued and settled by the manager. Review actual
    # settlements and the evidence for reported holdings before publishing.
    "lagoon": RankingEdition(
        "Lagoon",
        "lagoon-vault-returns-2026",
        protocol_slug="lagoon-finance",
        excluded_vaults={
            # https://app.lagoon.finance/vault/42161/0x307139c61d3f884def18c8dc1676eb88e1ed7839
            "42161-0x307139c61d3f884def18c8dc1676eb88e1ed7839": "USDC Yield has no identified operator or verified backing for its reported $368k, and settled only $3,390 in redemptions through year-end",
        },
        # https://app.lagoon.finance/vault/42161/0x018282d5b510f00dcacb8f4a81c3901d2fc9da51
        name_corrections={"42161-0x018282d5b510f00dcacb8f4a81c3901d2fc9da51": "DACM LIT Strategy"},
    ),
    # Lighter is one exchange, so there is no chain to name in the post. Operators
    # take their fee when a depositor withdraws, which share prices do not show.
    # https://docs.lighter.xyz/trading/public-pools
    # The Robinhood Chain LLP is left out as private: its public deposits are closed.
    "lighter": RankingEdition(
        "Lighter",
        "lighter-vault-returns-2026",
        chain_id=LIGHTER_CHAIN_ID,
        protocol_slug="lighter",
        excluded_vaults={
            # BTC vs ALTS and NEWS/DIPS. https://app.lighter.xyz/public-pools/281474976656586
            "9998-lighter-pool-281474976656586": "Stopped trading: share price unchanged since 14 April, no open positions on 2 January 2027, and the operator holds 99.6% of the pool",
        },
        # https://app.lighter.xyz/public-pools/281474976710654
        name_corrections={"9998-lighter-pool-281474976710654": "Lighter Liquidity Provider (LLP)"},
        # Few Lighter pools are large, so this edition accepts smaller ones. Returns
        # count from $5k, the usual export minimum, because Steady Wealth Builder
        # traded for months before it reached $10k.
        min_tvl=10_000,
        min_opening_tvl=5_000,
        deduct_performance_fee=True,
    ),
    "morpho": RankingEdition("Morpho", "morpho-vault-returns-2026", protocol_slug="morpho", excluded_vaults=MORPHO_EXCLUDED_VAULTS, **PUBLISHED_RULES),
}

# Handles verified for the published editions. New curators or protocols use their names.
X_HANDLES = {
    "alphagrowth": "@alphagrowth1",
    "arcadia-finance": "@ArcadiaFi",
    "btcd-labs": "@BTCDOfficial",
    "centrifuge": "@centrifuge",
    "clearstar-labs": "@ClearstarLabs",
    "d2-finance": "@D2_Finance",
    "dacm": "@digiassetfund",
    "decentralized-usd": "@usddio",
    "detrade": "@DeTradeFund",
    # The pool description at https://app.lighter.xyz/public-pools/281474976688087 links to this account
    "edge-and-hedge": "@blothecap",
    "enzyme": "@enzymefinance",
    "euler": "@eulerfinance",
    "everything": "@every_thing",
    "felix": "@felixprotocol",
    "fluid": "@0xfluid",
    "gains-network": "@gains_trade",
    "gami": "@GamiLabs",
    "gauntlet": "@gauntlet_xyz",
    "harvest": "@harvest_finance",
    "hyperithm": "@hyperithm",
    "hypurrfi": "@HypurrFi",
    # https://docs.infinifi.xyz links to this account
    "infinifi": "@infinifi",
    "ipor": "@ipor_io",
    # Anemoy manages the funds, with Janus Henderson as sub-investment manager.
    "janus-henderson-anemoy": "@anemoycapital",
    # K3 Capital links to this account from https://k3.capital
    "k3-capital": "@k3_capital",
    "keyrock": "@keyrock",
    "kiln": "@Kiln_finance",
    "lagoon-finance": "@lagoon_finance",
    "lighter": "@Lighter_xyz",
    "lista-dao": "@lista_dao",
    "morpho": "@Morpho",
    "reservoir": "@reservoir_xyz",
    "rho-labs": "@Rho_Labs",
    "rockawayx": "@RockawayX",
    "steakhouse-financial": "@SteakhouseFi",
    # https://docs.syntropia.ai links to this account
    "syntropia": "@syntropia_ai",
    # TAU Labs operates through 628 Labs, https://www.628labs.xyz
    "tau": "@628Labs",
    "trust-wallet": "@TrustWallet",
    # https://valos.io links to this account
    "valos": "@Valos_io",
    "veranta": "@verantaxyz",
}

# Managers missing from the snapshot, by vault slug.
# https://app.rwa.xyz/assets/OALS2T names Opal Capital as the OpalAccess manager.
CURATOR_FALLBACKS = {"opalaccess-liquidstone-2": "Opal Capital"}

# Short descriptions for the post, which take precedence over the snapshot. The
# 24 December export lacks one for every vault here except Bitcoin Dollar USDC,
# whose text omits the borrowing described at
# https://docs.btcd.fi/opportunities/usd-growth. Felix
# describes its lending markets at https://forum.morpho.org/t/introducing-felix-vaults/2047.
# The HypurrFi and Clearstar allocations are documented in eth_defi/vault/flag.py
# and the Clearstar Yield snapshot description. The Base entries come from the
# AlphaGrowth market description in the snapshot, https://app.rwa.xyz/assets/OALS2T
# and https://docs.gains.trade/liquidity-farming-pools/gtoken-vaults. The Morpho
# entries summarise each vault's collateral on 29 December in the Morpho app. The
# IPOR, Euler and BNB Chain entries summarise onchain allocations on 30 December.
# The Lagoon entries shorten the strategies listed at https://app.lagoon.finance, and
# the Syntropia ones follow its risk tranches at https://docs.syntropia.ai/risk.
# The Lighter entries shorten the operators' pool descriptions and add the largest
# fall in share price in 2026. NK pool has no operator description, so its entry follows
# the positions in docs/protocol-research/lighter-public-pool-census.md. https://docs.lighter.xyz/about-lighter/lit-utility
# sets the staking rule for LLP.
X_DESCRIPTIONS = {
    # Steakhouse High Yield Instant on Base has its address as the slug
    "0xbeeff7ae5e00aae3db302e4b0d8c883810a58100": "USDC lending against a wide range of collateral, including cbBTC and tokenised credit.",
    "1212-stable": "Stablecoin liquidity provision, lending, arbitrage and tokenised assets.",
    "alphagrowth-base-2": "USDC lending against bitcoin, ether and AERO.",
    "alphagrowth-base-ai-6": "USDC lending market for VVV, VIRTUAL, ZRO, AERO and WETH.",
    "autopilot-usdc-base": "USDC lending spread automatically across yield strategies on Base.",
    "bitcoin-dollar-usdc": "Leveraged position in sBTCD, a yield-bearing token backed by bitcoin and dollars, with bitcoin borrowed to offset its price moves.",
    "clearstar-prime-4": "USDC lending against HYPE.",
    "clearstar-reactor": "USDC lending against FXRP, a token backed by XRP.",
    "clearstar-yield-6": "Lending in isolated markets for HYPE-related assets.",
    "deltausd-hyperliquid-usdn-funding-arb": "Funding-rate arbitrage between perpetuals on SMARDEX and Hyperliquid.",
    "edge-hedge-l-s-factors": "Delta-neutral long-short portfolio at around 3x leverage. Down 26% between June and September.",
    "felix-usdc": "USDC lending against kHYPE, a liquid staking token for HYPE.",
    "felix-usdc-frontier": "USDC lending in Frontier markets on Morpho.",
    "felix-usde": "USDe lending against established crypto collateral.",
    "felix-usdt0": "USDT0 lending in established markets with liquid collateral.",
    "felix-usdt0-frontier": "USDT0 lending against newer or more volatile collateral, with tighter risk limits.",
    "flexible-pool": "Leveraged trading of major coins against altcoins, plus news trades and dip buying. Down 69% between October and November.",
    "fluid-tether-usd-3": "USDT lending on Fluid, with interest paid by borrowers.",
    "fluid-usd-coin-6": "USDC lending on Fluid, with interest paid by borrowers.",
    "gami-d1": "Stake DAO stablecoin liquidity and Gami USDC exposure for the NVST community.",
    "gami-usdc": "USDC lending, fixed-rate positions, yield-bearing stablecoins and tokenised assets.",
    "gauntlet-usdc-2": "USDC lending against kHYPE, a liquid staking token for HYPE, and bitcoin.",
    "gauntlet-usdc-frontier-4": "USDC lending against more volatile collateral, mainly cbXRP and cbBTC.",
    "gtrade-gains-network-usdc-3": "USDC liquidity backing leveraged trades, with income from trading fees and losses when traders profit.",
    "huma-usdc-main-2": "USDC lending against PST, Huma's payment financing token.",
    "hyperithm-mhyper-looping": "Leveraged position in mHYPER, a tokenised fund run by the same manager, with USDC borrowed on Morpho.",
    "hypurrfi-earn-usdc": "USDC lending through Euler Earn, with allocation to Clearstar Yield.",
    "infinifi-markets": "USDC lending, mainly against infiniFi's own four-week locked token.",
    "ipor-usdc-ethereum-optimizer": "USDC lending against bitcoin on Morpho.",
    "ipor-usdc-lending-optimizer-base": "USDC lending against bitcoin and ether on Morpho.",
    "ipor-usdc-prime": "USDC lending on Aave.",
    "k3-capital-asterliquid": "USDT lending against ASTER, the token of the Aster exchange.",
    "k3-capital-prime-market-3": "USDC lending, mainly against staked ether, ether and bitcoin.",
    "k3-capital-prime-market-4": "USDT lending, mainly against USDC and tokenised gold.",
    "k3-capital-pyusd": "PYUSD lending, mainly against sUSDe and USDC.",
    "k3-capital-pyusd-3": "USDC lending, mainly against sUSDe and PYUSD.",
    "k3-capital-rlusd-2": "USDC lending against syrupUSDC, sUSDe and RLUSD.",
    "k3-capital-usdai-market-2": "USDai lending, mainly against USDT0.",
    "keyrock-usdc-2": "USDC lending against cbBTC and tokenised credit funds.",
    "lighter-ethereum-liquidity-provider-llp": "Market making and liquidations for the exchange. Deposits require staked LIT.",
    "lista-usdt-vault": "USDT lending, mainly against staked BNB and bitcoin.",
    "nk-pool": "Directional trading in a few perpetual futures, mostly long. Down 43% between September and November.",
    "opalaccess-liquidstone-2": "Private credit in Brazilian credit card receivables, combined with market-neutral basis trading.",
    "pangolins-usdt-vault": "USDT lending against bitcoin.",
    "reservoir-srusd-looping-ethereum": "Leveraged position in wsrUSD, a yield-bearing dollar token from Reservoir, with USDC borrowed on Morpho.",
    "rho-x-liquidity-provider": "Market making on Rho, with income from trading fees and spreads.",
    "sandbox": "USDC in LLP, the liquidity vault behind the Lighter perpetuals exchange.",
    "savings-usdd-4": "Savings vault that pays interest on USDD, a dollar stablecoin.",
    "steady-wealth-builder": "Long-only grid trading that buys more as prices fall, at up to 1.24x leverage. Down 12% on 20 November.",
    "syntropia-boosted": "Leveraged, highest-risk share of Syntropia's market-neutral portfolio.",
    "syntropia-usdc": "Lower-yield share of the same Syntropia portfolio, partly lent to its leveraged vault.",
    "syntropia-usdc-core": "Unleveraged share of the same Syntropia portfolio.",
    "tau-infinifi-pointsmax-2": "Holds siUSD, the yield-bearing dollar token from infiniFi.",
    "tau-yield-bond-etf-3": "USDC yield strategy, with almost all funds now waiting in a redemption queue.",
    "trust-wallet-venus-usdc": "USDC lending on Venus.",
    "trust-wallet-venus-usdt": "USDT lending on Venus.",
    "valos-vusd-ausd-market": "AUSD lending against vUSD, a share in Valos's own private credit fund.",
}


def make_display_names(leaders: pd.DataFrame) -> pd.Series:
    """Tell vaults with the same name apart.

    :param leaders: Ranked metrics with ``name``, ``denomination`` and ``address`` (str) columns.
    :return: Names (str) with the same index. Repeated names get their deposit token
        in brackets, or the start of the contract address if the token is also the same.
    """
    repeated = leaders["name"].duplicated(keep=False)
    same_token = leaders.duplicated(["name", "denomination"], keep=False)
    suffix = leaders["denomination"].where(~same_token, leaders["address"].str[:6])
    return leaders["name"].where(~repeated, leaders["name"] + " (" + suffix + ")")


def build_x_post(leaders: pd.DataFrame, edition: RankingEdition) -> str:
    """Write ranked vaults with their short descriptions for editorial review.

    :param leaders: Vault metrics in ranking order, with unrounded annualised returns.
    :param edition: Ranking being published.
    :return: X draft with one description below each entry where available.
    """
    scope = "Stablecoin vaults"
    if edition.protocol_slug and edition.chain_id is None:
        scope += " across all chains, screened for exit liquidity and" if edition.screen_exit_liquidity else " across all chains,"
    paragraphs = [
        f"BEST VAULTS ON {edition.name.upper()} 2026",
        f"{scope} ranked by annualised return{' after operator fees' if edition.deduct_performance_fee else ''}, with at least ${edition.min_tvl / 1000:.0f}k TVL and 180 days of observed price history.",
    ]
    rank_emojis = ("🥇", "🥈", "🥉", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣")
    names = make_display_names(leaders)
    for rank, (vault_id, row) in enumerate(leaders.iterrows(), start=1):
        prefix = rank_emojis[rank - 1]
        name = names.loc[vault_id]
        curator = X_HANDLES.get(row.get("curator_slug"), row.get("curator_name"))
        if not isinstance(curator, str):
            curator = CURATOR_FALLBACKS.get(row.get("vault_slug"))
        protocol = X_HANDLES.get(row.get("protocol_slug"), row["protocol"])
        attribution = f"by {curator} on {protocol}" if isinstance(curator, str) and curator and curator != protocol else f"by {protocol}"
        if edition.protocol_slug and edition.chain_id is not None:
            # The heading names both the protocol and its only chain. Do not credit the protocol with a pool run by an unknown operator.
            attribution = f"by {curator}" if isinstance(curator, str) else ""
        elif edition.protocol_slug:
            # The heading names the protocol, so tell the reader which chain the vault is on.
            attribution = f"by {curator if isinstance(curator, str) else protocol} on {X_CHAIN_NAMES.get(row['chain_id'], row['chain'])}"
        entry = " ".join(filter(None, (prefix, name, attribution, f"{row['annualised_return_pct']:+.1f}%")))
        description = X_DESCRIPTIONS.get(row.get("vault_slug"), row.get("short_description"))
        if isinstance(description, str) and description.strip():
            entry += "\n" + " ".join(description.split())
        paragraphs.append(entry)
    paragraphs.append("👇 More 2026 top vaults in the thread below.")
    return "\n\n".join(paragraphs) + "\n"


def drop_launch_prices(prices: pd.DataFrame, prices_path: Path, min_tvl: float) -> pd.DataFrame:
    """Drop each vault's observations before its TVL first reaches a minimum.

    A vault holding a few hundred dollars can report large share-price swings
    that no meaningful deposit earned. Later falls below the minimum are kept.

    :param prices: Share prices with ``id`` (str) and ``timestamp`` (naive UTC) columns, in time order.
    :param prices_path: Cleaned hourly price Parquet with a ``total_assets`` column in US dollar stablecoins.
    :param min_tvl: TVL in US dollars at which a vault's history starts.
    :return: Remaining rows of ``prices``. Vaults that never reach the minimum are absent.
    """
    expression = pc.field("id").isin(prices["id"].unique().tolist()) & (pc.field("timestamp") >= pd.Timestamp(START_AT))
    # Ignore the stored pandas metadata, which would make timestamp the index
    assets = pq.read_table(prices_path, columns=["id", "timestamp", "total_assets"], filters=expression).to_pandas(ignore_metadata=True)
    funded = assets.loc[assets["total_assets"].ge(min_tvl)].groupby("id")["timestamp"].min()
    # Comparison with a missing start is false, which drops vaults that never reach the minimum.
    return prices.loc[prices["timestamp"].ge(prices["id"].map(funded))]


def deduct_performance_fees(prices: pd.DataFrame, fees: pd.Series) -> pd.DataFrame:
    """Turn share prices into the value of a deposit made at each vault's first price, after the performance fee.

    The fee applies to the gain since the deposit, as if the depositor withdrew at that observation.

    :param prices: Share prices with ``id`` (str) and ``share_price`` columns, in time order.
    :param fees: Performance fee as a fraction of profit, by vault ID.
    :return: The same rows, with ``share_price`` starting at 1 for each vault.
    :raise ValueError: If a vault's fee is unknown.
    """
    fee = prices["id"].map(fees)
    if fee.isna().any():
        message = f"Unknown performance fee: {sorted(prices.loc[fee.isna(), 'id'].unique())}"
        raise ValueError(message)
    gain = prices["share_price"] / prices.groupby("id")["share_price"].transform("first") - 1
    return prices.assign(share_price=1 + gain.where(gain.le(0), gain * (1 - fee)))


def rank_vaults(vaults: pd.DataFrame, prices_path: Path, end_at: pd.Timestamp, edition: RankingEdition) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Rank eligible vaults by calendar-year CAGR.

    Closed deposit or redemption windows do not disqualify a vault from this
    historical comparison. The standard withdrawal capacity warning still applies,
    unless the edition does not screen for exit liquidity or the review accepted
    the vault in :py:attr:`RankingEdition.accepted_warnings`.
    A duplicate listing is dropped only when the listing it repeats also qualifies.
    Vaults that failed the investability review are dropped and logged.

    :param vaults: Prepared vault metrics for the edition, indexed by chain-qualified ID.
    :param prices_path: Cleaned hourly share-price Parquet.
    :param end_at: Latest observation of the edition in the 2026 snapshot, in UTC.
    :param edition: Ranking being published, with its duplicate listings.
    :return: Ranked metrics with first and last observations and percentage
        returns, followed by the usable hourly prices for drawing curves.
    """
    eligible = filter_eligible_vaults(vaults, end_at, CRITERIA)
    if edition.hide_private:
        private = eligible["deposit_permission"].eq("whitelisted")
        logger.info("Left out private vaults: %s", ", ".join(eligible.loc[private, "name"]))
        eligible = eligible.loc[~private]
    comparable = eligible.loc[eligible["protocol_identified"]]
    if edition.screen_exit_liquidity:
        unwarned = select_comparable_vaults(eligible).index
        comparable = comparable.loc[comparable.index.isin(unwarned) | comparable.index.isin(edition.accepted_warnings)]
    eligible = exclude_chart_risks(exclude_amm_pools(comparable, CRITERIA), CRITERIA)
    stablecoin = eligible["denomination"].map(lambda symbol: isinstance(symbol, str) and is_stablecoin_like(symbol))
    eligible = eligible.loc[stablecoin & eligible["current_nav"].ge(edition.min_tvl)]
    if eligible.empty:
        message = f"No {edition.name} vaults meet the 2026 snapshot eligibility criteria"
        raise ValueError(message)

    prices = read_vault_share_prices(prices_path, eligible.index.tolist(), START_AT)
    valid = np.isfinite(prices["share_price"]) & prices["share_price"].gt(0) & prices["timestamp"].le(end_at) & prices["timestamp"].lt(STOP_AT)
    prices = prices.loc[valid].sort_values("timestamp", kind="stable")
    if edition.min_opening_tvl is not None:
        prices = drop_launch_prices(prices, prices_path, edition.min_opening_tvl)
    if edition.deduct_performance_fee:
        prices = deduct_performance_fees(prices, eligible["perf_fee"])
    observations = prices.groupby("id").agg(
        first_observation_utc=("timestamp", "first"),
        last_observation_utc=("timestamp", "last"),
        opening_price=("share_price", "first"),
        closing_price=("share_price", "last"),
    )
    span = observations["last_observation_utc"] - observations["first_observation_utc"]
    fresh = observations["last_observation_utc"].ge(end_at - CRITERIA.max_data_age)
    observations = observations.loc[span.ge(ANNUAL_MIN_HISTORY) & fresh].copy()
    years = span.loc[observations.index] / pd.Timedelta(days=365.25)
    growth = observations["closing_price"] / observations["opening_price"]
    observations["cumulative_return_pct"] = growth.sub(1).mul(100)
    observations["annualised_return_pct"] = growth.pow(1 / years).sub(1).mul(100)

    ranked = eligible.join(observations, how="inner").sort_values(["annualised_return_pct", "current_nav", "id"], ascending=[False, False, True])
    redundant = [duplicate for duplicate, kept in edition.duplicate_listings.items() if duplicate in ranked.index and kept in ranked.index]
    ranked = ranked.drop(index=redundant)
    for vault_id, reason in edition.excluded_vaults.items():
        if vault_id in ranked.index:
            logger.info("Excluded %s, %.1f%%: %s", ranked.loc[vault_id, "name"], ranked.loc[vault_id, "annualised_return_pct"], reason)
    return ranked.drop(index=list(edition.excluded_vaults), errors="ignore"), prices


def render_chain_logo(chain: str, logo_dir: Path) -> Path | None:
    """Convert the website's SVG chain logo to the PNG that the chart heading needs.

    :param chain: Chain name from the vault metadata.
    :param logo_dir: Logo cache, where the PNG is written.
    :return: PNG path, or ``None`` if the website has no logo for the chain.
    """
    uri = fetch_chain_logo_uri(chain, logo_dir)
    if uri is None:
        return None
    path = logo_dir / f"heading-{chain.lower().replace(' ', '-')}.png"
    cairosvg.svg2png(url=uri, write_to=str(path), output_height=256)
    return path


def render_chart(leaders: pd.DataFrame, prices: pd.DataFrame, end_at: pd.Timestamp, cache_dir: Path, path: Path, edition: RankingEdition) -> None:
    """Render the cumulative returns of the ranked vaults and Treasury bills.

    :param leaders: Ranked vault metrics in display order.
    :param prices: Usable hourly prices in long format.
    :param end_at: Snapshot cutoff in UTC.
    :param cache_dir: Cache for Treasury yields and logos.
    :param path: Output PNG, overwritten by the branded panel.
    :param edition: Ranking being published.
    :raise ValueError: If Treasury yields do not cover the report window.
    """
    daily = calculate_daily_share_prices(prices.loc[prices["id"].isin(leaders.index)], preserve_first_price=True)
    chart_end = end_at.normalize()
    yields = fetch_treasury_bill_yields(cache_dir)
    if yields is None or yields.index.min() > START_AT or yields.loc[:chart_end].index.max() < chart_end - CRITERIA.max_data_age:
        raise ValueError(f"Treasury yields do not cover the ranking window through {chart_end.date()}")
    treasury_bills = calculate_treasury_bill_index(yields, chart_end)

    display_names = make_display_names(leaders)
    # The export calls BNB Chain "Binance", the name of the exchange. Logos are still looked up by the export's name.
    labelled = leaders if edition.chain_id is None else leaders.assign(chain=edition.name)
    source_names = dict(zip(labelled["chain"], leaders["chain"], strict=True))
    series = [
        PerformanceSeries(
            vault_id,
            display_names.loc[vault_id],
            make_vault_properties(row, DARK_THEME, lambda chain: fetch_chain_logo_uri(source_names.get(chain, chain), cache_dir / "logos")),
            (TREASURY_BILL,),
            ranking_cagr=row["annualised_return_pct"] / 100,
        )
        for vault_id, row in labelled.iterrows()
    ]

    with chart_renderer():
        figure = create_performance_figure(
            series,
            daily,
            {TREASURY_BILL: treasury_bills},
            DARK_THEME,
            window=(chart_end - START_AT).to_pytimedelta(),
            # Show the full observed gain for texasHedge as well as its annualised legend value.
            outlier_ratio=float("inf"),
            benchmark_logos={TREASURY_BILL: load_benchmark_logo_uri(TREASURY_BILL)},
            data_end_at=chart_end,
        )
        ticks = pd.date_range(START_AT, chart_end, freq="2MS").union([chart_end])
        figure.update_xaxes(tickvals=ticks, tickformat="%b %Y", tickfont_size=19)
        render_figure_png(figure, path, scale=CHART_SCALE)
    title_logo = load_protocol_logo_path(edition.protocol_slug, DARK_THEME) if edition.protocol_slug else render_chain_logo(leaders["chain"].iloc[0], cache_dir / "logos")
    compose_chart_panel(
        path,
        DARK_THEME,
        f"{edition.name} vaults with the highest returns (2026)",
        f"Stablecoin vaults by CAGR · ${edition.min_tvl / 1000:.0f}k+ TVL · At least 180 days of history" + (" · Screened for exit liquidity" if edition.excluded_vaults and edition.screen_exit_liquidity else "") + (" · After operator fees" if edition.deduct_performance_fee else ""),
        "",
        "tradingstrategy.ai/vaults",
        path,
        scale=CHART_SCALE,
        title_logo=title_logo,
    )


def main() -> None:
    """Read the explicit snapshot and write the chart, CSV and X draft."""
    setup_console_logging("info")
    key = os.environ["EDITION"]
    if key not in EDITIONS:
        message = f"EDITION must be one of {sorted(EDITIONS)}, got {key}"
        raise ValueError(message)
    edition = EDITIONS[key]
    cache_dir = Path(os.environ.get("CACHE_DIR", "~/.cache/tradingstrategy/vault-report")).expanduser()
    output_dir = Path(os.environ["OUTPUT_DIR"]).expanduser()
    data = load_vault_report_data(Path(os.environ["TOP_VAULTS_JSON"]).expanduser(), Path(os.environ["VAULT_PRICES_PARQUET"]).expanduser())
    vaults = data.vaults_df
    if edition.chain_id is not None:
        vaults = vaults.loc[vaults["chain_id"].eq(edition.chain_id)]
    if edition.protocol_slug is not None:
        vaults = vaults.loc[vaults["protocol_slug"].eq(edition.protocol_slug)]
    vaults = vaults.copy()
    for vault_id, (slug, name) in edition.protocol_corrections.items():
        vaults.loc[vaults.index == vault_id, ["protocol_slug", "protocol", "protocol_label"]] = [slug, name, name]
    vaults["name"] = pd.Series(edition.name_corrections, dtype=object).reindex(vaults.index).fillna(vaults["name"])
    latest_observation = vaults["end_date"].max()
    if pd.isna(latest_observation) or latest_observation <= START_AT:
        message = f"Expected a {edition.name} snapshot with observations after the start of 2026"
        raise ValueError(message)
    end_at = min(latest_observation, STOP_AT - pd.Timedelta(nanoseconds=1))

    ranked, prices = rank_vaults(vaults, data.prices_path, end_at, edition)
    # A short list must not fill its last places with vaults that lost money.
    leaders = ranked.loc[ranked["annualised_return_pct"].gt(0)].head(CRITERIA.performance_chart_vaults)
    if leaders.empty:
        message = f"No eligible {edition.name} vaults have enough 2026 share-price history"
        raise ValueError(message)
    logger.info("%d vaults qualified through %s UTC", len(ranked), end_at)
    output_dir.mkdir(parents=True, exist_ok=True)
    render_chart(leaders, prices, end_at, cache_dir, output_dir / f"{edition.report_name}.png", edition)

    columns = {
        "name": "name",
        "protocol": "protocol",
        **({"chain": "chain"} if edition.chain_id is None else {}),
        "current_nav": "tvl_usd",
        **({"perf_fee": "performance_fee"} if edition.deduct_performance_fee else {}),
        "first_observation_utc": "first_observation_utc",
        "last_observation_utc": "last_observation_utc",
        "annualised_return_pct": "annualised_return_pct",
        "cumulative_return_pct": "cumulative_return_pct",
        "trading_strategy_link": "vault_url",
        "deposit_closed_reason": "deposit_closed_reason",
        "redemption_closed_reason": "redemption_closed_reason",
    }
    summary = leaders.reindex(columns=list(columns)).rename(columns=columns)
    summary.index = pd.RangeIndex(1, len(summary) + 1, name="rank")
    summary.to_csv(output_dir / f"{edition.report_name}.csv", float_format="%.4f")
    (output_dir / "x-post.txt").write_text(build_x_post(leaders, edition), encoding="utf-8")


if __name__ == "__main__":
    main()
