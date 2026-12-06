pragma solidity ^0.8.0;

/// @notice Deployment marker used by protocol libraries such as LighterLib and GmxLib.
interface IGuardLib {
    /// Return true when called on the deployed library.
    function isDeployed() external pure returns (bool);
}
