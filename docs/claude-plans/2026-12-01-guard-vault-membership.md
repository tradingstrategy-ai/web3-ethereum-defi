# Migrate ECO generic vault registration to an isVault check

Implementation plan for fresh ECO guard modules. Baseline is web3-ethereum-defi `1b077c1be`, executor `784830a15` and strategies `9eae711`. The generic policy grants the same 24 selectors to every member. Membership means admission to that particular policy on one chain and module. A contract implementing ERC-4626, holding vault shares, receiving approvals or looking like a vault carries no authority by itself.

## Solidity data structures

Use two named booleans in the same struct. Each address has its own entry on each guard.

```solidity
struct TargetPermissions {
    bool knownTarget;        // Used to distinguish an unknown target from a denied selector.
    bool genericVaultMember; // Owner admitted this address to generic vault policy 1.
}

mapping(address target => mapping(bytes4 selector => bool)) private explicitCallSites;
mapping(address target => TargetPermissions) private targets;
uint256 public callSiteCount;
```

Keep these declarations in the positions of the existing call-site mapping, target mapping and counter. For a new address, both fields default to false. Solidity 0.8.26 placed both fields in one 32-byte slot per mapping entry in a layout check, at byte offsets 0 and 1 respectively. Use ordinary Solidity field reads and assignments. Inspect the final storage layouts of both derived contracts and measure receipt gas with the production compiler settings. A one-slot layout alone does not establish the number of storage instructions or the gas charged.

Keep one list of 24 exact `bytes4` selectors in contract bytecode, taken from the [existing generic policy](../../contracts/guard/src/GuardV0Base.sol). The grouped path consults that list during authorisation. The legacy path can iterate it to grant individual call sites. ERC-20 share-token transfer and approve, Morpho recovery, approval destinations and protocol-specific limits keep their existing representations. The scanner uses policy ID 1 to identify this immutable list.

## Operations

Add owner-only group admission and removal on newly deployed modules. ECO explicitly opts in. Preserve the existing `whitelistERC4626` entry point for callers needing individual revocation.

| Operation | Storage reads and writes | Observable result |
|---|---|---|
| Admit a generic vault | Set `targets[vault] = TargetPermissions({knownTarget: true, genericVaultMember: true})`. Add 24 to `callSiteCount` and apply the existing `asset()`, share-token, underlying-token and approval-destination setup. The 24 group selectors require no per-vault mapping writes. | Emit `GenericVaultMembershipSet(vault, 1, true)` and the existing `ERC4626Approved` and ancillary events. Repeated registration keeps membership true and preserves the historical cumulative counter semantics, including counts from token registration. |
| Register through the legacy or a specialised path | Each explicit grant sets `explicitCallSites[target][selector] = true`, sets only `targets[target].knownTarget = true` and increments the counter. | Preserve existing per-selector approval events and protocol-specific policy. An explicit grant on a current member survives group removal. |
| Read target or membership | `allowedTargets(address)` and `isAllowedTarget(address)` return `knownTarget`. `isGenericVaultMember(address)` returns `genericVaultMember`. | Preserve the existing target getter ABI. After group removal the address still reports as a known target. |
| Check a call | Use the effective call-site predicate below for both public call-site getters and the normal asset-manager gate. This lookup writes no storage. | A successful lookup leads into the existing calldata, receiver, owner and protocol checks, Safe execution and post-call checks. Preserve governance, anyAsset and HyperCore special cases. |
| Remove an explicit call site | If the address is an active member and the selector is in the group, revert with guidance to remove membership first. Otherwise delete only `explicitCallSites[target][selector]`. | Emit the existing removal event on success. The cumulative counter and both target fields retain their values. |
| Remove group membership | Set only `targets[vault].genericVaultMember = false`. Keep `knownTarget`, the counter and all explicit grants. | Emit `GenericVaultMembershipSet(vault, 1, false)` on every owner removal, including repeated removal and removal of an address never admitted. In those two cases the effective permissions stay the same. The group ceases to authorise all 24 selectors at once. Later admission restores the full group. |

Use a single effective permission lookup for `allowedCallSites(address,bytes4)`, `isAllowedCallSite(address,bytes4)` and the ordinary call-site check in `performCall`. For example:

```solidity
function isAllowedCallSite(address target, bytes4 selector) public view returns (bool) {
    TargetPermissions storage permissions = targets[target];
    if (permissions.knownTarget && permissions.genericVaultMember && isGenericVaultSelector(selector)) {
        return true;
    }
    return explicitCallSites[target][selector];
}
```

The only reachable field combinations are `(false, false)` for a new address, `(true, false)` for a known target without membership, and `(true, true)` for an admitted vault. Group removal returns the vault to `(true, false)`. Test each transition via the public getters and a non-governance call. For example, if governance explicitly approved `deposit` before group admission, removing membership leaves that explicit deposit permission effective. A `redeem` granted only by membership is denied immediately.

For a removal proposal, simulate the complete owner batch before submission. Report surviving effective selectors, Morpho recovery, spender permissions and actual ERC-20 allowances at the simulated post-state. For full retirement, require zero residual grants for the retired operations and revoke surviving destinations and outstanding allowances as appropriate. Establish an owner-controlled withdrawal path before revoking exits on a live position.

Define `GenericVaultMembershipSet(address indexed vault, uint8 policyId, bool enabled)` as the scanner's membership event. Explicit grants and ancillary changes keep their own events. Decode by policy ID and fail closed on unknown IDs in permission reports. Changing the 24-selector policy requires a new policy ID and explicit governance admission.

## Protocol compatibility checked against the current tree

| Path | Required behaviour and verification |
|---|---|
| Generic ERC-4626 and ERC-7540, including external Lagoon pools | Compare the exact 24 legacy selectors, including overloads, against the candidate using an independently pinned baseline. Exercise standard deposit/withdraw/redeem, request/controller/owner flows, Lagoon sync-deposit receiver versus referral, Ember, Plutus, Umami, Gains/Ostium and Nara cooldown/unstake. Retain share and underlying token handling. |
| Atoma and T3tris | Keep their dedicated owner calls. Atoma authorises deposit, request and owner-bound claim. T3tris authorises four request/claim calls. Both emit ERC4626Approved, allow the vault as an asset and whitelist the underlying. Check membership is false and isolated registration grants neither generic exit rights nor share transfer/approve. A separately authorised call or token policy must still work. |
| Upshift | Retain both paths in the [Upshift helper](../../eth_defi/erc_4626/vault_protocol/upshift/deployment.py). Multi-asset pools use the dedicated four selectors and may have separate LP and denomination tokens. Legacy pools explicitly grant standard deposit, requestRedeem and dated claim. Check both allow only their configured operations, including their respective exit path. Operator batch settlement remains excluded. |
| Morpho V2 recovery | Ordinary membership can satisfy the existing redeem prerequisite. Recovery remains an explicit option with a separately linked MorphoLib, configured per-vault fee cap, route/owner checks and an independently revocable forceDeallocate selector. Test no recovery after ordinary registration, valid capped recovery, rejection above cap and independent recovery revocation. The current setup checks effective redeem permission. Execution subsequently checks the recovery call site and MorphoLib policy, independently of redeem. Test successful in-cap recovery after group-only removal when explicitly granted, followed by denial after removing forceDeallocate. Keep the configured cap and avoid implying that removing membership disables recovery. |
| Lagoon custody, settlement and other integrations | The primary Lagoon vault's settlement registration, silo, gross cap, window and pre/post checks are a different policy from external Lagoon pool admission. Exercise both policies, including coexistence on one address. Native HyperCore vaults use CoreWriter; Lighter, CCTP, Aave, routers, GMX and special CowSwap/Velora entry points retain their own gates. Test that a generic member cannot acquire their permissions through the membership flag. Test ordinary registered tokens and an unregistered vault as negative controls. |

The [deployment selector](../../eth_defi/erc_4626/vault_protocol/lagoon/deployment.py) resolves specialised descriptors before sending policy calls. Keep this ordering on the hub and satellites. Reject conflicting descriptors for the same chain and address before broadcast. Check the actual effect of the separate assets pass when a share or underlying also appears as a token. Preserve independently requested token rights and surface unexpected effective permissions in the rehearsal diff.

The [manual Safe registration script](../../scripts/lagoon/whitelist-vaults.py) and [deposit probe](../../eth_defi/erc_4626/deposit_probe.py) have their own dispatch. Both distinguish Atoma and T3tris and have a generic fallback that can catch Upshift if reached. Keep these callers on their existing ABI by default. Before enabling grouped registration in either, reuse the existing Upshift helper for both variants or reject that input explicitly. Their results alone cannot certify the ECO deployment path.

## Security and acceptance tests

- Use the old guard as a differential oracle. Compare effective grants on identical generic, specialised, token-only and overlapping-role fixtures. Compare return/revert and resulting transfers or state for custody-sensitive calls, with distinct governance, manager and receiver accounts. Run against GuardV0/SimpleVaultV0 and the Lagoon TradingStrategyModuleV0 Safe path, including multicall and the payable overload. Cover short/malformed calldata, unknown selectors, correct selector on the wrong target, incorrect owner/controller/receiver, unauthorised registration/removal, and atomic rollback when a later subcall fails. Reuse [GuardVaultProtocol tests](../../contracts/guard/test/GuardVaultProtocol.t.sol) and the existing protocol-specific tests in tests/guard.
- Treat exact four-byte matching as an authorisation boundary. Confirm uniqueness of the frozen list, compare the production predicate with the independent legacy set for every member and fuzz non-members. A selector collision or a proxy implementation change at an authorised address still uses that address's onchain semantics. Retain deployment-time governance review of the chain, target, implementation and asset. Never infer membership from an event, ERC-165, asset() or a token allow-list onchain.
- Check explicit-before-group, explicit-during-group, group removal and re-addition, duplicate grants, shared underlyings, independent Morpho recovery and multiple vaults on one module. Confirm registry getters and non-governance execution agree on group eligibility. Preserve the existing data-dependent and special-case checks when checking full execution.
- Update the [config event scanner](../../eth_defi/erc_4626/vault_protocol/lagoon/config_event_scanner.py), its event filters/ABIs and report tests. Replay explicit grants and membership as separate state in log order, then expose their union. Expand only the dedicated group event. Historical events from v6 and older must reconstruct exactly as before, including Atoma and T3tris. Test old/new modules, repeated events and overlapping explicit grants across removal. Compare replay with onchain getters at the same block. The scanner and several eth-defi tests reference the individual event names. A tracked source search found no direct event-name consumers in the executor, strategies or frontend checkouts. Check deployed dashboards/indexer subscriptions before rollout and update any consumer that counts individual approval logs.
- Rebuild both artefacts with `make guard safe-integration`, regenerate packaged ABIs, check library links and record runtime sizes under the [current compiler settings](../README-contract-size.md). Both must deploy with the normal EIP-170 limit enforced. The earlier integer-mask prototype had only 15 bytes spare and lacked the final compatibility/event design. If necessary, reduce duplicated registration code first. If that cannot fit both entry points, removal and versioned events with headroom, move the selector/registration logic into a linked library and repeat size, deployment/linkage and gas measurements. Do not cut compatibility or custody checks for size. Report size and gas for the finished implementation.

## Release and ECO rehearsal

1. Implement the contract, scanner, tests and versioned capability in web3-ethereum-defi. Pass an explicit opt-in through the existing deployment configuration into setup_guard. Fail preflight before any policy broadcasts if a requested group is unsupported. Leave the default path compatible with existing modules, including manual additions and guard replacement proposals.
2. Pin the reviewed dependency and artefacts in trade-executor. Thread the ECO option through lagoon-deploy-vault to each chain. In strategies, set it in the ECO deployment script and document registration and removal. A fresh ECO deployment can adopt the change directly. An existing fund would require a separate guard replacement, review of actual grants and pending exits, and Safe owner activation.
3. Rehearse the released image on forks of Arbitrum, Ethereum, Base, Avalanche, HyperEVM and Monad with identical strategy inputs and batch caps. Pin the comparison block per chain where supported. Use a paired snapshot of recent state and state-relative assertions on Monad. Compare each chain's target/selector pairs, approval destinations, token/receiver/sender lists and protocol limits against the legacy deployment, accounting for new contract addresses by role. Fail on unexpected additions or omissions. Exercise an actual Safe-mediated deposit and exit on representative generic and specialised pools, and the separate Lighter/CCTP and HyperCore preflights where configured.
4. Record receipt gas for setup, one and ten registrations, deposit/redeem/approve and a mixed multicall. Compare the full Ethereum and six-chain deployment receipts and the live fee-based funding estimate. The earlier integer-mask prototype’s local mock-forwarder benchmark was 7,581,604 versus 1,458,306 gas for ten generic vaults and 79,955 versus 81,048 for approve/deposit/redeem. Measure the packed-boolean implementation separately. Release acceptance requires passing permission parity, revocation, actual bytecode-size checks and a successful same-image rehearsal before live execution.
