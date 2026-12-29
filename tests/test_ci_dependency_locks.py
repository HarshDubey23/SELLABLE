"""Keep the main CI's third-party installs pinned and in sync with its inputs."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]
LOCK_DIR = ROOT / ".github" / "requirements"
HASH = re.compile(r"\s+--hash=sha256:[0-9a-f]{64}(?=\s|$)")


def read_lock(name: str) -> dict[str, Version]:
    # uv emits one exact requirement (possibly with a marker), followed by
    # hash continuation lines and optional provenance comments.
    lock = (LOCK_DIR / name).read_text(encoding="utf-8")
    pins: dict[str, Version] = {}
    for line in lock.replace("\\\n", " ").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        hashes = HASH.findall(line)
        assert hashes, f"missing sha256 in {name}: {line}"
        req = Requirement(HASH.sub("", line).strip())
        assert req.url is None
        pin, = req.specifier
        assert pin.operator == "==" and "*" not in pin.version, req
        key = canonicalize_name(req.name)
        assert key not in pins, f"duplicate pin in {name}: {req}"
        pins[key] = Version(pin.version)
    assert pins, f"empty lock: {name}"
    return pins


def test_ci_lock_covers_declared_requirements() -> None:
    pins = read_lock("ci.txt")
    for path in ("apps/api/requirements.txt", "apps/api/requirements-dev.txt"):
        for line in (ROOT / path).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                req = Requirement(line)
                assert pins[canonicalize_name(req.name)] in req.specifier, req
    assert set(read_lock("ci-pip.txt")) == {"pip"}


def test_ci_pip_installs_use_hashed_wheel_locks() -> None:
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    commands = re.findall(r"^\s*((?:python -m )?pip install\b[^\n]*)", workflow, re.MULTILINE)
    locks = []
    for command in commands:
        args = shlex.split(command)
        assert "--require-hashes" in args
        assert "--only-binary=:all:" in args
        locks.append(args[args.index("-r") + 1])
    assert locks == [".github/requirements/ci-pip.txt", ".github/requirements/ci.txt"]
