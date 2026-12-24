Native gas token prices
=======================

Use the current USD market price to convert a gas cost expressed in whole
native tokens to USD. For example, Base uses ETH for gas.

.. code-block:: python

   from eth_defi.gasd_price import get_current_gas_token_price

   eth_price_usd = get_current_gas_token_price(8453)

The supported EVM mainnets are listed in
:data:`eth_defi.chain.CHAIN_GAS_TOKEN_TICKERS`. Tempo allows the fee asset to
vary by transaction, so the chain ID alone is insufficient. Testnets, retired
chains and native dataset IDs are outside the mainnet price lookup.

.. automodule:: eth_defi.gasd_price
   :members:
