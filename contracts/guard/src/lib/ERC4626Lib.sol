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
    /// @notice Identify this linked validator to the guard before it dispatches a call.
    /// @return True when the deployed library executes this marker.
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

    // Gains/Ostium: validate makeWithdrawRequest(uint256,address owner).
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

    // ERC-4626/ERC-7540: validate the receiver/controller and share owner.
    //
    // In ERC-4626 the second argument is the receiver; in ERC-7540 requests
    // it is the controller. The owner determines the share balance from which
    // the vault may pull under an existing allowance. Restricting only the
    // second argument would permit an asset manager to target an unrelated
    // approved share owner.
    function _validate_ERC4626WithdrawOrRedeem(bytes calldata callData) internal view {
        (, address receiver, address owner) = abi.decode(callData, (uint256, address, address));
        _requireAllowedReceiver(receiver);
        _requireAllowedOwner(owner);
    }

    // ERC-4626: validate deposit(uint256 assets, address receiver)
    //
    // Token approval lets the vault pull the underlying. Checking the receiver
    // separately keeps the minted shares in an authorised account.
    function _validate_ERC4626Deposit(bytes calldata callData) internal view {
        (, address receiver) = abi.decode(callData, (uint256, address));
        _requireAllowedReceiver(receiver);
    }

    // Ember: redeemShares(uint256 shares, address receiver).
    //
    // Ember transfers the denomination assets to receiver later from an
    // operator processing transaction. Validating the receiver at request time
    // prevents an asset manager from redirecting that later payout.
    function _validate_EmberRedeemShares(bytes calldata callData) internal view {
        (, address receiver) = abi.decode(callData, (uint256, address));
        _requireAllowedReceiver(receiver);
    }

    // Plutus Hedge: validate redeem(uint256 requestId, address receiver).
    function _validate_PlutusRedeem(bytes calldata callData) internal view {
        (, address receiver) = abi.decode(callData, (uint256, address));
        _requireAllowedReceiver(receiver);
    }

    // ERC-7540: validate deposit(uint256 assets, address receiver, address controller)
    // and requestDeposit(uint256 assets, address controller, address owner).
    //
    // Both ABIs put the receiver or request controller after the amount.
    // The final address identifies the controller whose claim is consumed or
    // the owner supplying assets. Both addresses must belong to guarded custody.
    function _validate_ERC7540Deposit(bytes calldata callData) internal view {
        (, address receiver, address controllerOrOwner) = abi.decode(callData, (uint256, address, address));
        _requireAllowedReceiver(receiver);
        _requireAllowedOwner(controllerOrOwner);
    }

    // Validate a call whose only argument is a receiver: NaraUSD+
    // unstake(address receiver) and T3tris claimDeposit(address receiver).
    function _validate_SingleReceiver(bytes calldata callData) internal view {
        address receiver = abi.decode(callData, (address));
        _requireAllowedReceiver(receiver);
    }

    // Upshift: validate deposit(address asset,uint256 amount,address receiver).
    function _validate_UpshiftDeposit(bytes calldata callData) internal view {
        (address asset,, address receiver) = abi.decode(callData, (address, uint256, address));
        require(IGuardChecks(address(this)).isAllowedAsset(asset), "Token not allowed");
        _requireAllowedReceiver(receiver);
    }

    // Upshift: instantRedeem(uint256 shares,address receiver) and
    // requestRedeem(uint256 shares,address receiver).
    function _validate_UpshiftRedeemReceiver(bytes calldata callData) internal view {
        (, address receiver) = abi.decode(callData, (uint256, address));
        _requireAllowedReceiver(receiver);
    }

    // Upshift: claim(uint256 year,uint256 month,uint256 day,address receiver).
    function _validate_UpshiftClaimReceiver(bytes calldata callData) internal view {
        (,,, address receiver) = abi.decode(callData, (uint256, uint256, uint256, address));
        _requireAllowedReceiver(receiver);
    }

    // T3tris: validate requestDeposit(address receiver,bool unsafe,uint256 assets,bytes permit2Data).
    //
    // A new request first claims any settled deposit shares to receiver, so
    // the receiver also controls that auto-claim. Only the plain ERC-20
    // allowance path is admitted: unsafe mode and Permit2 payloads are
    // rejected because their semantics are not published.
    function _validate_T3trisRequestDeposit(bytes calldata callData) internal view {
        (address receiver, bool unsafe,, bytes memory permit2Data) =
            abi.decode(callData, (address, bool, uint256, bytes));
        _requireAllowedReceiver(receiver);
        require(!unsafe && permit2Data.length == 0, "T3tris unsafe");
    }

    // T3tris: validate requestRedeem(address receiver,address owner,address previousClaimReceiver,bool unsafe,uint256 shares).
    //
    // owner is the share account the vault pulls from; previousClaimReceiver
    // receives any settled redemption that the new request claims first.
    function _validate_T3trisRequestRedeem(bytes calldata callData) internal view {
        (address receiver, address owner, address previousClaimReceiver, bool unsafe,) =
            abi.decode(callData, (address, address, address, bool, uint256));
        _requireAllowedReceiver(receiver);
        _requireAllowedOwner(owner);
        _requireAllowedReceiver(previousClaimReceiver);
        require(!unsafe, "T3tris unsafe");
    }

    // T3tris: validate claimRedeem(address owner,address receiver,bool unsafe).
    function _validate_T3trisClaimRedeem(bytes calldata callData) internal view {
        (address owner, address receiver, bool unsafe) = abi.decode(callData, (address, address, bool));
        _requireAllowedOwner(owner);
        _requireAllowedReceiver(receiver);
        require(!unsafe, "T3tris unsafe");
    }

    // Umami non-standard ERC-4626 deposit
    function _validate_UmamiDeposit(bytes calldata callData) internal view {
        (,, address receiver) = abi.decode(callData, (uint256, uint256, address));
        require(IGuardChecks(address(this)).isAllowedReceiver(receiver), "Receiver not whitelisted");
    }

    // Umami non-standard ERC-4626 redeem. The final owner argument controls
    // which account's shares the vault may transfer under an allowance.
    function _validate_UmamiRedeem(bytes calldata callData) internal view {
        (,, address receiver, address owner) = abi.decode(callData, (uint256, uint256, address, address));
        _requireAllowedReceiver(receiver);
        _requireAllowedOwner(owner);
    }
}
