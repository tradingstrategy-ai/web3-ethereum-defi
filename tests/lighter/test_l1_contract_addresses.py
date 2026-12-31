"""Check the Ethereum Lighter addresses against the public deployment registry."""

import os
import time
from http import HTTPStatus

import pytest
import requests
from web3 import Web3

from eth_defi.lighter.constants import LIGHTER_API_URL, LIGHTER_L1_CONTRACT, LIGHTER_L1_CORE_MESSAGING

EXPECTED_ADDRESSES = {
    "ZkLighterContract": LIGHTER_L1_CONTRACT,
    "L1CoreMessagingContract": LIGHTER_L1_CORE_MESSAGING,
}


def _check_addresses(payload: object) -> None:
    """Compare the deployed Ethereum addresses without adopting remote configuration.

    :param payload: Decoded response from Lighter's public layer1BasicInfo endpoint.
    :raises ValueError: If a required address is missing, invalid or ambiguous.
    :raises AssertionError: If a published address differs from the local constant.
    """
    if not isinstance(payload, dict) or payload.get("code") != HTTPStatus.OK or not isinstance(payload.get("contract_addresses"), list):
        msg = "Malformed Lighter layer1BasicInfo response"
        raise ValueError(msg)
    addresses = {}
    for entry in payload["contract_addresses"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            msg = "Malformed Lighter layer1BasicInfo contract entry"
            raise ValueError(msg)
        name = entry["name"]
        if name not in EXPECTED_ADDRESSES:
            continue
        address = entry.get("address")
        if not isinstance(address, str) or not Web3.is_address(address) or int(address, 16) == 0:
            msg = f"Invalid Lighter registry address for {name}"
            raise ValueError(msg)
        if name in addresses:
            msg = f"Duplicate Lighter registry entry for {name}"
            raise ValueError(msg)
        addresses[name] = Web3.to_checksum_address(address)
    if missing := EXPECTED_ADDRESSES.keys() - addresses.keys():
        msg = f"Missing Lighter registry entries: {', '.join(sorted(missing))}"
        raise ValueError(msg)
    for name, expected in EXPECTED_ADDRESSES.items():
        assert addresses[name] == expected, f"Lighter Ethereum address changed for {name}: expected {expected}, published {addresses[name]}"


def test_l1_contract_addresses_match_case_insensitively() -> None:
    """Normalise published addresses before checking the committed configuration."""
    _check_addresses(
        {
            "code": 200,
            "contract_addresses": [
                {"name": "ZkLighterContract", "address": LIGHTER_L1_CONTRACT.lower()},
                {"name": "L1CoreMessagingContract", "address": LIGHTER_L1_CORE_MESSAGING.lower()},
            ],
        }
    )


@pytest.mark.parametrize(
    ("priority_entries", "exception", "message"),
    [
        ([], ValueError, "Missing"),
        (["not-an-address"], ValueError, "Invalid"),
        (["0x0000000000000000000000000000000000000000"], ValueError, "Invalid"),
        ([LIGHTER_L1_CORE_MESSAGING, LIGHTER_L1_CORE_MESSAGING], ValueError, "Duplicate"),
        ([LIGHTER_L1_CONTRACT], AssertionError, "address changed"),
    ],
    ids=["missing", "malformed", "zero", "duplicate", "changed"],
)
def test_l1_contract_addresses_reject_registry_deviations(priority_entries: list[str], exception: type[Exception], message: str) -> None:
    """Fail distinctly when the official registry changes or cannot be interpreted.

    :param priority_entries: Published addresses for the priority contract.
    :param exception: Failure type reported by the checker.
    :param message: Expected diagnostic fragment.
    """
    with pytest.raises(exception, match=message):
        _check_addresses(
            {
                "code": 200,
                "contract_addresses": [
                    {"name": "ZkLighterContract", "address": LIGHTER_L1_CONTRACT},
                    *({"name": "L1CoreMessagingContract", "address": address} for address in priority_entries),
                ],
            }
        )


@pytest.mark.live
@pytest.mark.skipif(os.environ.get("CHECK_LIVE_LIGHTER_L1_ADDRESSES") != "1", reason="Run only in the Lighter address workflow or by explicit opt-in")
def test_live_lighter_l1_contract_addresses() -> None:
    """Detect Ethereum proxy drift independently of historical fork fixtures."""
    url = f"{LIGHTER_API_URL}/api/v1/layer1BasicInfo"
    for attempt in range(2):
        try:
            response = requests.get(url, timeout=(5, 15))
            response.raise_for_status()
        except requests.RequestException as exc:
            if attempt == 1:
                pytest.fail(f"Lighter layer1BasicInfo endpoint unavailable after two attempts: {exc}", pytrace=False)
            time.sleep(2)
        else:
            break

    try:
        _check_addresses(response.json())
    except ValueError as exc:
        pytest.fail(f"Invalid Lighter layer1BasicInfo registry: {exc}", pytrace=False)
