"""
yamlguard.validators
=========================
Core validation functions.

  validate_yaml_syntax() — PyYAML syntax check
  run_yamllint()         — yamllint linting check
  run_checkov()          — checkov security check
  validate_yaml_file()   — orchestrates all three checks for one file
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys

import yaml
from yaml.constructor import ConstructorError
from yaml.reader import ReaderError

from yamlguard.models import (
    Severity,
    ToolAvailability,
    ToolExecution,
    ToolStatus,
    ValidationIssue,
    ValidationResult,
)
from yamlguard.output import print_colored

# ─────────────────────────────────────────────────────────────────────────────
PYTHON_EXECUTABLE = sys.executable
LARGE_FILE_WARNING_THRESHOLD = 1024 * 1024

# Issues carrying this rule mean "the tool did not finish", not "the file has a
# problem". Severity alone cannot express that distinction.
OPERATIONAL_ERROR_RULE = "operational-error"

EMPTY_FILE_RULE = "empty-file"
BINARY_FILE_RULE = "binary-file"
SYNTAX_ERROR_RULE = "syntax"
FILE_NOT_FOUND_RULE = "file-not-found"
PERMISSION_DENIED_RULE = "permission-denied"
READ_ERROR_RULE = "read-error"
ENCODING_ERROR_RULE = "encoding-error"

# Syntax-stage findings carrying these rules mean the input could not be read,
# decoded, or treated as text YAML — downstream linters/scanners must skip it.
UNVALIDATED_INPUT_RULES = frozenset(
    {
        BINARY_FILE_RULE,
        ENCODING_ERROR_RULE,
        FILE_NOT_FOUND_RULE,
        PERMISSION_DENIED_RULE,
        READ_ERROR_RULE,
    }
)

# Operational errors quote a short excerpt of tool output. Keep it bounded and
# strip anything that looks like a credential so reports stay safe to publish.
_MAX_DIAGNOSTIC_CHARS = 200
_SECRET_PATTERN = re.compile(
    r"(?i)\b([A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API_KEY|ACCESS_KEY|CREDENTIAL)[A-Z0-9_]*)"
    r"\s*[=:]\s*\S+"
)


def _bounded_diagnostic(text: str, limit: int = _MAX_DIAGNOSTIC_CHARS) -> str:
    """Return a single-line, length-bounded, secret-redacted excerpt of tool output."""
    collapsed = " ".join((text or "").split())
    collapsed = _SECRET_PATTERN.sub(r"\1=***", collapsed)
    if len(collapsed) > limit:
        collapsed = collapsed[: limit - 3] + "..."
    return collapsed


def _diagnostic_suffix(result: subprocess.CompletedProcess) -> str:
    """Build a ``": <excerpt>"`` suffix from a finished subprocess, or ``""``."""
    excerpt = _bounded_diagnostic(result.stderr) or _bounded_diagnostic(result.stdout)
    return f": {excerpt}" if excerpt else ""


# ─────────────────────────────────────────────────────────────────────────────
def warn_if_large_file(file_path: str) -> None:
    """Warn when security checks may be slow for a large YAML file."""
    try:
        file_size = os.path.getsize(file_path)
    except OSError:
        return

    if file_size > LARGE_FILE_WARNING_THRESHOLD:
        print_colored(
            "Warning: large YAML file detected. Security checks may be slow; "
            "use --no-security to skip them.",
            Severity.MEDIUM,
        )


def _yaml_issue(
    file_path: str,
    message: str,
    *,
    severity: Severity = Severity.CRITICAL,
    rule: str | None = None,
) -> ValidationIssue:
    """Build a ValidationIssue attributed to the ``yaml`` syntax stage."""
    return ValidationIssue(
        tool="yaml",
        severity=severity,
        message=message,
        rule=rule,
        file_path=file_path,
    )


def _binary_file_issue(file_path: str) -> ValidationIssue:
    return _yaml_issue(
        file_path,
        (
            f"File appears to be binary (contains null bytes): {file_path}. "
            "Rename or remove the file — it cannot be validated as YAML."
        ),
        rule=BINARY_FILE_RULE,
    )


def _check_readable_text_prefix(file_path: str) -> ValidationIssue | None:
    """Verify the file exists, is readable, and does not start with null bytes."""
    if not os.path.exists(file_path):
        return _yaml_issue(file_path, f"File not found: {file_path}", rule=FILE_NOT_FOUND_RULE)
    if not os.access(file_path, os.R_OK):
        return _yaml_issue(
            file_path, f"Permission denied: {file_path}", rule=PERMISSION_DENIED_RULE
        )
    try:
        with open(file_path, "rb") as raw:
            if b"\x00" in raw.read(8192):
                return _binary_file_issue(file_path)
    except OSError as e:
        return _yaml_issue(file_path, f"File reading error: {e!s}", rule=READ_ERROR_RULE)
    return None


def _yaml_error_issue(file_path: str, err: yaml.YAMLError) -> ValidationIssue:
    """Convert a PyYAML exception into a structured ValidationIssue."""
    if isinstance(err, ReaderError):
        if getattr(err, "character", None) == 0 or "#x0000" in str(err):
            return _binary_file_issue(file_path)
        return _yaml_issue(
            file_path,
            f"File contains non-printable characters and cannot be validated as YAML: {err!s}",
            rule=ENCODING_ERROR_RULE,
        )
    mark = getattr(err, "problem_mark", None)
    return ValidationIssue(
        tool="yaml",
        severity=Severity.CRITICAL,
        message=str(err),
        line=mark.line + 1 if mark else None,
        column=mark.column + 1 if mark else None,
        rule=SYNTAX_ERROR_RULE,
        file_path=file_path,
    )


class _ValidationLoader(yaml.SafeLoader):
    """Keep the source location when a scalar conversion raises a Python error."""

    def construct_object(self, node, deep=False):
        try:
            return super().construct_object(node, deep=deep)
        except (ValueError, KeyError, IndexError, AttributeError) as err:
            if not isinstance(node, yaml.ScalarNode):
                raise
            kind = node.tag.rsplit(":", 1)[-1]
            raise ConstructorError(None, None, f"Invalid {kind} value", node.start_mark) from err


def _load_yaml_documents(file_path: str) -> tuple[list[object], ValidationIssue | None]:
    """Decode ``file_path`` as UTF-8 and load all YAML documents."""
    try:
        with open(file_path, "r", encoding="utf-8") as file:
            return list(yaml.load_all(file, Loader=_ValidationLoader)), None
    except yaml.YAMLError as e:
        return [], _yaml_error_issue(file_path, e)
    except FileNotFoundError:
        return [], _yaml_issue(file_path, f"File not found: {file_path}", rule=FILE_NOT_FOUND_RULE)
    except PermissionError:
        return [], _yaml_issue(
            file_path, f"Permission denied: {file_path}", rule=PERMISSION_DENIED_RULE
        )
    except UnicodeDecodeError as e:
        return [], _yaml_issue(
            file_path,
            f"File encoding error (not valid UTF-8): {e!s}",
            rule=ENCODING_ERROR_RULE,
        )
    except OSError as e:
        return [], _yaml_issue(file_path, f"File reading error: {e!s}", rule=READ_ERROR_RULE)


# ─────────────────────────────────────────────────────────────────────────────
def validate_yaml_syntax(file_path: str) -> list[ValidationIssue]:
    """Validate YAML syntax using PyYAML.

    Returns ``INFO`` for empty, comment-only, or null-only documents,
    ``CRITICAL`` (``rule="syntax"``) for readable malformed YAML, and
    ``CRITICAL`` with an ``UNVALIDATED_INPUT_RULES`` rule when the file cannot
    be read, decoded as UTF-8, or appears to be binary.
    """
    preflight_issue = _check_readable_text_prefix(file_path)
    if preflight_issue is not None:
        return [preflight_issue]

    documents, load_issue = _load_yaml_documents(file_path)
    if load_issue is not None:
        return [load_issue]

    # #13 — Detect empty or null-only YAML documents.
    # safe_load_all returns [] for truly empty / whitespace / comment-only
    # files, and [None, ...] for files containing only explicit null or
    # empty documents. Both are syntactically valid, so keep them INFO.
    if not documents:
        return [
            _yaml_issue(
                file_path,
                "File is empty or contains only whitespace/comments.",
                severity=Severity.INFO,
                rule=EMPTY_FILE_RULE,
            )
        ]
    if all(doc is None for doc in documents):
        return [
            _yaml_issue(
                file_path,
                "File contains only explicit null or empty YAML document(s).",
                severity=Severity.INFO,
                rule=EMPTY_FILE_RULE,
            )
        ]
    return []


# ─────────────────────────────────────────────────────────────────────────────
def run_yamllint(file_path: str, timeout: int = 300) -> list[ValidationIssue]:
    """Run yamllint and parse results.

    Return codes from yamllint:
      0 — no problems found
      1 — one or more lint issues found (normal operation)
      anything else — configuration error or crash

    Only 0 and 1 are normal lint-result exits, so only those are parsed for
    findings. Any other exit is an operational error: it is reported with HIGH
    severity and its stdout is never interpreted as lint output, so a crash
    that happens to print something cannot masquerade as a clean scan.
    """
    issues: list[ValidationIssue] = []
    pattern = re.compile(r"^(.+?):(\d+):(\d+): \[([^\]]+)\] (.+?)(?: \(([^)]+)\))?$")

    try:
        result = subprocess.run(
            [PYTHON_EXECUTABLE, "-m", "yamllint", "-f", "parsable", file_path],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

        if result.returncode != 0 and "No module named yamllint" in result.stderr:
            issues.append(
                ValidationIssue(
                    tool="yamllint",
                    severity=Severity.HIGH,
                    message="yamllint is not installed or not available in the Python environment.",
                    rule=OPERATIONAL_ERROR_RULE,
                    file_path=file_path,
                )
            )
            return issues

        # Only 0 (clean) and 1 (findings) are normal lint-result exits.
        if result.returncode not in (0, 1):
            issues.append(
                ValidationIssue(
                    tool="yamllint",
                    severity=Severity.HIGH,
                    message=(
                        f"yamllint execution failed with exit code {result.returncode}"
                        f"{_diagnostic_suffix(result)}"
                    ),
                    rule=OPERATIONAL_ERROR_RULE,
                    file_path=file_path,
                )
            )
            return issues

        for line in result.stdout.strip().split("\n"):
            if line.strip():
                match = pattern.match(line)
                if match:
                    _parsed_file, line_num, col_num, level, message, rule = match.groups()
                    severity = Severity.MEDIUM if level == "error" else Severity.LOW
                    issues.append(
                        ValidationIssue(
                            tool="yamllint",
                            severity=severity,
                            message=message.strip(),
                            line=int(line_num),
                            column=int(col_num),
                            rule=rule or level,
                            file_path=file_path,
                        )
                    )
                else:
                    # Fallback for unexpected format
                    issues.append(
                        ValidationIssue(
                            tool="yamllint",
                            severity=Severity.MEDIUM,
                            message=line.strip(),
                            file_path=file_path,
                        )
                    )

    except subprocess.TimeoutExpired:
        issues.append(
            ValidationIssue(
                tool="yamllint",
                severity=Severity.HIGH,
                message=f"yamllint execution timed out after {timeout} seconds.",
                rule=OPERATIONAL_ERROR_RULE,
                file_path=file_path,
            )
        )
    except OSError as e:
        issues.append(
            ValidationIssue(
                tool="yamllint",
                severity=Severity.HIGH,
                message=f"yamllint execution failed: {e!s}",
                rule=OPERATIONAL_ERROR_RULE,
                file_path=file_path,
            )
        )

    return issues


# ─────────────────────────────────────────────────────────────────────────────
def _checkov_operational_error(file_path: str, reason: str) -> ValidationIssue:
    """Build a HIGH-severity issue describing a Checkov run that did not complete."""
    return ValidationIssue(
        tool="checkov",
        severity=Severity.HIGH,
        message=f"checkov execution failed: {reason}",
        rule=OPERATIONAL_ERROR_RULE,
        file_path=file_path,
    )


def _parse_checkov_report(data: object) -> list[dict] | None:
    """Return the report dicts in a Checkov payload, or None if the shape is unexpected."""
    if isinstance(data, dict):
        reports = [data]
    elif isinstance(data, list):
        reports = data
    else:
        return None

    # An empty list is Checkov's "no applicable framework" answer, not a failure.
    if not reports:
        return []
    if not all(isinstance(report, dict) for report in reports):
        return None
    # A usable report carries a "results" object, or is checkov's summary-only
    # form (counts, no "results") returned when no framework applies to the file.
    if not any(
        isinstance(report.get("results"), dict) or isinstance(report.get("failed"), int)
        for report in reports
    ):
        return None
    return reports


def run_checkov(file_path: str, timeout: int = 300) -> list[ValidationIssue]:
    """Run checkov and parse results.

    Checkov exits 0 when nothing failed and 1 when checks failed; both are
    normal. Any other exit, empty output on exit 1, unparseable JSON, or an unexpected
    payload shape is an operational error reported at HIGH severity, so an
    incomplete scan can never be mistaken for a clean one.
    """
    issues: list[ValidationIssue] = []

    try:
        result = subprocess.run(
            [
                PYTHON_EXECUTABLE,
                "-m",
                "checkov.main",
                "-f",
                file_path,
                "--output",
                "json",
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

        if result.returncode not in (0, 1):
            issues.append(
                _checkov_operational_error(
                    file_path,
                    f"exit code {result.returncode}{_diagnostic_suffix(result)}",
                )
            )
            return issues

        if not result.stdout.strip():
            if result.returncode == 0:
                return issues  # exit 0 and no report: nothing applicable to scan
            issues.append(
                _checkov_operational_error(
                    file_path,
                    f"no report produced (exit code {result.returncode})"
                    f"{_diagnostic_suffix(result)}",
                )
            )
            return issues

        try:
            data = json.loads(result.stdout)
        except json.JSONDecodeError as e:
            issues.append(
                _checkov_operational_error(
                    file_path,
                    f"could not parse JSON report ({e.msg} at line {e.lineno})",
                )
            )
            return issues

        reports = _parse_checkov_report(data)
        if reports is None:
            issues.append(
                _checkov_operational_error(
                    file_path,
                    f"unexpected report structure ({type(data).__name__})",
                )
            )
            return issues

        for report in reports:
            results = report.get("results")
            if not isinstance(results, dict):
                continue
            for check in results.get("failed_checks", []) or []:
                if not isinstance(check, dict):
                    continue
                severity_map = {
                    "CRITICAL": Severity.CRITICAL,
                    "HIGH": Severity.HIGH,
                    "MEDIUM": Severity.MEDIUM,
                    "LOW": Severity.LOW,
                }
                severity = severity_map.get(
                    str(check.get("severity") or "HIGH").upper(),
                    Severity.HIGH,
                )

                line_num = None
                if check.get("file_line_range") and len(check["file_line_range"]) > 0:
                    line_num = check["file_line_range"][0]

                issues.append(
                    ValidationIssue(
                        tool="checkov",
                        severity=severity,
                        message=check.get("check_name", "Security check failed"),
                        line=line_num,
                        rule=check.get("check_id", ""),
                        file_path=file_path,
                    )
                )

    except subprocess.TimeoutExpired:
        issues.append(
            ValidationIssue(
                tool="checkov",
                severity=Severity.HIGH,
                message=f"checkov execution timed out after {timeout} seconds.",
                rule=OPERATIONAL_ERROR_RULE,
                file_path=file_path,
            )
        )
    except OSError as e:
        issues.append(
            ValidationIssue(
                tool="checkov",
                severity=Severity.HIGH,
                message=f"checkov execution failed: {e!s}",
                rule=OPERATIONAL_ERROR_RULE,
                file_path=file_path,
            )
        )

    return issues


# ─────────────────────────────────────────────────────────────────────────────
def _tool_execution(tool: str, issues: list[ValidationIssue]) -> ToolExecution:
    """Derive how a tool ran from the issues it returned."""
    failure = next((i for i in issues if i.rule == OPERATIONAL_ERROR_RULE), None)
    if failure is None:
        return ToolExecution(tool, ToolStatus.COMPLETED)
    return ToolExecution(tool, ToolStatus.FAILED, failure.message)


def _summarize_issues(issues: list[ValidationIssue]) -> dict[str, int]:
    """Count issues by severity level plus total."""
    return {
        "total": len(issues),
        "critical": sum(1 for i in issues if i.severity == Severity.CRITICAL),
        "high": sum(1 for i in issues if i.severity == Severity.HIGH),
        "medium": sum(1 for i in issues if i.severity == Severity.MEDIUM),
        "low": sum(1 for i in issues if i.severity == Severity.LOW),
        "info": sum(1 for i in issues if i.severity == Severity.INFO),
    }


_UNVALIDATED_REASON_BY_RULE = {
    BINARY_FILE_RULE: "binary input",
    ENCODING_ERROR_RULE: "undecodable input",
    FILE_NOT_FOUND_RULE: "file not found",
    PERMISSION_DENIED_RULE: "permission denied",
    READ_ERROR_RULE: "unreadable input",
}


def _unvalidated_input_reason(syntax_issues: list[ValidationIssue]) -> str | None:
    """Return a short reason if syntax-stage findings mean the file cannot be scanned."""
    for issue in syntax_issues:
        if issue.rule in UNVALIDATED_INPUT_RULES:
            return _UNVALIDATED_REASON_BY_RULE[issue.rule]
        if issue.severity != Severity.INFO and issue.rule != SYNTAX_ERROR_RULE:
            return "unreadable or invalid input"
    return None


def _skipped_checkov(
    no_security: bool,
    tools: ToolAvailability,
    *,
    unvalidated_reason: str | None = None,
) -> tuple[ToolExecution, str] | None:
    """Return a skip status and display label if Checkov should not run."""
    if no_security:
        return (
            ToolExecution("checkov", ToolStatus.SKIPPED, "security checks disabled"),
            "--no-security",
        )
    if not tools.checkov:
        return (
            ToolExecution("checkov", ToolStatus.SKIPPED, "checkov not available"),
            "checkov not available",
        )
    if unvalidated_reason is not None:
        return (
            ToolExecution("checkov", ToolStatus.SKIPPED, f"skipped: {unvalidated_reason}"),
            unvalidated_reason,
        )
    return None


def _unvalidated_result(
    file_path: str,
    syntax_issues: list[ValidationIssue],
    unvalidated_reason: str,
    checkov_skip: tuple[ToolExecution, str] | None,
    say,
) -> ValidationResult:
    """Build a failed ValidationResult and skip downstream tools for unreadable/binary input."""
    say(f"❌ Input could not be validated ({unvalidated_reason})", Severity.CRITICAL)
    tool_status = [ToolExecution("yamllint", ToolStatus.SKIPPED, f"skipped: {unvalidated_reason}")]
    say(f"\n⚠️  yamllint skipped ({unvalidated_reason})", Severity.MEDIUM)

    if checkov_skip is not None:
        execution, skipped_by = checkov_skip
        tool_status.append(execution)
        say(f"\n⚠️  Security checks skipped ({skipped_by})", Severity.MEDIUM)

    return ValidationResult(
        file_path=file_path,
        syntax_valid=False,
        issues=list(syntax_issues),
        summary=_summarize_issues(syntax_issues),
        tool_status=tool_status,
    )


def _syntax_stage_valid(syntax_issues: list[ValidationIssue], say) -> bool:
    """Report syntax-stage outcome and return whether YAML syntax is valid."""
    if any(issue.severity != Severity.INFO for issue in syntax_issues):
        say("❌ Syntax validation failed", Severity.CRITICAL)
        return False
    if syntax_issues:
        say("✅ Syntax validation passed (informational notice)", Severity.INFO)
    else:
        say("✅ Syntax validation passed", Severity.INFO)
    return True


def _run_yamllint_stage(
    file_path: str, timeout: int, say
) -> tuple[list[ValidationIssue], ToolExecution]:
    """Run yamllint and report the outcome of the lint stage."""
    say("\n🔧 Running yamllint...", Severity.INFO)
    issues = run_yamllint(file_path, timeout=timeout)
    execution = _tool_execution("yamllint", issues)

    if execution.failed:
        say("❌ yamllint did not complete", Severity.HIGH)
    elif issues:
        say(f"⚠️  Found {len(issues)} linting issues", Severity.MEDIUM)
    else:
        say("✅ No linting issues found", Severity.INFO)
    return issues, execution


def validate_yaml_file(
    file_path: str,
    tools: ToolAvailability | None = None,
    timeout: int = 300,
    no_security: bool = False,
    quiet: bool = False,
) -> ValidationResult:
    """Validate a YAML file using all available tools.

    Informational syntax findings (such as empty or null-only documents) keep
    ``syntax_valid=True``. Readable files with YAML syntax errors mark
    ``syntax_valid=False`` while still running enabled tools. Unreadable,
    undecodable, and binary files mark ``syntax_valid=False`` and skip
    downstream scans.

    Args:
        file_path:   Path to the YAML file to validate.
        tools:       Which external tools are available (assumed available if None).
        timeout:     Subprocess timeout in seconds.
        no_security: Skip Checkov security checks.
        quiet:       Suppress all progress output (used in JSON mode so stdout stays clean).
    """
    if tools is None:
        tools = ToolAvailability()

    def _say(text: str, severity: Severity = Severity.INFO, bold: bool = False) -> None:
        if not quiet:
            print_colored(text, severity, bold=bold)

    _say(f"\n🔍 Validating: {file_path}", Severity.INFO, bold=True)
    _say("=" * 60, Severity.INFO)

    all_issues: list[ValidationIssue] = []
    tool_status: list[ToolExecution] = []

    # 1. Check YAML syntax
    _say("\n📋 Checking YAML syntax...", Severity.INFO)
    syntax_issues = validate_yaml_syntax(file_path)
    all_issues.extend(syntax_issues)

    unvalidated_reason = _unvalidated_input_reason(syntax_issues)
    if unvalidated_reason is not None:
        checkov_skip = _skipped_checkov(no_security, tools, unvalidated_reason=unvalidated_reason)
        return _unvalidated_result(
            file_path,
            syntax_issues,
            unvalidated_reason,
            checkov_skip,
            _say,
        )

    syntax_valid = _syntax_stage_valid(syntax_issues, _say)

    # 2. Run yamllint
    if tools.yamllint:
        yamllint_issues, execution = _run_yamllint_stage(file_path, timeout, _say)
        all_issues.extend(yamllint_issues)
    else:
        reason = "yamllint disabled or unavailable"
        execution = ToolExecution("yamllint", ToolStatus.SKIPPED, reason)
        _say(f"\n⚠️  Linting skipped ({reason})", Severity.MEDIUM)
    tool_status.append(execution)

    # 3. Run checkov (if available)
    checkov_skip = _skipped_checkov(no_security, tools)
    if checkov_skip is not None:
        execution, skipped_by = checkov_skip
        tool_status.append(execution)
        _say(f"\n⚠️  Security checks skipped ({skipped_by})", Severity.MEDIUM)
    else:
        if not quiet:
            warn_if_large_file(file_path)
        _say("\n🔒 Running security checks (checkov)...", Severity.INFO)
        checkov_issues = run_checkov(file_path, timeout=timeout)
        all_issues.extend(checkov_issues)
        tool_status.append(_tool_execution("checkov", checkov_issues))

        if tool_status[-1].failed:
            _say("❌ checkov did not complete", Severity.HIGH)
        elif checkov_issues:
            _say(f"🚨 Found {len(checkov_issues)} security issues", Severity.HIGH)
        else:
            _say("✅ No security issues found", Severity.INFO)

    return ValidationResult(
        file_path=file_path,
        syntax_valid=syntax_valid,
        issues=all_issues,
        summary=_summarize_issues(all_issues),
        tool_status=tool_status,
    )


__all__ = [
    "BINARY_FILE_RULE",
    "EMPTY_FILE_RULE",
    "ENCODING_ERROR_RULE",
    "FILE_NOT_FOUND_RULE",
    "LARGE_FILE_WARNING_THRESHOLD",
    "OPERATIONAL_ERROR_RULE",
    "PERMISSION_DENIED_RULE",
    "READ_ERROR_RULE",
    "SYNTAX_ERROR_RULE",
    "UNVALIDATED_INPUT_RULES",
    "run_checkov",
    "run_yamllint",
    "validate_yaml_file",
    "validate_yaml_syntax",
    "warn_if_large_file",
]
