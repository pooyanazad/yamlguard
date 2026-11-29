"""Tests for configurable failure thresholds (--fail-on)."""

import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from app import (  # noqa: E402
    DEFAULT_FAIL_ON,
    FAIL_ON_CHOICES,
    Severity,
    ValidationIssue,
    ValidationResult,
    parse_severity,
    result_meets_threshold,
    severity_meets_threshold,
)
from yamlguard import cli  # noqa: E402

ROOT = Path(__file__).parent.parent
ORDERED_SEVERITIES = (
    Severity.INFO,
    Severity.LOW,
    Severity.MEDIUM,
    Severity.HIGH,
    Severity.CRITICAL,
)


def _result(issues=None, *, summary=None, syntax_valid=True, tool_status=None, path="config.yaml"):
    issues = issues or []
    if summary is None:
        summary = {s.value.lower(): 0 for s in Severity}
        for issue in issues:
            summary[issue.severity.value.lower()] += 1
        summary["total"] = len(issues)
    return ValidationResult(
        file_path=path,
        syntax_valid=syntax_valid,
        issues=issues,
        summary=summary,
        tool_status=tool_status or [],
    )


def _run_cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "yamlguard", *args],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )


class TestSeverityThresholdModel:
    """Shared severity comparison helpers used across CLI and exporters."""

    def test_defaults_and_choices(self):
        assert DEFAULT_FAIL_ON is Severity.HIGH
        assert FAIL_ON_CHOICES == ("critical", "high", "medium", "low", "info")

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("critical", Severity.CRITICAL),
            ("high", Severity.HIGH),
            ("medium", Severity.MEDIUM),
            ("low", Severity.LOW),
            ("info", Severity.INFO),
            ("MEDIUM", Severity.MEDIUM),
        ],
    )
    def test_parse_severity_valid(self, raw, expected):
        assert parse_severity(raw) is expected

    @pytest.mark.parametrize("raw", ["", "warn", "error", "blocker"])
    def test_parse_severity_invalid_raises(self, raw):
        with pytest.raises(ValueError, match="Invalid severity"):
            parse_severity(raw)

    @pytest.mark.parametrize("sev_idx,severity", list(enumerate(ORDERED_SEVERITIES)))
    @pytest.mark.parametrize("thresh_idx,threshold", list(enumerate(ORDERED_SEVERITIES)))
    def test_severity_meets_threshold_matrix(self, sev_idx, severity, thresh_idx, threshold):
        assert severity_meets_threshold(severity, threshold) is (sev_idx >= thresh_idx)

    def test_result_meets_threshold_reads_issues_and_summary(self):
        medium_from_issue = _result(
            [ValidationIssue("yamllint", Severity.MEDIUM, "trailing spaces")]
        )
        assert result_meets_threshold(medium_from_issue, Severity.HIGH) is False
        assert result_meets_threshold(medium_from_issue, Severity.MEDIUM) is True

        medium_from_summary = _result(
            [],
            summary={"critical": 0, "high": 0, "medium": 1, "low": 0, "info": 0, "total": 1},
        )
        assert result_meets_threshold(medium_from_summary, Severity.HIGH) is False
        assert result_meets_threshold(medium_from_summary, Severity.MEDIUM) is True


class TestFailOnCliOption:
    """T08: --fail-on accepts valid levels, defaults to high, and rejects invalid choices."""

    def test_help_documents_fail_on(self):
        proc = _run_cli("--help")
        assert proc.returncode == 0
        assert "--fail-on" in proc.stdout
        for level in FAIL_ON_CHOICES:
            assert level in proc.stdout

    def test_medium_lint_finding_passes_by_default_and_fails_with_fail_on_medium(self, tmp_path):
        lint_error_file = tmp_path / "trailing.yaml"
        lint_error_file.write_text("---\nkey: value   \n", encoding="utf-8")

        default_proc = _run_cli("--no-security", str(lint_error_file))
        assert default_proc.returncode == 0

        strict_proc = _run_cli("--no-security", "--fail-on", "medium", str(lint_error_file))
        assert strict_proc.returncode == 1

    def test_low_lint_warning_passes_at_medium_and_fails_at_low(self, tmp_path):
        warning_only_file = tmp_path / "missing_doc_start.yaml"
        warning_only_file.write_text("key: value\n", encoding="utf-8")

        medium_proc = _run_cli("--no-security", "--fail-on", "medium", str(warning_only_file))
        assert medium_proc.returncode == 0

        low_proc = _run_cli("--no-security", "--fail-on", "low", str(warning_only_file))
        assert low_proc.returncode == 1

    @pytest.mark.parametrize("bad_value", ["blocker", "warn", "warning", "HIGH", "none"])
    def test_invalid_fail_on_choice_is_rejected_before_scanning(
        self, bad_value, clean_file, capsys
    ):
        with (
            patch.object(sys, "argv", ["yamlguard", "--fail-on", bad_value, clean_file]),
            patch("yamlguard.cli.resolve_files") as mock_resolve,
            patch("yamlguard.cli.check_dependencies") as mock_deps,
            pytest.raises(SystemExit) as exited,
        ):
            cli.main()

        assert exited.value.code == 2
        mock_resolve.assert_not_called()
        mock_deps.assert_not_called()
        assert "--fail-on" in capsys.readouterr().err
