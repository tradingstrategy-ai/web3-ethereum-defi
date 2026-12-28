// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;

import "forge-std/Test.sol";

import "../src/GuardV0.sol";
import "../src/SimpleVaultV0.sol";
import "../src/testing/Mock.sol";

/// Foundry's reason-bearing skip overload is absent from the pinned forge-std interface.
interface VmSkipWithReason {
    function skip(bool skipTest, string calldata reason) external;
}

contract GuardVaultProtocolTest is Test {
    address internal constant ASSET_MANAGER = address(0xA55E7);
    address internal constant OUTSIDER = address(0xBAD);
    uint256 internal constant AMOUNT = 100e6;

    bytes32 internal constant WITHDRAW_EVENT = keccak256("Withdraw(address,address,address,uint256,uint256)");
    bytes32 internal constant TRANSFER_EVENT = keccak256("Transfer(address,address,uint256)");
    bytes32 internal constant DEPOSIT_EVENT = keccak256("Deposit(address,address,uint256,uint256)");
    bytes32 internal constant ERC7540_DEPOSIT_REQUEST_EVENT =
        keccak256("DepositRequest(address,address,uint256,address,uint256)");
    bytes32 internal constant ERC7540_DEPOSIT_CLAIMABLE_EVENT =
        keccak256("DepositClaimable(uint256,address,uint256,uint256)");
    bytes32 internal constant ERC7540_REDEEM_REQUEST_EVENT =
        keccak256("RedeemRequest(address,address,uint256,address,uint256)");
    bytes32 internal constant PLUTUS_REDEEM_REQUESTED_EVENT =
        keccak256("RedeemRequested(address,address,uint256,address,uint256)");
    bytes32 internal constant PLUTUS_REDEEM_FULFILLED_EVENT =
        keccak256("RedeemFulfilled(uint256,address,uint256,uint256)");
    bytes32 internal constant ERC7540_REDEEM_CLAIMABLE_EVENT =
        keccak256("RedeemClaimable(address,uint256,uint256,uint256)");
    bytes32 internal constant EMBER_REDEEM_REQUESTED_EVENT =
        keccak256("RequestRedeemed(address,address,address,uint256,uint256,uint256,uint256,uint256)");
    bytes32 internal constant EMBER_REQUEST_PROCESSED_EVENT = keccak256(
        "RequestProcessed(address,address,address,uint256,uint256,uint256,uint256,bool,bool,uint256,uint256,uint256,uint256)"
    );
    bytes32 internal constant GAINS_WITHDRAW_REQUESTED_EVENT =
        keccak256("WithdrawRequested(address,address,uint256,uint256,uint256)");
    bytes32 internal constant GAINS_EPOCH_ADVANCED_EVENT = keccak256("EpochAdvanced(uint16,uint16)");
    bytes32 internal constant OSTIUM_WITHDRAW_CLAIMED_EVENT = keccak256("WithdrawClaimedV2(address,uint32,uint256)");
    bytes32 internal constant OSTIUM_SETTLEMENT_EVENT =
        keccak256("AsyncDepositWithdrawExecuted(uint32,int256,uint256,uint256,uint256)");
    bytes32 internal constant UPSHIFT_WITHDRAWAL_REQUESTED_EVENT =
        keccak256("WithdrawalRequested(uint256,address,address)");
    bytes32 internal constant UPSHIFT_WITHDRAWAL_PROCESSED_EVENT = keccak256("WithdrawalProcessed(uint256,address)");

    GuardMockERC20 internal asset;
    SimpleVaultV0 internal simpleVault;
    GuardV0 internal guard;

    /// Deploy a test token and a SimpleVault with separate owner and asset-manager accounts so tests exercise the guard.
    function setUp() public {
        asset = new GuardMockERC20("Mock USD", "mUSD", 6);
        simpleVault = new SimpleVaultV0(ASSET_MANAGER);
        simpleVault.initialiseOwnership(address(this));
        guard = simpleVault.guard();
    }

    /// Send a call through SimpleVault as the asset manager so the owner’s governance exemption cannot bypass validation.
    function _call(address target, bytes memory callData) internal {
        vm.prank(ASSET_MANAGER);
        simpleVault.performCall(target, callData);
    }

    /// Have the asset manager approve the test token through the vault, using the same guard as the subsequent deposit.
    function _approve(address spender, uint256 amount) internal {
        _call(address(asset), abi.encodeCall(GuardMockERC20.approve, (spender, amount)));
    }

    /// Find a log from the expected contract with the given event signature. Fail the test if the operation emitted no such event.
    function _findEvent(Vm.Log[] memory logs, address emitter, bytes32 eventSignature)
        internal
        pure
        returns (Vm.Log memory found)
    {
        for (uint256 i; i < logs.length; ++i) {
            Vm.Log memory log = logs[i];
            if (log.emitter == emitter && log.topics.length != 0 && log.topics[0] == eventSignature) {
                return log;
            }
        }
        revert("Expected event not emitted");
    }

    /// Check the underlying assets and shares reported by the vault’s withdrawal event.
    function _assertWithdrawEvent(Vm.Log[] memory logs, address vault, uint256 expectedAssets, uint256 expectedShares)
        internal
    {
        Vm.Log memory withdrawLog = _findEvent(logs, vault, WITHDRAW_EVENT);
        (uint256 assets, uint256 shares) = abi.decode(withdrawLog.data, (uint256, uint256));
        assertEq(assets, expectedAssets, "Withdraw event assets");
        assertEq(shares, expectedShares, "Withdraw event shares");
    }

    /// Check the underlying assets and newly minted shares reported by the vault’s deposit event.
    function _assertDepositEvent(Vm.Log[] memory logs, address vault, uint256 expectedAssets, uint256 expectedShares)
        internal
    {
        Vm.Log memory depositLog = _findEvent(logs, vault, DEPOSIT_EVENT);
        (uint256 assets, uint256 shares) = abi.decode(depositLog.data, (uint256, uint256));
        assertEq(assets, expectedAssets, "Deposit event assets");
        assertEq(shares, expectedShares, "Deposit event shares");
    }

    /// Check the sender, recipient and amount of the underlying token transfer in the recorded logs.
    function _assertAssetTransfer(
        Vm.Log[] memory logs,
        address expectedSender,
        address expectedReceiver,
        uint256 expectedAmount
    ) internal {
        Vm.Log memory transferLog = _findEvent(logs, address(asset), TRANSFER_EVENT);
        assertEq(address(uint160(uint256(transferLog.topics[1]))), expectedSender, "Asset transfer sender");
        assertEq(address(uint160(uint256(transferLog.topics[2]))), expectedReceiver, "Asset transfer receiver");
        assertEq(abi.decode(transferLog.data, (uint256)), expectedAmount, "Asset transfer amount");
    }

    /// Compare grouped and individual registration with the original list of 24 vault functions and an arbitrary four-byte selector.
    function testFuzzGroupedVaultMatchesPinnedLegacyPolicy(bytes4 candidate) public {
        // Pin the pre-group ABI independently so changing production constants cannot change the expected policy.
        // These signatures come from whitelistERC4626 at 1b077c1be.
        bytes4[24] memory legacySelectors = [
            bytes4(keccak256("deposit(uint256,address)")),
            bytes4(keccak256("withdraw(uint256,address,address)")),
            bytes4(keccak256("redeem(uint256,address,address)")),
            bytes4(keccak256("redeemShares(uint256,address)")),
            bytes4(keccak256("redeem(uint256,address)")),
            bytes4(keccak256("cancelRedeemRequest(uint256)")),
            bytes4(keccak256("deposit(uint256,uint256,address)")),
            bytes4(keccak256("redeem(uint256,uint256,address,address)")),
            bytes4(keccak256("deposit(uint256,address,address)")),
            bytes4(keccak256("requestRedeem(uint256,address,address)")),
            bytes4(keccak256("requestWithdraw(uint256,address,address)")),
            bytes4(keccak256("requestDeposit(uint256,address,address)")),
            bytes4(keccak256("syncDeposit(uint256,address,address)")),
            bytes4(keccak256("makeWithdrawRequest(uint256,address)")),
            bytes4(keccak256("requestDeposit(uint256)")),
            bytes4(keccak256("claimDeposit(uint32)")),
            bytes4(keccak256("cancelRequestDeposit(uint32,uint256)")),
            bytes4(keccak256("reclaimDeposit(uint32)")),
            bytes4(keccak256("requestWithdraw(uint256)")),
            bytes4(keccak256("claimWithdraw(uint32)")),
            bytes4(keccak256("cancelRequestWithdraw(uint32,uint256)")),
            bytes4(keccak256("reclaimWithdraw(uint32)")),
            bytes4(keccak256("cooldownShares(uint256)")),
            bytes4(keccak256("unstake(address)"))
        ];
        address vault = address(new MockERC4626Vault(asset));
        uint256 initialCount = guard.callSiteCount();
        guard.whitelistERC4626Group(vault, "grouped");
        uint256 groupedCount = guard.callSiteCount() - initialCount;
        assertEq(groupedCount, 28, "24 vault selectors plus two selectors on each token");

        address legacyVault = address(new MockERC4626Vault(asset));
        initialCount = guard.callSiteCount();
        guard.whitelistERC4626(legacyVault, "legacy");
        assertEq(guard.callSiteCount() - initialCount, groupedCount);
        assertFalse(guard.isGenericVaultMember(legacyVault));

        // Token registration grants both of these explicitly on the share token.
        bool expected = candidate == bytes4(keccak256("transfer(address,uint256)"))
            || candidate == bytes4(keccak256("approve(address,uint256)"));
        for (uint256 i; i < legacySelectors.length; ++i) {
            bytes4 selector = legacySelectors[i];
            for (uint256 j; j < i; ++j) {
                assertTrue(selector != legacySelectors[j], "Legacy selector repeated");
            }
            assertTrue(guard.isAllowedCallSite(vault, selector));
            assertTrue(guard.allowedCallSites(legacyVault, selector));
            expected = expected || candidate == selector;
        }
        assertEq(guard.allowedCallSites(vault, candidate), expected);
        assertEq(guard.isAllowedCallSite(legacyVault, candidate), expected);
        assertFalse(guard.isAllowedCallSite(OUTSIDER, candidate));
    }

    /// Remove the validator’s code and call an otherwise approved function. Validation must revert before the call reaches its target.
    function _assertMissingValidator(address validator, bytes4 selector) internal {
        guard.allowCallSite(address(asset), selector, "exercise dispatcher");
        vm.etch(validator, hex"");
        vm.expectRevert();
        guard.validateCall(ASSET_MANAGER, address(asset), abi.encodeWithSelector(selector));
    }

    /// Check that missing validators reject calls and that a linked vault validator rejects unsupported functions.
    function testMissingValidatorsAndUnknownVaultSelectorsRevert() public {
        bytes4 unknown = bytes4(keccak256("unsupported()"));
        guard.allowCallSite(address(asset), unknown, "exercise fallback");
        vm.expectRevert(bytes("Unknown function selector"));
        guard.validateCall(ASSET_MANAGER, address(asset), abi.encodeWithSelector(unknown));

        _assertMissingValidator(address(UniswapLib), SEL_EXACT_INPUT);
        _assertMissingValidator(address(LagoonLib), SEL_SETTLE_DEPOSIT);
        _assertMissingValidator(address(MorphoLib), IMorphoRecoveryVault.forceDeallocate.selector);
        _assertMissingValidator(address(GmxLib), SEL_GMX_MULTICALL);
        _assertMissingValidator(address(HypercoreVaultLib), SEL_SEND_RAW_ACTION);
        _assertMissingValidator(address(LighterLib), SEL_LIGHTER_DEPOSIT);
        vm.mockCall(address(ERC4626Lib), abi.encodeWithSelector(ERC4626Lib.isDeployed.selector), abi.encode(false));
        vm.expectRevert(bytes("ERC4626Lib not linked"));
        guard.validateCall(ASSET_MANAGER, address(asset), abi.encodeWithSelector(unknown));
        vm.clearMockedCalls();
        _assertMissingValidator(address(ERC4626Lib), SEL_DEPOSIT);
        assertFalse(guard.supportsGenericVaultGroup());
        assertFalse(guard.supportsMorphoV2Recovery());
    }

    /// Verify that removing vault membership revokes inherited redemption permission and preserves an individually approved deposit.
    function testGroupedVaultPermissionsAndRevocation() public {
        address vault = address(new MockERC4626Vault(asset));
        guard.allowCallSite(vault, SEL_DEPOSIT, "explicit deposit");
        guard.whitelistERC4626Group(vault, "grouped vault");
        assertTrue(guard.isGenericVaultMember(vault));
        assertTrue(guard.explicitCallSites(vault, SEL_DEPOSIT));
        assertFalse(guard.explicitCallSites(vault, SEL_REDEEM));
        assertTrue(guard.allowedCallSites(vault, SEL_REDEEM));
        assertFalse(guard.allowedCallSites(vault, SEL_SETTLE_DEPOSIT));
        assertFalse(guard.isGenericVaultMember(address(asset)));

        vm.expectRevert(GuardV0Base.RemoveGenericVaultMembershipFirst.selector);
        guard.removeCallSite(vault, SEL_DEPOSIT, "still inherited");
        guard.removeAsset(vault, "remove only asset");
        guard.removeApprovalDestination(vault, "remove only spender");
        assertTrue(guard.isGenericVaultMember(vault));
        assertFalse(guard.allowedAssets(vault));
        assertFalse(guard.allowedApprovalDestinations(vault));

        guard.whitelistERC4626Group(vault, "restore ancillary permissions");
        guard.removeVaultGroup(vault);
        assertFalse(guard.allowedCallSites(vault, SEL_REDEEM));
        assertTrue(guard.allowedCallSites(vault, SEL_DEPOSIT));
        assertTrue(guard.allowedAssets(vault));
        assertTrue(guard.allowedApprovalDestinations(vault));
        assertTrue(guard.allowedTargets(vault));
    }

    /// Verify that Lagoon checks the share receiver on a synchronous deposit and accepts a zero referral address.
    function testLagoonSyncDepositValidatesReceiverNotReferral() public {
        MockERC4626Vault vault = new MockERC4626Vault(asset);
        guard.whitelistERC4626(address(vault), "Lagoon sync deposit");
        // The third argument is a referral, so zero is valid.
        guard.validateCall(
            ASSET_MANAGER, address(vault),
            abi.encodeWithSignature("syncDeposit(uint256,address,address)", AMOUNT, address(simpleVault), address(0))
        );
        // The share receiver must remain in guarded custody.
        vm.expectRevert(bytes("Receiver not whitelisted"));
        guard.validateCall(
            ASSET_MANAGER, address(vault),
            abi.encodeWithSignature("syncDeposit(uint256,address,address)", AMOUNT, OUTSIDER, address(0))
        );
    }

    /// Follow an asynchronous vault request through settlement and claim with the custody vault controlling the request.
    function testERC7540AcceptsSelfControlledRequestAndClaim() public {
        MockERC7540Vault vault = new MockERC7540Vault(asset);
        guard.whitelistERC4626(address(vault), "ERC-7540 test vault");
        asset.mint(address(simpleVault), AMOUNT);
        _approve(address(vault), AMOUNT);

        vm.recordLogs();
        _call(
            address(vault),
            abi.encodeCall(MockERC7540Vault.requestDeposit, (AMOUNT, address(simpleVault), address(simpleVault)))
        );
        Vm.Log memory depositRequestLog =
            _findEvent(vm.getRecordedLogs(), address(vault), ERC7540_DEPOSIT_REQUEST_EVENT);
        assertEq(depositRequestLog.topics[3], bytes32(uint256(1)), "ERC-7540 deposit request id");
        (address depositSender, uint256 requestedAssets) = abi.decode(depositRequestLog.data, (address, uint256));
        assertEq(depositSender, address(simpleVault), "ERC-7540 deposit request sender");
        assertEq(requestedAssets, AMOUNT, "ERC-7540 deposit request assets");
        assertEq(vault.lastReceiver(), address(simpleVault));
        assertEq(vault.lastOwner(), address(simpleVault));
        assertEq(vault.pendingDepositRequest(1, address(simpleVault)), AMOUNT, "ERC-7540 deposit remains pending");

        vm.recordLogs();
        vault.fulfillDepositRequest(1);
        Vm.Log memory depositClaimableLog =
            _findEvent(vm.getRecordedLogs(), address(vault), ERC7540_DEPOSIT_CLAIMABLE_EVENT);
        (uint256 claimableDepositAssets, uint256 claimableDepositShares) =
            abi.decode(depositClaimableLog.data, (uint256, uint256));
        assertEq(claimableDepositAssets, AMOUNT, "ERC-7540 deposit settlement assets");
        assertEq(claimableDepositShares, AMOUNT, "ERC-7540 deposit settlement shares");
        assertEq(vault.claimableDepositRequest(1, address(simpleVault)), AMOUNT, "ERC-7540 deposit is claimable");

        vm.recordLogs();
        _call(
            address(vault),
            abi.encodeCall(MockERC7540Vault.deposit, (AMOUNT, address(simpleVault), address(simpleVault)))
        );
        _assertDepositEvent(vm.getRecordedLogs(), address(vault), AMOUNT, AMOUNT);
        assertEq(vault.balanceOf(address(simpleVault)), AMOUNT);
        assertEq(vault.claimableDepositRequest(1, address(simpleVault)), 0, "ERC-7540 deposit was consumed");

        vm.recordLogs();
        _call(
            address(vault),
            abi.encodeCall(MockERC7540Vault.requestRedeem, (AMOUNT, address(simpleVault), address(simpleVault)))
        );
        Vm.Log memory redeemRequestLog = _findEvent(vm.getRecordedLogs(), address(vault), ERC7540_REDEEM_REQUEST_EVENT);
        assertEq(redeemRequestLog.topics[3], bytes32(uint256(2)), "ERC-7540 redeem request id");
        (address redeemSender, uint256 requestedShares) = abi.decode(redeemRequestLog.data, (address, uint256));
        assertEq(redeemSender, address(simpleVault), "ERC-7540 redeem request sender");
        assertEq(requestedShares, AMOUNT, "ERC-7540 redeem request shares");
        assertEq(vault.claimableRedeemShares(address(simpleVault)), 0, "ERC-7540 request remains pending");
        assertEq(vault.pendingRedeemRequest(2, address(simpleVault)), AMOUNT, "ERC-7540 redeem remains pending");

        vm.recordLogs();
        vault.fulfillRedeemRequest(2);
        Vm.Log memory claimableLog = _findEvent(vm.getRecordedLogs(), address(vault), ERC7540_REDEEM_CLAIMABLE_EVENT);
        assertEq(
            address(uint160(uint256(claimableLog.topics[1]))), address(simpleVault), "ERC-7540 settlement controller"
        );
        assertEq(claimableLog.topics[2], bytes32(uint256(2)), "ERC-7540 settlement request id");
        (uint256 claimableAssets, uint256 claimableShares) = abi.decode(claimableLog.data, (uint256, uint256));
        assertEq(claimableAssets, AMOUNT, "ERC-7540 settlement assets");
        assertEq(claimableShares, AMOUNT, "ERC-7540 settlement shares");
        assertEq(vault.claimableRedeemShares(address(simpleVault)), AMOUNT, "ERC-7540 claimable shares");
        assertEq(vault.claimableRedeemRequest(2, address(simpleVault)), AMOUNT, "ERC-7540 redeem is claimable");

        vm.recordLogs();
        _call(
            address(vault),
            abi.encodeCall(MockERC7540Vault.redeem, (AMOUNT, address(simpleVault), address(simpleVault)))
        );
        Vm.Log[] memory redeemClaimLogs = vm.getRecordedLogs();
        _assertWithdrawEvent(redeemClaimLogs, address(vault), AMOUNT, AMOUNT);
        _assertAssetTransfer(redeemClaimLogs, address(vault), address(simpleVault), AMOUNT);
        assertEq(asset.balanceOf(address(simpleVault)), AMOUNT, "ERC-7540 redeemed assets");
        assertEq(vault.claimableRedeemRequest(2, address(simpleVault)), 0, "ERC-7540 redeem was consumed");
    }

    /// Reject asynchronous vault calls that name an unauthorised controller or spend another account’s shares.
    function testERC7540RejectsUnapprovedControllerAndOwner() public {
        MockERC7540Vault vault = new MockERC7540Vault(asset);
        guard.whitelistERC4626(address(vault), "ERC-7540 test vault");

        vm.expectRevert(bytes("Receiver not whitelisted"));
        _call(address(vault), abi.encodeCall(MockERC7540Vault.requestRedeem, (AMOUNT, OUTSIDER, address(simpleVault))));

        vm.expectRevert(bytes("Owner not whitelisted"));
        _call(address(vault), abi.encodeCall(MockERC7540Vault.requestRedeem, (AMOUNT, address(simpleVault), OUTSIDER)));

        vm.expectRevert(bytes("Owner not whitelisted"));
        _call(address(vault), abi.encodeCall(MockERC7540Vault.requestDeposit, (AMOUNT, address(simpleVault), OUTSIDER)));

        vm.expectRevert(bytes("Receiver not whitelisted"));
        _call(address(vault), abi.encodeCall(MockERC7540Vault.requestDeposit, (AMOUNT, OUTSIDER, address(simpleVault))));

        vm.expectRevert(bytes("Receiver not whitelisted"));
        _call(address(vault), abi.encodeCall(MockERC7540Vault.deposit, (AMOUNT, OUTSIDER, address(simpleVault))));

        vm.expectRevert(bytes("Owner not whitelisted"));
        _call(address(vault), abi.encodeCall(MockERC7540Vault.deposit, (AMOUNT, address(simpleVault), OUTSIDER)));

        vm.expectRevert(bytes("Receiver not whitelisted"));
        _call(address(vault), abi.encodeCall(MockERC7540Vault.redeem, (AMOUNT, OUTSIDER, address(simpleVault))));

        vm.expectRevert(bytes("Owner not whitelisted"));
        _call(address(vault), abi.encodeCall(MockERC7540Vault.redeem, (AMOUNT, address(simpleVault), OUTSIDER)));
    }

    /// Reject a Circle transfer that would give a single address exclusive permission to complete the transfer on the destination chain.
    function testCCTPRejectsExclusiveDestinationCaller() public {
        address tokenMessenger = address(0xCC71);
        uint32 destinationDomain = 6;

        guard.whitelistCCTP(tokenMessenger, "CCTP test messenger");
        guard.whitelistCCTPDestination(destinationDomain, "CCTP test destination");
        guard.whitelistToken(address(asset), "CCTP test asset");
        guard.allowReceiver(address(simpleVault), "CCTP test mint recipient");

        // The permissionless delivery form remains valid: the allowlisted Safe
        // is still the destination mint recipient.
        _call(
            tokenMessenger,
            abi.encodeWithSelector(
                bytes4(0x8e0250ee),
                AMOUNT,
                destinationDomain,
                bytes32(uint256(uint160(address(simpleVault)))),
                address(asset),
                bytes32(0),
                0,
                uint32(2000)
            )
        );

        // A non-zero destinationCaller would give OUTSIDER exclusive permission
        // to finalise receiveMessage() after the Safe has burned its USDC.
        bytes memory exclusiveCallerCallData = abi.encodeWithSelector(
            bytes4(0x8e0250ee),
            AMOUNT,
            destinationDomain,
            bytes32(uint256(uint160(address(simpleVault)))),
            address(asset),
            bytes32(uint256(uint160(OUTSIDER))),
            0,
            uint32(2000)
        );

        vm.expectRevert(bytes("CCTP destination caller must be zero"));
        _call(tokenMessenger, exclusiveCallerCallData);
    }

    /// Exercise cSigma’s standard vault calls through the guard and check the mock’s pending withdrawal behaviour.
    function testCsigmaMockPreservesTheGuardedStandardERC4626Flow() public {
        MockCsigmaV2Pool vault = new MockCsigmaV2Pool(asset);
        guard.whitelistERC4626(address(vault), "cSigma test vault");
        asset.mint(address(simpleVault), AMOUNT);
        _approve(address(vault), AMOUNT);
        _call(address(vault), abi.encodeCall(MockERC4626Vault.deposit, (AMOUNT, address(simpleVault))));

        vm.recordLogs();
        _call(
            address(vault),
            abi.encodeCall(MockERC4626Vault.redeem, (AMOUNT, address(simpleVault), address(simpleVault)))
        );
        _assertWithdrawEvent(vm.getRecordedLogs(), address(vault), AMOUNT, AMOUNT);
        assertEq(asset.balanceOf(address(simpleVault)), AMOUNT);

        vault.setWithdrawalPending(true);
        vm.expectRevert(MockCsigmaV2Pool.WithdrawalPending.selector);
        _call(address(vault), abi.encodeCall(MockERC4626Vault.redeem, (1, address(simpleVault), address(simpleVault))));
    }

    /// Check the receiver of a Plutus redemption claim and the amount paid after the mock fulfils the request.
    function testPlutusAsyncClaimUsesTheGuardedReceiverAndTransfersTheFulfilledAmount() public {
        MockPlutusVault vault = new MockPlutusVault(asset);
        guard.whitelistERC4626(address(vault), "Plutus test vault");
        asset.mint(address(simpleVault), AMOUNT);
        _approve(address(vault), AMOUNT);
        _call(address(vault), abi.encodeCall(MockERC4626Vault.deposit, (AMOUNT, address(simpleVault))));

        vm.recordLogs();
        _call(
            address(vault),
            abi.encodeCall(MockPlutusVault.requestRedeem, (AMOUNT, address(simpleVault), address(simpleVault)))
        );
        Vm.Log memory requestLog = _findEvent(vm.getRecordedLogs(), address(vault), PLUTUS_REDEEM_REQUESTED_EVENT);
        (address sender, uint256 requestedShares) = abi.decode(requestLog.data, (address, uint256));
        assertEq(sender, address(simpleVault), "RedeemRequested sender");
        assertEq(requestedShares, AMOUNT, "RedeemRequested shares");

        vm.recordLogs();
        vault.fulfillRedeem(1);
        Vm.Log memory fulfilmentLog = _findEvent(vm.getRecordedLogs(), address(vault), PLUTUS_REDEEM_FULFILLED_EVENT);
        (uint256 fulfilledShares, uint256 fulfilledAssets) = abi.decode(fulfilmentLog.data, (uint256, uint256));
        assertEq(fulfilledShares, AMOUNT, "Plutus fulfilled shares");
        assertEq(fulfilledAssets, AMOUNT, "Plutus fulfilled assets");

        vm.expectRevert(bytes("Receiver not whitelisted"));
        _call(address(vault), abi.encodeCall(MockPlutusVault.redeem, (1, OUTSIDER)));

        vm.recordLogs();
        _call(address(vault), abi.encodeCall(MockPlutusVault.redeem, (1, address(simpleVault))));
        _assertWithdrawEvent(vm.getRecordedLogs(), address(vault), AMOUNT, AMOUNT);
        assertEq(asset.balanceOf(address(simpleVault)), AMOUNT, "Plutus redeemed assets");
    }

    /// Check who can receive an Ember redemption and whose shares a Gains withdrawal request can use.
    function testEmberRequestAndGainsClaimUseTheirGuardedRedemptionSurfaces() public {
        MockEmberVault ember = new MockEmberVault(asset);
        guard.whitelistERC4626(address(ember), "Ember test vault");
        asset.mint(address(simpleVault), AMOUNT * 2);
        _approve(address(ember), AMOUNT);
        _call(address(ember), abi.encodeCall(MockERC4626Vault.deposit, (AMOUNT, address(simpleVault))));

        vm.recordLogs();
        _call(address(ember), abi.encodeCall(MockEmberVault.redeemShares, (AMOUNT, address(simpleVault))));
        Vm.Log memory emberRequest = _findEvent(vm.getRecordedLogs(), address(ember), EMBER_REDEEM_REQUESTED_EVENT);
        (uint256 requestedShares,,,,) = abi.decode(emberRequest.data, (uint256, uint256, uint256, uint256, uint256));
        assertEq(requestedShares, AMOUNT, "Ember requested shares");
        assertEq(ember.balanceOf(address(ember)), AMOUNT, "Ember escrowed shares");
        assertEq(asset.balanceOf(address(simpleVault)), AMOUNT, "Ember request does not pay assets");

        vm.expectRevert(bytes("Receiver not whitelisted"));
        _call(address(ember), abi.encodeCall(MockEmberVault.redeemShares, (1, OUTSIDER)));

        // Ember's manager does not emit an operator settlement call. The mock
        // settles separately to prove the queued request's eventual accounting.
        vm.recordLogs();
        ember.processWithdrawalRequests(1);
        Vm.Log memory emberProcessed = _findEvent(vm.getRecordedLogs(), address(ember), EMBER_REQUEST_PROCESSED_EVENT);
        (uint256 processedShares, uint256 redeemedAssets,,,,,,,,) = abi.decode(
            emberProcessed.data, (uint256, uint256, uint256, uint256, bool, bool, uint256, uint256, uint256, uint256)
        );
        assertEq(processedShares, AMOUNT, "Ember processed shares");
        assertEq(redeemedAssets, AMOUNT, "Ember processed assets");
        assertEq(ember.totalSupply(), 0, "Ember processed share burn");
        assertEq(asset.balanceOf(address(simpleVault)), AMOUNT * 2, "Ember redeemed assets");

        MockGainsV1Vault gains = new MockGainsV1Vault(asset);
        guard.whitelistERC4626(address(gains), "Gains test vault");
        _approve(address(gains), AMOUNT);
        _call(address(gains), abi.encodeCall(MockERC4626Vault.deposit, (AMOUNT, address(simpleVault))));

        vm.expectRevert(bytes("Owner not whitelisted"));
        _call(address(gains), abi.encodeCall(MockGainsV1Vault.makeWithdrawRequest, (1, OUTSIDER)));

        vm.recordLogs();
        _call(address(gains), abi.encodeCall(MockGainsV1Vault.makeWithdrawRequest, (AMOUNT, address(simpleVault))));
        Vm.Log memory gainsRequest = _findEvent(vm.getRecordedLogs(), address(gains), GAINS_WITHDRAW_REQUESTED_EVENT);
        (uint256 requestedGainsShares, uint256 currentEpoch) = abi.decode(gainsRequest.data, (uint256, uint256));
        assertEq(requestedGainsShares, AMOUNT, "Gains requested shares");
        assertEq(currentEpoch, 0, "Gains request epoch");
        assertEq(gains.pendingWithdrawalShares(address(simpleVault)), AMOUNT);

        vm.recordLogs();
        gains.forceNewEpoch();
        _findEvent(vm.getRecordedLogs(), address(gains), GAINS_EPOCH_ADVANCED_EVENT);
        assertEq(gains.currentEpoch(), 1, "Gains settlement epoch");

        vm.recordLogs();
        _call(
            address(gains),
            abi.encodeCall(MockERC4626Vault.redeem, (AMOUNT, address(simpleVault), address(simpleVault)))
        );
        _assertWithdrawEvent(vm.getRecordedLogs(), address(gains), AMOUNT, AMOUNT);
        assertEq(asset.balanceOf(address(simpleVault)), AMOUNT * 2, "Gains redeemed assets");
    }

    /// Exercise the approved Ostium request, cancellation and claim functions against the registered mock vault.
    function testOstiumAsyncSelectorsReachTheConfiguredTarget() public {
        VmSkipWithReason(address(vm)).skip(true, "Ostium no longer supported");

        MockOstiumV15Vault vault = new MockOstiumV15Vault(asset);
        guard.whitelistERC4626(address(vault), "Ostium test vault");
        asset.mint(address(simpleVault), AMOUNT);
        _approve(address(vault), AMOUNT);

        _call(address(vault), abi.encodeCall(MockOstiumV15Vault.requestDeposit, (AMOUNT)));

        vm.recordLogs();
        vault.tryNewSettlement();
        Vm.Log memory depositSettlementLog = _findEvent(vm.getRecordedLogs(), address(vault), OSTIUM_SETTLEMENT_EVENT);
        (, uint256 settledDepositAssets, uint256 settledDepositShares,) =
            abi.decode(depositSettlementLog.data, (int256, uint256, uint256, uint256));
        assertEq(settledDepositAssets, AMOUNT, "Ostium settled deposit assets");
        assertEq(settledDepositShares, 0, "Ostium settled withdrawal shares");

        _call(address(vault), abi.encodeCall(MockOstiumV15Vault.claimDeposit, (uint32(1))));
        assertEq(vault.balanceOf(address(simpleVault)), AMOUNT);
        _call(address(vault), abi.encodeCall(MockOstiumV15Vault.requestWithdraw, (AMOUNT)));

        vm.recordLogs();
        vault.tryNewSettlement();
        Vm.Log memory withdrawalSettlementLog =
            _findEvent(vm.getRecordedLogs(), address(vault), OSTIUM_SETTLEMENT_EVENT);
        (, uint256 settledAssets, uint256 settledShares,) =
            abi.decode(withdrawalSettlementLog.data, (int256, uint256, uint256, uint256));
        assertEq(settledAssets, 0, "Ostium settlement has no deposit assets");
        assertEq(settledShares, AMOUNT, "Ostium settled withdrawal shares");

        vm.recordLogs();
        _call(address(vault), abi.encodeCall(MockOstiumV15Vault.claimWithdraw, (uint32(2))));
        Vm.Log memory claimLog = _findEvent(vm.getRecordedLogs(), address(vault), OSTIUM_WITHDRAW_CLAIMED_EVENT);
        uint256 redeemedAssets = abi.decode(claimLog.data, (uint256));
        assertEq(redeemedAssets, AMOUNT, "Ostium claim assets");
        assertEq(asset.balanceOf(address(simpleVault)), AMOUNT);
    }

    /// Exercise a Nara cooldown and confirm the manager can unstake only to an authorised receiver.
    function testNaraCooldownAndUnstakeValidateThePayoutReceiver() public {
        MockNaraVault vault = new MockNaraVault(asset);
        guard.whitelistERC4626(address(vault), "Nara test vault");
        asset.mint(address(simpleVault), AMOUNT);
        _approve(address(vault), AMOUNT);
        _call(address(vault), abi.encodeCall(MockERC4626Vault.deposit, (AMOUNT, address(simpleVault))));
        _call(address(vault), abi.encodeCall(MockNaraVault.cooldownShares, (AMOUNT)));

        vm.expectRevert(bytes("Receiver not whitelisted"));
        _call(address(vault), abi.encodeCall(MockNaraVault.unstake, (OUTSIDER)));

        vm.warp(block.timestamp + vault.COOLDOWN_DURATION());
        vm.recordLogs();
        _call(address(vault), abi.encodeCall(MockNaraVault.unstake, (address(simpleVault))));
        Vm.Log memory transferLog = _findEvent(vm.getRecordedLogs(), address(asset), TRANSFER_EVENT);
        uint256 redeemedAssets = abi.decode(transferLog.data, (uint256));
        assertEq(redeemedAssets, AMOUNT, "Nara unstake transfer amount");
        assertEq(asset.balanceOf(address(simpleVault)), AMOUNT);
    }

    /// Check that an Upshift deposit accepts only an approved input token and an authorised share receiver.
    function testUpshiftDepositChecksAssetAndReceiver() public {
        MockUpshiftVault vault = new MockUpshiftVault(asset);
        guard.whitelistUpshift(address(vault), address(asset), "Upshift test vault");
        asset.mint(address(simpleVault), AMOUNT);
        _approve(address(vault), AMOUNT);

        _call(address(vault), abi.encodeCall(MockUpshiftVault.deposit, (address(asset), AMOUNT, address(simpleVault))));
        assertEq(vault.lastAsset(), address(asset));
        assertEq(vault.lastReceiver(), address(simpleVault));

        vm.expectRevert(bytes("Token not allowed"));
        _call(address(vault), abi.encodeCall(MockUpshiftVault.deposit, (OUTSIDER, 1, address(simpleVault))));

        vm.expectRevert(bytes("Receiver not whitelisted"));
        _call(address(vault), abi.encodeCall(MockUpshiftVault.deposit, (address(asset), 1, OUTSIDER)));
    }

    /// Exercise an immediate Upshift redemption and verify that its payout goes to the authorised receiver.
    function testUpshiftInstantRedeemChecksReceiverAndTransfersAssets() public {
        MockUpshiftVault vault = new MockUpshiftVault(asset);
        guard.whitelistUpshift(address(vault), address(asset), "Upshift test vault");
        asset.mint(address(simpleVault), AMOUNT);
        _approve(address(vault), AMOUNT);
        _call(address(vault), abi.encodeCall(MockUpshiftVault.deposit, (address(asset), AMOUNT, address(simpleVault))));

        vm.expectRevert(bytes("Receiver not whitelisted"));
        _call(address(vault), abi.encodeCall(MockUpshiftVault.instantRedeem, (AMOUNT, OUTSIDER)));

        vm.recordLogs();
        _call(address(vault), abi.encodeCall(MockUpshiftVault.instantRedeem, (AMOUNT, address(simpleVault))));
        _assertWithdrawEvent(vm.getRecordedLogs(), address(vault), AMOUNT, AMOUNT);
        assertEq(asset.balanceOf(address(simpleVault)), AMOUNT, "Upshift instant redeem transfer amount");
    }

    /// Follow an Upshift redemption through the queue and settlement, then verify who may receive the claim.
    function testUpshiftQueuedRedeemSettlementAndClaim() public {
        MockUpshiftVault vault = new MockUpshiftVault(asset);
        guard.whitelistUpshift(address(vault), address(asset), "Upshift test vault");
        asset.mint(address(simpleVault), AMOUNT);
        _approve(address(vault), AMOUNT);
        _call(address(vault), abi.encodeCall(MockUpshiftVault.deposit, (address(asset), AMOUNT, address(simpleVault))));

        vm.expectRevert(bytes("Receiver not whitelisted"));
        _call(address(vault), abi.encodeCall(MockUpshiftVault.requestRedeem, (AMOUNT, OUTSIDER)));

        vm.recordLogs();
        _call(address(vault), abi.encodeCall(MockUpshiftVault.requestRedeem, (AMOUNT, address(simpleVault))));
        Vm.Log memory requestLog = _findEvent(vm.getRecordedLogs(), address(vault), UPSHIFT_WITHDRAWAL_REQUESTED_EVENT);
        uint256 requestedShares = abi.decode(requestLog.data, (uint256));
        assertEq(requestedShares, AMOUNT, "Upshift requested shares");

        // Settlement is an operator action and deliberately has no GuardV0
        // call-site permission. It may be performed by any keeper account.
        vm.recordLogs();
        vm.prank(OUTSIDER);
        vault.processAllClaimsByDate(vault.CLAIM_YEAR(), vault.CLAIM_MONTH(), vault.CLAIM_DAY(), 1);
        Vm.Log memory processedLog =
            _findEvent(vm.getRecordedLogs(), address(vault), UPSHIFT_WITHDRAWAL_PROCESSED_EVENT);
        uint256 processedAssets = abi.decode(processedLog.data, (uint256));
        assertEq(processedAssets, AMOUNT, "Upshift processed assets");

        uint256 claimYear = vault.CLAIM_YEAR();
        uint256 claimMonth = vault.CLAIM_MONTH();
        uint256 claimDay = vault.CLAIM_DAY();

        vm.expectRevert(bytes("Receiver not whitelisted"));
        _call(address(vault), abi.encodeCall(MockUpshiftVault.claim, (claimYear, claimMonth, claimDay, OUTSIDER)));

        vm.recordLogs();
        _call(
            address(vault),
            abi.encodeCall(MockUpshiftVault.claim, (claimYear, claimMonth, claimDay, address(simpleVault)))
        );
        _assertWithdrawEvent(vm.getRecordedLogs(), address(vault), AMOUNT, AMOUNT);
        assertEq(asset.balanceOf(address(simpleVault)), AMOUNT, "Upshift queued claim transfer amount");
    }
}

/// Supply the vault balances, fee and adapter address that the real guard reads during recovery.
contract RecoveryPolicyVault {
    address public asset;
    address public adapter;
    uint256 public fee = 1e14;
    /// Set the underlying token returned by the mock Morpho vault during guard registration.
    constructor(address token) { asset = token; }
    /// Select the adapter the mock vault recognises when the guard checks a recovery request.
    function setAdapter(address value) external { adapter = value; }
    /// Set the mock vault’s recovery fee so the test can exercise the owner’s fee cap.
    function setFee(uint256 value) external { fee = value; }
    /// Report whether the candidate matches the adapter selected for this test vault.
    function isAdapter(address value) external view returns (bool) { return value == adapter; }
    /// Return the test fee that the guard compares with the configured maximum.
    function forceDeallocatePenalty(address) external view returns (uint256) { return fee; }
    /// Give the mock share owner a fixed position so the test can request recovery just above its value.
    function balanceOf(address) external pure returns (uint256) { return 1001e6; }
    /// Use one unit of underlying per mock share to make the recovery limit calculable directly from the balance.
    function previewRedeem(uint256 shares) external pure returns (uint256) { return shares; }
}
contract RecoveryPolicyAdapter {
    address public parentVault;
    /// Identify the parent vault the guard should see when checking this mock adapter.
    constructor(address vault) { parentVault = vault; }
}
contract MorphoRecoveryGuardTest is Test {
    /// Exercise Morpho recovery with a separate owner grant, a fee cap, a registered adapter and an authorised share owner.
    function testRecoveryRequiresExplicitCapAndCustodyOwner() public {
        // 1. The ordinary vault allowlist never authorises fee-paying recovery.
        GuardV0 guard = new GuardV0();
        guard.allowSender(address(0xA55E7), "asset manager");
        RecoveryPolicyVault vault = new RecoveryPolicyVault(address(1));
        RecoveryPolicyAdapter adapter = new RecoveryPolicyAdapter(address(vault));
        vault.setAdapter(address(adapter));
        guard.whitelistERC4626Group(address(vault), "ordinary");
        address custody = address(0xCAFE);
        guard.allowReceiver(custody, "custody");
        bytes memory payload = abi.encodeCall(IMorphoRecoveryVault.forceDeallocate, (address(adapter), bytes(""), 1001e6, custody));
        vm.expectRevert();
        guard.validateCall(address(0xA55E7), address(vault), payload);
        // 2. The reviewed cap admits the public operation for guarded custody.
        guard.whitelistMorphoV2Recovery(address(vault), 1, "reviewed");
        guard.validateCall(address(0xA55E7), address(vault), payload);
        // 3. Refuse changed fees, an unrelated adapter, an unrelated owner and
        // an amount larger than the owner's position before any call executes.
        vault.setFee(2e14);
        vm.expectRevert(bytes("Recovery fee exceeds cap"));
        guard.validateCall(address(0xA55E7), address(vault), payload);
        vault.setFee(1e14);
        vm.expectRevert(bytes("Invalid recovery adapter"));
        guard.validateCall(address(0xA55E7), address(vault), abi.encodeCall(IMorphoRecoveryVault.forceDeallocate, (address(0xBAD), bytes(""), 1001e6, custody)));
        vm.expectRevert(bytes("Owner not whitelisted"));
        guard.validateCall(address(0xA55E7), address(vault), abi.encodeCall(IMorphoRecoveryVault.forceDeallocate, (address(adapter), bytes(""), 1001e6, address(0xBAD))));
        vm.expectRevert(bytes("Recovery exceeds owner position"));
        guard.validateCall(address(0xA55E7), address(vault), abi.encodeCall(IMorphoRecoveryVault.forceDeallocate, (address(adapter), bytes(""), 1002e6, custody)));

        // The owner removes grouped exits and the separately granted recovery in two steps.
        guard.removeVaultGroup(address(vault));
        assertFalse(guard.isAllowedCallSite(address(vault), SEL_REDEEM));
        guard.validateCall(address(0xA55E7), address(vault), payload);

        guard.removeCallSite(address(vault), IMorphoRecoveryVault.forceDeallocate.selector, "remove recovery");
        vm.expectRevert(bytes("Selector not allowed"));
        guard.validateCall(address(0xA55E7), address(vault), payload);
    }
}
