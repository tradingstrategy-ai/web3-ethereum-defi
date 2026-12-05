"""Inspect vault transaction costs using a disposable numbered migration preview.

Set PIPELINE_DATA_DIR to the local catalogue and cleaned price snapshot.
VAULT_COST_CHAINS and VAULT_COST_VAULT_IDS optionally limit a smoke run.
VAULT_COST_REPORT overrides the destination of the export-shaped JSON report.
"""

import json
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from uuid import uuid4

from eth_defi.utils import setup_console_logging
from eth_defi.vault.vaultdb import get_pipeline_data_dir
from eth_defi.vault_protocols.migration import discover_migrations, run_pending_migrations

#: Packaged migration selected for the isolated local preview.
MIGRATION: str = "122-vault-cost-simulation.py"

#: Pipeline inputs copied when available. A saved public export can supply the candidate list on its own.
INPUT_FILES: tuple[str, ...] = (
    "vault-metadata-db.pickle",
    "cleaned-vault-prices-1h.parquet",
    "vault-export-state.json",
    "top_vaults_by_chain.json",
)


def main() -> None:
    """Run migration 122 against a copy of the publisher inputs.

    The exporter can write sticky qualification and metrics caches during a
    preview. Point both at the temporary directory so the operator can inspect
    a fresh run without advancing the scanner's state. The JSON report
    survives cleanup at the requested destination.

    :raises SystemExit: With status 1 if any selected vault failed its preview.
    """
    setup_console_logging(default_log_level="info")
    source = get_pipeline_data_dir()
    default_report = Path(gettempdir()) / f"vault-cost-{uuid4().hex}.json"
    report = Path(os.environ.get("VAULT_COST_REPORT", default_report)).resolve()
    spec = next(spec for spec in discover_migrations() if spec.name == MIGRATION)
    with TemporaryDirectory(prefix="vault-cost-preview-") as directory:
        root = Path(directory)
        data = root / "data"
        scripts = root / "scripts"
        data.mkdir()
        scripts.mkdir()
        for name in INPUT_FILES:
            if (source / name).is_file():
                shutil.copy2(source / name, data / name)
        (scripts / MIGRATION).write_bytes(spec.source)
        os.environ["VAULT_COST_LOCAL_REPORT"] = str(report)
        os.environ["VAULT_EXPORT_STATE_PATH"] = str(data / "vault-export-state.json")
        os.environ["VAULT_METRICS_STATE_PATH"] = str(data / "vault-metrics-state.json")
        run_pending_migrations(dry_run=True, data_dir=data, scripts_dir=scripts)
    if json.loads(report.read_text())["counts"].get("failed"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
