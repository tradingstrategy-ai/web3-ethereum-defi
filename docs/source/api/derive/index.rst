Derive API
----------

Derive.xyz exchange integration. Funding history, instrument discovery and the
:doc:`v3 vault collector <v3-vaults>` use the public v3 API without session keys.
The existing account and trading modules below remain v2 integrations.
The legacy Derive Chain open-interest collector was removed after Derive
retired the chain's public RPC.

The `v3 migration guide <https://docs.derive.xyz/migrating/breaking-changes>`__
describes the new Ethereum-settled mainnet. Previously stored v2 funding rows
are preserved because v3 does not currently expose the full older history.

.. toctree::
   :maxdepth: 1

   v3-vaults

Preface
~~~~~~~

Derive.xyz (formerly Lyra) is a self-custodial trading platform for perpetuals
and options. V3 settles on Ethereum; the wallet and onboarding instructions
below describe the legacy Derive Chain (OP Stack L2) deployment.

**Supported products:**

- Perpetual futures
- Options trading
- Spot trading (coming soon)

**Supported collateral:**

- USDC
- wETH (Wrapped Ethereum)
- wstETH (Wrapped Liquid Staked Ethereum)
- wBTC (Wrapped Bitcoin)

Bridging
~~~~~~~~

Derive Chain is an OP Stack L2. To trade on Derive, you need to bridge collateral from other networks
to Derive Chain. Derive uses a custom bridge built on `Socket <https://www.socket.tech/>`__ smart contracts
and L1-L2 messaging infrastructure.

There is only one way and it is very painful way.

Use Rabby wallet. You need to a custom network Lyra mainnet.

**Supported source networks:**

- Ethereum
- Arbitrum
- Optimism
- Base
- HyperEVM

**Supported collateral assets (via Socket bridges):**

- USDC
- wETH
- wBTC
- `You can find the tokens in Derive explorer <https://explorer.derive.xyz/tokens>`__.

Each asset has dedicated bridge contract addresses on the source chain. For example,
USDC from Ethereum mainnet routes through ``0x6D303CEE7959f814042D31E0624fB88Ec6fbcC1d``.

**Mainnet bridging:**

The easiest way to deposit is through the `Derive web interface <https://derive.xyz/>`__.
For manual on-chain deposits:

1. Approve the bridge contract to spend your tokens
2. Call the deposit function through the bridge contract (e.g. via Etherscan write contract interface)
3. Wait for cross-chain message relaying to confirm the deposit on Derive Chain

**Native ETH deposits:**

Native ETH on Derive Chain is needed for transactions that require direct smart contract interaction.
Do not use the native bridge for wETH collateral deposits — use Socket bridges for that instead.

*Option 1: Superbridge interface (recommended)*

Use the `Superbridge interface <https://superbridge.app/?fromChainId=1&toChainId=957&tokenAddress=0x01ba67aac7f75f647d94220cc98fb30fcc5105bf>`__
for a user-friendly bridging experience (direct link for Ethereum → Derive Chain ETH bridging).

*Option 2: OP Stack native bridge via Etherscan*

The native bridge contract is at
`0x61e44dc0dae6888b5a301887732217d5725b0bff <https://etherscan.io/address/0x61e44dc0dae6888b5a301887732217d5725b0bff#writeProxyContract>`__
on Ethereum mainnet.

1. Go to the `bridge contract write proxy <https://etherscan.io/address/0x61e44dc0dae6888b5a301887732217d5725b0bff#writeProxyContract>`__ on Etherscan
2. Connect your wallet
3. Call the deposit function with the amount of ETH you want to bridge
4. Deposits are confirmed in 5-10 minutes
5. Withdrawals use the standard OP Stack 7-day challenge period

See `this example transaction <https://etherscan.io/tx/0x1c6b7bb4e060d2e335dfc1b3501d9e778cec1adac80652645f645a6d79daf159>`__
for reference.

**USDC deposits**

If you use Derive web interface to deposit USDC, it does not show up on Lyra mainnet. It goes directly to Derive hot wallet.

The best option is to use [Arbirum bridge 0x5e027ad442e031424b5a2c0ad6f656662be32882](https://arbiscan.io/address/0x5e027ad442e031424b5a2c0ad6f656662be32882).

Let's do transfer for 250 USDC.

1. Have USDC and ETH (gas) on Arbitrum in a wallet
2. Go to [USDC contract, write as proxy](https://arbiscan.io/token/0xaf88d065e77c8cc2239327c5edb3a432268e5831#writeProxyContract). Approve 250000000 on 0x5e027ad442e031424b5a2c0ad6f656662be32882.
3. Go to [bridge contract, write contract](https://arbiscan.io/address/0x5e027ad442e031424b5a2c0ad6f656662be32882#writeContract). 

- `receiver`: <your wallet addres>
- `payableAmount`: 0.000005690851070718 (see getMinFees below) 
- `amount`: 25000000 - USDC
- `msgGasLimit`: `100000` - gas 
- `connector`: `0x17Fc4c7ea8267044b6D0ACC17a6C049Bed6F8B21`

Bridging should happen almost instantly. USDC address on Derive (Lyra mainnet): `0x6879287835A86F50f784313dBEd5E5cCC5bb8481 <0x6879287835A86F50f784313dBEd5E5cCC5bb8481>`__. Add it to your wallet.

After you have bridged over, send the USDC to the Gnosis Safe driving the vault.

getMinFees: this is the ETH amount we need to pay payableAmount for the bridge contract. Above payableAmount is a test figure tripled. To get a real number:

- `Go to connect <https://arbiscan.io/token/0x17Fc4c7ea8267044b6D0ACC17a6C049Bed6F8B21#readContract>__
- Click `getMinFees`
- Enter msgLimit 100000
- Enter connector contract `0x17Fc4c7ea8267044b6D0ACC17a6C049Bed6F8B21`
- You should get something like: `1896950356906` - this is wei so divide it with 10**18 to get the ETH amountn for Arbiscan input

**Bridge timing:**

- From Layer 2 networks (Arbitrum, Optimism, Base): 2-5 minutes
- From Ethereum mainnet: 5-10 minutes

Delays result from cross-chain message relaying required to securely confirm deposits on Derive Chain.

**Daily limits:**

Global daily limits apply to deposits and withdrawals. For example,
the USDC mainnet fast connector enforces $10M in deposits and $1M in withdrawals per day.

**Fast withdrawals:**

Derive supports fast withdrawals that bypass the standard 7-day OP Stack challenge period.
Global daily limits apply to fast withdrawals to maintain self-custody protections
inherent to the fraud proof system.

For more details, see the `Derive deposit documentation <https://docs.derive.xyz/reference/deposit-to-lyra-chain>`__,
`bridging FAQ <https://help.derive.xyz/en/articles/9086191-what-bridge-does-derive-use>`__,
and `supported networks <https://help.derive.xyz/en/articles/9085623-what-networks-are-supported>`__.

Depositing from Safe
~~~~~~~~~~~~~~~~~~~~

After you have a session key created from Safe, you can log in to the Derive UI with this session.

1. Cleear site data for derive.xyz in your browser if needed (to restart)
2. Import session key to your Rabby wallet
3. Connect to Derive
4. On the first connect dialog, choose Session key

Now you can move the USDC from the vault's Safe wallet to the subaccount for trading.

- In left-nav, after login ,you see "Recover ⚠️"
- You should see the USDC that was deposited in [step 3](#step-3-make-a-test-deposit-usdc)
- Click "Recover"
- The "Recover Balance" dialog should default to the subaccount from step 4.b. and the full amount of USDC.
- Click "Recover USDC" and sign the signature request in your wallet

Authentication
~~~~~~~~~~~~~~

Derive uses a three-tier wallet system:

1. **Owner EOA** - Your original Ethereum wallet
2. **Derive Wallet** - LightAccount smart contract wallet on Derive Chain (ERC-4337)
3. **Session Keys** - Temporary wallets for API access

Session keys must be registered by the owner and support three permission levels:

- ``read_only`` - View account data only
- ``account`` - Manage orders and settings
- ``admin`` - Full access including trading and withdrawals

Authentication headers use EIP-191 personal-sign (``encode_defunct``) with uppercase header names
(``X-LYRAWALLET``, ``X-LYRATIMESTAMP``, ``X-LYRASIGNATURE``).

Account creation
~~~~~~~~~~~~~~~~

.. important::

    Account creation requires the Derive web interface. The web UI deploys an
    ERC-4337 LightAccount via a gas-sponsored UserOperation. This step cannot be
    automated due to bot detection on the SIWE endpoint and paymaster access controls.

1. Visit https://testnet.derive.xyz/ (testnet) or https://derive.xyz/ (mainnet)
2. Connect your Ethereum wallet (MetaMask, etc.)
3. The interface will deploy your LightAccount and register the initial session key
4. Find your Derive Wallet address: Home → Developers → "Derive Wallet"

Getting started
~~~~~~~~~~~~~~~

Once your account exists via the web interface, use the session key from the
developer page to authenticate API requests:

.. code-block:: python

    from eth_account import Account
    from eth_defi.derive.authentication import DeriveApiClient
    from eth_defi.derive.account import fetch_account_collaterals

    # Use credentials from the Derive web interface developer page
    client = DeriveApiClient(
        owner_account=Account.from_key("0x..."),        # Owner wallet private key
        derive_wallet_address="0x...",                    # From developer page
        session_key_private="0x...",                      # From developer page
        is_testnet=True,
    )

    # Fetch account data
    collaterals = fetch_account_collaterals(client)
    for col in collaterals:
        print(f"{col.token}: {col.available}")

Environment variables
~~~~~~~~~~~~~~~~~~~~~

For testing, set these environment variables:

.. code-block:: bash

    # Owner wallet private key (from web UI wallet)
    DERIVE_OWNER_PRIVATE_KEY=0x...

    # Session key private key (from testnet developer page)
    DERIVE_SESSION_PRIVATE_KEY=0x...

    # Derive wallet address (from testnet developer page)
    DERIVE_WALLET_ADDRESS=0x...

Finding your private key
^^^^^^^^^^^^^^^^^^^^^^^^

``DERIVE_OWNER_PRIVATE_KEY`` is the private key of the Ethereum wallet you used to
connect to the Derive web interface. To export it:

- **MetaMask**: Account menu → "Account details" → "Show private key" → enter password
- **Rabby**: Account address → three-dot menu → "Export Private Key" → enter password
- **Other wallets**: Look for "Export private key" in account/security settings

``DERIVE_SESSION_PRIVATE_KEY`` and ``DERIVE_WALLET_ADDRESS`` are found on the Derive
web interface under Home → Developers.


Links
~~~~~

- `Listing <https://tradingstrategy.ai/vaults/protocols/derive>`__
- `Derive.xyz Platform <https://www.derive.xyz/>`__
- `Testnet Interface <https://testnet.derive.xyz/>`__
- `API Documentation <https://docs.derive.xyz/>`__
- `Funding rate history endpoint <https://docs.derive.xyz/api-reference/market-data/publicget_funding_rate_history>`__
- `All instruments endpoint <https://docs.derive.xyz/api-reference/market-data/publicget_all_instruments>`__
- `Manual Onboarding Guide <https://docs.derive.xyz/reference/onboard-manually>`__
- `Python Signing SDK <https://github.com/derivexyz/v2-action-signing-python>`__
- `Derive Chain Explorer <https://explorer.derive.xyz/>`__
- `Gnosis Safe on Derive guide <https://derivexyz.notion.site/Manual-Gnosis-safe-onboarding-24503b51517e80e1b75ef0db0096f6ff>`__

API modules
~~~~~~~~~~~

.. autosummary::
   :toctree: _autosummary_derive
   :recursive:

   eth_defi.derive.api
   eth_defi.derive.historical
   eth_defi.derive.onboarding
   eth_defi.derive.session
   eth_defi.derive.authentication
   eth_defi.derive.account
   eth_defi.derive.constants
