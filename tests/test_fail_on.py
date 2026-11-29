"""Tests for configurable failure thresholds (--fail-on)."""

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from app import (  # noqa: E402
    DEFAULT_FAIL_ON,
    FAIL_ON_CHOICES,
    Severity,
    ToolAvailability,
    ToolExecution,
    ToolStatus,
    ValidationIssue,
    ValidationResult,
    parse_severity,
    result_meets_threshold,
    results_to_junit,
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


class TestThresholdConsistency:
    """T09: final text status and JUnit classification agree while severities stay intact."""

    def _run_main(self, monkeypatch, argv, results_by_path):
        monkeypatch.setattr(sys, "argv", ["yamlguard", *argv])
        monkeypatch.setattr(cli, "resolve_files", lambda paths: list(results_by_path))
        monkeypatch.setattr(cli, "check_dependencies", lambda **_: ToolAvailability(checkov=False))
        monkeypatch.setattr(
            cli,
            "validate_yaml_file",
            lambda path, *a, **k: results_by_path[path],
        )
        with pytest.raises(SystemExit) as exited:
            cli.main()
        return exited.value.code

    @pytest.mark.parametrize("issue_severity", ORDERED_SEVERITIES)
    @pytest.mark.parametrize("threshold", ORDERED_SEVERITIES)
    def test_cli_and_junit_agree_at_every_threshold(
        self,
        monkeypatch,
        capsys,
        issue_severity,
        threshold,
    ):
        issue = ValidationIssue(
            "yamllint", issue_severity, f"{issue_severity.value} finding", line=1
        )
        result = _result([issue], path="sample.yaml")
        expected_fail = ORDERED_SEVERITIES.index(issue_severity) >= ORDERED_SEVERITIES.index(
            threshold
        )

        exit_code = self._run_main(
            monkeypatch,
            ["--fail-on", threshold.value.lower(), "--format", "junit", "sample.yaml"],
            {"sample.yaml": result},
        )
        stdout = capsys.readouterr().out
        junit_root = ET.fromstring(stdout)
        failures = int(junit_root.get("failures"))
        skipped = int(junit_root.get("skipped"))
        errors = int(junit_root.get("errors"))

        assert exit_code == (1 if expected_fail else 0)
        assert errors == 0
        assert failures == (1 if expected_fail else 0)
        assert skipped == (0 if expected_fail else 1)

        # Report severity stays intact in JUnit attributes and text.
        case = junit_root.find("testsuite/testcase")
        node = case.find("failure" if expected_fail else "skipped")
        assert node is not None
        assert node.get("type") == issue_severity.value
        assert f"[{issue_severity.value}]" in (node.text or "")

    def test_text_status_reflects_threshold_and_keeps_report_severities_intact(
        self, monkeypatch, capsys
    ):
        high_only = _result([ValidationIssue("checkov", Severity.HIGH, "open port", line=4)])
        code = self._run_main(
            monkeypatch,
            ["--fail-on", "critical", "deploy.yaml"],
            {"deploy.yaml": high_only},
        )
        out = capsys.readouterr().out
        assert code == 0
        assert "below CRITICAL threshold" in out
        assert "HIGH:" in out

        medium_only = _result(
            [ValidationIssue("yamllint", Severity.MEDIUM, "trailing spaces", line=2)]
        )
        code = self._run_main(
            monkeypatch,
            ["--fail-on", "medium", "lint.yaml"],
            {"lint.yaml": medium_only},
        )
        out = capsys.readouterr().out
        assert code == 1
        assert "Found MEDIUM or higher severity issues." in out
        assert "critical/high" not in out.lower()
        assert "MEDIUM:" in out

    def test_multifile_summary_icons_use_selected_threshold(self, monkeypatch, capsys):
        medium_res = _result(
            [ValidationIssue("yamllint", Severity.MEDIUM, "trailing spaces", line=1)],
            path="a.yaml",
        )
        low_res = _result(
            [ValidationIssue("yamllint", Severity.LOW, "missing doc start", line=1)],
            path="b.yaml",
        )
        code = self._run_main(
            monkeypatch,
            ["--fail-on", "medium", "a.yaml", "b.yaml"],
            {"a.yaml": medium_res, "b.yaml": low_res},
        )
        out = capsys.readouterr().out
        assert code == 1
        assert "💥 a.yaml (1 issues)" in out
        assert "⚠️ b.yaml (1 issues)" in out

    def test_empty_file_info_notice_fails_only_at_info_threshold(self, tmp_path):
        empty = tmp_path / "empty.yaml"
        empty.write_text("", encoding="utf-8")

        low_text = _run_cli("--no-security", "--fail-on", "low", str(empty))
        low_junit = _run_cli("--no-security", "--fail-on", "low", "-f", "junit", str(empty))
        assert low_text.returncode == 0
        assert low_junit.returncode == 0
        assert ET.fromstring(low_junit.stdout).get("failures") == "0"
        assert ET.fromstring(low_junit.stdout).get("skipped") == "1"

        info_text = _run_cli("--no-security", "--fail-on", "info", str(empty))
        info_junit = _run_cli("--no-security", "--fail-on", "info", "-f", "junit", str(empty))
        assert info_text.returncode == 1
        assert "Found INFO or higher severity issues." in info_text.stdout
        assert info_junit.returncode == 1
        info_root = ET.fromstring(info_junit.stdout)
        assert info_root.get("failures") == "1"
        assert info_root.find("testsuite/testcase/failure").get("type") == "INFO"

    def test_json_and_sarif_keep_original_severities_regardless_of_fail_on(self, tmp_path):
        lint_file = tmp_path / "lint.yaml"
        lint_file.write_text("---\nkey: value   \n", encoding="utf-8")

        json_proc = _run_cli("--no-security", "--fail-on", "medium", "-f", "json", str(lint_file))
        assert json_proc.returncode == 1
        payload = json.loads(json_proc.stdout)
        assert payload["summary"]["medium"] == 1
        assert payload["summary"]["high"] == 0
        assert payload["issues"][0]["severity"] == "MEDIUM"

        sarif_proc = _run_cli("--no-security", "--fail-on", "medium", "-f", "sarif", str(lint_file))
        assert sarif_proc.returncode == 1
        sarif_result = json.loads(sarif_proc.stdout)["runs"][0]["results"][0]
        assert sarif_result["level"] == "warning"
        assert sarif_result["properties"]["severity"] == "MEDIUM"

    @pytest.mark.parametrize("threshold", FAIL_ON_CHOICES)
    def test_operational_error_still_fails_cli_and_junit_at_every_threshold(
        self, monkeypatch, capsys, threshold
    ):
        failed = _result(
            [
                ValidationIssue(
                    "yamllint",
                    Severity.HIGH,
                    "yamllint execution failed with exit code 2",
                    rule="operational-error",
                )
            ],
            tool_status=[
                ToolExecution("yamllint", ToolStatus.FAILED, "exit code 2"),
                ToolExecution("checkov", ToolStatus.SKIPPED, "security checks disabled"),
            ],
            path="broken.yaml",
        )

        text_code = self._run_main(
            monkeypatch,
            ["--no-security", "--fail-on", threshold, "broken.yaml"],
            {"broken.yaml": failed},
        )
        text_out = capsys.readouterr().out
        assert text_code == 1
        assert "incomplete" in text_out.lower()

        junit_code = self._run_main(
            monkeypatch,
            ["--no-security", "--fail-on", threshold, "-f", "junit", "broken.yaml"],
            {"broken.yaml": failed},
        )
        junit_root = ET.fromstring(capsys.readouterr().out)
        assert junit_code == 1
        assert junit_root.get("errors") == "1"
        assert junit_root.find("testsuite/testcase/error").get("type") == "operational"

    def test_results_to_junit_default_threshold_remains_high(self):
        issues = [
            ValidationIssue("yamllint", Severity.MEDIUM, "medium"),
            ValidationIssue("checkov", Severity.HIGH, "high"),
        ]
        root = ET.fromstring(results_to_junit([_result(issues)]))
        assert root.get("failures") == "1"
        assert root.get("skipped") == "1"
