# yamlguard

Catch syntax errors, duplicate keys and formatting issues in YAML before you commit.

## Quick start

In your YAML folder, pick one method and replace `vars.yml` with your filename.

**Python 3.9+** · Install from [PyPI](https://pypi.org/project/yamlguard/) once. Run the second line for each check.

```bash
python -m pip install yamlguard
yamlguard vars.yml --no-security
```

**Docker** · Includes Python and Checkov for infrastructure security checks.

```bash
docker run --rm -v "${PWD}:/data:ro" pooyanazad/yamlguard:latest vars.yml
```

**Checking a folder?** Replace `vars.yml` with `./configs/` to scan all YAML files inside it.

## A duplicate key in an Ansible file

I built yamlguard to catch mistakes while I still had the file open. Say you change the replica count from 2 to 5 but leave the old line in `vars.yml`.

```yaml
---
replicas: 2
replicas: 5
```

The file loads, but yamlguard flags the duplicate on line 3.

```text
[yamllint] [key-duplicates] duplication of key "replicas" in mapping (Line 3, Col 1)
```

Remove `replicas: 2` and run the check again. You should see `No issues found.`

## Common options

| Goal | Option |
| --- | --- |
| Fail on lint errors in CI | `--fail-on medium` |
| Skip security checks | `--no-security` |
| Save a JSON report | `--format json > results.json` |
| See all options | `--help` |

<details>
<summary>Security checks and CI</summary>

To scan Kubernetes manifests and other supported files with Python, install Checkov and run without `--no-security`.

```bash
python -m pip install "yamlguard[security]"
yamlguard deployment.yaml --require-security
```

By default, lint errors pass and yamlguard warns if Checkov is missing. In version 3.6.0+, use `--fail-on medium` to block lint errors and `--require-security` to require Checkov.

Use `--format junit` or `--format sarif` for CI reports. Exit codes are `0` for a pass, `1` for failed or incomplete validation and `2` for invalid arguments.

</details>

<details>
<summary>Docker paths and Windows setup</summary>

Docker mounts the current folder read-only at `/data`. Use relative paths and make sure the container’s non-root user can read the folder and files.

On Windows, use Docker Desktop with Linux containers. The command above works in PowerShell. In Command Prompt, replace `${PWD}` with `%cd%`.

</details>

<details>
<summary>Latest release</summary>

<!-- RELEASE_NOTES_START -->
### v3.6.0-20261217 (2026-12-17)

**Changes since `v3.5.2-20261123`** (9 non-merge commits).

- Use `--require-security` to fail a CI run when Checkov is unavailable. The default still permits syntax and lint checks without Checkov.
- Choose the minimum failing severity with `--fail-on`. The default is `high`. The threshold controls the exit status and JUnit failures while preserving the original finding severities.

[Full changelog](https://github.com/pooyanazad/yamlguard/compare/v3.5.2-20261123...v3.6.0-20261217)

**Docker image:** `pooyanazad/yamlguard:v3.6.0-20261217`

<!-- RELEASE_NOTES_END -->

</details>

[Releases](https://github.com/pooyanazad/yamlguard/releases) · [Report an issue](https://github.com/pooyanazad/yamlguard/issues) · [Contributing](https://github.com/pooyanazad/yamlguard/blob/main/CONTRIBUTING.md) · [MIT license](https://github.com/pooyanazad/yamlguard/blob/main/LICENSE)
