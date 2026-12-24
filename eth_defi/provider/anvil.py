"""Anvil integration.

.. _anvil:

`Anvil <https://github.com/foundry-rs/foundry/tree/master?tab=readme-ov-file#anvil>`__
is the local EVM node supplied by Foundry and used by the fork tests.
It can also serve as the backend for integration tests that would otherwise
use :class:`eth_tester.main.EthereumTester` or :mod:`eth_defi.ganache`.

:func:`launch_anvil` starts the local process and returns an
:class:`AnvilLaunch` handle. For a fork, the remote endpoint supplies
the state at the selected block. Transactions sent to the local endpoint
advance the fork independently.

.. code-block:: text

    test or worker -- transactions --> local Anvil
                                            |
                                     missing fork state
                                            |
                                            v
                                     upstream read RPC

:func:`snapshot` and :func:`revert` isolate successive jobs on a
reusable fork. The owner closes the launch handle when switching chains
or disposing of an unhealthy fork. See :mod:`eth_defi.vault.cost_worker`
for a caller that owns one such process per simulation worker.

Installing Anvil
----------------

.. code-block:: shell

    curl -L https://foundry.paradigm.xyz | bash
    PATH=~/.foundry/bin:$PATH
    foundryup  # Needs to be in path, or installation fails

This will install `foundryup`, `anvil` at `~/.foundry/bin` and adds the folder to your shell rc file `PATH`.

For more information see `Anvil reference <https://book.getfoundry.sh/reference/anvil/>`__.

See also :py:mod:`eth_defi.trace` for Solidity tracebacks using Anvil.

To measure how long a cold vs warm mainnet-fork setup takes for a given chain and
archive provider — e.g. to diagnose ``read_timeout`` fork-setup failures on CI
(the misleading "out of API credits" hint) — run
``scripts/measure-cold-fork-time.py``. See
:py:mod:`eth_defi.testing.anvil_fork_pool` (the shared-fork pattern and its
"Cold-fork read-timeout failures" section) for how to interpret the numbers: a
healthy cold fork completes in ~seconds, so a 60 s timeout means a slow or
rate-limited upstream, not an undersized timeout.

For the complete operator checklist, including provider cache misses, wedged
local Anvil processes, graceful-shutdown cache loss, and Foundry saved-state
compatibility, see the `Anvil failure modes
<https://github.com/tradingstrategy-ai/web3-ethereum-defi/blob/master/eth_defi/testing/README.md#anvil-failure-modes>`__
section in :file:`eth_defi/testing/README.md`. The observed Foundry-version
failures and the successful pinned-release combination are recorded in `PR
#1589 <https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1589>`__.

The integration was originally adapted from Brownie.
"""

import collections
import fcntl
import functools
import inspect
import json
import logging
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import warnings
from dataclasses import dataclass
from decimal import Decimal
from functools import wraps
from pathlib import Path
from subprocess import DEVNULL, PIPE
from typing import TYPE_CHECKING, Any, BinaryIO, Callable, Concatenate, Optional, ParamSpec, TextIO, Union

import psutil
import requests
import zstandard
from eth_typing import HexAddress
from requests.exceptions import ConnectionError as RequestsConnectionError
from web3 import Web3
from web3.contract import Contract
from web3.exceptions import ContractLogicError

from eth_defi.chain import get_foundry_network_name
from eth_defi.compat import create_http_provider
from eth_defi.provider.rpc_proxy import TRANSACTION_LOOKUP_METHODS, RPCProxy, RPCProxyConfig, start_rpc_proxy
from eth_defi.rpc_url import get_url_domain, redact_rpc_urls, register_rpc_url
from eth_defi.testing.rpc_cache import get_foundry_rpc_cache_dir
from eth_defi.utils import is_localhost_port_listening, shutdown_hard

if TYPE_CHECKING:
    from eth_defi.hotwallet import HotWallet

logger = logging.getLogger(__name__)

#: Prefix for the per-port advisory lock files shared by pytest-xdist workers.
#:
#: The files themselves are not reservations. ``fcntl.flock()`` associates the
#: reservation with an open file descriptor and the operating system releases
#: it automatically if a worker crashes. Lock files are deliberately retained:
#: unlinking a live lock file could let another worker create a new inode for
#: the same port and acquire an independent lock.
ANVIL_PORT_LOCK_FILE_PREFIX = "web3-ethereum-defi-anvil-port"

#: Maximum duration of one automatic Anvil proxy request to an upstream.
ANVIL_PROXY_MAX_ATTEMPT_TIMEOUT: float = 15.0

#: Keep the automatic proxy's full provider pass below Web3's 60-second
#: localhost read timeout. Explicit :class:`RPCProxyConfig` values are
#: preserved unchanged.
ANVIL_PROXY_TOTAL_TIMEOUT: float = 55.0

#: Seconds to wait for Anvil to exit cleanly (``SIGTERM``) before ``SIGKILL`` on
#: :meth:`AnvilLaunch.close`. Anvil flushes its fork RPC cache
#: (``~/.foundry/cache/rpc/<network>/<block>/storage.json``) only on a graceful
#: shutdown; a straight ``SIGKILL`` discards it, so without this the on-disk fork
#: cache never accumulates and CI keeps cold-fetching (and getting throttled).
#: The flush of a single block is fast; the bounded wait plus SIGKILL fallback
#: keeps teardown from hanging.
ANVIL_GRACEFUL_SHUTDOWN_TIMEOUT: float = 5.0


@functools.cache
def _supported_anvil_flags(cmd: str) -> frozenset[str]:
    """Return the optional fork-probe flags the installed Anvil accepts.

    Anvil >= 1.8 probes a fork upstream for a block access list
    (``eth_getBlockAccessList``) and for a nested Anvil (``anvil_nodeInfo``).
    Public providers reject or retry both, so forks launch with ``--no-bal``
    and ``--no-fork-node-info`` when available. Older releases reject the
    unknown flags, hence the capability check.

    :param cmd:
        Anvil executable.
    :return:
        Supported subset of ``{"--no-bal", "--no-fork-node-info"}``.
    """
    try:
        help_text = subprocess.run([cmd.split(" ")[0], "--help"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return frozenset()
    return frozenset(flag for flag in ("--no-bal", "--no-fork-node-info") if flag in help_text)


#: Gateway statuses the archive preflight retries within its attempt budget.
#: The local failover proxy returns 502 after every upstream attempt failed.
_TRANSIENT_GATEWAY_STATUSES = frozenset({502, 503, 504})

#: Environment variable capping how many upstream compute units per second a
#: forked Anvil spends (``anvil --compute-units-per-second``, default 330).
#: Several parallel fork workers sharing one provider key exceed the provider's
#: budget and get HTTP 429 replies, which stall Anvil mid-request; CI sets a
#: lower cap so cold reads queue locally instead of being rejected upstream.
ANVIL_COMPUTE_UNITS_PER_SECOND_ENV = "ANVIL_COMPUTE_UNITS_PER_SECOND"


def _fork_cache_paths(fork_url: str | None, fork_block_number: int | None, chain_id: int | None) -> tuple[Path, Path] | None:
    """Return the shared and per-endpoint Foundry fork cache files for a fork.

    Anvil 1.8 keys its fork RPC cache by endpoint:
    ``~/.foundry/cache/rpc/<network>/<block>/storage-<keccak256(fork_url)>.json``.
    Every launch here forks through a local failover proxy on a fresh port, so
    the per-endpoint file would never be reused and the committed seeds in the
    release-agnostic ``storage.json`` would never be read. The launch code
    therefore aliases ``storage.json`` to the endpoint file before Anvil starts
    (:func:`_seed_fork_cache_alias`) and merges it back after a graceful
    shutdown (:func:`_merge_fork_cache_alias`).

    :param fork_url:
        Exact ``--fork-url`` string given to Anvil.
    :param fork_block_number:
        Fixed fork block. Mutable-tip forks are not cacheable.
    :param chain_id:
        Upstream chain id, used to pick Foundry's network directory name.
    :return:
        ``(storage.json, storage-<hash>.json)`` paths, or ``None`` when the
        fork is not cacheable.
    """
    if not fork_url or not fork_block_number or chain_id is None:
        return None
    network = get_foundry_network_name(chain_id) or str(chain_id)
    cache_dir = get_foundry_rpc_cache_dir() / network / str(fork_block_number)
    digest = Web3.keccak(text=fork_url).hex().removeprefix("0x")
    return cache_dir / "storage.json", cache_dir / f"storage-{digest}.json"


def _fork_source_id(fork_url: str) -> str:
    """Compute Anvil 1.8's fork source identity for a single fork URL.

    Mirrors ``fork_source_id()`` in Anvil's
    `config.rs <https://github.com/foundry-rs/foundry/blob/master/crates/anvil/src/config.rs>`__:
    keccak256 over the length-prefixed list of fork URLs followed by the
    length-prefixed list of fork headers. We never pass ``--fork-header``.

    :param fork_url:
        Exact ``--fork-url`` string given to Anvil.
    :return:
        ``0x``-prefixed hex digest, as stored in the cache ``meta.source_id``.
    """
    url = fork_url.encode()
    encoded = (1).to_bytes(8, "big") + len(url).to_bytes(8, "big") + url + (0).to_bytes(8, "big")
    return "0x" + Web3.keccak(encoded).hex().removeprefix("0x")


def _seed_fork_cache_alias(fork_url: str | None, fork_block_number: int | None, chain_id: int | None) -> None:
    """Expose the shared ``storage.json`` fork cache under Anvil 1.8's endpoint name.

    See :func:`_fork_cache_paths`. The copy gets this launch's
    ``meta.source_id`` (see :func:`_fork_source_id`), otherwise Anvil 1.8
    rejects it as a cache for a different fork source. A missing shared cache
    or an existing endpoint file leaves the directory untouched.

    :param fork_url:
        Exact ``--fork-url`` string given to Anvil.
    :param fork_block_number:
        Fixed fork block.
    :param chain_id:
        Upstream chain id.
    """
    paths = _fork_cache_paths(fork_url, fork_block_number, chain_id)
    if paths is None:
        return
    shared, endpoint = paths
    if not shared.exists() or endpoint.exists():
        return
    try:
        data = _read_fork_cache(shared)
        # The shared file carries the source id of whichever proxy port last wrote it
        data.setdefault("meta", {})["source_id"] = _fork_source_id(fork_url)
        _write_fork_cache(endpoint, data)
    except (OSError, ValueError) as e:
        logger.warning("Could not alias fork cache %s to %s: %s", shared, endpoint.name, e)


#: zstd frame magic number; Anvil >= 1.8 compresses its fork cache files.
_ZSTD_MAGIC = bytes.fromhex("28b52ffd")


def _read_fork_cache(path: Path) -> dict:
    """Read a Foundry fork cache file, plain JSON or zstd-compressed.

    :param path:
        ``storage.json`` or ``storage-<hash>.json``.
    :return:
        Decoded cache with ``meta``, ``accounts``, ``storage`` and ``block_hashes``.
    :raise ValueError:
        If the file is not a valid cache.
    """
    raw = path.read_bytes()
    if raw[: len(_ZSTD_MAGIC)] == _ZSTD_MAGIC:
        try:
            raw = zstandard.ZstdDecompressor().decompressobj().decompress(raw)
        except zstandard.ZstdError as e:
            raise ValueError(f"Corrupt zstd fork cache {path}: {e}") from e
    data = json.loads(raw)
    if not isinstance(data, dict) or "accounts" not in data:
        raise ValueError(f"Unexpected fork cache layout in {path}")
    return data


def _write_fork_cache(path: Path, data: dict) -> None:
    """Atomically write a fork cache as zstd-compressed JSON, the Anvil 1.8 format.

    :param path:
        Destination cache file.
    :param data:
        Cache contents.
    """
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(zstandard.ZstdCompressor().compress(json.dumps(data).encode()))
    os.replace(tmp, path)


def _merge_fork_cache_alias(fork_url: str | None, fork_block_number: int | None, chain_id: int | None) -> None:
    """Fold Anvil 1.8's endpoint fork cache back into the shared ``storage.json``.

    Anvil loaded the shared cache through the alias, but on shutdown it writes
    only the entries this session touched. The endpoint file is therefore
    merged into the shared file as a union of accounts, storage slots and block
    hashes, then removed so per-port files do not accumulate. See
    :func:`_fork_cache_paths`.

    :param fork_url:
        Exact ``--fork-url`` string given to Anvil.
    :param fork_block_number:
        Fixed fork block.
    :param chain_id:
        Upstream chain id.
    """
    paths = _fork_cache_paths(fork_url, fork_block_number, chain_id)
    if paths is None:
        return
    shared, endpoint = paths
    if not endpoint.exists():
        return
    try:
        try:
            fresh = _read_fork_cache(endpoint)
        except ValueError as e:
            logger.warning("Discarding unreadable fork cache %s: %s", endpoint.name, e)
            endpoint.unlink()
            return
        # Workers for the same source block have different endpoint caches.
        # Hold the shared lock across the read and merge so each flush survives.
        with shared.with_suffix(".lock").open("a") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            merged: dict = {}
            if shared.exists():
                try:
                    merged = _read_fork_cache(shared)
                except ValueError as e:
                    logger.warning("Replacing unreadable shared fork cache %s: %s", shared, e)
                    merged = {}
            # The next alias rewrites ``source_id``, so the fresh metadata is enough
            merged["meta"] = fresh.get("meta", merged.get("meta", {}))
            for key in ("accounts", "block_hashes"):
                merged.setdefault(key, {}).update(fresh.get(key, {}))
            storage = merged.setdefault("storage", {})
            for address, slots in fresh.get("storage", {}).items():
                storage.setdefault(address, {}).update(slots)
            _write_fork_cache(shared, merged)
        endpoint.unlink()
    except OSError as e:
        logger.warning("Could not merge fork cache %s into %s: %s", endpoint.name, shared, e)


#: Per-thread state tracking the last used RPC index for multi-RPC fork URLs.
#: This is a workaround for test flakiness on CI: when multiple RPC endpoints
#: are available (space-separated in fork_url), each call to launch_anvil()
#: rotates to the next RPC endpoint instead of always using the first one.
#: This spreads the load across RPC providers and avoids repeatedly hitting
#: a flaky endpoint across multiple test fixtures.
_anvil_rpc_state = threading.local()

#: Serialise the first detection on a connection shared by scanner threads.
_anvil_detection_lock = threading.RLock()


@dataclass(slots=True, frozen=True)
class AnvilForkMetadata:
    """Metadata for a locally running Anvil JSON-RPC endpoint.

    This metadata lets later ``Web3`` objects created from only the local
    Anvil URL still report which upstream fork RPC providers Anvil was
    configured to use.

    :ivar chain_id:
        Chain id reported by the local Anvil instance after startup.

    :ivar upstream_rpc_urls:
        Original upstream RPC URLs passed to Anvil fork mode. If Anvil was
        started as a standalone local backend, this is empty.

    :ivar fork_block_number:
        Explicit fork block used for Anvil, if any.

    :ivar effective_fork_url:
        URL passed to Anvil as ``--fork-url``. With multiple upstreams this can
        be a local failover proxy URL instead of one of the upstream RPC URLs.
    """

    #: Chain id reported by the local Anvil instance after startup.
    chain_id: int | None

    #: Original upstream RPC URLs passed to Anvil fork mode.
    upstream_rpc_urls: tuple[str, ...]

    #: Explicit fork block used for Anvil, if any.
    fork_block_number: int | None

    #: URL passed to Anvil as ``--fork-url``.
    effective_fork_url: str | None


#: Protect the process-local Anvil metadata registry.
_anvil_launch_metadata_lock = threading.Lock()

#: Local Anvil JSON-RPC URL -> fork metadata.
#:
#: ``create_multi_provider_web3()`` often receives only
#: ``AnvilLaunch.json_rpc_url``. Without this registry, retry logs can only
#: show ``localhost:<port>`` and lose the upstream fork provider context.
#:
#: The returned :py:class:`AnvilLaunch` object is the canonical metadata source
#: for callers. This registry is a process-local mirror used to recover the same
#: metadata from a localhost URL later. HTTP providers receive a copied snapshot
#: for logging only.
_anvil_launch_metadata: dict[str, AnvilForkMetadata] = {}


@dataclass(slots=True)
class _AnvilPortLease:
    """Inter-process ownership lease for one candidate Anvil TCP port.

    ``find_free_port()`` historically performed a check-then-use operation:
    it checked that a port was not listening and returned the integer, but did
    not reserve it. Under ``pytest -n auto``, another worker could select and
    bind the same port before the first worker started Anvil. The losing
    worker could then mistake the winner's JSON-RPC server for its own process
    and, for example, receive Ethereum chain id ``1`` from an intended
    Arbitrum fork.

    This lease uses a stable, per-port ``fcntl.flock()`` lock shared by all
    local Python processes. The lock is held for the whole Anvil lifetime.
    Holding it beyond startup is inexpensive and makes ownership unambiguous:
    cooperative launchers never consider an active Anvil's port, even during
    the short interval before its TCP listener becomes observable.

    The lock is advisory. A non-cooperating process can still bind the TCP
    port, so the allocator also checks the actual listener state after taking
    the lock. Fork launches additionally verify the resulting chain id against
    the upstream RPC.

    See Python's `fcntl.flock() documentation
    <https://docs.python.org/3/library/fcntl.html#fcntl.flock>`__ for the
    advisory lock API and its relationship to the open file descriptor.
    """

    #: Localhost TCP port protected by the lease.
    port: int

    #: Stable advisory lock-file path. The file is intentionally never unlinked.
    path: Path

    #: Open descriptor whose lifetime controls the kernel lock.
    file: TextIO

    #: Guard repeated fixture cleanup and partially failed startup cleanup.
    released: bool = False

    def release(self) -> None:
        """Release this process's advisory port ownership.

        The method is idempotent because pytest fixture teardown can run after
        a partially failed setup. Closing the descriptor would release the
        lock by itself, but explicitly unlocking first documents the lifecycle
        and makes the port immediately available to another worker.
        """

        if self.released:
            return

        fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
        self.file.close()
        self.released = True
        logger.debug("Released Anvil port lease %d at %s", self.port, self.path)


def _try_reserve_anvil_port(port: int) -> _AnvilPortLease | None:
    """Try to obtain exclusive inter-process ownership of an Anvil port.

    The lock is acquired before checking whether the TCP port is listening.
    This ordering closes the race between cooperating xdist workers: only the
    lock owner may decide that the port is available and proceed to launch.

    :param port:
        Candidate localhost TCP port.

    :return:
        Live lease when both the advisory lock and TCP port are available, or
        ``None`` when another process owns or listens on the candidate.
    """

    lock_path = Path(tempfile.gettempdir()) / f"{ANVIL_PORT_LOCK_FILE_PREFIX}-{port}.lock"

    # ``a+`` creates the stable coordination inode when it does not exist and
    # never truncates it. No data is stored in the file; only its descriptor
    # and inode identity matter to ``flock()``.
    try:
        lock_file = lock_path.open("a+", encoding="utf-8")
    except PermissionError:
        # Shared CI hosts may retain a 0644 lock file created by another user.
        # That inode cannot coordinate this process, but it must not abort the
        # whole random candidate search. Treat the port as unavailable and let
        # the caller try another candidate.
        logger.debug("Cannot open Anvil port lock %s because it belongs to another user", lock_path)
        return None
    try:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock_file.close()
        logger.debug("Anvil port %d is leased by another process", port)
        return None

    # A non-cooperating program may already own the TCP port even though no
    # eth-defi worker holds its advisory lock. Release the lease and let the
    # caller try a different candidate in that case.
    if is_localhost_port_listening(port, "127.0.0.1"):
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
        lock_file.close()
        logger.debug("Anvil port %d has an existing listener", port)
        return None

    logger.debug("Reserved Anvil port %d using %s", port, lock_path)
    return _AnvilPortLease(port=port, path=lock_path, file=lock_file)


def _reserve_anvil_port(port: int | tuple[int, int] | tuple[int, int, int]) -> _AnvilPortLease:
    """Reserve an explicit port or choose a leased random port from a range.

    The tuple form matches the historical ``launch_anvil(port=...)`` contract.
    Both ``(minimum, maximum)`` and ``(minimum, maximum, attempts)`` are
    accepted, with an exclusive maximum and 20 attempts by default. Candidate
    selection remains random so parallel jobs spread across the range, while
    the per-port ``flock()`` makes the selection safe across processes.

    :param port:
        Explicit port number, ``(minimum, maximum)`` tuple, or
        ``(minimum, maximum, attempts)`` tuple.

    :return:
        Exclusive lease that must be retained until Anvil is shut down.

    :raise RuntimeError:
        If no candidate can be reserved within the configured attempt count.
    """

    if type(port) is int:
        lease = _try_reserve_anvil_port(port)
        if lease is None:
            raise RuntimeError(f"Cannot reserve explicit Anvil port {port}: it is leased or already listening")
        return lease

    match port:
        case (min_port, max_port):
            max_attempts = 20
        case (min_port, max_port, max_attempts):
            pass
        case _:
            raise ValueError(f"Invalid Anvil port tuple {port!r}: expected (minimum, maximum) or (minimum, maximum, attempts)")
    assert type(min_port) is int
    assert type(max_port) is int
    assert type(max_attempts) is int
    assert min_port < max_port, f"Invalid Anvil port range {min_port} - {max_port}"
    assert max_attempts > 0, f"Invalid Anvil port attempt count {max_attempts}"

    for _attempt in range(max_attempts):
        # Randomness only spreads concurrent workers across the candidate
        # range; the kernel lock, not unpredictability, provides exclusivity.
        candidate = random.randrange(start=min_port, stop=max_port)  # noqa: S311
        logger.info("Attempting to reserve port %d for Anvil", candidate)
        if lease := _try_reserve_anvil_port(candidate):
            return lease

    raise RuntimeError(f"Could not reserve an Anvil port with spec: {min_port} - {max_port}, {max_attempts} attempts")


def _get_anvil_launch_metadata(json_rpc_url: str) -> AnvilForkMetadata | None:
    """Return metadata for a locally launched Anvil endpoint.

    :param json_rpc_url:
        Local Anvil JSON-RPC URL.

    :return:
        Stored launch metadata, or ``None`` if this endpoint was not created by
        :py:func:`launch_anvil` in the current Python process.
    """

    with _anvil_launch_metadata_lock:
        return _anvil_launch_metadata.get(json_rpc_url)


def _create_default_anvil_proxy_config(provider_count: int, pre_fork_transaction_lookups: bool = False) -> RPCProxyConfig:
    """Create the bounded policy for automatic Anvil upstream failover.

    Automatic proxying tries every configured provider once without sleeping
    between distinct providers. Its full request budget stays below Web3's
    default 60-second localhost read timeout.

    ``switchover_log_level`` is raised to ``WARNING`` (the dataclass default is
    ``INFO``) so that every failover — the reason each upstream stalled or errored
    during a fork's cold init — is visible in CI. A fork test job runs pytest
    without ``--log-cli-level``, and pytest captures ``WARNING`` and above (from
    all threads, including this proxy's background server thread) into the failed
    test's "Captured log" section. At ``INFO`` the failover reasons are silently
    dropped, which is why a stalled cold fork previously surfaced only the local
    ``eth_chainId`` read timeout with no upstream diagnosis. See
    :mod:`eth_defi.provider.rpc_proxy` and ``scripts/measure-cold-fork-time.py``.

    :param provider_count:
        Number of usable upstream JSON-RPC providers.

    :param pre_fork_transaction_lookups:
        Forward transaction lookups by hash upstream, hedged across providers,
        instead of answering them locally with ``null``. See the
        ``pre_fork_transaction_lookups`` argument of :py:func:`launch_anvil`.

    :return:
        Bounded automatic proxy configuration.
    """
    assert provider_count >= 1, f"Anvil proxy needs at least one provider, got {provider_count}"
    # A single upstream still gets two bounded attempts so one slow reply does
    # not fail a fork; several upstreams get one attempt each.
    retries = max(provider_count, 2)
    per_provider_budget = ANVIL_PROXY_TOTAL_TIMEOUT / retries
    if per_provider_budget <= 10:
        # Requests applies the same value separately to connect and read when
        # both fit below its five-second connect cap.
        attempt_timeout = per_provider_budget / 2
    else:
        attempt_timeout = per_provider_budget - 5
    return RPCProxyConfig(
        timeout=min(ANVIL_PROXY_MAX_ATTEMPT_TIMEOUT, attempt_timeout),
        retries=retries,
        backoff=0.0,
        # Surface per-upstream failover reasons in CI (pytest captures WARNING+).
        switchover_log_level=logging.WARNING,
        # Anvil >= 1.8 forwards receipt polls for its own unmined transactions
        # upstream, in case the hash predates the fork. A test's transactions
        # are only ever mined by the fork itself, so answer null locally,
        # unless the test reads transactions mined before the fork block.
        local_null_methods=frozenset() if pre_fork_transaction_lookups else TRANSACTION_LOOKUP_METHODS,
        hedged_methods=TRANSACTION_LOOKUP_METHODS if pre_fork_transaction_lookups else frozenset(),
    )


def _get_proxy_client_timeout(proxy: RPCProxy, minimum_timeout: float) -> float:
    """Return a client timeout that permits one bounded proxy request.

    ``requests`` applies the upstream timeout to connection and response
    phases. Include both, retry sleeps and a small local response margin.

    :param proxy:
        Running proxy whose effective configuration determines the budget.

    :param minimum_timeout:
        Caller-configured lower bound for a non-proxied request.

    :return:
        Timeout in seconds.
    """
    config = proxy.config
    retry_sleep = sum(config.backoff * 1.5**attempt for attempt in range(max(config.retries - 1, 0)))
    upstream_attempt = min(config.timeout, 5.0) + config.timeout
    full_proxy_pass = config.retries * upstream_attempt + retry_sleep
    return max(minimum_timeout, full_proxy_pass + 1.0)


def _register_anvil_launch_metadata(
    json_rpc_url: str,
    metadata: AnvilForkMetadata,
) -> None:
    """Store metadata for a locally launched Anvil endpoint.

    :param json_rpc_url:
        Local Anvil JSON-RPC URL.

    :param metadata:
        Metadata copied from the canonical :py:class:`AnvilLaunch` values.
    """

    with _anvil_launch_metadata_lock:
        _anvil_launch_metadata[json_rpc_url] = metadata


def _unregister_anvil_launch_metadata(json_rpc_url: str) -> None:
    """Remove metadata for a closed Anvil endpoint.

    :param json_rpc_url:
        Local Anvil JSON-RPC URL.
    """

    with _anvil_launch_metadata_lock:
        _anvil_launch_metadata.pop(json_rpc_url, None)


#: HyperEVM mainnet/testnet chain ids.
#:
#: HyperEVM RPCs are special when forking with Anvil: asking Anvil to fork the
#: chain tip without an explicit ``--fork-block-number`` can fail even after
#: ``eth_blockNumber`` succeeded against the upstream RPC.
#:
#: The failure mode we have seen in production is:
#:
#: - Anvil launches with ``--fork-url <HyperEVM RPC>`` and no
#:   ``--fork-block-number``
#: - during genesis creation, Anvil asks the upstream RPC for the default Anvil
#:   deployer account state at ``latest``
#: - HyperEVM sometimes responds with HTTP 400 and JSON-RPC error
#:   ``{"message":"Unknown block","code":26}``
#: - Anvil aborts with ``Error: failed to create genesis``
#:
#: Because of this, HyperEVM forks must be pinned slightly behind the tip unless
#: the caller already supplied an explicit, known-good block number.
HYPEREVM_CHAIN_IDS: set[int] = {998, 999}

#: How many blocks behind the tip we pin HyperEVM Anvil forks by default.
#:
#: Four blocks matches the manual workaround already used by HyperEVM test
#: fixtures in this repository and keeps us away from the unstable chain tip
#: that can return ``Unknown block`` during Anvil genesis creation.
HYPEREVM_ANVIL_FORK_TIP_LATENCY = 4


class InvalidArgumentWarning(Warning):
    """Lifted from Brownie."""


class RPCRequestError(Exception):
    """Lifted from Brownie."""


class ArchiveNodeRequired(Exception):
    """RPC endpoint does not provide archive node access.

    This is raised when a fork test requires historical block access
    but the RPC endpoint only provides recent blocks.
    """

    def __init__(
        self,
        message: str,
        rpc_url: str | None = None,
        requested_block: int | None = None,
        available_block: int | None = None,
        response_headers: dict | None = None,
    ):
        if rpc_url:
            register_rpc_url(rpc_url)
        super().__init__(redact_rpc_urls(message))
        self.rpc_url = rpc_url
        self.requested_block = requested_block
        self.available_block = available_block
        self.response_headers = response_headers or {}


#: Mappings between Anvil command line parameters and our internal argument names
CLI_FLAGS = {
    "port": "--port",
    "host": "--host",
    "fork": "--fork-url",
    "fork_block_number": "--fork-block-number",
    "compute_units_per_second": "--compute-units-per-second",
    "no_bal": "--no-bal",
    "no_fork_node_info": "--no-fork-node-info",
    "hardfork": "--hardfork",
    "chain_id": "--chain-id",
    "default_balance": "--balance",
    "gas_limit": "--gas-limit",
    "block_time": "--block-time",
    "steps_tracing": "--steps-tracing",
    "code_size_limit": "--code-size-limit",
    "verbose": "-vvvvv",
}


def _launch(cmd: str, inherit_stdio: bool = False, **kwargs) -> tuple[psutil.Popen, list[str]]:
    """Launches the RPC client.

    Args:
        cmd: command string to execute as subprocess"""
    if kwargs.get("fork"):
        register_rpc_url(str(kwargs["fork"]))
    if sys.platform == "win32" and not cmd.split(" ")[0].endswith(".cmd"):
        if " " in cmd:
            cmd = cmd.replace(" ", ".cmd ", 1)
        else:
            cmd += ".cmd"
    cmd_list = cmd.split(" ")
    for key, value in [(k, v) for k, v in kwargs.items() if v]:
        try:
            if value is True or value is False:
                # GNU style flags like --step-tracing
                if value:
                    cmd_list.append(CLI_FLAGS[key])
            else:
                cmd_list.extend([CLI_FLAGS[key], str(value)])
        except KeyError:
            warnings.warn(
                f'Ignoring invalid commandline setting for anvil: "{key}".',
                InvalidArgumentWarning,
            )

    # USDC hack
    # Some contracts are too large to deploy when they are compiled unoptimized
    # TODO: Move to argument
    # cmd_list += ["--code-size-limit", "99999"]

    final_cmd_str = " ".join(cmd_list)
    logger.info("Launching anvil: %s", redact_rpc_urls(final_cmd_str))
    out = PIPE if inherit_stdio or sys.platform != "win32" else DEVNULL
    env = os.environ.copy()
    env["RUST_BACKTRACE"] = "1"  # Get tracebacks from crashed anvil
    process = psutil.Popen(cmd_list, stdin=DEVNULL, stdout=out, stderr=out, env=env)
    if inherit_stdio:
        # Transfer ownership to one forwarder per stream. Lifecycle helpers
        # must not concurrently consume these pipes via communicate/readlines.
        threads = []
        for pipe, destination in ((process.stdout, sys.stdout), (process.stderr, sys.stderr)):
            thread = threading.Thread(target=_forward_anvil_output, args=(pipe, destination), daemon=True, name="anvil-output")
            thread.start()
            threads.append(thread)
        process.stdout = process.stderr = None
        process._rpc_output_threads = threads
    elif out is PIPE:
        # Never leave Anvil writing into pipes nobody reads; see _DrainedPipe.
        process.stdout = _DrainedPipe(process.stdout)
        process.stderr = _DrainedPipe(process.stderr)
    return process, cmd_list


#: Most recent output lines kept per Anvil stream for shutdown diagnostics.
ANVIL_OUTPUT_TAIL_LINES = 2000


class _DrainedPipe:
    """Continuously drained child pipe that keeps only a bounded output tail.

    Anvil logs every request and transaction. When nothing reads its stdout
    and stderr pipes, a long-lived fork fills the 64 KiB pipe buffer, Anvil's
    logger blocks and the node stops answering JSON-RPC: localhost read
    timeouts and transactions that never receive a receipt. A daemon thread
    therefore consumes each pipe for the life of the process.

    The object offers the ``readlines()``, ``closed`` and ``close()`` subset
    that :py:func:`eth_defi.utils.shutdown_hard` uses, so shutdown logging and
    the returned output keep working with the most recent lines.

    :param pipe:
        Binary subprocess pipe owned by the drain thread from now on.
    """

    def __init__(self, pipe: BinaryIO):
        self._lines: collections.deque[bytes] = collections.deque(maxlen=ANVIL_OUTPUT_TAIL_LINES)
        self.closed = False
        self._thread = threading.Thread(target=self._drain, args=(pipe,), daemon=True, name="anvil-output-drain")
        self._thread.start()

    def _drain(self, pipe: BinaryIO) -> None:
        """Read the pipe until end of file, keeping the newest lines.

        :param pipe:
            Binary subprocess pipe.
        """
        try:
            for line in iter(pipe.readline, b""):
                self._lines.append(line)
        finally:
            pipe.close()

    def readlines(self, timeout: float = 5.0) -> list[bytes]:
        """Return the retained output tail once the process has closed the pipe.

        :param timeout:
            Seconds to wait for the drain thread to reach end of file.
        :return:
            Most recent output lines, oldest first.
        """
        self._thread.join(timeout)
        return list(self._lines)

    def close(self) -> None:
        """Mark the tail as consumed; the drain thread closes the real pipe."""
        self.closed = True


def _collect_exited_output(process: psutil.Popen) -> tuple[bytes | None, bytes | None]:
    """Return stdout and stderr of an exited Anvil for diagnostics.

    :param process:
        Anvil child process, with drained, inherited or raw pipes.
    :return:
        ``(stdout, stderr)``; ``None`` for a stream that was not captured.
    """
    if isinstance(process.stdout, _DrainedPipe) or isinstance(process.stderr, _DrainedPipe):
        return tuple(b"".join(stream.readlines()) if isinstance(stream, _DrainedPipe) else None for stream in (process.stdout, process.stderr))
    return process.communicate()


def _forward_anvil_output(pipe: BinaryIO, destination: TextIO) -> None:
    """Forward a child stream while removing registered RPC credentials.

    The forwarder exclusively owns and closes its pipe. It deliberately bypasses
    log levels so ``inherit_stdio`` continues to show live child output.

    :param pipe: Binary subprocess pipe owned by this thread.
    :param destination: Parent's corresponding text stream.
    :return: ``None``.
    """
    try:
        for line in pipe:
            destination.write(redact_rpc_urls(line.decode("utf-8", errors="replace")))
            destination.flush()
    finally:
        pipe.close()


def make_anvil_custom_rpc_request(web3: Web3, method: str, args: Optional[list] = None) -> Any:
    """Make a request to special named EVM JSON-RPC endpoint.

    - `See the Anvil custom RPC methods here <https://book.getfoundry.sh/reference/anvil/>`__.

    These methods address the local Anvil process. A timeout can therefore be
    caused by a wedged local process or, for a fork, by Anvil waiting for an
    uncached upstream reply. Use the `Anvil failure modes
    <https://github.com/tradingstrategy-ai/web3-ethereum-defi/blob/master/eth_defi/testing/README.md#anvil-failure-modes>`__
    section to classify the failure before retrying it.

    :param method:
        RPC endpoint name

    :param args:
        JSON-RPC call arguments

    :return:
        RPC result

    :raise RPCRequestError:
        In the case RPC method errors
    """

    if args is None:
        args = ()

    args = tuple(args)

    try:
        response = web3.provider.make_request(method, args)  # type: ignore
        if "result" in response:
            return response["result"]
    except (AttributeError, RequestsConnectionError):
        raise RPCRequestError("Web3 is not connected.")

    raise RPCRequestError(response["error"]["message"])


def _warm_up_fork_block(
    json_rpc_url: str,
    block_number: int,
    timeout: float = 60.0,
) -> None:
    """Warm up a forked block by forcing Anvil to fetch the full block body once.

    This issues ``eth_getBlockByNumber(block, true)`` against the local Anvil
    instance. On some forked networks this can be an expensive first-time read;
    doing it eagerly during startup helps move the cost from an arbitrary later
    contract interaction to a predictable warm-up phase.

    :param json_rpc_url:
        Local Anvil JSON-RPC URL.

    :param block_number:
        The block number to warm up.

    :param timeout:
        HTTP request timeout in seconds for the warm-up request.
    """
    payload = {
        "jsonrpc": "2.0",
        "method": "eth_getBlockByNumber",
        "params": [hex(block_number), True],
        "id": 1,
    }

    logger.info(
        "Warming up Anvil fork block %d with eth_getBlockByNumber(..., true)",
        block_number,
    )
    response = requests.post(json_rpc_url, json=payload, timeout=timeout)
    response.raise_for_status()
    data = response.json()
    if "error" in data:
        raise RPCRequestError(f"Anvil fork block warm-up failed: {data['error']}")

    result = data.get("result")
    if result is None:
        raise RPCRequestError(
            f"Anvil fork block warm-up returned no block for {block_number}",
        )

    tx_count = len(result.get("transactions", []))
    logger.info(
        "Anvil fork block %d warm-up completed with %d transactions",
        block_number,
        tx_count,
    )


@dataclass
class AnvilLaunch:
    """Control Anvil processes launched in the background.

    Comes with a helpful :py:meth:`close` method when it is time to put Anvil rest.

    The ``chain_id``, ``upstream_rpc_urls``, ``fork_block_number`` and
    ``effective_fork_url`` fields are the canonical launch metadata exposed to
    callers. The module-level metadata registry mirrors these values only so
    that later ``create_multi_provider_web3(launch.json_rpc_url)`` calls can
    attach the same context to retry diagnostics.

    A fixed ``fork_block_number`` does not make the fork independent of its
    archive provider: uncached replies and bootstrap checks can still be live
    RPC calls. A local ``ReadTimeout`` may therefore mean that Anvil is waiting
    for an upstream provider, that the local process is wedged, or that a
    saved-state/Foundry release combination is incompatible. See the
    `Anvil failure modes
    <https://github.com/tradingstrategy-ai/web3-ethereum-defi/blob/master/eth_defi/testing/README.md#anvil-failure-modes>`__
    section and `PR #1589
    <https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1589>`__.
    """

    #: Which port was bound by the Anvil
    port: int

    #: Used command-line to spin up anvil
    cmd: list[str]

    #: Where does Anvil listen to JSON-RPC
    json_rpc_url: str

    #: UNIX process that we opened
    process: psutil.Popen

    #: Chain id reported by the local Anvil instance after startup.
    chain_id: int | None = None

    #: Original upstream RPC URLs passed to Anvil fork mode.
    upstream_rpc_urls: tuple[str, ...] = ()

    #: Explicit fork block used for Anvil, if any.
    fork_block_number: int | None = None

    #: URL passed to Anvil as ``--fork-url``.
    effective_fork_url: str | None = None

    #: Optional JSON-RPC failover proxy sitting between Anvil and upstream RPCs.
    #: Automatically started by :py:func:`launch_anvil` when multiple RPCs are
    #: configured in space-separated ``fork_url`` and ``proxy_multiple_upstream``
    #: is not ``False``.
    #: See :py:mod:`eth_defi.provider.rpc_proxy`.
    proxy: "RPCProxy | None" = None

    #: Whether :py:meth:`close` should shut down the proxy.
    #: ``True`` when the proxy was created by :py:func:`launch_anvil`;
    #: ``False`` when the caller passed a pre-built
    #: :py:class:`~eth_defi.provider.rpc_proxy.RPCProxy` instance
    #: (caller is responsible for its lifecycle).
    _proxy_managed: bool = True

    #: Inter-process ownership of :py:attr:`port`.
    #:
    #: Keep this descriptor open for exactly as long as Anvil can answer on the
    #: port. This prevents another pytest-xdist worker from selecting the same
    #: candidate during startup or teardown.
    _port_lease: _AnvilPortLease | None = None

    def close(self, log_level: Optional[int] = None, block=True, block_timeout=30) -> tuple[bytes, bytes]:
        """Close the background Anvil process.

        If this instance owns the :py:class:`~eth_defi.provider.rpc_proxy.RPCProxy`
        (i.e. it was auto-created, not passed in by the caller), the proxy
        is shut down after Anvil exits and its per-provider statistics are
        logged. Port-lease release runs from nested ``finally`` blocks, so a
        shutdown or managed-proxy cleanup error cannot strand the lease until
        the Python worker exits.

        :param log_level:
            Dump Anvil messages to logging

        :param block:
            Block the execution until anvil is gone

        :param block_timeout:
            How long we wait for Anvil to exit before giving up.

        A graceful shutdown gives Anvil time to flush
        ``~/.foundry/cache/rpc/<network>/<block>/storage.json``. If the
        process does not exit within the bounded graceful-shutdown timeout,
        this method falls back to ``SIGKILL`` and the fork cache may be
        incomplete. See the `Anvil failure modes
        <https://github.com/tradingstrategy-ai/web3-ethereum-defi/blob/master/eth_defi/testing/README.md#anvil-failure-modes>`__
        section.

        :return:
            Anvil stdout and stderr as bytes.
        """
        try:
            stdout, stderr = shutdown_hard(
                self.process,
                log_level=log_level,
                block=block,
                block_timeout=block_timeout,
                check_port=self.port,
                # Let Anvil flush its fork RPC cache to disk before dying, so a
                # warm cache accumulates across runs (see the constant docstring).
                graceful_timeout=ANVIL_GRACEFUL_SHUTDOWN_TIMEOUT,
            )
            logger.info("Anvil shutdown %s", get_url_domain(self.json_rpc_url))
            _merge_fork_cache_alias(self.effective_fork_url, self.fork_block_number, self.chain_id)
            return stdout, stderr
        finally:
            # Cleanup must run even when shutdown diagnostics raise. Retaining
            # the advisory lease after Anvil has gone would not corrupt data,
            # but it would unnecessarily reduce the ports available to other
            # test workers until this Python process exits.
            _unregister_anvil_launch_metadata(self.json_rpc_url)
            try:
                if self.proxy is not None and self._proxy_managed:
                    self.proxy.close()
            finally:
                # Proxy shutdown has independent network/thread cleanup and may
                # itself raise. Port ownership must never leak because of that.
                if self._port_lease is not None:
                    self._port_lease.release()


@dataclass(slots=True)
class _AnvilStartupGuard:
    """Own partially constructed launch resources until startup succeeds.

    Anvil startup performs several independent operations after reserving a
    port: spawning the child, polling JSON-RPC, warming a fork, registering
    metadata and unlocking accounts. Any of these operations may raise an
    exception type that the launch code did not anticipate. Enumerating every
    transport, decoding and operating-system exception at each call site is
    brittle and previously left the child, managed proxy and port lease alive
    on less common failures.

    The public :py:func:`launch_anvil` function is wrapped with
    :py:func:`_guard_anvil_startup`. Until the function returns an
    :py:class:`AnvilLaunch`, this guard is the sole fallback owner for all
    resources created during startup. The wrapper catches even cancellation
    exceptions, cleans up without replacing the original error, and disarms
    the guard only after ownership has transferred to :class:`AnvilLaunch`.
    """

    #: Latest Anvil subprocess created by the current startup attempt.
    process: psutil.Popen | None = None

    #: Managed or caller-owned upstream failover proxy.
    proxy: Any | None = None

    #: Whether :py:attr:`proxy` was created by :py:func:`launch_anvil`.
    proxy_managed: bool = False

    #: Port lease retained across retry attempts.
    port_lease: _AnvilPortLease | None = None

    #: Local JSON-RPC URL whose metadata may have been registered.
    json_rpc_url: str | None = None

    #: Whether startup cleanup still owns the resources.
    armed: bool = True

    def cleanup(self) -> None:
        """Release every resource still owned by a failed startup.

        Cleanup errors are logged but never replace the exception that caused
        startup to fail. The lease is released last: cooperative launchers must
        not reuse the port until we have at least attempted to terminate the
        child process.

        :return:
            ``None`` after all applicable cleanup steps have been attempted.
        """

        if not self.armed:
            return

        self.armed = False

        if self.process is not None:
            try:
                # Do not wait for a port check here. A foreign listener may be
                # the reason startup failed, and waiting for a port not owned by
                # this child would mask the original exception for 30 seconds.
                shutdown_hard(self.process, log_level=logging.ERROR, block=False)
            except BaseException:
                logger.exception("Failed to terminate Anvil after a startup error")

        if self.json_rpc_url is not None:
            _unregister_anvil_launch_metadata(self.json_rpc_url)

        if self.proxy is not None and self.proxy_managed:
            try:
                self.proxy.close()
            except BaseException:
                logger.exception("Failed to close the managed RPC proxy after an Anvil startup error")

        if self.port_lease is not None:
            try:
                self.port_lease.release()
            except BaseException:
                logger.exception("Failed to release the Anvil port lease after a startup error")

    def disarm(self) -> None:
        """Transfer resource ownership to a returned :class:`AnvilLaunch`.

        :return:
            ``None`` after disabling fallback cleanup.
        """

        self.armed = False


_LaunchAnvilParameters = ParamSpec("_LaunchAnvilParameters")


def _guard_anvil_startup(
    func: Callable[Concatenate[_AnvilStartupGuard, _LaunchAnvilParameters], AnvilLaunch],
) -> Callable[_LaunchAnvilParameters, AnvilLaunch]:
    """Add exception-safe resource cleanup without changing the public API.

    The decorated implementation receives a private guard as its first
    positional argument. ``__signature__`` removes that implementation detail
    from introspection so Sphinx, IDEs and callers continue to see the original
    :py:func:`launch_anvil` parameters.

    :param func:
        Internal launch implementation accepting a startup guard first.

    :return:
        Public wrapper with the guard parameter removed.
    """

    @wraps(func)
    def wrapper(*args: _LaunchAnvilParameters.args, **kwargs: _LaunchAnvilParameters.kwargs) -> AnvilLaunch:
        startup_guard = _AnvilStartupGuard()
        try:
            launch = func(startup_guard, *args, **kwargs)
        except BaseException:
            startup_guard.cleanup()
            raise

        startup_guard.disarm()
        return launch

    parameters = tuple(inspect.signature(func).parameters.values())[1:]
    wrapper.__signature__ = inspect.signature(func).replace(parameters=parameters)  # type: ignore[attr-defined]
    wrapper.__annotations__.pop("_startup_guard", None)
    return wrapper


def _verify_archive_node_access(
    web3: Web3,
    rpc_url: str,
    fork_block_number: int,
    current_block: int,
    timeout: float = 3.0,
    max_attempts: int = 2,
) -> None:
    """Verify that the RPC endpoint can access historical blocks.

    Makes a test call to the fork block number to ensure the RPC
    provides archive node access. If the call fails, raises an
    informative exception with the response details available at the tested URL.

    .. note::

        This check is best-effort. It only tests ``eth_getBalance`` for
        ``address(0)`` at the historical block. Some non-archive RPCs return
        cached/stale success for simple balance queries but fail on full state
        lookups (account nonces, contract code). When this happens, our check
        passes but Anvil's genesis creation fails later with errors like:

        - ``state histories haven't been fully indexed yet``
        - ``state 0x... is not available``
        - ``missing trie node``

        These Anvil-side failures are caught separately in :py:func:`launch_anvil`
        by inspecting Anvil's stderr output and raising :py:class:`ArchiveNodeRequired`.

    :param web3:
        Web3 connection to test

    :param rpc_url:
        The RPC URL being tested (for error messages)

    :param fork_block_number:
        The historical block number we need to access

    :param current_block:
        The current block number of the chain

    :param timeout:
        Request timeout in seconds

    :param max_attempts:
        Maximum transport attempts. Direct probes retry a timeout or connection
        failure once; proxied probes use one attempt because the proxy already
        owns the bounded failover budget. RPC and archive-state errors are never
        retried here.

    :raises ArchiveNodeRequired:
        If the RPC cannot access the historical block
    """
    register_rpc_url(rpc_url)
    assert max_attempts >= 1

    # Try to get balance at the historical block - this is a cheap call
    # that will fail if the RPC doesn't have archive data
    test_address = "0x0000000000000000000000000000000000000000"

    try:
        # Make a direct HTTP request so we can retain response details.
        payload = {
            "jsonrpc": "2.0",
            "method": "eth_getBalance",
            "params": [test_address, hex(fork_block_number)],
            "id": 1,
        }
        for attempt in range(max_attempts):
            try:
                response = requests.post(
                    rpc_url,
                    json=payload,
                    timeout=timeout,
                    headers={"Content-Type": "application/json"},
                )
                if response.status_code in _TRANSIENT_GATEWAY_STATUSES and attempt + 1 < max_attempts:
                    # The local failover proxy answers HTTP 502 when every upstream
                    # attempt timed out. That is a transport failure of this probe,
                    # not evidence that the provider lacks archive state.
                    logger.warning(
                        "Archive access probe for %s at block %d got HTTP %d; retrying transport (%d/%d)",
                        get_url_domain(rpc_url),
                        fork_block_number,
                        response.status_code,
                        attempt + 2,
                        max_attempts,
                    )
                    continue
                break
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
                if attempt + 1 == max_attempts:
                    raise
                logger.warning(
                    "Archive access probe for %s at block %d failed with %s; retrying transport (%d/%d)",
                    get_url_domain(rpc_url),
                    fork_block_number,
                    type(e).__name__,
                    attempt + 2,
                    max_attempts,
                )
        response_headers = dict(response.headers)
        response_data = response.json()

        if not response.ok:
            raise ArchiveNodeRequired(
                f"RPC endpoint {rpc_url} returned HTTP {response.status_code} while checking block {fork_block_number:,}: {response_data}. Response headers: {json.dumps(response_headers, indent=2)}",
                rpc_url=rpc_url,
                requested_block=fork_block_number,
                available_block=current_block,
                response_headers=response_headers,
            )

        # A proxy reports exhausted upstreams as JSON-RPC errors. Treat every
        # error as a failed preflight; only some errors identify a missing
        # archive specifically.
        if "error" in response_data:
            error = response_data["error"]
            error_message = error.get("message", str(error))

            # Common error patterns for missing archive data
            if any(
                pattern in error_message.lower()
                for pattern in [
                    "block out of range",
                    "missing trie node",
                    "header not found",
                    "block not found",
                    "state not available",
                    "state histories haven't been fully indexed",
                    "pruned state",
                    "historical state not available",
                ]
            ):
                raise ArchiveNodeRequired(
                    f"RPC endpoint {rpc_url} does not provide archive access for block {fork_block_number:,}. Current block is {current_block:,}. Error: {error_message}. Response headers: {json.dumps(response_headers, indent=2)}",
                    rpc_url=rpc_url,
                    requested_block=fork_block_number,
                    available_block=current_block,
                    response_headers=response_headers,
                )
            raise ArchiveNodeRequired(
                f"RPC endpoint {rpc_url} returned an error while checking block {fork_block_number:,}: {error_message}. Response headers: {json.dumps(response_headers, indent=2)}",
                rpc_url=rpc_url,
                requested_block=fork_block_number,
                available_block=current_block,
                response_headers=response_headers,
            )

    except requests.exceptions.RequestException as e:
        # Network error - wrap with context
        raise ArchiveNodeRequired(
            f"Failed to verify archive access for {rpc_url} at block {fork_block_number:,}: {e}",
            rpc_url=rpc_url,
            requested_block=fork_block_number,
            available_block=current_block,
        ) from e

    # Check that the RPC has actually synced past our fork block.
    # This catches lagging/rate-limited nodes that report stale block heights.
    if current_block < fork_block_number:
        raise ArchiveNodeRequired(
            f"RPC endpoint {rpc_url} is behind: current block is {current_block:,} but fork requires block {fork_block_number:,}. The node may be lagging or rate-limited.",
            rpc_url=rpc_url,
            requested_block=fork_block_number,
            available_block=current_block,
            response_headers={},
        )

    logger.debug("Archive node access verified for %s at block %d", get_url_domain(rpc_url), fork_block_number)


def _select_safe_fork_block_number(
    web3: Web3,
    current_block: int,
    fork_block_number: int | None,
) -> int | None:
    """Choose a safer Anvil fork block for problematic chain tips.

    HyperEVM (chain ids 998 and 999) has a recurring failure mode when Anvil is
    asked to fork ``latest`` without an explicit ``--fork-block-number``.

    The upstream RPC can happily answer ``eth_blockNumber`` first, but a moment
    later Anvil's genesis creation may fail while reading account state from the
    same chain tip. The observed error chain looks like this:

    .. code-block:: text

        Error: failed to create genesis
        Context:
        - failed to get account for 0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266:
          HTTP error 400 with body:
          {"id":9,"jsonrpc":"2.0","error":{"message":"Unknown block","code":26}}

    This is not a historical archive-data problem. It is a chain-tip stability
    problem specific to HyperEVM RPCs. The most reliable mitigation is to pin
    the fork a few blocks behind the tip.

    If the caller already supplied ``fork_block_number``, we always respect it.
    Otherwise, HyperEVM forks are automatically pinned
    ``HYPEREVM_ANVIL_FORK_TIP_LATENCY`` blocks behind the reported tip.

    :param web3:
        Upstream RPC connection used for the smoke test.

    :param current_block:
        Latest block returned by ``eth_blockNumber`` from the upstream RPC.

    :param fork_block_number:
        Caller-supplied explicit fork block, if any.

    :return:
        Effective fork block number, or ``None`` if forking at ``latest`` is
        still safe for this chain.
    """
    if fork_block_number is not None:
        return fork_block_number

    chain_id = web3.eth.chain_id
    if chain_id in HYPEREVM_CHAIN_IDS:
        safe_fork_block = max(1, current_block - HYPEREVM_ANVIL_FORK_TIP_LATENCY)
        logger.info(
            "HyperEVM fork requested without explicit fork_block_number, pinning Anvil to block %d instead of chain tip %d to avoid upstream 'Unknown block' errors during genesis creation",
            safe_fork_block,
            current_block,
        )
        return safe_fork_block

    return None


@_guard_anvil_startup
def launch_anvil(
    _startup_guard: _AnvilStartupGuard,
    /,
    fork_url: Optional[str] = None,
    unlocked_addresses: list[Union[HexAddress, str]] = None,
    cmd="anvil",
    port: int | tuple[int, int] | tuple[int, int, int] = (19999, 29999, 25),
    block_time=0,
    launch_wait_seconds=20.0,
    attempts=3,
    hardfork: str | None = "cancun",
    gas_limit: Optional[int] = None,
    steps_tracing=False,
    test_request_timeout=3.0,
    fork_block_number: Optional[int] = None,
    log_wait=False,
    code_size_limit: int = None,
    rpc_smoke_test=True,
    verbose=False,
    inherit_stdio: bool = False,
    warm_up_block: bool = False,
    archive: bool = True,
    proxy_multiple_upstream: "RPCProxy | RPCProxyConfig | bool" = True,
    pre_fork_transaction_lookups: bool = False,
) -> AnvilLaunch:
    """Creates Anvil unit test backend or mainnet fork.

    - Anvil can be used as web3.py test backend instead of `EthereumTester`.
      Anvil offers faster execution and tracing - see :py:mod:`eth_defi.trace`.

    - Forking a mainnet is a common way to test against live deployments.
      This function invokes `anvil` command and tells it to fork a given JSON-RPC endpoint.

    When called, a subprocess is started on the background.
    To stop this process, call :py:meth:`eth_defi.anvil.AnvilLaunch.close`.

    This function waits `launch_wait_seconds` in order to `anvil` process to start
    and complete the chain fork.

    .. note::

        A fixed ``fork_block_number`` makes cache keys and test assertions
        reproducible, but it does not make the fork offline. Anvil still reads
        uncached state from the upstream archive. For failure classification and
        the required warm-cache workflow, see the `Anvil failure modes
        <https://github.com/tradingstrategy-ai/web3-ethereum-defi/blob/master/eth_defi/testing/README.md#anvil-failure-modes>`__
        section and `PR #1589
        <https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1589>`__.

    **Unit test backend**:

    - See `eth_defi.tests.enzyme.conftest <https://github.com/tradingstrategy-ai/web3-ethereum-defi/blob/master/tests/enzyme/conftest.py>`__ for an example
      how to use Anvil in your Python based unit test suite

    **Mainnet fork**: Here is an example that forks BNB chain mainnet and transfer 500 BUSD stablecoin to a test
    account we control:

    .. code-block:: python

        from eth_defi.anvil import fork_network_anvil
        from eth_defi.chain import install_chain_middleware
        from eth_defi.gas import node_default_gas_price_strategy


        @pytest.fixture()
        def large_busd_holder() -> HexAddress:
            # An onchain address with BUSD balance
            # Binance Hot Wallet 6
            return HexAddress(HexStr("0x8894E0a0c962CB723c1976a4421c95949bE2D4E3"))


        @pytest.fixture()
        def user_1() -> LocalAccount:
            # Create a test account
            return Account.create()


        @pytest.fixture()
        def anvil_bnb_chain_fork(request, large_busd_holder, user_1, user_2) -> str:
            # Create a testable fork of live BNB chain.
            mainnet_rpc = os.environ["BNB_CHAIN_JSON_RPC"]
            launch = fork_network_anvil(mainnet_rpc, unlocked_addresses=[large_busd_holder])
            try:
                yield launch.json_rpc_url
            finally:
                # Wind down Anvil process after the test is complete
                launch.close(log_level=logging.ERROR)


        @pytest.fixture()
        def web3(anvil_bnb_chain_fork: str):
            # Set up a local unit testing blockchain
            # https://web3py.readthedocs.io/en/stable/examples.html#contract-unit-tests-in-python
            web3 = Web3(HTTPProvider(anvil_bnb_chain_fork))
            # Anvil needs POA middleware if the parent chain needs POA middleware.
            install_chain_middleware(web3)
            web3.eth.set_gas_price_strategy(node_default_gas_price_strategy)
            return web3


        def test_anvil_fork_transfer_busd(web3: Web3, large_busd_holder: HexAddress, user_1: LocalAccount):
            # Forks the BNB chain mainnet and transfers from USDC to the user.

            # BUSD deployment on BNB chain
            # https://bscscan.com/token/0xe9e7cea3dedca5984780bafc599bd69add087d56
            busd_details = fetch_erc20_details(web3, "0xe9e7CEA3DedcA5984780Bafc599bD69ADd087D56")
            busd = busd_details.contract

            # Transfer 500 BUSD to the user 1
            tx_hash = busd.functions.transfer(user_1.address, 500 * 10**18).transact({"from": large_busd_holder})

            # Because Ganache has instamine turned on by default, we do not need to wait for the transaction
            receipt = web3.eth.get_transaction_receipt(tx_hash)
            assert receipt.status == 1, "BUSD transfer reverted"

            assert busd.functions.balanceOf(user_1.address).call() == 500 * 10**18

    `See the full example in tests source code <https://github.com/tradingstrategy-ai/web3-ethereum-defi/blob/master/tests/test_anvil.py>`_.

    If `anvil` refuses to terminate properly, you can kill a process by a port in your terminal:

    .. code-block:: shell

        # Kill any process listening to localhost:19999
        kill -SIGKILL $(lsof -ti:19999)

    See also

    - :py:func:`eth_defi.trace.assert_transaction_success_with_explanation`

    - :py:func:`eth_defi.trace.print_symbolic_trace`

    - :py:func:`create_anvil_snapshot_state`

    - :py:func:`reset_anvil_snapshot`

    .. note ::

        Looks like we have some issues Anvil instance lingering around even
        after `AnvilLaunch.close()` if scoped pytest fixtures are used.

        If you intentionally keep a fork alive across multiple tests, pair a
        module-scoped ``launch_anvil()`` / ``fork_network_anvil()`` fixture
        with :py:func:`create_anvil_snapshot_state` and
        :py:func:`reset_anvil_snapshot` so you can reset state cheaply between
        tests.

    :param cmd:
        Override `anvil` command. If not given we look up from `PATH`.

    :param fork_url:
        HTTP JSON-RPC URL of the network we want to fork.

        If not given launch an empty test backend.

    :param unlocked_addresses:
        List of addresses of which ownership we take to allow test code to transact as them

    :param port:
        Localhost port we bind for Anvil JSON-RPC.

        The tuple format is ``(minimum port, exclusive maximum port)`` or
        ``(minimum port, exclusive maximum port, reservation attempts)``.
        The two-element form retains its historical default of 20 attempts.

        A tuple makes parallel launches choose random candidates from the
        range. Each candidate is protected by a per-port ``fcntl.flock()``
        lease from immediately before Anvil starts until
        :py:meth:`AnvilLaunch.close` finishes. This closes the check-then-bind
        race where two ``pytest-xdist`` workers previously found the same port
        free and one worker then connected to the other worker's chain.

        The advisory lock coordinates eth-defi launchers on the same host. The
        allocator also rejects ports with an existing TCP listener, and fork
        startup checks that the child is still alive and that its chain id
        matches the upstream RPC. Together these checks fail closed instead of
        returning a JSON-RPC URL backed by an unrelated Anvil process.

        You can also specify an individual port.

    :param launch_wait_seconds:
        How long we wait anvil to start until giving up

    :param block_time:

        How long Anvil takes to mine a block. Default is zero:
        Anvil is in `automining mode <https://book.getfoundry.sh/reference/anvil/>`__
        and creates a new block for each new transaction.

        Set to `1` or higher so that you can poll the transaction as you would do with
        a live JSON-RPC node.

    :param attempts:
        How many attempts we do to start anvil.

        Anvil launch may fail without any output. This could be because the given JSON-RPC
        node is throttling your API requests. In this case we just try few more times
        again by killing the Anvil process and starting it again.

    :param gas_limit:
        Set the block gas limit.

    :param hardfork:
        EVM version to use

    :param steps_tracing:
        Enable Anvil step tracing.

        Needed to get structured logs.

        Only needed on GoEthereum style tracing, not needed for Parity style tracing.

        See https://book.getfoundry.sh/reference/anvil/

    :param test_request_timeout:
        Set the timeout for direct JSON-RPC readiness checks. With a failover
        proxy, bootstrap uses at least the proxy's complete bounded request
        budget so it can receive the fallback result.

    :param fork_block_number:
        Fork at a specific block height of the parent chain.

        If not given, fork at the latest block.
        Needs an archive node to work.

        HyperEVM is a special case: if the caller does not supply an explicit
        fork block, :py:func:`launch_anvil` automatically pins the fork a few
        blocks behind the tip. This avoids the recurring HyperEVM failure where
        Anvil aborts with ``Error: failed to create genesis`` because the
        upstream RPC responds with ``{"message":"Unknown block","code":26}``
        while resolving ``latest`` during genesis creation.

    :param code_size_limit:
        Maximum smart contract size.

    :param rpc_smoke_test:
        Check that the RPC is working before attempting to start Anvil

    :param log_wait:
        Display info-level logging while waiting for Anvil to start.

    :param verbose:
        Make Anvil the process dump a lot of output to stdout/stderr.

        See -vvvv https://getfoundry.sh/anvil/reference/anvil

    :param inherit_stdio:
        If ``True``, forward Anvil stdout/stderr live to the parent streams,
        shortening registered RPC URLs before displaying each line.

        This is useful in Docker and other supervised environments where you
        want Anvil logs to appear live in the container logs.

        .. warning ::

            When ``False`` (default), stdout/stderr are captured and only read
            when the process is shut down. If Anvil is very chatty, those pipe
            buffers can fill up and stall the subprocess.

    :param warm_up_block:
        If ``True`` and running in fork mode, eagerly call
        ``eth_getBlockByNumber(fork_block, true)`` against the freshly started
        local Anvil instance.

        This can move an expensive first fork hydration from an arbitrary later
        request to startup. It does not remove the cost, but it makes it happen
        once, predictably, before the caller starts using the node.

    :param archive:
        Check that the RPC endpoint provides archive node access.

        When True (default) and ``fork_block_number`` is specified,
        performs a smoke test to verify the RPC can access historical blocks.
        If the RPC cannot access the requested block, raises :py:class:`ArchiveNodeRequired`
        with response details from the tested endpoint.

    :param pre_fork_transaction_lookups:
        Set when the test reads transactions mined before the fork block,
        for example production transaction hashes from a replayed state file.

        By default the fork proxy answers ``eth_getTransactionReceipt`` and
        ``eth_getTransactionByHash`` itself with ``null``: Anvil >= 1.8 asks
        the upstream about every transaction it has not mined yet, a slow
        provider made that cost seconds per transaction, and a test's own
        transactions are only ever mined by the fork. With this flag the
        proxy instead sends those lookups to every upstream at once and
        keeps the first reply, so pre-fork transactions resolve. Ignored
        when ``proxy_multiple_upstream`` is an explicit config or proxy.

    :param proxy_multiple_upstream:
        Controls how multiple upstream RPC providers in ``fork_url`` are handled.

        **Background:** Anvil accepts only a single ``--fork-url`` and has no
        internal retry or failover logic. When the upstream is slow or
        rate-limited, Anvil hangs indefinitely. This parameter enables a
        transparent JSON-RPC proxy (:py:class:`~eth_defi.provider.rpc_proxy.RPCProxy`)
        that sits between Anvil and multiple upstreams, providing automatic
        failover, per-request timeouts, and diagnostics.

        The proxy is only relevant when ``fork_url`` contains multiple
        space-separated RPC URLs. With a single URL this parameter is ignored.

        Accepted values:

        - **``True``** (default) — automatically start a proxy with default
          settings when multiple RPCs are detected.  The proxy lifecycle is
          tied to :py:meth:`AnvilLaunch.close`: it starts before Anvil and
          shuts down (logging per-provider statistics) after Anvil exits.

        - **``False``** — disable the proxy entirely.  Falls back to the
          legacy behaviour of picking one RPC in round-robin order per
          ``launch_anvil()`` call, with no intra-session failover.

        - **An :py:class:`~eth_defi.provider.rpc_proxy.RPCProxyConfig` instance** —
          automatically start a proxy with custom settings.  Any fields not
          set explicitly use their dataclass defaults.  Example::

              from eth_defi.provider.rpc_proxy import RPCProxyConfig

              launch_anvil(
                  fork_url="https://rpc-a.example.com https://rpc-b.example.com",
                  proxy_multiple_upstream=RPCProxyConfig(
                      timeout=15.0,
                      retries=5,
                      auto_switch_request_count=50,
                  ),
              )

        - **An :py:class:`~eth_defi.provider.rpc_proxy.RPCProxy` instance** —
          use a proxy that you created yourself via
          :py:func:`~eth_defi.provider.rpc_proxy.start_rpc_proxy`.  Useful when
          you need full control over the proxy lifecycle or want to share a
          single proxy across multiple Anvil instances.  In this case
          ``launch_anvil`` does **not** manage the proxy lifecycle — you must
          call :py:meth:`~eth_defi.provider.rpc_proxy.RPCProxy.close` yourself.

        See :py:mod:`eth_defi.provider.rpc_proxy` for the full proxy API.

    :raises ArchiveNodeRequired:
        When ``archive=True`` and the RPC endpoint cannot access the requested
        historical block.
    """

    if fork_url:
        register_rpc_url(fork_url)
    attempts_left = attempts
    process = None
    final_cmd = None
    current_block = 0
    web3 = None

    if unlocked_addresses is None:
        unlocked_addresses = []

    # Give helpful error message
    anvil = shutil.which("anvil")
    assert anvil is not None, f"anvil command not in PATH {os.environ.get('PATH')}"

    # Preserve the requested port specification until upstream RPC validation
    # is complete. Reserving immediately would hold an otherwise usable port
    # while a remote smoke test is slow or retrying. The actual per-port lease
    # is acquired immediately before spawning Anvil below.
    port_spec = port
    if type(port_spec) is int:
        warnings.warn(f"launch_anvil(port={port_spec}) called - we recommend using the default random port range instead", DeprecationWarning, stacklevel=2)

    proxy = None
    available_rpcs = []
    upstream_rpc_urls: tuple[str, ...] = ()
    expected_chain_id: int | None = None
    # Track whether we manage the proxy lifecycle (True) or the caller does (False)
    proxy_managed = True

    if fork_url:
        # Multi-RPC syntax: filter out mev+ prefixed endpoints
        # (MEV-protected sequencer endpoints that don't support standard RPC calls).
        all_rpcs = [u for u in fork_url.split(" ") if u]
        available_rpcs = [u for u in all_rpcs if not u.startswith("mev+")]
        if not available_rpcs:
            available_rpcs = [u.replace("mev+", "", 1) for u in all_rpcs]
        upstream_rpc_urls = tuple(available_rpcs)
        # Every fork goes through the local proxy, also with a single upstream:
        # it answers Anvil >= 1.8's probe methods and unknown-hash transaction
        # lookups locally (see RPCProxyConfig.unsupported_methods and
        # RPCProxyConfig.local_null_methods), bounds each upstream attempt and
        # logs the reason whenever a cold read fails or stalls.
        if proxy_multiple_upstream is not False:
            if isinstance(proxy_multiple_upstream, RPCProxy):
                proxy = proxy_multiple_upstream
                proxy_managed = False
                cleaned_fork_url = proxy.url
                logger.info("Using caller-provided RPC proxy at %s", proxy.url)
            else:
                if isinstance(proxy_multiple_upstream, RPCProxyConfig):
                    config = proxy_multiple_upstream
                else:
                    config = _create_default_anvil_proxy_config(len(available_rpcs), pre_fork_transaction_lookups=pre_fork_transaction_lookups)
                proxy = start_rpc_proxy(available_rpcs, config=config, suppress_client_disconnect_errors=True)
                cleaned_fork_url = proxy.url
                logger.info("Started RPC failover proxy at %s for %d upstream providers", proxy.url, len(available_rpcs))
        else:
            if not hasattr(_anvil_rpc_state, "rpc_index"):
                _anvil_rpc_state.rpc_index = random.randint(0, len(available_rpcs) - 1)
            else:
                _anvil_rpc_state.rpc_index += 1
            rpc_index = _anvil_rpc_state.rpc_index % len(available_rpcs)
            cleaned_fork_url = available_rpcs[rpc_index]
            logger.info("Using Anvil at RPC endpoint %d/%d: %s", rpc_index + 1, len(available_rpcs), get_url_domain(cleaned_fork_url))
    else:
        cleaned_fork_url = None

    # From this point onwards the wrapper owns managed proxy cleanup until a
    # fully initialised AnvilLaunch is returned. Caller-provided proxies are
    # recorded for context but deliberately never closed by the guard.
    _startup_guard.proxy = proxy
    _startup_guard.proxy_managed = proxy_managed

    # Bootstrap calls must use the same failover proxy as Anvil. The Foundry
    # cache only serves Anvil's later historical reads, not this preflight.
    if fork_url and rpc_smoke_test:
        smoke_test_url = cleaned_fork_url
        smoke_test_timeout = _get_proxy_client_timeout(proxy, test_request_timeout) if proxy is not None else test_request_timeout
        web3 = Web3(create_http_provider(smoke_test_url, request_kwargs={"timeout": smoke_test_timeout}))
        # Will raise an exception if not working
        try:
            current_rpc_block = web3.eth.block_number
            # Record the upstream identity before launching the local fork.
            # The readiness check later compares against this value so a
            # localhost listener for a different chain is rejected instead of
            # being mistaken for the Anvil fork we intended to start.
            expected_chain_id = web3.eth.chain_id
        except Exception as e:
            raise ValueError(redact_rpc_urls(f"RPC smoke test failed for {smoke_test_url}: {e}")) from e

        fork_block_number = _select_safe_fork_block_number(
            web3=web3,
            current_block=current_rpc_block,
            fork_block_number=fork_block_number,
        )

        # If archive mode and fork_block_number specified, verify RPC can access historical blocks
        if archive and fork_block_number is not None:
            _verify_archive_node_access(
                web3=web3,
                rpc_url=smoke_test_url,
                fork_block_number=fork_block_number,
                current_block=current_rpc_block,
                # The preflight uses the same proxied request budget as the
                # smoke test, not the shorter direct-provider timeout.
                timeout=smoke_test_timeout,
                # The proxy owns the failover budget (two bounded attempts for a
                # single upstream, one per upstream otherwise), so probe it once.
                max_attempts=1 if proxy is not None else 2,
            )

    # Validate command options before taking a port lease. These assertions do
    # not need any local resource cleanup and must not retain a candidate port
    # when caller input is invalid.
    if fork_block_number:
        assert cleaned_fork_url, f"launch_anvil(): passed fork_block_number {fork_url} without JSON-RPC URL. Did you configure environment variables correctly?"

    if block_time not in (0, None):
        assert block_time > 0, f"Got bad block time {block_time}"

    # Acquire an inter-process lease only after remote RPC validation and
    # immediately before constructing the Anvil command. Unlike the previous
    # check-then-use allocator, this descriptor remains locked until
    # ``AnvilLaunch.close()`` has stopped the local listener.
    port_lease = _reserve_anvil_port(port_spec)
    _startup_guard.port_lease = port_lease
    port = port_lease.port
    url = f"http://localhost:{port}"

    # https://book.getfoundry.sh/reference/anvil/
    args = dict(
        port=port,
        fork=cleaned_fork_url,
        hardfork=hardfork,
        gas_limit=gas_limit,
        steps_tracing=steps_tracing,
        verbose=verbose,
    )

    if code_size_limit:
        args["code_size_limit"] = code_size_limit

    if fork_block_number:
        args["fork_block_number"] = fork_block_number

    if cleaned_fork_url:
        supported = _supported_anvil_flags(cmd)
        args["no_bal"] = "--no-bal" in supported
        args["no_fork_node_info"] = "--no-fork-node-info" in supported

    if cleaned_fork_url and os.environ.get(ANVIL_COMPUTE_UNITS_PER_SECOND_ENV):
        args["compute_units_per_second"] = int(os.environ[ANVIL_COMPUTE_UNITS_PER_SECOND_ENV])

    if block_time not in (0, None):
        args["block_time"] = block_time

    current_block = chain_id = None

    _seed_fork_cache_alias(cleaned_fork_url, fork_block_number, expected_chain_id)

    while attempts_left > 0:
        current_block = None
        chain_id = None
        process, final_cmd = _launch(
            cmd,
            inherit_stdio=inherit_stdio,
            **args,
        )
        _startup_guard.process = process

        # Wait until Anvil is responsive
        timeout = time.time() + launch_wait_seconds

        # Use shorter read timeout here - otherwise requests will wait > 10s if something is wrong
        web3 = Web3(create_http_provider(url, request_kwargs={"timeout": test_request_timeout}))
        while time.time() < timeout:
            try:
                # Fetch both identity values into temporary variables. Do not
                # mark the endpoint ready after only ``eth_blockNumber``
                # succeeds: if ``eth_chainId`` times out at the deadline, the
                # launch must fail closed rather than return ``chain_id=None``.
                observed_block = web3.eth.block_number
                observed_chain_id = web3.eth.chain_id
            except Exception as e:
                if log_wait:
                    logger.info("Anvil not ready, got exception %s", e)
                current_block = None
                chain_id = None
                time.sleep(0.1)
                continue

            current_block = observed_block
            chain_id = observed_chain_id

            # A successful HTTP response is not enough to prove that our child
            # owns this port. Before the fcntl lease existed, a child losing the
            # bind race could exit while another worker's Anvil answered these
            # requests. Never accept readiness from a dead subprocess.
            if process.poll() is not None:
                stdout, stderr = _collect_exited_output(process)
                # ``communicate()`` returns ``None`` streams when Anvil
                # inherited the parent's stdio. Normalise these only for
                # diagnostics so the intended startup error is preserved.
                stdout_tail = stdout[-500:] if stdout else b""
                stderr_tail = stderr[-500:] if stderr else b""
                raise RuntimeError(
                    redact_rpc_urls(f"Anvil process exited during startup while localhost:{port} answered JSON-RPC; possible foreign listener or bind failure. stdout={stdout_tail!r}, stderr={stderr_tail!r}"),
                )

            # The upstream smoke test establishes the fork identity. A mismatch
            # here means either a non-cooperating process captured the port or
            # the configured fork proxy contains mixed-chain endpoints. Both
            # cases are unsafe: returning this Web3 would let a test transact
            # against the wrong network state.
            if expected_chain_id is not None and chain_id != expected_chain_id:
                raise RuntimeError(
                    f"Anvil chain id mismatch at {url}: expected upstream chain {expected_chain_id}, but the local listener reported {chain_id}. Refusing to attach to a possible foreign Anvil process.",
                )
            break

        if current_block is None:
            logger.error("Could not read the latest block from anvil %s within %f seconds, shutting down and dumping output", get_url_domain(url), launch_wait_seconds)
            stdout, stderr = shutdown_hard(
                process,
                log_level=logging.ERROR,
                block=True,
                check_port=port,
            )
            # ``inherit_stdio=True`` makes shutdown return ``None`` streams.
            # Normalise them so diagnostics cannot mask the startup failure.
            stdout = stdout or b""
            stderr = stderr or b""

            # Check if Anvil failed because the RPC lacks archive data.
            #
            # _verify_archive_node_access() only tests eth_getBalance for address(0),
            # which some non-archive RPCs answer from cache. Anvil's genesis creation
            # needs full state access (account nonces, code) and fails with errors like:
            # - "state histories haven't been fully indexed yet" (node still syncing history)
            # - "state 0x... is not available" (pruned state)
            # - "missing trie node" (pruned state on geth-based nodes)
            # - "header not found" (block too old for the node)
            #
            # When we detect these patterns in Anvil stderr, we raise ArchiveNodeRequired
            # so callers get a clear error instead of a generic AssertionError.
            stderr_str = stderr.decode("utf-8", errors="replace") if isinstance(stderr, bytes) else str(stderr)
            archive_error_patterns = [
                "state histories haven't been fully indexed",
                "state is not available",
                "missing trie node",
                "header not found",
            ]
            # HyperEVM has a separate failure mode from missing archive state.
            # When Anvil forks HyperEVM at the chain tip, the upstream RPC may
            # answer HTTP 400 with JSON-RPC error {"message":"Unknown block","code":26}
            # while Anvil is creating genesis and requesting account state for
            # the default deployer address 0xf39F...92266. Anvil then exits with:
            #
            # - Error: failed to create genesis
            # - failed to get account for 0xf39F...92266: HTTP error 400 with body:
            #   {"id":9,"jsonrpc":"2.0","error":{"message":"Unknown block","code":26}}
            #
            # We avoid this pre-emptively by auto-pinning HyperEVM forks slightly
            # behind the tip, but keep this comment here because this stderr is
            # otherwise very confusing when seen in logs or CI output.
            if fork_block_number and any(p in stderr_str for p in archive_error_patterns):
                raise ArchiveNodeRequired(
                    f"Anvil failed to fork {cleaned_fork_url} at block {fork_block_number:,}: the RPC does not provide full archive state access. Anvil stderr: {stderr_str[:500]}",
                    rpc_url=cleaned_fork_url,
                    requested_block=fork_block_number,
                    available_block=locals().get("current_rpc_block"),
                    response_headers={},
                )

            if len(stdout) == 0:
                attempts_left -= 1
                if attempts_left > 0:
                    logger.info("anvil did not start properly, try again, attempts left %d", attempts_left)
                    continue

            raise AssertionError(f"Could not read block number from Anvil after the launch with command '{cmd}': at {url}, stdout is {len(stdout)} bytes, stderr is {len(stderr)} bytes")
        else:
            warm_up_target_block = fork_block_number if fork_url else None
            if warm_up_target_block is None and fork_url:
                warm_up_target_block = current_block

            if warm_up_block and warm_up_target_block is not None:
                try:
                    _warm_up_fork_block(url, warm_up_target_block)
                except Exception as e:
                    # Warm-up involves HTTP transport, response decoding and
                    # Web3 result validation. All ordinary failures are
                    # retryable; any final failure escapes to the startup guard
                    # for process, proxy and lease cleanup.
                    logger.error(
                        "Anvil fork block warm-up failed at block %d: %s",
                        warm_up_target_block,
                        e,
                    )
                    shutdown_hard(
                        process,
                        log_level=logging.ERROR,
                        block=True,
                        check_port=port,
                    )
                    attempts_left -= 1
                    if attempts_left > 0:
                        logger.info(
                            "Retrying Anvil launch after failed block warm-up, attempts left %d",
                            attempts_left,
                        )
                        continue

                    raise

            # We have a successful launch
            break
    # Use f-string for a thousand separator formatting
    logger.info("anvil forked network %d, the current block is %s, Anvil JSON-RPC is %s", chain_id, f"{current_block:,}", get_url_domain(url))

    fork_metadata = AnvilForkMetadata(
        chain_id=chain_id,
        upstream_rpc_urls=upstream_rpc_urls,
        fork_block_number=fork_block_number,
        effective_fork_url=cleaned_fork_url,
    )
    _startup_guard.json_rpc_url = url
    _register_anvil_launch_metadata(url, fork_metadata)

    # Perform unlock accounts for all accounts
    for account in unlocked_addresses:
        unlock_account(web3, account)

    return AnvilLaunch(
        port,
        final_cmd,
        url,
        process,
        chain_id=fork_metadata.chain_id,
        upstream_rpc_urls=fork_metadata.upstream_rpc_urls,
        fork_block_number=fork_metadata.fork_block_number,
        effective_fork_url=fork_metadata.effective_fork_url,
        proxy=proxy,
        _proxy_managed=proxy_managed,
        _port_lease=port_lease,
    )


def unlock_account(web3: Web3, address: str):
    """Make Anvil mainnet fork to accept transactions to any Ethereum account.

    This is even when we do not have a private key for the account.

    :param web3:
        Web3 instance

    :param address:
        Account to unlock
    """
    web3.provider.make_request("anvil_impersonateAccount", [address])  # type: ignore


def sleep(web3: Web3, seconds: int) -> int:
    """Call emv_increaseTime on Anvil"""
    make_anvil_custom_rpc_request(web3, "evm_increaseTime", [hex(seconds)])
    return seconds


def mine(web3: Web3, timestamp: Optional[int] = None, increase_timestamp: float = 0) -> None:
    """Mine one block on Anvil, optionally moving the chain clock forward.

    In its default automining mode Anvil mines a block when it receives a
    transaction, and then stops. Call this to give an earlier transaction more
    confirmations, or to pass a time lock. To get several confirmations, call it
    once for each block.

    :py:func:`eth_defi.confirmation.wait_and_broadcast_multiple_nodes` calls this
    while it waits on Anvil.
    :py:func:`eth_defi.confirmation.wait_transactions_to_complete` does not, so
    it times out if asked for confirmations that nothing else mines.

    Later blocks continue from the new time.

    :param web3:
        Web3 connection connected to Anvil JSON-RPC.

    :param timestamp:
        Unix timestamp of the new block, in seconds. Anvil refuses a value
        below the latest block's timestamp. Ignored if ``increase_timestamp``
        is above zero.

    :param increase_timestamp:
        Seconds to add to the latest block's timestamp.

    :raise ValueError:
        If Anvil refuses the timestamp.
    """

    if timestamp is None and not increase_timestamp:
        make_anvil_custom_rpc_request(web3, "evm_mine")
    elif increase_timestamp > 0:
        block = web3.eth.get_block(web3.eth.block_number)
        timestamp = int(block["timestamp"] + increase_timestamp)
        make_anvil_custom_rpc_request(web3, "evm_setNextBlockTimestamp", [timestamp])
        make_anvil_custom_rpc_request(web3, "evm_mine")
    else:
        make_anvil_custom_rpc_request(web3, "evm_mine", [timestamp])


def snapshot(web3: Web3) -> int:
    """Call evm_snapshot on Anvil"""
    return int(make_anvil_custom_rpc_request(web3, "evm_snapshot", []), 16)


@dataclass(slots=True)
class AnvilSnapshotState:
    """Mutable reset point for a shared Anvil backend.

    This helper is designed for pytest suites that keep one Anvil process
    alive across multiple tests and reset it cheaply using
    ``evm_snapshot`` / ``evm_revert`` instead of relaunching the fork each
    time.

    Use :py:func:`create_anvil_snapshot_state` to take the initial snapshot
    and :py:func:`reset_anvil_snapshot` to restore it between tests.

    .. note::

        Only use this pattern in **self-contained** test modules or conftest
        files where the ``web3`` fixture is not overridden by sibling modules.
        Placing an ``autouse=True`` restore fixture in a shared ``conftest.py``
        causes ``ScopeMismatch`` errors when other test modules in the same
        directory override ``web3`` with function scope (e.g. for a different
        chain). Additionally, module-scoped Anvil forks combined with repeated
        snapshot/revert cycles can hang on CI runners under ``pytest-xdist``
        parallel execution, likely due to Anvil process responsiveness
        degradation after many revert cycles. This is a local Anvil failure
        mode, distinct from an upstream provider timeout. See the `Anvil
        failure modes
        <https://github.com/tradingstrategy-ai/web3-ethereum-defi/blob/master/eth_defi/testing/README.md#anvil-failure-modes>`__
        section and `PR #1589
        <https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1589>`__.

    Example:

    .. code-block:: python

        import pytest

        from eth_defi.provider.anvil import AnvilSnapshotState, create_anvil_snapshot_state, reset_anvil_snapshot


        @pytest.fixture(scope="module")
        def deployed_state(web3, deploy_info) -> AnvilSnapshotState:
            # deploy_info is resolved first so the snapshot captures the
            # expensive post-deployment baseline
            return create_anvil_snapshot_state(web3)


        @pytest.fixture(autouse=True)
        def restore_deployed_state(web3, deployed_state) -> None:
            reset_anvil_snapshot(web3, deployed_state)
    """

    #: Latest reusable Anvil snapshot id.
    snapshot_id: int


def revert(web3: Web3, snapshot_id: int) -> bool:
    """Call evm_revert on Anvil

    https://book.getfoundry.sh/reference/anvil/

    :return:
        True if a snapshot was reverted
    """
    ret_val = make_anvil_custom_rpc_request(web3, "evm_revert", [snapshot_id])
    return ret_val


def create_anvil_snapshot_state(web3: Web3) -> AnvilSnapshotState:
    """Capture the current Anvil state for later reuse.

    This is the manual building block for snapshot-based fixtures. Call this
    once after the expensive setup you want to reuse, such as a mainnet fork or
    a full protocol deployment.

    See :py:class:`AnvilSnapshotState` for a pytest usage example.
    """

    return AnvilSnapshotState(snapshot_id=snapshot(web3))


def reset_anvil_snapshot(web3: Web3, state: AnvilSnapshotState) -> None:
    """Revert a shared Anvil backend to a stored snapshot and resave it.

    ``evm_revert`` consumes the snapshot it restores. Because of this, the
    helper immediately creates a new snapshot after each reset so the same
    :py:class:`AnvilSnapshotState` instance can be reused by the next test.

    See :py:class:`AnvilSnapshotState` for a pytest usage example.
    """

    reverted = revert(web3, state.snapshot_id)
    assert reverted, f"Snapshot revert failed {state.snapshot_id}"
    state.snapshot_id = snapshot(web3)


def dump_state(web3: Web3) -> str:
    """Serialise the current Anvil EVM state.

    Calls Anvil's ``anvil_dumpState`` custom RPC method. The returned text can
    be written to a ``*.anvilstate`` file and restored with
    :func:`load_state`. The saved-state format is tied to the Foundry/Anvil
    release that produced it; pair the file with the same pinned toolchain.

    See the `Anvil failure modes
    <https://github.com/tradingstrategy-ai/web3-ethereum-defi/blob/master/eth_defi/testing/README.md#anvil-failure-modes>`__
    section and `PR #1589
    <https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1589>`__.

    :param web3:
        Web3 connection to the local Anvil JSON-RPC endpoint.

    :return:
        Anvil's serialised EVM state.
    """
    return make_anvil_custom_rpc_request(web3, "anvil_dumpState")


def load_state(web3: Web3, state: str) -> Any:
    """Restore a serialised EVM state into Anvil.

    Calls Anvil's ``anvil_loadState`` custom RPC method with text returned by
    :func:`dump_state`. A timeout from this method is a local saved-state or
    Foundry/Anvil compatibility failure when the request is addressed to
    ``localhost``; retrying the upstream archive provider does not repair it.
    See the `Anvil failure modes
    <https://github.com/tradingstrategy-ai/web3-ethereum-defi/blob/master/eth_defi/testing/README.md#anvil-failure-modes>`__
    section and `PR #1589
    <https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1589>`__.

    :param web3:
        Web3 connection to the local Anvil JSON-RPC endpoint.

    :param state:
        Serialised state returned by :func:`dump_state`.

    :return:
        The raw result returned by Anvil's custom RPC method.
    """
    return make_anvil_custom_rpc_request(web3, "anvil_loadState", [state])


def set_balance(web3: Web3, address: str, raw_amount: int) -> int:
    """Call anvil_setBalance on Anvil"""

    assert type(raw_amount) == int

    # Call Anvil's custom RPC to set the balance
    web3.provider.make_request(
        "anvil_setBalance",
        [address, hex(raw_amount)],
    )


def invalidate_anvil_detection(web3: Web3) -> None:
    """Forget node-kind detection and the derived block-tip delay after reconnecting.

    Provider replacement is detected automatically; an operator restarting a
    different node behind an unchanged endpoint can invalidate explicitly.

    :param web3: Connection whose cached successful detection is discarded.
    :return: None.
    """
    with _anvil_detection_lock:
        web3.__dict__.pop("_eth_defi_anvil_detection", None)
        web3.__dict__.pop("_eth_defi_default_block_tip_latency", None)


def is_anvil(web3: Web3) -> bool:
    """Are we connected to Anvil node.

    Callers adapt behaviour for a real node or an Anvil simulation. Successful
    detection is cached per connection and provider identity; failed requests
    are retried on the next check.
    Use :py:func:`invalidate_anvil_detection` after restarting a local endpoint.

    This can be either

    - Mainnet work (chain id copied from the forked blockchain)

    - Anvil test backend

    See also :py:func:`launch_anvil`

    .. warning::

        This method will crash with Base mainnet sequencer:

        ``requests.exceptions.HTTPError: 403 Client Error: Forbidden for url: https://mainnet-sequencer.base.org/``.

    :param web3:
        Web3 connection instance to check

    :return:
        True if we think we are connected to Anvil
    """
    # Cache per connection and provider identity, never per chain ID: a fork
    # has the same chain ID as its remote upstream. Failed reads are not cached.
    provider = web3.provider
    identity = (provider, getattr(provider, "endpoint_uri", None))
    with _anvil_detection_lock:
        cached = getattr(web3, "_eth_defi_anvil_detection", None)
        if cached is not None and cached[0] == identity:
            return cached[1]
        result = "anvil/" in web3.client_version
        web3._eth_defi_anvil_detection = (identity, result)
        return result


def is_mainnet_fork(web3: Web3) -> bool:
    """Have we forked mainnet for this test.

    - Only relevant with :py:func:`is_anvil`

    :return:
        True if we think we are connected to a forked mainnet,
        False if we think we are a standalone local dev chain.
    """
    # Heurestics
    return web3.eth.block_number > 500_000


def create_fork_funded_wallet(
    web3: Web3,
    usdc_address: HexAddress,
    large_usdc_holder: HexAddress,
    usdc_amount=Decimal("10000"),
    eth_amount=Decimal("10"),
) -> "HotWallet":
    """On Anvil forked mainnet, create a wallet with some USDC funds.

    - Make a new private key account on a forked mainnet
    - Top this up with ETH and USDC from a large USDC holder
    """

    from eth_defi.hotwallet import HotWallet
    from eth_defi.middleware import construct_sign_and_send_raw_middleware_anvil
    from eth_defi.token import fetch_erc20_details
    from eth_defi.trace import assert_transaction_success_with_explanation

    assert large_usdc_holder.startswith("0x"), f"Large USDC holder address must start with 0x: {large_usdc_holder}"

    hot_wallet = HotWallet.create_for_testing(web3)
    logger.info("Creating a simulated wallet %s with USDC and ETH funding for testing", hot_wallet.address)

    # Fund with ETH
    tx_hash = web3.eth.send_transaction(
        {
            "from": web3.eth.accounts[0],
            "to": hot_wallet.address,
            "value": web3.to_wei(eth_amount, "ether"),
        }
    )
    assert_transaction_success_with_explanation(web3, tx_hash)

    # Picked on Etherscan
    # https://arbiscan.io/token/0xaf88d065e77c8cc2239327c5edb3a432268e5831#balances
    usdc = fetch_erc20_details(web3, usdc_address)

    forked_balance = usdc.fetch_balance_of(large_usdc_holder)
    assert forked_balance > 0, f"Large USDC holder {large_usdc_holder} does not have enough USDC balance on chain {web3.eth.chain_id}, needed {usdc_amount}, has {forked_balance}"

    tx_hash = usdc.transfer(hot_wallet.address, forked_balance).transact({"from": large_usdc_holder})
    assert_transaction_success_with_explanation(web3, tx_hash)

    # Inject web3 middleware for signign
    # GMX code uses legacy signer infrastructure
    web3.middleware_onion.add(construct_sign_and_send_raw_middleware_anvil(hot_wallet.account))

    assert usdc.fetch_balance_of(hot_wallet.address) > 0, "Simulated wallet did not receive USDC"
    assert web3.eth.get_balance(hot_wallet.address) > 0, "Simulated wallet did not receive ETH"

    return hot_wallet


#: Anvil default account #0 private key
ANVIL_PRIVATE_KEY = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"

#: Anvil default account #0 address
ANVIL_DEPLOYER = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"

#: Anvil default account #1 address (useful as a Safe owner)
ANVIL_OWNER_1 = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"

#: Anvil default account #2 address (useful as a Safe owner)
ANVIL_OWNER_2 = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"


#: Minimal ABI for reading balances in the Anvil funding helpers.
_ERC20_BALANCE_OF_ABI: list[dict] = [
    {
        "constant": True,
        "inputs": [{"name": "", "type": "address"}],
        "name": "balanceOf",
        "outputs": [{"name": "", "type": "uint256"}],
        "type": "function",
    }
]


class ERC20BalanceSlotNotFound(RuntimeError):
    """The Anvil probe could not locate a writable ERC-20 balance slot."""


def find_erc20_balance_slot(
    web3: Web3,
    token_address: HexAddress | str,
    holder_address: HexAddress | str,
) -> int:
    """Find the ERC-20 ``balanceOf`` mapping storage slot by brute force.

    Tries slots 0-19 using Anvil snapshots, which covers all common
    ERC-20 implementations (OpenZeppelin, Solmate, USDC proxy, etc.).

    .. note::

        Only works on Anvil forks, as it uses ``evm_snapshot``,
        ``evm_revert``, and ``anvil_setStorageAt`` RPC methods.

    :param web3:
        Web3 connected to an Anvil fork.

    :param token_address:
        ERC-20 token contract address.

    :param holder_address:
        Address whose balance slot to find.

    :return:
        Storage slot number (0-19).

    :raises ERC20BalanceSlotNotFound:
        If no matching slot is found in the first 20 slots.
    """
    token = web3.eth.contract(
        address=Web3.to_checksum_address(token_address),
        abi=_ERC20_BALANCE_OF_ABI,
    )
    test_amount = 10**18

    for slot in range(20):
        snapshot_id = snapshot(web3)
        key = Web3.solidity_keccak(
            ["uint256", "uint256"],
            [int(holder_address, 16), slot],
        )
        try:
            make_anvil_custom_rpc_request(
                web3,
                "anvil_setStorageAt",
                [
                    Web3.to_checksum_address(token_address),
                    "0x" + key.hex(),
                    "0x" + test_amount.to_bytes(32, "big").hex(),
                ],
            )
            balance = token.functions.balanceOf(Web3.to_checksum_address(holder_address)).call()
        finally:
            if not revert(web3, snapshot_id):
                raise RPCRequestError("Could not restore the ERC-20 balance-slot probe snapshot")
        if balance == test_amount:
            return slot

    raise ERC20BalanceSlotNotFound(f"Could not find balance slot for token {token_address}")


def fund_erc20_on_anvil(
    web3: Web3,
    token_address: HexAddress | str,
    recipient: HexAddress | str,
    amount: int,
) -> int | None:
    """Fund an address with ERC-20 tokens by directly setting Anvil storage.

    Auto-detects the ``balanceOf`` mapping slot using
    :func:`find_erc20_balance_slot`, then writes the amount directly
    to the token's storage. Tokens whose balances live outside a Solidity
    mapping at slots 0–19 fall back to :func:`set_erc20_balance_on_anvil`,
    which can leave a share-based balance a few raw units above ``amount``.

    Example — mint 1000 USDC on an Arbitrum Anvil fork:

    .. code-block:: python

        from eth_defi.provider.anvil import launch_anvil, fund_erc20_on_anvil
        from eth_defi.provider.multi_provider import create_multi_provider_web3
        from eth_defi.token import USDC_NATIVE_TOKEN, fetch_erc20_details

        anvil = launch_anvil(fork_url="https://arb1.arbitrum.io/rpc")
        web3 = create_multi_provider_web3(anvil.json_rpc_url)

        chain_id = web3.eth.chain_id  # 42161
        usdc_address = USDC_NATIVE_TOKEN[chain_id]
        usdc = fetch_erc20_details(web3, usdc_address)

        recipient = "0xYourAddress..."
        fund_erc20_on_anvil(
            web3,
            usdc_address,
            recipient,
            usdc.convert_to_raw(1000),  # 1000 USDC
        )

        balance = usdc.fetch_balance_of(recipient)
        assert balance == 1000

    :param web3:
        Web3 connected to an Anvil fork.

    :param token_address:
        ERC-20 token contract address.

    :param recipient:
        Address to receive the tokens.

    :param amount:
        Token amount in raw wei.

    :return:
        The storage slot that was written to, or ``None`` when the fallback
        found the balance word another way.

    :raises ERC20BalanceSlotNotFound:
        If neither method finds a storage word that gives the balance.
    """
    try:
        slot = find_erc20_balance_slot(web3, token_address, recipient)
    except ERC20BalanceSlotNotFound:
        # Upgradeable proxies, ERC-7201 namespaces, Vyper mappings and packed
        # or share-based words need the access-list probe.
        set_erc20_balance_on_anvil(web3, token_address, recipient, amount)
        logger.info("Funded %s with %d tokens (wei) at %s via the access-list balance probe", recipient, amount, token_address)
        return None
    make_anvil_custom_rpc_request(
        web3,
        "anvil_setStorageAt",
        [
            Web3.to_checksum_address(token_address),
            "0x"
            + Web3.solidity_keccak(
                ["uint256", "uint256"],
                [int(recipient, 16), slot],
            ).hex(),
            "0x" + amount.to_bytes(32, "big").hex(),
        ],
    )
    logger.info(
        "Funded %s with %d tokens (wei) at %s via storage slot %d",
        recipient,
        amount,
        token_address,
        slot,
    )
    return slot


#: Second holder whose ``balanceOf()`` storage reads are compared with the
#: target holder's. A word read for both holders is shared state, such as a
#: rebasing index or a pause flag, and is never a candidate balance word.
_UNRELATED_HOLDER: HexAddress = HexAddress("0x000000000000000000000000000000000000dEaD")

#: Value written to a candidate balance word during probing. Large enough that
#: a share-based word still yields a non-zero balance, small enough that the
#: token's share arithmetic does not overflow.
_BALANCE_PROBE: int = 2**100


@dataclass(slots=True, frozen=True)
class ERC20BalanceStorage:
    """Storage word that holds one holder's ERC-20 balance on an Anvil fork.

    :func:`find_erc20_balance_storage` finds the word and
    :func:`set_erc20_balance_on_anvil` writes it. The vault cost simulator
    keeps one per token so that later vaults with the same denomination
    token skip the probe.
    """

    #: Contract whose storage holds the word: usually the token, but some tokens keep balances in a separate storage contract.
    address: HexAddress

    #: Storage key of the word, as a 0x-prefixed 32-byte hex string.
    key: str

    #: Balance read back after writing :data:`_BALANCE_PROBE` to the word.
    #: Equal to the probe when the word is the balance. Different when the
    #: word is packed with flags or stores rebasing shares.
    probe_balance: int

    def word_for(self, amount: int) -> int:
        """Return the word that gives at least ``amount``, assuming the balance is proportional to the word."""
        return -(-amount * _BALANCE_PROBE // self.probe_balance)


def _write_storage_word(web3: Web3, address: HexAddress | str, key: str, value: int) -> None:
    """Replace one 32-byte storage word on the fork.

    :param address: Contract whose storage is written.
    :param key: Storage key as a 0x-prefixed 32-byte hex string.
    :param value: New word as an unsigned integer below ``2**256``.
    :raise RPCRequestError: If Anvil rejects the write.
    """
    make_anvil_custom_rpc_request(web3, "anvil_setStorageAt", [Web3.to_checksum_address(address), key, "0x" + value.to_bytes(32, "big").hex()])


def _fetch_balance_storage_reads(web3: Web3, token: Contract, holder: HexAddress | str) -> list[tuple[str, str]] | None:
    """List the storage words that ``balanceOf(holder)`` reads, or ``None`` if the backend cannot tell.

    Anvil's ``eth_createAccessList`` lists every storage key a call touches,
    including keys in other contracts that the token delegates to.

    :param token: Token contract bound to :data:`_ERC20_BALANCE_OF_ABI`.
    :param holder: Address passed to ``balanceOf()``.
    :return: ``(lowercase contract address, 0x-prefixed 32-byte key)`` pairs
        in access order, possibly with duplicates, or ``None`` when the
        response has no access list.
    :raise ERC20BalanceSlotNotFound: If ``balanceOf()`` reverts.
    :raise RPCRequestError: If the fork fails the request for another reason.
    """
    call = {"from": Web3.to_checksum_address(holder), "to": token.address, "data": token.encode_abi("balanceOf", args=[Web3.to_checksum_address(holder)])}
    try:
        access = make_anvil_custom_rpc_request(web3, "eth_createAccessList", [call, "latest"])
    except RPCRequestError as error:
        # Anvil reports a reverted call as a request error. That is a property
        # of the token, not a broken fork, so it must not trigger fork recovery.
        if "revert" in str(error).lower():
            raise ERC20BalanceSlotNotFound(f"balanceOf() reverts for token {token.address}: {error}") from error
        raise
    if not isinstance(access, dict) or not isinstance(access.get("accessList"), list):
        return None
    if access.get("error"):
        raise ERC20BalanceSlotNotFound(f"balanceOf() reverts for token {token.address}: {access['error']}")
    return [(entry["address"].lower(), "0x" + int(key, 16).to_bytes(32, "big").hex()) for entry in access["accessList"] for key in entry.get("storageKeys", [])]


def _probe_balance_word(web3: Web3, token: Contract, holder: HexAddress, address: str, key: str) -> int | None:
    """Check whether a storage word holds the holder's balance.

    Writes the probe and twice the probe and reads the balance after each
    write. The original word is restored afterwards, also on failure.

    :param token: Token contract bound to :data:`_ERC20_BALANCE_OF_ABI`.
    :param holder: Checksummed address whose balance is read.
    :param address: Contract whose storage holds the candidate word.
    :param key: Candidate storage key as a 0x-prefixed 32-byte hex string.
    :return: The balance read for the probe, or ``None`` if the word does not hold the balance.
    """
    original = int.from_bytes(web3.eth.get_storage_at(Web3.to_checksum_address(address), int(key, 16)), "big")
    balances = []
    try:
        for value in (_BALANCE_PROBE, 2 * _BALANCE_PROBE):
            _write_storage_word(web3, address, key, value)
            balances.append(token.functions.balanceOf(holder).call())
    except ContractLogicError:
        # A word such as a packed struct can make balanceOf() revert when overwritten.
        return None
    finally:
        _write_storage_word(web3, address, key, original)
    single, double = balances
    # A plain balance word reads back exactly. A packed or share-based word
    # must stay proportional, allowing one raw unit of rounding. The balance
    # must also grow, so an unrelated word cannot pass on a one-unit balance.
    if 0 < single < double and abs(double - 2 * single) <= 1:
        return single
    return None


def find_erc20_balance_storage(web3: Web3, token_address: HexAddress | str, holder: HexAddress | str) -> ERC20BalanceStorage:
    """Find the storage word that holds an ERC-20 balance, whatever the token's storage layout.

    :func:`find_erc20_balance_slot` assumes a Solidity mapping at slots 0–19.
    Many tokens keep balances elsewhere: at slot 51 behind an OpenZeppelin
    upgradeable proxy, in an ERC-7201 namespace, in a Vyper mapping with the
    key order reversed, in a separate storage contract, or as a packed or
    share-based word. This asks Anvil which words ``balanceOf(holder)``
    reads (``eth_createAccessList``) instead of guessing:

    1. Words that ``balanceOf()`` also reads for an unrelated holder are
       shared state and are skipped.
    2. Each remaining word is accepted if writing it changes the holder's
       balance proportionally, see :func:`_probe_balance_word`.

    Backends without access lists fall back to :func:`find_erc20_balance_slot`.
    Used by :meth:`eth_defi.vault.cost_simulation.VaultCostSimulator._deposit`
    through :func:`set_erc20_balance_on_anvil` to fund the test investor.

    :param web3: Web3 connected to an Anvil fork.
    :param token_address: ERC-20 token contract.
    :param holder: Address whose balance word to find.
    :return: The balance word, unchanged on the fork.
    :raise ERC20BalanceSlotNotFound: If ``balanceOf()`` reverts or no word holds the balance.
    :raise RPCRequestError: If the fork fails a request.
    """
    holder = Web3.to_checksum_address(holder)
    token = web3.eth.contract(address=Web3.to_checksum_address(token_address), abi=_ERC20_BALANCE_OF_ABI)
    reads = _fetch_balance_storage_reads(web3, token, holder)
    if reads is None:
        slot = find_erc20_balance_slot(web3, token.address, holder)
        key = "0x" + Web3.solidity_keccak(["uint256", "uint256"], [int(holder, 16), slot]).hex()
        return ERC20BalanceStorage(token.address, key, _BALANCE_PROBE)
    shared = set(_fetch_balance_storage_reads(web3, token, _UNRELATED_HOLDER) or [])
    # Try the token's own storage first; a separate storage contract comes after.
    candidates = sorted((read for read in dict.fromkeys(reads) if read not in shared), key=lambda read: read[0] != token.address.lower())
    for address, key in candidates:
        if (probe_balance := _probe_balance_word(web3, token, holder, address, key)) is not None:
            return ERC20BalanceStorage(Web3.to_checksum_address(address), key, probe_balance)
    raise ERC20BalanceSlotNotFound(f"Could not find the balance storage for token {token.address}")


def _write_balance(web3: Web3, token: Contract, holder: HexAddress, storage: ERC20BalanceStorage, amount: int) -> bool:
    """Write the balance word and check the result, restoring the original word on failure.

    Share arithmetic can round the first write a few raw units short, so a
    short balance gets one correction step.

    :param token: Token contract bound to :data:`_ERC20_BALANCE_OF_ABI`.
    :param holder: Checksummed address to fund.
    :param storage: Balance word to write, found for this token and holder.
    :param amount: Minimum balance in raw token units.
    :return: ``True`` if ``balanceOf(holder)`` is at least ``amount``; ``False``
        if the word does not give the balance, in which case it is restored.
    :raise RPCRequestError: If the fork fails a request; the original word is written back first if the fork still accepts it.
    """
    original = int.from_bytes(web3.eth.get_storage_at(storage.address, int(storage.key, 16)), "big")
    word = storage.word_for(amount)
    funded = False
    try:
        for _ in range(2):
            if word >= 2**256:
                break
            _write_storage_word(web3, storage.address, storage.key, word)
            try:
                balance = token.functions.balanceOf(holder).call()
            except ContractLogicError:
                break
            if balance >= amount:
                funded = True
                break
            if balance <= 0:
                break
            word += -(-(amount - balance) * _BALANCE_PROBE // storage.probe_balance) + 1
    finally:
        # Also restore when a request fails, so callers without a snapshot
        # are not left with a half-written word.
        if not funded:
            _write_storage_word(web3, storage.address, storage.key, original)
    return funded


def set_erc20_balance_on_anvil(
    web3: Web3,
    token_address: HexAddress | str,
    holder: HexAddress | str,
    amount: int,
    *,
    storage: ERC20BalanceStorage | None = None,
) -> ERC20BalanceStorage:
    """Give an address an ERC-20 balance on an Anvil fork, whatever the token's storage layout.

    :func:`fund_erc20_on_anvil` tries the Solidity mapping slots 0–19 first
    and only falls back to this function. This always finds the balance word
    with :func:`find_erc20_balance_storage`, which supports packed and
    share-based words, and can reuse a word found earlier. The written word replaces the holder's whole word, so packed flags
    for that holder are reset. The resulting balance is at least ``amount``;
    a share-based token can round it a few raw units higher.

    :param web3: Web3 connected to an Anvil fork.
    :param token_address: ERC-20 token contract.
    :param holder: Address to fund.
    :param amount: Balance in raw token units.
    :param storage: Balance word from an earlier call on the same fork for this
        token and holder. A word that no longer gives the balance is restored
        and probed again. The check only reads the holder's balance, so a word
        found for another holder is still written and accepted when this
        holder already has ``amount``.
    :return: The balance word written, for reuse as ``storage``.
    :raise ERC20BalanceSlotNotFound: If no storage word gives the balance.
    :raise RPCRequestError: If the fork fails a request.
    """
    holder = Web3.to_checksum_address(holder)
    token = web3.eth.contract(address=Web3.to_checksum_address(token_address), abi=_ERC20_BALANCE_OF_ABI)
    if storage is not None:
        if _write_balance(web3, token, holder, storage, amount):
            return storage
        logger.info("Cached balance storage for token %s no longer gives the balance; probing again", token.address)
    storage = find_erc20_balance_storage(web3, token.address, holder)
    if not _write_balance(web3, token, holder, storage, amount):
        raise ERC20BalanceSlotNotFound(f"Writing the balance storage did not give {amount} of token {token.address}")
    return storage


# Backwards compatibility
fork_network_anvil = launch_anvil
