"""Tests for explicit listing of reviewed private Lagoon vaults."""

import datetime
import json
from pathlib import Path

import pytest
from eth_typing import HexAddress
from pytest import MonkeyPatch
from web3 import Web3

from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature, passes_price_scan_activity_filter
from eth_defi.erc_4626.vault_protocol.lagoon import offchain_metadata
from eth_defi.erc_4626.vault_protocol.lagoon.constants import KAMUI_LAGOON_VAULTS
from eth_defi.erc_4626.vault_protocol.lagoon.offchain_metadata import LAGOON_PRIVATE_VAULT_ALLOWLIST, PRIVATE_LAGOON_VAULT_NOTE, is_lagoon_private_vault_allowlisted
from eth_defi.erc_4626.vault_protocol.lagoon.vault import LagoonVault
from eth_defi.erc_7540.vault import ERC7540Vault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.flag import MISSING_IN_PROTOCOL_FRONTEND, VaultFlag
from eth_defi.vault.strategy_tag import StrategyTag

ETHEREUM_CHAIN_ID = 1
PRIVATE_VAULT_ADDRESS = HexAddress("0xba6cfe8a9d199cd7f3e50114c4e4ec66f2d52c87")

EXPECTED_PRIVATE_VAULTS = frozenset(
    {
        (1, HexAddress("0x22f99228f3ba7cfc7189ddf14366970fe0cef0cb")),
        (1, HexAddress("0x23b27310451f2754de34d9c04aa24e8be367124a")),
        (1, HexAddress("0xba6cfe8a9d199cd7f3e50114c4e4ec66f2d52c87")),
        (1, HexAddress("0xef39d77c7fb6224ac974c5fa4e3151a6c6ce9594")),
        (1, HexAddress("0xf10801bcc3deaf467fb8b3dbb7430111822e6dab")),
        (1, HexAddress("0xfd104766499a3ff60ea85b5c6015ba9e32b8c891")),
        (1, HexAddress("0xcda323c2df692d989b24ba51d0acca924cf9a344")),
        (1, HexAddress("0xa5ae405242f42c47996a0c6857ff10a77f9bdee6")),
        (1, HexAddress("0x9e0db8f43bb91e2148b0db920e21370525cf3aab")),
        (42161, HexAddress("0x1723cb57af58efb35a013870c90fcc3d60174a4e")),
        (42161, HexAddress("0xc047d64dafe9e6ac76508835c17c6719f9278c1c")),
    }
)

EXCLUDED_PRIVATE_VAULTS = (
    (42161, HexAddress("0x8ecccad4c08f2e225515e6b223b46a723bc5cac3")),
    (42161, HexAddress("0xc55c9be465a44717062669d9ebef4a7785cfc2a3")),
)


def create_lagoon_vault(chain_id: int, address: HexAddress, metadata: offchain_metadata.LagoonVaultMetadata | None = None) -> LagoonVault:
    """Create a minimal Lagoon vault for private-listing tests.

    :param chain_id:
        Deployment chain ID.

    :param address:
        Vault contract address.

    :param metadata:
        Cached Lagoon detail metadata, if available.

    :return:
        Minimal Lagoon vault instance.
    """

    vault = object.__new__(LagoonVault)
    vault.spec = VaultSpec(chain_id=chain_id, vault_address=address)
    vault.__dict__["_lagoon_scan_snapshot"] = offchain_metadata.LagoonMetadataSnapshot(metadata, False, "success", None)
    return vault


def test_private_lagoon_vault_allowlist_is_exact() -> None:
    """Include only the eleven reviewed plausible private deployments."""

    assert LAGOON_PRIVATE_VAULT_ALLOWLIST == EXPECTED_PRIVATE_VAULTS
    assert KAMUI_LAGOON_VAULTS.issubset(LAGOON_PRIVATE_VAULT_ALLOWLIST)
    assert LAGOON_PRIVATE_VAULT_ALLOWLIST.isdisjoint(EXCLUDED_PRIVATE_VAULTS)


def test_private_lagoon_vault_is_eligible_for_export(monkeypatch: MonkeyPatch) -> None:
    """An allowlisted, unlisted deployment gets the private-vault note on its reviewed chain."""
    address = Web3.to_checksum_address(PRIVATE_VAULT_ADDRESS)
    assert is_lagoon_private_vault_allowlisted(ETHEREUM_CHAIN_ID, address)
    assert not is_lagoon_private_vault_allowlisted(42161, address)
    monkeypatch.setattr(ERC7540Vault, "get_flags", lambda _self: set())
    monkeypatch.setattr(ERC7540Vault, "get_notes", lambda _self: None)
    vault = create_lagoon_vault(ETHEREUM_CHAIN_ID, address)

    assert vault.get_flags() == set()
    assert vault.get_notes() == PRIVATE_LAGOON_VAULT_NOTE


@pytest.mark.parametrize(
    ("address", "eligible"),
    [
        (HexAddress("0xcda323c2df692d989b24ba51d0acca924cf9a344"), True),
        (HexAddress("0x1111111111111111111111111111111111111111"), False),
    ],
)
def test_lagoon_activity_filter_with_no_deposits(address: HexAddress, eligible: bool) -> None:
    """Only reviewed Kamui deployments qualify for scanning without deposit events."""
    timestamp = datetime.datetime(2026, 9, 28)  # noqa: DTZ001 - Repository convention is naive UTC.
    detection = ERC4262VaultDetection(
        chain=ETHEREUM_CHAIN_ID,
        address=address,
        first_seen_at_block=1,
        first_seen_at=timestamp,
        features={ERC4626Feature.erc_7540_like, ERC4626Feature.lagoon_like},
        updated_at=timestamp,
        deposit_count=0,
        redeem_count=1,
    )

    assert passes_price_scan_activity_filter(detection, min_deposit_threshold=5) is eligible


@pytest.mark.parametrize(("chain_id", "address"), EXCLUDED_PRIVATE_VAULTS)
def test_excluded_private_lagoon_vault_remains_unofficial(chain_id: int, address: HexAddress, monkeypatch: MonkeyPatch) -> None:
    """Keep the two reviewed but implausible hidden deployments excluded."""

    monkeypatch.setattr(ERC7540Vault, "get_flags", lambda _self: set())
    monkeypatch.setattr(ERC7540Vault, "get_notes", lambda _self: None)
    vault = create_lagoon_vault(chain_id, address)

    assert vault.get_flags() == {VaultFlag.unofficial}
    assert vault.get_notes() == MISSING_IN_PROTOCOL_FRONTEND


def test_private_lagoon_vault_detail_is_fetched_outside_visible_listing(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    """Add allowlisted private vault details to the cached Lagoon catalogue.

    :param tmp_path:
        Temporary cache directory.

    :param monkeypatch:
        Pytest monkeypatch fixture.
    """

    monkeypatch.setattr(offchain_metadata, "LAGOON_PRIVATE_VAULT_ALLOWLIST", frozenset({(ETHEREUM_CHAIN_ID, PRIVATE_VAULT_ADDRESS)}))

    def fetch_listing_page(_chain_id: int, **_kwargs: object) -> dict[str, object]:
        """Return an empty public listing."""

        return {"vaults": [], "hasNextPage": False}

    def fetch_vault_detail(chain_id: int, address: HexAddress, **_kwargs: object) -> dict[str, object]:
        """Return metadata for the hidden allowlisted deployment."""

        assert chain_id == ETHEREUM_CHAIN_ID
        assert address == PRIVATE_VAULT_ADDRESS
        return {
            "name": "Der base USDC",
            "description": None,
            "shortDescription": None,
            "curators": [],
        }

    monkeypatch.setattr(offchain_metadata, "_fetch_vault_listing_page", fetch_listing_page)
    monkeypatch.setattr(offchain_metadata, "_fetch_detail_response", lambda *args, **kwargs: offchain_metadata.LagoonDetailResponse(fetch_vault_detail(args[0], args[1]), "success"))

    vaults = offchain_metadata.fetch_lagoon_vaults_for_chain(
        ETHEREUM_CHAIN_ID,
        cache_path=tmp_path,
        now_=datetime.datetime(2026, 9, 28),  # noqa: DTZ001 - Repository convention is naive UTC.
    )

    private_checksum_address = HexAddress(Web3.to_checksum_address(PRIVATE_VAULT_ADDRESS))
    assert set(vaults) == {private_checksum_address}
    assert vaults[private_checksum_address]["name"] == "Der base USDC"


def test_empty_visible_listing_does_not_replace_complete_stale_cache_with_private_vaults(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    """Retain a complete stale catalogue when the visible listing is unexpectedly empty.

    :param tmp_path:
        Temporary cache directory.

    :param monkeypatch:
        Pytest monkeypatch fixture.
    """

    stale_address = HexAddress(Web3.to_checksum_address("0x2222222222222222222222222222222222222222"))
    stale_metadata = {
        stale_address: {
            "name": "Known visible vault",
            "description": "Previously fetched metadata",
            "short_description": None,
            "curator_name": None,
            "curator_url": None,
            "average_settlement": None,
        }
    }
    cache_file = offchain_metadata._get_cache_file(tmp_path, ETHEREUM_CHAIN_ID)
    cache_file.write_text(json.dumps(stale_metadata), encoding="utf-8")

    monkeypatch.setattr(offchain_metadata, "LAGOON_PRIVATE_VAULT_ALLOWLIST", frozenset({(ETHEREUM_CHAIN_ID, PRIVATE_VAULT_ADDRESS)}))
    monkeypatch.setattr(offchain_metadata, "_fetch_vault_listing_page", lambda *_args, **_kwargs: {"vaults": [], "hasNextPage": False})

    def fail_detail_fetch(*_args: object, **_kwargs: object) -> offchain_metadata.LagoonDetailResponse:
        """Simulate a deferred private detail while retaining the stale catalogue."""

        return offchain_metadata.LagoonDetailResponse()

    monkeypatch.setattr(offchain_metadata, "_fetch_detail_response", fail_detail_fetch)

    vaults = offchain_metadata.fetch_lagoon_vaults_for_chain(
        ETHEREUM_CHAIN_ID,
        cache_path=tmp_path,
        now_=datetime.datetime(2026, 9, 30),  # noqa: DTZ001 - Repository convention is naive UTC.
        max_cache_duration=datetime.timedelta(0),
    )

    assert vaults == stale_metadata


@pytest.mark.parametrize("membership", [False, None])
@pytest.mark.parametrize("manual_note", [None, "Operator warning"])
def test_reviewed_private_description_never_gets_unverified_note(membership: bool | None, manual_note: str | None, monkeypatch: MonkeyPatch) -> None:
    """Keep reviewed private copy or manual notes despite catalogue omission.

    Explicit approval applies independently from both provider text and
    temporary catalogue availability. Missing text retains the existing
    private-vault note in the other allowlist tests.
    """
    monkeypatch.setattr(ERC7540Vault, "get_flags", lambda _self: set())
    monkeypatch.setattr(ERC7540Vault, "get_notes", lambda _self: manual_note)
    vault = create_lagoon_vault(1, PRIVATE_VAULT_ADDRESS)
    vault.__dict__["_lagoon_scan_snapshot"] = offchain_metadata.LagoonMetadataSnapshot({"description": "Reviewed private strategy."}, membership, "success", None)
    assert vault.get_flags() == set()
    assert vault.get_notes() == (manual_note or "Reviewed private strategy.")


@pytest.mark.parametrize("membership", [False, None])
def test_verified_operator_site_replaces_catalogue_warning(monkeypatch: MonkeyPatch, *, membership: bool | None) -> None:
    """Verify the exact deployment while preserving manual flags and notes."""
    address = HexAddress(Web3.to_checksum_address("0x87b433543660001cf64ad50afc51cc2a27e73e1d"))
    monkeypatch.setattr(ERC7540Vault, "get_flags", lambda _self: set())
    monkeypatch.setattr(ERC7540Vault, "get_notes", lambda _self: None)
    vault = create_lagoon_vault(8453, address)
    vault.__dict__["_lagoon_scan_snapshot"] = offchain_metadata.LagoonMetadataSnapshot(None, membership, "not_found", None)

    assert vault.get_flags() == set()
    assert vault.short_description == "The vault uses Bitcoin network data to adjust its bitcoin exposure weekly and lends idle USDC on Aave."
    assert vault.description.startswith("#### Vault's trading strategy\n\n")
    assert "https://regimevault.com/strategy" in vault.description
    assert vault.get_notes() == vault.description
    assert vault.get_link() == "https://regimevault.com"
    assert vault.get_strategy_tags() == {
        StrategyTag.algorithmic_trading,
        StrategyTag.btc_only,
        StrategyTag.directional_trading,
        StrategyTag.discretionary_trading,
        StrategyTag.lending,
        StrategyTag.multistrategy,
    }

    other_chain = create_lagoon_vault(1, address)
    assert other_chain.get_flags() == {VaultFlag.unofficial}
    assert other_chain.get_link().startswith("https://app.lagoon.finance/vault/1/")
    assert other_chain.get_strategy_tags() is None

    monkeypatch.setattr(ERC7540Vault, "get_flags", lambda _self: {VaultFlag.illiquid})
    monkeypatch.setattr(ERC7540Vault, "get_notes", lambda _self: "Operator warning")
    assert vault.get_flags() == {VaultFlag.illiquid}
    assert vault.get_notes() == "Operator warning"
