"""Inspect investor gas costs across chains using a disposable scanner snapshot.

.. code-block:: text

    new run                             merge saved runs
    -------                             ----------------
    catalogue + prices or saved JSON    unpriced reports from one inventory
                  |                                        |
       copy inputs to scratch space                merge_cost_reports
                  |                                        |
       run migration 122 preview                           |
                  +-------------------+--------------------+
                                      |
                            optional USD pricing
                                      |
                           JSON and terminal tables

Set ``PIPELINE_DATA_DIR`` to the input directory. The preview copies
publisher inputs and redirects the publisher caches to scratch space.
Set ``VAULT_COST_CHAINS`` or ``VAULT_COST_VAULT_IDS`` to select vaults,
``VAULT_COST_MAX_PER_GROUP`` to cap each chain/protocol pair, and
``VAULT_COST_MAX_WORKERS`` to change the four-worker default.

For a split run, set ``VAULT_COST_PRICE_USD=false`` on each slice. Pass the
saved report paths in order through ``VAULT_COST_MERGE_REPORTS`` to combine
them and price the native costs with a common set of current quotes.
``VAULT_COST_REPORT`` selects the output path. The report is written even
when a selected vault fails, so the operator can inspect individual routes.
"""

import json
import logging
import os
import shlex
import shutil
from decimal import Decimal, localcontext
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from uuid import uuid4

from requests.exceptions import RequestException
from tabulate import tabulate

from eth_defi.chain import CHAIN_GAS_TOKEN_TICKERS, CHAIN_NAMES
from eth_defi.compat import native_datetime_utc_now
from eth_defi.gasd_price import get_current_gas_token_price
from eth_defi.utils import setup_console_logging
from eth_defi.vault.backup import write_json_atomic
from eth_defi.vault.cost_fee import complete_reference_totals
from eth_defi.vault.cost_report import REPORT_DIRECTIONS, merge_cost_reports, summarise_cost_report
from eth_defi.vault.scan_all_chains import build_chain_configs
from eth_defi.vault.vaultdb import get_pipeline_data_dir
from eth_defi.vault_protocols.migration import discover_migrations, run_pending_migrations

logger = logging.getLogger(__name__)

#: Packaged migration selected for the isolated local preview.
MIGRATION: str = "122-vault-cost-simulation.py"

#: Pipeline inputs copied when available. A saved public export can supply the candidate list on its own.
INPUT_FILES: tuple[str, ...] = (
    "vault-metadata-db.pickle",
    "cleaned-vault-prices-1h.parquet",
    "vault-export-state.json",
    "top_vaults_by_chain.json",
)


#: Chains whose current simulator emits native fee amounts denominated in wei.
WEI_FEE_CHAINS: frozenset[int] = frozenset((1, 10, 8453))

#: Map native integer-string amounts to their equivalent USD fields.
USD_FIELDS: tuple[tuple[str, str], ...] = (
    ("execution_cost_raw", "execution_cost_usd"),
    ("rollup_data_fee_raw", "rollup_data_fee_usd"),
    ("total_cost_raw", "total_cost_usd"),
)


def add_usd_prices(report: dict) -> None:
    """Price the native fees already measured by the Anvil preview.

    Share each market quote across chains that use the same fee asset.
    A quote only converts established native amounts. Missing rollup
    charges can still leave the full-route cost unavailable.

    :param report: Mutable report produced by the local migration preview or
        by :func:`~eth_defi.vault.cost_report.merge_cost_reports`.
    """
    quotes = {}
    report["usd_quotes"] = quotes
    for row in report["observations"]:
        for direction in REPORT_DIRECTIONS:
            attempt = row.get(direction)
            if not attempt:
                continue
            # A merged report can share unpriced evidence with its retry history.
            totals = [total.copy() for total in attempt["totals"]]
            priced_attempt = {**attempt, "totals": totals}
            row[direction] = priced_attempt
            estimate = attempt.get("fee_estimate")
            estimated_totals = [total.copy() for total in estimate["totals"]] if estimate else []
            if estimate:
                priced_attempt["fee_estimate"] = {**estimate, "totals": estimated_totals}
            complete_totals = complete_reference_totals(priced_attempt)
            for total in (*totals, *estimated_totals):
                total.update(dict.fromkeys(usd_field for _, usd_field in USD_FIELDS))
                chain_id = total["chain_id"]
                ticker = CHAIN_GAS_TOKEN_TICKERS.get(chain_id)
                decimals = total.get("fee_decimals", 18 if chain_id in WEI_FEE_CHAINS else None)
                if ticker is None:
                    total["usd_status"] = "unsupported_asset"
                    continue
                if all(total.get(raw_field) is None for raw_field, _ in USD_FIELDS):
                    total["usd_status"] = "native_cost_unavailable"
                    continue
                if total["fee_asset"] != ticker:
                    total["usd_status"] = "fee_asset_mismatch"
                    continue
                if decimals is None:
                    total["usd_status"] = "fee_units_unavailable"
                    continue
                if ticker not in quotes:
                    quote = {"source": "DefiLlama", "lookup_at": native_datetime_utc_now().isoformat() + "Z"}
                    try:
                        quote["price_usd"] = str(get_current_gas_token_price(chain_id))
                        quote["status"] = "priced"
                    except RequestException:
                        quote["status"] = "provider_error"
                        logger.warning("Could not fetch the %s gas token price", ticker, exc_info=True)
                    except ValueError:
                        quote["status"] = "invalid_quote"
                        logger.warning("Gas token quote for %s is unavailable or invalid", ticker, exc_info=True)
                    quotes[ticker] = quote

                quote = quotes[ticker]
                total["usd_status"] = quote["status"]
                total["usd_quote"] = ticker
                if quote["status"] != "priced":
                    continue
                price = Decimal(quote["price_usd"])
                for raw_field, usd_field in USD_FIELDS:
                    raw = total.get(raw_field)
                    if raw is not None and (raw_field != "total_cost_raw" or any(total is component for component in complete_totals)):
                        with localcontext() as context:
                            context.prec = len(raw) + len(price.as_tuple().digits)
                            total[usd_field] = format(Decimal(raw).scaleb(-decimals) * price, "f")
    summarise_cost_report(report)


def _display_statistics(statistics: dict, *, usd: bool = False) -> str:
    """Format route statistics without rounding the underlying report.

    :param statistics: Count and nullable min, median and max values.
    :param usd: Format decimal strings as dollar amounts.
    :return: Compact table cell with the actual priced sample count for USD.
    """
    if not statistics["count"]:
        return "—"
    values = (statistics[key] for key in ("min", "median", "max"))
    if usd:
        return " / ".join(f"${Decimal(value):,.6f}" for value in values) + f" (n={statistics['count']})"
    return " / ".join(f"{value:,}" for value in values)


def _log_breakdown(report: dict) -> None:
    """Show chain and protocol coverage, then direction statistics.

    :param report: Completed local smoke report with optional USD summaries.
    """
    chain_rows = []
    for row in report["chains"]:
        entry = row["directions"]["entry"]["outcomes"]
        exit_ = row["directions"]["exit"]["outcomes"]
        chain_rows.append(
            (
                row["chain_id"],
                row["chain_name"] or "",
                *(row["counts"][key] for key in ("published", "eligible", "selected", "attempted", "round_trips")),
                entry["success"],
                sum(entry.values()) - entry["success"],
                exit_["success"],
                sum(exit_.values()) - exit_["success"],
                ", ".join(row["unattempted_reasons"]),
            )
        )
    chain_headers = ("Chain ID", "Chain", "Published", "Eligible", "Selected", "Attempted", "Round trips", "Entry success", "Entry incomplete", "Exit success", "Exit incomplete", "Unattempted reasons")
    logger.info("\n%s", tabulate(chain_rows, headers=chain_headers))
    priced = "usd_quotes" in report
    headers = ("Chain ID", "Protocol", "Route", "Published", "Eligible", "Selected", "Successes", "Gas min / median / max")
    if priced:
        headers += ("Execution USD min / median / max", "Full USD min / median / max")
    table = []
    for group in report["chain_protocols"]:
        counts = group["counts"]
        for direction, metrics in group["directions"].items():
            if direction == "third_party_batch" and not any(metrics["outcomes"].values()):
                continue
            row = (group["chain_id"], group["protocol"], direction, counts["published"], counts["eligible"], counts["selected"], metrics["outcomes"]["success"], _display_statistics(metrics["gas_used"]))
            if priced:
                row += tuple(_display_statistics(metrics[key], usd=True) for key in ("execution_cost_usd", "total_cost_usd"))
            table.append(row)
    logger.info("\n%s", tabulate(table, headers=headers))


def _simulate_locally(source: Path, report: Path) -> dict:
    """Run migration 122 against a copy of the publisher inputs.

    The exporter can write sticky qualification and metrics caches during a
    preview. Point both at the temporary directory so the operator can inspect
    a fresh run without advancing the scanner's state.

    :param source: Local pipeline snapshot to copy into the disposable preview.
    :param report: Destination for the gas and native report produced by the migration.
    :return: Parsed gas and native report.
    """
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
    return json.loads(report.read_text())


def main() -> None:
    """Run or combine local vault cost simulations and optionally price the report.

    :raises SystemExit: With status 1 if any selected vault failed its preview.
    """
    setup_console_logging(default_log_level="info")
    default_report = Path(gettempdir()) / f"vault-cost-{uuid4().hex}.json"
    path = Path(os.environ.get("VAULT_COST_REPORT", default_report)).resolve()
    price_usd = os.environ.get("VAULT_COST_PRICE_USD", "true").lower()
    if price_usd not in ("true", "false"):
        raise ValueError("VAULT_COST_PRICE_USD must be true or false")

    merge_paths = shlex.split(os.environ.get("VAULT_COST_MERGE_REPORTS", ""))
    if merge_paths:
        report = merge_cost_reports([json.loads(Path(value).read_text()) for value in merge_paths])
    else:
        source = get_pipeline_data_dir()
        report = _simulate_locally(source, path)
        report["source_directory"] = str(source)

    observed_names = {CHAIN_NAMES.get(chain_id, "").casefold() for chain_id in report["inventory"]["evm_chain_ids"]}
    report["configured_chains_absent"] = [config.name for config in build_chain_configs() if config.name.casefold() not in observed_names]
    if price_usd == "true":
        add_usd_prices(report)
    write_json_atomic(path, report)
    _log_breakdown(report)
    logger.info("Vault cost smoke report saved to %s", path)
    if report["counts"]["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
