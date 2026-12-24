# Derive.xyz integration -- implementation summary

## Overview

Funding history and instrument discovery use Derive's public v3 API at
`https://api.derive.xyz/v3`, following the [migration guide](https://docs.derive.xyz/migrating/breaking-changes).
V3 settles on Ethereum. Existing v2 funding rows are preserved because the v3
endpoint does not currently expose the full older history. The legacy Derive
Chain open-interest collector was removed after Derive retired the chain's
public RPC.

The authentication module below describes the legacy v2 EIP-191 session
keys and LightAccount wallets. It has not been migrated to v3; changing the
public-data defaults does not change its endpoints.

## Architecture

The legacy v2 integration uses a three-tier wallet system:

1. **Owner EOA** -- original Ethereum wallet
2. **Derive Wallet** -- LightAccount smart contract wallet on Derive Chain (ERC-4337)
3. **Session Keys** -- temporary wallets for API access

Account creation and initial session key registration require the Derive web interface due to:
- ERC-4337 UserOperation gas sponsorship via paymaster
- SIWE (Sign-In with Ethereum) bot detection on the verify endpoint
- No public API endpoint for account creation

## Modules

- `constants.py` -- API URLs, rate limits and enums
- `session.py` -- HTTP session with SQLite-backed rate limiting
- `api.py` -- v3 public funding rate and instrument reads
- `historical.py` -- persistent funding rate history
- `v3_vaults.py` -- public v3 native vault collection
- `authentication.py` -- DeriveApiClient with EIP-191 personal-sign auth
- `account.py` -- balance and collateral reading functions
- `onboarding.py` -- key creation and session key verification

## Authentication

Uses EIP-191 personal-sign (`encode_defunct(text=timestamp)`) with uppercase headers:

- `X-LYRAWALLET` -- LightAccount smart contract wallet address
- `X-LYRATIMESTAMP` -- UTC timestamp in milliseconds
- `X-LYRASIGNATURE` -- signature of the timestamp string

Matches the `derive_action_signing` package format (v0.0.13).

## Testing

```bash
# Owner wallet private key (from web UI wallet, e.g. MetaMask export)
export DERIVE_OWNER_PRIVATE_KEY=0x...

# Session key private key (from Derive developer page: Home → Developers)
export DERIVE_SESSION_PRIVATE_KEY=0x...

# Optional: Derive wallet address (defaults to the owner EOA, as in Derive v3)
export DERIVE_WALLET_ADDRESS=0x...

# Run tests
source .local-test.env && poetry run pytest tests/derive/ -v --log-cli-level=info
```
