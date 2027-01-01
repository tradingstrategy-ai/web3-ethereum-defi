"""Listing warnings, reviewed hidden vaults and their metadata."""

import datetime
import json
from pathlib import Path

import pytest
from eth_typing import HexAddress
from pytest import MonkeyPatch
from web3 import Web3

from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature, passes_price_scan_activity_filter
from eth_defi.erc_4626.vault_protocol.lagoon import offchain_metadata
from eth_defi.erc_4626.vault_protocol.lagoon.constants import LAGOON_HIDDEN_NOTE, LAGOON_NOT_FOUND_NOTE
from eth_defi.erc_4626.vault_protocol.lagoon.offchain_metadata import is_lagoon_hidden_vault_reviewed
from eth_defi.erc_4626.vault_protocol.lagoon.vault import LagoonVault
from eth_defi.erc_7540.vault import ERC7540Vault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.flag import VaultFlag
from eth_defi.vault.strategy_tag import StrategyTag

ETHEREUM_CHAIN_ID = 1

#: Syntropia USDC #2, hidden from Lagoon's app and reviewed. It has no handwritten copy.
PRIVATE_VAULT_ADDRESS = HexAddress("0x8e58388e11edda9a4ae40181f44763c1cfdd5355")

#: A hidden vault nobody has reviewed.
UNREVIEWED_ADDRESS = HexAddress("0x1111111111111111111111111111111111111111")


def create_lagoon_vault(
    chain_id: int,
    address: HexAddress,
    metadata: offchain_metadata.LagoonVaultMetadata | None = None,
    listing: offchain_metadata.LagoonListing | None = "hidden",
    paused: bool | None = False,
) -> LagoonVault:
    """Create a Lagoon vault pinned to one set of observations.

    :param chain_id: Deployment chain ID.
    :param address: Vault contract address.
    :param metadata: Lagoon detail metadata, if available.
    :param listing: Lagoon's exact-address answer.
    :param paused: Result of ``paused()``.
    :return: Vault that makes no network reads for its status.
    """
    vault = object.__new__(LagoonVault)
    vault.spec = VaultSpec(chain_id=chain_id, vault_address=address)
    vault.__dict__["_lagoon_scan_snapshot"] = offchain_metadata.LagoonMetadataSnapshot(metadata, None, "success", None, listing=listing)
    vault.__dict__["_lagoon_scan_paused"] = paused
    return vault


@pytest.fixture(autouse=True)
def no_manual_flags(monkeypatch: MonkeyPatch) -> None:
    """Skip the base adapter's own onchain pause read."""
    monkeypatch.setattr(ERC7540Vault, "get_flags", lambda _self: set())


def test_reviewed_hidden_vault_has_no_listing_warning() -> None:
    """A review applies to one chain and never invents a note."""
    address = Web3.to_checksum_address(PRIVATE_VAULT_ADDRESS)
    assert is_lagoon_hidden_vault_reviewed(ETHEREUM_CHAIN_ID, address)
    assert not is_lagoon_hidden_vault_reviewed(42161, address)
    vault = create_lagoon_vault(ETHEREUM_CHAIN_ID, address)
    assert vault.get_flags() == set()
    assert vault.get_notes() is None
    assert create_lagoon_vault(42161, address).get_flags() == {VaultFlag.unlisted}


@pytest.mark.parametrize(
    ("listing", "note"),
    [("visible", "Known strategy."), ("hidden", LAGOON_HIDDEN_NOTE), ("not_found", LAGOON_NOT_FOUND_NOTE), (None, "Known strategy.")],
)
def test_unreviewed_vault_listing_warning(listing: offchain_metadata.LagoonListing | None, note: str) -> None:
    """A hidden or unknown vault gets a warning, never the ``unofficial`` blacklist."""
    vault = create_lagoon_vault(ETHEREUM_CHAIN_ID, UNREVIEWED_ADDRESS, {"description": "Known strategy."}, listing=listing)
    assert vault.get_flags() == ({VaultFlag.unlisted} if listing in {"hidden", "not_found"} else set())
    assert vault.get_notes() == note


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


def test_private_lagoon_vault_detail_is_fetched_outside_visible_listing(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    """Add reviewed private vault details to the cached Lagoon catalogue.

    :param tmp_path:
        Temporary cache directory.

    :param monkeypatch:
        Pytest monkeypatch fixture.
    """

    monkeypatch.setattr(offchain_metadata, "LAGOON_REVIEWED_HIDDEN_VAULTS", frozenset({(ETHEREUM_CHAIN_ID, PRIVATE_VAULT_ADDRESS)}))

    def fetch_listing_page(_chain_id: int, **_kwargs: object) -> dict[str, object]:
        """Return an empty public listing."""

        return {"vaults": [], "hasNextPage": False}

    def fetch_vault_detail(chain_id: int, address: HexAddress, **_kwargs: object) -> dict[str, object]:
        """Return metadata for the hidden reviewed deployment."""

        assert chain_id == ETHEREUM_CHAIN_ID
        assert address == PRIVATE_VAULT_ADDRESS
        return {
            "name": "Stable Vault",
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
    assert vaults[private_checksum_address]["name"] == "Stable Vault"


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

    monkeypatch.setattr(offchain_metadata, "LAGOON_REVIEWED_HIDDEN_VAULTS", frozenset({(ETHEREUM_CHAIN_ID, PRIVATE_VAULT_ADDRESS)}))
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


def test_reviewed_hidden_vault_shows_its_description() -> None:
    """Lagoon's text for a reviewed vault is the note, as for a visible vault."""
    vault = create_lagoon_vault(ETHEREUM_CHAIN_ID, PRIVATE_VAULT_ADDRESS, {"description": "Reviewed private strategy."})
    assert vault.get_flags() == set()
    assert vault.get_notes() == "Reviewed private strategy."


def test_verified_operator_site_replaces_listing_warning(monkeypatch: MonkeyPatch) -> None:
    """An operator's own site identifies the exact deployment on one chain."""
    address = HexAddress(Web3.to_checksum_address("0x87b433543660001cf64ad50afc51cc2a27e73e1d"))
    vault = create_lagoon_vault(8453, address, listing="not_found")
    assert vault.get_flags() == set()
    assert vault.description
    assert vault.get_notes() == vault.description
    assert vault.get_link() == "https://regimevault.com"
    assert StrategyTag.btc_only in vault.get_strategy_tags()

    other_chain = create_lagoon_vault(1, address, listing="not_found")
    assert other_chain.get_flags() == {VaultFlag.unlisted}
    assert other_chain.get_link().startswith("https://app.lagoon.finance/vault/1/")
    assert other_chain.get_strategy_tags() is None

    monkeypatch.setattr(ERC7540Vault, "get_flags", lambda _self: {VaultFlag.illiquid})
    assert vault.get_flags() == {VaultFlag.illiquid}
