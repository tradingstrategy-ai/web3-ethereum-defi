"""Exercise PassivBot's curator attribution, native copy and metadata migration."""

import pytest
from eth_typing import HexAddress

from eth_defi.hyperliquid.tags import get_strategy_tags
from eth_defi.hyperliquid.vault_data_export import create_hyperliquid_vault_row
from eth_defi.vault.base import VaultSpec, normalise_vault_description, normalise_vault_short_description
from eth_defi.vault.curator import get_curator_name, identify_curator, is_protocol_curator
from eth_defi.vault.flag import HYPERCORE_VAULT_NOTE, VaultFlag, get_notes
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata
from eth_defi.vault.strategy_tag import StrategyTag

#: Exact reference deployment and numbered repair under test.
TARGET = VaultSpec(9999, "0x490af7d4a048a81db0f677517ed6373565b42349")
EXPECTED_TAGS = {
    StrategyTag.perpetual_futures,
    StrategyTag.staff_pick,
    StrategyTag.algorithmic_trading,
    StrategyTag.high_frequency_high_win_rate,
    StrategyTag.martingale_like,
    StrategyTag.directional_trading,
    StrategyTag.mean_reversion,
    StrategyTag.market_making,
    StrategyTag.market_making_clob,
}


def test_passivbot_curator_is_exact_deployment_only() -> None:
    """Attribute the reference vault without claiming independent software users.

    Reviewed address evidence must survive renaming and stale curator values.
    The same address on another chain and unrelated branded vaults stay unclaimed.

    :return: ``None`` after checking address precedence and attribution isolation.
    """
    for address in (TARGET.vault_address, TARGET.vault_address.upper()):
        assert identify_curator(TARGET.chain_id, "", "Renamed vault", address, "hyperliquid", declared_curator_slug="old-curator") == "passivbot"
    for chain in (1, 999):
        assert identify_curator(chain, "", "Passivbot Canon", TARGET.vault_address, "hyperliquid") is None
    for name in ("Passivbot Canon", "Independent PassivBot strategy", "PassivBot"):
        assert identify_curator(TARGET.chain_id, "", name, "0x0000000000000000000000000000000000000001", "hyperliquid") is None
    assert get_curator_name("passivbot") == "PassivBot"
    assert not is_protocol_curator("passivbot")


def test_passivbot_native_copy_and_tags() -> None:
    """Export Markdown strategy copy and every maintained classification.

    Both address casings must use the overlay while retaining native identity,
    fees, flags and notes. Resolver callers cannot mutate the maintained tags.

    :return: ``None`` after checking the exported fields and resolver isolation.
    """
    metadata = get_handwritten_vault_metadata(TARGET.chain_id, TARGET.vault_address)
    assert metadata is not None
    assert metadata.description == normalise_vault_description(metadata.description)
    assert metadata.short_description == normalise_vault_short_description(metadata.short_description)
    for address in (TARGET.vault_address, TARGET.vault_address.upper()):
        spec, row = create_hyperliquid_vault_row(HexAddress(address), "Keep provider name", "Old template summary.", 1_000, None)
        assert spec == TARGET
        assert row["_description"] == metadata.description
        assert "\n\n#### How the strategy works\n\n" in row["_description"]
        assert "\n- [" in row["_description"]
        assert "10%" in row["_description"]
        assert row["_short_description"] == "Automated long-only crypto futures trading using PassivBot's reference strategy."
        assert row["_strategy_tags"] == EXPECTED_TAGS
        assert get_strategy_tags(address) == EXPECTED_TAGS
        assert row["Name"] == "Keep provider name"
        assert row["Link"] == metadata.link
        assert row["Perf fee"] == pytest.approx(0.10)
        assert row["_flags"] == {VaultFlag.perp_dex_trading_vault}
        assert "_notes" not in row
    assert get_notes(TARGET.vault_address, chain_id=TARGET.chain_id) == HYPERCORE_VAULT_NOTE
    get_strategy_tags(TARGET.vault_address).clear()
    assert get_strategy_tags(TARGET.vault_address) == EXPECTED_TAGS
    assert get_handwritten_vault_metadata(999, TARGET.vault_address) is None
    _, unrelated = create_hyperliquid_vault_row(HexAddress("0x0000000000000000000000000000000000000001"), "PassivBot copy", "Keep original copy.", 1_000, None)
    assert unrelated["_description"] is None
    assert unrelated["_short_description"] == "Keep original copy."
    assert unrelated["_strategy_tags"] == {StrategyTag.perpetual_futures}
