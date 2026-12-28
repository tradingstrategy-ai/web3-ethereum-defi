"""Verify Saturn's copy-only migration preserves historical data and other vaults."""

import pytest
from web3 import Web3

from eth_defi.erc_4626.vault_protocol.accountable.vault import AccountableVault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.strategy_tag import StrategyTag

TARGET = VaultSpec(143, "0x1a5b77cef5e4b6f806aeac6f6ea9213a617dc7e3")


@pytest.mark.parametrize(
    "chain_id,address,expected",
    [
        (143, TARGET.vault_address, {StrategyTag.lending_looping, StrategyTag.carry_trade, StrategyTag.amm}),
        (143, Web3.to_checksum_address(TARGET.vault_address), {StrategyTag.lending_looping, StrategyTag.carry_trade, StrategyTag.amm}),
        (1, TARGET.vault_address, None),
        (143, "0x593784188369e5e5f484025a1940cf437620c3fe", None),
        (143, "0x0000000000000000000000000000000000000001", None),
    ],
)
def test_saturn_strategy_tag_scope(chain_id: int, address: str, expected: set[StrategyTag] | None) -> None:
    """Classify only the share token on Monad and return independent sets.

    The loan address used by the web app must not gain the classification,
    nor may the same share address on a different chain.

    :param chain_id: Candidate deployment chain.
    :param address: Candidate share or loan address.
    :param expected: Reviewed tags, or missing information for other deployments.
    :return: ``None`` after checking scope and mutation isolation.
    """
    vault = AccountableVault(Web3(), VaultSpec(chain_id, address))
    tags = vault.get_strategy_tags()
    assert tags == expected
    if tags is not None:
        tags.clear()
        assert vault.get_strategy_tags() == expected
