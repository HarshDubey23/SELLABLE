"""scripts/ci.py must run exactly what `make ci` runs."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
import ci  # noqa: E402


def test_steps_mirror_the_makefile_target():
    plan = ci.steps()
    names = [" ".join(cmd[1:] if cmd[0] == sys.executable else cmd) for cmd in plan]
    assert names[0] == "scripts/doctor.py"
    assert "-m pytest -q" in names
    assert any(n.startswith("-m mypy --strict") for n in names)
    assert names[-1] == "scripts/final_verify.py --strict"
    assert all(cmd[0] == sys.executable for cmd in plan), "every step runs on this interpreter"


def test_a_missing_target_is_an_error(tmp_path):
    mk = tmp_path / "Makefile"
    mk.write_text("test:\n\tpytest -q\n", encoding="utf-8")
    try:
        ci.steps(mk)
    except SystemExit as e:
        assert "ci:" in str(e)
    else:
        raise AssertionError("expected SystemExit")


def test_steps_stop_at_the_next_target(tmp_path):
    mk = tmp_path / "Makefile"
    mk.write_text("ci:\n\tpython a.py\n\n\tpytest -q\nsmoke:\n\tbash s.sh\n", encoding="utf-8")
    assert [c[-1] for c in ci.steps(mk)] == ["a.py", "-q"]
