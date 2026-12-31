"""Local revision checks for the vault scanner's atomic artefacts."""

import json
import os
from pathlib import Path
from typing import Any

from atomicwrites import atomic_write

from eth_defi.apex.constants import APEX_CHAIN_ID
from eth_defi.derive.v3_constants import DERIVE_V3_CHAIN_ID
from eth_defi.grvt.constants import GRVT_CHAIN_ID
from eth_defi.hibachi.constants import HIBACHI_CHAIN_ID
from eth_defi.hyperliquid.constants import HYPERCORE_CHAIN_ID
from eth_defi.lighter.constants import LIGHTER_CHAIN_ID
from eth_defi.solana import SOLANA_CHAIN_ID

#: Raw Parquet footer records the revisions that produced its native scopes.
NATIVE_REVISIONS_KEY = b"vault.native_revisions"

#: Native merge protocols and their raw-price partitions.
NATIVE_SCOPE_CHAIN_IDS = {
    "hypercore": HYPERCORE_CHAIN_ID,
    "grvt": GRVT_CHAIN_ID,
    "lighter": LIGHTER_CHAIN_ID,
    "hibachi": HIBACHI_CHAIN_ID,
    "apex": APEX_CHAIN_ID,
    "derive-v3": DERIVE_V3_CHAIN_ID,
    "neutral-trade": SOLANA_CHAIN_ID,
}


def file_revision(path: Path) -> list[int | str] | None:
    """Identify a local file generation without reading its contents.

    Include the inode and change time so atomic replacements, copies and
    in-place writes invalidate previously applied state.

    :param path: Scanner input or output file.
    :return: File identity, or `None` when absent.
    """
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return [str(path.resolve()), stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]


def duckdb_revision(path: Path) -> list[list[int | str] | None]:
    """Include committed data still present in the DuckDB write-ahead log.

    Scanner callers capture this under the pipeline writer lock.

    :param path: DuckDB source file.
    :return: Revisions of the database and its write-ahead log.
    """
    return [file_revision(path), file_revision(path.with_suffix(path.suffix + ".wal"))]


def read_publication_state(path: Path, *, allow_missing: bool = True) -> dict[str, Any]:
    """Read an optional checkpoint, using a rebuild for unrecognised state.

    :param path: Local checkpoint beside the output.
    :param allow_missing: Return an empty state for an absent file. When
        false, propagate :class:`FileNotFoundError` so callers can distinguish
        absence from an unusable checkpoint without a separate stat.
    :return: Saved state or an empty dictionary.
    """
    try:
        state = json.loads(path.read_text())
    except FileNotFoundError:
        if not allow_missing:
            raise
        return {}
    except ValueError:
        return {}
    return state if isinstance(state, dict) else {}


def write_publication_state(path: Path, state: dict[str, Any]) -> None:
    """Record completed output generations after their atomic publication.

    :param path: Local checkpoint beside the output.
    :param state: JSON-serialisable revision and output identities.
    """
    with atomic_write(str(path), overwrite=True) as output:
        json.dump(state, output, separators=(",", ":"))


def publish_verified_parquet(staged: Path, destination: Path) -> None:
    """Flush a verified sibling file and publish it atomically.

    The directory flush orders the rename before a caller acknowledges the
    new generation in a separate checkpoint.

    :param staged: Verified temporary Parquet on the destination filesystem.
    :param destination: Path at which readers open the published file.
    """
    with staged.open("rb") as source:
        os.fsync(source.fileno())
    directory = os.open(destination.parent, os.O_RDONLY)
    try:
        os.replace(staged, destination)
        os.fsync(directory)
    finally:
        os.close(directory)
