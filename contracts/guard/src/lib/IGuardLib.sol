pragma solidity ^0.8.0;

/// @notice Deployment marker shared by the guard's external validation libraries.
interface IGuardLib {
    /// Return true when called on the deployed library. The guard checks for code before calling this function.
    function isDeployed() external pure returns (bool);
}
