"""Regression checks for the installer version gate and first-run password prompt."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from astroapp import cli
from astroapp.security import authenticate


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is not installed")
@pytest.mark.parametrize(("version", "expected"), [("17.9.1", 1), ("18.0.0", 0), ("22.22.1", 0)])
def test_installer_node_version_gate_returns_numeric_exit_code(version, expected):
    script = (Path(__file__).resolve().parents[2] / "install.sh").read_text()
    expression = re.search(r"node -e '([^']*process\.exit[^']*)'", script).group(1)
    result = subprocess.run(["node", "-e",
                             f'Object.defineProperty(process.versions, "node", {{value: "{version}"}}); {expression}'],
                            capture_output=True, text=True, check=False)
    assert result.returncode == expected, result.stderr
    assert not result.stderr


def test_installer_reprompts_for_short_or_mismatched_password(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path / "astroapp.sqlite3"))
    inputs = iter(["short", "first-long-password", "different-password", "valid-password-123", "valid-password-123"])
    monkeypatch.setattr(cli.getpass, "getpass", lambda _: next(inputs))
    cli.main()
    assert authenticate("valid-password-123")
    output = capsys.readouterr().out
    assert "at least 12 characters" in output
    assert "Passwords do not match" in output
    assert "Administrator configured" in output
    assert "valid-password-123" not in output
