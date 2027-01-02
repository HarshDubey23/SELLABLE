"""
tests/gateway/test_chain_tamper.py — Audit chain tamper detection
"""
from apps.api.audit import chain as audit_chain


def test_chain_verifies_after_appends():
    audit_chain.append("test", "event_a", {"data": 1})
    audit_chain.append("test", "event_b", {"data": 2})
    ok, reason = audit_chain.verify_strict()
    assert ok, f"Chain failed verification: {reason}"


def test_chain_detects_genesis_tamper():
    audit_chain.append("actor", "action", {"x": 1})
    # Tamper the genesis block in memory
    if audit_chain._chain:
        original = audit_chain._chain[0]["hash"]
        audit_chain._chain[0]["hash"] = "0" * 64
        ok, _ = audit_chain.verify_strict()
        assert not ok, "Chain should fail after genesis hash tamper"
        # Restore
        audit_chain._chain[0]["hash"] = original


def test_chain_detects_mid_chain_tamper():
    for i in range(3):
        audit_chain.append("actor", f"action_{i}", {"i": i})
    # Tamper the second entry
    if len(audit_chain._chain) > 1:
        audit_chain._chain[1]["payload_hash"] = "tampered" * 8
        ok, reason = audit_chain.verify_strict()
        assert not ok, "Chain should fail after payload_hash tamper"


def test_empty_chain_verifies():
    # Starting fresh (cleared in conftest)
    ok, reason = audit_chain.verify_strict()
    assert ok


def test_chain_rejects_non_ascii_genesis_hash():
    from apps.api.store import db as store

    audit_chain.append("actor", "action", {"x": 1})
    original = audit_chain._chain[0]["hash"]
    tampered = "0" * 63 + "\u00e9"
    audit_chain._chain[0]["hash"] = tampered
    store.execute("UPDATE audit_chain SET hash = ? WHERE seq = 0", (tampered,))
    try:
        assert audit_chain.verify() is False
        ok, reason = audit_chain.verify_strict()
        assert ok is False
        assert reason == "genesis hash mismatch"
    finally:
        audit_chain._chain[0]["hash"] = original
        store.execute("UPDATE audit_chain SET hash = ? WHERE seq = 0", (original,))


def test_chain_rejects_non_ascii_entry_hash():
    from apps.api.store import db as store

    audit_chain.append("actor", "action_0", {"i": 0})
    audit_chain.append("actor", "action_1", {"i": 1})
    original = audit_chain._chain[1]["hash"]
    seq = audit_chain._chain[1]["seq"]
    tampered = "0" * 63 + "\u00e9"
    audit_chain._chain[1]["hash"] = tampered
    store.execute("UPDATE audit_chain SET hash = ? WHERE seq = ?", (tampered, seq))
    try:
        assert audit_chain.verify() is False
        ok, reason = audit_chain.verify_strict()
        assert ok is False
        assert reason == f"seq {seq}: hash mismatch"
    finally:
        audit_chain._chain[1]["hash"] = original
        store.execute("UPDATE audit_chain SET hash = ? WHERE seq = ?", (original, seq))
