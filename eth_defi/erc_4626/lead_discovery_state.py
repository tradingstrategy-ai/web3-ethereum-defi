"""Persist and validate the bounded cache for vault lead discovery.

The state documents in this module intentionally contain only cache provenance.
The vault metadata pickle remains the authoritative store for discovered leads
and their extracted metadata.
"""

import ast
import datetime
import hashlib
import inspect
import json
import textwrap
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from atomicwrites import atomic_write

from eth_defi.erc_4626 import classification
from eth_defi.erc_4626.classification import create_vault_classifier_signature
from eth_defi.erc_4626.discovery_base import get_vault_discovery_events
from eth_defi.erc_4626.vault_protocol.pallas.constants import PALLAS_HARDCODED_LEADS

LEAD_DISCOVERY_STATE_SCHEMA_VERSION = 1
DEFAULT_LEAD_DISCOVERY_STATE_TIMEOUT = datetime.timedelta(days=7)

# Bump this whenever a change alters values persisted by create_vault_scan_record()
# or its protocol adapters.  The discovery cursor alone cannot detect those
# changes, but existing rows must be regenerated before they are exported.
# Values in the 30-day tier have their own deadline. A repair to those values
# uses a numbered migration or an explicit forced refresh.
# Version 7 refreshes stored Llama liquidity/utilisation using controller debt.
VAULT_METADATA_REFRESH_VERSION = 7

#: Whole-file signature from the deployed 21 December classifier. Return this
#: exact value while the reviewed rules and the chain's registry are equivalent.
LEGACY_VAULT_CLASSIFIER_SIGNATURE = "7ed0575f902b116ce714ec384612970c1c597587d431d4b35a36c6cea0e0ec1b"

#: Fingerprint of the executable classifier rules reviewed for compatibility.
_LEGACY_SHARED_RULES = "756209c52bcb930fa4b5cc9d14aa06490af777c088f013d31822acfad040bb7a"

#: Fingerprints of the equivalent registry for chains with scoped deployments.
_LEGACY_CHAIN_DEPLOYMENTS = {
    999: "23f780f956096ce11f91a6942ab29dfb53b928aea9b1ddf13fb833da9af86df1",
    42161: "3cab5f32d6f4c650d994960f8b099cb7e797a81433c64528db1b057d98fc0cf9",
}

#: Fingerprint for chains with no scoped deployments in the reviewed release.
_LEGACY_EMPTY_DEPLOYMENTS = "643d5437104296e21d906ecb15b2c96ad278f20cfc4af53b12bb6069bd853726"


def _remove_docstring(node: ast.AST) -> None:
    """Remove a module, function or class docstring before source hashing.

    The syntax tree already excludes comments. Removing the leading string
    literal also keeps documentation edits out of discovery cache keys.

    :param node:
        AST node whose first body statement may be a docstring.
    :return: None. The syntax tree is modified in place.
    """

    if not isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) or not node.body:
        return
    first_statement = node.body[0]
    if isinstance(first_statement, ast.Expr) and isinstance(first_statement.value, ast.Constant) and isinstance(first_statement.value.value, str):
        node.body.pop(0)


def hash_function_source(function: Callable[..., Any]) -> str:
    """Create a stable SHA-256 digest for Python function behaviour.

    The normalisation follows trade-executor's ``hash_function()`` helper: it
    hashes a dedented AST without docstrings or the function name. Source-less
    functions, such as cloudpickled callables, fall back to their bytecode.

    :param function:
        Callable whose implementation determines cache validity.
    :return:
        Full hexadecimal SHA-256 digest.
    """

    assert callable(function), f"Not a function: {function!r}"
    try:
        source = inspect.getsource(function)
    except OSError:
        return hashlib.sha256(function.__code__.co_code).hexdigest()

    source = textwrap.dedent(source)
    module = ast.parse(source)
    if len(module.body) != 1 or not isinstance(module.body[0], (ast.FunctionDef, ast.AsyncFunctionDef)):
        return hashlib.sha256(source.encode("utf-8")).hexdigest()

    function_node = module.body[0]
    function_node.name = ""
    for node in ast.walk(module):
        _remove_docstring(node)
    return hashlib.sha256(ast.dump(module, annotate_fields=False).encode("utf-8")).hexdigest()


@cache
def fetch_classifier_rules_digest() -> str:
    """Hash executable classifier rules once for this scanner process.

    The deployed module's AST includes common probe definitions, dispatch
    ordering and the global version for external dependency changes.
    Comments and docstrings do not change the digest. A new external input
    must be versioned globally unless its provenance is explicitly scoped.

    :return: Shared SHA-256 digest for all chain-specific classifier keys.
    """
    module = ast.parse(Path(classification.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(module):
        _remove_docstring(node)
    return hashlib.sha256(ast.dump(module, annotate_fields=False).encode()).hexdigest()


def create_chain_classifier_signature(chain_id: int) -> str:
    """Version the shared classifier rules and reviewed deployments for one chain.

    Reuse the deployed cache key for the reviewed compatible state. This keeps
    the original expiry and makes it possible to install this reader before
    the first deployment-only edit. The Pallas lead tuples are included because
    a newly seeded address must invalidate the outer receipt as well.

    :param chain_id: Verified chain ID of the scanner connection.
    :return: Cache key shared by discovery, classification and metadata.
    """
    deployments = sorted((address, feature.name) for (chain, address), feature in classification.CHAIN_SCOPED_VAULT_FEATURES.items() if chain == chain_id)
    leads = sorted((address, block, timestamp.isoformat()) for chain, address, block, timestamp in PALLAS_HARDCODED_LEADS if chain == chain_id)
    scoped = hashlib.sha256(json.dumps((deployments, leads), separators=(",", ":")).encode()).hexdigest()
    shared = fetch_classifier_rules_digest()
    if shared == _LEGACY_SHARED_RULES and scoped == _LEGACY_CHAIN_DEPLOYMENTS.get(chain_id, _LEGACY_EMPTY_DEPLOYMENTS):
        return LEGACY_VAULT_CLASSIFIER_SIGNATURE
    return hashlib.sha256(f"{shared}:{scoped}".encode()).hexdigest()


def create_lead_discovery_signature(enabled_chains: Iterable[tuple[str, str]], chain_id: int | None = None) -> tuple[str, dict[str, Any]]:
    """Create the cache signature from discovery, classification and metadata inputs.

    Scheduler and price-scan settings do not invalidate a lead cache. Metadata
    changes use an explicit version because adapter behaviour is not a direct
    dependency of the event-discovery function hash.
    Include the classifier signature so a newly supported protocol or chain
    reaches the inner classification cache immediately instead of waiting for
    the outer discovery cache to expire.

    :param enabled_chains:
        Iterable of ``(chain name, RPC environment variable)`` pairs for
        chains whose ``scan_vaults`` setting is enabled.
    :param chain_id: Verified chain of a live scanner receipt. Callers without
        a chain retain the global signature.
    :return:
        Full signature and the canonical mapping retained for diagnostics.
    """

    configuration = {
        "lead_detection_function_hash": hash_function_source(get_vault_discovery_events),
        "vault_classifier_signature": create_chain_classifier_signature(chain_id) if chain_id is not None else create_vault_classifier_signature(),
        "vault_metadata_refresh_version": VAULT_METADATA_REFRESH_VERSION,
        "enabled_chains": [{"name": name, "rpc_environment_variable": env_var} for name, env_var in sorted(enabled_chains)],
    }
    encoded = json.dumps(configuration, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest(), configuration


@dataclass(frozen=True, slots=True)
class LeadDiscoveryState:
    """Successful incremental lead and metadata refresh cache state for one EVM chain.

    The state records cache provenance only. The vault metadata database remains
    the authoritative store for discovered leads and extracted metadata.
    """

    #: Verified EVM chain identifier.
    chain_id: int

    #: Current discovery configuration signature.
    signature: str

    #: Canonical signature inputs retained for operator diagnostics.
    signature_configuration: dict[str, Any]

    #: Naive UTC timestamp when lead and metadata refresh persistence ended.
    completed_at: datetime.datetime

    #: Last block covered by the completed discovery.
    completed_block: int

    #: Earliest naive UTC metadata deadline. Older receipts and scans without
    #: completed observations fall back to the configured discovery timeout.
    next_metadata_refresh_at: datetime.datetime | None = None

    def as_dict(self) -> dict[str, Any]:
        """Serialise this state as a stable JSON document.

        :return:
            JSON-compatible cache envelope.
        """

        return {
            "schema_version": LEAD_DISCOVERY_STATE_SCHEMA_VERSION,
            "chain_id": self.chain_id,
            "signature": self.signature,
            "signature_configuration": self.signature_configuration,
            "completed_at": self.completed_at.isoformat(),
            "completed_block": self.completed_block,
            "next_metadata_refresh_at": self.next_metadata_refresh_at.isoformat() if self.next_metadata_refresh_at is not None else None,
        }


def get_lead_discovery_state_path(data_dir: Path, chain_id: int) -> Path:
    """Return the per-chain lead-discovery cache path.

    :param data_dir:
        Persistent vault-pipeline data directory.
    :param chain_id:
        Verified EVM chain identifier.
    :return:
        Per-chain JSON state filename.
    """

    return data_dir / f"lead-discovery-state-{chain_id}.json"


def load_lead_discovery_state(path: Path) -> tuple[LeadDiscoveryState | None, str | None]:
    """Load a cache state document without trusting malformed content.

    :param path:
        JSON state document to load.
    :return:
        Loaded state and ``None``, or ``None`` and a cache-miss reason.
    """

    if not path.exists():
        return None, "state file does not exist"
    try:
        document = json.loads(path.read_text())
        if document.get("schema_version") != LEAD_DISCOVERY_STATE_SCHEMA_VERSION:
            return None, "unknown state schema version"
        completed_at = datetime.datetime.fromisoformat(document["completed_at"])
        if completed_at.tzinfo is not None:
            return None, "state completion timestamp is not naive UTC"
        # This optional field is independent of the signature so a rollout
        # can continue using valid receipts written by earlier scanners.
        deadline = document.get("next_metadata_refresh_at")
        if deadline is not None:
            deadline = datetime.datetime.fromisoformat(deadline)
            if deadline.tzinfo is not None:
                return None, "metadata deadline is not naive UTC"
        state = LeadDiscoveryState(
            chain_id=int(document["chain_id"]),
            signature=str(document["signature"]),
            signature_configuration=dict(document["signature_configuration"]),
            completed_at=completed_at,
            completed_block=int(document["completed_block"]),
            next_metadata_refresh_at=deadline,
        )
    except (json.JSONDecodeError, KeyError, TypeError, ValueError, OSError) as e:
        return None, f"could not read state: {e}"
    return state, None


def validate_lead_discovery_state(
    state: LeadDiscoveryState,
    chain_id: int,
    signature: str,
    now: datetime.datetime,
    timeout: datetime.timedelta,
    *,
    has_metadata_cursor: bool,
    signature_configuration: dict[str, Any] | None = None,
) -> str | None:
    """Return a cache-miss reason or ``None`` for a valid state.

    A legacy all-chain signature can migrate to a chain-specific subset while
    preserving its original expiry, provided the classifier and metadata versions
    still match. Configuration changes otherwise invalidate the cache. An
    earlier metadata deadline takes precedence over the discovery timeout,
    so a classifier-only scan cannot postpone a due metadata read.

    :param state:
        Deserialised cache state.
    :param chain_id:
        Current verified EVM chain identifier.
    :param signature:
        Current discovery configuration signature.
    :param now:
        Current naive UTC time.
    :param timeout:
        Positive maximum cache age.
    :param has_metadata_cursor:
        Whether the metadata database recorded a completed cursor for this
        chain, including chains whose discovery found zero leads.
    :param signature_configuration:
        Current signature inputs for compatibility with a legacy broad signature.
    :return:
        ``None`` for a hit, otherwise a human-readable miss reason.
    """

    if state.chain_id != chain_id:
        return f"state chain id {state.chain_id} does not match {chain_id}"
    if state.signature != signature:
        old = state.signature_configuration
        current = signature_configuration
        compatible_legacy = current is not None and len(old.get("enabled_chains", [])) > 1 and all(old.get(key) == current.get(key) for key in ("lead_detection_function_hash", "vault_classifier_signature", "vault_metadata_refresh_version")) and all(chain in old["enabled_chains"] for chain in current.get("enabled_chains", []))
        if not compatible_legacy:
            return "lead discovery signature changed"
    if not has_metadata_cursor:
        return "vault metadata database has no discovery cursor"
    age = now - state.completed_at
    if age < datetime.timedelta(0):
        return "state completion time is in the future"
    if age >= timeout:
        return f"state expired after {age} (timeout {timeout})"
    if state.next_metadata_refresh_at is not None and now >= state.next_metadata_refresh_at:
        return "vault metadata refresh due"
    return None


def save_lead_discovery_state(state: LeadDiscoveryState, path: Path) -> None:
    """Atomically persist successful lead and metadata refresh state.

    :param state:
        Fully completed cache state to write.
    :param path:
        Destination JSON document.
    :return:
        None.
    """

    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(str(path), mode="w", overwrite=True) as output:
        json.dump(state.as_dict(), output, indent=2, sort_keys=True)
