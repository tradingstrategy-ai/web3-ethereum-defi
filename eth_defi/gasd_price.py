"""Current USD market prices for native gas tokens on EVM mainnets."""

import math
import sys
from time import time

import requests

from eth_defi.chain import CHAIN_GAS_TOKEN_TICKERS
from eth_defi.types import USDollarPrice

_DEFILLAMA_CURRENT_PRICES_URL = "https://coins.llama.fi/prices/current"
_REQUEST_TIMEOUT_SECONDS = 10
_MAX_QUOTE_AGE_SECONDS = 60 * 60
_MAX_CLOCK_SKEW_SECONDS = 5 * 60

# Resolve market identities explicitly because token tickers can be ambiguous.
_DEFILLAMA_ASSET_KEYS: dict[str, str] = {
    "AVAX": "coingecko:avalanche-2",
    "BERA": "coingecko:berachain-bera",
    "BNB": "coingecko:binancecoin",
    "CELO": "coingecko:celo",
    "ETH": "coingecko:ethereum",
    "HYPE": "coingecko:hyperliquid",
    "MNT": "coingecko:mantle",
    "MON": "coingecko:monad",
    "PLUME": "coingecko:plume",
    "POL": "coingecko:polygon-ecosystem-token",
    "S": "coingecko:sonic-3",
    "TAC": "coingecko:tac",
    "USDC": "coingecko:usd-coin",
    "XPL": "coingecko:plasma",
    "xDAI": "coingecko:xdai",
}


def _fetch_gas_token_price(chain_id: int, asset_key: str) -> USDollarPrice:
    """Fetch and validate one DefiLlama quote.

    :param chain_id:
        EVM chain ID for error diagnostics.
    :param asset_key:
        DefiLlama asset key to request and read from the response.
    :return:
        USD per whole native gas token.
    :raises ValueError:
        If the quote is missing, malformed or outside the freshness window.
    """
    response = requests.get(f"{_DEFILLAMA_CURRENT_PRICES_URL}/{asset_key}", timeout=_REQUEST_TIMEOUT_SECONDS)
    response.raise_for_status()

    quote_context = f"DefiLlama quote for chain {chain_id} ({asset_key})"
    try:
        payload = response.json()
    except ValueError as exc:
        raise ValueError(f"{quote_context} contains invalid JSON") from exc

    coins = payload.get("coins") if isinstance(payload, dict) else None
    quote = coins.get(asset_key) if isinstance(coins, dict) else None
    if not isinstance(quote, dict):
        raise ValueError(f"{quote_context} is missing or malformed")

    price = quote.get("price")
    if type(price) not in {int, float} or not 0 < price <= sys.float_info.max:
        raise ValueError(f"{quote_context} has an invalid price")

    timestamp = quote.get("timestamp")
    if type(timestamp) not in {int, float} or not 0 < timestamp < math.inf:
        raise ValueError(f"{quote_context} has an invalid timestamp")

    now = time()
    if not now - _MAX_QUOTE_AGE_SECONDS <= timestamp <= now + _MAX_CLOCK_SKEW_SECONDS:
        raise ValueError(f"{quote_context} is outside the freshness window")

    return float(price)


def get_current_gas_token_price(chain_id: int) -> USDollarPrice:
    """Get the USD market price of an EVM mainnet's native gas token.

    Use this quote to convert native gas costs to USD. Each call for a supported
    chain makes one credential-free request to the
    `DefiLlama Coins API <https://api-docs.defillama.com/>`__
    with a ten-second timeout. To bound the age of USD cost estimates, the
    helper accepts quotes up to one hour old and allows up to five minutes of
    forward clock skew.

    :param chain_id:
        EVM mainnet chain ID in :data:`eth_defi.chain.CHAIN_GAS_TOKEN_TICKERS`.
    :return:
        US dollars per whole native gas token, including for stablecoin gas tokens.
    :raises ValueError:
        If the chain or asset is unsupported, or the quote is missing, malformed
        or outside the freshness window.
    :raises requests.exceptions.RequestException:
        If the request times out, fails to connect or receives an HTTP error.
    """
    if isinstance(chain_id, bool) or not isinstance(chain_id, int) or chain_id not in CHAIN_GAS_TOKEN_TICKERS:
        raise ValueError(f"Unsupported chain ID {chain_id!r} for gas token pricing")

    ticker = CHAIN_GAS_TOKEN_TICKERS[chain_id]
    asset_key = _DEFILLAMA_ASSET_KEYS.get(ticker)
    if asset_key is None:
        raise ValueError(f"Unsupported gas token {ticker} for chain {chain_id}")

    return _fetch_gas_token_price(chain_id, asset_key)
