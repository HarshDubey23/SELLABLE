"""scripts/ci.py must run exactly what `make ci` runs."""
import pathlib
import sys
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
import ci  # noqa: E402
import final_verify  # noqa: E402


def test_steps_mirror_the_makefile_target():
    plan = ci.steps()
    names = [" ".join(cmd[1:] if cmd[0] == sys.executable else cmd) for cmd in plan]
    assert names[0] == "scripts/doctor.py"
    assert names.count("-m pytest -q") == 1
    assert any(n.startswith("-m mypy --strict") for n in names)
    assert names[-1] == "scripts/final_verify.py --strict --pytest-already-passed"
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


def test_ci_stops_before_verification_when_pytest_fails():
    with patch.object(ci.subprocess, "call", side_effect=[0, 1]) as run:
        assert ci.main([]) == 1
    assert run.call_args.args[0] == [sys.executable, "-m", "pytest", "-q"]


def test_ci_reuses_the_successful_pytest_step():
    with patch.object(final_verify.subprocess, "run") as run:
        result = final_verify.verify_tests(ci.steps()[-1][2:])
    run.assert_not_called()
    assert result.startswith("PASS")
    assert "earlier" in result


def test_standalone_verification_runs_pytest_even_in_ci(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    with patch.object(final_verify.subprocess, "run") as run:
        run.return_value.returncode = 0
        run.return_value.stdout = "42 passed, 1 skipped"
        assert final_verify.verify_tests(["--strict"]) == "PASS (42 tests)"
    run.assert_called_once_with([sys.executable, "-m", "pytest", "-q"], capture_output=True, text=True)


def test_standalone_verification_reports_pytest_failure(capsys):
    with patch.object(final_verify.subprocess, "run") as run:
        run.return_value.returncode = 1
        run.return_value.stdout = "1 failed, 41 passed"
        run.return_value.stderr = "test error"
        assert final_verify.verify_tests([]) == "FAIL"
    output = capsys.readouterr().out
    assert "1 failed" in output and "test error" in output
