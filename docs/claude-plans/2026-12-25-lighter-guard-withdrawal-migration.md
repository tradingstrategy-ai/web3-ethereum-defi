# Migrate Lighter withdrawal permissions

[Issue #1936](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1936) tracks legacy Ethereum guards that still permit withdrawal requests on ZkLighter. The new target is L1CoreMessaging. Deposits, approvals for deposits and pending-balance claims use ZkLighter.

## Operator workflow

- Add an environment-configured script for the Ethereum RPC, guard or module address and governance Safe address.
- Pin a local Anvil fork to the Ethereum head and verify its chain ID and block hash. Verify the owning Safe and, for a trading module, its custody Safe and enabled-module status.
- Migrate old-only guards. Check structural permissions on new-only guards and require manual review when both or neither target is allowed.
- Simulate the existing atomic allowlist update from the Safe on Anvil. Preserve custody and USDC permissions and verify that the new target gets only the withdrawal permission. Print the unsigned Safe call after verification.
- Add a daily and manually dispatchable, secret-free workflow for an opt-in test of Lighter's two published contract addresses. Document the script and link the [Lighter Environments page](https://docs.lighter.xyz/developers/getting-started/environments).

## Routing and verification

- Obtain a grounded security review with Claude Fable 5.2 before removing the retired withdrawal path. Require block 26,370,475 or later and L1CoreMessaging code for canonical Ethereum. Keep the custody ABI, legacy migration and historical key registration. Preserve explicitly configured distinct deployments.
- Share the post-upgrade fork between the guard and bootstrap tests. Cover Safe-owned migration, failure handling, preserved permissions, the routing boundary and the normal custody calls. Exercise the monitor with offline responses and one opt-in live run.
- Re-review the final routing with Fable 5.2, run clean-up-for-pr and open a PR against master.

The approved plan received two inline Claude CLI reviews with `claude-fable-5-2`. The follow-up found no blocking issues.
