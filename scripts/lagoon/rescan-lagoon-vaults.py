"""Rescan stored Lagoon vaults and check their descriptions and status.

Asks `Lagoon <https://app.lagoon.finance/>`__ about every stored vault again,
runs the normal metadata scan on it, and prints descriptions, warnings and
blacklist status before and after. Saves nothing unless ``DRY_RUN=false``.

Use numbered migrations, not this script, to repair production data.

Usage:

.. code-block:: shell

    # Preview. Safe while the scanner runs.
    source .local-test.env && poetry run python scripts/lagoon/rescan-lagoon-vaults.py

    # Save, with the looped scanner stopped
    source .local-test.env && DRY_RUN=false poetry run python scripts/lagoon/rescan-lagoon-vaults.py

    # After an export, also check what the website receives
    source .local-test.env && TOP_VAULTS_JSON=top_vaults_by_chain.json poetry run python scripts/lagoon/rescan-lagoon-vaults.py

Environment variables:

- ``DRY_RUN``: preview only. Default: true.
- ``CHAIN_ID``: limit to one chain. Default: all.
- ``VAULT_IDS``: comma-separated ``chain-address`` IDs. Default: all.
- ``VAULT_DB_PATH``: use a copy of the database, kept in its own directory.
  Default: the production database, which follows ``PIPELINE_DATA_DIR``.
- ``TOP_VAULTS_JSON``: published file to check as well. Default: none.
- ``OUTPUT_DIR``: where the CSV and Markdown reports go. Default: a temporary
  directory.
- ``MAX_WORKERS``: parallel reads. Default: 4.
- ``JSON_RPC_<CHAIN>``: RPC URL of every scanned chain.

Exits with status 1 if a vault could not be checked or a check failed.
"""

import os
import sys

from eth_defi.coloured_logging import setup_console_logging
from eth_defi.erc_4626.vault_protocol.lagoon.rescan import LagoonRescanSettings, run_lagoon_rescan


def main() -> None:
    """Run with the settings from the environment."""
    setup_console_logging()
    if not run_lagoon_rescan(LagoonRescanSettings.from_environment(os.environ)):
        sys.exit(1)


if __name__ == "__main__":
    main()
