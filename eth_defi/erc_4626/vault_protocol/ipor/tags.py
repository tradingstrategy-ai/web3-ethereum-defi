"""Maintained strategy classifications for IPOR Fusion vaults."""

from eth_defi.vault.strategy_tag import StrategyTag

STRATEGY_TAGS: dict[str, set[StrategyTag]] = {
    #: Vault: Prime HELOC Loop.
    #: Added: 2026-08-18.
    #: Decision material: The vault description says deposits are converted
    #: into PRIME, supplied as collateral, and used to borrow pyUSD to reach
    #: 5x target leverage (80% LTV), with flashloan-based leverage management.
    #: It also describes Figure's onchain private-credit infrastructure and
    #: Figure-originated HELOC collateral, supporting RWA and RWA credit tags.
    #: Sources:
    #: - https://tradingstrategy.ai/vaults/prime-heloc-loop
    #: - https://app.ipor.io/fusion/ethereum/0xdf8a0d3c90462c4c9b5a8697c119fa67cb84a874
    #: - eth_defi/erc_4626/vault_protocol/ipor/vault.py
    "0xdf8a0d3c90462c4c9b5a8697c119fa67cb84a874": {
        StrategyTag.lending_looping,
        StrategyTag.rwa,
        StrategyTag.rwa_credit,
    },
    #: Vault: TAU Base USDC LO.
    #: Added: 2026-08-18.
    #: Decision material: The vault description says it allocates capital to
    #: optimal risk-adjusted lending markets across different money markets
    #: and programmatically rebalances using TAU's risk engine. This supports
    #: lending optimisation and algorithmic trading.
    #: Sources:
    #: - https://tradingstrategy.ai/vaults/tau-base-usdc-lo
    #: - https://app.ipor.io/fusion/base/0x7f1f605e755c06d428a80db3d473fc46a14ee2cb
    #: - eth_defi/erc_4626/vault_protocol/ipor/vault.py
    "0x7f1f605e755c06d428a80db3d473fc46a14ee2cb": {
        StrategyTag.algorithmic_trading,
        StrategyTag.lending_optimisation,
    },
    #: Vault: Origin Protocol wOUSD Leverage Loop (Ethereum).
    #: Added: 2026-11-26.
    #: Decision material: The vault posts wOUSD on Morpho, borrows USDC,
    #: converts the proceeds to wOUSD and supplies it again.
    #: Sources:
    #: - https://tradingstrategy.ai/vaults/origin-protocol-wousd-leverage-loop
    #: - https://www.originprotocol.com/blog/june-2026-token-holder-update
    "0xf373a4d4d200d709aa73d4e0be49b822b0cc866d": {StrategyTag.lending_looping},
    #: Vault: Bitcoin Dollar USDC (Ethereum).
    #: Added: 2026-11-26.
    #: Decision material: IPOR classifies the deployment as leveraged looping.
    #: Its description says the vault borrows wBTC to reach 2x sBTCD exposure.
    #: Sources:
    #: - https://tradingstrategy.ai/vaults/bitcoin-dollar-usdc
    #: - https://app.ipor.io/fusion/ethereum/0xf8f226da66244f89e70c5b5d1a5c5b0d505eb1d8
    "0xf8f226da66244f89e70c5b5d1a5c5b0d505eb1d8": {StrategyTag.lending_looping},
    #: Vault: Ensuro IPOR Vault (Ethereum).
    #: Added: 2026-12-14.
    #: Decision material: IPOR classifies the strategy as a lending optimiser.
    #: Ensuro documents separate limits for each underlying lending market.
    #: Sources:
    #: - https://app.ipor.io/fusion/ethereum/0xdcd8cb1e2ba62faef6c4c258508d7d959e5f3408
    #: - https://lp.ensuro.co/
    "0xdcd8cb1e2ba62faef6c4c258508d7d959e5f3408": {StrategyTag.lending, StrategyTag.lending_optimisation},
    #: Vault: POL Prime (Ethereum).
    #: Added: 2026-12-14.
    #: Decision material: IPOR classifies this exact deployment as a carry trade.
    #: Sources:
    #: - https://app.ipor.io/fusion/ethereum/0x5f304564bd957a28c4a4472ded30c91ffeb05fb4
    "0x5f304564bd957a28c4a4472ded30c91ffeb05fb4": {StrategyTag.carry_trade},
    #: Vault: AlphaYields avKAT (Katana).
    #: Added: 2026-12-14.
    #: Decision material: The vault pledges avKAT on Morpho Blue and borrows
    #: KAT to stake again. Returns depend on rewards exceeding interest costs.
    #: Sources:
    #: - https://app.ipor.io/fusion/katana/0x94ff40197900a6ea5d9d63c691d89e70ac1343d6
    #: - https://api.ipor.io/fusion/vaults-customization-list
    "0x94ff40197900a6ea5d9d63c691d89e70ac1343d6": {StrategyTag.lending, StrategyTag.lending_looping, StrategyTag.carry_trade},
    #: Vaults: moUSD and moETH (Base).
    #: Added: 2026-12-14.
    #: Decision material: Each wrapper deposits into a single Harvest Autopilot
    #: vault. IPOR's algorithm reallocates deposits across lending and yield
    #: markets based on sustained rates, gas costs and available liquidity.
    #: Sources:
    #: - https://tradingstrategy.ai/vaults/mousd
    #: - https://base.blockscout.com/address/0x1b75f2074a2c07415e148d26f3618d8f44b3a0e9?tab=contract
    #: - https://harvest.finance/usdc-autopilot-base
    "0x1b75f2074a2c07415e148d26f3618d8f44b3a0e9": {StrategyTag.lending, StrategyTag.lending_optimisation, StrategyTag.algorithmic_trading},
    #: - https://base.blockscout.com/address/0xcba0fe5a871b197191a0201358d39a2a842ec74e?tab=contract
    #: - https://harvest.finance/weth-autopilot-base
    "0xcba0fe5a871b197191a0201358d39a2a842ec74e": {StrategyTag.lending, StrategyTag.lending_optimisation, StrategyTag.algorithmic_trading},
    #: Vault: RHAS OCV-01 (Base, onchain name RWA hub Vault 1).
    #: Added: 2026-12-14.
    #: Decision material: RHAS manually allocates USDC to Compound and Aave
    #: lending markets and to US Treasury bills through the Midas mTBILL token.
    #: Sources:
    #: - https://rhasocv01.vercel.app/
    #: - https://api.ipor.io/fusion/vaults-customization-list
    "0x50ccb7301c14e484019a0f2de0732ed5c9557cbf": {StrategyTag.discretionary_trading, StrategyTag.lending, StrategyTag.rwa, StrategyTag.multistrategy},
    #: Vault: Tokenized Stocks Yield (Base).
    #: Added: 2026-12-14.
    #: Decision material: The vault borrows against tokenised shares in four
    #: companies and lends the USDC for interest. It shorts matching perpetual
    #: futures on Hyperliquid to hedge the shares and earn funding payments.
    #: A bot moves funds to keep the hedge's margin buffer between 15% and 30%.
    #: Sources:
    #: - https://tradingstrategy.ai/vaults/tokenized-stocks-yield
    #: - https://api.ipor.io/fusion/vaults-customization-list
    #: - https://x.com/628Labs/status/2132464844926230656
    "0xb05aab0b437a2776f84fae6ead990420be6fe98d": {StrategyTag.algorithmic_trading, StrategyTag.carry_trade, StrategyTag.delta_neutral, StrategyTag.lending, StrategyTag.perpetual_futures, StrategyTag.rwa},
    #: Vault: USDC Lending Optimizer (Base, Tokenized Stocks Yield lending leg).
    #: Added: 2026-12-14.
    #: Decision material: TAU approves individual Morpho, Aave and Euler markets.
    #: Its risk engine automatically reallocates the USDC borrowed by the stock vaults.
    #: Sources:
    #: - https://tradingstrategy.ai/vaults/usdc-lending-optimizer
    #: - https://api.ipor.io/fusion/vaults-customization-list
    "0x45a21fe911b2aea2696c74fdb437205dfa7c0dcb": {StrategyTag.lending, StrategyTag.lending_optimisation, StrategyTag.discretionary_trading, StrategyTag.algorithmic_trading},
}
