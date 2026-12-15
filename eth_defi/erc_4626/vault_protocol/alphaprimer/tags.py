"""Maintained strategy classifications for AlphaPrimer vaults."""

from eth_defi.vault.strategy_tag import StrategyTag

#: Reviewed AlphaPrimer vaults keyed by lowercase address.
STRATEGY_TAGS: dict[str, set[StrategyTag]] = {
    #: Vault: AlphaPrimer USDC Vault (Arbitrum).
    #: Added: 2026-12-15.
    #: Decision material: The vault lends all its USDC on one of Aave V3,
    #: Compound V3 or Fluid. The published bot compares their rates every 30
    #: minutes and moves the money when another market pays at least two
    #: percentage points more. The contract has no borrowing function, so omit
    #: the looping and leverage tags.
    #: Sources:
    #: - https://github.com/alphaprimer-research/defi-autopilot/blob/main/bot/run.py
    #: - https://github.com/alphaprimer-research/defi-autopilot/blob/main/src/AlphaPrimerVault.sol
    "0x87ef5c25203886b1026ad907e7f84fbaabdf1fa9": {
        StrategyTag.algorithmic_trading,
        StrategyTag.lending,
        StrategyTag.lending_optimisation,
    },
}
