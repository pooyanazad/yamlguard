# yamlguard

[![CI](https://github.com/pooyanazad/yamlguard/actions/workflows/docker-build.yml/badge.svg)](https://github.com/pooyanazad/yamlguard/actions/workflows/docker-build.yml)
[![PyPI](https://img.shields.io/pypi/v/yamlguard.svg)](https://pypi.org/project/yamlguard/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

I wanted to catch YAML mistakes while I still had the file open. I built yamlguard so I could do that with one Docker command.

Say you’re about to launch a job in Ansible Tower. You meant to change `replicas` from 2 to 5 in `vars.yml`, but you left the old line in place.

```yaml
---
replicas: 2
replicas: 5
```

PyYAML reads this as `replicas: 5`. The duplicate is easy to miss. Save the example as `vars.yml` and run this from the same folder on Linux or macOS.

```bash
docker run --rm -v "$(pwd):/data:ro" pooyanazad/yamlguard:latest vars.yml --no-security
```

```text
MEDIUM:
  • [yamllint] [key-duplicates] duplication of key "replicas" in mapping (Line 3, Col 1)
```

yamlguard checks syntax with PyYAML, then runs yamllint. The duplicate on line 3 is a **Medium** lint error. By default, yamlguard reports it and exits with `0`. Add `--fail-on medium` (3.6.0+) to make CI fail until you remove the extra line.

## Run with Docker

The command above mounts the current folder read-only at `/data`. Use paths relative to that folder. The container runs as a non-root user and needs read access to your files.

The image includes Checkov. Drop `--no-security` to scan supported infrastructure files such as Kubernetes manifests.

```bash
docker run --rm -v "$(pwd):/data:ro" pooyanazad/yamlguard:latest ./configs/
```

On Windows, use Docker Desktop with Linux containers.

```powershell
# PowerShell
docker run --rm -v "${PWD}:/data:ro" pooyanazad/yamlguard:latest vars.yml --no-security
```

```bat
REM Command Prompt
docker run --rm -v "%cd%:/data:ro" pooyanazad/yamlguard:latest vars.yml --no-security
```

Images support `linux/amd64` and `linux/arm64`. For reproducible CI runs, replace `:latest` with the [versioned tag](#latest-release).

## Run with Python

Use Python 3.9 or newer. To create a virtual environment, run these commands on Linux or macOS.

```bash
python3 -m venv .venv
source .venv/bin/activate
```

On Windows, run `py -m venv .venv`, then `.\.venv\Scripts\Activate.ps1` in PowerShell or `.venv\Scripts\activate` in Command Prompt.

Install the CLI from PyPI and try the same file.

```bash
python -m pip install yamlguard
yamlguard vars.yml --no-security
```

You can also run `python -m yamlguard`. To add Checkov or upgrade an older installation with security checks, run the following in the same environment.

```bash
python -m pip install --upgrade "yamlguard[security]>=3.6.0"
```

## Check a project

```bash
yamlguard vars.yml deployment.yaml   # Check several files
yamlguard ./configs/                 # Find .yaml and .yml files recursively
yamlguard "./configs/**/*.yaml"      # Let yamlguard expand the pattern
yamlguard deployment.yaml --timeout 60
```

Docker accepts the same arguments after the image name. The timeout applies to each validator subprocess. File discovery skips symbolic links. Missing paths produce a warning, and the command fails if no files remain.

## Use in CI

```bash
yamlguard ./configs/ --fail-on medium --require-security --format junit > test-results.xml
```

`--fail-on` and `--require-security` require **yamlguard 3.6.0+**. Version 3.5.2 rejects them with exit code 2. Check your version with `yamlguard --version` and available flags with `yamlguard --help`.

- `--fail-on` sets the lowest severity that fails the command and counts as a JUnit failure. Choose `critical`, `high` (default), `medium`, `low` or `info`. Reported severities stay the same.
- `--require-security` fails if Checkov is missing. By default, yamlguard warns and continues with syntax and lint checks. A file outside Checkov’s supported frameworks can still return no findings. Use `--no-security` to skip Checkov entirely. The two security flags are mutually exclusive.

Syntax errors are Critical. Checkov findings without a severity count as High. Lint errors are Medium and warnings are Low. Empty, comment-only and null-only files get an Info notice.

| Exit code | Meaning |
| --- | --- |
| `0` | All findings fall below the threshold, or the file is clean. |
| `1` | A finding reached the threshold, input was invalid, no files matched, a required tool was missing or a validator failed or timed out. |
| `2` | Invalid arguments. |

Readable files with syntax errors still get lint feedback. Binary, non-UTF-8 and unreadable files fail validation and skip downstream checks.

### Save a report

```bash
yamlguard ./configs/ --format json > results.json
yamlguard ./configs/ --format sarif > results.sarif
```

JSON returns one object for a single file and an array for multiple files. Use JUnit XML for test results or SARIF 2.1.0 for code scanning. Reports go to stdout and warnings go to stderr.

## Project links

[Releases](https://github.com/pooyanazad/yamlguard/releases) · [Report an issue](https://github.com/pooyanazad/yamlguard/issues) · [Contributing](CONTRIBUTING.md) · [Maintainer release guide](release-notes/README.md)

## Latest release

<!-- RELEASE_NOTES_START -->
### v3.6.0-20261217 (2026-12-17)

**Changes since `v3.5.2-20261123`** (9 non-merge commits).

- Use `--require-security` to fail a CI run when Checkov is unavailable. The default still permits syntax and lint checks without Checkov.
- Choose the minimum failing severity with `--fail-on`. The default is `high`. The threshold controls the exit status and JUnit failures while preserving the original finding severities.

[Full changelog](https://github.com/pooyanazad/yamlguard/compare/v3.5.2-20261123...v3.6.0-20261217)

**Docker image:** `pooyanazad/yamlguard:v3.6.0-20261217`

<!-- RELEASE_NOTES_END -->
