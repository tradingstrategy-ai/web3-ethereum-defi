"""Check the coverage and pricing reported by the local vault cost preview.

Controlled fork results, token quotes and publisher inputs let the tests vary
which vaults qualified, which routes completed, and which native fees can
be priced. A failed quote must leave a successful gas measurement in the report.

The merge cases replay chain slices and retries from the same inventory.
They check that the latest observations determine current coverage while
earlier failures remain available to diagnose an interrupted run.
"""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

import pytest
from hexbytes import HexBytes
from requests.exceptions import Timeout

from eth_defi.vault.cost_report import merge_cost_reports
from eth_defi.vault.cost_simulation import VaultCostCandidate, VaultCostForkPoint, VaultCostObservation, VaultCostSimulator, VaultCostStatus, VaultCostStep
from eth_defi.vault.cost_worker import inspect_inventory, make_candidates
from eth_defi.vault.deposit_redeem import VaultRequestInvariantViolation


@pytest.fixture
def preview_script() -> ModuleType:
    """Load the operator entry point without executing its main function."""
    path = Path(__file__).resolve().parents[2] / "scripts/erc-4626/preview-vault-cost-simulations.py"
    spec = spec_from_file_location("preview_vault_cost_simulations", path)
    assert spec and spec.loader
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _vault(chain_id: int, index: int, **overrides: object) -> dict:
    """Create the published fields used for candidate selection."""
    return {"chain_id": chain_id, "address": f"0x{index:040x}", "protocol_slug": "ember", "denomination": "USDC", "current_nav": 10_000 + index, "deposit_permission": "permissionless", **overrides}


def _fork(monkeypatch: pytest.MonkeyPatch, *, failing_chain: int | None = None, interrupted_chain: int | None = None) -> None:
    """Substitute receipt-backed observations at the worker's fork boundary."""

    class ReceiptSimulator:
        usable = True

        def simulate(self, candidate: VaultCostCandidate, directions: tuple[str, ...], *, batch_payout: bool) -> dict[str, VaultCostObservation]:
            if candidate.chain_id == interrupted_chain:
                raise VaultRequestInvariantViolation("Vault request event missing from the receipt")
            results = {}
            for direction in directions:
                gas = 100_000 + int(candidate.address, 16)
                results[direction] = VaultCostObservation(
                    direction,
                    "direct_investor_claim" if candidate.protocol == "upshift" and direction == "exit" and not batch_payout else "direct_investor",
                    "2026-12-05T00:00:00Z",
                    42,
                    "0x12",
                    status=VaultCostStatus.success,
                    settlement={"transaction_hashes": ["0x99"], "time_advanced_seconds": 1, "synthetic_assets_injected_raw": "0"},
                    steps=[VaultCostStep("approve", candidate.chain_id, "0x13", gas, gas, gas, "6000000000", "600000000000000", "ETH")],
                )
            return results

    @contextmanager
    def fork(rpc_url: str, chain_id: int, *, point: VaultCostForkPoint) -> Iterator[ReceiptSimulator]:
        if chain_id == failing_chain:
            raise RuntimeError("RPC rejected the fork block")
        yield ReceiptSimulator()

    monkeypatch.setenv("VAULT_COST_MAX_WORKERS", "1")
    monkeypatch.setattr(VaultCostSimulator, "fetch_fork_point", lambda rpc_url, chain_id: VaultCostForkPoint(42, HexBytes("0x12"), None, "test"))
    monkeypatch.setattr(VaultCostSimulator, "fork", fork)
    for name in ("ETHEREUM", "BASE", "ARBITRUM", "SONIC"):
        monkeypatch.setenv(f"JSON_RPC_{name}", "http://127.0.0.1:8545")
    monkeypatch.delenv("JSON_RPC_OPTIMISM", raising=False)
    for key in ("VAULT_COST_LOCAL_REPORT", "VAULT_EXPORT_STATE_PATH", "VAULT_METRICS_STATE_PATH"):
        monkeypatch.setenv(key, "")
    for key in ("VAULT_COST_CHAINS", "VAULT_COST_VAULT_IDS", "VAULT_COST_MAX_PER_GROUP", "VAULT_COST_PRICE_USD", "VAULT_COST_MERGE_REPORTS"):
        monkeypatch.delenv(key, raising=False)


def test_preview_breaks_down_coverage_and_preserves_quote_failures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, preview_script: ModuleType) -> None:
    _fork(monkeypatch, failing_chain=42161, interrupted_chain=146)
    vaults = [
        _vault(1, 1),
        _vault(1, 1),
        _vault(1, 2),
        _vault(10, 3),
        _vault(10, 11, current_nav=56.99, peak_nav=18_089.48),
        _vault(8453, 4),
        _vault(8453, 5, protocol_slug="morpho", deposit_manager=None),
        _vault(143, 6, denomination="WETH"),
        _vault(42161, 7),
        _vault(9999, 8),
        _vault(1, 9, protocol_slug="upshift"),
        _vault(146, 10),
    ]
    (tmp_path / "top_vaults_by_chain.json").write_text(json.dumps({"vaults": vaults}))
    path = tmp_path / "preview.json"
    monkeypatch.setenv("PIPELINE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("VAULT_COST_REPORT", str(path))
    calls: list[int] = []

    def price(chain_id: int) -> float:
        calls.append(chain_id)
        return 2_500.0

    monkeypatch.setattr(preview_script, "get_current_gas_token_price", price)
    with pytest.raises(SystemExit) as failure:
        preview_script.main()
    assert failure.value.code == 1
    report = json.loads(path.read_text())
    assert calls == [1]
    assert report["counts"] == {"succeeded": 4, "failed": 3, "skipped": 1}
    assert report["inventory"]["mode"] == "saved_export"
    assert report["inventory"]["non_evm_chains"] == [{"chain_id": 9999, "published": 1}]
    assert report["chain_errors"] == [
        {"chain_id": 10, "status": "missing_rpc", "rpc_env": "JSON_RPC_OPTIMISM"},
        {"chain_id": 146, "status": "interrupted", "error": "VaultRequestInvariantViolation"},
        {"chain_id": 42161, "status": "fork_failed", "error": "RuntimeError"},
    ]

    groups = {(row["chain_id"], row["protocol"]): row for row in report["chain_protocols"]}
    mainnet = groups[1, "ember"]
    assert mainnet["counts"]["published"] == mainnet["counts"]["selected"] == 2
    assert mainnet["directions"]["entry"]["gas_used"] == {"count": 2, "min": 100_001, "median": 100_001.5, "max": 100_002}
    assert groups[8453, "morpho"]["counts"]["ineligible"] == 1
    optimism = groups[10, "ember"]
    assert optimism["directions"]["exit"]["gas_used"]["median"] is None
    assert optimism["counts"]["attempted"] == 0
    assert optimism["unattempted_reasons"] == {"missing_rpc": 1, "too_small_tvl": 1}
    assert optimism["failure_reasons"] == {"missing_rpc": 1}
    batch = groups[1, "upshift"]["directions"]["third_party_batch"]
    assert batch["gas_used"]["count"] == 1 and batch["gas_used"]["median"] == 100_009

    base = groups[8453, "ember"]["directions"]["entry"]
    assert base["execution_cost_usd"]["min"] == "1.5000000000000000000"
    assert base["total_cost_usd"]["count"] == 0
    assert mainnet["directions"]["exit"]["total_cost_usd"]["count"] == 2
    priced = report["observations"][0]
    assert priced["exit"]["settlement"]["transaction_hashes"] == ["0x99"]
    assert priced["exit"]["observed_at"] == "2026-12-05T00:00:00Z"
    assert report["usd_quotes"]["ETH"]["lookup_at"].endswith("Z")

    def fail_quote(chain_id: int) -> float:
        raise Timeout("quote request timed out")

    monkeypatch.setenv("VAULT_COST_CHAINS", "1")
    monkeypatch.setattr(preview_script, "get_current_gas_token_price", fail_quote)
    preview_script.main()
    report = json.loads(path.read_text())
    assert report["counts"] == {"succeeded": 3, "failed": 0, "skipped": 0}
    assert report["usd_quotes"]["ETH"]["status"] == "provider_error"
    assert report["observations"][0]["entry"]["totals"][0]["total_cost_usd"] is None


def test_preview_caps_per_pair_and_retains_retry_evidence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fork(monkeypatch)
    vaults = [_vault(1, 1), _vault(1, 2), _vault(8453, 3)]
    (tmp_path / "top_vaults_by_chain.json").write_text(json.dumps({"vaults": vaults}))
    path = tmp_path / "report.json"
    monkeypatch.setenv("VAULT_COST_MAX_PER_GROUP", "1")
    inspect_inventory(tmp_path, path)
    capped = json.loads(path.read_text())
    assert {row["vault_id"] for row in capped["observations"]} == {f"1-{vaults[1]['address']}", f"8453-{vaults[2]['address']}"}
    assert capped["chains"][0]["counts"]["capped_out"] == 1
    incomplete = merge_cost_reports([capped])
    assert incomplete["chains"][0]["unattempted_reasons"] == {"interrupted": 1}

    monkeypatch.setenv("VAULT_COST_CHAINS", "1")
    monkeypatch.setenv("VAULT_COST_VAULT_IDS", " ".join(f"{row['chain_id']}-{row['address']}" for row in vaults))
    inspect_inventory(tmp_path, path)
    retry = json.loads(path.read_text())
    assert len(retry["observations"]) == 2
    assert retry["filters"]["omitted_ids"] == {f"8453-{vaults[2]['address']}": "chain_filter"}
    vault_id = f"1-{vaults[1]['address']}"
    latest = next(row for row in retry["observations"] if row["vault_id"] == vault_id)
    latest["entry"].update(fee_estimate=None, steps=[{"reference_fee": {"reason": "source_price_unavailable"}}])
    exported = next(row for row in retry["vaults"] if row["address"] == vault_id.split("-", 1)[1])
    exported["transaction_costs"]["default"]["entry"] = {
        "last_success": latest["entry"],
        "last_attempt": latest["entry"],
    }
    retry["observations"][1]["exit"]["status"] = "failed"
    retry["observations"][1]["exit"]["reason"] = "test_revert"
    retry["observations"][1]["round_trip"] = False
    merged = merge_cost_reports([capped, retry])
    assert merged["counts"] == {"succeeded": 2, "failed": 1, "skipped": 0}
    assert len(merged["observations"]) == 3
    assert merged["chains"][0]["counts"]["round_trips"] == 1
    assert merged["retry_history"][0]["exit"]["status"] == "success"
    assert merged["chain_protocols"][0]["failure_reasons"] == {"The earlier simulation reported test revert.": 1}
    entry = next(row for row in merged["vaults"] if row["address"] == exported["address"])["transaction_costs"]["default"]["entry"]
    assert entry["last_attempt"]["fee_estimate"] is None
    assert "fee_estimate" not in entry["last_success"]
    assert entry["last_success"]["totals"][0]["total_cost_raw"] == "600000000000000"
    assert merged["chains"][0]["directions"]["entry"]["reference_gaps"] == {"source_price_unavailable": 1}


def test_preview_moves_recovered_chain_errors_to_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the original fork failure visible until all affected vaults are retried."""
    _fork(monkeypatch, failing_chain=42161)
    vaults = [_vault(42161, 1), _vault(42161, 2)]
    (tmp_path / "top_vaults_by_chain.json").write_text(json.dumps({"vaults": vaults}))
    path = tmp_path / "report.json"
    inspect_inventory(tmp_path, path)
    failed = json.loads(path.read_text())
    assert failed["chain_errors"] == [{"chain_id": 42161, "status": "fork_failed", "error": "RuntimeError"}]

    _fork(monkeypatch)
    slices = [failed]
    for vault in vaults:
        monkeypatch.setenv("VAULT_COST_VAULT_IDS", f"42161-{vault['address']}")
        inspect_inventory(tmp_path, path)
        slices.append(json.loads(path.read_text()))

    partial = merge_cost_reports(slices[:2])
    assert partial["counts"] == {"succeeded": 1, "failed": 1, "skipped": 0}
    assert partial["chain_errors"] == failed["chain_errors"]
    recovered = merge_cost_reports(slices)
    assert recovered["counts"] == {"succeeded": 2, "failed": 0, "skipped": 0}
    assert recovered["chain_errors"] == []
    assert recovered["chain_error_history"] == failed["chain_errors"]


def test_catalogue_preview_uses_the_exporters_candidate_set(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fork(monkeypatch)
    vaults = [_vault(1, 1), _vault(1, 2)]
    (tmp_path / "vault-metadata-db.pickle").touch()

    def export(*, data_dir: Path, output_path: Path, simulation_candidates: list[VaultCostCandidate]) -> dict:
        assert data_dir == tmp_path
        report = {"vaults": vaults}
        output_path.write_text(json.dumps(report))
        simulation_candidates.extend(make_candidates(vaults[:1]))
        return report

    monkeypatch.setattr("eth_defi.vault.top_vaults_json.main", export)
    path = tmp_path / "report.json"
    assert inspect_inventory(tmp_path, path) == {"succeeded": 1, "failed": 0, "skipped": 0}
    report = json.loads(path.read_text())
    assert report["inventory"]["mode"] == "catalogue"
    assert report["chains"][0]["counts"]["ineligible"] == 1
    assert "usd_quotes" not in report


def test_price_report_requires_native_asset_and_units(monkeypatch: pytest.MonkeyPatch, preview_script: ModuleType) -> None:
    calls: list[int] = []

    def price(chain_id: int) -> float:
        calls.append(chain_id)
        return 600.0

    monkeypatch.setattr(preview_script, "get_current_gas_token_price", price)
    totals = [
        {"chain_id": 56, "fee_asset": "BNB", "fee_decimals": 18, "gas_used": 20_000, "execution_cost_raw": "100000000000000", "rollup_data_fee_raw": None, "total_cost_raw": "100000000000000"},
        {"chain_id": 56, "fee_asset": "ETH", "fee_decimals": 18, "gas_used": 20_000, "execution_cost_raw": "100000000000000", "rollup_data_fee_raw": None, "total_cost_raw": "100000000000000"},
        {"chain_id": 143, "fee_asset": "MON", "gas_used": 20_000, "execution_cost_raw": None, "rollup_data_fee_raw": None, "total_cost_raw": None},
    ]
    report = {"inventory": {"vaults": [], "evm_chain_ids": []}, "capped_out": [], "observations": []}
    for index, total in enumerate(totals, 1):
        vault_id = f"{total['chain_id']}-{index}"
        row = {"vault_id": vault_id, "chain_id": total["chain_id"], "protocol": "ember"}
        report["inventory"]["vaults"].append({**row, "eligible": True})
        report["inventory"]["evm_chain_ids"].append(total["chain_id"])
        report["observations"].append({**row, "entry": {"status": "success", "totals": [total], "fixed_fees": [{"asset": "USDC", "raw_amount": "1000000"}]}})
    # Preserve the legacy raw fields without quoting their partial total as USD.
    first = report["observations"][0]
    incomplete = {**first, "vault_id": "56-4", "entry": {**first["entry"], "fee_estimate": None}}
    report["inventory"]["vaults"].append({"vault_id": "56-4", "chain_id": 56, "protocol": "ember", "eligible": True})
    report["observations"].append(incomplete)
    report["inventory"]["evm_chain_ids"] = sorted(set(report["inventory"]["evm_chain_ids"]))
    preview_script.add_usd_prices(report)
    assert calls == [56]
    totals = [row["entry"]["totals"][0] for row in report["observations"]]
    assert totals[0]["total_cost_usd"] == "0.0600000000000000000"
    assert totals[1]["usd_status"] == "fee_asset_mismatch"
    assert totals[1]["total_cost_usd"] is None
    assert totals[2]["usd_status"] == "native_cost_unavailable"
    assert report["observations"][0]["entry"]["fixed_fees"] == [{"asset": "USDC", "raw_amount": "1000000"}]
    assert totals[3]["total_cost_usd"] is None
    assert totals[3]["execution_cost_usd"] == "0.0600000000000000000"
