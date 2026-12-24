"""Offline regressions for numeric formats in Ember's live metadata feed.

Keep parser coverage independent of RPC credentials and live API availability
so a decimal value in one vault cannot silently break the entire listing.
"""

from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest
from eth_typing import HexAddress

from eth_defi.erc_4626.vault_protocol.ember import offchain_metadata
from eth_defi.erc_4626.vault_protocol.ember.offchain_metadata import _parse_e_value, _parse_vault_metadata


def test_ember_scaled_numeric_metadata() -> None:
    """Preserve decimal API values while retaining zero and missing-data semantics.

    1. Parse the decimal reported APY observed in the live Bitwise vault record.
    2. Check integer strings, native numbers and missing values.
    3. Ensure malformed nonempty values remain explicit errors.
    """
    # 1. Exercise the metadata call site that previously aborted the listing.
    metadata = _parse_vault_metadata({"reportedApy": {"reportedApyE9": "57888888.89"}})
    assert metadata["reported_apy"] == pytest.approx(0.05788888889)

    # 2. Scaling accepts both JSON numbers and strings without treating zero as missing.
    for value in ("1000000000", 1000000000, 1000000000.0):
        assert _parse_e_value(value, 1e9) == pytest.approx(1.0)
    assert _parse_e_value(57888888.89, 1e9) == pytest.approx(0.05788888889)
    for value in ("0", 0, 0.0):
        assert _parse_e_value(value, 1e9) == 0.0
    assert _parse_e_value(None, 1e9) is None
    assert _parse_e_value("", 1e9) is None

    # 3. Do not hide genuinely malformed API data behind a missing-value result.
    with pytest.raises(ValueError):
        _parse_e_value("not-a-number", 1e9)


def test_ember_metadata_caches_are_chain_scoped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Read chain-specific metadata for the same address through both cache tiers."""
    address = HexAddress("0x0000000000000000000000000000000000000123")
    records = [
        {"name": "Ethereum vault", "detailsByChain": {"ethereum": {"address": address}}},
        {"name": "Monad vault", "detailsByChain": {"monad": {"address": address}}},
    ]
    fetch_vaults = offchain_metadata.fetch_ember_vaults
    monkeypatch.setattr(offchain_metadata, "_fetch_ember_vaults", lambda **_: records)
    monkeypatch.setattr(offchain_metadata, "fetch_ember_vaults", partial(fetch_vaults, cache_path=tmp_path))
    monkeypatch.setattr(offchain_metadata, "_cached_vaults", {})

    ethereum = SimpleNamespace(eth=SimpleNamespace(chain_id=1))
    monad = SimpleNamespace(eth=SimpleNamespace(chain_id=143))
    assert offchain_metadata.fetch_ember_vault_metadata(ethereum, address)["name"] == "Ethereum vault"
    assert offchain_metadata.fetch_ember_vault_metadata(monad, address)["name"] == "Monad vault"

    offchain_metadata._cached_vaults.clear()
    monkeypatch.setattr(offchain_metadata, "_fetch_ember_vaults", lambda **_: [])
    assert offchain_metadata.fetch_ember_vault_metadata(monad, address)["name"] == "Monad vault"
    assert offchain_metadata.fetch_ember_vault_metadata(ethereum, address)["name"] == "Ethereum vault"


def test_ember_failed_lookup_is_cached_per_chain(monkeypatch: pytest.MonkeyPatch) -> None:
    """Avoid repeating an unavailable catalogue fetch for each vault."""
    observed_chains = []

    def fetch_vaults(chain: str) -> dict:
        """Record catalogue requests and simulate an unavailable response."""
        observed_chains.append(chain)
        return {}

    monkeypatch.setattr(offchain_metadata, "fetch_ember_vaults", fetch_vaults)
    monkeypatch.setattr(offchain_metadata, "_cached_vaults", {})
    address = HexAddress("0x0000000000000000000000000000000000000123")
    monad = SimpleNamespace(eth=SimpleNamespace(chain_id=143))
    arbitrum = SimpleNamespace(eth=SimpleNamespace(chain_id=42161))

    assert offchain_metadata.fetch_ember_vault_metadata(monad, address) is None
    assert offchain_metadata.fetch_ember_vault_metadata(monad, address) is None
    assert offchain_metadata.fetch_ember_vault_metadata(arbitrum, address) is None
    assert observed_chains == ["monad", "arbitrum"]
