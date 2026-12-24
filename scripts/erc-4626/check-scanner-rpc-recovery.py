"""Replay rejected Ethereum Multicalls and compare vault metadata RPC counts.

Set ``JSON_RPC_ETHEREUM`` to the archive provider configuration and
``SCANNER_RPC_LOG`` to the 21 December 2026 scanner log. The script reads two
logged request bodies and runs three bounded passes against the same blocks.
The before/after passes each inject the first recorded provider rejection
because providers can return a different error today. Subsequent requests
and the complete small-fragment reference use live archive reads. Counts
include the one replayed attempt as well as live retries and verification.
There are no production data writes.

Set ``SCANNER_RPC_METADATA_CATALOGUE`` to a trusted local vault catalogue
pickle to compare metadata batches on a bounded cohort with independent cold
and warm token caches. By default this uses ``JSON_RPC_POLYGON``. Set
``SCANNER_RPC_METADATA_CHAIN_ID`` to ``8453`` or ``42161`` for the
corresponding Base or Arbitrum Euler check. Set
``SCANNER_RPC_METADATA_BLUE_ONLY=true`` to compare direct and batched reads for
up to sixteen exact Enzyme Blue detections on Ethereum (1), Arbitrum (42161)
or Base (8453). Blue mode defaults to Ethereum. Set ``SCANNER_RPC_METADATA_BLOCK`` to
replay an exact block instead of using the provider head minus 16. Set
``MAX_WORKERS`` to change the two threads used to prepare shared inputs.
Endpoint validation and automatic block selection run once outside the
compared passes. Each pass counts its own provider checks and retries.
"""

import json
import logging
import os
import re
import threading
from collections import Counter, defaultdict
from collections.abc import Callable
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from eth_abi import decode
from tqdm_loggable.auto import tqdm
from web3 import Web3

from eth_defi.enzyme.blue_vault import EnzymeBlueVault
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.scan import ACTIVITY_STATUS_MIN_NAV, create_vault_scan_record
from eth_defi.erc_4626.vault_protocol.euler.vault import EulerVault
from eth_defi.event_reader import multicall_batcher
from eth_defi.event_reader.multicall_batcher import EncodedCall, MulticallNonRetryable, MultiprocessMulticallReader, is_multicall_gas_error
from eth_defi.provider.multi_provider import MultiProviderWeb3Factory, create_multi_provider_web3
from eth_defi.provider.rpcdb import RPCRequestStats
from eth_defi.rpc_url import install_rpc_logging
from eth_defi.token import TokenDiskCache
from eth_defi.vault import rpc_batch
from eth_defi.vault.base import VaultBase
from eth_defi.vault.vaultdb import VaultDatabase

logger = logging.getLogger(__name__)

#: Aggregate size recorded in both original Ethereum failures.
REJECTED_BATCH_SIZE = 100

#: Only Polygon samples multiple protocol families.
POLYGON_CHAIN_ID = 137

#: Exclude exactly these two families when measuring the baseline.
NEW_BATCH_ADAPTERS = frozenset({EulerVault, EnzymeBlueVault})

# Smaller reference fragments were verified against both configured endpoints.
CASES = (("discovery", 26_677_808, 2), ("historical prices", 26_677_572, 8))

#: Verify both the fields served from shared inputs and specialised metadata.
METADATA_FIELDS = (
    "Name",
    "NAV",
    "Shares",
    "Denomination",
    "Share token",
    "_fees",
    "_flags",
    "_available_liquidity",
    "_utilisation",
    "_deposit_permission",
    "_minimum_deposit",
    "_minimum_redemption",
    "_withdrawal_period",
    "_lending_fields_unavailable",
)


def fetch_logged_calls(log: str, block: int) -> list[EncodedCall]:
    """Decode the first matching rejected 100-subcall batch from the local log.

    Only the literal request body is parsed. The accompanying shell command,
    endpoint and headers are never evaluated or copied to the report.

    :param log: Scanner log text for 21 December 2026.
    :param block: Exact Ethereum source block in the recorded failure.
    :return: ABI-encoded inputs in their original order.
    :raise ValueError: If the matching batch or expected payload is missing.
    """
    match = re.search(rf"Block {block:,}, batch size: {REJECTED_BATCH_SIZE}:[^\n]*OutOfGas\(Basic\).*?--data '(\{{.*?\}})'", log, re.DOTALL)
    if match is None:
        raise ValueError(f"No recorded OutOfGas(Basic) batch at block {block:,}")
    request = json.loads(match[1])
    tx, source = request["params"]
    payload = bytes.fromhex(tx["data"].removeprefix("0x"))
    signature = Web3.keccak(text="tryBlockAndAggregate(bool,(address,bytes)[])")[:4]
    if request["method"] != "eth_call" or int(source, 0) != block or payload[:4] != signature:
        raise ValueError(f"Unexpected replay payload at block {block:,}")
    require_success, calls = decode(["bool", "(address,bytes)[]"], payload[4:])
    if require_success or len(calls) != REJECTED_BATCH_SIZE:
        raise ValueError(f"Expected 100 independent subcalls at block {block:,}")
    return [EncodedCall(data[:4].hex(), Web3.to_checksum_address(address), data, extra_data={}) for address, data in calls]


def recognise_legacy_gas_error(error: BaseException) -> bool:
    """Emulate the gas-message classifier used before the scanner fix.

    :param error: Provider exception or its physical-batch wrapper.
    :return: Whether the old reader would classify the response as gas-related.
    """
    message = str(error.__cause__ or error).lower()
    return "out of gas" in message or "basicoutofgas" in message


def fetch_replay(rpc: str, block: int, calls: list[EncodedCall], batch_size: int, gas_classifier: Callable[[BaseException], bool], *, recorded_rejection: bool = False) -> tuple[list[tuple[bool, bytes]] | None, int, int]:
    """Read one fixed payload with an independent provider connection.

    The baseline runs the current reader with its original gas classifier.
    Each pass starts on the same primary provider. Application-level aggregate
    recovery remains enabled and per-provider generic transport retries are
    disabled for this bounded comparison.

    :param rpc: Supplied Ethereum archive endpoint list.
    :param block: Immutable source block for this pass.
    :param calls: The 100 recorded contract inputs.
    :param batch_size: Maximum initial fragment size.
    :param gas_classifier: Classifier under comparison.
    :param recorded_rejection: Serve the original error payload for the first
        physical aggregate at the provider boundary. Later attempts go live.
    :return: Ordered results or None for the expected legacy abort, total
        physical attempts, and physical ``eth_call`` attempts.
    """
    logger.info("Reading block %d with batch size %d and %s", block, batch_size, gas_classifier.__name__)
    stats = RPCRequestStats()
    factory = MultiProviderWeb3Factory(rpc, retries=0, expected_chain_id=1, skip_verification=True, rpc_request_stats=stats)
    web3 = factory()
    reader = MultiprocessMulticallReader(web3, batch_size=batch_size)
    primary = web3.get_fallback_provider().get_active_provider()
    request = primary.make_request
    replayed = False

    def replay_first_request(method: str, params: list) -> dict:
        """Return the recorded rejection once, after normal attempt accounting."""
        nonlocal replayed
        if method == "eth_call" and not replayed:
            replayed = True
            return {"jsonrpc": "2.0", "id": 1, "error": {"code": 3, "message": "revert: OutOfGas(Basic)"}}
        return request(method, params)

    try:
        with ExitStack() as stack:
            stack.enter_context(patch.object(multicall_batcher, "is_multicall_gas_error", gas_classifier))
            if recorded_rejection:
                stack.enter_context(patch.object(primary, "make_request", replay_first_request))
            results = list(reader.process_calls(block, calls))
    except MulticallNonRetryable as error:
        if gas_classifier is not recognise_legacy_gas_error or "outofgas(basic)" not in str(error.__cause__).lower():
            raise RuntimeError(f"Unexpected Multicall rejection at {block:,}") from None
        output = None
    except Exception as error:
        # Provider exception text can embed request inputs or credentials.
        raise RuntimeError(f"Replay at {block:,} failed with {type(error).__name__}") from None
    else:
        if [result.call for result in results] != calls or any(result.block_identifier != block for result in results):
            raise RuntimeError(f"Replay lost input or block identity at {block:,}")
        # Nodes can return empty or ABI-encoded error data for the same served
        # revert. Compare the success bits and every successful return value.
        output = [(result.success, bytes(result.result) if result.success else b"") for result in results]
    if recorded_rejection and not replayed:
        raise RuntimeError(f"Recorded error was never injected at {block:,}")
    return output, stats.calls.total(), sum(count for (_, method), count in stats.calls.items() if method == "eth_call")


def check_gas_recovery(rpc: str, log_path: Path) -> None:
    """Compare before, after and reference totals for both scanner payloads.

    :param rpc: Supplied Ethereum archive provider configuration.
    :param log_path: Readable production log or local copy.
    :return: None. Raise on lost coverage or any successful value mismatch.
    """
    log = log_path.read_text(errors="replace")
    for label, block, reference_size in CASES:
        calls = fetch_logged_calls(log, block)
        reference, reference_total, reference_calls = fetch_replay(rpc, block, calls, reference_size, is_multicall_gas_error)
        before, before_total, before_calls = fetch_replay(rpc, block, calls, REJECTED_BATCH_SIZE, recognise_legacy_gas_error, recorded_rejection=True)
        after, after_total, after_calls = fetch_replay(rpc, block, calls, REJECTED_BATCH_SIZE, is_multicall_gas_error, recorded_rejection=True)
        if reference is None or after != reference:
            raise RuntimeError(f"{label} at {block:,} differs from its fixed-block reference")
        if before is not None:
            raise RuntimeError(f"{label} at {block:,} failed to reproduce the original abort")
        logger.info("%s at %s: before attempts=%d eth_call=%d results=%d, after attempts=%d eth_call=%d results=%d, reference attempts=%d eth_call=%d successful_subcalls=%d", label, f"{block:,}", before_total, before_calls, len(before or ()), after_total, after_calls, len(after), reference_total, reference_calls, sum(success for success, _result in after))


def fetch_metadata_pass(
    detections: list[ERC4262VaultDetection],
    rpc: str,
    block: int,
    cache: TokenDiskCache,
    max_workers: int,
    *,
    selector: Callable[[ERC4262VaultDetection], type[VaultBase] | None],
    label: str,
    profile_blue: bool = False,
) -> tuple[list[dict], int]:
    """Measure one pass from shared input preparation through adapter extraction.

    The caller owns the cache so the second pass can reuse the first pass's
    token details. A fresh request counter isolates each measurement. The
    adapter selector changes only batch eligibility during preparation.

    :param detections: Non-empty ordered sample from one verified chain.
    :param rpc: Archive provider configuration for the sample.
    :param block: Common historical source block.
    :param cache: Temporary token cache shared by the cold and warm passes.
    :param max_workers: Number of preparation threads.
    :param selector: Baseline or current batch eligibility function.
    :param label: Chain and measurement mode for operator progress.
    :param profile_blue: Report preparation metrics and direct Blue selectors.
    :return: Comparable records in sample order and physical RPC attempts.
    :raises RuntimeError: If a candidate yielded incomplete metadata.
    """
    chain_id = detections[0].chain
    stats = RPCRequestStats(operation="metadata_inputs")
    factory = MultiProviderWeb3Factory(rpc, retries=0, expected_chain_id=chain_id, skip_verification=True, rpc_request_stats=stats)
    # With one worker joblib executes in the caller thread. Give each pass a
    # fresh reader cache so neither baseline nor comparison inherits a Web3
    # connection whose initial verification was charged to an earlier pass.
    started = perf_counter()
    with patch.object(rpc_batch, "_metadata_adapter", selector), patch.object(multicall_batcher, "_reader_instance", threading.local()):
        snapshots = rpc_batch.prepare_metadata_batch(detections, factory, block, max_workers, cache, min_lending_nav=ACTIVITY_STATUS_MIN_NAV)
    prepared = perf_counter()
    preparation_attempts = stats.calls.total()
    if profile_blue:
        preparation_methods = Counter()
        for (_provider, method), count in stats.calls.items():
            preparation_methods[method] += count
        logger.info("%s preparation attempts=%d seconds=%.3f methods=%s", label, preparation_attempts, prepared - started, dict(sorted(preparation_methods.items())))
        # Blue mode selects a single exact feature set for the whole pass.
        stats.metadata_adapter = EnzymeBlueVault.__name__
    stats.operation = "metadata"
    web3 = factory()
    records = []
    for detection in tqdm(detections, desc=label):
        row = create_vault_scan_record(web3, detection, block, token_cache=cache, metadata_snapshot=snapshots.get(detection.address.lower()))
        if not row.get("Name") or row["Name"].startswith("<"):
            raise RuntimeError(f"{label} metadata failed for {detection.address} at {block:,}")
        # Two tokens can share a symbol. Compare their contract
        # identities and conversion units independently of
        # volatile fields such as the cached token supply.
        record = {field: row.get(field) for field in METADATA_FIELDS}
        for key in ("_denomination_token", "_share_token"):
            token = row[key]
            record[key] = (token["chain"], token["address"].lower(), token["decimals"]) if token else None
        records.append(record)
    if profile_blue:
        direct_methods = {(method, selector): count for (_adapter, method, selector), count in stats.metadata_calls.items()}
        logger.info("%s direct attempts=%d seconds=%.3f methods and selectors=%s", label, stats.calls.total() - preparation_attempts, perf_counter() - prepared, dict(sorted(direct_methods.items())))
    return records, stats.calls.total()


def check_metadata(catalogue: Path, rpc: str, chain_id: int, block: int, max_workers: int, *, blue_only: bool = False) -> None:
    """Compare initial and repeated reads with independent temporary caches.

    Take four high-activity vaults from each of the eight largest Polygon
    families, or up to sixteen Euler vaults on the other chains by default.
    Blue mode samples up to sixteen exact Blue detections and uses a direct
    baseline. The default baseline retains previously supported batching.

    :param catalogue: Trusted scanner catalogue, opened read-only.
    :param rpc: Supplied chain archive provider configuration.
    :param chain_id: Chain to sample from the catalogue.
    :param block: Fixed replay block for all candidates.
    :param max_workers: Number of threads for shared metadata preparation.
    :param blue_only: Select only Enzyme Blue and report per-pass profiling.
    :raises RuntimeError: If metadata changes or the batched pass saves no requests.
    """
    by_protocol = defaultdict(list)
    sampled_feature = ERC4626Feature.enzyme_blue_like if blue_only else ERC4626Feature.euler_like
    for spec, row in VaultDatabase.read(catalogue).rows.items():
        detection = row.get("_detection_data")
        name = row.get("Name") or ""
        if spec.chain_id != chain_id or not isinstance(detection, ERC4262VaultDetection) or detection.first_seen_at_block > block or not name or name.startswith("<"):
            continue
        if (chain_id == POLYGON_CHAIN_ID and not blue_only) or detection.features == {sampled_feature}:
            by_protocol["Enzyme Blue" if blue_only else str(row["Protocol"])].append(detection)
    protocols = sorted(by_protocol, key=lambda protocol: (-len(by_protocol[protocol]), protocol))[:8]
    sample_size = 4 if chain_id == POLYGON_CHAIN_ID and not blue_only else 16
    detections = [d for protocol in protocols for d in sorted(by_protocol[protocol], key=lambda item: (-item.deposit_count, item.address))[:sample_size]]
    if not detections or not any(rpc_batch._metadata_adapter(d) in NEW_BATCH_ADAPTERS for d in detections):
        raise ValueError(f"No reviewed metadata batching targets at chain {chain_id}, block {block:,}")

    select_adapter = rpc_batch._metadata_adapter

    def select_legacy_adapter(detection: ERC4262VaultDetection) -> type[VaultBase] | None:
        """Retain the existing batching path and omit only the new adapters."""
        adapter = select_adapter(detection)
        return None if adapter in NEW_BATCH_ADAPTERS else adapter

    results = {}
    with TemporaryDirectory(prefix="vault-rpc-check-") as directory:
        for mode, selector in (("before", select_legacy_adapter), ("after", select_adapter)):
            with closing(TokenDiskCache(Path(directory) / f"{mode}.sqlite")) as cache:
                for temperature in ("cold", "warm"):
                    label = f"Chain {chain_id} {mode} ({temperature})"
                    logger.info("%s reading %d vaults at block %d", label, len(detections), block)
                    results[mode, temperature] = fetch_metadata_pass(detections, rpc, block, cache, max_workers, selector=selector, label=label, profile_blue=blue_only)

    for temperature in ("cold", "warm"):
        before, before_count = results["before", temperature]
        after, after_count = results["after", temperature]
        logger.info("metadata chain=%d block=%d candidates=%d cache=%s before=%d after=%d saving=%.1f%%", chain_id, block, len(detections), temperature, before_count, after_count, 100 * (1 - after_count / before_count))
        for detection, old, new in zip(detections, before, after, strict=True):
            changed = [key for key in old if old[key] != new[key]]
            if changed:
                raise RuntimeError(f"{temperature} metadata changed for {detection.address} at {block:,} in {changed}")
        if after_count >= before_count:
            raise RuntimeError(f"{temperature} request budget failed on chain {chain_id} at {block:,}")


def main() -> None:
    """Run the selected read-only checks and fail if either regresses."""
    log = os.environ.get("SCANNER_RPC_LOG")
    catalogue = os.environ.get("SCANNER_RPC_METADATA_CATALOGUE")
    if not (log or catalogue):
        message = "Set SCANNER_RPC_LOG or SCANNER_RPC_METADATA_CATALOGUE"
        raise ValueError(message)
    if log:
        rpc = os.environ["JSON_RPC_ETHEREUM"]
        if create_multi_provider_web3(rpc, retries=0).eth.chain_id != 1:
            message = "JSON_RPC_ETHEREUM must point to Ethereum mainnet"
            raise ValueError(message)
        check_gas_recovery(rpc, Path(log))
    if catalogue:
        blue_only = os.environ.get("SCANNER_RPC_METADATA_BLUE_ONLY", "false").lower() == "true"
        default_chain_id = "1" if blue_only else str(POLYGON_CHAIN_ID)
        chain_id = int(os.environ.get("SCANNER_RPC_METADATA_CHAIN_ID", default_chain_id))
        rpc_variables = {8453: "JSON_RPC_BASE", 42161: "JSON_RPC_ARBITRUM"}
        if blue_only:
            rpc_variables[1] = "JSON_RPC_ETHEREUM"
        else:
            rpc_variables[POLYGON_CHAIN_ID] = "JSON_RPC_POLYGON"
        if chain_id not in rpc_variables:
            supported = ", ".join(str(chain) for chain in sorted(rpc_variables))
            raise ValueError(f"SCANNER_RPC_METADATA_CHAIN_ID must be one of {supported} for this mode")
        rpc_variable = rpc_variables[chain_id]
        max_workers = int(os.environ.get("MAX_WORKERS", "2"))
        if max_workers < 1:
            message = "MAX_WORKERS must be positive"
            raise ValueError(message)
        rpc = os.environ[rpc_variable]
        web3 = create_multi_provider_web3(rpc, retries=0)
        if web3.eth.chain_id != chain_id:
            raise ValueError(f"{rpc_variable} must point to chain {chain_id}")
        block = os.environ.get("SCANNER_RPC_METADATA_BLOCK")
        check_metadata(Path(catalogue), rpc, chain_id, int(block) if block else web3.eth.block_number - 16, max_workers, blue_only=blue_only)


if __name__ == "__main__":
    logging.basicConfig(level=logging.CRITICAL, format="%(levelname)s %(message)s")
    logger.setLevel(logging.INFO)
    if os.environ.get("PROFILE_VAULT_METADATA_RPC", "false").lower() == "true":
        logging.getLogger(rpc_batch.__name__).setLevel(logging.INFO)
    logging.getLogger("tqdm_loggable").setLevel(logging.INFO)
    install_rpc_logging(from_environment=True)
    try:
        main()
    except Exception:
        # Provider exceptions can contain authenticated endpoints. Route
        # tracebacks through the same URL redaction as the scanner's logs.
        logger.exception("Scanner RPC comparison failed")
        raise SystemExit(1) from None
