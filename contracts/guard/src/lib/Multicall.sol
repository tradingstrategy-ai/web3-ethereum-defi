// SPDX-License-Identifier: GPL-2.0-or-later

// Adapted from Uniswap v3 periphery.
pragma solidity ^0.8.0;

/// @title Multicall
/// @notice Enables calling multiple methods in a single call to the contract
abstract contract Multicall {
    /// @notice Execute calls on this contract in order. A failed call reverts the entire batch.
    /// @dev Each delegatecall preserves the external sender and sees the same msg.value.
    /// A payable performCall forwards that value to the Safe. Subsequent calls that
    /// forward it again can exhaust the module's balance. GMX forwards its execution
    /// fee once and batches the exchange operations inside the router.
    /// @param data ABI-encoded calls, each including its function selector.
    /// @return results Return data for each successful call, in input order.
    function multicall(bytes[] calldata data) public payable returns (bytes[] memory results) {
        results = new bytes[](data.length);
        for (uint256 i = 0; i < data.length; i++) {
            (bool success, bytes memory result) = address(this).delegatecall(data[i]);

            if (!success) {
                // Error(string) needs at least 68 bytes for its selector, offset and length.
                // Short custom errors revert the batch without a reason string.
                // Simulate the individual owner call to recover its custom error.
                // Skip the selector before decoding the string (https://ethereum.stackexchange.com/a/83577).
                if (result.length < 68) revert();
                assembly {
                    result := add(result, 0x04)
                }
                revert(abi.decode(result, (string)));
            }

            results[i] = result;
        }
    }
}
