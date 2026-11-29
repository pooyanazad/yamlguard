"""Tests for mandatory security scanning (--require-security, T10)."""

import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from app import ToolAvailability, ToolStatus, check_dependencies  # noqa: E402
from yamlguard import cli  # noqa: E402

ROOT = Path(__file__).parent.parent


def _run_cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "yamlguard", *args],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )


class TestRequireSecurityDependencies:
    """check_dependencies() behavior under default, --no-security, and --require-security."""

    def test_rejects_conflicting_flags_in_python_api(self):
        with pytest.raises(ValueError, match="Cannot combine"):
            check_dependencies(no_security=True, require_security=True)

    @pytest.mark.parametrize(
        "exc",
        [
            subprocess.CalledProcessError(1, ["python", "-c", "import checkov"]),
            FileNotFoundError("checkov not found"),
            subprocess.TimeoutExpired(["python", "-c", "import checkov"], 30),
        ],
    )
    def test_require_security_exits_when_checkov_unavailable(self, exc, capsys):
        def fake_run(command, **kwargs):
            if "import checkov" in " ".join(str(part) for part in command):
                raise exc
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        with (
            patch("subprocess.run", side_effect=fake_run),
            pytest.raises(SystemExit) as exited,
        ):
            check_dependencies(require_security=True)

        assert exited.value.code == 1
        out = capsys.readouterr().out
        assert "Missing required tools: checkov" in out
        assert "yamlguard[security]" in out
        assert "security checks will be skipped" not in out

    def test_require_security_reports_both_missing_tools(self, capsys):
        def fake_run(command, **kwargs):
            raise FileNotFoundError("missing")

        with (
            patch("subprocess.run", side_effect=fake_run),
            pytest.raises(SystemExit) as exited,
        ):
            check_dependencies(require_security=True)

        assert exited.value.code == 1
        out = capsys.readouterr().out
        assert "Missing required tools: yamllint, checkov" in out
        assert "pip install yamllint" in out
        assert "yamlguard[security]" in out

    def test_require_security_succeeds_when_checkov_is_available(self):
        with patch(
            "subprocess.run",
            return_value=subprocess.CompletedProcess(["python"], 0, stdout="", stderr=""),
        ):
            tools = check_dependencies(require_security=True)

        assert tools == ToolAvailability(yamllint=True, checkov=True)


class TestRequireSecurityCli:
    """CLI parsing and distinct outcomes across optional and mandatory security modes."""

    def test_help_lists_require_security(self):
        proc = _run_cli("--help")
        assert proc.returncode == 0
        assert "--require-security" in proc.stdout
        assert "--no-security" in proc.stdout

    @pytest.mark.parametrize(
        "flags",
        [
            ["--no-security", "--require-security"],
            ["--require-security", "--no-security"],
        ],
    )
    def test_cannot_combine_require_security_and_no_security(self, flags, clean_file, capsys):
        with (
            patch.object(sys, "argv", ["yamlguard", *flags, clean_file]),
            patch("yamlguard.cli.resolve_files") as mock_resolve,
            patch("yamlguard.cli.check_dependencies") as mock_deps,
            pytest.raises(SystemExit) as exited,
        ):
            cli.main()

        assert exited.value.code == 2
        mock_resolve.assert_not_called()
        mock_deps.assert_not_called()
        err = capsys.readouterr().err
        assert "not allowed with argument" in err

    def test_optional_local_scan_vs_mandatory_ci_scan_when_checkov_missing(
        self, clean_file, capsys
    ):
        def fake_run(command, **kwargs):
            if "import checkov" in " ".join(str(part) for part in command):
                raise subprocess.CalledProcessError(1, command)
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        # Default (optional local scanning): warns, skips Checkov, and passes clean file.
        with (
            patch.object(sys, "argv", ["yamlguard", clean_file]),
            patch("subprocess.run", side_effect=fake_run),
            pytest.raises(SystemExit) as optional_exit,
        ):
            cli.main()

        optional_out = capsys.readouterr().out
        assert optional_exit.value.code == 0
        assert "checkov not available" in optional_out
        assert "checkov: skipped (checkov not available)" in optional_out

        # Mandatory CI scanning (--require-security): fails immediately without scanning.
        with (
            patch.object(sys, "argv", ["yamlguard", "--require-security", clean_file]),
            patch("subprocess.run", side_effect=fake_run),
            patch("yamlguard.cli.validate_yaml_file") as mock_validate,
            pytest.raises(SystemExit) as required_exit,
        ):
            cli.main()

        required_out = capsys.readouterr().out
        assert required_exit.value.code == 1
        mock_validate.assert_not_called()
        assert "Missing required tools: checkov" in required_out

    @pytest.mark.parametrize("output_format", ["json", "sarif", "junit"])
    def test_require_security_failure_keeps_machine_stdout_clean(
        self, output_format, clean_file, capsys
    ):
        def fake_run(command, **kwargs):
            if "import checkov" in " ".join(str(part) for part in command):
                raise FileNotFoundError("checkov missing")
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        with (
            patch.object(
                sys,
                "argv",
                ["yamlguard", "--require-security", "-f", output_format, clean_file],
            ),
            patch("subprocess.run", side_effect=fake_run),
            pytest.raises(SystemExit) as exited,
        ):
            cli.main()

        assert exited.value.code == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "Missing required tools: checkov" in captured.err

    def test_require_security_passes_when_checkov_runs_on_non_framework_yaml(
        self, clean_file, capsys
    ):
        def fake_run(command, **kwargs):
            if command[1:3] == ["-m", "checkov.main"]:
                # Checkov runs cleanly and returns an empty list when no framework applies.
                return subprocess.CompletedProcess(command, 0, stdout="[]", stderr="")
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        with (
            patch.object(sys, "argv", ["yamlguard", "--require-security", clean_file]),
            patch("subprocess.run", side_effect=fake_run),
            pytest.raises(SystemExit) as exited,
        ):
            cli.main()

        assert exited.value.code == 0
        out = capsys.readouterr().out
        assert f"checkov: {ToolStatus.COMPLETED.value}" in out
        assert "No issues found" in out
