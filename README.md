# yamlguard

**One command for YAML syntax, style and optional security checks.**

A duplicate key can silently undo your edit. yamlguard shows you the exact line, collects findings in one report and lets you choose which ones fail CI.

![yamlguard checks vars.yml. Syntax passes, but yamllint finds a duplicate replicas key at line 3, column 1.](docs/assets/yamlguard.png)

## Quick start

Pick one method and replace `vars.yml` with your filename.

**Python 3.9+** · Install once from [PyPI](https://pypi.org/project/yamlguard/), then run the second line for each check.

```bash
python -m pip install yamlguard
yamlguard vars.yml --no-security
```

**Docker** · Run from your YAML folder on Linux or macOS. Windows setup is below.

```bash
docker run --rm -v "${PWD}:/data:ro" \
  pooyanazad/yamlguard:latest vars.yml
```

Use `./configs/` instead of `vars.yml` to scan a folder and its subfolders.

## Ansible example

I built yamlguard to catch mistakes while I still had the file open. Say you change the replica count to 5 but miss an old line further down.

```yaml
---
replicas: 5
replicas: 2
```

PyYAML keeps the last value, `2`. yamlguard flags the duplicate on line 3.

Remove `replicas: 2` and run the check again. You should see `No issues found.`

## Common options

| Goal | Option |
| --- | --- |
| Fail on lint errors | `--fail-on medium` |
| Skip Checkov | `--no-security` |
| Print JSON | `--format json` |
| Show all options | `--help` |

<details>
<summary><strong>Security checks and CI</strong></summary>

Docker includes Checkov for scanning Kubernetes manifests and other supported files. To run the same checks with Python, install the security extra.

```bash
python -m pip install "yamlguard[security]"
yamlguard deployment.yaml --require-security
```

By default, lint errors pass and yamlguard warns if Checkov is missing. In version 3.6.0+, use `--fail-on medium` to block lint errors and `--require-security` to require Checkov.

Use `--format junit` or `--format sarif` for CI reports. Exit codes are `0` for a pass, `1` for failed or incomplete validation and `2` for invalid arguments.

</details>

<details>
<summary><strong>Docker paths and Windows setup</strong></summary>

Docker mounts the current folder read-only at `/data`. Use relative paths and make sure the container’s non-root user can read the folder and files.

On Windows, use Docker Desktop with Linux containers. Run this in PowerShell.

```powershell
docker run --rm -v "${PWD}:/data:ro" pooyanazad/yamlguard:latest vars.yml
```

In Command Prompt, replace `${PWD}` with `%cd%`.

</details>

<details>
<summary><strong>Latest release</strong></summary>

<!-- RELEASE_NOTES_START -->
### v3.6.0-20261217 (2026-12-17)

**Changes since `v3.5.2-20261123`** (9 non-merge commits).

- Use `--require-security` to fail a CI run when Checkov is unavailable. The default still permits syntax and lint checks without Checkov.
- Choose the minimum failing severity with `--fail-on`. The default is `high`. The threshold controls the exit status and JUnit failures while preserving the original finding severities.

[Full changelog](https://github.com/pooyanazad/yamlguard/compare/v3.5.2-20261123...v3.6.0-20261217)

**Docker image:** `pooyanazad/yamlguard:v3.6.0-20261217`

<!-- RELEASE_NOTES_END -->

</details>

---

[Releases](https://github.com/pooyanazad/yamlguard/releases) · [Issues](https://github.com/pooyanazad/yamlguard/issues) · [Contributing](https://github.com/pooyanazad/yamlguard/blob/main/CONTRIBUTING.md) · [MIT](https://github.com/pooyanazad/yamlguard/blob/main/LICENSE)
