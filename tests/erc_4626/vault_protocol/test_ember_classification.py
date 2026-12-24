"""Regression tests for Ember vault discovery and its legacy fallback."""

from collections.abc import Iterator
from types import SimpleNamespace

import eth_abi
import pytest
from eth_typing import HexAddress

from eth_defi.erc_4626 import classification
from eth_defi.erc_4626.classification import detect_vault_features, identify_vault_features, is_hardcoded_vault, probe_vaults
from eth_defi.erc_4626.core import ERC4626Feature, get_vault_protocol_name
from eth_defi.event_reader.multicall_batcher import EncodedCall, EncodedCallResult
from eth_defi.vault_street.constants import PRIME_USD_ADDRESS


def test_ember_lead_probes_on_unlisted_chain(monkeypatch: pytest.MonkeyPatch) -> None:
    """Identify an ordinary lead using the Ember interface across chain boundaries."""
    address = HexAddress("0x0000000000000000000000000000000000000123")
    generic_vault = HexAddress("0x0000000000000000000000000000000000000456")
    permissive_proxy = HexAddress("0x0000000000000000000000000000000000000789")
    uint_word = eth_abi.encode(["uint256"], [0])

    def read_probes(_chain_id: int, _factory: object, calls: list[EncodedCall], **_kwargs: object) -> Iterator[EncodedCallResult]:
        """Only Ember reports a vault-wide redemption queue."""
        for call in calls:
            result = None
            if call.func_name == "convertToShares" or (call.address != generic_vault and call.func_name == "getPendingWithdrawalsLength"):
                result = uint_word
            if call.address == permissive_proxy and call.func_name == "EVM IS BROKEN SHIT":
                result = uint_word
            yield EncodedCallResult(call=call, success=result is not None, result=result or b"", block_identifier=1)

    monkeypatch.setattr(classification, "read_multicall_chunked", read_probes)
    probes = {probe.address: probe.features for probe in probe_vaults(137, SimpleNamespace(), [address, generic_vault, permissive_proxy], block_identifier=1)}

    assert probes == {address: {ERC4626Feature.ember_like}, generic_vault: set(), permissive_proxy: {ERC4626Feature.broken}}
    assert get_vault_protocol_name(probes[address]) == "Ember"


def test_ember_zodiac_legacy_fallback_is_chain_scoped() -> None:
    """Retain the Monad fallback without classifying the Arbitrum validator."""
    address = HexAddress("0x9d753059f0abdd90b197f3be9d3cbc49bc01d31a")
    failed = SimpleNamespace(success=False, result=b"")
    probes = {"EVM IS BROKEN SHIT": failed}

    assert is_hardcoded_vault(address, 143)
    assert not is_hardcoded_vault(address, 42161)
    assert identify_vault_features(address, probes, debug_text=None, chain_id=143) == {ERC4626Feature.ember_like}
    probes.update({"shareManager": failed, "convertToShares": failed, "assetsWhitelistAddress": failed})
    assert identify_vault_features(address, probes, debug_text=None, chain_id=42161) == {ERC4626Feature.broken}


def test_ember_probes_preserve_explicit_protocol_overrides() -> None:
    """Keep an explicit non-Ember assignment ahead of interface detection."""
    zero_word = eth_abi.encode(["uint256"], [0])
    probes = {
        "EVM IS BROKEN SHIT": SimpleNamespace(success=False, result=b""),
        "convertToShares": SimpleNamespace(success=True, result=zero_word),
        "getPendingWithdrawalsLength": SimpleNamespace(success=True, result=zero_word),
    }

    assert identify_vault_features(PRIME_USD_ADDRESS, probes, debug_text=None, chain_id=1) == {ERC4626Feature.vault_street_like}


def test_ember_autodetect_probes_legacy_vault(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the contract probe before applying the fallback for a known vault."""
    address = HexAddress("0x9d753059f0abdd90b197f3be9d3cbc49bc01d31a")
    web3 = SimpleNamespace(eth=SimpleNamespace(chain_id=143, block_number=1))
    probed_functions: set[str] = set()

    def read_probes(*, block_identifier: int, calls: list[EncodedCall]) -> Iterator[EncodedCallResult]:
        for call in calls:
            probed_functions.add(call.func_name)
            yield EncodedCallResult(call=call, success=False, result=b"", block_identifier=block_identifier)

    monkeypatch.setattr(classification, "MultiprocessMulticallReader", lambda *_args, **_kwargs: SimpleNamespace(process_calls=read_probes))

    assert detect_vault_features(web3, address, verbose=False) == {ERC4626Feature.ember_like}
    assert "getPendingWithdrawalsLength" in probed_functions
