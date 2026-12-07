pragma solidity ^0.8.0;

import {IGuardChecks} from "./IGuardChecks.sol";

// ===== ERC-4626 =====
bytes4 constant SEL_DEPOSIT = 0x6e553f65; // deposit(uint256,address)
bytes4 constant SEL_WITHDRAW = 0xb460af94; // withdraw(uint256,address,address)
bytes4 constant SEL_REDEEM = 0xba087652; // redeem(uint256,address,address)
bytes4 constant SEL_REDEEM_SHARES = 0x983c676d; // redeemShares(uint256,address)
bytes4 constant SEL_PLUTUS_REDEEM = 0x7bde82f2; // redeem(uint256,address)
bytes4 constant SEL_ATOMA_REQUEST = 0x9ee679e8; // requestWithdrawal(uint256)
bytes4 constant SEL_ATOMA_CLAIM = 0xf8444436; // claimWithdrawal(uint256)
bytes4 constant SEL_PLUTUS_CANCEL_REDEEM = 0xc3f0d30e; // cancelRedeemRequest(uint256)

// ===== ERC-4626 Umami (non-standard) =====
bytes4 constant SEL_DEPOSIT_UMAMI = 0x8dbdbe6d; // deposit(uint256,uint256,address)
bytes4 constant SEL_REDEEM_UMAMI = 0x0169a996; // redeem(uint256,uint256,address,address)

// ===== ERC-7540 =====
bytes4 constant SEL_DEPOSIT_7540 = 0x2e2d2984; // deposit(uint256,address,address)
bytes4 constant SEL_REQUEST_REDEEM = 0x7d41c86e; // requestRedeem(uint256,address,address)
bytes4 constant SEL_REQUEST_WITHDRAW = 0x32f25a3a; // requestWithdraw(uint256,address,address)
bytes4 constant SEL_LAGOON_SYNC_DEPOSIT = bytes4(keccak256("syncDeposit(uint256,address,address)"));
bytes4 constant SEL_REQUEST_DEPOSIT = 0x85b77f45; // requestDeposit(uint256,address,address)

// ===== Gains/Ostium V1.0 =====
bytes4 constant SEL_MAKE_WITHDRAW_REQUEST = 0xa8abe905; // makeWithdrawRequest(uint256,address)

// ===== NaraUSD+ =====
bytes4 constant SEL_COOLDOWN_SHARES = 0x9343d9e1; // cooldownShares(uint256)
bytes4 constant SEL_UNSTAKE = 0xf2888dbb; // unstake(address)

// ===== Shift =====
bytes4 constant SEL_SHIFT_REQUEST_DEPOSIT = bytes4(keccak256("reqDeposit()"));
bytes4 constant SEL_SHIFT_DEPOSIT = bytes4(keccak256("deposit(uint256)"));
bytes4 constant SEL_SHIFT_REQUEST_WITHDRAW = bytes4(keccak256("reqWithdraw(uint256)"));
bytes4 constant SEL_SHIFT_WITHDRAW = bytes4(keccak256("withdraw()"));

// ===== Upshift =====
bytes4 constant SEL_UPSHIFT_DEPOSIT = 0xf45346dc; // deposit(address,uint256,address)
bytes4 constant SEL_UPSHIFT_INSTANT_REDEEM = 0x22928208; // instantRedeem(uint256,address)
bytes4 constant SEL_UPSHIFT_REQUEST_REDEEM = 0x107703ab; // requestRedeem(uint256,address)
bytes4 constant SEL_UPSHIFT_CLAIM = 0xb3c9e83d; // claim(uint256,uint256,uint256,address)

// ===== Gains/Ostium V1.5 =====
bytes4 constant SEL_OSTIUM_REQUEST_DEPOSIT = 0x0d1e6667; // requestDeposit(uint256)
bytes4 constant SEL_OSTIUM_CLAIM_DEPOSIT = 0xdaf6b5c0; // claimDeposit(uint32)
bytes4 constant SEL_OSTIUM_CANCEL_DEPOSIT = 0x6f0dfc86; // cancelRequestDeposit(uint32,uint256)
bytes4 constant SEL_OSTIUM_RECLAIM_DEPOSIT = 0xd46a0a4f; // reclaimDeposit(uint32)
bytes4 constant SEL_OSTIUM_REQUEST_WITHDRAW = 0x745400c9; // requestWithdraw(uint256)
bytes4 constant SEL_OSTIUM_CLAIM_WITHDRAW = 0xdd9cc053; // claimWithdraw(uint32)
bytes4 constant SEL_OSTIUM_CANCEL_WITHDRAW = 0x0665ddc2; // cancelRequestWithdraw(uint32,uint256)
bytes4 constant SEL_OSTIUM_RECLAIM_WITHDRAW = 0x984cf962; // reclaimWithdraw(uint32)

// ===== T3tris =====
bytes4 constant SEL_T3TRIS_REQUEST_DEPOSIT = 0xafd933fb; // requestDeposit(address,bool,uint256,bytes)
bytes4 constant SEL_T3TRIS_CLAIM_DEPOSIT = 0xde56603c; // claimDeposit(address)
bytes4 constant SEL_T3TRIS_REQUEST_REDEEM = 0x5fb8c2cf; // requestRedeem(address,address,address,bool,uint256)
bytes4 constant SEL_T3TRIS_CLAIM_REDEEM = 0x9cb4b041; // claimRedeem(address,address,bool)

/// @title ERC-4626 and ERC-7540 vault call validation
/// @notice Check which accounts may receive assets or shares, control requests or supply funds.
/// @dev Linked separately to keep the Safe module within the runtime bytecode limit.
/// The guard first authorises the sender, target and selector. DELEGATECALL then
/// runs this library in the guard's context so its view callbacks read the guard's policy.
library ERC4626Lib {
    /// @notice Return true when the guard calls this deployed library before validating a vault operation.
    function isDeployed() external pure returns (bool) {
        return true;
    }

    /// @notice Validate the arguments of an authorised vault call before custody executes it.
    /// @param selector First four bytes of the original vault call, used to select its ABI.
    /// @param callData ABI-encoded arguments following the selector.
    /// @dev Reverts for unsupported selectors or arguments that violate the selected policy.
    function validateCall(bytes4 selector, bytes calldata callData) external view {
        if (selector == SEL_DEPOSIT) {
            _validate_ERC4626Deposit(callData);
        } else if (selector == SEL_DEPOSIT_7540) {
            _validate_ERC7540Deposit(callData);
        } else if (selector == SEL_DEPOSIT_UMAMI) {
            _validate_UmamiDeposit(callData);
        } else if (selector == SEL_REDEEM_UMAMI) {
            _validate_UmamiRedeem(callData);
        } else if (selector == SEL_WITHDRAW) {
            _validate_ERC4626WithdrawOrRedeem(callData);
        } else if (selector == SEL_REDEEM) {
            _validate_ERC4626WithdrawOrRedeem(callData);
        } else if (selector == SEL_REDEEM_SHARES) {
            _validate_EmberRedeemShares(callData);
        } else if (selector == SEL_ATOMA_REQUEST || selector == SEL_ATOMA_CLAIM) {
            // Both operations are bound to msg.sender (the custody contract).
            // There is no external owner, controller or payout receiver.
            require(callData.length == 32, "Invalid Atoma payload");
            abi.decode(callData, (uint256));
        } else if (selector == SEL_PLUTUS_REDEEM) {
            // Plutus Hedge: redeem(uint256 requestId, address receiver)
            _validate_PlutusRedeem(callData);
        } else if (selector == SEL_PLUTUS_CANCEL_REDEEM) {
            // Plutus Hedge: cancelRedeemRequest(uint256 requestId).
            // The request is bound to msg.sender and has no receiver argument.
        } else if (selector == SEL_REQUEST_REDEEM) {
            // ERC-7540: requestRedeem(uint256 shares, address controller, address owner)
            _validate_ERC4626WithdrawOrRedeem(callData);
        } else if (selector == SEL_REQUEST_WITHDRAW) {
            // ERC-7540: requestWithdraw(uint256 assets, address controller, address owner)
            _validate_ERC4626WithdrawOrRedeem(callData);
        } else if (selector == SEL_LAGOON_SYNC_DEPOSIT) {
            // Final address is a referral, never an owner/controller.
            _validate_ERC4626Deposit(callData);
        } else if (selector == SEL_REQUEST_DEPOSIT) {
            _validate_ERC7540Deposit(callData);
        } else if (selector == SEL_MAKE_WITHDRAW_REQUEST) {
            // Gains/Ostium V1.0: makeWithdrawRequest(uint256,address owner)
            _validate_MakeWithdrawRequest(callData);
        } else if (selector == SEL_COOLDOWN_SHARES) {
            // NaraUSD+: cooldownShares(uint256). The request always acts on msg.sender.
        } else if (selector == SEL_UNSTAKE) {
            // NaraUSD+: unstake(address receiver)
            _validate_SingleReceiver(callData);
        } else if (selector == SEL_SHIFT_REQUEST_DEPOSIT || selector == SEL_SHIFT_WITHDRAW) {
            // Shift binds the request and asset receiver to the calling custody contract.
            require(callData.length == 0, "Invalid Shift payload");
        } else if (selector == SEL_SHIFT_DEPOSIT || selector == SEL_SHIFT_REQUEST_WITHDRAW) {
            require(callData.length == 32, "Invalid Shift payload");
        } else if (selector == SEL_UPSHIFT_DEPOSIT) {
            // Upshift: deposit(address asset,uint256 amount,address receiver)
            _validate_UpshiftDeposit(callData);
        } else if (selector == SEL_UPSHIFT_INSTANT_REDEEM || selector == SEL_UPSHIFT_REQUEST_REDEEM) {
            // Upshift: instantRedeem(uint256 shares,address receiver) and
            // requestRedeem(uint256 shares,address receiver). Shares always
            // belong to msg.sender (the custody contract).
            _validate_UpshiftRedeemReceiver(callData);
        } else if (selector == SEL_UPSHIFT_CLAIM) {
            // Upshift: claim(uint256 year,uint256 month,uint256 day,address receiver).
            _validate_UpshiftClaimReceiver(callData);
        } else if (
            selector == SEL_OSTIUM_REQUEST_DEPOSIT || selector == SEL_OSTIUM_CLAIM_DEPOSIT
                || selector == SEL_OSTIUM_CANCEL_DEPOSIT || selector == SEL_OSTIUM_RECLAIM_DEPOSIT
                || selector == SEL_OSTIUM_REQUEST_WITHDRAW || selector == SEL_OSTIUM_CLAIM_WITHDRAW
                || selector == SEL_OSTIUM_CANCEL_WITHDRAW || selector == SEL_OSTIUM_RECLAIM_WITHDRAW
        ) {
            // Ostium V1.5 async settlement functions.
            // No receiver parameter — all functions act on msg.sender.
            // Call-site check (allowedCallSites) is sufficient.
        } else if (selector == SEL_T3TRIS_REQUEST_DEPOSIT) {
            _validate_T3trisRequestDeposit(callData);
        } else if (selector == SEL_T3TRIS_CLAIM_DEPOSIT) {
            _validate_SingleReceiver(callData);
        } else if (selector == SEL_T3TRIS_REQUEST_REDEEM) {
            _validate_T3trisRequestRedeem(callData);
        } else if (selector == SEL_T3TRIS_CLAIM_REDEEM) {
            _validate_T3trisClaimRedeem(callData);
        } else {
            revert("Unknown function selector");
        }
    }

    /// Require the share owner named in a Gains or Ostium withdrawal request to be an authorised custody address.
    function _validate_MakeWithdrawRequest(bytes calldata callData) internal view {
        (, address owner) = abi.decode(callData, (uint256, address));
        _requireAllowedOwner(owner);
    }

    /// Require an allowed destination for funds, minted shares or a request.
    function _requireAllowedReceiver(address receiver) internal view {
        require(IGuardChecks(address(this)).isAllowedReceiver(receiver), "Receiver not whitelisted");
    }

    /// Require an allowed owner whose assets or shares a vault can consume.
    function _requireAllowedOwner(address owner) internal view {
        require(IGuardChecks(address(this)).isAllowedReceiver(owner), "Owner not whitelisted");
    }

    /// Check both addresses on an ERC-4626 exit or ERC-7540 withdrawal request.
    /// The second address argument names the owner whose shares the vault can spend. The other address receives the payout or controls the request.
    function _validate_ERC4626WithdrawOrRedeem(bytes calldata callData) internal view {
        (, address receiver, address owner) = abi.decode(callData, (uint256, address, address));
        _requireAllowedReceiver(receiver);
        _requireAllowedOwner(owner);
    }

    /// Require the recipient of newly minted vault shares to be an authorised custody address.
    /// Approving the underlying token for deposit does not restrict where the vault sends the shares.
    function _validate_ERC4626Deposit(bytes calldata callData) internal view {
        (, address receiver) = abi.decode(callData, (uint256, address));
        _requireAllowedReceiver(receiver);
    }

    /// Check the payout address when Ember accepts a redemption request. An operator sends the assets to that address later.
    function _validate_EmberRedeemShares(bytes calldata callData) internal view {
        (, address receiver) = abi.decode(callData, (uint256, address));
        _requireAllowedReceiver(receiver);
    }

    /// Require the receiver of a fulfilled Plutus Hedge redemption to be authorised before claiming the payout.
    function _validate_PlutusRedeem(bytes calldata callData) internal view {
        (, address receiver) = abi.decode(callData, (uint256, address));
        _requireAllowedReceiver(receiver);
    }

    /// Check both custody accounts on an asynchronous deposit. For a request these are the controller and asset owner.
    /// When claiming shares, they are the share recipient and the controller whose claim is consumed.
    function _validate_ERC7540Deposit(bytes calldata callData) internal view {
        (, address receiver, address controllerOrOwner) = abi.decode(callData, (uint256, address, address));
        _requireAllowedReceiver(receiver);
        _requireAllowedOwner(controllerOrOwner);
    }

    /// Check the sole address argument on NaraUSD+ unstake and T3tris claimDeposit. It receives the assets or shares.
    function _validate_SingleReceiver(bytes calldata callData) internal view {
        address receiver = abi.decode(callData, (address));
        _requireAllowedReceiver(receiver);
    }

    /// Require an approved deposit asset and an authorised share recipient. Upshift lets the caller choose both.
    function _validate_UpshiftDeposit(bytes calldata callData) internal view {
        (address asset,, address receiver) = abi.decode(callData, (address, uint256, address));
        require(IGuardChecks(address(this)).isAllowedAsset(asset), "Token not allowed");
        _requireAllowedReceiver(receiver);
    }

    /// Check who receives the proceeds of an immediate or queued Upshift redemption. The caller supplies the shares.
    function _validate_UpshiftRedeemReceiver(bytes calldata callData) internal view {
        (, address receiver) = abi.decode(callData, (uint256, address));
        _requireAllowedReceiver(receiver);
    }

    /// Check the recipient of the queued Upshift withdrawal identified by the year, month and day in the call.
    function _validate_UpshiftClaimReceiver(bytes calldata callData) internal view {
        (,,, address receiver) = abi.decode(callData, (uint256, uint256, uint256, address));
        _requireAllowedReceiver(receiver);
    }

    /// Check the receiver because a new T3tris deposit request also claims any previously settled shares for that address.
    /// Only ordinary ERC-20 approvals are supported. Reject unsafe mode and extra Permit2 instructions.
    function _validate_T3trisRequestDeposit(bytes calldata callData) internal view {
        (address receiver, bool unsafe,, bytes memory permit2Data) =
            abi.decode(callData, (address, bool, uint256, bytes));
        _requireAllowedReceiver(receiver);
        require(!unsafe && permit2Data.length == 0, "T3tris unsafe");
    }

    /// Check the share owner, the recipient of the new T3tris redemption and the recipient of any previous settled claim.
    /// Reject unsafe mode even when all three addresses are authorised.
    function _validate_T3trisRequestRedeem(bytes calldata callData) internal view {
        (address receiver, address owner, address previousClaimReceiver, bool unsafe,) =
            abi.decode(callData, (address, address, address, bool, uint256));
        _requireAllowedReceiver(receiver);
        _requireAllowedOwner(owner);
        _requireAllowedReceiver(previousClaimReceiver);
        require(!unsafe, "T3tris unsafe");
    }

    /// Require an authorised share owner and payout receiver when claiming a T3tris redemption, and reject unsafe mode.
    function _validate_T3trisClaimRedeem(bytes calldata callData) internal view {
        (address owner, address receiver, bool unsafe) = abi.decode(callData, (address, address, bool));
        _requireAllowedOwner(owner);
        _requireAllowedReceiver(receiver);
        require(!unsafe, "T3tris unsafe");
    }

    /// Check the third argument of Umami’s deposit call, which selects the account receiving newly minted shares.
    function _validate_UmamiDeposit(bytes calldata callData) internal view {
        (,, address receiver) = abi.decode(callData, (uint256, uint256, address));
        require(IGuardChecks(address(this)).isAllowedReceiver(receiver), "Receiver not whitelisted");
    }

    /// Check the payout receiver and the share owner in Umami’s redemption call.
    /// An existing allowance can let the vault spend the named owner’s shares.
    function _validate_UmamiRedeem(bytes calldata callData) internal view {
        (,, address receiver, address owner) = abi.decode(callData, (uint256, uint256, address, address));
        _requireAllowedReceiver(receiver);
        _requireAllowedOwner(owner);
    }
}
