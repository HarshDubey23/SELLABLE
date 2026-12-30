import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def run_child(tmp_path, code):
    env = {**os.environ, "SELLABLE_DB_PATH": str(tmp_path / "boot.db"),
           "PYTHON_DOTENV_DISABLED": "1", "RAZORPAY_KEY_ID": "",
           "RAZORPAY_KEY_SECRET": "", "GEMINI_API_KEY": ""}
    return subprocess.run(
        [sys.executable, "-c", code], cwd=REPO, env=env,
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )


def test_import_is_quiet_and_recovery_waits_for_startup(tmp_path):
    result = run_child(tmp_path, '''
from unittest.mock import patch
from fastapi.testclient import TestClient
with patch("apps.api.execution.recover_stranded", return_value=[]) as recover:
    from apps.api.main import app
    recover.assert_not_called()
    with TestClient(app) as client:
        recover.assert_called_once_with()
        assert client.get("/health").status_code == 200
''')
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_broken_audit_log_prevents_startup(tmp_path):
    result = run_child(tmp_path, '''
from unittest.mock import patch
from fastapi.testclient import TestClient
from apps.api.audit import chain
from apps.api.store import db
chain.append("test", "BOOT_TEST", {})
db.execute("UPDATE audit_chain SET hash = ? WHERE seq = 1", ("broken",))
chain._load_from_db()
with patch("apps.api.execution.recover_stranded", return_value=[]) as recover:
    from apps.api.main import app
    try:
        with TestClient(app):
            raise AssertionError("App served despite broken audit log")
    except RuntimeError as exc:
        assert "audit chain" in str(exc).lower(), str(exc)
    recover.assert_not_called()
''')
    assert result.returncode == 0, result.stderr
