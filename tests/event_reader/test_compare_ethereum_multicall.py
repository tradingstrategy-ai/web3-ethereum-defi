"""Exercise the fixed-block Ethereum comparison through its real reader."""

import json
import logging
import runpy
from pathlib import Path
from types import SimpleNamespace

import pytest
from eth_abi import decode, encode
from requests import Response
from web3 import Web3

from eth_defi.event_reader import multicall_batcher
from eth_defi.event_reader.multicall_batcher import EncodedCall, EncodedCallResult

SCRIPT = Path(__file__).parents[2] / "scripts" / "erc-4626" / "compare-ethereum-multicall.py"
BLOCK = 26_677_808
PRIMARY = "https://primary.invalid/secret"
BACKUP = "https://backup.invalid/private"


@pytest.fixture
def diagnostic() -> SimpleNamespace:
    """Load the opt-in script without starting its command-line entry point."""
    return SimpleNamespace(**runpy.run_path(str(SCRIPT)))


@pytest.fixture
def calls() -> list[EncodedCall]:
    """Build ordered inputs with unique return values and one served revert."""
    address = Web3.to_checksum_address("0x" + "12" * 20)
    return [EncodedCall(str(index), address, bytes([index]) * 4, extra_data={}) for index in range(6)]


@pytest.mark.parametrize("failure", [None, "wrong_block", "exhausted"])
def test_comparison_counts_verification_and_recovery(
    diagnostic: SimpleNamespace,
    calls: list[EncodedCall],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failure: str | None,
) -> None:
    """Count startup, rotation, rejected fragments and accepted outputs separately."""
    rpc_calls = []
    sizes = []

    def fetch_response(endpoint: str, *, data: bytes, **_kwargs: object) -> Response:
        """Serve deterministic HTTP bodies to the real provider and reader."""
        request = json.loads(data)
        method = request["method"]
        reply = {"jsonrpc": "2.0", "id": request["id"]}
        if method == "eth_chainId":
            reply["result"] = "0x1"
        elif method == "web3_clientVersion":
            reply["result"] = "archive-test"
        else:
            assert method == "eth_call"
            transaction, block = request["params"]
            assert int(block, 16) == BLOCK
            _, inputs = decode(["bool", "(address,bytes)[]"], bytes.fromhex(transaction["data"][10:]))
            indexes = [calldata[0] for _, calldata in inputs]
            sizes.append(len(indexes))
            if failure == "exhausted" or (failure is None and (len(indexes) == len(calls) or indexes == [2, 3])):
                reply["error"] = {"code": 3, "message": f"OutOfGas(Basic) sensitive payload at {endpoint}"}
            else:
                returned_block = BLOCK + 1 if failure == "wrong_block" else BLOCK
                values = [(index != 1, bytes([index])) for index in indexes]
                reply["result"] = "0x" + encode(["uint256", "bytes32", "(bool,bytes)[]"], [returned_block, bytes(32), values]).hex()
        response = Response()
        response.status_code = 200
        response._content = json.dumps(reply).encode()
        rpc_calls.append((endpoint, method, len(data), len(response.content)))
        return response

    monkeypatch.setitem(diagnostic.fetch_pass.__globals__, "fetch_http_response", fetch_response)
    monkeypatch.setattr(multicall_batcher.time, "sleep", lambda _seconds: None)
    caplog.set_level(logging.INFO, logger=diagnostic.logger.name)
    if failure == "wrong_block":
        with pytest.raises(diagnostic.ReplayError, match="different source block"):
            diagnostic.fetch_pass(f"{PRIMARY} {BACKUP}", BLOCK, calls, 6)
    elif failure == "exhausted":
        with pytest.raises(diagnostic.ReplayError, match="retries exhausted"):
            diagnostic.fetch_pass(f"{PRIMARY} {BACKUP}", BLOCK, calls, 6)
        assert sizes == [6, 2, 1, 1, 1, 1]
    else:
        results = diagnostic.fetch_pass(f"{PRIMARY} {BACKUP}", BLOCK, calls, 6)
        assert results == [(True, b"\x00"), (False, b""), (True, b"\x02"), (True, b"\x03"), (True, b"\x04"), (True, b"\x05")]
        assert sizes == [6, 2, 2, 1, 1, 1, 1]
        assert [endpoint for endpoint, method, *_ in rpc_calls if method == "eth_call"] == [PRIMARY, BACKUP, BACKUP, PRIMARY, PRIMARY, PRIMARY, PRIMARY]
        first_aggregate = next(i for i, (_, method, *_) in enumerate(rpc_calls) if method == "eth_call")
        assert {endpoint for endpoint, method, *_ in rpc_calls[:first_aggregate] if method == "eth_chainId"} == {PRIMARY, BACKUP}
        assert [endpoint for endpoint, method, *_ in rpc_calls[first_aggregate:] if method == "eth_chainId"] == [BACKUP, PRIMARY]

    messages = [record.getMessage() for record in caplog.records if record.name == diagnostic.logger.name]
    summary = messages[-1]
    assert f"attempts={len(rpc_calls)} eth_call={len(sizes)}" in summary
    assert f"request_bytes={sum(request for _, _, request, _ in rpc_calls)}" in summary
    assert f"reply_bytes={sum(reply for _, _, _, reply in rpc_calls)}" in summary
    if failure is None:
        assert "outcome=complete" in summary
        assert "rpc_failures=2" in summary
        assert "accepted_prefix=6" in summary
        assert any("provider=1 method=eth_call aggregate_size=2 reply=rpc_error reason=aggregate_gas accepted=0 accepted_prefix=2" in message for message in messages)
    else:
        assert "accepted_prefix=0" in summary
        assert f"outcome={'exhausted' if failure == 'exhausted' else 'failed'}" in summary
    assert not any("sensitive" in message or "primary.invalid" in message or "backup.invalid" in message or "OutOfGas" in message for message in messages)


def test_comparison_requires_same_positions_success_and_values(diagnostic: SimpleNamespace, calls: list[EncodedCall]) -> None:
    """Normalise served revert bytes and reject changed input or output identity."""
    pair = calls[:2]
    before = [EncodedCallResult(pair[0], True, b"a", BLOCK), EncodedCallResult(pair[1], False, b"first revert", BLOCK)]
    after = [EncodedCallResult(pair[0], True, b"a", BLOCK), EncodedCallResult(pair[1], False, b"other revert", BLOCK)]
    reference = diagnostic.validate_outputs(BLOCK, pair, before)
    diagnostic.compare_outputs(BLOCK, reference, diagnostic.validate_outputs(BLOCK, pair, after))
    with pytest.raises(diagnostic.ReplayError, match="position 0"):
        diagnostic.validate_outputs(BLOCK, pair, after[::-1])
    with pytest.raises(diagnostic.ReplayError, match=r"success bit.*position 1"):
        diagnostic.compare_outputs(BLOCK, reference, [(True, b"a"), (True, b"")])
    with pytest.raises(diagnostic.ReplayError, match=r"successful return value.*position 0"):
        diagnostic.compare_outputs(BLOCK, reference, [(True, b"b"), (False, b"")])


def test_comparison_rejects_altered_log_before_connecting(diagnostic: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Parse only the request data and reject an unreviewed calldata sequence."""
    address = "0x" + "34" * 20
    payload = diagnostic.AGGREGATE_SELECTOR + encode(["bool", "(address,bytes)[]"], [False, [(address, b"secret input")] * 100])
    request = {"method": "eth_call", "params": [{"data": "0x" + payload.hex()}, hex(BLOCK)]}
    marker = tmp_path / "executed"
    log = tmp_path / "scanner.log"
    log.write_text(f"Block {BLOCK:,}, batch size: 100: OutOfGas(Basic).\n curl https://private.invalid/key --data '{json.dumps(request)}'; touch '{marker}'")
    monkeypatch.setenv("SCANNER_RPC_LOG", str(log))
    monkeypatch.setenv("JSON_RPC_ETHEREUM", PRIMARY)
    monkeypatch.setitem(diagnostic.main.__globals__, "fetch_pass", lambda *_args: pytest.fail("RPC must not be used"))
    with pytest.raises(diagnostic.ReplayError, match=r"recorded discovery batch.*differs from the pinned input") as error:
        diagnostic.main()
    assert "private.invalid" not in str(error.value)
    assert not marker.exists()


def test_http_rejection_does_not_expose_provider_text(diagnostic: SimpleNamespace, caplog: pytest.LogCaptureFixture) -> None:
    """Keep billing and rate-limit failures distinguishable without response bodies."""
    observer = diagnostic.ReplayObserver({PRIMARY: 0}, BLOCK)
    attempt = diagnostic.Attempt(0, "eth_call", 100, 1000)
    response = Response()
    response.status_code = 429
    response._content = PRIMARY.encode()
    observer.attempts.append(attempt)
    observer.record_reply(attempt, response)
    with caplog.at_level(logging.INFO, logger=diagnostic.logger.name):
        observer.report()
    assert "reply=http_error reason=rate_limited accepted=0" in caplog.text
    assert PRIMARY not in caplog.text
