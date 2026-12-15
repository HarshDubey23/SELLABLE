"""Run the same checks as `make ci`, in the same order, on any platform.

`make` is not installed on most Windows machines. This script reads the
`ci:` target from the Makefile and runs each step with the current Python,
so the two can never drift apart.

    python scripts/ci.py           # run every step, stop at the first failure
    python scripts/ci.py --list    # print the steps without running them
"""
from __future__ import annotations

import pathlib
import shlex
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parents[1]
# Tools that are Python modules run as `python -m <tool>`, so they work from
# a virtual environment on Windows without its Scripts folder on PATH.
MODULES = {"pytest", "ruff", "mypy"}


def steps(makefile: pathlib.Path = REPO / "Makefile") -> list[list[str]]:
    """The commands under the `ci:` target, as argument lists."""
    out: list[list[str]] = []
    inside = False
    for line in makefile.read_text(encoding="utf-8").splitlines():
        if line.startswith("ci:"):
            inside = True
            continue
        if inside:
            if not line.startswith("\t"):
                if line.strip():
                    break
                continue
            argv = shlex.split(line.strip().lstrip("@"))
            if argv[0] == "python":
                argv[0] = sys.executable
            elif argv[0] in MODULES:
                argv = [sys.executable, "-m", *argv]
            out.append(argv)
    if not out:
        raise SystemExit("No `ci:` target found in the Makefile")
    return out


def main(argv: list[str]) -> int:
    plan = steps()
    if "--list" in argv:
        for cmd in plan:
            print(subprocess.list2cmdline(cmd))
        return 0
    for i, cmd in enumerate(plan, 1):
        print(f"\n== [{i}/{len(plan)}] {subprocess.list2cmdline(cmd)}", flush=True)
        code = subprocess.call(cmd, cwd=REPO)
        if code:
            print(f"\nStep {i} failed with exit code {code}.", file=sys.stderr)
            return code
    print(f"\nAll {len(plan)} CI steps passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
