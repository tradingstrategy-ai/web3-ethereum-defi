"""Test vault curator detection."""

import pytest

from eth_defi.erc_4626.vault_protocol.alphaprimer.constants import ALPHAPRIMER_CHAIN_ID, ALPHAPRIMER_VAULT_ADDRESS
from eth_defi.erc_4626.vault_protocol.antarctic.constants import ANTARCTIC_CHAIN_ID, ANTARCTIC_DEPLOYMENTS
from eth_defi.erc_4626.vault_protocol.infinit.constants import APEX_PRODUCT, INFINIT_CHAIN_ID
from eth_defi.erc_4626.vault_protocol.infinit.tags import get_strategy_tags as get_infinit_strategy_tags
from eth_defi.erc_4626.vault_protocol.pallas.constants import HYPERLIQUID_CHAIN_ID, PALLAS_BASIS_TRADING_HIP_3_VAULT, PALLAS_DIRECTIONAL_VOLATILITY_VAULT
from eth_defi.erc_4626.vault_protocol.veranta.constants import VERANTA_CHAIN_ID, VERANTA_VAULT_ADDRESS
from eth_defi.erc_4626.vault_protocol.veranta.vault import VerantaVault
from eth_defi.hyperliquid.constants import HYPERCORE_CHAIN_ID
from eth_defi.hyperliquid.tags import get_strategy_tags
from eth_defi.midas.registry import iter_midas_registry_products
from eth_defi.tokenised_fund.asseto.constants import ASSETO_AOABT_HASHKEY, ASSETO_CURATORS
from eth_defi.tokenised_fund.fdit.constants import FDIT_ETHEREUM
from eth_defi.tokenised_fund.kaio.constants import CASHX_ETHEREUM
from eth_defi.tokenised_fund.libeara.constants import LIBEARA_PRODUCTS
from eth_defi.tokenised_fund.sygnum.constants import FILQ_CURATOR_SLUG, SYGNUM_PRODUCTS_BY_CHAIN
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.curator import build_curator_index, identify_curator, is_protocol_curator, load_curator_map
from eth_defi.vault.strategy_tag import StrategyTag


def test_identify_hyperneutral() -> None:
    """Attribute the reviewed HyperNeutral vault independently of its display name.

    Exact attribution survives renamed vaults and stale declarations while
    leaving an unbranded deployment at the same address on another chain alone.

    :return: ``None`` after checking identity and strategy tags.
    """
    address = "0x8bb033130be354eed1110ce7228d7095f001d9fe"
    assert identify_curator(HYPERCORE_CHAIN_ID, "", "Renamed vault", address.upper(), "hyperliquid", declared_curator_slug="stale") == "hyperneutral"
    assert identify_curator(999, "", "Unbranded vault", address, "hyperliquid") is None
    assert not is_protocol_curator("hyperneutral")
    assert get_strategy_tags(address) == {StrategyTag.perpetual_futures, StrategyTag.algorithmic_trading, StrategyTag.long_short_portfolio, StrategyTag.diversified_low_exposure_long_short_portfolio, StrategyTag.unlevered_portfolio, StrategyTag.daily_rebalance, StrategyTag.staff_pick}


def test_identify_nuwealth_ai_rocksteady() -> None:
    """Keep the reviewed Hypercore vault separate from the Morpho curator.

    Exact deployment evidence must survive name changes and stale declarations
    without claiming the same address on another chain or similarly named vaults.

    :return: ``None`` after checking chain-scoped curator attribution.
    """
    address = "0xd321ad79041bdad719ba5ff42fe950e1977df439"
    assert identify_curator(HYPERCORE_CHAIN_ID, "", "Renamed strategy", address.upper(), "hyperliquid", declared_curator_slug="nuwealth") == "nuwealth-ai"
    assert identify_curator(999, "", "Agent RockSteady", address, "hyperliquid") is None
    assert identify_curator(1, "", "Agent RockSteady", address, "morpho") is None
    assert identify_curator(HYPERCORE_CHAIN_ID, "", "Agent RockSteady", "0x0", "hyperliquid") is None
    assert identify_curator(HYPERCORE_CHAIN_ID, "", "NuWealth.ai strategy", "0x0", "hyperliquid") == "nuwealth-ai"
    assert not is_protocol_curator("nuwealth-ai")

    morpho_vaults = (
        ("NuWealth Anchor USDC", "0x2086eb7beabb123961a940bdc0b018a43de02a85"),
        ("NuWealth Anchor EURC", "0x02d2488a2292c25d0d313a1b8d882a2d28e74598"),
        ("NuWealth Anchor USDT", "0x6d387c4756610682c4e562c636dac46ac40780c8"),
    )
    for name, vault_address in morpho_vaults:
        assert identify_curator(1, "", name, vault_address, "morpho") == "nuwealth"


def test_identify_infinit_apex_curator() -> None:
    """Attribute the reviewed Infinit product without claiming the ApeX exchange.

    Address attribution covers older metadata without a manager name. Names
    alone do not establish this curator, and a temporary investment does not
    establish the legacy vault's curator.

    :return: ``None``. Assertions cover identity, aliases and strategy tags.
    """
    assert identify_curator(INFINIT_CHAIN_ID, "inUSDC", "APEX MultiStrategy", APEX_PRODUCT.address.upper(), "infinit") == "apex-quants"
    assert identify_curator(1, "", "Unbranded vault", APEX_PRODUCT.address, "infinit") is None
    assert identify_curator(INFINIT_CHAIN_ID, "", "Unbranded vault", APEX_PRODUCT.share_token, "infinit") is None
    assert identify_curator(INFINIT_CHAIN_ID, "", "Unbranded vault", "0x0", "infinit", manager_name="APEX Quants") is None
    assert identify_curator(INFINIT_CHAIN_ID, "", "Apex Quant Capital strategy", "0x0", "infinit") is None
    assert identify_curator(HYPERCORE_CHAIN_ID, "", "APEX Quants Alpha", "0x0", "hyperliquid") is None
    assert identify_curator(HYPERCORE_CHAIN_ID, "", "Apex Quant Capital strategy", "0x0", "hyperliquid") is None
    assert identify_curator(HYPERCORE_CHAIN_ID, "", "Infinit Multi-Strategy", "0x8220ed9e3d84da5e9d5f6d115a28a0b28b967388", "hyperliquid") is None
    assert identify_curator(1, "", "ApeX MultiStrategy", "0x0", "apex") is None
    assert identify_curator(1, "", "Unbranded vault", "0x0", "apex", manager_name="ApeX") is None
    assert not is_protocol_curator("apex-quants")
    assert get_infinit_strategy_tags(APEX_PRODUCT.address) == {StrategyTag.algorithmic_trading, StrategyTag.delta_neutral, StrategyTag.perpetual_futures}
    assert get_infinit_strategy_tags(APEX_PRODUCT.share_token) is None


def test_identify_alphaprimer_protocol_curator() -> None:
    """Attribute AlphaPrimer by protocol even if a vault on another chain copies its name."""
    assert identify_curator(ALPHAPRIMER_CHAIN_ID, "apUSDC", "AlphaPrimer USDC Vault", ALPHAPRIMER_VAULT_ADDRESS, "alphaprimer") == "alphaprimer"
    assert is_protocol_curator("alphaprimer")
    assert identify_curator(1, "apUSDC", "AlphaPrimer USDC Vault", ALPHAPRIMER_VAULT_ADDRESS, "erc-4626") is None


def test_identify_antarctic_vaults_as_protocol_curated() -> None:
    """Resolve both reviewed pools to Antarctic's canonical protocol feeder.

    The alias supplies organisation descriptions and reuses the existing logo
    and feed sources, without inventing a separate third-party manager.

    :return:
        ``None``. Assertions cover protocol-scoped attribution.
    """
    for deployment in ANTARCTIC_DEPLOYMENTS:
        assert identify_curator(ANTARCTIC_CHAIN_ID, deployment.product.upper(), "", deployment.address, "antarctic") == "antarctic"
    assert is_protocol_curator("antarctic")


def test_identify_pallas_vaults_as_protocol_curated() -> None:
    """Attribute Pallas protocol vaults to the Pallas curator.

    Pallas operates its own strategy vaults, so curator attribution follows
    the protocol slug instead of maintaining a second address registry.

    :return:
        ``None``. Assertions validate the reviewed curator attribution.
    """

    for address in (PALLAS_BASIS_TRADING_HIP_3_VAULT, PALLAS_DIRECTIONAL_VOLATILITY_VAULT):
        assert identify_curator(HYPERLIQUID_CHAIN_ID, "PALLAS", "Pallas Vault Share", address, "pallas") == "pallas"

    assert identify_curator(HYPERLIQUID_CHAIN_ID, "PALLAS", "Pallas Vault Share", "0x0000000000000000000000000000000000000000", "pallas") == "pallas"
    assert is_protocol_curator("pallas")


def test_identify_darkmatter_labs_hyperliquid_vault() -> None:
    """Attribute drkmttr to Darkmatter Labs and retain its strategy tags."""

    address = "0xc179e03922afe8fa9533d3f896338b9fb87ce0c8"

    assert identify_curator(HYPERCORE_CHAIN_ID, "drkmttr", "drkmttr", address, "hyperliquid") == "darkmatter-labs"
    assert get_strategy_tags(address) == {
        StrategyTag.algorithmic_trading,
        StrategyTag.liquidity_provider,
        StrategyTag.market_making,
        StrategyTag.market_making_clob,
        StrategyTag.multistrategy,
        StrategyTag.perpetual_futures,
    }


def test_identify_kamui_lagoon_vaults() -> None:
    """Attribute Kamui's unbranded Lagoon vault contracts by address."""

    assert identify_curator(1, "", "Stable Vault", "0xcda323c2df692d989b24ba51d0acca924cf9a344", "lagoon-finance") == "kamui"


def test_identify_supported_tokenised_fund_curators() -> None:
    """Export the underlying fund manager instead of its tokenisation platform."""

    expected = {
        **{key: curator.curator_slug for key, curator in ASSETO_CURATORS.items()},
        **{key: product.curator_slug for key, product in LIBEARA_PRODUCTS.items()},
        **{(chain_id, token): FILQ_CURATOR_SLUG for chain_id, tokens in SYGNUM_PRODUCTS_BY_CHAIN.items() for token in tokens},
        (FDIT_ETHEREUM.chain_id, FDIT_ETHEREUM.token): "fidelity",
        (CASHX_ETHEREUM.chain_id, CASHX_ETHEREUM.token): "blackrock",
    }

    for (chain_id, address), expected_slug in expected.items():
        slug = identify_curator(
            chain_id=chain_id,
            vault_token_symbol="",
            vault_name="",
            vault_address=address,
            protocol_slug="tokenised-fund-platform",
        )

        assert slug == expected_slug, (chain_id, address)

    assert (ASSETO_AOABT_HASHKEY.chain_id, ASSETO_AOABT_HASHKEY.token) not in ASSETO_CURATORS
    assert not is_protocol_curator(FILQ_CURATOR_SLUG)
    assert not is_protocol_curator("sygnum")
    filq_chain_id, filq_token = next((chain_id, token) for chain_id, tokens in SYGNUM_PRODUCTS_BY_CHAIN.items() for token in tokens)
    assert identify_curator(filq_chain_id, "FILQ", "FILQ", filq_token, "sygnum", declared_curator_slug="sygnum") == FILQ_CURATOR_SLUG


def test_identify_curator_uses_reviewed_adapter_declaration() -> None:
    """Use adapter attribution when an address needs no correction override."""

    assert (
        identify_curator(
            chain_id=1,
            vault_token_symbol="TEST",
            vault_name="Unbranded tokenised fund",
            vault_address="0x0000000000000000000000000000000000000001",
            protocol_slug="tokenisation-platform",
            declared_curator_slug="wellington-management",
        )
        == "wellington-management"
    )


def test_identify_securitize_fund_curators() -> None:
    """Map high-value DSToken funds to their asset-manager curators."""

    assert identify_curator(1, "", "Securitize DSToken", "0x7712c34205737192402172409a8f7ccef8aa2aec", "securitize") == "blackrock"


def test_curator_index_has_unique_slugs_and_resolves_brandmarks() -> None:
    """Publish a unique curator index with logo URLs that resolve to published slugs.

    A published themed logo needs a generic variant because the curator
    page header uses that variant, including for protocol curators and aliases.
    Inherited logo URLs must belong to a slug that the curator export publishes.

    :return: None after checking the exported curator index.
    """
    curators = build_curator_index(public_url="https://example.invalid")
    missing = [curator["slug"] for curator in curators if any(curator["logos"].values()) and not curator["logos"]["generic"]]
    assert not missing, f"Curators with logos but no generic variant: {', '.join(missing)}"

    published_slugs = {curator["slug"] for curator in curators}
    assert len(curators) == len(published_slugs), "Duplicate curator slugs in the public index"
    logo_slugs = {curator["logos"]["generic"].rsplit("/", 2)[-2] for curator in curators if curator["logos"]["generic"]}
    assert logo_slugs <= published_slugs, f"Generic logo URLs point to unpublished curator slugs: {', '.join(sorted(logo_slugs - published_slugs))}"


def test_identify_yearn_as_protocol_curator() -> None:
    """Identify every Yearn protocol vault as Yearn-curated.

    The `yearn` protocol slug is blanket-curated: individual vault names do
    not need to carry the Yearn brand for the curator attribution to apply.
    """

    slug = identify_curator(
        chain_id=1,
        vault_token_symbol="yrnUSDC",
        vault_name="Unbranded USDC strategy",
        vault_address="0x0000000000000000000000000000000000000001",
        protocol_slug="yearn",
    )

    assert slug == "yearn"
    assert is_protocol_curator(slug)


def test_identify_felix_vault() -> None:
    """Felix Morpho vault names resolve to the Felix curator.

    Felix is a Morpho-verified curator on HyperEVM.  Although Anthias Labs
    acts as risk curator/allocator/guardian for Felix vaults, vault names
    use the Felix brand and are now mapped to the felix feeder slug.
    """

    slug = identify_curator(
        chain_id=999,
        vault_token_symbol="feUSDC",
        vault_name="Felix USDC",
        vault_address="0x8a862fd6c12f9ad34c9c2ff45ab2b6712e8cea27",
        protocol_slug="morpho",
    )

    assert slug == "felix"


def test_identify_apollo_ember_acred_vault() -> None:
    """Keep Apollo's Ember ACRED identity distinct from Apollo Crypto."""
    slug = identify_curator(
        chain_id=1,
        vault_token_symbol="eACRED",
        vault_name="Ember Apollo ACRED",
        vault_address="0x2b13311fd553e74b421d4ccc96e348f71e179dcf",
        protocol_slug="ember",
    )

    assert slug == "apollo"


def test_identify_edge_capital_midas_medge_vaults() -> None:
    """Resolve every deployed Midas mEDGE product to the Edge Capital alias.

    Midas names Edge Capital as mEDGE's risk advisor.  The detection is based
    on the exact product name, rather than an address list, because mEDGE is
    deployed on multiple chains and may be deployed on additional ones later.
    """

    medge_products = [product for product in iter_midas_registry_products() if product.symbol == "mEDGE"]

    assert medge_products
    for product in medge_products:
        assert product.token is not None
        slug = identify_curator(
            chain_id=product.chain_id,
            vault_token_symbol=product.symbol,
            vault_name=f"Midas {product.symbol}",
            vault_address=product.token,
            protocol_slug="midas",
        )

        assert slug == "edge-capital", f"{product.network} mEDGE resolved to {slug!r}"

    # Keep the product match exact: ``mEDGE`` must not also claim a similarly
    # named future Midas product.
    assert (
        identify_curator(
            chain_id=1,
            vault_token_symbol="mEDGES",
            vault_name="Midas mEDGES",
            vault_address="0x0000000000000000000000000000000000000013",
            protocol_slug="midas",
        )
        != "edge-capital"
    )


def test_identify_alphagrowth_vault() -> None:
    """AlphaGrowth Euler vault names resolve to the AlphaGrowth curator."""

    slug = identify_curator(
        chain_id=8453,
        vault_token_symbol="agUSDC",
        vault_name="AlphaGrowth USDC Base Vault",
        vault_address="0x4c1aeda9b43efcf1da1d1755b18802aabe90f61e",
        protocol_slug="euler",
    )

    assert slug == "alphagrowth"


def test_identify_ipor_curator_by_atomist_metadata() -> None:
    """IPOR manager names resolve by exact ``ipor-atomist`` YAML metadata."""

    slug = identify_curator(
        chain_id=1,
        vault_token_symbol="",
        vault_name="Prime HELOC Loop",
        vault_address="0x0000000000000000000000000000000000000009",
        protocol_slug="ipor-fusion",
        manager_name="TAU Labs",
    )

    assert slug == "tau"


@pytest.mark.parametrize(("chain_id", "expected"), [(8453, "tau"), (1, None)])
def test_identify_tokenized_stocks_yield_without_cached_atomist(chain_id: int, expected: str | None) -> None:
    """Attribute the reviewed Base deployment when older scan rows lack an atomist."""
    assert (
        identify_curator(
            chain_id=chain_id,
            vault_token_symbol="TAUTSYV",
            vault_name="Tokenized Stocks Yield",
            vault_address="0xB05aAB0b437a2776F84faE6EAD990420BE6FE98D",
            protocol_slug="ipor-fusion",
            manager_name=None,
        )
        == expected
    )


@pytest.mark.parametrize(
    ("chain_id", "vault_address", "vault_name", "expected"),
    [
        (8453, "0x50ccb7301c14e484019a0f2de0732ed5c9557cbf", "RWA hub Vault 1", "rhas"),
        (8453, "0x0e0a94f5649340dcfb970c72e0eb11d029903242", "Marco's_Private_Vault", "marco"),
        (1, "0x0e0a94f5649340dcfb970c72e0eb11d029903242", "Marco's Private Vault", None),
        (8453, "0x1b75f2074a2c07415e148d26f3618d8f44b3a0e9", "moUSD", "harvest"),
        (747474, "0x94ff40197900a6ea5d9d63c691d89e70ac1343d6", "AlphaYields avKAT", "alphayields"),
        (747474, "0x59bf82ec4cf11a6f09657da38a32126a712ba419", "AlphaYields KAT", None),
        (1, "0xdcd8cb1e2ba62faef6c4c258508d7d959e5f3408", "Ensuro IPOR Vault", "ensuro"),
        (1, "0xb7e559c5215cd093e284e6788bd7d145e11264ff", "HYPE Basis USDC", "sentinel"),
        (1, "0x888e1d3c509c80e24cab8a4872e164b7e5a6eb10", "TESS USDC Ethena Loop Vault", "tesseract"),
        (1, "0x61b1eb620613890daa2763a4f59df38e46832ef4", "wBTC Debt Vault Loop sUSDe PYUSD", "tesseract"),
        (8453, "0x3e212f136244465d8e524fb658e6daa1fb0593bf", "TESS cbETH (Base) Loop Vault", "tesseract"),
        (1, "0x3e212f136244465d8e524fb658e6daa1fb0593bf", "TESS cbETH (Base) Loop Vault", None),
    ],
)
def test_identify_reviewed_ipor_vaults(chain_id: int, vault_address: str, vault_name: str, expected: str | None) -> None:
    """Use reviewed deployments when a name lacks the manager or includes another brand."""
    assert identify_curator(chain_id, "", vault_name, vault_address, "ipor-fusion") == expected


def test_protocol_manager_metadata_precedes_ordinary_vault_name_match() -> None:
    """Exact protocol manager metadata wins over non-priority vault-name matches."""

    slug = identify_curator(
        chain_id=146,
        vault_token_symbol="",
        vault_name="Gauntlet Sonic USDC Market",
        vault_address="0x0000000000000000000000000000000000000010",
        protocol_slug="euler",
        manager_name="mev-capital",
    )

    assert slug == "mev-capital"


def test_identify_upshift_curators_by_strategist_metadata() -> None:
    """Upshift strategist display names resolve through exact YAML metadata."""

    expected_curators = {
        "MNNC Group": "monarq",
        "Upshift Test Strategist": "upshift",
    }

    for strategist_name, expected_slug in expected_curators.items():
        slug = identify_curator(
            chain_id=1,
            vault_token_symbol="",
            vault_name="",
            vault_address="0x0000000000000000000000000000000000000001",
            protocol_slug="upshift",
            manager_name=strategist_name,
        )

        assert slug == expected_slug, strategist_name

    assert (
        identify_curator(
            chain_id=143,
            vault_token_symbol="",
            vault_name="",
            vault_address="0x792C7c5fB5C996E588b9F4A5FB201C79974e267C",
            protocol_slug="upshift",
            manager_name="Qualia, Ergonia",
        )
        == "qualia"
    )


def test_identify_curator_tolerates_none_manager_name() -> None:
    """Unknown manager names can be passed as ``None``."""

    slug = identify_curator(
        chain_id=1,
        vault_token_symbol="",
        vault_name="Unbranded USDC Market",
        vault_address="0x0000000000000000000000000000000000000011",
        protocol_slug="morpho",
        manager_name=None,
    )

    assert slug is None


def test_identify_morpho_curator_by_curator_metadata() -> None:
    """Morpho manager names resolve by exact ``morpho-curator`` YAML metadata."""

    slug = identify_curator(
        chain_id=1,
        vault_token_symbol="",
        vault_name="USDC Prime",
        vault_address="0x0000000000000000000000000000000000000007",
        protocol_slug="morpho",
        manager_name="Gauntlet",
    )

    assert slug == "gauntlet"


def test_identify_growi_lending_vault_by_address_override() -> None:
    """Map Growi's unbranded HyperEVM Morpho Vault V2 to its curator.

    The explicit address rule preserves Growi attribution if the vault's
    display name or share-token symbol later changes.
    """

    slug = identify_curator(
        chain_id=999,
        vault_token_symbol="GWUSDC1-HL",
        vault_name="USDC Core",
        vault_address="0x54E24C904CfC563Af7A1EE9DfAF1354d034e44e4",
        protocol_slug="morpho",
    )

    assert slug == "growi-finance"


def test_identify_m11_credit_curator() -> None:
    """M11 Credit resolves from Morpho manager metadata and M11C vault names."""

    slug = identify_curator(
        chain_id=1,
        vault_token_symbol="",
        vault_name="Level lvlUSD",
        vault_address="0x2c3cc1c02856894345797cf6ee76ae76ac0f4031",
        protocol_slug="morpho",
        manager_name="M11C",
    )

    assert slug == "m11-credit"

    slug = identify_curator(
        chain_id=1,
        vault_token_symbol="",
        vault_name="M11C Level lvlUSD",
        vault_address="0x2c3cc1c02856894345797cf6ee76ae76ac0f4031",
        protocol_slug="morpho",
    )

    assert slug == "m11-credit"


def test_identify_lagoon_curator_by_curator_metadata() -> None:
    """Lagoon manager names resolve by exact ``lagoon-curator`` YAML metadata."""

    slug = identify_curator(
        chain_id=1,
        vault_token_symbol="",
        vault_name="Stablecoin Fund",
        vault_address="0x0000000000000000000000000000000000000008",
        protocol_slug="lagoon-finance",
        manager_name="DAMM Capital",
    )

    assert slug == "damm-capital"

    slug = identify_curator(
        chain_id=8453,
        vault_token_symbol="",
        vault_name="722Capital-USDC",
        vault_address="0xb09f761cb13baca8ec087ac476647361b6314f98",
        protocol_slug="lagoon-finance",
        manager_name="722 Capital",
    )

    assert slug == "722-capital"

    # Lagoon returns co-curator display names as a comma-separated string.
    # The export has one curator field, so preserve the API's first identity.
    slug = identify_curator(
        chain_id=1,
        vault_token_symbol="",
        vault_name="stETH Redemption Carry",
        vault_address="0x2746f31096f23670caf4043f8b30d8d02405a257",
        protocol_slug="lagoon-finance",
        manager_name="Ellen Capital, \N{GREEK SMALL LETTER SIGMA}-Labs",
    )
    assert slug == "ellen-capital"


def test_identify_sigma_labs_vault_without_manager_name() -> None:
    """Resolve a documented alpha vault even when Lagoon supplies no curator."""

    address = "0x0F30D4CC24024E51BEE5E7805BC7F3E6A88EA59F"
    assert identify_curator(42161, "cssaUSDC", "Cross-Sectional Statistical Arbitrage", address, "lagoon-finance") == "sigma-labs"
    assert identify_curator(1, "cssaUSDC", "Cross-Sectional Statistical Arbitrage", address, "lagoon-finance") is None
    for spelling in ("Sigma Labs", "\N{GREEK SMALL LETTER SIGMA}-Labs"):
        assert identify_curator(1, "", f"{spelling} vault", address, "lagoon-finance") == "sigma-labs"


def test_identify_t3tris_curator_by_curator_metadata() -> None:
    """T3tris manager names resolve by exact ``t3tris-curator`` YAML metadata."""

    slug = identify_curator(
        chain_id=42161,
        vault_token_symbol="",
        vault_name="First - USDC",
        vault_address="0x98e43a491a464f0886bc5e57207c340bbed0d01f",
        protocol_slug="t3tris",
        manager_name="First Capital",
    )

    assert slug == "first-capital"


def test_identify_asseto_curator_by_priority_partner_role() -> None:
    """Asseto investment manager/advisor names resolve through curator YAML."""

    assert identify_curator(1, "", "", "0x0", "asseto", "CMS Asset Management (HK)") == "cms-asset-management-hk"
    assert identify_curator(1, "", "", "0x0", "asseto", "Changfeng Asset Management Limited") == "changfeng-asset-management"
    assert identify_curator(1, "", "", "0x0", "asseto", "DL Holdings") == "dl-holdings"
    assert identify_curator(1, "", "", "0x0", "asseto", "Four Seasons") == "four-seasons"
    assert identify_curator(1, "", "", "0x0", "asseto", "DFZQ / Orient Securities International") == "dfzq"


def test_identify_rockawayx_dashboard_vaults_by_address() -> None:
    """RockawayX Dune dashboard vaults resolve by exact address.

    Some RockawayX curated vaults carry partner or asset names instead of the
    RockawayX brand, and two Midas Prime Morpho vaults would otherwise resolve
    to the Midas curator by fuzzy matching. The address override preserves the
    dashboard's curator assignment.

    1. Resolve all EVM rows found on the RockawayX Dune dashboard.
    2. Confirm co-branded and partner rows are overridden to RockawayX.
    """

    cases = [
        (1, "Tori Ecosystem Vault", "0xcd69123b3FBBfC666E1f6a501da27B564C00De54", "upshift"),
        (1, "Upshift ctUSD", "0xc87DBBB8C67e4F19fCD2E297c05937567b2572Ce", "upshift"),
        (1329, "Feather PYUSD0", "0x6137dcfdd3c83fe2922b1cba4105d2e92b327a06", "feather"),
        (1, "Y10K", "0x953972ea0C1703c58F09FB6fD2477Fdcf0FEe074", "ember"),
        (1, "Huma USDC Main", "0x8aC91877b93330f52b2979a31a4879506021475c", "morpho"),
        (1, "RockawayX YIELD USDC", "0xE0181090c22579B6A217f1522cbf8c9f1F0C1965", "morpho"),
        (1, "mROX", "0x67E1F506B148d0Fc95a4E3fFb49068ceB6855c05", "midas"),
        (1, "OnRe Core Vault", "0x0F0a9d3F0bc6006143c96E6995572b51413CB3c4", "accountable"),
        (1, "OnRe Core Vault", "0xb9c317cAE7dd05eCb0c0925020e529934c96f84D", "accountable"),
        (1, "RockawayX wETH", "0x64C18DCC4Ccb3b8D27877a4aeBB4C3126CB39cB9", "morpho"),
        (56, "RockawayX YIELD PT", "0xb5a30e1fa2cf3c8dea882124b3ab5a47a27c5dd2", "lista"),
        (1, "Figure USDC Main", "0xd65d6E8dbC3Cd3D12418199E6f4014dB3aaa0097", "morpho"),
        (1, "RockawayX PRIME USDC", "0x5f829B1B473cBA86838E1B7BB7E144DbDE228e21", "morpho"),
        (1, "Midas USDC Prime (Ethereum)", "0xe99A27169c2aA26a8f2757949d09Fa3f9A8f0B3B", "morpho"),
        (8453, "Midas USDC Prime (Base)", "0xAE4181CFB5aaA08bbE77d269c6B595672b9F9Edc", "morpho"),
    ]

    for chain_id, vault_name, vault_address, protocol_slug in cases:
        slug = identify_curator(
            chain_id=chain_id,
            vault_token_symbol="",
            vault_name=vault_name,
            vault_address=vault_address,
            protocol_slug=protocol_slug,
        )
        assert slug == "rockawayx", f"{vault_name!r} resolved to {slug!r}"


def test_identify_jpmorgan_jltxx_by_address() -> None:
    """JLTXX resolves to J.P. Morgan by exact contract address."""

    slug = identify_curator(
        chain_id=1,
        vault_token_symbol="JLTXX",
        vault_name="JPMorgan OnChain Liquidity-Token Money Market Fund",
        vault_address="0x09864f52B035AE22eE739dFa5c748fA080D07bD8",
        protocol_slug="kinexys",
    )

    assert slug == "jpmorgan"
    assert not is_protocol_curator("jpmorgan")


def test_identify_superstate_ustb_by_address() -> None:
    """Resolve USTB to its Superstate curator metadata."""

    slug = identify_curator(
        chain_id=1,
        vault_token_symbol="USTB",
        vault_name="Superstate Short Duration US Government Securities Fund",
        vault_address="0x43415eb6ff9db7e26a15b704e7a3edce97d31c4e",
        protocol_slug="superstate",
    )

    assert slug == "superstate"
    assert not is_protocol_curator("superstate")


def test_identify_ondo_usdy_as_protocol_curator() -> None:
    """Resolve USDY to Ondo acting as its own protocol curator."""

    slug = identify_curator(
        chain_id=1,
        vault_token_symbol="USDY",
        vault_name="Ondo U.S. Dollar Yield",
        vault_address="0x96F6eF951840721AdBF46Ac996b59E0235CB985C",
        protocol_slug="ondo",
    )

    assert slug == "ondo"
    assert is_protocol_curator("ondo")


def test_identify_morini_capital_vaults_by_address() -> None:
    """Resolve Morini Capital's curated vaults by exact address.

    Morini's branding is not part of every vault name, so the mappings must
    stay address-scoped across Accountable and Midas infrastructure.
    """

    cases = [
        ("aFXArbUSDTRY", "Morini FXArbUSDTRY", "0x99351BaEd3d8aB544CCb08aF96A105910fdA71E7", "accountable"),
        ("StockMarketTRBasisTrade", "Morini StockMarketTRBasisTrade Vault", "0x827Ce7E8e35861D9Ac7fE002755767b695A5594a", "midas"),
        ("CarryTradeUSDTRYLeverage", "Morini CarryTradeUSDTRYLeverage Vault", "0x2bf11d2E04Bc40daa95c24B8b90EC4F5c57Dd326", "midas"),
    ]

    for vault_token_symbol, vault_name, vault_address, protocol_slug in cases:
        slug = identify_curator(
            chain_id=1,
            vault_token_symbol=vault_token_symbol,
            vault_name=vault_name,
            vault_address=vault_address,
            protocol_slug=protocol_slug,
        )
        assert slug == "morini-capital", f"{vault_name!r} resolved to {slug!r}"


def test_identify_accountable_curators_by_public_company_metadata() -> None:
    """Resolve a padded company name and fall back when the provider supplies a placeholder."""

    cases = [
        ("Neutrl Ecosystem Vault", "Neutrl ", "neutrl"),
        # The provider's placeholder company name leaves the vault title as the fallback.
        ("K3 Capital Credit", "Name Template", "k3-capital"),
    ]

    for vault_name, company_name, expected_slug in cases:
        slug = identify_curator(
            chain_id=143,
            vault_token_symbol="",
            vault_name=vault_name,
            vault_address="0x0",
            protocol_slug="accountable",
            manager_name=company_name,
        )
        assert slug == expected_slug, f"{vault_name!r} resolved to {slug!r}"


def test_identify_neutral_trade_autopilot_curator() -> None:
    """Attribute Neutral Trade's Autopilot feeders to Neutral Trade, not IPOR.

    1. Resolve the Ethereum and Monad Accountable deployments, with and
       without Accountable's manager name.
    2. Keep Harvest's IPOR Fusion "Autopilot" vaults on the IPOR pattern.
    3. Attribute the Neutral Trade-distributed Meridian vault to Kappa Lab.
    """

    # 1. Resolve both Accountable deployments, with and without the manager name.
    for chain_id, vault_address, manager_name in (
        (1, "0x909dadbca7955614a455d9e7447ad4adb4902c8e", "Neutral Trade"),
        (143, "0xaabab7598be3c4fe58c593e73c2f5934b73b573e", None),
    ):
        slug = identify_curator(
            chain_id=chain_id,
            vault_token_symbol="NTA",
            vault_name="Neutral Trade Autopilot",
            vault_address=vault_address,
            protocol_slug="accountable",
            manager_name=manager_name,
        )
        assert slug == "neutral-trade"

    # 2. Keep Harvest's IPOR Fusion Autopilot attribution unchanged.
    slug = identify_curator(
        chain_id=8453,
        vault_token_symbol="bAutopilot_USDC",
        vault_name="Autopilot USDC Base",
        vault_address="0x0d877dc7c8fa3ad980dfdb18b48ec9f8768359c4",
        protocol_slug="ipor-fusion",
    )
    assert slug == "ipor"

    # 3. Attribute Meridian to Kappa Lab despite the co-branded manager name.
    slug = identify_curator(
        chain_id=4663,
        vault_token_symbol="MLP",
        vault_name="Meridian Liquidity Provider",
        vault_address="0x24b84023c8e4da635be228c380c09bfe5271bf9d",
        protocol_slug="accountable",
        manager_name="Meridian x Kappa x Neutral Trade",
    )
    assert slug == "kappa-lab"


def test_identify_ryllo_curator() -> None:
    """Recognise reviewed Ryllo branding when the Accountable manager field is absent."""
    assert identify_curator(143, "RYLG", "Glasgow Cosmic by Ryllo", "0x899e270df335287f687fdac8a9089059b042044f", "accountable") == "ryllo"


def test_identify_symbiotic_curators_by_official_metadata() -> None:
    """Resolve reviewed Symbiotic curator names without relying on vault branding."""
    assert identify_curator(1, "", "Unbranded vault", "0x0", "symbiotic", manager_name="Re7 Labs") == "re7-labs"


def test_identify_smokehouse_as_steakhouse_financial() -> None:
    """Smokehouse vault names resolve to Steakhouse Financial."""

    slug = identify_curator(
        chain_id=1,
        vault_token_symbol="smokeUSDC",
        vault_name="Trust Wallet Morpho Smokehouse USDC",
        vault_address="0x0000000000000000000000000000000000000001",
        protocol_slug="morpho",
    )

    assert slug == "steakhouse-financial"


def test_identify_listed_arc_vault_without_cached_manager_name() -> None:
    """Route the verified Arc deployment even when older scans lack manager metadata."""
    address = "0x6bdfe1165d5165808d02de05969c9a19e9b7cf30"
    assert identify_curator(5042, "USDC", "Vault", address, "morpho") == "dialectic"
    assert identify_curator(1, "USDC", "Vault", address, "morpho") is None
    assert identify_curator(5042, "USDC", "Arc Test 2", "0x0", "morpho") is None


def test_identify_3f_steakhouse_usdc_by_address_override() -> None:
    """Attribute 3F's co-branded vault without changing Steakhouse's other vaults."""

    slug = identify_curator(
        chain_id=1,
        vault_token_symbol="3F-steakUSDC",
        vault_name="3F x Steakhouse USDC",
        vault_address="0xBEEf3f3A04e28895f3D5163d910474901981183D",
        protocol_slug="morpho",
        manager_name="Steakhouse Financial",
    )

    assert slug == "3f"


def test_identify_telosc_short_name() -> None:
    """TelosC vault names resolve to Telos Consilium."""

    slug = identify_curator(
        chain_id=1,
        vault_token_symbol="eulerUSDC",
        vault_name="TelosC Stream 3",
        vault_address="0x0000000000000000000000000000000000000002",
        protocol_slug="euler",
    )

    assert slug == "telosc"


def test_identify_kappa_lab_fire_liquidity_provider() -> None:
    """Fire Liquidity Provider and renamed FLP vault names resolve to Kappa Lab.

    1. The full "Fire Liquidity Provider" name resolves to Kappa Lab.
    2. The closed Hibachi vault renamed to "FLP - Closed" still resolves via
       the short "FLP" pattern.
    """

    # 1. Full name resolves to Kappa Lab
    slug = identify_curator(
        chain_id=9999,
        vault_token_symbol="FLP",
        vault_name="Fire Liquidity Provider",
        vault_address="hibachi:vault:4",
        protocol_slug="hibachi",
    )

    assert slug == "kappa-lab"

    # 2. Renamed "FLP - Closed" vault still resolves via the short pattern
    slug = identify_curator(
        chain_id=9999,
        vault_token_symbol="FLP",
        vault_name="FLP - Closed",
        vault_address="hibachi:vault:3",
        protocol_slug="hibachi",
    )

    assert slug == "kappa-lab"


def test_identify_frax_protocol_vaults() -> None:
    """Only identified Frax protocol vaults resolve to Frax Finance."""

    cases = (
        ("frax", "FRAX (LDO) - 29"),
        ("frax-finance", "Staked FRAX"),
    )
    for protocol_slug, vault_name in cases:
        slug = identify_curator(
            chain_id=1,
            vault_token_symbol="",
            vault_name=vault_name,
            vault_address="0x0000000000000000000000000000000000000005",
            protocol_slug=protocol_slug,
        )

        assert slug == "frax-finance", f"{vault_name!r} -> {slug!r}"
        assert is_protocol_curator(slug)

    assert load_curator_map()["frax-finance"]["protocol_curator"] is True


def test_frax_asset_names_do_not_create_frax_curator_attribution() -> None:
    """Third-party vaults using Frax assets retain their actual curator."""

    cases = (
        ("euler", "Euler Yield frxUSD", "", None),
        ("concrete", "Stable Frax USD Pre-Deposit", "", None),
        ("morpho", "Stake DAO frxUSD V2", "", "stake-dao"),
        ("morpho", "Alpha Frax USD Enhanced V2", "", None),
        ("morpho", "Steakhouse Prime frxUSD", "Steakhouse Financial", "steakhouse-financial"),
    )
    for protocol_slug, vault_name, manager_name, expected_slug in cases:
        slug = identify_curator(
            chain_id=1,
            vault_token_symbol="",
            vault_name=vault_name,
            vault_address="0x0000000000000000000000000000000000000005",
            protocol_slug=protocol_slug,
            manager_name=manager_name,
        )

        assert slug != "frax-finance", f"{vault_name!r} was incorrectly attributed to Frax"
        assert slug == expected_slug, f"{vault_name!r} -> {slug!r}"

    additional_third_party_cases = (
        ("sturdy", "Sturdy crvUSD/Yearn Curve FRAX-crvUSD LP silo"),
        ("sommelier", "FRAXIMAL"),
        ("sentiment", "LFrax"),
        ("rebalance", "Rebalance FRAX"),
        ("premia", "Short Volatility - FXS/FRAX-P"),
        ("aave", "ERC4626-Wrapped Aave v3 FRAX"),
    )
    for protocol_slug, vault_name in additional_third_party_cases:
        slug = identify_curator(
            chain_id=1,
            vault_token_symbol="",
            vault_name=vault_name,
            vault_address="0x0000000000000000000000000000000000000005",
            protocol_slug=protocol_slug,
        )

        assert slug != "frax-finance", f"{vault_name!r} was incorrectly attributed to Frax"


def test_frax_asset_name_does_not_override_manager_name() -> None:
    """A Frax asset name does not override third-party manager metadata."""

    slug = identify_curator(
        chain_id=1,
        vault_token_symbol="",
        vault_name="Steakhouse Prime frxUSD",
        vault_address="0x0000000000000000000000000000000000000005",
        protocol_slug="morpho",
        manager_name="Steakhouse Financial",
    )

    assert slug == "steakhouse-financial"


def test_identify_gains_network_protocol_curator() -> None:
    """Gains Network protocol vaults resolve to the exported protocol slug."""

    slug = identify_curator(
        chain_id=42161,
        vault_token_symbol="gDAI",
        vault_name="gDAI",
        vault_address="0xd85e038593d7a098614721eae955ec2022b9b91b",
        protocol_slug="gains-network",
    )

    assert slug == "gains-network"
    assert is_protocol_curator("gains-network")


def test_identify_arcus_protocol_curator() -> None:
    """Arcus pTokens resolve to Arcus as the protocol-operated curator."""

    slug = identify_curator(
        chain_id=4663,
        vault_token_symbol="pHOOD3x",
        vault_name="HOOD (3x Long)",
        vault_address="0xe24cabdf76dd1c2576049167eb1755c84b985c36",
        protocol_slug="arcus",
    )

    assert slug == "arcus"
    assert is_protocol_curator(slug)


def test_identify_legacy_gtrade_as_gains_network() -> None:
    """Legacy gTrade protocol slug resolves to Gains Network."""

    slug = identify_curator(
        chain_id=42161,
        vault_token_symbol="gDAI",
        vault_name="gDAI",
        vault_address="0xd85e038593d7a098614721eae955ec2022b9b91b",
        protocol_slug="gtrade",
    )

    assert slug == "gains-network"


def test_identify_grvt_glp_protocol_curator() -> None:
    """GRVT in-house market maker GLP resolves to the GRVT protocol curator.

    The GLP (Grvt Liquidity Provider) is GRVT's own market making vault,
    identified by its synthetic system vault address and classified as a
    protocol-managed curator rather than a third-party manager.

    1. Identify the GLP vault by its system vault address.
    2. Confirm it resolves to the ``grvt`` protocol curator.
    3. Confirm protocol-curator classification and display name.
    """

    # 1. GLP synthetic address is the lowercased GRVT vault_id
    slug = identify_curator(
        chain_id=325,
        vault_token_symbol="GLP",
        vault_name="Grvt Liquidity Provider (GLP)",
        vault_address="vlt:34dtzyg6lhkgm49je5aabi9tebw",
        protocol_slug="grvt",
        manager_name="Grvt",
    )

    # 2. Resolves to the GRVT protocol curator slug
    assert slug == "grvt"

    # 3. Classified as protocol-managed with a display name
    assert is_protocol_curator("grvt")


def test_identify_lighter_xlp_protocol_curator() -> None:
    """Lighter experimental system pool XLP resolves to the Lighter protocol curator.

    The XLP (Experimental Liquidity Provider) is a protocol-run Lighter
    pool for experimental markets and is treated like the LLP system pool.

    1. Identify the XLP pool by its synthetic system pool address.
    2. Confirm it resolves to the ``lighter`` protocol curator.
    3. Confirm protocol-curator classification.
    """

    # 1. XLP synthetic pool address (account_index 281474976680784)
    slug = identify_curator(
        chain_id=9998,
        vault_token_symbol="XLP",
        vault_name="Experimental Liquidity Provider (XLP)",
        vault_address="lighter-pool-281474976680784",
        protocol_slug="lighter",
    )

    # 2. Resolves to the Lighter protocol curator slug
    assert slug == "lighter"

    # 3. Classified as protocol-managed
    assert is_protocol_curator("lighter")


def test_identify_grvt_curator_by_manager_name() -> None:
    """GRVT third-party curators are detected from the manager name.

    GRVT brands the curator in a separate manager field while the vault
    name holds only the strategy name, so curator detection must match
    against the manager name.

    1. Identify a GRVT vault whose brand is only in the manager name.
    2. Confirm it resolves to the third-party curator, not a protocol one.
    """

    # 1. Vault name is the strategy; manager carries the curator brand
    slug = identify_curator(
        chain_id=325,
        vault_token_symbol="Ethereum M",
        vault_name="Ethereum Moving Average Long/Short",
        vault_address="vlt:abc123",
        protocol_slug="grvt",
        manager_name="Gerhard - Bitcoin Strategy",
    )

    # 2. Resolves to the third-party Gerhard curator
    assert slug == "gerhard-bitcoin-strategy"
    assert not is_protocol_curator("gerhard-bitcoin-strategy")


def test_identify_lighter_pmalt_pool_curator() -> None:
    """Lighter third-party pool operators are detected from the pool name.

    Lighter pool names embed the operator brand, so name matching alone
    resolves third-party operators such as pmalt.

    1. Identify a Lighter pool by its operator-branded name.
    2. Confirm it resolves to the third-party curator.
    """

    # 1. Lighter pool name carries the operator brand
    slug = identify_curator(
        chain_id=9998,
        vault_token_symbol="pmalt",
        vault_name="pmalt",
        vault_address="lighter-pool-281474976552918",
        protocol_slug="lighter",
    )

    # 2. Resolves to the pmalt curator
    assert slug == "pmalt"


def test_identify_lighter_dima_pools_curator() -> None:
    """Resolve Dima's native pool ID despite the competing Systematic Strategies brand."""
    assert identify_curator(9998, "", "[Systematic Strategies] Long / Short Bot", "lighter-pool-281474976549878", "lighter") == "dima-quant"


def test_identify_vault_name_sweep_curators() -> None:
    """Resolve YAML names and explicit aliases while excluding calendar-month collisions."""

    assert identify_curator(1, "", "Coinshift USDC", "0x0", "morpho") == "coinshift"
    assert identify_curator(1, "", "Keyring zkVerified Cluster", "0x0", "euler") == "keyring-network"

    assert identify_curator(1, "", "Der USDC", "0x0", "lagoon-finance") == "der"

    assert identify_curator(1, "", "Prize imToken August Campaign", "0x0", "morpho") is None


def test_identify_hypertwin_copy_vault() -> None:
    """Attribute the separately operated HyperTwin copy vault to HyperTwin.

    The name mentions Growi HF only because HyperTwin copies that strategy at
    twice the leverage.  Its own brand must take precedence over Growi Finance.
    """

    slug = identify_curator(
        chain_id=9999,
        vault_token_symbol="HyperTwin",
        vault_name="HyperTwin - Growi HF 2x",
        vault_address="0x15be61aef0ea4e4dc93c79b668f26b3f1be75a66",
        protocol_slug="hyperliquid",
    )

    assert slug == "hypertwin"


def test_identify_axis_from_upshift_strategist() -> None:
    """Identify Axis from Upshift's strategist metadata for the Origin vault."""

    assert (
        identify_curator(
            chain_id=1,
            vault_token_symbol="ogUSDx",
            vault_name="Axis Origin USDx",
            vault_address="0xAD958C4c0c90bf0216e0f5472F074a9AB30f595F",
            protocol_slug="upshift",
            manager_name="Axis",
        )
        == "axis"
    )


def test_identify_veranta_protocol_curator() -> None:
    """Attribute the unified pool by protocol identity, independent of branding.

    The protocol operates its own liquidity pool. Naming another protocol's
    wrapper after Avantis or its receipt token is not curator evidence.

    :return: None; matching and strategy tags cover the reviewed deployment.
    """
    assert identify_curator(VERANTA_CHAIN_ID, "avUSDC", "Avantis USDC Vault", VERANTA_VAULT_ADDRESS, "veranta") == "veranta"
    assert is_protocol_curator("veranta")
    assert identify_curator(VERANTA_CHAIN_ID, "avUSDC", "Avantis USDC Wrapper", "0x" + "11" * 20, "morpho") is None
    assert identify_curator(VERANTA_CHAIN_ID, "avUSDC", "Unbranded Wrapper", "0x" + "11" * 20, "morpho", manager_name="Avantis") is None
    assert identify_curator(VERANTA_CHAIN_ID, "avUSDC", "Veranta USDC Wrapper", "0x" + "11" * 20, "morpho") is None
    assert identify_curator(VERANTA_CHAIN_ID, "avUSDC", "Unbranded Wrapper", "0x" + "11" * 20, "morpho", manager_name="Veranta") is None
    vault = VerantaVault(None, VaultSpec(VERANTA_CHAIN_ID, VERANTA_VAULT_ADDRESS))
    assert vault.get_strategy_tags() == {StrategyTag.liquidity_provider, StrategyTag.market_making, StrategyTag.perpetual_futures}


def test_identify_ember_curators_by_deployment() -> None:
    """Resolve reviewed products even with stale or unbranded catalogue names."""
    hilbert = "0x9f00c771253fb8d231c08b8d57390a989d48c938"
    zodiac = "0x9d753059f0abdd90b197f3be9d3cbc49bc01d31a"
    tulipa = "0xaa1d6fa2bc21d5518dcbb0fa37e07b44c9899d26"
    pharos = "0xc3aacb558afb635307b66fdb405188138576fc4c"

    assert identify_curator(1, "", "Unbranded vault", hilbert, "ember") == "hilbert-finance"
    assert identify_curator(143, "eTPLUS", "Zodiac Treasury Plus", zodiac.upper(), "ember", declared_curator_slug="epoch-rwa") == "epoch-digital-credit"
    assert identify_curator(42161, "", "Unbranded vault", zodiac, "ember") is None
    assert identify_curator(1, "tulPRWA", "Ember TulipaPRWA", tulipa, "ember") == "tulipa-capital"
    assert identify_curator(1, "pALPHA", "Ember Pharos Alpha", pharos, "ember") == "axil"
