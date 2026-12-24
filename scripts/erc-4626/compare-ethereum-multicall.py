"""Measure live Multicall recovery on two recorded Ethereum scanner batches.

Set ``JSON_RPC_ETHEREUM`` to the archive provider configuration and
``SCANNER_RPC_LOG`` to a local copy of the 21 December 2026 scanner log.
The four limits run in order 100, 40, 32, 16. Set ``SCANNER_RPC_REVERSE=1``
for the reverse pass. Only the two pinned payloads are eligible for replay.
The diagnostic performs read-only fixed-block RPCs and does not open scanner
state. Byte counts cover JSON request bodies and decompressed HTTP replies,
excluding HTTP headers. Provider indexes are zero-based configuration order.
"""

import hashlib
import json
import logging
import os
import runpy
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from http import HTTPStatus
from pathlib import Path
from unittest.mock import patch

from eth_abi import decode
from eth_typing import HexAddress
from requests import HTTPError, Response
from urllib3.util import parse_url
from web3 import Web3
from web3.contract import Contract
from web3.types import BlockIdentifier

from eth_defi.event_reader import fast_json_rpc
from eth_defi.event_reader.multicall_batcher import (
    MULTICALL_DEPLOY_ADDRESS,
    EncodedCall,
    EncodedCallResult,
    MulticallHistoricalDataUnavailable,
    MulticallRetryable,
    MulticallRetryExhausted,
    MultiprocessMulticallReader,
    is_historical_state_unavailable_error,
    is_multicall_gas_error,
)
from eth_defi.provider.multi_provider import create_multi_provider_web3
from eth_defi.provider.rpc_failure import classify_rpc_failure
from eth_defi.provider.rpcdb import RPCRequestStats

logger = logging.getLogger(__name__)

CASES = (
    ("discovery", 26_677_808, "d3e0027c8b98f6e8e0dc49fe81918daf344838eb9fe4c04a2498755b89f03040"),
    ("historical prices", 26_677_572, "2986e10d67efe675b6e5e2e85515842ffb2faaccae0e8f2784769206ff195ef8"),
)
BATCH_SIZES = (100, 40, 32, 16)
HEX_ABI_WORD_LENGTH = len("0x") + 32 * 2
AGGREGATE_SELECTOR = Web3.keccak(text="tryBlockAndAggregate(bool,(address,bytes)[])")[:4]
READ_METHODS = frozenset({"eth_call", "eth_chainId", "web3_clientVersion"})


class ReplayError(RuntimeError):
    """Report a diagnostic failure using only public measurement labels."""


def fetch_pinned_inputs(log_path: Path) -> dict[int, list[EncodedCall]]:
    """Decode and validate both recorded payloads before connecting to any RPC.

    :param log_path: Local scanner log containing the two recorded failures.
    :return: Source blocks mapped to their original ordered encoded calls.
    :raises ReplayError: The log is unreadable, incomplete or altered.
    """
    decoder = runpy.run_path(str(Path(__file__).with_name("check-scanner-rpc-recovery.py")))["fetch_logged_calls"]
    try:
        log = log_path.read_text(errors="replace")
    except OSError:
        message = "Could not read SCANNER_RPC_LOG"
        raise ReplayError(message) from None

    inputs = {}
    for label, block, expected_digest in CASES:
        try:
            calls = decoder(log, block)
            digest = hashlib.sha256(b"".join(bytes.fromhex(call.address[2:]) + len(call.data).to_bytes(4, "big") + call.data for call in calls)).hexdigest()
        except (ValueError, KeyError, TypeError):
            raise ReplayError(f"Could not decode the recorded {label} batch at block {block}") from None
        if digest != expected_digest:
            raise ReplayError(f"The recorded {label} batch at block {block} differs from the pinned input")
        inputs[block] = calls
    return inputs


def classify_rejection(error: Exception | dict) -> str:
    """Map a delivered failure to a label that is safe to log.

    :param error: Transport exception or JSON-RPC error object.
    :return: Failure category without the original provider message.
    """
    message = str(error.get("message", "")) if isinstance(error, dict) else str(error)
    if is_multicall_gas_error(ValueError(message)):
        return "aggregate_gas"
    if is_historical_state_unavailable_error(message):
        return "archive_state_unavailable"
    return classify_rpc_failure(error).value


@dataclass(slots=True)
class Attempt:
    """Store only anonymous physical-request measurements."""

    #: Zero-based index in the supplied provider list.
    provider: int
    #: Allowlisted JSON-RPC method.
    method: str
    #: Subcalls in this physical attempt, zero for setup.
    aggregate_size: int
    #: Length of the JSON request body.
    request_bytes: int
    #: Length of the decompressed HTTP body, zero without a reply.
    reply_bytes: int = 0
    #: Wall time in seconds for the HTTP exchange.
    elapsed: float = 0.0
    #: Transport or JSON-RPC outcome, independent of reader acceptance.
    reply: str = "no_reply"
    #: Sanitised rejection category.
    reason: str = "none"


@dataclass(slots=True)
class ReplayObserver:
    """Measure live request bodies and correlate the reader's accepted prefixes."""

    #: Private endpoint lookup for anonymous labels. Never include in output.
    provider_indexes: dict[str, int] = field(repr=False)
    #: Only permitted source block for this pass.
    block: int
    #: Physical attempts in dispatch order.
    attempts: list[Attempt] = field(default_factory=list)
    #: Index of the first unreported attempt.
    reported: int = 0
    #: Original inputs with a complete result so far.
    accepted_prefix: int = 0

    def fetch_response(self, endpoint: str, *, data: bytes, **kwargs: object) -> Response:
        """Forward a checked read and record the exact HTTP body sizes.

        :param endpoint: Configured endpoint, used only to look up its index.
        :param data: JSON-RPC request body as sent by the scanner transport.
        :param kwargs: Original HTTP transport settings passed through untouched.
        :return: Original response, which the reader will validate and decode.
        """
        request = json.loads(data)
        method = request["method"]
        if method not in READ_METHODS or endpoint not in self.provider_indexes:
            message = "Unexpected RPC method or provider"
            raise ReplayError(message)
        aggregate_size = 0
        if method == "eth_call":
            tx, block = request["params"]
            payload = bytes.fromhex(tx["data"].removeprefix("0x"))
            if int(block, 0) != self.block or tx["to"].lower() != MULTICALL_DEPLOY_ADDRESS.lower() or payload[:4] != AGGREGATE_SELECTOR:
                message = "Unexpected Multicall destination or source block"
                raise ReplayError(message)
            require_success, calls = decode(["bool", "(address,bytes)[]"], payload[4:])
            if require_success:
                message = "Unexpected Multicall success requirement"
                raise ReplayError(message)
            aggregate_size = len(calls)

        attempt = Attempt(self.provider_indexes[endpoint], method, aggregate_size, len(data))
        self.attempts.append(attempt)
        start = time.monotonic()
        try:
            response = fetch_http_response(endpoint, data=data, **kwargs)
            attempt.reply_bytes = len(response.content)
        except Exception as error:
            attempt.reason = classify_rejection(error)
            raise
        finally:
            attempt.elapsed = time.monotonic() - start

        self.record_reply(attempt, response)
        return response

    def record_reply(self, attempt: Attempt, response: Response) -> None:
        """Classify a delivered response and verify the actual Multicall block.

        :param attempt: Anonymous attempt to update before the reader decodes the response.
        :param response: Original HTTP response. Never retain the body or headers.
        :raises ReplayError: The response does not attest to the requested block.
        """
        # Leave HTTP exceptions to the normal transport so it attaches the
        # response headers its retry and fallback paths rely on.
        if response.status_code >= HTTPStatus.BAD_REQUEST:
            attempt.reply = "http_error"
            attempt.reason = classify_rejection(HTTPError(response=response))
            if attempt.reason == "unknown":
                try:
                    error = response.json().get("error")
                except (ValueError, AttributeError):
                    error = None
                if isinstance(error, dict):
                    attempt.reason = classify_rejection(error)
            return

        try:
            parsed = json.loads(response.content)
        except ValueError:
            attempt.reply = "invalid_reply"
            attempt.reason = "bad_response"
            return

        if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict):
            attempt.reply = "rpc_error"
            attempt.reason = classify_rejection(parsed["error"])
        elif isinstance(parsed, dict) and parsed.get("result") is not None:
            attempt.reply = "rpc_result"
            if attempt.method == "eth_call":
                result = parsed["result"]
                # The first word of the Multicall3 result is its actual block number.
                if not isinstance(result, str) or not result.startswith("0x") or len(result) < HEX_ABI_WORD_LENGTH:
                    attempt.reason = "bad_response"
                    message = "Multicall returned no source block"
                    raise ReplayError(message)
                try:
                    reply_block = int(result[:HEX_ABI_WORD_LENGTH], 16)
                except ValueError:
                    attempt.reason = "bad_response"
                    message = "Multicall returned an invalid source block"
                    raise ReplayError(message) from None
                if reply_block != self.block:
                    attempt.reason = "wrong_block"
                    message = "Multicall returned a different source block"
                    raise ReplayError(message)
        else:
            attempt.reply = "invalid_reply"
            attempt.reason = "bad_response"

    def report(self, accepted: int | None = None) -> None:
        """Attribute outputs accepted by the reader and report newly observed attempts.

        :param accepted: Number of prefix outputs accepted since the previous
            report. Use None for setup or a fatal attempt without a known prefix.
        :raises ReplayError: Provider replies cannot explain the accepted prefix.
        """
        attempts = self.attempts[self.reported :]
        if accepted is not None:
            returned = sum(attempt.aggregate_size for attempt in attempts if attempt.reply == "rpc_result")
            if returned != accepted:
                message = "Physical replies do not account for the reader's accepted prefix"
                raise ReplayError(message)
        for attempt in attempts:
            count = attempt.aggregate_size if accepted is not None and attempt.reply == "rpc_result" else 0
            self.accepted_prefix += count
            logger.info(
                "provider=%d method=%s aggregate_size=%d reply=%s reason=%s accepted=%d accepted_prefix=%d request_bytes=%d reply_bytes=%d rpc_elapsed=%.3fs",
                attempt.provider,
                attempt.method,
                attempt.aggregate_size,
                attempt.reply,
                attempt.reason,
                count,
                self.accepted_prefix,
                attempt.request_bytes,
                attempt.reply_bytes,
                attempt.elapsed,
            )
        self.reported = len(self.attempts)


# Keep the real transport available while the diagnostic observes one process's
# requests. All retries and provider changes remain the reader's responsibility.
fetch_http_response = fast_json_rpc.get_response_from_post_request


class ObservedMulticallReader(MultiprocessMulticallReader):
    """Use the real retry coordinator and observe completed physical fragments."""

    def __init__(self, web3: Web3, batch_size: int, observer: ReplayObserver) -> None:
        """Bind the production reader and the observer to the same replay.

        :param web3: Fresh Ethereum provider connection for this pass.
        :param batch_size: Initial maximum subcalls per physical aggregate.
        :param observer: Physical request and accepted-prefix recorder.
        """
        super().__init__(web3, batch_size=batch_size)
        self.observer = observer

    def fetch_multicall_with_batch_size(
        self,
        multicall_contract: Contract,
        block_identifier: BlockIdentifier,
        batch_size: int,
        encoded_calls: list[tuple[HexAddress, bytes]],
        require_multicall_result: bool,  # noqa: FBT001 - Keep the reader override signature.
    ) -> list[tuple[bool, bytes]]:
        self.observer.report()
        accepted = None
        try:
            result = super().fetch_multicall_with_batch_size(multicall_contract, block_identifier, batch_size, encoded_calls, require_multicall_result)
            accepted = len(result)
            return result
        except (MulticallRetryable, MulticallHistoricalDataUnavailable) as error:
            accepted = len(error.completed_results)
            raise
        finally:
            self.observer.report(accepted)


def validate_outputs(block: int, calls: list[EncodedCall], results: list[EncodedCallResult]) -> list[tuple[bool, bytes]]:
    """Check input identity and normalise revert bytes for comparison.

    :param block: Original Ethereum block for all calls in this sample.
    :param calls: Original ordered call objects, including repeated positions.
    :param results: Results produced by the real reader.
    :return: Ordered success bits and raw bytes from successful subcalls.
    :raises ReplayError: Positions, source block, or result availability changed.
    """
    if len(calls) != len(results):
        raise ReplayError(f"Incomplete output coverage at block {block}")
    for index, (call, result) in enumerate(zip(calls, results, strict=True)):
        if result.call is not call or result.block_identifier != block or result.unavailable_error is not None:
            raise ReplayError(f"Lost input, block or coverage at block {block}, position {index}")
    return [(result.success, bytes(result.result) if result.success else b"") for result in results]


def compare_outputs(block: int, reference: list[tuple[bool, bytes]], output: list[tuple[bool, bytes]]) -> None:
    """Reject changed coverage or successful return bytes at any input position.

    :param block: Ethereum block shared by the two passes.
    :param reference: Normalised outputs of the first limit.
    :param output: Ordered outputs at the candidate limit.
    :raises ReplayError: A position changed success or returned different bytes.
    """
    if len(reference) != len(output):
        raise ReplayError(f"Changed output coverage at block {block}")
    for index, ((old_success, old_data), (success, data)) in enumerate(zip(reference, output, strict=True)):
        if old_success != success:
            raise ReplayError(f"Changed success bit at block {block}, position {index}")
        if old_success and old_data != data:
            raise ReplayError(f"Changed successful return value at block {block}, position {index}")


def fetch_pass(rpc: str, block: int, calls: list[EncodedCall], batch_size: int) -> list[tuple[bool, bytes]]:
    """Measure fresh provider setup, real Multicall execution and validation.

    :param rpc: Supplied Ethereum archive provider configuration.
    :param block: Fixed Ethereum source block.
    :param calls: Pinned ordered input sample.
    :param batch_size: Initial aggregate limit to evaluate.
    :return: The validated, comparable output for each input.
    """
    start = time.monotonic()
    stats = RPCRequestStats()
    endpoints = [parse_url(url).url.removeprefix("mev+") for url in rpc.split()]
    observer = ReplayObserver({url: index for index, url in enumerate(endpoints)}, block)
    web3 = None
    outcome = "failed"
    try:
        with patch.object(fast_json_rpc, "get_response_from_post_request", observer.fetch_response):
            web3 = create_multi_provider_web3(rpc, rpc_request_stats=stats)
            reader = ObservedMulticallReader(web3, batch_size, observer)
            if reader.chain_id != 1:
                message = "JSON_RPC_ETHEREUM must point to Ethereum mainnet"
                raise ReplayError(message)
            output = validate_outputs(block, calls, list(reader.process_calls(block, calls)))
        counted_methods = Counter()
        for (_provider, method), count in stats.calls.items():
            counted_methods[method] += count
        if Counter(attempt.method for attempt in observer.attempts) != counted_methods:
            message = "Physical observations do not match RPCRequestStats"
            raise ReplayError(message)
        if observer.accepted_prefix != len(output):
            message = "Physical observations do not account for all outputs"
            raise ReplayError(message)
        outcome = "complete"
        return output
    except MulticallRetryExhausted:
        outcome = "exhausted"
        raise ReplayError(f"Multicall retries exhausted at block {block}, limit {batch_size}") from None
    finally:
        observer.report()
        if web3 is not None:
            fallback = web3.get_fallback_provider()
            for provider in fallback.providers:
                fast_json_rpc.reset_http_session(provider)
        logger.info(
            "block=%d limit=%d outcome=%s attempts=%d eth_call=%d rpc_failures=%d rpc_results=%d accepted_prefix=%d request_bytes=%d reply_bytes=%d elapsed=%.3fs",
            block,
            batch_size,
            outcome,
            stats.calls.total(),
            sum(count for (_, method), count in stats.calls.items() if method == "eth_call"),
            stats.errors.total(),
            sum(attempt.reply == "rpc_result" for attempt in observer.attempts),
            observer.accepted_prefix,
            sum(attempt.request_bytes for attempt in observer.attempts),
            sum(attempt.reply_bytes for attempt in observer.attempts),
            time.monotonic() - start,
        )


def show_progress(stop: threading.Event) -> None:
    """Keep long runs visible during real provider waits and retry backoff."""
    while not stop.wait(55):
        logger.info("Comparison in progress")


def main() -> None:
    """Run the four limits on each pinned sample and require equivalent outputs."""
    log_path = os.environ.get("SCANNER_RPC_LOG")
    rpc = os.environ.get("JSON_RPC_ETHEREUM")
    if not log_path or not rpc or not rpc.strip():
        message = "Set SCANNER_RPC_LOG and JSON_RPC_ETHEREUM"
        raise ReplayError(message)
    reverse = os.environ.get("SCANNER_RPC_REVERSE", "0")
    if reverse not in {"0", "1"}:
        message = "SCANNER_RPC_REVERSE must be 0 or 1"
        raise ReplayError(message)
    batch_sizes = BATCH_SIZES[::-1] if reverse == "1" else BATCH_SIZES
    inputs = fetch_pinned_inputs(Path(log_path))
    stop = threading.Event()
    heartbeat = threading.Thread(target=show_progress, args=(stop,), daemon=True)
    heartbeat.start()
    try:
        for label, block, _digest in CASES:
            reference = None
            for batch_size in batch_sizes:
                logger.info("sample=%s block=%d limit=%d", label, block, batch_size)
                output = fetch_pass(rpc, block, inputs[block], batch_size)
                if reference is None:
                    reference = output
                else:
                    compare_outputs(block, reference, output)
            logger.info("sample=%s block=%d equivalent_outputs=%d successful_subcalls=%d", label, block, len(reference), sum(success for success, _data in reference))
    finally:
        stop.set()
        heartbeat.join()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", force=True)
    # Route provider warnings through the same filter as library messages.
    logging.captureWarnings(True)
    # The scanner's library logs can include endpoints and raw retry diagnostics.
    for handler in logging.getLogger().handlers:
        handler.addFilter(lambda record: record.name == logger.name)
    try:
        main()
    except ReplayError as error:
        logger.error("%s", error)
        raise SystemExit(1) from None
    except Exception as error:
        logger.error("Ethereum Multicall comparison failed with %s", type(error).__name__)
        raise SystemExit(1) from None
