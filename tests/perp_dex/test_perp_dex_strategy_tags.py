"""Tests for native perpetual DEX vault strategy classifications."""

import datetime
from collections.abc import Callable

import pytest
from eth_typing import HexAddress

from eth_defi.apex import tags as apex_tags
from eth_defi.apex.vault_data_export import create_apex_vault_row
from eth_defi.erc_4626.vault_protocol.morpho import tags as morpho_tags
from eth_defi.grvt import tags as grvt_tags
from eth_defi.grvt.vault_data_export import create_grvt_vault_row
from eth_defi.hibachi import tags as hibachi_tags
from eth_defi.hibachi.vault_data_export import create_hibachi_vault_row
from eth_defi.hyperliquid import tags as hyperliquid_tags
from eth_defi.hyperliquid.vault_data_export import create_hyperliquid_vault_row
from eth_defi.lighter import tags as lighter_tags
from eth_defi.lighter.vault_data_export import create_lighter_pool_row
from eth_defi.vault.strategy_tag import STRATEGY_TAG_METADATA, StrategyTag

EXPECTED_GRVT_VAULT_COUNT = 27
EXPECTED_LIGHTER_DIRECTIONAL_LEVERAGE_VAULT_COUNT = 194


def test_hyperneutral_native_export_strategy_tags() -> None:
    """Export HyperNeutral #1 with its maintained long-short classification.

    The native exporter must preserve the default perpetual-futures tag while
    adding the address-specific portfolio tag, regardless of address casing.

    :return: ``None`` after checking resolver and export output.
    """
    address = "0x8bb033130be354eed1110ce7228d7095f001d9fe"
    expected = {StrategyTag.staff_pick, StrategyTag.perpetual_futures, StrategyTag.algorithmic_trading, StrategyTag.long_short_portfolio, StrategyTag.diversified_low_exposure_long_short_portfolio, StrategyTag.unlevered_portfolio, StrategyTag.daily_rebalance}
    for variant in (address, address.upper()):
        _, row = create_hyperliquid_vault_row(HexAddress(variant), "HyperNeutral #1", None, 1_000, datetime.datetime(2026, 11, 14, tzinfo=datetime.UTC).replace(tzinfo=None))
        assert row["_strategy_tags"] == expected
        assert hyperliquid_tags.get_strategy_tags(variant) == expected
    hyperliquid_tags.get_strategy_tags(address).clear()
    assert hyperliquid_tags.get_strategy_tags(address) == expected


def test_rocksteady_native_export_strategy_tags() -> None:
    """Export RockSteady as a programmed perpetual futures strategy.

    Both address casing variants must use the maintained classification, and
    callers must not be able to mutate its source mapping through the result.

    :return: ``None`` after checking the native row and resolver output.
    """
    address = "0xd321ad79041bdad719ba5ff42fe950e1977df439"
    expected = {StrategyTag.perpetual_futures, StrategyTag.algorithmic_trading}
    for variant in (address, address.upper()):
        _, row = create_hyperliquid_vault_row(HexAddress(variant), "Agent RockSteady", None, 1_000, datetime.datetime(2026, 2, 3))  # noqa: DTZ001 - Repository timestamps use naive UTC.
        assert row["_strategy_tags"] == expected
        assert hyperliquid_tags.get_strategy_tags(variant) == expected
    hyperliquid_tags.get_strategy_tags(address).clear()
    assert hyperliquid_tags.get_strategy_tags(address) == expected
    assert hyperliquid_tags.get_strategy_tags("0x0000000000000000000000000000000000000001") == {StrategyTag.perpetual_futures}


def test_market_making_is_the_only_general_market_tag() -> None:
    """Canonicalise retired market-making tag values from old metadata."""
    assert StrategyTag("market_maker") is StrategyTag.market_making
    assert "market_maker" not in {tag.value for tag in StrategyTag}
    assert StrategyTag.market_making_clob.value == "market_making_clob"
    assert STRATEGY_TAG_METADATA[StrategyTag.market_making_clob]["label"] == "Orderbook market making"


def test_native_perp_dex_vault_rows_have_default_strategy_tag() -> None:
    """Native perp DEX exporters persist the perpetual-futures tag."""
    timestamp = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC).replace(tzinfo=None)
    _, apex = create_apex_vault_row(
        "test",
        name="ApeX test vault",
        description=None,
        tvl=1_000,
        share_count=1_000,
        created_at=timestamp,
        first_seen=timestamp,
        status="normal",
    )
    _, hyperliquid = create_hyperliquid_vault_row(
        "0x0000000000000000000000000000000000000001",
        "Hyperliquid test vault",
        None,
        1_000,
        timestamp,
    )
    _, grvt = create_grvt_vault_row("VLT:test", 1, "GRVT test vault", None, 1_000)
    _, hibachi = create_hibachi_vault_row(1, "HIB", "Hibachi test vault", None, 1_000)
    _, lighter = create_lighter_pool_row(1, "Lighter test pool", None, 1_000, timestamp)

    assert apex["_strategy_tags"] == {StrategyTag.discretionary_trading, StrategyTag.perpetual_futures}
    assert all(row["_strategy_tags"] == {StrategyTag.perpetual_futures} for row in (hyperliquid, grvt, hibachi, lighter))


def test_apex_official_vaults_are_market_making() -> None:
    """ApeX's official liquidation-fee vaults have their documented tags."""
    expected = {
        StrategyTag.liquidity_provider,
        StrategyTag.market_making,
        StrategyTag.market_making_clob,
        StrategyTag.perpetual_futures,
    }

    assert apex_tags.get_strategy_tags("apex-vault-10000") == expected
    assert apex_tags.get_strategy_tags("apex-vault-10001") == expected


def test_native_perp_dex_tag_mappings_add_to_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """Address-specific native tags supplement the perpetual-futures default."""
    tag_mappings = (
        (hyperliquid_tags, "0x0000000000000000000000000000000000000001"),
        (grvt_tags, "vlt:test"),
        (hibachi_tags, "hibachi-vault-1"),
        (lighter_tags, "lighter-pool-1"),
    )

    for module, address in tag_mappings:
        monkeypatch.setitem(module.STRATEGY_TAGS, address, {StrategyTag.delta_neutral})
        assert module.get_strategy_tags(address.upper()) == {StrategyTag.perpetual_futures, StrategyTag.delta_neutral}


def test_all_grvt_vaults_have_binary_execution_tag() -> None:
    """Every maintained GRVT vault has one algorithmic/discretionary tag."""
    execution_tags = {StrategyTag.algorithmic_trading, StrategyTag.discretionary_trading}

    assert len(grvt_tags.STRATEGY_TAGS) == EXPECTED_GRVT_VAULT_COUNT
    assert grvt_tags.NON_PERPETUAL_VAULTS <= grvt_tags.STRATEGY_TAGS.keys()

    for address, tags in grvt_tags.STRATEGY_TAGS.items():
        assert address == address.lower()
        assert len(tags & execution_tags) == 1
        expected_defaults = set() if address in grvt_tags.NON_PERPETUAL_VAULTS else {StrategyTag.perpetual_futures}
        assert grvt_tags.get_strategy_tags(address) == expected_defaults | tags


def test_grvt_rwa_bundle_vaults_do_not_receive_perpetual_futures_default() -> None:
    """Documented GRVT RWA bundle products opt out of the perp default."""
    for address in grvt_tags.NON_PERPETUAL_VAULTS:
        assert StrategyTag.perpetual_futures not in grvt_tags.get_strategy_tags(address)


def test_grvt_grid_vaults_are_grid_trading() -> None:
    """GRVT vaults with explicit grid descriptions receive the tag."""
    assert grvt_tags.get_strategy_tags("VLT:35jPjdfRWaEuJ0W7He4wI5vbOaG") == {
        StrategyTag.algorithmic_trading,
        StrategyTag.directional_trading,
        StrategyTag.grid_trading,
        StrategyTag.high_frequency_high_win_rate,
        StrategyTag.multistrategy,
        StrategyTag.perpetual_futures,
    }
    assert grvt_tags.get_strategy_tags("VLT:32Aef5QKjhKibVf8inQq9OQsYEP") == {
        StrategyTag.algorithmic_trading,
        StrategyTag.directional_trading,
        StrategyTag.grid_trading,
        StrategyTag.high_frequency_high_win_rate,
        StrategyTag.mean_reversion,
        StrategyTag.perpetual_futures,
    }


@pytest.mark.parametrize(
    ("vault_id", "previous_specific_tags"),
    [
        pytest.param("vlt:38exn6urqqrjk6hnypihgxo2oro", {StrategyTag.staff_pick, StrategyTag.arbitrage, StrategyTag.delta_neutral}, id="kangcfa"),
        pytest.param("vlt:328ljdq3lxhyoccqi3mtxhhq5u3", {StrategyTag.directional_trading, StrategyTag.grid_trading, StrategyTag.mean_reversion}, id="ignight-inactive"),
    ],
)
def test_reviewed_grvt_high_frequency_strategy_tags(vault_id: str, previous_specific_tags: set[StrategyTag]) -> None:
    """Add the reviewed category while retaining every earlier strategy tag.

    Hidden and inactive products retain their disclosed strategy classifications.
    Every selected vault has the required algorithmic parent and native default.

    :param vault_id: GRVT string vault identifier.
    :param previous_specific_tags: Existing strategy tags beyond algorithmic trading.
    :return: ``None`` after checking the complete public classification.
    """
    expected = previous_specific_tags | {
        StrategyTag.algorithmic_trading,
        StrategyTag.high_frequency_high_win_rate,
        StrategyTag.perpetual_futures,
    }
    assert grvt_tags.get_strategy_tags(vault_id) == expected
    assert grvt_tags.get_strategy_tags(vault_id.upper()) == expected


@pytest.mark.parametrize(
    "vault_id",
    [
        pytest.param("vlt:3eesf9iphosimfc4szp2ixoqgiw", id="balanced-rwa-credit"),
    ],
)
def test_grvt_high_frequency_review_does_not_infer_unsubstantiated_strategies(vault_id: str) -> None:
    """Keep smooth income curves and unsupported strategies outside the category.

    Automated settlement does not establish automated trading, and neither RWA
    credit income nor directional trend signals imply high-frequency execution.

    :param vault_id: GRVT identifier without sufficient category evidence.
    :return: ``None`` after checking the category remains absent.
    """
    assert StrategyTag.high_frequency_high_win_rate not in grvt_tags.get_strategy_tags(vault_id)


def test_pmalt_native_vaults_are_discretionary_pair_trading() -> None:
    """pmalt's Hyperliquid and Lighter vaults have their maintained tags.

    The high-frequency, high-win-rate classification was removed on
    2026-11-13 and replaced with discretionary trading.

    :return: ``None`` after checking both native vaults.
    """
    assert hyperliquid_tags.get_strategy_tags("0x4dec0a851849056e259128464ef28ce78afa27f6") == {
        StrategyTag.algorithmic_trading,
        StrategyTag.discretionary_trading,
        StrategyTag.perpetual_futures,
        StrategyTag.pair_trading,
    }
    assert lighter_tags.get_strategy_tags("lighter-pool-281474976552918") == {
        StrategyTag.algorithmic_trading,
        StrategyTag.discretionary_trading,
        StrategyTag.perpetual_futures,
        StrategyTag.pair_trading,
    }


@pytest.mark.parametrize(
    ("address", "exposure_tags"),
    [
        pytest.param("0x9e02aca9865e1859bb7865f6f64801e804a173df", {StrategyTag.portfolio_2x}, id="acevault-202-percent"),
        pytest.param("0xce71894b42f5c31a6ae6ca4fb77441c68ab15086", set(), id="buyback-391-percent"),
    ],
)
def test_leveraged_portfolio_exposure_tags(address: HexAddress, exposure_tags: set[StrategyTag]) -> None:
    """Native exports retain the broader leveraged tag alongside any applicable exposure band."""
    _, row = create_hyperliquid_vault_row(address, "Leveraged portfolio", None, 1_000, None)
    tags = row["_strategy_tags"]
    assert StrategyTag.perpetual_futures in tags
    assert StrategyTag.algorithmic_trading in tags
    assert StrategyTag.leveraged_portfolio in tags
    assert tags & {StrategyTag.portfolio_2x, StrategyTag.portfolio_3x} == exposure_tags


def test_orbit_keeps_long_short_tag_below_leverage_threshold() -> None:
    """Orbit exceeded 120% at the 90th percentile but had a median of 102%."""
    _, row = create_hyperliquid_vault_row("0x115849ce84370f25cadcf0d348510d73837e1aa5", "Orbit Value Strategies", None, 1_000, None)
    assert row["_strategy_tags"] == {
        StrategyTag.algorithmic_trading,
        StrategyTag.long_short_portfolio,
        StrategyTag.unlevered_portfolio,
        StrategyTag.perpetual_futures,
        StrategyTag.two_and_half_days_rebalance,
    }


@pytest.mark.parametrize(
    ("vault_address", "specific_tags"),
    [
        ("0xa91dc75e17795cf4c0e4e5b4fc29d3f07432b895", {StrategyTag.grid_trading}),
    ],
)
def test_hyperliquid_grid_descriptions_are_tagged(vault_address: str, specific_tags: set[StrategyTag]) -> None:
    """Explicit Hyperliquid grid descriptions receive all supported tags."""
    assert hyperliquid_tags.get_strategy_tags(vault_address) == specific_tags | {StrategyTag.perpetual_futures}


def test_stratwise_spot_vault_strategy_tags() -> None:
    """Stratwise's spot-only vault receives its address-scoped tags."""
    assert hyperliquid_tags.get_strategy_tags("0x0ff219ac20596b457558341bc410bc7a08a1394c") == {
        StrategyTag.podcast_available,
        StrategyTag.algorithmic_trading,
        StrategyTag.directional_trading,
        StrategyTag.grid_trading,
        StrategyTag.high_frequency_high_win_rate,
        StrategyTag.martingale_like,
        StrategyTag.mean_reversion,
        StrategyTag.sentiment_trading,
    }


@pytest.mark.parametrize(
    ("resolve_tags", "address"),
    [
        pytest.param(hyperliquid_tags.get_strategy_tags, "0x1e37a337ed460039d1b15bd3bc489de789768d5e", id="growi-hf"),
        pytest.param(hibachi_tags.get_strategy_tags, "hibachi-vault-2", id="growi-alpha"),
        pytest.param(lighter_tags.get_strategy_tags, "lighter-pool-281474976552443", id="steady-wealth-builder"),
        pytest.param(hyperliquid_tags.get_strategy_tags, "0x0ff219ac20596b457558341bc410bc7a08a1394c", id="stratwise"),
    ],
)
def test_high_frequency_high_win_rate_vaults(resolve_tags: Callable[[str], set[StrategyTag]], address: str) -> None:
    """Tag representative confirmed vaults without changing earlier classifications.

    The new category supplements the maintained mapping and native defaults,
    including Stratwise's existing spot-only exception. The later
    Martingale-like tag is checked separately by
    :py:func:`test_martingale_like_vaults`, so it is excluded here.

    :param resolve_tags: Protocol resolver used by the native exporter.
    :param address: Confirmed vault address or synthetic pool identifier.
    :return: ``None`` after checking the complete classification.
    """
    new_tag = StrategyTag.high_frequency_high_win_rate
    other_tags = {
        "0x1e37a337ed460039d1b15bd3bc489de789768d5e": {StrategyTag.podcast_available, StrategyTag.algorithmic_trading, StrategyTag.mean_reversion},
        "hibachi-vault-2": {StrategyTag.algorithmic_trading, StrategyTag.mean_reversion},
        "lighter-pool-281474976552443": {StrategyTag.staff_pick, StrategyTag.directional_trading},
        "0x0ff219ac20596b457558341bc410bc7a08a1394c": {
            StrategyTag.podcast_available,
            StrategyTag.algorithmic_trading,
            StrategyTag.directional_trading,
            StrategyTag.grid_trading,
            StrategyTag.mean_reversion,
            StrategyTag.sentiment_trading,
        },
    }.get(address, set())
    defaults = set() if address in hyperliquid_tags.NON_PERPETUAL_VAULTS else {StrategyTag.perpetual_futures}

    assert resolve_tags(address) - {StrategyTag.martingale_like} == other_tags | defaults | {StrategyTag.algorithmic_trading, new_tag}


def test_high_frequency_high_win_rate_requires_algorithmic_trading() -> None:
    """Require the algorithmic parent tag for every high-frequency entry.

    The category always describes programmed trading. Check all maintained
    native mappings so future entries cannot silently omit its parent tag.

    :return: ``None`` after checking the classification invariant.
    """
    for module in (apex_tags, grvt_tags, hibachi_tags, hyperliquid_tags, lighter_tags):
        for address, tags in module.STRATEGY_TAGS.items():
            if StrategyTag.high_frequency_high_win_rate in tags:
                assert StrategyTag.algorithmic_trading in tags, f"{module.__name__}: {address} must include algorithmic_trading"


@pytest.mark.parametrize(
    ("resolve_tags", "address"),
    [
        pytest.param(hyperliquid_tags.get_strategy_tags, "0x0512943ce80e9ff832c3b4a3b25df9e9ed64d911", id="growi-test"),
        pytest.param(morpho_tags.get_strategy_tags, "0x54e24c904cfc563af7a1ee9dfaf1354d034e44e4", id="growi-lending"),
    ],
)
def test_high_frequency_high_win_rate_excludes_other_variants(resolve_tags: Callable[[str], set[StrategyTag]], address: str) -> None:
    """Keep related names outside the explicitly selected vault scope.

    Growi test and lending vaults retain their existing classifications.

    :param resolve_tags: Protocol strategy resolver.
    :param address: Excluded vault address or synthetic identifier.
    :return: ``None`` after checking the category is absent.
    """
    assert StrategyTag.high_frequency_high_win_rate not in resolve_tags(address)


def test_lighter_auto_rebalanced_pools_are_directional_leverage() -> None:
    """Lighter's fixed 2x pools are direct leveraged exposure, not trade intelligence."""
    expected = {
        StrategyTag.directional_trading,
        StrategyTag.directional_leverage,
        StrategyTag.perpetual_futures,
    }

    #: ADA 2x long is the documented representative direct-leverage pool.
    assert lighter_tags.get_strategy_tags("lighter-pool-281474976708413") == expected
    assert len(lighter_tags.DIRECTIONAL_LEVERAGE_VAULTS) == EXPECTED_LIGHTER_DIRECTIONAL_LEVERAGE_VAULT_COUNT
    assert all(lighter_tags.get_strategy_tags(address) == expected for address in lighter_tags.DIRECTIONAL_LEVERAGE_VAULTS)


def test_all_lighter_strategy_mapping_entries_use_supported_resolvers() -> None:
    """Every maintained Lighter classification augments the native default."""

    for address, specific_tags in lighter_tags.STRATEGY_TAGS.items():
        assert address == address.lower()
        assert lighter_tags.get_strategy_tags(address) == specific_tags | {StrategyTag.perpetual_futures}
        if StrategyTag.delta_neutral in specific_tags:
            assert StrategyTag.long_short_portfolio in specific_tags


def test_hlp_and_fire_liquidity_provider_are_market_making() -> None:
    """Protocol liquidity pools receive consistent market-making tags."""
    expected = {
        StrategyTag.liquidity_provider,
        StrategyTag.market_making,
        StrategyTag.market_making_clob,
        StrategyTag.perpetual_futures,
    }

    assert hyperliquid_tags.get_strategy_tags("0xdfc24b077bc1425ad1dea75bcb6f8158e10df303") == expected
    assert hibachi_tags.get_strategy_tags("hibachi-vault-3") == expected
    assert hibachi_tags.get_strategy_tags("hibachi-vault-4") == expected
    _, row = create_hibachi_vault_row(4, "FLP2", "Fire Liquidity Provider", None, 1_000)
    assert row["_strategy_tags"] == expected


def test_native_perp_liquidity_providers_are_market_making_clob() -> None:
    """Native perpetual-DEX liquidity-provider mappings operate on CLOBs."""
    for module in (apex_tags, grvt_tags, hibachi_tags, hyperliquid_tags, lighter_tags):
        for address, tags in module.STRATEGY_TAGS.items():
            if StrategyTag.liquidity_provider in tags:
                assert StrategyTag.market_making_clob in module.get_strategy_tags(address)


def test_reviewed_hibachi_grvt_strategies() -> None:
    """Check new strategies and removal of obsolete published exposures.

    Current public metadata distinguishes systematic trading from the revised
    credit-only bundle. Undocumented listings must receive no speculative tags.

    :return: ``None`` after checking exact resolver outputs.
    """
    systematic = {StrategyTag.perpetual_futures, StrategyTag.algorithmic_trading, StrategyTag.directional_trading}
    assert hibachi_tags.get_strategy_tags("hibachi-vault-5") == systematic
    assert grvt_tags.get_strategy_tags("vlt:3i8nkgzoo173zwckkhmvo4fdrft") == systematic | {StrategyTag.trend_following}
    assert grvt_tags.get_strategy_tags("vlt:302flw8mveki8wc4e7sf4fwczto") == systematic | {StrategyTag.multistrategy}
    assert grvt_tags.get_strategy_tags("vlt:3eexdzmz72tqcinpbu4f4i0dm2z") == {StrategyTag.discretionary_trading, StrategyTag.rwa, StrategyTag.rwa_credit}
    for address in ("vlt:3l5macfjcmky91ckru4tejdzxpl", "vlt:3lpp5meo1g1pquz8ebwdee8sgpo"):
        assert grvt_tags.get_strategy_tags(address) == {StrategyTag.perpetual_futures}


@pytest.mark.parametrize(
    ("resolver", "address"),
    (
        (hyperliquid_tags.get_strategy_tags, "0xa1b6d8efbcb2fb750a84dbc05649fa4968034f04"),
        (lighter_tags.get_strategy_tags, "lighter-pool-281474976552443"),
    ),
    ids=("pf1", "steady-wealth-builder"),
)
def test_martingale_like_vaults(resolver: Callable[[str], set[StrategyTag]], address: str) -> None:
    """Classify the maintainer-reviewed ladder market makers as Martingale-like.

    :param resolver: Native protocol tag resolver.
    :param address: Reviewed vault address or synthetic pool identifier.
    :return: ``None`` after checking the resolved tags.
    """
    assert StrategyTag.martingale_like in resolver(address)


def test_martingale_like_excludes_other_growi_vaults() -> None:
    """Keep the Martingale-like tag off Growi vaults the maintainer did not review.

    Only Growi HF is tagged; Growi HF-2 and the Hibachi Growi Alpha vault are
    deliberately excluded.

    :return: ``None`` after checking both exclusions.
    """
    assert StrategyTag.martingale_like not in hyperliquid_tags.get_strategy_tags("0x9b5b1931fa5838a891973f9877c7648c93ee80cc")
    assert StrategyTag.martingale_like not in hibachi_tags.get_strategy_tags("hibachi-vault-2")
