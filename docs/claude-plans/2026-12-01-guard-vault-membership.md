# Migrate ECO generic vault registration to an isVault check

Implementation plan for fresh ECO guard modules. Baseline is web3-ethereum-defi `1b077c1be`, executor `784830a15` and strategies `9eae711`. The generic policy grants the same 24 selectors to every member. Membership means admission to that particular policy on one chain and module. A contract implementing ERC-4626, holding vault shares, receiving approvals or looking like a vault carries no authority by itself.

## Solidity data structures

Store the four permissions used together during generic vault registration in one address-keyed struct per guard. Each permission keeps its own meaning and revocation operation.

```solidity
struct TargetPermissions {
    bool knownTarget;        // Used to distinguish an unknown target from a denied selector.
    bool genericVaultMember; // The manager may call the 24 generic vault functions on this address.
    bool allowedAsset;       // Token is explicitly permitted as a trading asset.
    bool approvalDestination; // Address may be the spender in a guarded ERC-20 approval.
}

mapping(address target => mapping(bytes4 selector => bool)) public explicitCallSites;
mapping(address target => TargetPermissions) private targets;
uint256 public callSiteCount;
```

Keep the call-site mapping, target mapping and counter in their existing declaration order. Solidity 0.8.26 packs the four booleans into one 32-byte slot per address, at byte offsets 0 through 3 in the order shown. All default to false. Replace the separate asset and approval-destination mappings with field-backed getters. This layout applies to fresh contracts only. Compare compiler storage layouts of both derived contracts, including fields following the removed mappings.

Update named fields through a storage reference or the existing permission helpers. A whole-struct assignment can erase grants made earlier to the same address. For example, group admission sets `targets[vault].knownTarget = true` and `targets[vault].genericVaultMember = true`. The existing calls to `allowApprovalDestination` and `_whitelistToken` set the other fields for the appropriate addresses and emit their existing events. A token or spender can be granted independently of membership. Packing reduces the number of fresh slots written during admission. Measure compiled gas separately from slot count.

Keep one list of 24 exact `bytes4` selectors in contract bytecode, taken from the [existing generic policy](../../contracts/guard/src/GuardV0Base.sol). The grouped path consults that list during authorisation. The legacy path can iterate it to grant individual call sites. ERC-20 share-token transfer and approve remain explicit call sites. The approval-destination field controls which spenders may receive an allowance. Morpho recovery and protocol-specific limits retain their current representations. The scanner uses policy ID 1 to identify this immutable list.

## Operations

Add owner-only group admission and removal on newly deployed modules. ECO explicitly opts in. Preserve the existing `whitelistERC4626` entry point for callers needing individual revocation.

| Operation | Storage reads and writes | Observable result |
|---|---|---|
| Admit a generic vault | Set the vault’s `knownTarget` and `genericVaultMember` fields individually. Add 24 to `callSiteCount` and apply the existing `asset()`, share-token, underlying-token and approval-destination setup. The 24 group selectors require no per-vault mapping writes. | Emit `GenericVaultMembershipSet(vault, 1, true)` and the existing `ERC4626Approved` and ancillary events. Repeated registration keeps membership true and preserves the historical cumulative counter semantics, including counts from token registration. |
| Register through the legacy or a specialised path | Each explicit grant sets `explicitCallSites[target][selector] = true`, sets only `targets[target].knownTarget = true` and increments the counter. | Preserve existing per-selector approval events and protocol-specific policy. An explicit grant on a current member survives group removal. |
| Read target or membership | `allowedTargets(address)` and `isAllowedTarget(address)` return `knownTarget`. `isGenericVaultMember(address)` returns `genericVaultMember`. | Preserve the existing target getter ABI. After group removal the address still reports as a known target. |
| Allow or remove an asset | Set only `targets[token].allowedAsset` through the existing owner functions. | Preserve asset events and `allowedAssets(token)` as the raw field getter. The effective `isAllowedAsset(token)` still returns true when either `anyAsset` or the explicit asset field is true. |
| Allow or remove an approval destination | Set only `targets[spender].approvalDestination` through the existing owner functions. | Preserve destination events and both getters, `allowedApprovalDestinations(spender)` and `isAllowedApprovalDestination(spender)`. Removal changes eligibility for future approvals. Existing token allowances require a separate token transaction. |
| Check a call | Use the effective call-site predicate below for both public call-site getters and the normal asset-manager gate. This lookup writes no storage. | A successful lookup leads into the existing calldata, receiver, owner and protocol checks, Safe execution and post-call checks. Preserve governance, anyAsset and HyperCore special cases. |
| Remove an explicit call site | If the address is an active member and the selector is in the group, revert with guidance to remove membership first. Otherwise delete only `explicitCallSites[target][selector]`. | Emit the existing removal event on success. The counter and all four fields retain their values. |
| Remove group membership | Set only `targets[vault].genericVaultMember = false`. Keep the other three fields, the counter and all explicit call-site grants. | Emit `GenericVaultMembershipSet(vault, 1, false)` on every owner removal, including repeated removal and removal of an address never admitted. In those two cases the effective permissions stay the same. The group ceases to authorise all 24 selectors at once. Later admission restores the full group. |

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

For the pair `(knownTarget, genericVaultMember)`, the reachable combinations are `(false, false)` for an address with no registered call sites or membership, `(true, false)` for a known target without membership, and `(true, true)` for an admitted vault. An asset-only or spender-only address can also have `(false, false)`. Group removal returns the pair to `(true, false)` and preserves the asset and spender fields. Test each transition via the public getters and a non-governance call. For example, if governance explicitly approved `deposit` before group admission, removing membership leaves that explicit deposit permission effective. A `redeem` granted only by membership is denied immediately.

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
- Exercise independent grants and removals on the same address in different orders. Verify asset-only and spender-only addresses have no vault membership. On a member, remove asset and spender in turn and check all other getters survive. Remove membership and check both surviving permissions. Include repeated admission, a vault share used as another vault’s underlying, and a specialised vault admitted only as an asset. Compare raw and effective asset getters with `anyAsset` enabled and disabled. Check both getter ABIs and the events used for replay.
- Check explicit-before-group, explicit-during-group, group removal and re-addition, duplicate grants, shared underlyings, independent Morpho recovery and multiple vaults on one module. Confirm registry getters and non-governance execution agree on group eligibility. Preserve the existing data-dependent and special-case checks when checking full execution.
- Update the [config event scanner](../../eth_defi/erc_4626/vault_protocol/lagoon/config_event_scanner.py), its event filters/ABIs and report tests. Replay explicit grants and membership as separate state in log order, then expose their union. Expand only the dedicated group event. Historical events from v6 and older must reconstruct exactly as before, including Atoma and T3tris. Test old/new modules, repeated events and overlapping explicit grants across removal. Compare replay with onchain getters at the same block. The scanner and several eth-defi tests reference the individual event names. A tracked source search found no direct event-name consumers in the executor, strategies or frontend checkouts. Check deployed dashboards/indexer subscriptions before rollout and update any consumer that counts individual approval logs.
- Rebuild both artefacts with `make guard safe-integration`, regenerate packaged ABIs, check library links and record runtime sizes under the [current compiler settings](../README-contract-size.md). Both must deploy with the normal EIP-170 limit enforced. The four-field prototype exceeds the 24,576-byte limit by 402 bytes. Recover at least that much and report the remaining headroom. Start with duplicated registration and getter code. If that cannot fit both entry points, removal and versioned events with headroom, move the selector/registration logic into a linked library and repeat size, deployment/linkage and gas measurements. Do not cut compatibility or custody checks for size. Report size and gas for the finished implementation.

## Measured gas and bytecode size

Local Anvil receipts used the same module entry points, mock Safe forwarder and vaults with a shared denomination token. Both grouped prototypes retained legacy registration, individual grants and the membership event. The benchmark relaxed Anvil’s code-size check to measure the oversized prototypes. Production verification must use the normal limit.

| Measurement | Current guard | Two packed fields | Four packed fields |
|---|---:|---:|---:|
| Register one generic vault (gas) | 788,775 | 177,401 | 131,601 |
| Register ten generic vaults in one transaction (gas) | 7,581,604 | 1,467,908 | 1,027,908 |
| Asset-manager deposit via `performCall` (gas) | 47,630 | 48,145 | 48,145 |
| Standalone approval via `performCall` (gas) | 47,085 | 51,762 | 51,773 |
| Approve, deposit and redeem in one multicall (gas) | 79,955 | 81,868 | 81,879 |
| Deployed module runtime (bytes) | 24,530 | 24,981 | 24,978 |

Packing asset and spender permissions saved an additional 440,000 gas per ten-vault batch, or 44,000 per vault. Total measured batch savings against the current guard were 86.4%. The extra packing added 11 gas to the mixed multicall versus two fields. Keep the optimisation scoped to these four fields, then repeat the measurements on the deployable build and on ECO’s actual protocol mix.

## Linked vault validator

The implementation builds ERC4626Lib from `contracts/guard/src/lib/ERC4626Lib.sol`. The guard checks sender and call-site authorisation before the linked library validates vault calldata. The library reads receiver and asset permissions through IGuardChecks. Morpho recovery, Lagoon settlement and Safe execution retain their dedicated paths. The deployer creates the library before linking its address into the module, using the same Forge artefact and link-reference mechanism as the other guard libraries.

Fresh deployments and guard replacements use each chain’s own `LagoonConfig`. The primary chain and satellites follow the same rules.

| Chain configuration | ERC4626Lib deployment |
| --- | --- |
| One or more external vault descriptors | Deploy and link once for this module. Generic, Atoma, T3tris and Upshift policies all use the validator. |
| Empty vault list, grouped registration (ECO) | Skip the transaction and link the zero address. Lagoon settlement and native HyperCore positions alone do not require the library. |
| Empty vault list, legacy registration | Deploy and link by default so existing owner scripts can register the first vault later. |

On an empty chain, `link_erc4626_lib=True` reserves the validator for future registrations and `False` skips it. Linking grants no vault permissions. A zero link is fixed in the bytecode, so adding external vault support later requires a replacement guard. Direct callers of `deploy_safe_trading_strategy_module()` retain a linked validator by default because they can configure permissions after deployment.

Before the public getter for individual grants, with Solidity 0.8.26, Cancun and one optimiser run, a matched inline build measured 25,066 runtime bytes. The linked Safe module measured 23,110 bytes, saving 1,956 bytes and leaving 1,466 bytes under EIP-170. ERC4626Lib itself measured 3,421 runtime bytes and cost 792,959 gas to deploy in the local Anvil test. With the normal size limit enabled, ten grouped registrations used 1,033,238 gas and the asset-manager deposit used 54,499 gas. The original guard used 7,581,604 and 47,630 gas respectively on those fixtures.

## Local acceptance results

Solidity 0.8.26 confirmed the four permissions share one mapping value slot at
byte offsets 0 through 3 in both GuardV0 and TradingStrategyModuleV0. GuardV0
keeps its call-site, target and counter slots at 0, 1 and 2. The Safe module
keeps them at 2, 3 and 4 after its avatar and target. Removing the two
permission mappings moves the packed flags and GuardV0 owner two slots
earlier. The compiled layout therefore applies to fresh deployments.

The selector test freezes the policy from `1b077c1be` and exercises both
registration modes. The Base fork test checks the Safe module and scanner
agree after an owner removes membership while retaining an explicit deposit
grant. Both module call signatures reject the revoked exit, and a rejected
exit in a multicall rolls back an earlier approval. The Morpho guard test
confirms an explicit recovery grant survives group removal and can be revoked
separately.

A paired local Anvil run used the exact module artefact from `1b077c1be`
and the linked build with the public getter and direct ERC4626Lib deployment check, the same mock Safe and a shared denomination token.
The first registration starts with no token permissions. The ten-vault
batch follows it on the same module. The module and library deployed with
the EIP-170 limit enabled.

| Receipt gas | Legacy | Grouped and linked |
| --- | ---: | ---: |
| Deploy module | 5,463,504 | 5,178,678 |
| Deploy validator library | 0 | 799,664 |
| Enable module and grant manager and receiver permissions | 144,782 | 144,914 |
| Register first vault | 885,529 | 211,226 |
| Register ten more vaults in one batch | 7,582,156 | 1,033,812 |
| Approve | 73,875 | 76,344 |
| Deposit | 179,779 | 187,099 |
| Redeem | 92,869 | 103,040 |
| Approve, deposit and redeem in one multicall | 148,907 | 159,728 |

These mock receipts measure the guard change on identical inputs. Use the
six-chain rehearsal to price ECO's full deployment.

## Release and ECO rehearsal

1. Implement the contract, scanner, tests and versioned capability in web3-ethereum-defi. Pass an explicit opt-in through the existing deployment configuration into setup_guard. Fail preflight before any policy broadcasts if a requested group is unsupported. Leave the default path compatible with existing modules, including manual additions and guard replacement proposals.
2. Pin the reviewed dependency and artefacts in trade-executor. Thread the ECO option through lagoon-deploy-vault to each chain. In strategies, set it in the ECO deployment script and document registration and removal. A fresh ECO deployment can adopt the change directly. An existing fund would require a separate guard replacement, review of actual grants and pending exits, and Safe owner activation.
3. Rehearse the released image on forks of Arbitrum, Ethereum, Base, Avalanche, HyperEVM and Monad with identical strategy inputs and batch caps. Pin the comparison block per chain where supported. Use a paired snapshot of recent state and state-relative assertions on Monad. Compare each chain's target/selector pairs, approval destinations, token/receiver/sender lists and protocol limits against the legacy deployment, accounting for new contract addresses by role. Fail on unexpected additions or omissions. Exercise an actual Safe-mediated deposit and exit on representative generic and specialised pools, and the separate Lighter/CCTP and HyperCore preflights where configured.
4. Record receipt gas for setup, one and ten registrations, deposit/redeem/approve and a mixed multicall. Compare the full Ethereum and six-chain deployment receipts and the live fee-based funding estimate. Use the local four-field measurements above as a comparison point and record the actual saving on each chain. Release acceptance requires passing permission parity, revocation, actual bytecode-size checks and a successful same-image rehearsal before live execution.
