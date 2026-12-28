# CodeQL Config Scaler

[![Demo of CodeQL Config Scaler: choose repositories, preview, apply, re-run, block on a hand-written config, and remove a repository](docs/demo/codeql-config-scaler-demo.gif)](docs/demo/codeql-config-scaler-demo.mp4)

**[Watch the full-quality video](docs/demo/codeql-config-scaler-demo.mp4)** (1:35, captioned, no sound). The demo runs the real worker code against simulated GitHub responses, not a live organization. It shows:

1. **Choose:** select repositories in the Git Source private registry.
2. **Preview:** see what would change without writing anything.
3. **Apply:** commit the managed config, then set each repository's CodeQL property.
4. **Re-run:** make no commits when everything is already current.
5. **Protect:** stop the run if a selected repository has a hand-written config.
6. **Remove:** deselect a repository to clear its property and delete the managed file.
7. **Limits:** see the default and maximum repository counts.

Distribute one central CodeQL `config.yml` to repositories selected in an organization's Git Source private registry. A scheduled GitHub Actions workflow builds an ephemeral Docker image and uses a GitHub App to write the managed file to each selected repository's `main` branch. It sets the repository's `github-codeql-config-file` property **only after** confirming the file was written. On deselection, it clears the property **before** removing a verified App-managed file.

No PAT, persistent server, PR workflow, inbound webhook, or database is required. The public repository is a **template, not an active installation**: its workflow skips until `SCALER_ENABLED=true` is set in that repository's Actions variables. **Keep your central configuration and App private key in your own private organization repository, not here.**

## At a glance

| Component | Purpose |
| --- | --- |
| Private source repository | Holds the reviewed `config.yml`, this worker, its Dockerfile, and the workflow. |
| Organization-owned GitHub App | Grants scoped, short-lived installation tokens to read the selection and write selected targets. |
| Git Source private registry | Its **Selected repositories** list is the enrollment switch. |
| GitHub Actions | Builds and runs the worker about every 30 minutes, or on manual dispatch. |

**Before you begin:** You need organization-admin access to register/install an App, configure the Git Source registry and custom property, and add Actions secrets/variables to your private source repository. Have a disposable target with a `main` default branch for the first test. The App must be permitted to write its default branch under your repository rulesets.

**Supported scope:** one organization, one source repository and App installation; source `config.yml`, target `.github/codeql/config.yml`, and target default branch `main`. The source must be nonempty and no larger than 1 MiB. No production capacity or API-limit savings are claimed.

## 1. Prepare a private source repository

1. Create a **private** repository owned by your organization with `main` as its default branch.
2. Copy `Dockerfile`, `.dockerignore`, `scaler/`, `tests/`, and `.github/workflows/codeql-config-sync.yml` from this repository into it. If you redistribute the package, retain `LICENSE`; you can also retain this guide. Alternatively, clone this project and push the source files to a new private repository.
3. Copy `config.example.yml` to `config.yml` at the repository root. Replace the sample with your reviewed CodeQL configuration and commit it on `main`.

Keep the code, workflow, and central config in the **same** repository: the workflow derives the organization and source-repo names from its own GitHub context. Do not fork into a public repository if your config is private. External `queries: uses:` references require separate access from the target's CodeQL jobs; copying the YAML does not supply their credentials. This worker does not enable CodeQL Default Setup itself.

## 2. Register and install the GitHub App

Register a **private GitHub App owned by the same organization**. Install it on **All repositories**, including future repositories, so Git Source selection alone can enroll or remove a target. Installed repositories that are not selected do not count toward the managed-repository cap. This installation grants broad Contents-write authority even though the worker narrows each write token to the source repository and one validated target. Review that trust boundary before proceeding.

Configure these App permissions:

| Scope | Permission | Why |
| --- | --- | --- |
| Repository | **Contents: Read and write** | Commit and delete the target YAML directly. Metadata read is implicit. |
| Organization | **Private registries: Read** | Read the selected Git Source registry. |
| Organization | **Custom properties: Read and write** | Set/clear the organization-owned CodeQL property for one target at a time. This is **not** repository Custom properties permission. |

No App Pull requests, Actions, Workflows, Administration, or webhook permission is required. Disable the App webhook: the worker polls via Actions. Record the numeric **App ID** and **installation ID**; generate an App PEM private key for the Actions secret in step 4. Never commit the PEM. If you later change App permissions, accept the updated grants on the Installed GitHub Apps page.

The organization needs a non-required **Text** custom property called `github-codeql-config-file`. If it already exists, inspect its definition and values rather than recreating it. It may remain non-editable by repository actors: the App changes it through the organization endpoint. Branch protections and rulesets can still reject the App's direct commits despite Contents permission; grant a deliberate, narrow App bypass only if needed.

### Optional managed-path push protection — administrator action

If your plan and repository visibility support it, an org admin can create an **organization-level push ruleset** targeting **All repositories**, with **Restrict file paths** for `.github/codeql/**/*`. Add **only this App** to that ruleset's bypass list. When the rule is active and covers a repository/path, ordinary users and other Apps cannot push changes there unless the admin explicitly grants them bypass. Push rulesets on private/internal repositories also apply across their fork networks. Check your plan and visibility; do not assume the same protection is available for every public repo.

**This package does not create or enable the ruleset.** An org admin must configure and validate it separately: confirm the pattern matches `.github/codeql/config.yml` and nested paths, verify an ordinary push is blocked, and verify an App-driven create/update and deselection delete still succeed. Avoid broad owner/admin/team bypasses for convenience. A path rule does not prevent an authorized org admin from changing the rule or the App's credentials/permissions. See [GitHub's organization ruleset guide](https://docs.github.com/en/organizations/managing-organization-settings/creating-rulesets-for-repositories-in-your-organization).

## 3. Configure Git Source enrollment

In organization settings, create a **Git Source** private registry with:

- URL exactly `https://github.com/<ORG>/<SOURCE_REPO>` (substitute your actual organization and private source repo).
- Visibility **Selected repositories**, **not All repositories**. Record its exact registry name.
- Initially, only one disposable target whose default branch is `main` and which has no human-owned `.github/codeql/config.yml` or conflicting `github-codeql-config-file` value.

Do **not** select the central source as its own target. The worker fails closed if the selected-ID response is missing or invalid, or a selected repo is inaccessible to the App. The registry selected list—not the App installation's All repositories setting—is the ongoing enrollment switch.

## 4. Configure Actions in your private source repository

Open **Settings → Secrets and variables → Actions** and add:

| Kind | Name | Value / effect |
| --- | --- | --- |
| Secret | `SCALER_APP_PRIVATE_KEY` | Full App PEM. Never commit or print it. Rotate the App key and replace this secret together if needed. |
| Variable | `SCALER_APP_ID` | Numeric App ID. |
| Variable | `SCALER_INSTALLATION_ID` | Numeric installation ID. |
| Variable | `GIT_SOURCE_REGISTRY` | Exact Git Source registry name from step 3. |
| Variable | `SCALER_ENABLED` | Set to `true` **after** the above are ready. If unset/false, manual and scheduled jobs skip. |
| Variable | `SCALER_SCHEDULE_APPLY` | Start with `false` (or unset). Set to `true` only after a successful manual preview and write test. |
| Optional variable | `SCALER_MAX_TARGETS` | Cap on managed repositories: those selected, plus any awaiting removal. Default 100, valid 1–1000. Repositories that merely have the App installed do not count. |

The workflow's default `GITHUB_TOKEN` has only `contents: read` for checkout. It writes the App key to a mode-0600 temporary runner file, bind-mounts it read-only into a nonroot Docker container, then removes the temporary file. The worker mints short-lived App installation tokens; each write token covers the source and one target. No static PAT is used.

## 5. Preview, test, then enable scheduled writes

1. In your **private source repository**, open **Actions → Distribute CodeQL configuration → Run workflow**. Set `apply=false`; leave `adopt_repositories` blank. If the job is **skipped**, check `SCALER_ENABLED` before interpreting it as success.
2. Inspect the JSON result. Confirm the expected `installed_count`, `selected_count`, and target names. `orphan_batch` shows which cleanup batch ran, such as `3/40` (see [Safety limits](#safety-limits-and-troubleshooting)). Typical preview statuses are `UNCHANGED`, `INSTALL_OR_UPDATE`, or `REMOVE`. A preview makes no target changes; resolve any failure or conflict before applying.
3. Manually run again with `apply=true` and a blank adoption list. Check the target file, the exact property value `./.github/codeql/config.yml`, and a successful CodeQL scan. If the target was already current, `UNCHANGED` is the correct no-commit outcome; for a write, expect `DIRECT_WRITTEN`. Do not infer a write from a successful job alone.
4. Set `SCALER_SCHEDULE_APPLY=true`. Verify a **schedule-triggered** run in Actions and its target outcomes. Monitor missed or failed runs; this package does not install an alert destination.

The cron is **`7,37 * * * *` UTC**: nominally minute 07 and 37 of each hour, about every 30 minutes. GitHub may delay or drop scheduled jobs, and may disable schedules after inactivity; workflow_dispatch: is set for manual triggered runs. Scheduled runs use the default branch. The workflow concurrency group prevents overlap **within this repository**, not with another worker elsewhere. Avoid running two writers.

**Pause/rollback:** Set `SCALER_SCHEDULE_APPLY=false` to stop future scheduled writes, or `SCALER_ENABLED=false`/disable the workflow for full suspension. Check for queued or in-progress runs before relying on the change. A manual `apply=true` dispatch is separate from the schedule variable. This installation needs no Docker Compose service or persistent server: the job removes its container when it finishes.

## Operating the selected repositories

### Enroll or update

- **Enroll:** Select a repository in Git Source. On the next successful apply cycle, the worker verifies installation, selection, source bytes, target `main`, property, and current file. It commits the App-managed file with optimistic SHA, reads it back, then sets the local property. It does **not** silently overwrite a human-owned file.
- **Update:** Change central `config.yml` on `main`. The next cycle updates selected managed files; matching contents and property return `UNCHANGED` without a commit. The ownership marker includes a SHA-256 of the central bytes. If someone edits the managed target file/marker, the worker blocks rather than overwriting it.

### Remove

Deselect the target in Git Source **without removing App access**. The worker verifies ownership, clears and checks the local property, then deletes only the unchanged App-managed file. The worker finds deselected repositories by their CodeQL property, so removal normally happens in the next successful apply run. If a removal is interrupted after the property is cleared, the rotating cleanup check finds the leftover file in a later run. An unselected human file is not deleted. Confirm **both** the property and file state before calling removal complete.

### Optional one-time adoption of a human-owned YAML

**Default: off; manual dispatch only.** Review the existing target YAML and preserve it as needed (Git history retains it; export another backup if retention requires one). The target must already be Git Source-selected.

1. Manually dispatch `apply=false` with `adopt_repositories` set to the **exact repository name** (comma-separated names are accepted). Confirm that the preview reports `ADOPT` for the intended target.
2. After reviewing the preview, dispatch `apply=true` with the same names. The App replaces only approved files using their observed blob SHAs, records a visible adoption commit, reads back the new managed file, and sets the local property if needed. Confirm `ADOPTED` and inspect the target.

A conflicting CodeQL property or an unlisted human file blocks the cycle. Scheduled runs always receive an **empty** adoption list. **After adoption, deselection deletes that now App-managed YAML**; restore the pre-adoption human version from target Git history if you want to return to human ownership.

## Safety limits and troubleshooting

- File and property changes are **not atomic**, nor are multiple target writes. A file write followed by a failed property write leaves a managed file for the next run to retry. An interrupted removal may temporarily leave an orphan that the rotating cleanup check finds later. Inspect partial results before retrying.
- A changed repository ID, branch, blob, selection, conflicting property, invalid marker, partial inventory, or wrong registry URL/type stops writes. If a target is blocked by a ruleset, diagnose that rule rather than bypassing protections broadly.
- **Managed repositories are capped at 1,000; installed repositories are not.** The worker accepts up to 100,000 installed repositories, GitHub's limit for one organization.
- **Leftover files are checked in rotation.** Each run checks up to 500 unselected repositories, in an order that is reshuffled after every full pass. With 20,000 installed repositories, a full pass takes 40 runs, or about 20 hours if no scheduled runs are dropped. The batch changes with each 30-minute window, so a preview and a later apply can check different repositories.
- **API use depends mostly on how many repositories are selected.** The table shows simulated requests per run when nothing has changed. Each unselected repository whose CodeQL property is already `./.github/codeql/config.yml` adds one more. New or updated targets also add more.

  | Installed | Selected | Requests per run |
  | --- | --- | --- |
  | 1,000 | 1 | about 530 |
  | 20,000 | 1 | about 900 |
  | 20,000 | 100 | about 1,800 |
  | 20,000 | 999 | about 9,900 |

  At two runs per hour, the last row can exceed GitHub's hourly limit for an App installation, even on GitHub Enterprise Cloud. Enroll large groups in stages; GitHub also limits how quickly content can be created. A run stopped by a rate limit fails, and a later run retries the remaining work. Monitor actual Actions duration and [API rate limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api). These counts come from offline simulation, not a live organization of that size.

## Test the package

```bash
python3 -m unittest discover -s tests -v
docker build -t codeql-config-scaler:local .
docker run --rm codeql-config-scaler:local --help
```

Offline tests simulate GitHub responses for enrollment, idempotency, property-first removal and recovery, repository-ID pinning, human-file protection and opt-in adoption, denied property writes, invalid selection/marker, pagination, and installations larger than 1,000 repositories. They do **not** prove your organization's App grants, branch rules, schedule reliability, scan results, or capacity. Review the [MIT license](LICENSE), dependencies/base image, key handling, and your own config before deployment.
