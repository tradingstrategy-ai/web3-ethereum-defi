# Fluid ABI inventory

Each file contains a complete ABI verified against the linked deployment.

| Filename | Source | Fetched at (UTC) | Reason to fetch |
| --- | --- | --- | --- |
| `iToken.json` | [Complete verified ABI](https://sourcify.dev/server/v2/contract/1/0x7f47b1ced85f5d773cd68ca606ed6f0fee381046?fields=abi,proxyResolution,compilation); chain 1, `0x7f47b1ced85f5d773cd68ca606ed6f0fee381046` | 2026-11-16T19:29:08.312852+00:00 | Read the complete ERC-20 lending-route interface, including the nine-field getData() configuration tuple; all 61 entries retained. |
| `FTokenNativeUnderlying.json` | [Complete verified ABI](https://sourcify.dev/server/v2/contract/1/0x90551c1795392094FE6D29B758EcCD233cFAa260?fields=abi,proxyResolution,compilation); chain 1, `0x90551c1795392094FE6D29B758EcCD233cFAa260` | 2026-11-16T19:29:08.420852+00:00 | Read the native-currency route, including NATIVE_TOKEN_ADDRESS() and getData(); all 73 entries retained. |
| `FluidLiteVault.json` | [Verified FluidLiteVault implementation](https://etherscan.io/address/0xe16ccc91a8134d428e7b6240177f9e2b227b9743#code), Ethereum chain 1 | 2026-12-02T09:18:15.093292+00:00 | Check the immutable fUSDC route, pause flags, one-share quote and fUSDC withdrawal buffer for the reviewed Lite proxy. |
| `LiquidityProxy.json` | [Verified FluidLiquidityProxy deployment](https://etherscan.io/address/0x52aa899454998be5b000ad077a46bbe360f4e497#code), Ethereum chain 1 | 2026-12-02T09:29:08.391925+00:00 | Identify the active `operate()` module and read the Liquidity user and total supply words. These two selectors and return types match the reviewed legacy Liquidity proxy and the supported deployments on other chains. |

## Route identities

- `iToken.json`: Ethereum `0x7f47b1ced85f5d773cd68ca606ed6f0fee381046`,
  verified as `contracts/protocols/lending/iToken/main.sol:iToken`.
- `FTokenNativeUnderlying.json`: Ethereum
  `0x90551c1795392094FE6D29B758EcCD233cFAa260`, verified as
  `contracts/protocols/lending/fToken/nativeUnderlying/fTokenNativeUnderlying.sol:fTokenNativeUnderlying`.
- `FluidLiteVault.json`: The Ethereum proxy at
  `0x273da948aca9261043fbdb2a857bc255ecc29012` uses the reviewed
  `project/contracts/liteVault/main.sol:FluidLiteVault` implementation.
- `LiquidityProxy.json`: Both the modern and the
  [legacy Ethereum proxy](https://etherscan.io/address/0x52ef3f34ae6ed1b4b5044ee7dc2b929461736254#code)
  dispatch `operate()` to a separate module. The reader checks the active
  module before interpreting the packed balances.

Capacity reads use the shared `getData()` surface through the complete iToken
ABI. The optional native-route probe uses the separate complete native ABI;
absence of that selector on an ERC-20 deployment remains an ordinary failed
probe. The native sentinel identifies the Liquidity contract's ETH balance,
even though the vault's ERC-4626 asset is WETH. The `getData()` boolean is a
rewards flag, not a native-asset flag. A nonzero reserve still does not resolve
Fluid's expanding withdrawal limits and remains a partial capacity measurement.
