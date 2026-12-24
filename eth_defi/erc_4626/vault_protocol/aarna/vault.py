"""aarnâ vault support.

aarnâ is an Agentic Onchain Treasury (AOT) protocol that uses AI agents to manage
DeFi complexity through programmable, transparent agent governance.
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier

from eth_defi.abi import get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626Vault

logger = logging.getLogger(__name__)

#: Verified, directly deployed âtvPTmax vault and its creation block.
AARNA_PENDLE_VAULT = "0xb9c1344105faa4681bc7ffd68c5c526da61f2ae8"
AARNA_PENDLE_VAULT_BLOCK = 23_880_943


class AarnaVault(ERC4626Vault):
    """aarnâ protocol vault support.

    aarnâ develops an Agentic Onchain Treasury (AOT), a fully autonomous onchain treasury
    that allocates, rotates, and secures assets through programmable, transparent agent governance.
    The system uses AI agents to manage decentralised finance complexity.

    - Homepage: https://www.aarna.ai/
    - App: https://engine.aarna.ai/
    - Documentation: https://docs.aarna.ai/
    - Example vault (atvPTmax Token): https://etherscan.io/address/0xb9c1344105faa4681bc7ffd68c5c526da61f2ae8

    The vault uses a queue-based settlement system with multi-adapter strategy coordination.
    """

    def has_custom_fees(self) -> bool:
        """Deposit/withdrawal fees."""
        return False

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the configured minimum for the verified âtvPTmax vault.

        `BaseVault.deposit() <https://sourcify.dev/server/v2/contract/1/0xb9c1344105faa4681bc7ffd68c5c526da61f2ae8?fields=sources>`__
        compares the raw denomination-token amount directly with
        ``minDeposit()`` before calling the inherited ERC-4626 deposit.

        :param block_identifier: Block at which the configuration is read.
        :return: Decimal denomination-token amount, or ``None`` outside the
            reviewed deployment.
        """
        if self.chain_id != 1 or self.vault_address.lower() != AARNA_PENDLE_VAULT:
            return None
        if block_identifier == "earliest" or (isinstance(block_identifier, int) and block_identifier < AARNA_PENDLE_VAULT_BLOCK):
            return None

        contract = get_deployed_contract(self.web3, "aarna/BaseVault.json", self.address)
        raw_minimum = contract.functions.minDeposit().call(block_identifier=block_identifier)
        token = self.denomination_token
        return token.convert_to_decimals(raw_minimum) if token else None

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Fee information not publicly documented."""
        return None

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Fee information not publicly documented."""
        return None

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Lock-up period not documented.

        The vault has a queue-based withdrawal system which may introduce delays.
        """
        return None

    def get_link(self, referral: str | None = None) -> str:
        """Link to the aarnâ app."""
        return "https://engine.aarna.ai/"
