// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;

/// Morpho Vault V2 functions used to check a recovery request. The full ABI is in eth_defi/abi/morpho/VaultV2.json.
interface IMorphoRecoveryVault {
    /// Ask the vault to withdraw assets from an adapter. The vault charges the recovery fee against the named owner’s shares.
    function forceDeallocate(address adapter, bytes calldata data, uint256 assets, address onBehalf)
        external returns (uint256);
    /// Return the fee rate the vault charges for recovery through this adapter, scaled so 1e18 equals 100%.
    function forceDeallocatePenalty(address adapter) external view returns (uint256);
    /// Return whether this adapter is registered with the Morpho vault.
    function isAdapter(address adapter) external view returns (bool);
    /// Return the number of vault shares held by the specified account.
    function balanceOf(address owner) external view returns (uint256);
    /// Convert a share balance to the underlying assets it could redeem at the current rate.
    function previewRedeem(uint256 shares) external view returns (uint256);
}
interface IMorphoRecoveryAdapter {
    /// Return the vault this adapter serves so the guard can check that it belongs to the recovery target.
    function parentVault() external view returns (address);
}

/**
 * Public liquidity recovery is a fee-paying share-owner operation, not an
 * allocator permission. Api3 and Purinta's whole-vault share price can exceed
 * their configured exit-market position (Blue Panic(0x11)); another registered
 * market can release existing assets into vault idle balance. See the detailed
 * case study in tradeexecutor/strategy/vault_protocol/morpho.py and research PR
 * https://github.com/tradingstrategy-ai/vault-notebooks/pull/25.
 *
 * Keep this external library outside the almost-full Safe module bytecode.
 * DELEGATECALL stores only owner-authorised per-vault rate caps in an isolated
 * guard storage slot. A return value makes an unlinked zero library fail closed.
 * The cap is per call, not cumulative: a compromised asset-manager key can
 * repeat a permitted fee-paying operation. This is not a loss-budget policy.
 * Revoking the call site disables execution but retains its configured cap;
 * governance should reconfigure the cap before deliberately re-enabling it.
 */
library MorphoLib {
    /// @notice Identify this linked validator to the guard before it dispatches a call.
    /// @return True when the deployed library executes this marker.
    function isDeployed() external pure returns (bool) {
        return true;
    }

    bytes32 private constant SLOT = keccak256("eth_defi.morpho.recovery.v1");
    struct Policy { mapping(address => uint256) capPlusOne; }
    /// Locate this guard’s per-vault recovery fee caps in the storage slot reserved for Morpho.
    function policy() private pure returns (Policy storage p) {
        bytes32 slot = SLOT;
        assembly { p.slot := slot }
    }
    /// Set the maximum recovery fee for this vault in basis points. Store the cap plus one so zero remains a valid configured fee.
    function configure(address vault, uint256 maxFeeBps) external returns (bool) {
        require(maxFeeBps <= 10_000, "Invalid recovery cap");
        policy().capPlusOne[vault] = maxFeeBps + 1;
        return true;
    }
    /// Check the adapter belongs to the target vault, its fee is within the configured cap and the recovery fits the owner’s position.
    /// Return the share owner so the guard can verify that the manager is authorised to spend that account’s shares.
    function validate(address target, bytes calldata callData) external view returns (address owner) {
        (address adapter,, uint256 assets, address onBehalf) = abi.decode(callData, (address, bytes, uint256, address));
        uint256 cap = policy().capPlusOne[target];
        require(cap != 0, "Recovery not configured");
        IMorphoRecoveryVault vault = IMorphoRecoveryVault(target);
        require(vault.isAdapter(adapter) && IMorphoRecoveryAdapter(adapter).parentVault() == target, "Invalid recovery adapter");
        require(vault.forceDeallocatePenalty(adapter) <= (cap - 1) * 1e14, "Recovery fee exceeds cap");
        // Do not let the manager charge this custody owner to rebalance a
        // portfolio larger than its own position. Integer fee rounding remains
        // the protocol's responsibility and is also checked in receipt analysis.
        require(assets > 0 && assets <= vault.previewRedeem(vault.balanceOf(onBehalf)), "Recovery exceeds owner position");
        return onBehalf;
    }
}
