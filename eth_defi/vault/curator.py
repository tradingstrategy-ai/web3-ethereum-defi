"""Vault curator identification and metadata.

Vault curators are professional risk managers and strategy operators that
brand their vaults by embedding their organisation name in the vault's
token name or display name.  Examples include `Gauntlet`_, `RE7 Labs`_,
`Steakhouse Financial`_, and `MEV Capital`_.

.. _Gauntlet: https://www.gauntlet.xyz
.. _RE7 Labs: https://re7.capital
.. _Steakhouse Financial: https://steakhouse.financial
.. _MEV Capital: https://www.mevcapital.com

This module provides:

- **Curator identification** — given a vault name, detect which curator
  manages it using word-boundary regex matching against known curator
  names loaded from YAML feeder files
- **Protocol-curated detection** — some vaults are operated by the
  protocol itself (Ostium, Gains Network, Hyperliquid HLP, Lighter LLP) rather
  than a third-party curator; these are identified by address lookups
  against known system vault address sets
- **Curator metadata loading** — load curator metadata from the shared
  feeder YAML files in ``eth_defi/data/feeds/curators/``
- **R2 metadata export** — upload per-curator metadata JSON and an
  aggregate index to Cloudflare R2 for frontend consumption

Curator YAML files use the shared feeder schema defined in
:py:mod:`eth_defi.feed.sources`.  Each file lives under
``eth_defi/data/feeds/curators/`` and follows this format::

    feeder-id: gauntlet
    name: Gauntlet
    role: curator
    website: https://www.gauntlet.xyz
    curatorwatch: https://curatorwatch.com/curator/gauntlet
    twitter: gauntlet_xyz
    linkedin: gauntlet-xyz
    rss: https://medium.com/feed/gauntlet-networks
    short_description: Gauntlet is a DeFi risk manager.
    long_description: |
      Gauntlet builds risk management systems for lending markets,
      vaults and other onchain financial applications.
    risk:
      status: unknown
    incidents:
      - date: 2026-08-01
        links:
          - https://example.com/post-mortem
        vault_addresses:
          - 0x1234567890abcdef1234567890abcdef12345678
        protocols:
          - morpho
        title: Example incident
        description: |
          [The post-mortem](https://example.com/post-mortem) describes the
          incident and its effect on the vault.
        incident_kind: minor_loss
        severity: minor_loss

Canonical feeder aliases
~~~~~~~~~~~~~~~~~~~~~~~~

When the same organisation appears as both a curator and a stablecoin
issuer or vault protocol, duplicate feed fetching is avoided by using
``canonical-feeder-id``.  An alias YAML file contains identity and
description metadata, but no feed source fields (twitter, linkedin, rss)::

    feeder-id: ethena
    name: Ethena
    role: curator
    canonical-feeder-id: usde

The priority order determines which role keeps the feed sources:

1. **Stablecoin** — highest priority, always keeps feeds
2. **Protocol** — keeps feeds only when no stablecoin overlap exists
3. **Curator** — lowest priority, defers to stablecoin or protocol

Metadata inheritance happens at export time:
:py:func:`build_curator_metadata_json` resolves the canonical feeder
YAML by role priority and inherits website, twitter, linkedin and rss
from it.

Post resolution happens at consumption time — consumers use
:py:func:`~eth_defi.feed.sources.resolve_feeder_id` to map an alias
feeder_id to the canonical feeder_id, then look up posts under that
canonical feeder's tracked sources.  The ``canonical_feeder_id`` field
is included in the exported :py:class:`CuratorMetadata` JSON so that
frontends can resolve without accessing YAML files.

Identification approach
~~~~~~~~~~~~~~~~~~~~~~~

The curator name is matched against the vault display name using
word-boundary regular expressions (``\\b``).  This avoids false
positives such as bare ``"Gamma"`` matching ``"GammaSwap V1"`` or
``"August"`` matching ``"Prize imToken August Campaign"``.

For curators whose YAML ``name`` field alone is insufficient (e.g.
``"RE7 Labs"`` vaults often appear as just ``"RE7 …"``), additional
short patterns are registered in :py:data:`CURATOR_NAME_PATTERNS`.

Protocol-curated vaults are identified before name matching:

- **Veranta (formerly Avantis)** — the unified avUSDC pool is operated by the protocol
- **Ostium** — vaults are protocol-curated (no external curator)
- **Gains Network** — exact verified deployments are protocol-curated;
  compatible forks can have independent operators, including Nova Markets
- **Frax** — only vaults whose identified protocol is Frax are attributed to
  the Frax Finance curator; holding FRAX or frxUSD is not curator evidence
- **Hyperliquid** — system vaults (HLP parent, HLP children, Liquidator)
  are identified by address against
  :py:data:`eth_defi.hyperliquid.constants.HYPERLIQUID_SYSTEM_VAULT_ADDRESSES`
- **Lighter** — the LLP system pool is identified by address against
  :py:data:`eth_defi.lighter.constants.LIGHTER_SYSTEM_POOL_ADDRESSES`

Usage example::

    from eth_defi.vault.curator import identify_curator, get_curator_name

    slug = identify_curator(
        chain_id=1,
        vault_token_symbol="gtUSDC",
        vault_name="Gauntlet USDC Core",
        vault_address="0x1234…",
        protocol_slug="morpho",
    )
    assert slug == "gauntlet"
    assert get_curator_name(slug) == "Gauntlet"

    # Protocol-curated vault — returns the protocol slug itself
    slug = identify_curator(
        chain_id=999,
        vault_token_symbol="HLP",
        vault_name="Hyperliquid Liquidity Pool",
        vault_address="0xdfc24b077bc1425ad1dea75bcb6f8158e10df303",
        protocol_slug="hyperliquid",
    )
    assert slug == "hyperliquid"
    assert get_curator_name(slug) == "Hyperliquid"
    assert is_protocol_curator(slug)
"""

import json
import logging
import re
from pathlib import Path
from typing import TypedDict

from eth_typing import HexAddress

from eth_defi.derive.v3_constants import DERIVE_V3_CHAIN_ID
from eth_defi.erc_4626.vault_protocol.gains.metadata import lookup_gains_vault_metadata
from eth_defi.erc_4626.vault_protocol.lagoon.constants import KAMUI_LAGOON_VAULTS
from eth_defi.erc_4626.vault_protocol.pear.constants import PEAR_CHAIN_ID, PEAR_CURATORS
from eth_defi.feed.sources import CuratorIncidentKind, CuratorIncidentSeverity, CuratorRiskStatus, load_feeder_metadata, resolve_canonical_feeder_yaml
from eth_defi.grvt.constants import GRVT_SYSTEM_VAULT_ADDRESSES
from eth_defi.hyperliquid.constants import HYPERLIQUID_SYSTEM_VAULT_ADDRESSES
from eth_defi.lighter.constants import LIGHTER_SYSTEM_POOL_ADDRESSES
from eth_defi.research.sparkline import upload_to_r2_compressed
from eth_defi.tokenised_fund.asseto.constants import ASSETO_CURATORS
from eth_defi.tokenised_fund.fdit.constants import FDIT_ETHEREUM
from eth_defi.tokenised_fund.kaio.constants import CASHX_ETHEREUM
from eth_defi.tokenised_fund.libeara.constants import LIBEARA_PRODUCTS
from eth_defi.tokenised_fund.ondo.constants import ONDO_PRODUCTS
from eth_defi.tokenised_fund.securitize.description import SECURITIZE_PRODUCTS
from eth_defi.tokenised_fund.spiko.constants import EUTBL_TOKEN_ADDRESS, USTBL_TOKEN_ADDRESS
from eth_defi.tokenised_fund.sygnum.constants import FILQ_CURATOR_SLUG, SYGNUM_PRODUCTS_BY_CHAIN
from eth_defi.tokenised_fund.wisdomtree.constants import WTGXX_ETHEREUM
from eth_defi.types import ISODateString
from eth_defi.vault.handwritten_metadata import CENTAUR_VAULT_METADATA

logger = logging.getLogger(__name__)

#: Base directory for shared vault protocol and curator data.
VAULTS_DATA_DIR: Path = Path(__file__).parent.parent / "data" / "vaults"

#: Directory containing formatted 256x256 PNG logos.
FORMATTED_LOGOS_DIR: Path = VAULTS_DATA_DIR / "formatted_logos"

#: Logo variants supported by the shared vault logo folder.
LOGO_VARIANTS: tuple[str, ...] = ("generic", "dark", "light")

#: Path to the curator feeder YAML files.
#:
#: These files use the shared feeder schema from
#: :py:mod:`eth_defi.feed.sources` and are also consumed by the
#: feed post collector.
CURATORS_DATA_DIR: Path = Path(__file__).parent.parent / "data" / "feeds" / "curators"

#: Protocol slugs where **all** vaults are protocol-curated.
#:
#: For these protocols there is no external curator — the protocol
#: itself operates every vault. Values use the canonical curator slug after
#: applying :py:data:`PROTOCOL_CURATOR_SLUG_ALIASES`.
PROTOCOL_CURATED_SLUGS: set[str] = {
    # Veranta, formerly Avantis, operates its unified avUSDC liquidity pool.
    # https://docs.veranta.xyz/liquidity-providers/veranta-lp-vault-avusdc
    "veranta",
    # Native strUSD is operated by Tori, distinct from Upshift's etrUSD vault.
    # https://docs.tori.finance/products/strusd
    "tori",
    "alphaprimer",
    # Antarctic's reviewed AMLP/AHLP products form the exchange's own liquidity
    # system: https://docs.antarctic.exchange/technical-framework/hybird-lp-model
    "antarctic",
    "arcus",
    "atoma",
    "d2-finance",
    "frax-finance",
    "frankencoin",
    "flying-tulip",
    "ostium",
    "ondo",
    "pallas",
    "domination-finance",
    "yearn",
    "3jane",
    "usyc",
    "wstgbp",
}

#: Protocol slug aliases that should resolve to the canonical
#: protocol-curator slug emitted by :py:func:`identify_curator`.
PROTOCOL_CURATOR_SLUG_ALIASES: dict[str, str] = {
    "frax": "frax-finance",
    "gtrade": "gains-network",
}

#: Complete set of protocol slugs that can appear as curator slugs.
#:
#: Includes both blanket protocol-curated slugs and protocols whose
#: *system vaults* are protocol-curated (Hyperliquid HLP, Lighter LLP,
#: GRVT GLP).
#: Use :py:func:`is_protocol_curator` to check membership.
ALL_PROTOCOL_CURATOR_SLUGS: set[str] = PROTOCOL_CURATED_SLUGS | {
    "pear",
    "gains-network",
    "nova-markets",
    "auto-finance",
    "40acres",
    "ember",
    "fluid",
    "gmx",
    "plutus",
    "hyperliquid",
    "lighter",
    "grvt",
    "spiko-curator",
    "theo-curator",
}

#: Human-readable names for protocol-curator slugs.
#:
#: These names are used by :py:func:`get_curator_name` when the curator
#: slug matches a protocol rather than a third-party curator YAML file.
PROTOCOL_CURATOR_NAMES: dict[str, str] = {
    "pear": "Pear",
    "veranta": "Veranta",
    "tori": "Tori Finance",
    "auto-finance": "AUTO Finance",
    "40acres": "40acres",
    "ember": "Ember",
    "fluid": "Fluid",
    "gmx": "GMX",
    "plutus": "Plutus",
    "alphaprimer": "AlphaPrimer",
    "antarctic": "Antarctic",
    "arcus": "Arcus",
    "atoma": "Atoma",
    "d2-finance": "D2 Finance",
    "frax-finance": "Frax Finance",
    "frankencoin": "Frankencoin",
    "flying-tulip": "Flying Tulip",
    "gains-network": "Gains Network",
    "ostium": "Ostium",
    "ondo": "Ondo Finance",
    "domination-finance": "Domination Finance",
    "yearn": "Yearn",
    "hyperliquid": "Hyperliquid",
    "lighter": "Lighter",
    "grvt": "GRVT",
    "3jane": "3Jane",
    "usyc": "Circle USYC",
    "spiko-curator": "Spiko",
    "theo-curator": "Theo",
    "pallas": "Pallas",
    "wstgbp": "wstGBP",
}

#: Additional name patterns for curator matching.
#:
#: Maps curator slug to a list of extra patterns (beyond the YAML
#: ``name`` field) that should also trigger a match.  Each pattern
#: is compiled as a word-boundary regex (``\\bPATTERN\\b``).
#:
#: Use full compound names to avoid false positives — e.g.
#: ``"Gamma Strategies"`` not ``"Gamma"`` (which would match
#: ``"GammaSwap V1"``).
CURATOR_NAME_PATTERNS: dict[str, list[str]] = {
    # Verified Tauri product name omits the organisation's Credit suffix.
    "travessia-credit": ["Travessia Tauri"],
    # Retain the historical label without claiming every Waterline-branded
    # deployment (for example the unreviewed Avalanche Waterline USDe vault).
    "waterline-rusd": ["Waterline RUSD"],
    # Vault names can still use the Greek spelling after the display name changes.
    "sigma-labs": ["\N{GREEK SMALL LETTER SIGMA}-Labs"],
    "re7-labs": ["RE7"],
    "steakhouse-financial": ["Steakhouse", "Smokehouse"],
    "growi-finance": ["Growi"],
    "vectis-finance": ["Vectis UltraX"],
    "avantgarde-finance": ["Avantgarde"],
    "fisher8-capital": ["Fisher8"],
    "ignight-capital": ["Ignight"],
    "clearstar-labs": ["Clearstar"],
    "insertive-capital": ["Insertive"],
    "varlamore-capital": ["Varlamore"],
    "k3-capital": ["K3 Capital", "K3"],
    "edge-and-hedge": ["Edge & Hedge", "Edge and Hedge"],
    "damm-capital": ["DAMM Capital", "DAMM"],
    # "August" alone collides with the calendar month (e.g. "imToken August
    # Campaign"), so match the specific August Digital vault names instead.
    "august-digital": ["August Digital", "August USDC", "August AUSD"],
    "pareto-technologies": ["Pareto"],
    "tulipa-capital": ["Tulipa"],
    "systemic-strategies": ["Systemic Strategies"],
    "gamma-strategies": ["Gamma Strategies"],
    "rogue-traders": ["Rogue Traders"],
    "b-cube-ai": ["B-CUBE", "BCUBE"],
    "llama-risk": ["LlamaRisk", "Llama Risk"],
    "9summits": ["9 Summits"],
    "sentora": ["IntoTheBlock"],
    "usdai": ["USD.AI", "USDai"],
    "agora-finance": ["Agora"],
    "tangent-finance": ["Tangent"],
    # "Autopilot" identifies Harvest's IPOR Fusion vaults. Neutral Trade
    # Autopilot is attributed by address override in CURATOR_ADDRESS_OVERRIDES.
    "ipor": ["IPOR", "Autopilot"],
    "reservoir": ["Reservoir"],
    "tau": ["TAU"],
    "yo": ["yoUSD", "yoETH", "yoBTC", "yoEUR", "yoGOLD", "yoUSDT", "yUSD", "YO Treasury"],
    "harvest": ["Harvest"],
    "strata": ["Strata-Money", "Strata"],
    "pistachio": ["Pistachio"],
    "xerberus": ["Xerberus"],
    "tid-capital": ["TiD Capital", "TiD"],
    "tanken": ["Tanken"],
    "singularity": ["Singularity"],
    "fija": ["Fija"],
    "woo": ["Woo"],
    "telosc": ["TelosC"],
    # "FLP" matches the closed Hibachi vault renamed to "FLP - Closed", which no
    # longer contains the full "Fire Liquidity Provider" name (2026-06-11).
    "kappa-lab": ["Fire Liquidity Provider", "FLP"],
    # New curators from Morpho verified list (2026-05-05)
    "b-protocol": ["B.Protocol"],
    "felix": ["Felix"],
    "stake-dao": ["StakeDAO"],
    "bizantine": ["Bizantine"],
    "m11-credit": ["M11C"],
    # New curators discovered from the vault-name sweep (2026-06-09).
    # The vaults are "Keyring zkVerified Cluster", so match the short brand.
    "keyring-network": ["Keyring"],
    # Midas mF-ONE is managed by Fasanara. The Midas registry uses ``mFONE``
    # while the product page styles the token as ``mF-ONE``.
    "fasanara": ["mF-ONE", "mFONE"],
    # Midas mAPOLLO tracks an Apollo Crypto yield strategy.
    "apollo-crypto": ["mAPOLLO"],
    # Midas identifies Edge Capital as mEDGE's risk advisor.  The product is
    # deployed on several chains, so use its distinctive, exact token name
    # instead of a chain-specific address override.
    "edge-capital": ["mEDGE"],
    # Enzyme Blue listings expose the manager in the manager-authored copy,
    # while the canonical vault title uses the abbreviated ACC product name.
    "asymmetry-crypto-capital": ["ACC Metaverse"],
    # The Unicode Φ and the asset symbol are both regex word characters, so
    # matching the curator name alone has no trailing word boundary.
    "casphi": ["CASΦBTC", "CASΦNexus"],
    "diva": ["Diva Early Stakers"],
    # Match the public Enzyme vault-family names instead of generic words such
    # as "Stratum" or "Walled", which would cause unrelated false positives.
    "stratum-finance": ["Stratum DeFi"],
    "walled-capital": ["Walled Fund"],
    # The Defiable fund pages use the short brand in both vault names.
    "defiable-asset-management": ["Defiable"],
    # The vault title uses Mojomix without the DAO suffix.
    "mojomix-dao": ["Mojomix"],
    # The public title omits the full fund name.
    "first-lomonosov-crypto-fund": ["First Lomonosov"],
    # The MAST product title is the public Morpheus fund brand.
    "morpheus-trading-group": ["Morpheus Alpha Swing Trading"],
}

#: Distributor / sponsor curators whose brand is a white-label wrapper.
#:
#: These organisations brand a vault family (e.g. "Trust Wallet Morpho
#: Smokehouse USDC") but the underlying strategy is run by another curator
#: named in the same vault title.  Their name patterns are matched at the
#: lowest priority so the real risk curator (Smokehouse/Steakhouse, Gauntlet,
#: ...) wins on co-branded vaults, while sponsor-only vaults (e.g. "Trust
#: Wallet AAVE v3 USDT", where the underlying is an uncurated Aave market)
#: still resolve to the sponsor.
SPONSOR_CURATOR_SLUGS: set[str] = {
    "trust-wallet",
    "cool-wallet",
}

#: Protocol curator slugs that must never be inferred from a name alone.
#:
#: Frax assets are widely used by third-party protocols and curators. A vault
#: name containing FRAX or frxUSD establishes its denomination or strategy,
#: not that Frax operates the vault.
PROTOCOL_BOUND_CURATOR_SLUGS: set[str] = {
    # Only the reviewed Arbitrum deployment is classified as AlphaPrimer.
    "alphaprimer",
    # A wrapper holding avUSDC does not establish Veranta as its curator.
    "veranta",
    "frax-finance",
    "gains-network",
}

#: Curators attributed only by reviewed addresses or exact protocol metadata.
#:
#: Product names can contain another organisation's brand: TelosC Almanak,
#: Venzo Third Eye, and Trust Wallet Fluid USDC are concrete examples. Adding
#: a feeder must not claim those products merely because its brand occurs in
#: the name. These records still participate in exact manager-name matching;
#: separately reviewed supplementary aliases remain supported.
METADATA_ONLY_CURATOR_SLUGS: set[str] = {
    # Require a verified strategy manager (atomist) or contract address.
    # Other IPOR vaults use similar names, including a separate AlphaYields KAT vault.
    "ensuro",
    "alphayields",
    "rhas",
    # Marco is a common first name. Only match the reviewed Base deployment.
    "marco",
    # Pear publishes operator assignments for specific deployments.
    "pear",
    "emporium-ventures",
    "valkyrie-finance",
    "moritz-pike",
    #: Product names alone do not establish VOLTA90 management. Use reviewed
    #: operator-linked contracts or exact protocol manager metadata.
    "volta90",
    # PassivBot is freely reusable software. Only its documented reference
    # vault is attributed to the project, not independently operated copies.
    "passivbot",
    "apex-quants",
    "waterline-rusd",
    "presto",
    "architect",
    "birch-hill",
    "almanak",
    "strada-digital",
    "third-eye",
    "my-seed-advisor",
    "nara-capital",
    "fluid",
    "plutus",
    "auto-finance",
    "40acres",
    "gmx",
    "ember",
    "d2-finance",
    # Neutral Trade also distributes partner vaults, such as Kappa Lab's
    # Meridian Liquidity Provider, and its brand appears in unreviewed vault
    # names. Attribute only the reviewed Autopilot deployments.
    "neutral-trade",
    # These brands are verified for specific Derive subaccounts.
    "orderx",
    "stratos",
    "flippening-bet",
}

#: Protocol-specific curator metadata fields in curator YAML files.
PROTOCOL_MANAGER_YAML_FIELDS: dict[str, str] = {
    "ipor-fusion": "ipor-atomist",
    "euler": "euler-entity",
    "morpho": "morpho-curator",
    "lagoon-finance": "lagoon-curator",
    "upshift": "upshift-strategist",
    "t3tris": "t3tris-curator",
    "asseto": "asseto-role",
    "accountable": "accountable-company",
    "symbiotic": "symbiotic-curator",
}

#: Curators never inferred from a Lagoon vault name.
#:
#: Lagoon strategies are often named after the venue they trade on, such as
#: Lighter or Stake DAO, and "CAP" also abbreviates Capital. Exact addresses and the curator
#: names that Lagoon publishes still match these curators.
LAGOON_NAME_EXCLUDED_CURATOR_SLUGS: set[str] = ALL_PROTOCOL_CURATOR_SLUGS | {"cap", "stake-dao"}

#: Exact vault address to curator overrides from reviewed primary sources.
#:
#: Used when the public vault display name does not carry the curator brand, or
#: carries a co-branded protocol/issuer name that would otherwise win fuzzy
#: matching.  Keys are ``(chain_id, lowercase_vault_address)``.
CURATOR_ADDRESS_OVERRIDES: dict[tuple[int, str], str] = {
    # Morpho’s listed Arc deployments, reviewed 2026-12-24.
    # https://app.morpho.org/arc/vault/0x7610094B846657dCF166D59e42973db52c7015F9/bitwise-premium-rwa-usdc
    (5042, "0x7610094b846657dcf166d59e42973db52c7015f9"): "bitwise",
    # https://app.morpho.org/arc/vault/0x6bdfE1165D5165808d02dE05969c9a19e9b7cf30/dialectic-rwa-usdc
    (5042, "0x6bdfe1165d5165808d02de05969c9a19e9b7cf30"): "dialectic",
    **{(PEAR_CHAIN_ID, address): curator for address, curator in PEAR_CURATORS.items()},
    #: IPOR Fusion identifies TAU Labs as the atomist for Tokenized Stocks Yield.
    #: Use the exact Base deployment for exports of rows without a cached atomist.
    #: https://app.ipor.io/fusion/base/0xb05aab0b437a2776f84fae6ead990420be6fe98d
    #: https://x.com/628Labs/status/2132464844926230656
    (8453, "0xb05aab0b437a2776f84fae6ead990420be6fe98d"): "tau",
    #: TAU also manages the restricted vault that lends USDC borrowed against the shares.
    #: https://app.ipor.io/fusion/base/0x45a21fe911b2aea2696c74fdb437205dfa7c0dcb
    (8453, "0x45a21fe911b2aea2696c74fdb437205dfa7c0dcb"): "tau",
    #: IPOR's app specifies the atomist before the address for these two
    #: deployments. Older scans missed both managers and matched the word
    #: "IPOR" in the Ensuro vault name to the protocol itself.
    #: https://app.ipor.io/fusion/ethereum/0xdcd8cb1e2ba62faef6c4c258508d7d959e5f3408
    (1, "0xdcd8cb1e2ba62faef6c4c258508d7d959e5f3408"): "ensuro",
    #: https://app.ipor.io/fusion/ethereum/0x5f304564bd957a28c4a4472ded30c91ffeb05fb4
    (1, "0x5f304564bd957a28c4a4472ded30c91ffeb05fb4"): "btcd-labs",
    #: The scanner reads AlphaYields avKAT through the generic ERC-4626
    #: adapter on Katana, so it does not fetch the IPOR manager name.
    #: https://app.ipor.io/fusion/katana/0x94ff40197900a6ea5d9d63c691d89e70ac1343d6
    (747474, "0x94ff40197900a6ea5d9d63c691d89e70ac1343d6"): "alphayields",
    #: RHAS identifies itself in the IPOR atomist profile for RWA hub Vault 1.
    #: https://rhasocv01.vercel.app/
    (8453, "0x50ccb7301c14e484019a0f2de0732ed5c9557cbf"): "rhas",
    #: Marco published the wallet that holds the atomist role for Marco's Private Vault.
    #: https://x.com/Marco_112358/status/1869846707963605362
    #: https://basescan.org/tx/0x28049ebe7e20e9741c672775b465c56e319f4501244a98f0d491c97261e26cef
    (8453, "0x0e0a94f5649340dcfb970c72e0eb11d029903242"): "marco",
    #: moUSD and moETH deposit into fixed Harvest Autopilot vaults on Base.
    #: Each wrapper's immutable PLASMA_VAULT identifies the strategy, while
    #: the wrapper owner sets the additional fees.
    #: https://base.blockscout.com/address/0x1b75f2074a2c07415e148d26f3618d8f44b3a0e9?tab=contract
    #: https://harvest.finance/usdc-autopilot-base
    (8453, "0x1b75f2074a2c07415e148d26f3618d8f44b3a0e9"): "harvest",
    #: https://base.blockscout.com/address/0xcba0fe5a871b197191a0201358d39a2a842ec74e?tab=contract
    #: https://harvest.finance/weth-autopilot-base
    (8453, "0xcba0fe5a871b197191a0201358d39a2a842ec74e"): "harvest",
    #: Both HYPE Basis USDC deployments grant the owner and atomist roles
    #: to Sentinel's Safe 0x114B8Ad1A518B0F7CA982f4Fd4eA219E7DB140eD.
    #: https://x.com/Sentinel_codes/status/2130335267399872745
    #: https://etherscan.io/tx/0x646ebc15cf7508d159505d1f3bc49deb18058e15f7fe04583391c06e0da2363b
    #: https://etherscan.io/tx/0xb72f9c2062cfccb7b7721d6f2b1392c61ef84def592bbafc4b7f0c5983612adb
    (1, "0xb7e559c5215cd093e284e6788bd7d145e11264ff"): "sentinel",
    #: Tesseract's IPOR Fusion dedicated client vaults, reviewed 2026-12-14.
    #: The TESS series uses 0x20fE2cCFb4995b8af95515fEa4083e6192818BA9 and
    #: 0x580CB2bd64bbceCb40eAFf341F45A7f641Ff3119 as its atomist wallets.
    #: Three unfunded deployments grant the second wallet the vault owner role.
    #: Exact addresses also cover unbranded debt vaults and names that mention
    #: the underlying venue or asset issuer, such as Ethena.
    #: https://tesseract.fi/vaults/
    #: https://www.ipor.io/institutional-vaults/
    **dict.fromkeys(
        (
            (1, "0x29a897202d8391754821a7f04c480898ccb2df87"),  # TESS USDC PRIME Loop Vault
            (1, "0x2cd8ddfc61f4e1d97e60e8be55dcb6071913b984"),  # TESS USDC Lending Optimiser
            (1, "0x32f07401eb177f2c0fc4f95f3928050d88dae7ed"),  # TESS sUSDe PYUSD (USDC) Loop Vault
            (1, "0x378d18ecd80430895df2c034327edac16b3f1372"),  # TESS wstETH Debt Vault LO
            (1, "0x460efc3b2f08f7aac064a0bd5f59610f4765fcd3"),  # TESS wBTC Debt Vault USDe sUSDe Loop
            (1, "0x4c5a611694c426cae9335d53e95b885090cf8c31"),  # TESS USDC wsrUSD Loop
            (1, "0x5baae685ce47976005da02caa39b32adaeb415d1"),  # Tess USDe USDT Loop Strat
            (1, "0x5c51fa43608a140e4510f676d36188ba1cd1fcae"),  # TESS WBTC Lending Vault
            (1, "0x603cce86027aea55e53b3faf1b3efe61a6871d4f"),  # TESS WBTC Debt PT Vault
            (1, "0x61b1eb620613890daa2763a4f59df38e46832ef4"),  # wBTC Debt Vault Loop sUSDe PYUSD
            (1, "0x77f9ac74112d44ba69b20e3bb9dfd1a4972df8e1"),  # TESS PYUSD PRIME Loop Vault
            (1, "0x78a8a5bb845f74003ffabbf5c8475d862fc8d925"),  # TESS WBTC PRIME Loop
            (1, "0x7b28187556ca7220345b1b772d9c140239c62f06"),  # TESS wstETH Debt Vault Ethena USDT Loop
            (1, "0x888e1d3c509c80e24cab8a4872e164b7e5a6eb10"),  # TESS USDC Ethena Loop Vault
            (1, "0x9fec8a63a6c6ef9eadddfbd79daba5918965794e"),  # TESS USDT sUSDs Loop Vault
            (1, "0xa5a5a6c279cc3206762b016b5515b5b02f3ef9da"),  # TESS USDC NAVI (SUI) Lending Vault
            (1, "0xa9555b1036a090b69bad3006ac44c45147c8ec56"),  # TESS WBTC WSR Loop
            (1, "0xafb798990ec0137ca4b79c0d1f3c4f7e09658a43"),  # TESS syrupUSDG USDG (USDC) Loop
            (1, "0xbbee68d775ba77822f0d7a7e51b0ae829e4266ad"),  # TESS USDC Pendle PT Vault
            (1, "0xc19892e2f9403c2b89c9084ecba0a63eea1b6771"),  # TESS WETH Lending Vault
            (1, "0xc825779c89120eeef746c51130b362478e181d39"),  # TESS USDC Lending Optimiser
            (1, "0xe309690039d139ff75ae1154eaa858537137931d"),  # wBTC Debt Vault AaveEthena USDT Loop
            (1, "0xea1776733cc969df4ff004a9e1a2d87f5b60add4"),  # TESS USDe sUSDe Loop Vault
            (1, "0xeef16982403a89bcbf16dff050a5ba5b86a02c8a"),  # TESS USDC SyrupUSDT USDT Loop
            (8453, "0x3e212f136244465d8e524fb658e6daa1fb0593bf"),  # TESS cbETH (Base) Loop Vault
            (8453, "0x459f4a28852c63e521ec7b911f1917e0b62a414c"),  # TESS cbETH (Base) Loop Vault
            (8453, "0xe3432699550f08aef04beab363b740e6f8d946b2"),  # TESS cbBTC Debt Vault cbETH Loop
        ),
        "tesseract",
    ),
    #: Yuzu Money identifies this subaccount in its XRP vault launch.
    #: https://x.com/YuzuMoneyX/status/2127747619296366745
    #: https://insights.derive.xyz/options-vaults-are-back/
    (DERIVE_V3_CHAIN_ID, "derive-v3-vault-117554"): "yuzu-money",
    #: Derive and OrderX identify OrderX as the altcoin options vault operator.
    #: https://insights.derive.xyz/options-vaults-are-back/
    #: https://x.com/orderx/status/2127434768908275752
    (DERIVE_V3_CHAIN_ID, "derive-v3-vault-122172"): "orderx",
    #: Re7 Labs names the BTC Options Overlay and Derive names its manager.
    #: https://x.com/Re7Labs/status/2127788491031380289
    #: https://insights.derive.xyz/options-vaults-are-back/
    (DERIVE_V3_CHAIN_ID, "derive-v3-vault-123282"): "re7-labs",
    #: Stratos announced its Derive options vault, listed as Stratos Tilt.
    #: https://x.com/stratos_cash/status/2127433155464556973
    #: https://app.derive.xyz/vaults/123984
    (DERIVE_V3_CHAIN_ID, "derive-v3-vault-123984"): "stratos",
    #: Derive identifies the retired test vault as a test for Flippening.money.
    #: https://app.derive.xyz/vaults/124028
    (DERIVE_V3_CHAIN_ID, "derive-v3-vault-124028"): "flippening-bet",
    #: Derive names OrderX and reports the same curator wallet as for 122172.
    #: https://app.derive.xyz/vaults/125620
    (DERIVE_V3_CHAIN_ID, "derive-v3-vault-125620"): "orderx",
    #: The Flippening.money website links this live vault and names its curator.
    #: https://www.flippening.money/
    (DERIVE_V3_CHAIN_ID, "derive-v3-vault-125699"): "flippening-bet",
    #: Murmurr Morpho lending sleeve, reviewed 2026-11-10. The official
    #: product book links this exact chain/address, including earlier DeTrade branding.
    #: https://murmurr.xyz/
    #: https://app.murmurr.xyz/vault/1/0x845339546d90e6e21fdb9638cc7d8d15ebb5e4ac
    (1, "0x845339546d90e6e21fdb9638cc7d8d15ebb5e4ac"): "murmurr",
    #: Murmurr Morpho lending sleeve, reviewed 2026-11-10. The official
    #: product book links this exact chain/address, including earlier DeTrade branding.
    #: https://murmurr.xyz/
    #: https://app.murmurr.xyz/vault/1/0x29ca54dd3ae9e43abb10880f5e08da439bf25f99
    (1, "0x29ca54dd3ae9e43abb10880f5e08da439bf25f99"): "murmurr",
    #: Murmurr Morpho lending sleeve, reviewed 2026-11-10. The official
    #: product book links this exact chain/address, including earlier DeTrade branding.
    #: https://murmurr.xyz/
    #: https://app.murmurr.xyz/vault/8453/0xcda5dbf58a016158ecd4a226109752cc3a627ec8
    (8453, "0xcda5dbf58a016158ecd4a226109752cc3a627ec8"): "murmurr",
    #: Murmurr Morpho lending sleeve, reviewed 2026-11-10. The official
    #: product book links this exact chain/address, including earlier DeTrade branding.
    #: https://murmurr.xyz/
    #: https://app.murmurr.xyz/vault/143/0x9f209b43559b13b783eaa0a6686921c7b174f269
    (143, "0x9f209b43559b13b783eaa0a6686921c7b174f269"): "murmurr",
    #: Murmurr Morpho lending sleeve, reviewed 2026-11-10. The official
    #: product book links this exact chain/address, including earlier DeTrade branding.
    #: https://murmurr.xyz/
    #: https://app.murmurr.xyz/vault/999/0x3f78bdd48b363ec927dc227d6c80a6e4821c7e10
    (999, "0x3f78bdd48b363ec927dc227d6c80a6e4821c7e10"): "murmurr",
    #: Murmurr USDC One, Ethereum; reviewed 2026-11-10. Formerly labelled DeTrade
    #: Morpho X-Chain USDC in published metadata. Current exact API and the operator
    #: identify Murmurr; this takes precedence over stale names or declarations.
    #: https://app.lagoon.finance/api/vault?chainId=1&address=0x7d2c2f54792ad72cb834d298f542145b06b703cb
    #: https://murmurr.xyz/
    (1, "0x7d2c2f54792ad72cb834d298f542145b06b703cb"): "murmurr",
    #: Sigma Labs publishes these three Lagoon alpha vaults by exact deployment.
    #: Lagoon's records identify the contracts but leave the curator field empty.
    #: https://www.sigmalabs.fi/products
    #: The Base product uses a different address in its URL. Its product
    #: registry gives the Lagoon vault address used here.
    #: https://www.sigmalabs.fi/vault/0xd1373084d7c99d8c20c11371e2ea968a7b90e5d6
    (8453, "0x79238962903c62865f319f660177e75652ee4780"): "sigma-labs",
    #: https://www.sigmalabs.fi/vault/0x0f30d4cc24024e51bee5e7805bc7f3e6a88ea59f
    (42161, "0x0f30d4cc24024e51bee5e7805bc7f3e6a88ea59f"): "sigma-labs",
    #: https://www.sigmalabs.fi/vault/0x7d2bd5eb7066957c135585f0f055443451baadad
    (1, "0x7d2bd5eb7066957c135585f0f055443451baadad"): "sigma-labs",
    #: The stETH Redemption Carry governance paper identifies this Morpho V2
    #: deployment as Sigma Labs' lending vault for capital awaiting carry trades.
    #: https://www.sigmalabs.fi/papers/lagoon-governance.pdf
    (1, "0x6b833881a9f083ad2ccacf8c10abc0dc151cbf32"): "sigma-labs",
    #: NAVI's otherwise unbranded USDC High Yield vault; reviewed 2026-11-10.
    #: https://app.lagoon.finance/api/vault?chainId=1&address=0x47491305479635357df29fe0cb6f1af10e51d4da
    (1, "0x47491305479635357df29fe0cb6f1af10e51d4da"): "navi",
    #: VOLTA90 current Ethereum and closed Arbitrum share contracts; reviewed
    #: 2026-11-10. The official migration announcement names both deployments.
    #: https://app.lagoon.finance/api/vault?chainId=1&address=0x401550bc1ce4fb0ffdd86015f49142bbaad29ad8
    #: https://volta90.trade/blog/volta90-ethereum-migration
    (1, "0x401550bc1ce4fb0ffdd86015f49142bbaad29ad8"): "volta90",
    #: Additional closed VOLTA90 deployment, reviewed 2026-11-10: exact API role
    #: data shares owner, Safe and valuation manager 0xe1f52c958bf1048b48c8707fb6c1c4da64bfbfbc
    #: and fee receiver 0xcdbe2de60419398718981276863cb360f1f781ae with the current
    #: Ethereum product. Strategy/closure details remain undisclosed; zero API
    #: valuation alone does not establish a realised loss or justify new tags.
    #: https://app.lagoon.finance/api/vault?chainId=1&address=0x10dbaf26e61db145c9af764fcd3bdd3993e3ce8a
    (1, "0x10dbaf26e61db145c9af764fcd3bdd3993e3ce8a"): "volta90",
    #: Closed Arbitrum VOLTA90 shares; reviewed 2026-11-10.
    #: https://volta90.trade/blog/volta90-ethereum-migration
    (42161, "0x9e6de1f581d63129af453fe1ea7253b280b4dca8"): "volta90",
    #: FuturAI Labs on Hypercore, reviewed 2026-11-09. The official website
    #: publishes both branded vaults; vaultDetails and the full vault inventory
    #: confirm their shared leader 0x92f33bee92dd86db292e3bc8500ffc5619d50430
    #: also operates the closed Breaking vault. Exact identities survive renames.
    #: https://www.futurailabs.xyz/app.js?v=10
    #: https://api.hyperliquid.xyz/info (vaultDetails)
    #: https://stats-data.hyperliquid.xyz/Mainnet/vaults
    (9999, "0xb65dd7c56afbf3b272ab5fc49be44b47dca18003"): "futurai-labs",
    (9999, "0x53375ca9a649f337d83d0834fec0db97640a2a06"): "futurai-labs",
    (9999, "0xbefed76a71682b1dc48cca5a10f397cbc492a216"): "futurai-labs",
    #: HyperNeutral #1 on Hypercore (9999), reviewed 2026-11-14.
    #: The live vaultDetails description explicitly links @HyprNeutral;
    #: the maintainer supplied the same account as the curator identity.
    #: https://app.hyperliquid.xyz/vaults/0x8bb033130be354eed1110ce7228d7095f001d9fe
    #: https://x.com/HyprNeutral
    (9999, "0x8bb033130be354eed1110ce7228d7095f001d9fe"): "hyperneutral",
    #: Passivbot Canon on Hypercore (9999), reviewed 2026-11-01.
    #: The project's README identifies this exact address as its reference
    #: long-only configuration. The public vaultDetails response confirms
    #: the reference-vault name and unaltered template configuration claim.
    #: https://github.com/enarjord/passivbot
    #: https://tradingstrategy.ai/vaults/passivbot-canon
    #: https://app.hyperliquid.xyz/vaults/0x490af7d4a048a81db0f677517ed6373565b42349
    (9999, "0x490af7d4a048a81db0f677517ed6373565b42349"): "passivbot",
    #: Agent RockSteady on Hypercore (9999), reviewed 2026-10-30.
    #: NuWealth.ai publishes this vault and its leader wallet. Hyperliquid's
    #: vaultDetails confirms both addresses and links the nuwealth_ai account.
    #: The Morpho curator at nuwealth.io is a separate organisation.
    #: https://nuwealth.ai/check
    #: https://app.hyperliquid.xyz/vaults/0xd321ad79041bdad719ba5ff42fe950e1977df439
    (9999, "0xd321ad79041bdad719ba5ff42fe950e1977df439"): "nuwealth-ai",
    #: Neutral Trade Autopilot feeder vaults on Ethereum and Monad, built with
    #: Accountable, reviewed 2026-10-29. Both pass deposits into Neutral
    #: Trade's Solana Autopilot vault. The bare "Autopilot" pattern belongs to
    #: Harvest's IPOR Fusion vaults and must not claim these deployments.
    #: https://www.neutral.trade/blog/september-october-2026-update
    #: https://www.neutral.trade/strategies/neutral-autopilot?tab=deposit
    (1, "0x909dadbca7955614a455d9e7447ad4adb4902c8e"): "neutral-trade",
    (143, "0xaabab7598be3c4fe58c593e73c2f5934b73b573e"): "neutral-trade",
    #: Meridian Liquidity Provider on Robinhood Chain (4663), reviewed
    #: 2026-10-29. Accountable lists "Meridian x Kappa x Neutral Trade" as the
    #: manager; Neutral Trade distributes the vault and names Kappa Lab as its
    #: curator.
    #: https://www.neutral.trade/blog/september-october-2026-update
    (4663, "0x24b84023c8e4da635be228c380c09bfe5271bf9d"): "kappa-lab",
    #: Nova's independently administered Arbitrum Conviction Pool.
    #: https://docs.nova.markets/#/contracts (reviewed 2026-10-28).
    (42161, "0x9ca80193712f372e2ff33a00127292884f6f8598"): "nova-markets",
    #: Nova NLP uses Lagoon infrastructure on HyperEVM, managed by Nova Markets.
    #: https://docs.nova.markets/#/nlp-vault (reviewed 2026-10-28).
    (999, "0xeeed7bb939d65938fe8f40dd898cd5942e32f09e"): "nova-markets",
    #: APEX MultiStrategy, Infinit on Arbitrum (42161), reviewed 2026-10-26.
    #: The vault's manager links identify the Apex Quant Capital website.
    #: Address attribution also covers cached rows without the manager label;
    #: investing in the legacy native vault does not establish its curator.
    #: https://app.infinit.tech/vaults/apex-multistrategy
    #: https://www.apexquants.xyz/
    (42161, "0xe64655e24b66073c73300aa924cd6df5c716638f"): "apex-quants",
    #: Six Centaur-operated Ethereum Lighter pools, reviewed 2026-10-26.
    #: Keep attribution if the API display names change; numeric account IDs
    #: alone do not identify a pool across Lighter deployments.
    #: https://docs.centaur.io/strategies/lighter-pools/overview
    **dict.fromkeys(CENTAUR_VAULT_METADATA, "centaur"),
    #: Presto USDC Prime (1), reviewed 2026-10-21.
    #: https://app.morpho.org/ethereum/vault/0x133614490896bc02c774bc3399e4db1b6d05a2ca
    (1, "0x133614490896bc02c774bc3399e4db1b6d05a2ca"): "presto",
    #: Presto USDC Forte (1), reviewed 2026-10-21.
    #: https://app.morpho.org/ethereum/vault/0x68a65f315bcd3c3456d1368ff88bc661856548e1
    (1, "0x68a65f315bcd3c3456d1368ff88bc661856548e1"): "presto",
    #: ARCHITECT Global Value (8453), reviewed 2026-10-21.
    #: https://app.morpho.org/base/vault/0x8effa741061aaa2d8a5012a9b09a2d31d8b628d7
    (8453, "0x8effa741061aaa2d8a5012a9b09a2d31d8b628d7"): "architect",
    #: Birch Hill Groma Ecosystem USDC (8453), formerly RWA USDC.
    #: https://app.morpho.org/base/vault/0xb038cf3e233b78225f6d350ac8319bec8457db4a
    (8453, "0xb038cf3e233b78225f6d350ac8319bec8457db4a"): "birch-hill",
    #: Birch Hill RWA USDC Flagship (8453), reviewed 2026-11-06.
    #: https://docs.birchhill.io/vault-books/birch-hill-rwa-usdc/6.-technical-appendix
    (8453, "0xa5afd3a598ef000a5edd96ed65929ac7a6feea39"): "birch-hill",
    #: Saturn USDC (143), reviewed 2026-10-21.
    #: https://app.morpho.org/monad/vault/0x75753e494e5e374c52e1d84fc04eb14b10f2c079
    (143, "0x75753e494e5e374c52e1d84fc04eb14b10f2c079"): "hyperithm",
    #: SharpByte USDC High Yield (143), reviewed 2026-10-21.
    #: https://app.morpho.org/monad/vault/0xf57e9898575fab80b0f2acde5443276bec8c542d
    (143, "0xf57e9898575fab80b0f2acde5443276bec8c542d"): "sharpbyte",
    #: M1 USDC (1), reviewed 2026-10-21.
    #: https://app.morpho.org/ethereum/vault/0xab5955eb671d150527f8e61a42b703832f86616c
    (1, "0xab5955eb671d150527f8e61a42b703832f86616c"): "waterline-rusd",
    #: Tenbin USDC (1), reviewed 2026-10-21.
    #: https://app.morpho.org/ethereum/vault/0x7d4741ba166b21cf3168a9a0ea71388531c52ff7
    (1, "0x7d4741ba166b21cf3168a9a0ea71388531c52ff7"): "waterline-rusd",
    #: Autonomous Liquidity USD (1), reviewed 2026-10-21.
    #: https://app.lagoon.finance/api/vault?chainId=1&address=0xdcd0f5ab30856f28385f641580bbd85f88349124
    (1, "0xdcd0f5ab30856f28385f641580bbd85f88349124"): "almanak",
    #: Strada USDC (1), reviewed 2026-10-21.
    #: The manager-authored description identifies Strada; the curator field is empty.
    #: https://app.lagoon.finance/api/vault?chainId=1&address=0xcb58582b0d52ce5feecb06ba9ce66598b0d57886
    (1, "0xcb58582b0d52ce5feecb06ba9ce66598b0d57886"): "strada-digital",
    #: GUSDC (8453), reviewed 2026-10-21.
    #: https://app.lagoon.finance/api/vault?chainId=8453&address=0xd5c22fa3f7ee979ed7c28e36669b29797ab277e4
    (8453, "0xd5c22fa3f7ee979ed7c28e36669b29797ab277e4"): "nara-capital",
    #: MSA - Portefeuille Dynamique  (8453), reviewed 2026-10-21.
    #: https://app.lagoon.finance/api/vault?chainId=8453&address=0xf56bfe07b8d6e6d74258cdb6969a633629b06b08
    (8453, "0xf56bfe07b8d6e6d74258cdb6969a633629b06b08"): "gami",
    #: Trinity Trust (1), reviewed 2026-10-21.
    #: https://app.lagoon.finance/api/vault?chainId=1&address=0x71652d4898de9a7dd35e472a5fe4577ec69d82f2
    (1, "0x71652d4898de9a7dd35e472a5fe4577ec69d82f2"): "722-capital",
    #: Unity Trust (1), reviewed 2026-10-21.
    #: https://app.lagoon.finance/api/vault?chainId=1&address=0x66dcb62da5430d800a1c807822c25be17138fda8
    (1, "0x66dcb62da5430d800a1c807822c25be17138fda8"): "722-capital",
    #: Ember Third Eye (1), reviewed 2026-10-21.
    #: https://vaults.api.sui-prod.bluefin.io/api/v2/vaults?chain=ethereum
    (1, "0xf3190a3ecc109f88e7947b849b281918c798a0c4"): "third-eye",
    #: Ember Earn (1), reviewed 2026-10-21.
    #: https://vaults.api.sui-prod.bluefin.io/api/v2/vaults?chain=ethereum
    (1, "0x9be9294722f8aad37b11a9792be2c782182cafa2"): "ember",
    #: Ember hLEND. Hilbert Finance originates, underwrites and manages the loans.
    #: https://ir.hilbert.group/pressreleases/hilbert-finance-partners-with-ember-protocol-to-bring-new-capital-to-its-lending-desk
    #: https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0x9f00c771253fb8d231c08b8d57390a989d48c938"): "hilbert-finance",
    (8453, "0xf93a8e3a5dc9ffef0d091c3539b0cfc753947637"): "hilbert-finance",
    #: Zodiac Treasury Plus. Ember lists Epoch Digital, whose investment team runs TreasuryPlus.
    #: https://epoch.credit/news/epoch-new-%5B
    #: https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0x518d3fb6804b2be9641f5712cff8c0f2b5f86afc"): "epoch-digital-credit",
    (143, "0x9d753059f0abdd90b197f3be9d3cbc49bc01d31a"): "epoch-digital-credit",
    #: Ember Tulipa Multi-Asset RWA. The catalogue names Tulipa Capital as manager.
    #: https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0xaa1d6fa2bc21d5518dcbb0fa37e07b44c9899d26"): "tulipa-capital",
    (1672, "0xbae9272f71db2dc9d053e3c6c4840df65ae6aec5"): "tulipa-capital",
    #: Ember Pharos Alpha. Axil identifies pAlpha as a vault using its risk framework.
    #: https://www.axil.pro/
    #: https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0xc3aacb558afb635307b66fdb405188138576fc4c"): "axil",
    (1672, "0xe47e9ba4ea2320a6ed87246d02fd5c38485ed7d1"): "axil",
    #: Fluid USD Coin (1), reviewed 2026-10-21.
    #: https://api.fluid.instadapp.io/v2/lending/1/tokens
    (1, "0x9fb7b4477576fe5b32be4c1843afb1e55f251b33"): "fluid",
    #: Fluid USD Coin (42161), reviewed 2026-10-21.
    #: https://api.fluid.instadapp.io/v2/lending/42161/tokens
    (42161, "0x1a996cb54bb95462040408c06122d45d6cdb6096"): "fluid",
    #: Fluid USD Coin (8453), reviewed 2026-10-21.
    #: https://api.fluid.instadapp.io/v2/lending/8453/tokens
    (8453, "0xf42f5795d9ac7e9d757db633d693cd548cfd9169"): "fluid",
    #: Fluid Lite USD Vault (1), reviewed 2026-10-21.
    #: https://docs.fluid.instadapp.io/lite-usd/index.html
    (1, "0x273da948aca9261043fbdb2a857bc255ecc29012"): "fluid",
    #: Plutus Hedge Token (42161), reviewed 2026-10-21.
    #: https://docs.plutus.fi/products/plvassets
    (42161, "0x58bfc95a864e18e8f3041d2fcd3418f48393fe6a"): "plutus",
    #: Plutus Dolomite vault (42161), reviewed 2026-10-21.
    #: https://docs.plutus.fi/products/plvassets
    (42161, "0xf84eaa0685626f84fe17bc6c3c9eb2ac8a90d3c1"): "plutus",
    #: Anchorage/AUTOfinance anchrgUSD (1), reviewed 2026-10-21.
    #: https://docs.auto.finance/auto-pools-protocol/protocol-mechanics
    (1, "0x1abd0403591be494771115d74ed9e120530f356e"): "auto-finance",
    #: AUTOfinance gpuUSD (1), reviewed 2026-10-21.
    #: https://docs.auto.finance/auto-pools-protocol/protocol-mechanics
    (1, "0x2916dfb3324377645cac4c5e78dffce910a61393"): "auto-finance",
    #: Tokemak siloUSD (1), reviewed 2026-10-21.
    #: https://docs.auto.finance/auto-pools-protocol/protocol-mechanics
    (1, "0x408b6a3e2daf288864968454aae786a2a042df36"): "auto-finance",
    #: Tokemak autoUSD (1), reviewed 2026-10-21.
    #: https://docs.auto.finance/auto-pools-protocol/protocol-mechanics
    (1, "0xa7569a44f348d3d70d8ad5889e50f78e33d80d35"): "auto-finance",
    #: AUTOfinance infinifiUSD (1), reviewed 2026-10-21.
    #: https://docs.auto.finance/auto-pools-protocol/protocol-mechanics
    (1, "0xc7d7f434c015f2a7e77df9763ade300f2171a05a"): "auto-finance",
    #: AUTOfinance monUSD (143), reviewed 2026-10-21.
    #: https://docs.auto.finance/auto-pools-protocol/protocol-mechanics
    (143, "0x288604ba0e9f08c22815eb36c2f4a49a44ee16bb"): "auto-finance",
    #: Tokemak arbUSD (42161), reviewed 2026-10-21.
    #: https://docs.auto.finance/auto-pools-protocol/protocol-mechanics
    (42161, "0xf63b7f49b4f5dc5d0e7e583cfd79dc64e646320c"): "auto-finance",
    #: Tokemak baseUSD (8453), reviewed 2026-10-21.
    #: https://docs.auto.finance/auto-pools-protocol/protocol-mechanics
    (8453, "0x9c6864105aec23388c89600046213a44c384c831"): "auto-finance",
    #: Aerodrome USDC (8453), reviewed 2026-10-21.
    #: https://docs.40acres.finance/contracts
    #: Exact vault addresses and chain IDs are also published by the app vault API.
    (8453, "0xb99b6df96d4d5448cc0a5b3e0ef7896df9507cf5"): "40acres",
    #: Blackhole USDC (43114), reviewed 2026-10-21.
    #: https://docs.40acres.finance/contracts
    #: Exact vault addresses and chain IDs are also published by the app vault API.
    (43114, "0xc0485c4bafb594ae1457820fb6e5b67e8a04bcfd"): "40acres",
    #: Pharaoh USDC (43114), reviewed 2026-10-21.
    #: https://docs.40acres.finance/contracts
    #: Exact vault addresses and chain IDs are also published by the app vault API.
    (43114, "0x124d00b1ce4453ffc5a5f65ce83af13a7709bac7"): "40acres",
    #: GM SKY [WETH-USDC] (42161), reviewed 2026-10-21.
    #: https://docs.gmx.io/docs/providing-liquidity/
    (42161, "0x00310c6d8a9f821e3fe991f4835f2ca4d87034cf"): "gmx",
    #: syrupUSDC/USDC Morpho Looper (1), reviewed 2026-10-21.
    #: https://curation.yearn.fi/report/yearn-yvusd/
    (1, "0xf28dc8b6ded7e45f8cf84b9972487c8e1857a442"): "yearn",
    #: syrupUSDC/USDC Morpho Looper (1), reviewed 2026-10-21.
    #: https://curation.yearn.fi/report/yearn-yvusd/
    (1, "0x59b6c75eeb7dfe417505919c3e5a919b7c1b0773"): "yearn",
    #: stcUSD/USDC Pawn Broker Looper (1), reviewed 2026-10-21.
    #: https://curation.yearn.fi/report/yearn-yvusd/
    (1, "0xd362efc75ef1879f37a900823495f402cfdb0986"): "yearn",
    #: Arbitrum syrupUSDC/USDC Morpho Looper (1), reviewed 2026-10-21.
    #: https://curation.yearn.fi/report/yearn-yvusd/
    (1, "0x2f56d106c6df739bdbb777c2fee79ffaed88d179"): "yearn",
    #: Morpho V2 Sentora PYUSD Convertor (1), reviewed 2026-10-21.
    #: https://curation.yearn.fi/report/yearn-yvusd/
    (1, "0x3d2467cbf82332dbfb38997cbc4d2192694d9490"): "yearn",
    #: USDC To SKY USDS Depositor (1), reviewed 2026-10-21.
    #: The report lists this as the revoked USDC to sUSDS Lender; attribution
    #: records its historical operator, not current deployment status or strategy.
    #: https://curation.yearn.fi/report/yearn-yvusd/
    (1, "0x7130570bcefcedbe9d15b5b11a33006156460f8f"): "yearn",
    #: USDC Mix Yield Token (1), reviewed 2026-10-21.
    #: https://docs.alchemix.fi/dev/indexer-api
    (1, "0x9b44efca3e2a707b63dc00ce79d646e5e5d24ba5"): "alchemix",
    #: Arbitrum USDC Mix Yield Token (42161), reviewed 2026-10-21.
    #: https://docs.alchemix.fi/dev/indexer-api
    (42161, "0xeba62b842081cef5a8184318dc5c4e4aaca9f651"): "alchemix",
    #: USDC Mix Yield Token (8453), reviewed 2026-10-21.
    #: https://docs.alchemix.fi/dev/indexer-api
    (8453, "0xb8befe5a6941ca4022a52042075ff269c3c67467"): "alchemix",
    # These Lighter pools share an L1 operator address. The automated breakout
    # pool directly identifies the operator's @dima_quant account, while the
    # adjacent pool names identify Dima and Systematic Strategies respectively.
    # The same address is distinct from Systemic Strategies' Lighter and
    # Hyperliquid leader address.
    # https://app.lighter.xyz/public-pools/281474976496745
    (9998, "lighter-pool-281474976496745"): "dima-quant",
    (9998, "lighter-pool-281474976501540"): "dima-quant",
    (9998, "lighter-pool-281474976549878"): "dima-quant",
    # Enzyme's manager-authored B100 listing explicitly groups B100, BBTC, and
    # BGC as Bgroup vaults, but none of the three titles contains Bgroup.
    # https://app.enzyme.finance/vault/0xb8f69b26316818db0ea3b6d1639fedf744a2df41?network=ethereum
    (1, "0xb8f69b26316818db0ea3b6d1639fedf744a2df41"): "bgroup",
    (1, "0x10c4f975d37903cb278e6b531c0979fc1a0e1875"): "bgroup",
    (1, "0x46593ac12cacd3f89395483288dffd2b550ff85d"): "bgroup",
    # Defiable's archived fund pages link these two Blue products under the
    # same Defiable Asset Management brand.
    # https://web.archive.org/web/20240109072457id_/https://defiable.ca/defiable-large-cap-fund/
    # https://web.archive.org/web/20240109072525id_/https://defiable.ca/defiable-mid-cap-fund/
    (1, "0x3d81ed103cd7bbd434954b197b9aeed565be3ec2"): "defiable-asset-management",
    (1, "0xe0f1a74b6f340d1dfefe4b0268f04b23cc665f27"): "defiable-asset-management",
    # Mavrix Ventures' official site links the Rix Crypto Fund II product.
    # https://mavrixventures.co/
    (1, "0xa5c5554fff234e26d20daa8e1ba1fffbc8a1da38"): "mavrix-ventures",
    # The same public Float Locker profile supplies both Enzyme products; the
    # Causality Group title is retained as a product label only.
    # https://floatlocker.gumroad.com/
    (137, "0x508ee35f32d8fcbdfe8caa79e938814ac1bac04f"): "defi-coinoisseurs",
    (137, "0x4134d87c87df974577c580561b4776c2ab70cb43"): "defi-coinoisseurs",
    # Hill View Assets' homepage links both the Ethereum and Polygon products.
    # https://hillviewassets.com/
    (1, "0xc6ab5794cd8d9169abacfe7412da4e3e5c12a29d"): "hill-view-assets",
    (137, "0x3abee8231fc8d67406fa4c2b247d22b0e338e73e"): "hill-view-assets",
    # The MAST announcement identifies Morpheus Trading Group's fund.
    # https://morpheustrading.com/blog/best-crypto-swing-trades-aug-2021/
    (1, "0x9bd983c846042fe5ccde737eb8caa2a07d074e07"): "morpheus-trading-group",
    # The ARC Enzyme Blue listings identify the Gemini, Leo, and Scorpio
    # products as one strategy family, but individual vault titles omit ARC.
    # https://app.enzyme.finance/vault/0x11d41452fcd89c3622f20e680ebbec8587483a63?network=arbitrum
    (42161, "0x11d41452fcd89c3622f20e680ebbec8587483a63"): "arc",
    (42161, "0xd065f37a0ea7f277bf36d93043d20bfb58b93761"): "arc",
    (42161, "0xfde46c2e43d54bbb94eb21452aac711f9b9d8e0e"): "arc",
    (42161, "0xc64197bf72d0ead4bd3563c4dab23b849848268c"): "arc",
    (42161, "0xba6f18dd30f5048177bbb32122d49f91f0909844"): "arc",
    (42161, "0xb99463e453e2a7ce9fcea6df0bf6991cffef13d1"): "arc",
    (42161, "0xc0ba7e66631106f5b8e5716b50bd167431b7f6ca"): "arc",
    (42161, "0xf11ec3070a2288f6a768364ebf8382ba36b9425b"): "arc",
    (42161, "0xb0960326a94c33e5fdc302832550f8f82c3d31d4"): "arc",
    (42161, "0xe8ce6ce5b39875321422a67ac5324e5990966c96"): "arc",
    (42161, "0xd2c89dc816d0d2e9a52ab5124c66a2a731a74a7d"): "arc",
    # SmarDex's seed-USDN listing explicitly identifies the sUSDN issuer, but
    # the vault title is a product name and does not contain the curator brand.
    # https://app.enzyme.finance/vault/0xf67e2dc041b8a3c39d066037d29f500757b1e886?network=ethereum
    (1, "0xf67e2dc041b8a3c39d066037d29f500757b1e886"): "smardex",
    # 3F presents this co-branded Morpho vault as part of its RWA lending
    # product, but Morpho's offchain metadata identifies Steakhouse Financial
    # as the risk curator. Scope the 3F attribution to this product only.
    # https://3f.xyz/
    # https://app.morpho.org/ethereum/vault/0xBEEf3f3A04e28895f3D5163d910474901981183D/3f-x-steakhouse-usdc
    (1, "0xbeef3f3a04e28895f3d5163d910474901981183d"): "3f",
    # Darkmatter Labs' supplied public X profile identifies the curator of
    # drkmttr. The Hyperliquid-native vault name does not contain a reusable
    # organisation name, so preserve the attribution as an exact override.
    # https://tradingstrategy.ai/vaults/drkmttr
    # https://x.com/_darkmatterlabs
    (9999, "0xc179e03922afe8fa9533d3f896338b9fb87ce0c8"): "darkmatter-labs",
    # Growi's official lending page identifies this HyperEVM Morpho Vault V2
    # as Growi Lending / Growi USDC Core.
    # https://growi.fi/lending/
    (999, "0x54e24c904cfc563af7a1ee9dfaf1354d034e44e4"): "growi-finance",
    # Kamui's official launch names Stable, Balanced and Boosted as its first
    # permissioned RWA vaults on Ethereum. These exact addresses were reviewed
    # by matching their onchain names to Lagoon's public API records.
    # https://www.kamui.finance/
    # https://www.linkedin.com/posts/kamui-finance_kamui-finance-brings-three-institutional-activity-7508163602609209344-rxYM
    # https://app.lagoon.finance/api/vault?chainId=1&address=0xcDA323c2DF692d989B24BA51D0aCCa924cf9a344
    # https://app.lagoon.finance/api/vault?chainId=1&address=0xA5AE405242f42C47996a0C6857ff10a77F9bdeE6
    # https://app.lagoon.finance/api/vault?chainId=1&address=0x9E0DB8F43bb91e2148B0Db920E21370525CF3Aab
    **dict.fromkeys(KAMUI_LAGOON_VAULTS, "kamui"),
    # Regime Vault's website links this Base deployment and its terms identify
    # ark2042 as the operator. Scope attribution to the verified contract.
    # https://regimevault.com/
    # https://regimevault.com/legal/terms
    (8453, "0x87b433543660001cf64ad50afc51cc2a27e73e1d"): "ark2042",
    # RockawayX Dune dashboard, query 6932634, checked 2026-07-01.
    # https://dune.com/rockawayxvault/rockawayx-dashboard
    (1, "0xcd69123b3fbbfc666e1f6a501da27b564c00de54"): "rockawayx",
    (1, "0xc87dbbb8c67e4f19fcd2e297c05937567b2572ce"): "rockawayx",
    (1329, "0x6137dcfdd3c83fe2922b1cba4105d2e92b327a06"): "rockawayx",
    (1, "0x953972ea0c1703c58f09fb6fd2477fdcf0fee074"): "rockawayx",
    (1, "0x8ac91877b93330f52b2979a31a4879506021475c"): "rockawayx",
    (1, "0xe0181090c22579b6a217f1522cbf8c9f1f0c1965"): "rockawayx",
    (1, "0x67e1f506b148d0fc95a4e3ffb49068ceb6855c05"): "rockawayx",
    (1, "0x0f0a9d3f0bc6006143c96e6995572b51413cb3c4"): "rockawayx",
    # Accountable API maps the Dune loan address above to this ERC-4626 share vault.
    (1, "0xb9c317cae7dd05ecb0c0925020e529934c96f84d"): "rockawayx",
    (1, "0x64c18dcc4ccb3b8d27877a4aebb4c3126cb39cb9"): "rockawayx",
    (56, "0xb5a30e1fa2cf3c8dea882124b3ab5a47a27c5dd2"): "rockawayx",
    (1, "0xd65d6e8dbc3cd3d12418199e6f4014db3aaa0097"): "rockawayx",
    (1, "0x5f829b1b473cba86838e1b7bb7e144dbde228e21"): "rockawayx",
    (1, "0xe99a27169c2aa26a8f2757949d09fa3f9a8f0b3b"): "rockawayx",
    (8453, "0xae4181cfb5aaa08bbe77d269c6b595672b9f9edc"): "rockawayx",
    # JPMorgan OnChain Liquidity-Token Money Market Fund (JLTXX) is curated by
    # J.P. Morgan Asset Management / Kinexys, but the token name does not carry
    # a reusable curator pattern.
    (1, "0x09864f52b035ae22ee739dfa5c748fa080d07bd8"): "jpmorgan",
    # Franklin Templeton's official Benji registry identifies these Ethereum
    # fund-token proxies. The token names do not contain a reliable curator
    # pattern, so retain explicit issuer attribution by address.
    # https://digitalassets.franklintempleton.com/benji/benji-contracts/
    (1, "0x90276e9d4a023b5229e0c2e9d4b2a83fe3a2b48c"): "franklin-templeton",
    (1, "0x3ddc84940ab509c11b20b76b466933f40b750dc9"): "franklin-templeton",
    # JTRSY's direct Centrifuge Tranche token is managed by the verified Janus
    # Henderson/Anemoy fund relationship, not a generic transfer-token label.
    # https://www.anemoy.io/funds/jtrsy
    (1, "0x8c213ee79581ff4984583c6a801e5263418c4b86"): "janus-henderson-anemoy",
    # MONY is J.P. Morgan Asset Management's My OnChain Net Yield Fund. Its
    # token name does not contain a reusable J.P. Morgan curator pattern.
    # https://www.prnewswire.com/news-releases/jp-morgan-asset-management-launches-its-first-tokenized-money-market-fund-302642262.html
    (1, "0x6a7c6aa2b8b8a6a891de552bdeffa87c3f53bd46"): "jpmorgan",
    # Securitize DSToken fund shares use issuer-specific names and may not
    # contain the full asset-manager brand. Keep the fund-manager mapping
    # address-specific, as for JLTXX, to avoid claiming unrelated DSTokens.
    # The shared product registry owns the manager-to-address associations.
    **{key: product.curator_slug for key, product in SECURITIZE_PRODUCTS.items()},
    # Ondo itself manages the reviewed USDY and OUSG products. Their token
    # names do not expose a reusable third-party curator name pattern.
    **dict.fromkeys(ONDO_PRODUCTS, "ondo"),
    # WisdomTree is issuer and fund manager for its permissioned WTGXX shares.
    (WTGXX_ETHEREUM.chain_id, WTGXX_ETHEREUM.token): "wisdomtree",
    # Superstate's official contract registry identifies USTB as a Superstate
    # fund token, while the token name itself carries no reusable curator name.
    (1, "0x43415eb6ff9db7e26a15b704e7a3edce97d31c4e"): "superstate",
    # Libeara provides tokenisation infrastructure for these products; the
    # underlying investment managers remain the exported vault curators.
    **{key: product.curator_slug for key, product in LIBEARA_PRODUCTS.items()},
    # FILQ's portfolio is managed by Fidelity International. Sygnum provides
    # its Desygnate tokenisation, settlement and distribution infrastructure.
    # Group both Fidelity organisations under one public curator identity.
    **{(chain_id, token): FILQ_CURATOR_SLUG for chain_id, tokens in SYGNUM_PRODUCTS_BY_CHAIN.items() for token in tokens},
    # Supply-only fund shares still need exact manager attribution because
    # their token names and protocol labels identify the infrastructure layer.
    (FDIT_ETHEREUM.chain_id, FDIT_ETHEREUM.token): "fidelity",
    (CASHX_ETHEREUM.chain_id, CASHX_ETHEREUM.token): "blackrock",
    # Asseto supplies the tokenisation layer. Export the reviewed underlying
    # manager or strategy adviser for each supported product share instead.
    **{key: curator.curator_slug for key, curator in ASSETO_CURATORS.items()},
    # Spiko operates the eligibility-gated USTBL and EUTBL servicing and oracle.
    (1, USTBL_TOKEN_ADDRESS): "spiko-curator",
    (42161, EUTBL_TOKEN_ADDRESS): "spiko-curator",
    # Theo operates thBILL's KYC-gated direct dealing workflow.
    (1, "0x5fa487bca6158c64046b2813623e20755091da0b"): "theo-curator",
    # Morini Capital curates these vaults in the Piku Finance ecosystem. The
    # vault names do not consistently include Morini, so keep their explicit
    # Ethereum contract addresses rather than using a fuzzy name pattern.
    (1, "0x99351baed3d8ab544ccb08af96a105910fda71e7"): "morini-capital",
    (1, "0x827ce7e8e35861d9ac7fe002755767b695a5594a"): "morini-capital",
    (1, "0x2bf11d2e04bc40daa95c24b8b90ec4f5c57dd326"): "morini-capital",
    #: Lagoon vaults reviewed 2027-01-01. Lagoon records no curator for these
    #: deployments and their names alone do not match a curator profile. Full
    #: evidence: docs/protocol-research/lagoon-curator-coverage-2027-01-01.md
    #:
    #: These share their owner, fee receiver and valuation manager with Moon
    #: Digital AM USDC, which Lagoon publishes as Odyssey Digital AM.
    #: https://app.lagoon.finance/api/vault?chainId=1&address=0xa00f63e85b3d242568a9edecb48f5e2cf879b07b
    (1, "0xfd104766499a3ff60ea85b5c6015ba9e32b8c891"): "odyssey-digital-am",  # Odyssey Stablecoins Discretionary
    (1, "0xd167e1362d97f5ca0cb87b2e08c1fb231f574c52"): "odyssey-digital-am",  # Odyssey USDC
    (1, "0xbc61b1398d2eefa0bc5c3e34511d67606551a6bf"): "odyssey-digital-am",  # Odyssey EURC
    (1, "0x06940f2a8db4d579eebbc03f8dfa2abf46d64a41"): "odyssey-digital-am",  # Odyssey Stablecoins Systematic
    (1, "0x128272086dde4bd54b5a85110f97f07559bf7331"): "odyssey-digital-am",  # Odyssey Altcoins
    (1, "0xea5e87d05c883fb51c2437466e003811001a2e25"): "odyssey-digital-am",  # Odyssey Stablecoins Discretionary
    #: Ellen Capital's own application lists these exact addresses.
    #: https://www.ellen.capital/
    (1, "0xa65bb6b69427fc3bc00d3479e358efd9c60cdc4b"): "ellen-capital",  # gsmartDCA
    (1, "0xeee210457620c065a23ead4ade27d54234d2d43e"): "ellen-capital",  # fsmartDCA
    (1, "0xbe4e5fc9f717ab9d235dd10704350ff42b1c2f71"): "ellen-capital",  # ffsmartDCA
    (1, "0x6c8dc1bf9b5945543bcb046b1e6ab258e57b33d2"): "ellen-capital",  # esmartBTC
    (1, "0x29bac08f328f03d7ab36b8ba7aed48153d3afe5c"): "ellen-capital",  # ismartDCA
    #: An older Flint contract. Its fee receiver is used by eight vaults that
    #: Lagoon publishes as 9Summits, and its valuation manager by four of them.
    #: https://app.lagoon.finance/api/vault?chainId=1&address=0xe5185818dc3c7deb3327fa7f594026e66cfbaae7
    (1, "0xe5185818dc3c7deb3327fa7f594026e66cfbaae7"): "9summits",  # Flint EUR
    #: Same owner as Autonomous Liquidity USD, which is mapped to Almanak.
    #: Lagoon's text for Plus also says it is built with Almanak's AI Swarm.
    #: https://app.lagoon.finance/api/vault?chainId=1&address=0x5a97b0b97197299456af841f8605543b13b12ee3
    #: https://app.lagoon.finance/api/vault?chainId=8453&address=0xb523eee5d77fa3e5a03e4fcd45cdd2b2c762be58
    (1, "0x5a97b0b97197299456af841f8605543b13b12ee3"): "almanak",  # Autonomous Liquidity Plus
    (8453, "0xb523eee5d77fa3e5a03e4fcd45cdd2b2c762be58"): "almanak",  # Based Autonomous Liquidity USD
    #: Etesia lists this contract as Etesia Trend Following.
    #: https://docs.etesiar.com/addresses
    (999, "0xb718bdaa857d5ab82c09c7f0c75bfba2f831090a"): "etesia-research",  # Onchain name: Etesia Multistrat
}


class CuratorRisk(TypedDict):
    """Manual risk review information for a curator."""

    #: Current manual curator risk-review status.
    status: CuratorRiskStatus


class CuratorIncident(TypedDict):
    """A documented incident involving a curator."""

    #: ISO 8601 publication date of the primary incident source.
    date: ISODateString

    #: Canonical evidence URLs for the incident.
    links: list[str]

    #: Directly or downstream affected vault addresses or native vault identifiers.
    vault_addresses: list[HexAddress | str]

    #: Affected protocol slugs, providing context about where the incident occurred.
    protocols: list[str]

    #: Short, human-readable incident title.
    title: str

    #: Markdown description of the incident and its impact.
    description: str

    #: Classification describing the nature of the incident.
    incident_kind: CuratorIncidentKind

    #: Impact severity classification.
    severity: CuratorIncidentSeverity


class CuratorInfo(TypedDict):
    """Metadata for a single curator loaded from YAML.

    Represents the in-memory view of a curator feeder file
    from ``eth_defi/data/feeds/curators/``.
    """

    #: URL-safe slug identifier, matches the YAML filename stem
    #: and ``feeder-id`` field (e.g. ``"gauntlet"``, ``"re7-labs"``).
    slug: str

    #: Human-readable display name (e.g. ``"Gauntlet"``, ``"RE7 Labs"``).
    name: str

    #: Company website URL, or ``None`` if not configured in YAML.
    website: str | None

    #: CuratorWatch profile URL, or ``None`` if not configured in YAML.
    curatorwatch: str | None

    #: One-line description of the curator.
    short_description: str | None

    #: Multi-paragraph Markdown description of the curator.
    long_description: str | None

    #: Manual curator risk-review status.
    risk: CuratorRisk

    #: Documented curator incidents in curator YAML order.
    incidents: list[CuratorIncident]

    #: Twitter/X handle without ``@`` prefix (e.g. ``"gauntlet_xyz"``),
    #: or ``None`` if not configured.
    twitter: str | None

    #: LinkedIn company identifier (e.g. ``"gauntlet-xyz"``),
    #: or ``None`` if not configured.
    linkedin: str | None

    #: RSS or Atom feed URL for the curator's blog or newsletter,
    #: or ``None`` if not configured.
    rss: str | None

    #: Whether this is a protocol-native curator (the protocol itself
    #: acts as curator) rather than a third-party risk manager.
    #:
    #: ``True`` for protocol-curated vaults (Ostium, Gains Network, HLP, LLP).
    #: ``False`` for third-party curators (Gauntlet, RE7 Labs, etc.).
    protocol_curator: bool

    #: When set, this curator's feed sources are provided by another
    #: feeder identified by this slug.  The canonical feeder may be in
    #: a different role (e.g. a stablecoin feeder).  Posts for this
    #: curator should be looked up under the canonical feeder's sources.
    #: ``None`` for curators that have their own feed sources.
    canonical_feeder_id: str | None

    #: Exact protocol manager names keyed by protocol slug.
    #:
    #: These values are sourced from protocol-specific YAML fields such as
    #: ``euler-entity``, ``lagoon-curator`` and ``upshift-strategist``.
    protocol_manager_names: dict[str, str | tuple[str, ...]]


class CuratorLogos(TypedDict):
    """Logo URLs for a vault curator.

    Logo URLs point to 256x256 PNG files in R2 storage.
    ``None`` if the logo variant is not available.
    """

    #: Generic logo variant for neutral display contexts.
    generic: str | None

    #: Logo for dark background themes when available.
    dark: str | None

    #: Logo for light background themes when available.
    light: str | None


class CuratorMetadata(TypedDict):
    """Curator metadata as exported to JSON for R2 upload.

    This is the public API shape consumed by the frontend.
    Twitter and LinkedIn fields are expanded to full URLs
    rather than bare handles/identifiers.
    """

    #: URL-safe slug identifier (e.g. ``"gauntlet"``, ``"ostium"``).
    slug: str

    #: Human-readable display name.
    name: str

    #: Company website URL, or ``None``.
    website: str | None

    #: CuratorWatch profile URL, or ``None``.
    curatorwatch: str | None

    #: One-line description of the curator.
    short_description: str | None

    #: Multi-paragraph Markdown description of the curator.
    long_description: str | None

    #: Manual curator risk-review status.
    risk: CuratorRisk

    #: Documented curator incidents in curator YAML order.
    incidents: list[CuratorIncident]

    #: Full Twitter/X profile URL (e.g. ``"https://x.com/gauntlet_xyz"``),
    #: or ``None``.
    twitter: str | None

    #: Full LinkedIn company URL
    #: (e.g. ``"https://www.linkedin.com/company/gauntlet-xyz"``),
    #: or ``None``.
    linkedin: str | None

    #: RSS or Atom feed URL, or ``None``.
    rss: str | None

    #: Logo URLs for available 256x256 PNG variants.
    logos: CuratorLogos

    #: Whether this curator is the protocol itself (not a third party).
    #:
    #: ``True`` for protocol-curated vaults (e.g. Ostium, Gains Network, HLP, LLP).
    #: ``False`` for third-party curators (e.g. Gauntlet, RE7 Labs).
    protocol_curator: bool

    #: When this curator is an alias, the slug of the canonical feeder
    #: whose posts should be used.  ``None`` for non-alias curators.
    #: Consumers should look up posts under this feeder_id instead.
    canonical_feeder_id: str | None


#: In-process cache for :py:func:`load_curator_map`.
_cached_curator_map: dict[str, CuratorInfo] | None = None

#: In-process cache for :py:func:`_build_matching_patterns`.
_cached_patterns: list[tuple[re.Pattern, str]] | None = None


def _load_curator_yaml(yaml_path: Path) -> CuratorInfo:
    """Load a single curator YAML file into a :py:class:`CuratorInfo`.

    Uses :py:func:`eth_defi.feed.sources.load_feeder_metadata` for
    schema validation, then maps the raw dict to the typed structure.

    :param yaml_path:
        Path to a curator YAML file.
    """
    parsed = load_feeder_metadata(yaml_path)
    raw_risk = parsed.get("risk", {"status": CuratorRiskStatus.unknown.value})
    risk = CuratorRisk(status=CuratorRiskStatus(raw_risk["status"]))
    incidents = [
        CuratorIncident(
            date=incident["date"],
            links=list(incident["links"]),
            vault_addresses=list(incident["vault_addresses"]),
            protocols=list(incident["protocols"]),
            title=incident["title"],
            description=incident["description"],
            incident_kind=CuratorIncidentKind(incident["incident_kind"]),
            severity=CuratorIncidentSeverity(incident["severity"]),
        )
        for incident in parsed.get("incidents", [])
    ]
    protocol_manager_names: dict[str, str | tuple[str, ...]] = {}
    for protocol_slug, yaml_key in PROTOCOL_MANAGER_YAML_FIELDS.items():
        raw_names = parsed.get(yaml_key)
        if not raw_names:
            continue

        if isinstance(raw_names, str):
            protocol_manager_names[protocol_slug] = raw_names
        else:
            protocol_manager_names[protocol_slug] = tuple(raw_names)

    return CuratorInfo(
        slug=parsed["feeder-id"],
        name=parsed["name"],
        website=parsed.get("website"),
        curatorwatch=parsed.get("curatorwatch"),
        short_description=parsed.get("short_description"),
        long_description=parsed.get("long_description"),
        risk=risk,
        incidents=incidents,
        twitter=parsed.get("twitter"),
        linkedin=parsed.get("linkedin"),
        rss=parsed.get("rss"),
        protocol_curator=parsed["feeder-id"] in ALL_PROTOCOL_CURATOR_SLUGS,
        canonical_feeder_id=parsed.get("canonical-feeder-id"),
        protocol_manager_names=protocol_manager_names,
    )


def load_curator_map() -> dict[str, CuratorInfo]:
    """Load all curator metadata from YAML files.

    Returns a dict mapping slug to :py:class:`CuratorInfo`.
    Cached in-process after first call (same pattern as
    :py:func:`eth_defi.stablecoin_metadata.load_all_stablecoin_metadata`).

    :return:
        Dict keyed by curator slug.
    """
    global _cached_curator_map  # noqa: PLW0603

    if _cached_curator_map is not None:
        return _cached_curator_map

    result: dict[str, CuratorInfo] = {}
    protocol_manager_values: dict[tuple[str, str], str] = {}
    for yaml_path in sorted(CURATORS_DATA_DIR.glob("*.yaml")):
        info = _load_curator_yaml(yaml_path)
        for protocol_slug, raw_manager_names in info["protocol_manager_names"].items():
            manager_names = (raw_manager_names,) if isinstance(raw_manager_names, str) else raw_manager_names
            for manager_name in manager_names:
                key = (protocol_slug, manager_name.strip().casefold())
                if existing_slug := protocol_manager_values.get(key):
                    raise ValueError(f"Duplicate {protocol_slug} manager metadata {manager_name!r} in curator YAML files: {existing_slug} and {info['slug']}")
                protocol_manager_values[key] = info["slug"]
        result[info["slug"]] = info

    _cached_curator_map = result
    return result


def _build_matching_patterns() -> list[tuple[re.Pattern, str]]:
    """Build word-boundary regex patterns for curator name matching.

    Combines each curator's YAML ``name`` field with any extra
    patterns from :py:data:`CURATOR_NAME_PATTERNS`.  Patterns are
    sorted by length descending so that longer (more specific)
    patterns match first, preventing ambiguous short matches.

    :return:
        List of ``(compiled_regex, curator_slug)`` pairs, longest
        pattern first.
    """
    global _cached_patterns  # noqa: PLW0603

    if _cached_patterns is not None:
        return _cached_patterns

    curator_map = load_curator_map()
    raw_pairs: list[tuple[str, str]] = []

    for slug, info in curator_map.items():
        # Some organisation names also identify unrelated products or assets.
        if slug not in METADATA_ONLY_CURATOR_SLUGS:
            raw_pairs.append((info["name"], slug))
        # Include any supplementary patterns
        for extra in CURATOR_NAME_PATTERNS.get(slug, []):
            raw_pairs.append((extra, slug))

    # Sponsor patterns are matched last, while longer patterns win within each
    # group.
    raw_pairs.sort(key=lambda pair: (pair[1] in SPONSOR_CURATOR_SLUGS, -len(pair[0])))

    patterns = []
    for pattern_text, slug in raw_pairs:
        regex = re.compile(r"\b" + re.escape(pattern_text) + r"\b", re.IGNORECASE)
        patterns.append((regex, slug))

    _cached_patterns = patterns
    return patterns


def _identify_curator_by_protocol_manager_name(protocol_slug: str, manager_name: str | None) -> str | None:
    """Identify curator from an exact protocol-specific manager metadata field.

    :param protocol_slug:
        Normalised protocol slug.

    :param manager_name:
        Raw manager or curator name exposed by the protocol offchain API.

    :return:
        Curator slug, or ``None`` if no protocol-specific field matches.
    """
    if protocol_slug not in PROTOCOL_MANAGER_YAML_FIELDS:
        return None

    manager_name = (manager_name or "").strip()
    if not manager_name:
        return None

    manager_names = (manager_name,)
    if protocol_slug in {"lagoon-finance", "upshift"}:
        manager_names = tuple(name.strip() for name in manager_name.split(",") if name.strip())

    for manager_name in manager_names:
        manager_name_lower = manager_name.casefold()
        for slug, info in load_curator_map().items():
            raw_values = info["protocol_manager_names"].get(protocol_slug, ())
            values = (raw_values,) if isinstance(raw_values, str) else raw_values
            if any(value.casefold() == manager_name_lower for value in values):
                return slug
    return None


def _identify_curator_by_patterns(
    haystack: str | None,
    patterns: list[tuple[re.Pattern, str]],
    *,
    include_slugs: set[str] | None = None,
    exclude_slugs: set[str] | None = None,
) -> str | None:
    """Identify a curator by regex patterns, with optional slug filtering.

    :param haystack:
        Text to match, or ``None``/empty string to skip.
    :param patterns:
        Compiled curator regex patterns from :py:func:`_build_matching_patterns`.
    :param include_slugs:
        When given, only these curator slugs are considered.
    :param exclude_slugs:
        When given, these curator slugs are ignored.
    :return:
        Matching curator slug, or ``None`` if no pattern matched.
    """

    if not haystack:
        return None

    for regex, slug in patterns:
        if include_slugs is not None and slug not in include_slugs:
            continue
        if exclude_slugs is not None and slug in exclude_slugs:
            continue
        if regex.search(haystack):
            return slug

    return None


def _identify_curator_by_address(chain_id: int, vault_address: str | None) -> str | None:
    """Identify a curator from an exact vault address override.

    Address overrides cover public dashboards and protocol-specific metadata
    where the vault name alone is not reliable enough for fuzzy matching.

    :param chain_id:
        Chain ID where the vault is deployed.

    :param vault_address:
        Vault contract address or synthetic address.

    :return:
        Curator slug, or ``None`` if no override is configured.
    """
    if not vault_address:
        return None

    try:
        chain_id_int = int(chain_id)
    except (TypeError, ValueError):
        return None

    return CURATOR_ADDRESS_OVERRIDES.get((chain_id_int, vault_address.lower()))


def identify_curator(  # noqa: PLR0917
    chain_id: int,
    vault_token_symbol: str,
    vault_name: str,
    vault_address: str,
    protocol_slug: str = "",
    manager_name: str | None = "",
    declared_curator_slug: str | None = None,
) -> str | None:
    """Identify the curator managing a vault.

    Checks protocol-curated status first (by protocol slug and vault
    address), then falls back to word-boundary regex matching against
    the vault display name and the manager name.

    Some native marketplace protocols (notably GRVT) brand the curator
    in a separate ``manager_name`` field rather than the vault display
    name — the vault name there is the strategy name (e.g.
    ``"Ethereum Moving Average Long/Short"``) while the curator identity
    (e.g. ``"Gerhard - Bitcoin Strategy"``) is the manager.  Pass
    ``manager_name`` so these curators are detected. Exact protocol manager
    metadata runs before ordinary vault-name and manager-name fuzzy matching.
    Protocol-bound curators such as Frax are never inferred from asset names.

    :param chain_id:
        Chain ID where the vault is deployed.

    :param vault_token_symbol:
        The vault's share token symbol (e.g. ``"gtUSDC"``).

    :param vault_name:
        The vault's human-readable display name, which curators
        typically brand with their organisation name.

    :param vault_address:
        The vault's onchain address (hex or synthetic format).

    :param protocol_slug:
        Slugified protocol name from
        :py:func:`eth_defi.research.vault_metrics.slugify_protocol`
        (e.g. ``"morpho"``, ``"hyperliquid"``, ``"lighter"``).

    :param manager_name:
        Optional name of the vault manager/operator, used by native
        marketplace protocols (e.g. GRVT) where the curator brand lives
        in the manager field rather than the vault name.  Empty string
        or ``None`` when unknown.

    :param declared_curator_slug:
        Optional curator slug exported directly by a reviewed vault adapter.
        Exact chain/address overrides still take precedence so corrected
        attribution also applies to stale cached scan metadata.

    :return:
        Curator slug (e.g. ``"gauntlet"``, ``"ostium"``, ``"hyperliquid"``),
        or ``None`` if no curator could be identified.
        For protocol-curated vaults the protocol slug itself is returned.
        Use :py:func:`is_protocol_curator` to distinguish protocol-curated
        from third-party curators.
    """

    del vault_token_symbol

    protocol_slug = PROTOCOL_CURATOR_SLUG_ALIASES.get(protocol_slug, protocol_slug)

    # 1. Exact address overrides, e.g. dashboards where the curator brand is
    #    external to the vault name.
    if address_slug := _identify_curator_by_address(chain_id, vault_address):
        return address_slug

    # Gains-compatible bytecode also identifies independent forks and staging
    # deployments. Check exact reviewed identities before stale declarations
    # or name matching can incorrectly assign them to Gains Network.
    if protocol_slug == "gains-network":
        metadata = lookup_gains_vault_metadata(chain_id, vault_address)
        return metadata.curator if metadata is not None else None

    # 2. A reviewed adapter may declare its manager directly. Address-specific
    #    corrections above remain authoritative over stale cached metadata.
    if declared_curator_slug:
        return declared_curator_slug

    # Nest's published yield-source partners include asset issuers and
    # tokenisation platforms. The adapter declares Nest DAO separately;
    # fuzzy partner-name matches would mislabel those sources as vault curators.
    if protocol_slug == "nest":
        return None

    # Native directories expose manager wallets, while strategy names can
    # mention unrelated venues or products (Hyperliquid, Autopilot). Require
    # reviewed address overrides or declarations for curator attribution.
    if protocol_slug in {"derive", "neutral-trade"}:
        return None

    # 3. Blanket protocol-curated protocols (all vaults are protocol-operated)
    if protocol_slug in PROTOCOL_CURATED_SLUGS:
        return protocol_slug

    # 4. Hyperliquid system vaults (HLP parent, children, Liquidator)
    if protocol_slug == "hyperliquid":
        if vault_address.lower() in HYPERLIQUID_SYSTEM_VAULT_ADDRESSES:
            return "hyperliquid"

    # 5. Lighter system pools (LLP, XLP)
    if protocol_slug == "lighter":
        if vault_address in LIGHTER_SYSTEM_POOL_ADDRESSES:
            return "lighter"

    # 6. GRVT system vaults (GLP, the protocol's in-house market maker)
    if protocol_slug == "grvt":
        if vault_address.lower() in GRVT_SYSTEM_VAULT_ADDRESSES:
            return "grvt"

    # 7. Exact protocol-specific manager name mapping from offchain APIs.
    patterns = _build_matching_patterns()
    if manager_slug := _identify_curator_by_protocol_manager_name(protocol_slug, manager_name):
        return manager_slug

    # ARC is an Arbitrum curator label. The Arc chain name does not
    # identify a curator when it appears in a vault name.
    name_exclusions = PROTOCOL_BOUND_CURATOR_SLUGS | ({"arc"} if chain_id == 5042 else set())
    if protocol_slug == "lagoon-finance":
        name_exclusions |= LAGOON_NAME_EXCLUDED_CURATOR_SLUGS

    # 8. Ordinary vault-name fuzzy matching. Protocol-bound curators must have
    #    already matched by protocol slug and cannot be inferred from an asset.
    if vault_slug := _identify_curator_by_patterns(vault_name, patterns, exclude_slugs=name_exclusions):
        return vault_slug

    # 9. Legacy fuzzy matching against manager name for native marketplaces like GRVT.
    if manager_slug := _identify_curator_by_patterns(manager_name, patterns, exclude_slugs=name_exclusions):
        return manager_slug

    return None


def is_protocol_curator(slug: str) -> bool:
    """Check whether a curator slug represents a protocol-curated vault.

    Protocol-curated means the protocol itself operates the vault
    rather than a third-party risk manager.

    :param slug:
        Curator slug as returned by :py:func:`identify_curator`.

    :return:
        ``True`` if the slug identifies a protocol acting as its own curator.
    """
    return slug in ALL_PROTOCOL_CURATOR_SLUGS


def get_curator_name(slug: str) -> str | None:
    """Look up the human-readable name for a curator slug.

    Handles both third-party curators (looked up from YAML) and
    protocol-curated slugs (looked up from
    :py:data:`PROTOCOL_CURATOR_NAMES`).

    :param slug:
        Curator slug as returned by :py:func:`identify_curator`.

    :return:
        Human-readable curator name, or ``None`` if not found.
    """
    # Check protocol-curator names first
    protocol_name = PROTOCOL_CURATOR_NAMES.get(slug)
    if protocol_name:
        return protocol_name
    curator_map = load_curator_map()
    info = curator_map.get(slug)
    return info["name"] if info else None


# ---------------------------------------------------------------------------
# R2 metadata export
# ---------------------------------------------------------------------------


def get_curator_available_logos(slug: str) -> dict[str, bool]:
    """Check which logo variants are available for a curator.

    Curator and vault protocol logos share
    ``eth_defi/data/vaults/formatted_logos/{slug}/``.

    :param slug:
        Curator slug, e.g. ``"gauntlet"``.

    :return:
        Dictionary keyed by ``generic``, ``dark`` and ``light``.
    """
    logo_dir = FORMATTED_LOGOS_DIR / slug
    return {variant: (logo_dir / f"{variant}.png").exists() for variant in LOGO_VARIANTS}


def _build_curator_logo_urls(slug: str, public_url: str = "") -> CuratorLogos:
    """Build public logo URLs for available curator logo variants.

    :param slug:
        Curator slug.

    :param public_url:
        Public base URL for constructing logo URLs.

    :return:
        Logo URL mapping for JSON export.
    """
    available_logos = get_curator_available_logos(slug)
    public_url = public_url.rstrip("/") if public_url else ""
    return CuratorLogos(
        generic=f"{public_url}/curator-metadata/{slug}/generic.png" if available_logos["generic"] and public_url else None,
        dark=f"{public_url}/curator-metadata/{slug}/dark.png" if available_logos["dark"] and public_url else None,
        light=f"{public_url}/curator-metadata/{slug}/light.png" if available_logos["light"] and public_url else None,
    )


def build_curator_metadata_json(yaml_path: Path, public_url: str = "") -> CuratorMetadata:
    """Build a :py:class:`CuratorMetadata` dict from a curator YAML file.

    Twitter handles are expanded to full ``https://x.com/{handle}`` URLs.
    LinkedIn company identifiers are expanded to full
    ``https://www.linkedin.com/company/{id}`` URLs.

    :param yaml_path:
        Path to a curator YAML file.

    :param public_url:
        Public base URL for constructing logo URLs.

    :return:
        Metadata dict ready for JSON serialisation.
    """
    info = _load_curator_yaml(yaml_path)
    slug = info["slug"]

    # Aliases reuse their canonical feeder's post sources and display metadata
    # unless they declare a dedicated curator homepage.
    # Derive the feeds root from yaml_path: curators/foo.yaml -> parent.parent
    if info["canonical_feeder_id"]:
        feeds_root = yaml_path.parent.parent
        canonical_yaml = resolve_canonical_feeder_yaml(
            info["canonical_feeder_id"],
            mappings_dir=feeds_root,
        )
        canonical = load_feeder_metadata(canonical_yaml)
        website = info["website"] or canonical.get("website")
        curatorwatch = info["curatorwatch"] or canonical.get("curatorwatch")
        twitter_handle = canonical.get("twitter")
        linkedin_id = canonical.get("linkedin")
        rss = canonical.get("rss")
    else:
        website = info["website"]
        curatorwatch = info["curatorwatch"]
        twitter_handle = info["twitter"]
        linkedin_id = info["linkedin"]
        rss = info["rss"]

    # An alias can intentionally share its canonical feeder's brand assets.
    # Prefer a dedicated alias logo where it exists, so product brands such as
    # sBOLD retain their own visual identity.
    logo_slug = slug
    if info["canonical_feeder_id"] and not any(get_curator_available_logos(slug).values()):
        logo_slug = info["canonical_feeder_id"]

    twitter_url: str | None = None
    if twitter_handle:
        twitter_url = f"https://x.com/{twitter_handle}"

    linkedin_url: str | None = None
    if linkedin_id:
        linkedin_url = f"https://www.linkedin.com/company/{linkedin_id}"

    return CuratorMetadata(
        slug=slug,
        name=info["name"],
        website=website,
        curatorwatch=curatorwatch,
        short_description=info["short_description"],
        long_description=info["long_description"],
        risk=info["risk"],
        incidents=info["incidents"],
        twitter=twitter_url,
        linkedin=linkedin_url,
        rss=rss,
        logos=_build_curator_logo_urls(logo_slug, public_url=public_url),
        protocol_curator=info["protocol_curator"],
        canonical_feeder_id=info["canonical_feeder_id"],
    )


def _build_protocol_curator_entries(public_url: str = "") -> list[CuratorMetadata]:
    """Build metadata entries for protocol-curated slugs.

    One entry per protocol in :py:data:`PROTOCOL_CURATOR_NAMES` is
    created or loaded from YAML so that frontend slug lookups always
    find metadata for every slug that :py:func:`identify_curator` can emit.

    :param public_url:
        Public base URL for constructing logo URLs.

    :return:
        List of :py:class:`CuratorMetadata` dicts.
    """
    entries: list[CuratorMetadata] = []
    for slug, name in sorted(PROTOCOL_CURATOR_NAMES.items()):
        yaml_path = CURATORS_DATA_DIR / f"{slug}.yaml"
        if yaml_path.exists():
            entries.append(build_curator_metadata_json(yaml_path, public_url=public_url))
        else:
            entries.append(
                CuratorMetadata(
                    slug=slug,
                    name=name,
                    website=None,
                    curatorwatch=None,
                    short_description=None,
                    long_description=None,
                    risk=CuratorRisk(status=CuratorRiskStatus.unknown),
                    incidents=[],
                    twitter=None,
                    linkedin=None,
                    rss=None,
                    logos=_build_curator_logo_urls(slug, public_url=public_url),
                    protocol_curator=True,
                    canonical_feeder_id=None,
                )
            )
    return entries


def process_and_upload_curator_metadata(  # noqa: PLR0917
    yaml_path: Path,
    bucket_name: str,
    endpoint_url: str,
    access_key_id: str,
    secret_access_key: str,
    public_url: str = "",
    key_prefix: str = "",
) -> CuratorMetadata:
    """Process and upload a single curator's metadata and logos to R2.

    Uploads:

    - ``curator-metadata/{key_prefix}{slug}/metadata.json`` — JSON metadata
    - ``curator-metadata/{key_prefix}{slug}/{variant}.png`` — 256x256 logo

    :param yaml_path:
        Path to the curator YAML file.

    :param bucket_name:
        R2 bucket name.

    :param endpoint_url:
        R2 API endpoint URL.

    :param access_key_id:
        R2 access key ID.

    :param secret_access_key:
        R2 secret access key.

    :param public_url:
        Public base URL for constructing logo URLs in metadata.

    :param key_prefix:
        Optional prefix for R2 keys (e.g. ``"test-"`` for testing).

    :return:
        The processed :py:class:`CuratorMetadata`.
    """
    metadata = build_curator_metadata_json(yaml_path, public_url=public_url)
    slug = metadata["slug"]

    json_bytes = json.dumps(metadata, indent=2).encode()
    metadata_uploaded = upload_to_r2_compressed(
        payload=json_bytes,
        bucket_name=bucket_name,
        object_name=f"curator-metadata/{key_prefix}{slug}/metadata.json",
        endpoint_url=endpoint_url,
        access_key_id=access_key_id,
        secret_access_key=secret_access_key,
        content_type="application/json",
        skip_if_current=True,
    )
    if metadata_uploaded:
        logger.debug("Uploaded curator metadata for: %s", slug)
    else:
        logger.debug("Skipped unchanged curator metadata for: %s", slug)

    logo_dir = FORMATTED_LOGOS_DIR / slug
    for variant in LOGO_VARIANTS:
        logo_path = logo_dir / f"{variant}.png"
        if logo_path.exists():
            logo_uploaded = upload_to_r2_compressed(
                payload=logo_path.read_bytes(),
                bucket_name=bucket_name,
                object_name=f"curator-metadata/{key_prefix}{slug}/{variant}.png",
                endpoint_url=endpoint_url,
                access_key_id=access_key_id,
                secret_access_key=secret_access_key,
                content_type="image/png",
                skip_if_current=True,
            )
            if logo_uploaded:
                logger.debug("Uploaded %s logo for curator: %s", variant, slug)
            else:
                logger.debug("Skipped unchanged %s logo for curator: %s", variant, slug)

    return metadata


def upload_protocol_curator_metadata(  # noqa: PLR0917
    bucket_name: str,
    endpoint_url: str,
    access_key_id: str,
    secret_access_key: str,
    public_url: str = "",
    key_prefix: str = "",
) -> list[CuratorMetadata]:
    """Upload metadata entries for all protocol-curated slugs to R2.

    Ensures that ``curator-metadata/{slug}/metadata.json`` exists for
    every protocol in :py:data:`ALL_PROTOCOL_CURATOR_SLUGS` so that
    frontend slug lookups never 404.

    :param bucket_name:
        R2 bucket name.

    :param endpoint_url:
        R2 API endpoint URL.

    :param access_key_id:
        R2 access key ID.

    :param secret_access_key:
        R2 secret access key.

    :param public_url:
        Public base URL for constructing logo URLs in metadata.

    :param key_prefix:
        Optional prefix for R2 keys.

    :return:
        List of uploaded :py:class:`CuratorMetadata` entries.
    """
    entries = _build_protocol_curator_entries(public_url=public_url)

    for metadata in entries:
        slug = metadata["slug"]

        json_bytes = json.dumps(metadata, indent=2).encode()
        metadata_uploaded = upload_to_r2_compressed(
            payload=json_bytes,
            bucket_name=bucket_name,
            object_name=f"curator-metadata/{key_prefix}{slug}/metadata.json",
            endpoint_url=endpoint_url,
            access_key_id=access_key_id,
            secret_access_key=secret_access_key,
            content_type="application/json",
            skip_if_current=True,
        )
        if metadata_uploaded:
            logger.debug("Uploaded protocol-curator metadata for: %s", slug)
        else:
            logger.debug("Skipped unchanged protocol-curator metadata for: %s", slug)

        logo_dir = FORMATTED_LOGOS_DIR / slug
        for variant in LOGO_VARIANTS:
            logo_path = logo_dir / f"{variant}.png"
            if logo_path.exists():
                logo_uploaded = upload_to_r2_compressed(
                    payload=logo_path.read_bytes(),
                    bucket_name=bucket_name,
                    object_name=f"curator-metadata/{key_prefix}{slug}/{variant}.png",
                    endpoint_url=endpoint_url,
                    access_key_id=access_key_id,
                    secret_access_key=secret_access_key,
                    content_type="image/png",
                    skip_if_current=True,
                )
                if logo_uploaded:
                    logger.debug("Uploaded %s logo for protocol-curator: %s", variant, slug)
                else:
                    logger.debug("Skipped unchanged %s logo for protocol-curator: %s", variant, slug)

    return entries


def build_curator_index(public_url: str = "") -> list[CuratorMetadata]:
    """Build the aggregate curator metadata index.

    Loads all curator YAML files and appends synthetic entries for
    protocol-curated slugs.  The result is suitable for JSON
    serialisation and R2 upload as ``curator-metadata/index.json``.

    :param public_url:
        Public base URL for constructing logo URLs.

    :return:
        List of :py:class:`CuratorMetadata` dicts for all known curators.
    """
    index: list[CuratorMetadata] = []
    for yaml_path in sorted(CURATORS_DATA_DIR.glob("*.yaml")):
        index.append(build_curator_metadata_json(yaml_path, public_url=public_url))

    existing_slugs = {entry["slug"] for entry in index}
    index.extend(entry for entry in _build_protocol_curator_entries(public_url=public_url) if entry["slug"] not in existing_slugs)

    return index


def upload_curator_index(  # noqa: PLR0917
    bucket_name: str,
    endpoint_url: str,
    access_key_id: str,
    secret_access_key: str,
    public_url: str = "",
    key_prefix: str = "",
) -> list[CuratorMetadata]:
    """Build and upload the aggregate curator index to R2.

    Uploads to ``curator-metadata/{key_prefix}index.json``.

    :param bucket_name:
        R2 bucket name.

    :param endpoint_url:
        R2 API endpoint URL.

    :param access_key_id:
        R2 access key ID.

    :param secret_access_key:
        R2 secret access key.

    :param public_url:
        Public base URL for constructing logo URLs in metadata.

    :param key_prefix:
        Optional prefix for R2 keys.

    :return:
        The full index list.
    """
    index = build_curator_index(public_url=public_url)

    json_bytes = json.dumps(index, indent=2).encode()
    index_uploaded = upload_to_r2_compressed(
        payload=json_bytes,
        bucket_name=bucket_name,
        object_name=f"curator-metadata/{key_prefix}index.json",
        endpoint_url=endpoint_url,
        access_key_id=access_key_id,
        secret_access_key=secret_access_key,
        content_type="application/json",
        skip_if_current=True,
    )
    logger.info(
        "%s curator index with %d entries",
        "Uploaded" if index_uploaded else "Skipped unchanged",
        len(index),
    )

    return index
