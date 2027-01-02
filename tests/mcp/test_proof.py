"""The offline proof quantity can be chosen from the command line."""

import json
import subprocess
import sys

import pytest


def run_proof(*args):
    return subprocess.run(
        [sys.executable, "-m", "mcp_server.proof", *args],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    ("args", "quantity", "total"),
    [
        (("--qty", "1"), 1, "\u20b9349.00"),
        (("--qty", "6"), 6, "\u20b92,094.00"),
        ((), 6, "\u20b92,094.00"),
    ],
)
def test_proof_quantity(args, quantity, total):
    result = run_proof(*args)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["passed"] is True
    assert report["basket"]["quantity"] == quantity
    assert report["basket"]["total"] == total
    # The other checks are fixed, whatever quantity was chosen.
    assert report["forbidden"]["decision"] == "REJECT"
    assert report["replay"] == "REFUSED"


@pytest.mark.parametrize("quantity", ["0", "7", "-1", "many"])
def test_proof_refuses_bad_quantity(quantity):
    result = run_proof("--qty", quantity)
    assert result.returncode == 2
    assert result.stdout == ""
    assert "--qty" in result.stderr


def test_proof_help_explains_quantity():
    result = run_proof("--help")
    assert result.returncode == 0
    assert "--qty N" in result.stdout
    assert "default: 6" in result.stdout
    assert "refusal and replay" in result.stdout
