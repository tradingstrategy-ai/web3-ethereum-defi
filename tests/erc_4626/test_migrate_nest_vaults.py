"""Safety checks for Nest metadata migration and historical backfill."""

import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.vault import scan_all_chains
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.vaultdb import VaultDatabase

ARC_VAULT_ADDRESS = "0xd258029cf5a177e3306e09fbea63424543a505c0"
FIRST_SEEN = datetime.datetime(2026, 9, 1, tzinfo=datetime.UTC).replace(tzinfo=None)
UPDATED_AT = datetime.datetime(2026, 10, 6, tzinfo=datetime.UTC).replace(tzinfo=None)


@pytest.fixture
def arc_route() -> dict:
    """Give tests one active Arc route with a published history lower bound.

    :return:
        First-party metadata fields consumed by the migration.
    """
    return {
        "chain_id": 5042,
        "vault_address": ARC_VAULT_ADDRESS,
        "slug": "nest-opal-vault",
        "status": "active",
        "start_block": 20_362_264,
        "display_name": "BlackOpal LiquidStone II",
        "short_description": "Short-term payment financing.",
        "description": "Brazilian card receivables.",
        "yield_origin": "Payment financing.",
        "risk_summary": "Borrower default risk.",
        "underlying_risks": "Servicing risk.",
    }


@pytest.mark.parametrize("chain_id", [5042, 480, 98866])
def test_seeded_nest_history_start_survives_routine_admission(chain_id: int, arc_route: dict, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep the imported lower bound when a routine scan has no reader state.

    This exercises the real all-chain selector with zero observed deposits and
    a source horizon more than 14 days after the published start. The historical
    writer receives the complete lower bound rather than a recent bootstrap.

    :param chain_id: Arc, Worldchain or Plume chain identifier.
    :param arc_route: Example Nest metadata with a published start block.
    :param monkeypatch: Replace network reads and capture writer selection.
    :param tmp_path: Isolated scanner metadata and state paths.
    """
    spec = VaultSpec(chain_id, ARC_VAULT_ADDRESS)
    detection = ERC4262VaultDetection(chain=chain_id, address=ARC_VAULT_ADDRESS, first_seen_at_block=arc_route["start_block"], first_seen_at=FIRST_SEEN, features={ERC4626Feature.nest_like}, updated_at=UPDATED_AT, deposit_count=0, redeem_count=0)
    path = tmp_path / "metadata.pickle"
    VaultDatabase(rows={spec: {"_detection_data": detection}}).write(path)
    web3 = SimpleNamespace(eth=SimpleNamespace(chain_id=chain_id, block_number=27_000_000))
    vault = SimpleNamespace(address=ARC_VAULT_ADDRESS, first_seen_at_block=None, get_spec=lambda: spec)
    monkeypatch.setattr(scan_all_chains, "create_multi_provider_web3", lambda *_args, **_kwargs: web3)
    monkeypatch.setattr(scan_all_chains, "get_almost_latest_block_number", lambda connection: connection.eth.block_number)
    monkeypatch.setattr(scan_all_chains, "TokenDiskCache", SimpleNamespace)
    monkeypatch.setattr(scan_all_chains, "configure_hypersync_from_env", lambda *_args, **_kwargs: SimpleNamespace(hypersync_client=None))
    monkeypatch.setattr(scan_all_chains, "create_vault_instance", lambda *_args, **_kwargs: vault)

    def write_prices(**kwargs: object) -> dict:
        """Check that admission preserves the imported history boundary.

        :param kwargs: Options from the real recurring price selector.
        :return: Minimal successful historical scan summary.
        """
        assert kwargs["vaults"] == [vault]
        assert vault.first_seen_at_block == arc_route["start_block"]
        assert kwargs["reader_states"] == {}
        assert kwargs["vault_addresses"] == {ARC_VAULT_ADDRESS}
        return {"reader_states": {}, "rows_written": 1, "freshness_rows_written": 0, "freshness_eligible_vaults": 0, "overdue_vaults": {}, "unknown_conversion_vaults": [], "start_block": arc_route["start_block"], "end_block": 27_000_000}

    monkeypatch.setattr(scan_all_chains, "scan_historical_prices_to_parquet", write_prices)
    success, metrics = scan_all_chains.scan_prices_for_chain("https://rpc.example", 1, "1h", vault_db_path=path, reader_state_path=tmp_path / "readers.pickle", uncleaned_price_path=tmp_path / "prices.parquet")
    assert success
    assert metrics["rows_written"] == 1
    assert metrics["tvl_probe_candidates"] == 0
