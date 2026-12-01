pragma solidity ^0.8.0;

/// @notice Deployment marker shared by the guard's external validation libraries.
interface IGuardLib {
    /// Returns true when the library is properly linked.
    function isDeployed() external pure returns (bool);
}
