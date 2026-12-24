"""Shared outcomes for vault cost simulation and publication.

Adapters use these values to interpret stored attempts without importing
the simulator that loads them.
"""

from enum import StrEnum

#: Investor transaction sequences measured separately for each vault.
DIRECTIONS: tuple[str, ...] = ("entry", "exit")


class VaultCostStatus(StrEnum):
    """Machine-readable outcome of one investor cost measurement."""

    #: The investor received shares or the redemption payout.
    success = "success"
    #: A contract call failed without a more specific availability outcome.
    unknown_smart_contract_error = "unknown_smart_contract_error"
    #: The fork, RPC or measurement infrastructure failed.
    unknown_infrastructure_error = "unknown_infrastructure_error"
    #: The current total value locked (TVL) is below the cost measurement floor.
    too_small_tvl = "too_small_tvl"
    #: The vault or the requested direction is closed.
    vault_closed = "vault_closed"
    #: The prevailing valuation cannot satisfy the vault's valuation floor.
    deposit_closed_when_underwater = "deposit_closed_when_underwater"
    #: The protocol has paused the requested operation.
    vault_paused = "vault_paused"
    #: The simulated account was denied by a confirmed access policy.
    vault_permissioned = "vault_permissioned"
    #: The estimator cannot measure the route under the observed conditions.
    not_supported = "not_supported"
