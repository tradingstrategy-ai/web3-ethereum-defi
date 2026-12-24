# IchiV3 LS fill replay

These 102 public perpetual fills cover vault
`0x3df9769bbbb335340872f01d8157c779d73c6ed0` from 1 December 2025
00:00 UTC through 28 December 2025 00:00 UTC. They come from the archived
Hyperliquid fill partitions for those dates. The replay maps the stored
columns to the `userFillsByTime` response fields, preserves decimal values
as strings and orders fills by timestamp and trade ID.

The snapshot keeps the original fixed-period reconstruction, position P&L
and combined analysis expectations reproducible after the live API no longer
returns fills for that window.
