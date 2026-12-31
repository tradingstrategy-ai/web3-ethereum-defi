"""Verify sampled Pear NAV and the one-off import into the vault pipeline."""

import datetime
from unittest.mock import Mock

from eth_typing import HexAddress

from eth_defi.erc_4626.vault_protocol.pear.constants import PEAR_FIRST_DEPOSIT_BLOCKS
from eth_defi.erc_4626.vault_protocol.pear.offchain_data import fetch_pear_hourly_nav

ADDRESS = HexAddress("0x65c9f4665c7d9ce96f53aafc67796dcad46f4096")
LAUNCH = PEAR_FIRST_DEPOSIT_BLOCKS[ADDRESS]
START = datetime.datetime.fromisoformat("2026-09-14")


def test_pear_hourly_nav_preserves_source_observation() -> None:
    """Scale Pear fixed-point values and retain the final funded observation within bounds."""
    session = Mock()
    session.get.return_value.json.return_value = {"points": [{"bucket": f"2026-09-14T{hour}:15:30.125Z", "blockNumber": str(LAUNCH + offset), "totalSupply": str(supply), "totalAssets": "1250000", "sharePrice": "1250000000000000000"} for hour, offset, supply in [("00", -1, 0), ("00", 1, 1000000), ("00", 2, 1000000), ("01", 3, 1000000), ("02", 4, 1000000)]]}
    rows = list(fetch_pear_hourly_nav(session, ADDRESS, START, START + datetime.timedelta(hours=3), end_block=LAUNCH + 4))
    assert [(row["timestamp"], row["block_number"]) for row in rows] == [
        (START.replace(minute=15, second=30, microsecond=125000), LAUNCH + 2),
        (START.replace(hour=1, minute=15, second=30, microsecond=125000), LAUNCH + 3),
    ]
    assert [(row["share_price"], row["total_assets"], row["total_supply"]) for row in rows] == [(1.25, 1.25, 1)] * 2
