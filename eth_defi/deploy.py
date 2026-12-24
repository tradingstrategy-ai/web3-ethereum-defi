"""Deploy any precompiled contract.

`See Github for available contracts <https://github.com/tradingstrategy-ai/web3-ethereum-defi/tree/master/eth_defi/abi>`_.
"""

from pathlib import Path
from shutil import which
from typing import Dict, TypeAlias, Union

from eth_account.signers.local import LocalAccount
from eth_typing import HexAddress
from hexbytes import HexBytes
from pytz.reference import Local
from web3 import Web3
from web3.contract import Contract

from eth_defi.abi import ZERO_ADDRESS, get_contract, get_contract_with_forge_libraries
from eth_defi.chain import CONTRACT_DEPLOYMENT_TIMEOUT
from eth_defi.hotwallet import HotWallet
from eth_defi.tx import get_tx_broadcast_data

#: Default library addresses for deploying guard contracts (SimpleVaultV0, TradingStrategyModuleV0).
#:
#: All external Forge libraries are linked to :data:`~eth_defi.abi.ZERO_ADDRESS`
#: so the bytecode resolves cleanly.  Tests that exercise a specific library
#: should override the relevant entry with the real deployed address.
GUARD_LIBRARIES: dict[str, str] = {
    "CowSwapLib": ZERO_ADDRESS,
    "GmxLib": ZERO_ADDRESS,
    "HypercoreVaultLib": ZERO_ADDRESS,
    "LagoonLib": ZERO_ADDRESS,
    "ERC4626Lib": ZERO_ADDRESS,
    "MorphoLib": ZERO_ADDRESS,
    "LighterLib": ZERO_ADDRESS,
    "UniswapLib": ZERO_ADDRESS,
    "VeloraLib": ZERO_ADDRESS,
}

#: Forge ``--libraries`` source paths for the **guard** project.
#:
#: Maps library name to ``source_path:LibraryName`` as seen by the compiler.
GUARD_FORGE_LIBRARY_SOURCES: dict[str, str] = {
    "CowSwapLib": "src/lib/CowSwapLib.sol:CowSwapLib",
    "GmxLib": "src/lib/GmxLib.sol:GmxLib",
    "HypercoreVaultLib": "src/lib/HypercoreVaultLib.sol:HypercoreVaultLib",
    "LagoonLib": "src/lib/LagoonLib.sol:LagoonLib",
    "ERC4626Lib": "src/lib/ERC4626Lib.sol:ERC4626Lib",
    "MorphoLib": "src/lib/MorphoLib.sol:MorphoLib",
    "LighterLib": "src/lib/LighterLib.sol:LighterLib",
    "UniswapLib": "src/lib/UniswapLib.sol:UniswapLib",
    "VeloraLib": "src/lib/VeloraLib.sol:VeloraLib",
}

#: Forge ``--libraries`` source paths for the **safe-integration** project.
#:
#: The guard sources are referenced via ``../guard/src/`` because
#: ``remappings.txt`` maps ``@guard=../guard/src``.
SAFE_INTEGRATION_FORGE_LIBRARY_SOURCES: dict[str, str] = {
    "CowSwapLib": "../guard/src/lib/CowSwapLib.sol:CowSwapLib",
    "GmxLib": "../guard/src/lib/GmxLib.sol:GmxLib",
    "HypercoreVaultLib": "../guard/src/lib/HypercoreVaultLib.sol:HypercoreVaultLib",
    "LagoonLib": "../guard/src/lib/LagoonLib.sol:LagoonLib",
    "ERC4626Lib": "../guard/src/lib/ERC4626Lib.sol:ERC4626Lib",
    "MorphoLib": "../guard/src/lib/MorphoLib.sol:MorphoLib",
    "LighterLib": "../guard/src/lib/LighterLib.sol:LighterLib",
    "UniswapLib": "../guard/src/lib/UniswapLib.sol:UniswapLib",
    "VeloraLib": "../guard/src/lib/VeloraLib.sol:VeloraLib",
}


def deploy_vault_guard_libraries(web3: Web3, deployer: str | LocalAccount | HotWallet) -> dict[str, str]:
    """Deploy the vault calldata validator for standalone GuardV0 and SimpleVaultV0 deployments.

    :param web3: Chain on which the guard will execute.
    :param deployer: Account paying for the linked library.
    :return: Guard library addresses suitable for deploy_contract.
    """
    library = deploy_contract(web3, "guard/ERC4626Lib.json", deployer)
    return {**GUARD_LIBRARIES, "ERC4626Lib": library.address}


def build_guard_forge_libraries(
    library_addresses: dict[str, str] | None = None,
    project: str = "guard",
) -> dict[str, str]:
    """Build ``forge_libraries`` mapping for :py:func:`eth_defi.foundry.forge.deploy_contract_with_forge`.

    Returns a dict of ``"source_path:LibraryName" -> address`` suitable for the
    ``--libraries`` flag of ``forge create``.

    :param library_addresses:
        Overrides for specific libraries. Keys are library names
        (e.g. ``"CowSwapLib"``), values are deployed addresses.
        Libraries not listed default to :data:`~eth_defi.abi.ZERO_ADDRESS`.

    :param project:
        ``"guard"`` or ``"safe-integration"``, determines source paths.
    """
    sources = GUARD_FORGE_LIBRARY_SOURCES if project == "guard" else SAFE_INTEGRATION_FORGE_LIBRARY_SOURCES
    addresses = library_addresses or {}
    return {sources[name]: addresses.get(name, ZERO_ADDRESS) for name in sources}


#: Manage internal registry of deployed contracts
#:
#: Lower case address -> Contract mapping.
ContractRegistry: TypeAlias = Dict[str, Contract]


class ContractDeploymentFailed(Exception):
    """Did not get successful tx receipt from a deployment."""

    def __init__(self, tx_hash, msg):
        super().__init__(msg)
        self.tx_hash = tx_hash


def deploy_contract(
    web3: Web3,
    contract: Union[str, Contract],
    deployer: str | LocalAccount | HotWallet,
    *constructor_args,
    register_for_tracing=True,
    gas: int = None,
    confirm=True,
    libraries: dict[str, str] | None = None,
    confirmation_timeout: int | None = None,
) -> Contract | HexBytes:
    """Deploys a new contract from ABI file.

    A generic helper function to deploy any contract.

    Example:

    .. code-block:: python

        token = deploy_contract(web3, deployer, "ERC20Mock.json", name, symbol, supply)
        print(f"Deployed ERC-20 token at {token.address}")

    For contracts that require Forge library linking:

    .. code-block:: python

        # Deploy the library first, then link it
        lib = deploy_contract(web3, "guard/HypercoreVaultLib.json", deployer)
        vault = deploy_contract(
            web3,
            "guard/SimpleVaultV0.json",
            deployer,
            asset_manager,
            libraries={"HypercoreVaultLib": lib.address},
        )

        # Or link with zero address if the library is never called on this chain
        from eth_defi.abi import ZERO_ADDRESS

        vault = deploy_contract(
            web3,
            "guard/SimpleVaultV0.json",
            deployer,
            asset_manager,
            libraries={"HypercoreVaultLib": ZERO_ADDRESS},
        )

    If you need to verify the deployed contract use :py:func:`eth_defi.foundry.forge.deploy_contract_with_forge`.

    :param web3:
        Web3 instance

    :param contract:
        Contract file path as string or contract proxy class

    :param deployer:
        Deployer account.

        Either address (use ``construct_sign_and_send_raw_middleware``) or LocalAccount.

    :param constructor_args:
        Other arguments to pass to the contract's constructor

    :param register_for_tracing:
        Make the symbolic contract information available on web3 instance.

        See :py:func:`get_contract_registry`

    :param gas:
        Gas limit.

        If not set tries to estimate and probably may hit reverts when doing so.

    :param confirm:
        Confirm the contract deployment.

    :param libraries:
        Forge library linking addresses.
        Mapping of library name to deployed address for resolving
        ``__$<hash>$__`` placeholders in Forge-compiled bytecode.
        Use :py:data:`~eth_defi.abi.ZERO_ADDRESS` for libraries
        that are never called on the target chain.

    :raise ContractDeploymentFailed:
        In the case we could not deploy the contract.

    :return:
        Contract proxy instance or tx_hash if confirm=false.

    """
    if isinstance(contract, str):
        if libraries:
            Contract = get_contract_with_forge_libraries(web3, contract, libraries)
        else:
            Contract = get_contract(web3, contract)

        # Used in trace.py
        contract_name = contract.replace(".json", "")

    else:
        Contract = contract
        contract_name = None

    if isinstance(deployer, (HotWallet, LocalAccount)):
        # Normalise deployer to (nonce, LocalAccount).
        # HotWallet uses its internal nonce counter (avoids stale reads
        # from load-balanced RPCs); plain LocalAccount reads from chain.
        if isinstance(deployer, HotWallet):
            nonce = deployer.allocate_nonce()
            local_account = deployer.account
        else:
            nonce = web3.eth.get_transaction_count(deployer.address)
            local_account = deployer

        tx_params = {
            "from": local_account.address,
            "nonce": nonce,
            "chainId": web3.eth.chain_id,
        }
        if gas:
            tx_params["gas"] = gas
        tx_data = Contract.constructor(*constructor_args).build_transaction(tx_params)

        signed_tx = local_account.sign_transaction(tx_data)
        raw_bytes = get_tx_broadcast_data(signed_tx)
        tx_hash = web3.eth.send_raw_transaction(raw_bytes)
    else:
        # Delegate to test RPC
        tx_params = {"from": deployer}
        if gas:
            tx_params["gas"] = gas
        tx_hash = Contract.constructor(*constructor_args).transact(tx_params)

    if not confirm:
        return tx_hash

    if confirmation_timeout is None:
        confirmation_timeout = CONTRACT_DEPLOYMENT_TIMEOUT.get(web3.eth.chain_id, 120)

    tx_receipt = web3.eth.wait_for_transaction_receipt(tx_hash, timeout=confirmation_timeout)
    if tx_receipt["status"] != 1:
        raise ContractDeploymentFailed(tx_hash, f"Contract {contract_name} deployment failed with args {constructor_args}, tx hash is {tx_hash.hex()}")

    instance = Contract(address=tx_receipt["contractAddress"])

    if register_for_tracing:
        instance.name = contract_name
        register_contract(web3, tx_receipt["contractAddress"], instance)

    return instance


def get_or_create_contract_registry(web3: Web3) -> ContractRegistry:
    """Get a contract registry associated with a Web3 connection.

    - Only relevant for test sessions

    - Assumes one web3 instance per test

    - Useful to make traces symbolic in :py:mod:`eth_defi.trace`

    :param web3:
        Web3 test session

    :return:
        Mapping of address -> deployed contract instance
    """
    if not hasattr(web3, "contract_registry"):
        web3.contract_registry = {}

    return web3.contract_registry


def register_contract(web3, address: HexAddress, instance: Contract):
    """Register a contract for tracing.

    See :py:func:`deploy_contract`.
    """
    assert type(address) == str, f"address is {type(address)}, expected str"
    registry = get_or_create_contract_registry(web3)
    registry[address.lower()] = instance


def get_registered_contract(web3, address: str) -> Contract:
    """Get a contract that was deployed with the registry.

    - Resolve a symbolic contract information based on the contract address and our contract registry

    - See :py:func:`eth_defi.deploy.deploy_contract` how to deploy a registered contract

    Example:

    .. code-block:: python

         from eth_defi.deploy import get_registered_contract

         contract = get_registered_contract(web3, "0x1613beb3b2c4f22ee086b2b38c1476a3ce7f78e8")
         assert contract.name == "VaultSpecificGenericAdapter"

    :param address:
        Contract address as a hex string

    :return:
        The known Contract instance at the registry or `None` if the contract was not registered/deployed through registry mechanism.
    """
    assert type(address) == str
    registry = get_or_create_contract_registry(web3)
    return registry.get(address.lower())
