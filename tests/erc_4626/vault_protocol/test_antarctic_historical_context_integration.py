"""Guarded real Hypersync reads of an Antarctic settlement."""

import datetime
import os
from decimal import Decimal
from pathlib import Path

import pytest

from eth_defi.erc_4626.vault_protocol.antarctic.constants import ANTARCTIC_DEPLOYMENTS
from eth_defi.erc_4626.vault_protocol.antarctic.historical_context import AntarcticHistoricalContextStore, fetch_and_store_antarctic_history
from eth_defi.erc_4626.vault_protocol.antarctic.vault import AntarcticVault
from eth_defi.hypersync.utils import configure_hypersync_from_env
from eth_defi.provider.multi_provider import create_multi_provider_web3
from eth_defi.vault.base import VaultSpec

JSON_RPC_ARBITRUM = os.environ.get("JSON_RPC_ARBITRUM")
HYPERSYNC_API_KEY = os.environ.get("HYPERSYNC_API_KEY")
pytestmark = pytest.mark.skipif(not JSON_RPC_ARBITRUM or not HYPERSYNC_API_KEY, reason="JSON_RPC_ARBITRUM and HYPERSYNC_API_KEY required for real Antarctic integration")
#: Reviewed AMLP settlement. Both LP pools share the decoder, store and reader,
#: and the recorded-transport tests in ``test_antarctic.py`` cover both pools.
LIVE_SETTLEMENT = (505781464, 1789567885, 101000000, 112710028839529595053, 6253637183332, "0x375492548824f0e2590f176e517f33f6848339b835c68eac57dbb3410353695c")


def test_antarctic_real_hypersync_settlement(tmp_path: Path) -> None:
    """Read the reviewed settlement and replay a quiet range against real Hypersync."""
    web3 = create_multi_provider_web3(JSON_RPC_ARBITRUM)
    client = configure_hypersync_from_env(web3).hypersync_client
    assert client is not None
    deployment = ANTARCTIC_DEPLOYMENTS[0]
    block, timestamp, usdt, shares, tvl, transaction = LIVE_SETTLEMENT
    result = fetch_and_store_antarctic_history(web3=web3, hypersync_client=client, pool_start_blocks={deployment.address: block}, end_block=block + 1, context_path=tmp_path / "context.duckdb", timestamp_cache_path=tmp_path / "timestamps")
    assert result.observations_inserted == 1
    with AntarcticHistoricalContextStore(tmp_path / "context.duckdb") as store:
        observation = next(store.iter_settlements(deployment.address, block, block + 1))
        assert observation.block_timestamp == timestamp
        assert observation.transaction_hash == transaction
        assert (observation.raw_usdt, observation.raw_shares, observation.raw_tvl) == (usdt, shares, tvl)
        assert len(observation.block_hash) == 66  # noqa: PLR2004
    vault = AntarcticVault(web3, VaultSpec(42161, deployment.address))
    vault.historical_context_path = tmp_path / "context.duckdb"
    read = next(vault.get_historical_reader(False).fetch_contextual_historical_reads(block, block + 1, 1))
    assert read.share_price == Decimal(usdt) / Decimal(10**6) / (Decimal(shares) / Decimal(10**18))
    assert read.timestamp == datetime.datetime.fromtimestamp(timestamp, datetime.UTC).replace(tzinfo=None)
    replay = fetch_and_store_antarctic_history(web3=web3, hypersync_client=client, pool_start_blocks={deployment.address: block}, end_block=block + 1001, context_path=tmp_path / "context.duckdb", timestamp_cache_path=tmp_path / "timestamps")
    assert replay.observations_inserted == 0
    with AntarcticHistoricalContextStore(tmp_path / "context.duckdb") as store:
        assert store.fetch_cursor(deployment.address)[0] == block + 1001
