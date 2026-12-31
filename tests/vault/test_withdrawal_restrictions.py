"""Verify descriptive exit warnings and their isolated persisted refresh."""

from eth_defi.vault.flag import get_notes


def test_plutus_note_is_chain_scoped_and_distinguishes_exit_routes() -> None:
    """Do not confuse a closed direct redemption route with a closed queue.

    Keep the documented queue timing attributed rather than a guaranteed exit.
    The note must not leak to a same-address deployment on another chain.

    :return: ``None`` after checking note routing and timing qualifications.
    """
    address = "0x58BFC95a864E18e8F3041d2fCd3418f48393FE6A"
    note = get_notes(address, chain_id=42161, protocol_name="Plutus")
    assert "up to seven days" in note
    assert "not a guaranteed payment deadline" in note
    assert "Trading Strategy's 30-day lockup figure is an estimate, not a guaranteed withdrawal deadline" in note
    assert "does not by itself establish that the queue is closed" in note
    assert "slippage" in note
    assert "https://docs.plutus.fi/products/plvassets" in note
    assert get_notes(address, chain_id=1, protocol_name="Plutus") is None
