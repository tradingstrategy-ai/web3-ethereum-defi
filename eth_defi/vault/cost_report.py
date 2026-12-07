"""Reconcile a local vault cost smoke run against the published inventory.

The inventory supplies the coverage denominator. An observation supplies
the outcome for one selected vault, which can have a successful entry and
a failed or missing exit. :func:`summarise_cost_report` groups these rows
by chain and by (chain, protocol), retaining a separate distribution for
each direction and the optional third-party batch exit.

.. code-block:: text

    same inventory + unpriced chain slices or retries
                       |
                merge_cost_reports
                       |
              per-vault observations ----> gas units by group
                       |
              optional CLI USD quotes ---> priced costs by group

Gas statistics use successful routes. Each USD distribution also requires
every component of that particular amount to be priced, so execution and
full-cost medians can have different sample counts. An empty sample has a
count of zero and null extrema and median.

:func:`merge_cost_reports` takes slices in invocation order, keeps retry
evidence and rebuilds statistics from individual observations. Combining
precomputed medians would give a small slice the same weight as a large one.
"""

from collections import Counter, defaultdict
from decimal import Decimal, localcontext
from statistics import median

from eth_defi.chain import CHAIN_NAMES
from eth_defi.vault.cost_fee import complete_reference_totals, retain_complete_reference_fee
from eth_defi.vault.cost_simulation import normalise_vault_cost_attempt
from eth_defi.vault.cost_status import DIRECTIONS, VaultCostStatus

#: Report keys for investor routes, with the optional batch exit kept separate.
REPORT_DIRECTIONS: tuple[str, ...] = (*DIRECTIONS, "third_party_batch")

#: Preview reports sharing an inventory can be combined without rerunning the forks.
SCHEMA_VERSION: int = 2


def _decimal_precision(values: list[Decimal]) -> int:
    """Allow addition and averaging across native assets with different scales.

    :param values: Non-empty decimal fee or price sample.
    :return: Significant digits required to retain the sample precision.
    """
    whole_places = max(value.adjusted() for value in values)
    smallest_place = min(value.as_tuple().exponent for value in values)
    return whole_places - smallest_place + len(str(len(values))) + 2


def _statistics(values: list[int | Decimal], *, decimal_strings: bool = False) -> dict:
    """Summarise samples without rounding away an even-sized median.

    :param values: Successful measurements in one unit.
    :param decimal_strings: Encode prices as decimal strings for JSON.
    :return: Sample count and nullable minimum, median and maximum.
    """
    if not values:
        return {"count": 0, "min": None, "median": None, "max": None}
    minimum, maximum = min(values), max(values)
    if decimal_strings:
        decimals = [Decimal(value) for value in values]
        # An even median adds values that can have different decimal scales.
        with localcontext() as context:
            context.prec = _decimal_precision(decimals)
            middle = median(decimals)
        minimum, middle, maximum = (format(value, "f") for value in (minimum, middle, maximum))
    else:
        middle = median(values)
    return {"count": len(values), "min": minimum, "median": middle, "max": maximum}


def _summarise_group(inventory: list[dict], observations: list[dict], capped_out: set[str], priced: bool) -> dict:
    """Reconcile coverage and route statistics for one chain or protocol.

    :param inventory: Unique published stablecoin vaults in the group.
    :param observations: Selected vault records, including unattempted vaults.
    :param capped_out: Canonical IDs removed by the sampling cap.
    :param priced: Whether the standalone preview attempted USD conversion.
    :return: Coverage counts, failure reasons and statistics by direction and route.
    """
    counts = dict.fromkeys(("published", "ineligible", "eligible", "filtered_out", "capped_out", "selected", "attempted", "unattempted", "round_trips"), 0)
    counts["published"] = len(inventory)
    counts["eligible"] = sum(row["eligible"] for row in inventory)
    counts["ineligible"] = counts["published"] - counts["eligible"]
    counts["selected"] = len(observations)
    counts["capped_out"] = sum(row["vault_id"] in capped_out for row in inventory)
    counts["filtered_out"] = counts["eligible"] - counts["selected"] - counts["capped_out"]

    failure_reasons = Counter()
    unattempted_reasons = Counter()
    for row in observations:
        if any(direction in row and row[direction]["status"] != VaultCostStatus.too_small_tvl for direction in REPORT_DIRECTIONS):
            counts["attempted"] += 1
        else:
            unattempted_reasons[row.get("entry", {}).get("status") or row.get("missing_reason", "interrupted")] += 1
        if reason := row.get("missing_reason"):
            failure_reasons[reason] += 1
        counts["round_trips"] += bool(row.get("round_trip"))
    counts["unattempted"] = counts["selected"] - counts["attempted"]

    directions = {}
    for direction in REPORT_DIRECTIONS:
        statuses = dict.fromkeys((*[status.value for status in VaultCostStatus], "missing"), 0)
        gas = []
        usd_samples = {"execution_cost_usd": [], "total_cost_usd": []}
        execution_native = total_native = reference_native = 0
        reference_gaps = Counter()
        for row in observations:
            if direction == "third_party_batch" and not row.get("batch_expected"):
                continue
            attempt = row.get(direction)
            attempt = normalise_vault_cost_attempt(attempt) if attempt else None
            status = attempt["status"] if attempt else "missing"
            statuses[status] += 1
            if attempt and status not in {VaultCostStatus.success, VaultCostStatus.too_small_tvl} and not attempt.get("blocked_by_entry"):
                failure_reasons[attempt.get("reason") or status] += 1
            if status != "success":
                continue
            totals = attempt["totals"]
            gas.append(sum(total["gas_used"] for total in totals))
            execution_native += bool(totals) and all(total["execution_cost_raw"] is not None for total in totals)
            complete_totals = complete_reference_totals(attempt)
            total_native += bool(complete_totals)
            reference_native += bool(complete_totals and attempt.get("fee_estimate"))
            if not complete_totals:
                reasons = {fee["reason"] for step in attempt.get("steps", []) if (fee := step.get("reference_fee")) and fee.get("reason")}
                reference_gaps.update(reasons or {"missing_fee_inputs"})
            if priced:
                for key, samples in usd_samples.items():
                    priced_totals = complete_totals if key == "total_cost_usd" else totals
                    if priced_totals and all(total.get(key) is not None for total in priced_totals):
                        fees = [Decimal(total[key]) for total in priced_totals]
                        with localcontext() as context:
                            context.prec = _decimal_precision(fees)
                            samples.append(sum(fees))
        metrics = {"outcomes": statuses, "gas_used": _statistics(gas), "execution_native_count": execution_native, "total_native_count": total_native}
        metrics["reference_native_count"] = reference_native
        metrics["reference_gaps"] = dict(sorted(reference_gaps.items()))
        if priced:
            metrics.update({key: _statistics(samples, decimal_strings=True) for key, samples in usd_samples.items()})
        directions[direction] = metrics
    return {"counts": counts, "unattempted_reasons": dict(sorted(unattempted_reasons.items())), "failure_reasons": dict(sorted(failure_reasons.items())), "directions": directions}


def summarise_cost_report(report: dict) -> None:
    """Rebuild the chain and protocol breakdown from the inventory and latest observations.

    :param report: Mutable local report. Unpriced reports contain gas and
        native fee coverage. USD statistics are added after CLI pricing.
    """
    inventory = report["inventory"]
    by_chain, by_pair = defaultdict(list), defaultdict(list)
    observed_by_chain, observed_by_pair = defaultdict(list), defaultdict(list)
    for row in inventory["vaults"]:
        by_chain[row["chain_id"]].append(row)
        by_pair[row["chain_id"], row["protocol"]].append(row)
    for row in report["observations"]:
        observed_by_chain[row["chain_id"]].append(row)
        observed_by_pair[row["chain_id"], row["protocol"]].append(row)

    capped_out = set(report["capped_out"])
    priced = "usd_quotes" in report
    report["chains"] = [{"chain_id": chain_id, "chain_name": CHAIN_NAMES.get(chain_id), **_summarise_group(by_chain[chain_id], observed_by_chain[chain_id], capped_out, priced)} for chain_id in inventory["evm_chain_ids"]]
    report["chain_protocols"] = [{"chain_id": chain_id, "protocol": slug, **_summarise_group(rows, observed_by_pair[chain_id, slug], capped_out, priced)} for (chain_id, slug), rows in sorted(by_pair.items())]
    successes = sum(not row.get("missing_reason") and all(row.get(direction, {}).get("status") == "success" for direction in DIRECTIONS) and (not row.get("batch_expected") or row.get("third_party_batch", {}).get("status") == "success") for row in report["observations"])
    skipped = sum(row.get("entry", {}).get("status") == VaultCostStatus.too_small_tvl for row in report["observations"])
    report["counts"] = {"succeeded": successes, "failed": len(report["observations"]) - successes - skipped, "skipped": skipped}
    report["protocol_counts"] = dict(sorted(Counter(row["protocol"] for row in report["observations"]).items()))


def merge_cost_reports(reports: list[dict]) -> dict:
    """Combine unpriced chain slices and retries in invocation order.

    Preserve earlier observations and recovered chain errors for diagnosis.
    Keep an error current while a selected vault still carries its blocker.
    Mark eligible vaults from missing slices as interrupted and build the
    coverage denominator from the shared published inventory once.

    :param reports: Reports produced against the same snapshot with USD disabled.
    :return: Combined report ready for standalone USD enrichment.
    :raises ValueError: If reports have different snapshots or cannot be merged.
    """
    if not reports or any(report.get("schema_version") != SCHEMA_VERSION or "usd_quotes" in report for report in reports):
        raise ValueError("Merge requires unpriced reports from the current preview schema")
    inventory = reports[0]["inventory"]
    if any(report["inventory"] != inventory for report in reports[1:]):
        raise ValueError("Merge requires reports from the same published inventory")

    latest = {row["vault_id"]: {"vault_id": row["vault_id"], "chain_id": row["chain_id"], "protocol": row["protocol"], "missing_reason": "interrupted"} for row in inventory["vaults"] if row["eligible"]}
    exports, history = {}, []
    chain_errors, chain_error_history = [], []
    for report in reports:
        chain_errors.extend(report["chain_errors"])
        chain_error_history.extend(report.get("chain_error_history", []))
        history.extend(report.get("retry_history", []))
        for row in report["observations"]:
            vault_id = row["vault_id"]
            previous = latest[vault_id]
            existing = any(direction in previous for direction in REPORT_DIRECTIONS)
            has_update = any(direction in row for direction in REPORT_DIRECTIONS)
            if existing or previous.get("error"):
                history.append(previous.copy())
            if existing and not has_update:
                history.append(row)
                continue
            combined = {**previous, **row}
            combined["round_trip"] = bool(row.get("round_trip"))
            if not row.get("missing_reason"):
                combined.pop("missing_reason", None)
                combined.pop("error", None)
            latest[vault_id] = combined
        for record in report["vaults"]:
            vault_id = f"{record['chain_id']}-{record['address'].lower()}"
            if vault_id not in exports:
                exports[vault_id] = record
                continue
            routes = {route: directions.copy() for route, directions in exports[vault_id]["transaction_costs"].items()}
            exports[vault_id] = {**record, "transaction_costs": routes}
            for route, directions in record["transaction_costs"].items():
                for direction, outcome in directions.items():
                    target = routes.setdefault(route, {})
                    previous = target.get(direction, {}).get("last_success")
                    success = outcome["last_success"]
                    if success is None or retain_complete_reference_fee(previous, success):
                        success = previous
                    target[direction] = {**outcome, "last_success": success}

    observations = list(latest.values())
    blockers = {(row["chain_id"], row.get("missing_reason"), row.get("error")) for row in observations if row.get("error")}
    current_errors = []
    for error in chain_errors:
        key = (error["chain_id"], error["status"], error.get("error", error["status"]))
        if key in blockers:
            current_errors.append(error)
        else:
            chain_error_history.append(error)

    result = {
        "schema_version": SCHEMA_VERSION,
        "inventory": inventory,
        "filters": {"merged": True},
        "capped_out": [],
        "chain_errors": current_errors,
        "chain_error_history": chain_error_history,
        "observations": observations,
        "vaults": list(exports.values()),
        "retry_history": history,
    }
    summarise_cost_report(result)
    return result
