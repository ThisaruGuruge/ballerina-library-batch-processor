# GitHub Batch Pull Request Processor

A command-line tool for applying a defined set of file changes across multiple GitHub repositories and opening pull requests for each one.

---

## Table of Contents

- [Prerequisites](#prerequisites)
- [Introduction](#introduction)
- [Flags](#flags)
- [Input Files](#input-files)
  - [Repository List](#repository-list)
  - [Changes File](#changes-file)
    - [Generating the keyword registry from Ballerina Central](#generating-the-keyword-registry-from-ballerina-central)
- [Workflow](#workflow)

---

## Prerequisites

The following must be available in the environment before running the script.

- **Python 3.8+**
- **Git** — used to clone, fetch, branch, commit, and push repositories.
- **GitHub CLI (`gh`)** — used to create and query pull requests. Must be authenticated against the target GitHub organization. The script reads the `packagePAT` environment variable and passes it as `GH_TOKEN`.
- **Environment variables**:
  - `packagePAT` — a GitHub Personal Access Token with read/write access to the target repositories. Used for both `gh` CLI authentication and as `GH_TOKEN`.
  - `packageUser` — the GitHub username associated with the PAT. The script warns if this is absent but does not block execution.
- **Ballerina distribution tool (`bal`)** — required only when `--build` is set. The script reads `ballerinaLangVersion` from each repository's `gradle.properties` and switches the active distribution using `bal dist use` or `bal dist pull`. This operation requires `sudo` access.

---

## Introduction

`batch_pull_requests.py` automates the process of applying a uniform set of changes across many Ballerina library package repositories hosted under the `ballerina-platform` GitHub organization. Rather than manually editing and raising pull requests for each repository, you define the changes once in a JSON file, supply a list of repositories, and the script handles cloning, branching, applying changes, building, committing, pushing, and opening pull requests.

Typical use cases include:

- Propagating a new workflow file or configuration template to all connector repositories.
- Performing a find-and-replace across a shared configuration file such as `Ballerina.toml` or `build.gradle`.
- Standardizing `keywords` metadata in `Ballerina.toml` across connector packages using a centralized keyword registry.
- Removing deprecated files or renaming existing ones in bulk.

The script processes repositories sequentially. For each repository, it applies every change defined in the changes file and, if all conditions are met, commits the result and raises a pull request. A summary of created pull request links and failed repositories is printed at the end.

---

## Flags

| Flag Name       | Flag                | Usage                                                                                                                                                                                   | Sample                                                 |
| --------------- | ------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------ |
| Repository List | `--repository-list` | **Required.** Path to the JSON file listing the repositories to process.                                                                                                                | `--repository-list inputs/repo_list.json`              |
| Clone Root      | `--clone-root`      | **Required.** Directory under which repositories will be cloned. Created automatically if it does not exist.                                                                            | `--clone-root /tmp/repos`                              |
| PR Title        | `--pr-title`        | **Required.** Title for the pull requests. The prefix `[Automated]` is added automatically.                                                                                             | `--pr-title "Update Ballerina.toml keywords"`          |
| Changes File    | `--changes-file`    | **Required.** Path to the JSON file defining the changes to apply.                                                                                                                      | `--changes-file changes.json`                          |
| Branch Name     | `--branch-name`     | Branch to check out or create in each repository. Defaults to `main` if not provided.                                                                                                   | `--branch-name automated/keyword-update`               |
| Commit Message  | `--commit-message`  | Commit message used when committing changes. Defaults to `Update files`.                                                                                                                | `--commit-message "Update keywords in Ballerina.toml"` |
| Build Command   | `--build-command`   | The shell command used to build each repository when `--build` is set. Defaults to `./gradlew clean build`.                                                                             | `--build-command "./gradlew build"`                    |
| Hard Reset      | `--hard-reset`      | Boolean flag. When set, resets the working branch to `origin/<default-branch>` before applying changes. Useful for rerunning the script cleanly over a branch that already has commits. | `--hard-reset`                                         |
| Force Push      | `--force-push`      | Boolean flag. When set, pushes with `--force`. Required if the branch history has been rewritten via `--hard-reset`.                                                                    | `--force-push`                                         |
| Build           | `--build`           | Boolean flag. When set, runs the build command in each repository after applying changes. Repositories that fail to build are skipped — no commit or PR is created for them.            | `--build`                                              |
| Dry Run         | `--dry-run`         | Boolean flag. When set, applies changes locally and logs what would happen, but does not commit, push, or create pull requests.                                                         | `--dry-run`                                            |

**Example invocation:**

```bash
python batch_pull_requests.py \
  --repository-list inputs/repo_list.json \
  --clone-root /tmp/repos \
  --changes-file changes.json \
  --branch-name automated/keyword-update \
  --pr-title "Standardize Ballerina.toml keywords" \
  --commit-message "Standardize keywords in Ballerina.toml" \
  --build \
  --dry-run
```

---

## Input Files

### Repository List

A JSON file containing the list of repositories to process. Each entry must have a `name` field matching the repository name under the `ballerina-platform` GitHub organization. Entries with an empty `name` are skipped with a warning.

**Structure:**

```json
{
  "repositories": [
    { "name": "module-ballerinax-kafka" },
    { "name": "module-ballerinax-github" },
    { "name": "module-ballerinax-salesforce" }
  ]
}
```

**Fields:**

| Field                 | Type   | Required | Description                                                             |
| --------------------- | ------ | -------- | ----------------------------------------------------------------------- |
| `repositories`        | array  | Yes      | List of repository objects.                                             |
| `repositories[].name` | string | Yes      | The repository name as it appears on GitHub under `ballerina-platform`. |

---

### Changes File

A JSON file defining the changes to apply to each repository. All changes are applied to every repository in the list. The file must conform to `changes.schema.json`.

**Top-level structure:**

```json
{
  "changes": []
}
```

Each element of the `changes` array is an object with a `type` field that determines which operation is performed and what additional fields are required.

---

#### Change Types

**`add`** — Copy a local file into the repository.

```json
{
  "type": "add",
  "source_file": "templates/CODEOWNERS",
  "destination_file": "CODEOWNERS"
}
```

| Field              | Required | Description                                                                 |
| ------------------ | -------- | --------------------------------------------------------------------------- |
| `source_file`      | Yes      | Path to the local source file (relative to the script's working directory). |
| `destination_file` | Yes      | Destination path within the repository.                                     |

---

**`remove`** — Delete a file from the repository.

```json
{
  "type": "remove",
  "destination_file": ".github/workflows/deprecated-workflow.yml"
}
```

| Field              | Required | Description                                       |
| ------------------ | -------- | ------------------------------------------------- |
| `destination_file` | Yes      | Path to the file to delete within the repository. |

---

**`modify`** — Replace an exact string within a file, matched line by line.

```json
{
  "type": "modify",
  "destination_file": "build.gradle",
  "replace": "version = '1.0.0'",
  "replace_with": "version = '2.0.0'\n"
}
```

| Field              | Required | Description                                                                                                   |
| ------------------ | -------- | ------------------------------------------------------------------------------------------------------------- |
| `destination_file` | Yes      | Path to the file to modify within the repository.                                                             |
| `replace`          | Yes      | The exact string to search for. Each line containing this substring is replaced entirely with `replace_with`. |
| `replace_with`     | No       | The replacement text. Defaults to an empty string if omitted.                                                 |

---

**`regex_replace`** — Replace content in a file using a regular expression, matched line by line.

```json
{
  "type": "regex_replace",
  "destination_file": "build-config/resources/Ballerina.toml",
  "pattern": "^graalvmCompatible\\s*=.*",
  "replacement": ""
}
```

| Field              | Required | Description                                                                                                                                            |
| ------------------ | -------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `destination_file` | Yes      | Path to the file to modify within the repository.                                                                                                      |
| `pattern`          | Yes      | A Python-compatible regular expression. Applied with `re.search` per line (matches anywhere in the line). Must be JSON-escaped (e.g., `\\s` for `\s`). |
| `replacement`      | No       | Replacement string. Defaults to an empty string. Lines that reduce to whitespace after substitution are removed entirely.                              |

---

**`rename`** — Rename or move a file within the repository.

```json
{
  "type": "rename",
  "source_file": "old-config.yml",
  "new_name": "config.yml"
}
```

| Field         | Required | Description                                     |
| ------------- | -------- | ----------------------------------------------- |
| `source_file` | Yes      | Current path of the file within the repository. |
| `new_name`    | Yes      | New path or filename within the repository.     |

---

**`keyword_update`** — Update the `keywords` field in `build-config/resources/Ballerina.toml` for each repository using a centralized keyword registry. Existing `Vendor/`, `Area/`, and `Type/` prefixed keywords are replaced with the values from the registry. All other keywords are preserved.

```json
{
  "type": "keyword_update",
  "keyword_list": "inputs/keywords_list.json"
}
```

| Field          | Required | Description                             |
| -------------- | -------- | --------------------------------------- |
| `keyword_list` | Yes      | Path to the keyword registry JSON file. |

**Connector name derivation.** The script determines which registry entry to use by splitting the repository name on `-` and taking the last segment. This must match a key in the registry exactly. For example:

| Repository name                                   | Derived key                     |
| ------------------------------------------------- | ------------------------------- |
| `module-ballerinax-kafka`                         | `kafka`                         |
| `module-ballerinax-github`                        | `github`                        |
| `module-ballerinax-googleapis.drive`              | `googleapis.drive`              |
| `module-ballerinax-hubspot.crm.engagements.tasks` | `hubspot.crm.engagements.tasks` |

If the derived key is not found in the registry, the repository is skipped for this change and an error is logged.

The keyword registry file maps each derived key to its keyword metadata:

```json
{
  "kafka": {
    "name": "kafka",
    "area": "Communication",
    "vendor": "Apache",
    "type": "Connector"
  },
  "github": {
    "name": "github",
    "area": "Collaboration",
    "vendor": "GitHub",
    "type": "Connector"
  }
}
```

These values are formatted as `Vendor/<value>`, `Area/<value>`, and `Type/<value>` before being written into the TOML file.

#### Generating the keyword registry from Ballerina Central

The keyword registry can be generated automatically from live package metadata using the [extract-ballerina-package-details](https://github.com/ThisaruGuruge/extract-ballerina-package-details) tool and the included `generate_keywords_list.py` conversion script.

**Step 1 — Run the extractor.**

Follow the setup instructions in the extractor's repository, then run it against the target organization:

```bash
cd /path/to/extract-ballerina-package-details
bal run   # produces results/YYYY-MM-DD/ballerinax-package-list.json
```

The extractor fetches all packages from Ballerina Central and writes their full keyword arrays to `{org}-package-list.json`.

**Step 2 — Convert to the registry format.**

Run `generate_keywords_list.py` to transform the extractor output into the format expected by `batch_pull_requests.py`:

```bash
python generate_keywords_list.py \
    --input  /path/to/extract-ballerina-package-details/results/YYYY-MM-DD/ballerinax-package-list.json \
    --output inputs/keywords_list.json
```

The script scans each package's `keywords` array for `Vendor/`, `Area/`, and `Type/` prefixed entries and writes them as decomposed fields in the registry. Packages that have none of those prefixed keywords are included in the output with empty fields and will be skipped at runtime with an error log.

**Format mapping:**

| Extractor (`package-list.json`)                                  | Registry (`keywords_list.json`)                             |
| ---------------------------------------------------------------- | ----------------------------------------------------------- |
| `"keywords": ["Area/DevOps", "Vendor/GitHub", "Type/Connector"]` | `"area": "DevOps", "vendor": "GitHub", "type": "Connector"` |
| `"name": "github"` (package name)                                | `"github"` (registry key)                                   |

The registry key is the package name from Ballerina Central, which matches the last `-`-delimited segment of the repository name used by this script (e.g. `module-ballerinax-github` → `github`).

---

## Workflow

The script follows these steps for a given set of inputs:

1. **Parse arguments.** Read all command-line flags and validate that required arguments are present.

2. **Load inputs.** Read the repository list from `--repository-list` and the changes from `--changes-file`.

3. **Validate changes.** Check each change entry against the expected schema — all required fields must be present and all `type` values must be one of the supported change types. The script exits if validation fails.

4. **For each repository:**

   a. **Clone or fetch.** If the repository directory does not exist under `--clone-root`, clone it with `--depth 1`. If it already exists, run `git fetch origin`.

   b. **Checkout branch.** Check out the branch specified by `--branch-name`. If the branch exists on the remote, it is pulled. If it exists only locally, it is checked out. If it does not exist at all, a new branch is created from the current HEAD.

   c. **Hard reset (optional).** If `--hard-reset` is set, reset the branch to `origin/<default-branch>`, discarding any existing commits on the branch.

   d. **Apply changes.** Execute each change from the changes file in order. If a target file does not exist when required, a warning or error is logged and the change is skipped.

   e. **Dry run exit (optional).** If `--dry-run` is set, the script logs the result and moves to the next repository without committing or pushing.

   f. **Build (optional).** If `--build` is set:
   - Remove the `build/` directory to ensure a clean state.
   - Read `ballerinaLangVersion` from `gradle.properties` and switch the active Ballerina distribution using `bal dist use`. If the version is not installed locally, it is pulled using `bal dist pull`.
   - Run the build command (default: `./gradlew clean build`).
   - If the build fails, the repository is added to the failed list and no commit or PR is created.

   g. **Commit and push.** Stage all changes with `git add .`. If there are staged changes, commit with the message from `--commit-message` and push to the remote branch. If `--force-push` is set, the push uses `--force`.

   h. **Create or update pull request.** Check whether an open pull request already exists for the branch using `gh pr list`. If one exists, its URL is recorded. If not, a new pull request is created using `gh pr create` with the title `[Automated] <pr-title>`.

5. **Print summary.** After all repositories are processed, print the list of pull request URLs that were created or updated, and identify any repositories that failed.
