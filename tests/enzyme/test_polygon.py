"""Get Enzyme deployment on polygon.

Use Polygon live RPC for testing.

"""

import os

import flaky
import pytest
from web3 import Web3

from eth_defi.enzyme.deployment import EnzymeDeployment, POLYGON_DEPLOYMENT
from eth_defi.provider.multi_provider import create_multi_provider_web3


JSON_RPC_POLYGON = os.environ.get("JSON_RPC_POLYGON")
pytestmark = pytest.mark.skipif(not JSON_RPC_POLYGON, reason="Set JSON_RPC_POLYGON to run this test")


@pytest.fixture()
def web3() -> Web3:
    """Live Polygon web3 instance."""
    return create_multi_provider_web3(JSON_RPC_POLYGON)


# Flaky because uses live endpoint
@flaky.flaky()
def test_fetch_enzyme_on_polygon(
    web3: Web3,
):
    """Fetch Enzyme deployment on Polygon."""
    deployment = EnzymeDeployment.fetch_deployment(web3, POLYGON_DEPLOYMENT)
    assert deployment.mln.functions.symbol().call() == "MLN"
    assert deployment.weth.functions.symbol().call() == "WPOL"
