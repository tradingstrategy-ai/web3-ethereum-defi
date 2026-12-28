"""D2 Finance vault deployments."""

import datetime

from eth_typing import HexAddress

#: HGB emitted EpochStarted but no Deposit or Withdraw events. Use the
#: configuration block and its Hypersync timestamp, not the API listing date.
D2_HGB_LEAD = (999, HexAddress("0x0f00008223b4d4c2c466b4456df1d483743cbd60"), 3_009_362, datetime.datetime(2025, 4, 26, 13, 53, tzinfo=datetime.UTC).replace(tzinfo=None))
