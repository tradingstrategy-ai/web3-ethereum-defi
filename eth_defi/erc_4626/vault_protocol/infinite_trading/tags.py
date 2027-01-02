"""Maintained strategy classifications for Infinite Trading's Chamber vaults.

Pools without a product-specific description remain unmapped. The Chamber
Data API source for each entry is the fund(address) record of that pool.
"""

from eth_defi.vault.strategy_tag import StrategyTag

STRATEGY_TAGS: dict[int, dict[str, set[StrategyTag]]] = {
    1: {
        #: USD Stablecoins Yield Optimizer. Added 2027-01-02.
        #: Allocates across Aave and Pendle using relative yields.
        #: https://docs.chamberfi.com/build/data-api
        "0xed91a6bf44fff551fed864e86c1aa034636ff475": {StrategyTag.lending, StrategyTag.lending_optimisation, StrategyTag.multistrategy},
    },
    10: {
        #: USD Savings Account. Added 2027-01-02.
        #: Lends stablecoins on Aave and provides liquidity to AMMs.
        #: https://docs.chamberfi.com/build/data-api
        "0x08837d4bc031b9f7641e25cc901d91424081a176": {StrategyTag.lending, StrategyTag.liquidity_provider, StrategyTag.market_making_amm, StrategyTag.amm, StrategyTag.multistrategy},
        #: Momentum AI Tradebot OP-USDC. Added 2027-01-02.
        #: Uses OP and VELO momentum signals and rotates liquidity between the corresponding pools.
        #: https://docs.chamberfi.com/build/data-api
        "0x0889d928cf4e6841d6a55822b521524096b34320": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.liquidity_provider, StrategyTag.market_making_amm, StrategyTag.amm, StrategyTag.multistrategy},
        #: USD Stablecoins Velodrome Yield. Added 2027-01-02.
        #: Combines stablecoin lending on Aave with AMM liquidity provision.
        #: https://docs.chamberfi.com/build/data-api
        "0x423582afb8e8693a427bf67d76adf9f6a8e33124": {StrategyTag.lending, StrategyTag.liquidity_provider, StrategyTag.market_making_amm, StrategyTag.amm, StrategyTag.multistrategy},
        #: Bitcoin Alpha Vault. Added 2027-01-02.
        #: Rule-based WBTC trend following, with yield on idle USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x6a18000ebd71b79d345f9f9753253ae4fff84e27": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.multistrategy, StrategyTag.btc_only},
        #: SNX Trading Bot. Added 2027-01-02.
        #: Ensemble trend following in SNX, with yield on idle USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x86729853f9cca4c1ec0c160792f36e1bf97d58c3": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.multistrategy},
        #: AAVE Trend Trading Bot. Added 2027-01-02.
        #: Tracks AAVE momentum and earns yield when holding idle USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x9b1a83432996e4e075dd24d4ed7288a2c4ca730a": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.multistrategy},
        #: Ethereum Savings Account. Added 2027-01-02.
        #: Automatically repositions wstETH/WETH liquidity on Uniswap V3 and earns staking yield.
        #: https://docs.chamberfi.com/build/data-api
        "0xa2ffe6ed599e8f7aac8047f5ee0de3d83de1b320": {StrategyTag.liquidity_provider, StrategyTag.market_making_amm, StrategyTag.amm, StrategyTag.multistrategy},
        #: ETH-USDC EMA 11/33 Crossover. Added 2027-01-02.
        #: Ethereum trend following with exposure through staked ETH and yield on idle USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0xb3daeb9b47bab1e56f29a77eb7a9c7f0ff63221d": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.multistrategy},
        #: Delta Neutral Strategy. Added 2027-01-02.
        #: Pairs wstETH staking and optional AMM liquidity with a partial ETH hedge using a bear token.
        #: https://docs.chamberfi.com/build/data-api
        "0xd1fcc6cfa3053c148d1f84424e47cefab45e0b8c": {StrategyTag.liquidity_provider, StrategyTag.market_making_amm, StrategyTag.amm, StrategyTag.long_short_portfolio, StrategyTag.multistrategy},
        #: Optimism Alpha V2 Vault. Added 2027-01-02.
        #: Rule-based OP trend following, with yield when parked in USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0xe3c5d61b7caebf0b272d7c8753e45a10e25203ae": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.multistrategy},
        #: Bitcoin Yield. Added 2027-01-02.
        #: Current product update describes automated liquidity between Bitcoin wrappers on Optimism.
        #: https://www.infinitetrading.io/token
        "0xe51af0ba747b9c464057b9099040f4df0b29a7de": {StrategyTag.liquidity_provider, StrategyTag.market_making_amm, StrategyTag.amm, StrategyTag.btc_only},
    },
    137: {
        #: Chainlink Alpha (LINK). Added 2027-01-02.
        #: Uses LINK momentum to switch between LINK and USDC, supplying USDC to Aave.
        #: https://docs.chamberfi.com/build/data-api
        "0x269782b044b2229a596439c4d8ec99baf32e4c60": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.multistrategy, StrategyTag.lending},
        #: DeFi 100X Gems. Added 2027-01-02.
        #: Actively rebalances the DeFi token basket to trade dips and rallies.
        #: https://docs.chamberfi.com/build/data-api
        "0x31e109968aa38542c4d9efb9a2daa34b442efa44": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading},
        #: Agentic AAVE-USDC Trading + Yiel. Added 2027-01-02.
        #: Model follows AAVE trends and rotates into USDC earning yield.
        #: https://docs.chamberfi.com/build/data-api
        "0x8bf89709acf102c76c846058ce23f2a363d16f2b": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.multistrategy},
        #: Matic Yield. Added 2027-01-02.
        #: Combines POL liquid staking, lending and concentrated liquidity.
        #: https://docs.chamberfi.com/build/data-api
        "0x948720ff3f5f26f889b42e22ee8d1c23da5063a3": {StrategyTag.liquidity_provider, StrategyTag.market_making_amm, StrategyTag.amm, StrategyTag.lending, StrategyTag.multistrategy},
        #: Infinite Bitcoin Trading. Added 2027-01-02.
        #: Trades WBTC against USDC using an automated Bitcoin trend model.
        #: https://docs.chamberfi.com/build/data-api
        "0xb48a390270d41a1663a68708210b7ef4d89ba9f6": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.btc_only},
        #: USD Delta Neutral Yield. Added 2027-01-02.
        #: Combines WETH/USDC liquidity provision with a partial ETH hedge.
        #: https://docs.chamberfi.com/build/data-api
        "0xc3ffa8d537e31ebf83e7f5f43b481c8101545352": {StrategyTag.liquidity_provider, StrategyTag.market_making_amm, StrategyTag.amm, StrategyTag.long_short_portfolio, StrategyTag.multistrategy},
        #: Inflation Hedge. Added 2027-01-02.
        #: Tracks a fixed-weight basket including tokenised gold and lends the non-gold positions.
        #: https://docs.chamberfi.com/build/data-api
        "0xd8e1ed48f2ff726642e1caeae2dafc8a2f9aef01": {StrategyTag.index, StrategyTag.rwa, StrategyTag.lending, StrategyTag.multistrategy, StrategyTag.unlevered_portfolio},
        #: HETHS. Added 2027-01-02.
        #: Algorithmically trades leveraged ETH products with a separate manual SOL allocation.
        #: https://docs.chamberfi.com/build/data-api
        "0xe8f78aaa6ac51db0ea5fe64340cbe724c2fa0079": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.discretionary_trading, StrategyTag.directional_leverage, StrategyTag.multistrategy},
    },
    8453: {
        #: Agentic ETH-USDC Regime Trading. Added 2027-01-02.
        #: Uses an ETH regime model and earns yield when parked in USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x025fc30f416031c0d57aa40da0ed3bfc1b0f0f8f": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.multistrategy},
        #: ETH Alpha Bot. Added 2027-01-02.
        #: Rule-based ETH trend following via wstETH and yield on idle USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x03d1a73d66556f0d7ad0e1f57043e866a7c08d6d": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.multistrategy},
        #: Morpho Alpha. Added 2027-01-02.
        #: Uses trend and volatility to switch between MORPHO and USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x0ae4be81cdbbd7a0a0e86ceb8ef9201837ae41b4": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following},
        #: Coinbase Bitcoin Agentic Trading. Added 2027-01-02.
        #: Uses a direction classifier on cbBTC and earns yield when holding USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x0b9594ebf3bf815539ab586e18116b7d34043073": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.multistrategy, StrategyTag.btc_only},
        #: Infinite Agent Scalping. Added 2027-01-02.
        #: Uses a multi-asset swing-trading agent and earns yield on unused USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x0d332815152283a6c3ed6ae9dce564b7ab7ab01b": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.multistrategy},
        #: Agentic BTC-USDC Trading + Yield. Added 2027-01-02.
        #: Uses a Bitcoin trend classifier and earns yield on unused USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x16faa252b7eace12e8fda63ab42797d0c4f1091d": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.multistrategy, StrategyTag.btc_only},
        #: Ethereum Metamodel Agentic Tradi. Added 2027-01-02.
        #: Uses a market-regime model to switch between wstETH and yield on USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x18631250ea45d67f434843a0223e53ed53a1ef8f": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.multistrategy},
        #: Agentic DRV Trading. Added 2027-01-02.
        #: Uses rule-based DRV trend following and earns yield on idle USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x28ab4579b27c89125c3a8562f60ff9a1a1a9ebe5": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.multistrategy},
        #: ETH-USD Agentic Trading. Added 2027-01-02.
        #: Uses a neural-network direction classifier on cbETH and earns yield on USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x29491e215550f5e44ea5cbf8266cbfbf15bac172": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.multistrategy},
        #: Agentic BTC-USDC Trading + Yield. Added 2027-01-02.
        #: Uses a Bitcoin trend classifier and earns yield on unused USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x2e640bbc82f39761543d822c4403d75236641528": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.multistrategy, StrategyTag.btc_only},
        #: Base DeFi Protocols Index. Added 2027-01-02.
        #: Automatically rebalances four DeFi assets to fixed target weights.
        #: https://docs.chamberfi.com/build/data-api
        "0x43739532376609ae41f6266799acd8553344b7c2": {StrategyTag.index},
        #: Agentic ETH-USDC Trading + Yield. Added 2027-01-02.
        #: Uses a deep-learning ETH trend model and earns yield on idle USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x4664592131d0e2b65c42879dc9cb6da353b62e37": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.multistrategy},
        #: Agentic Leader Rotation. Added 2027-01-02.
        #: Rotates toward stronger assets using momentum and earns yield on unused USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x48b227d228d8eade9e2de04e0b21319874e9fc15": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.multistrategy},
        #: Agentic AERO Trading. Added 2027-01-02.
        #: Uses an AERO trend-following ensemble and earns yield while holding USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x4ce9628fae744c86b3e5435d6777aa4ff2cd15b6": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.multistrategy},
        #: Agentic DRV Trading II. Added 2027-01-02.
        #: Uses rule-based DRV trend following and earns yield on idle USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x537bcf9107079501ef71b16e7bdd75cc2b32bca6": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.multistrategy},
        #: Ethereum Yield. Added 2027-01-02.
        #: Combines cbETH staking yield and automated PancakeSwap cbETH/WETH liquidity.
        #: https://docs.chamberfi.com/build/data-api
        "0x54db076bfac96c02e9a2a66410d69f35ac481fe6": {StrategyTag.liquidity_provider, StrategyTag.market_making_amm, StrategyTag.amm, StrategyTag.multistrategy},
        #: AERO Trading Bot. Added 2027-01-02.
        #: Uses rule-based AERO trend following and earns yield on idle USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x640fa02105f58e266d7dd9c16ff06a802087108d": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.multistrategy},
        #: Agentic ETH-USDC Trading + Yield. Added 2027-01-02.
        #: Uses a defensive ETH trend classifier and earns yield when parked in USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x7c8c4849b57db7fd6eebf970b851b882d148d38c": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.multistrategy},
        #: Infinite Scalping Agent. Added 2027-01-02.
        #: Uses a multi-asset swing-trading agent and earns yield on unused USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x86bd1921c1511b30326b1df727825704711afc37": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.multistrategy},
        #: Agentic Morpho-USDC Trading. Added 2027-01-02.
        #: Trades MORPHO based on volume momentum and earns yield on idle USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x89a36572933540e59a608eeaebe649386e2f2317": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.multistrategy},
        #: DHT Automated Trading Bot. Added 2027-01-02.
        #: Uses a DHT trend-following ensemble and earns yield on idle USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0x906b3fa71f011eda7643aad064ad5c38015846d1": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.multistrategy},
        #: Morpho Momentum Trading Bot. Added 2027-01-02.
        #: Uses a MORPHO trend-following ensemble and earns yield on idle USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0xa3ff483dcc9791d69d876981b1112269a6ed062d": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.multistrategy},
        #: Bitcoin Yield. Added 2027-01-02.
        #: Provides concentrated tBTC/cbBTC liquidity on Aerodrome and compounds fees and incentives.
        #: https://docs.chamberfi.com/build/data-api
        "0xb1569ec05aba57fd9256ba3816ae9221f23306ee": {StrategyTag.liquidity_provider, StrategyTag.market_making_amm, StrategyTag.amm, StrategyTag.btc_only},
        #: Bitcoin Alpha V2 - Trading Bot. Added 2027-01-02.
        #: Uses rule-based cbBTC trend following and earns yield on idle USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0xbb707e4969d7e9288aa1d96273f1afd61e48e908": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.multistrategy, StrategyTag.btc_only},
        #: USD Yield. Added 2027-01-02.
        #: Shifts USDC between Aave, Fluid and Compound according to supply APYs.
        #: https://docs.chamberfi.com/build/data-api
        "0xd770898671f6d73c6206a4517d7c92d392ce4b9f": {StrategyTag.lending, StrategyTag.lending_optimisation, StrategyTag.unlevered_portfolio},
        #: cbBTC Trading Bot. Added 2027-01-02.
        #: Follows the cbBTC trend and earns yield when holding USDC.
        #: https://docs.chamberfi.com/build/data-api
        "0xd92989c7e93a46fc10e6f49b796b529e2b076e3d": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following, StrategyTag.multistrategy, StrategyTag.btc_only},
    },
    42161: {
        #: Ethereum Savings Account. Added 2027-01-02.
        #: Combines weETH staking and restaking with automated Uniswap V3 weETH/WETH liquidity.
        #: https://docs.chamberfi.com/build/data-api
        "0x37acdfc02b78b53c9a0e21a58746cc71e23a8f05": {StrategyTag.liquidity_provider, StrategyTag.market_making_amm, StrategyTag.amm, StrategyTag.multistrategy},
        #: Arbitrum 100X Gems Index. Added 2027-01-02.
        #: Uses actively managed, variable token weights and contrarian rebalancing.
        #: https://docs.chamberfi.com/build/data-api
        "0xa50f3446445a1e09546d003b30c798377e97c7e4": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading},
    },
}
