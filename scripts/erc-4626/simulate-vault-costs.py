"""Run the vault cost daemon after scanner inventory publication."""

import os

from eth_defi.utils import setup_console_logging
from eth_defi.vault.cost_worker import run_worker
from eth_defi.vault.vaultdb import get_pipeline_data_dir


def main() -> None:
    """Run the worker with its configured chain subset and poll interval."""
    setup_console_logging(default_log_level="info")
    interval = float(os.environ.get("VAULT_COST_POLL_SECONDS", "60"))
    if interval <= 0:
        raise ValueError("VAULT_COST_POLL_SECONDS must be positive")
    run_worker(
        get_pipeline_data_dir().resolve(),
        chains={int(value) for value in os.environ.get("VAULT_COST_CHAINS", "").split()},
        poll_seconds=interval,
        once=os.environ.get("VAULT_COST_ONCE", "false").lower() == "true",
    )


if __name__ == "__main__":
    main()
