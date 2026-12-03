# CodeQL Config Scaler

A self-contained GitHub Actions workflow that distributes one centrally maintained CodeQL `config.yml` to repositories selected by an organization's **Git Source private registry**. It builds a short-lived Docker image on each run, uses a GitHub App to commit a managed copy directly to each selected repository's `main` branch, and sets `github-codeql-config-file=./.github/codeql/config.yml` only after verifying the file. On deselection it clears that property first, then removes only a verified App-managed file. No PAT, long-running host, database, webhook or inbound port is required.

**Release scope:** single organization, one source repository and GitHub App installation; `main` default branches; fixed source `config.yml` and target `.github/codeql/config.yml`. GitHub schedules are best effort, not an exact timer. This is not a measured high-scale product. The workflow in this public upstream is **inert until `SCALER_ENABLED=true` is set** in repository variables; do not put your private central config or App key in this public repository.

## 1. Create your private source repository

Copy this repository's `Dockerfile`, `.dockerignore`, `scaler/`, `tests/`, and `.github/workflows/codeql-config-sync.yml` into a **new private repository owned by your organization**. Copy `config.example.yml` to `config.yml`, then replace its sample with your reviewed CodeQL configuration on `main`. Keep the code, workflow and central config in that same repository; the workflow infers organization and source repository from its own location. Preserve `LICENSE` and this guide if you redistribute the package. Alternatively, create a private repository from a clone of this project and push the source files there. Do not fork into a public repository if your config is private.

The central YAML must be nonempty and <=1 MiB. External `queries: uses:` references require separate access from the target CodeQL jobs; distributing YAML does not supply their credentials. This worker does not enable CodeQL Default Setup on its own.

## 2. Create and install the GitHub App

As an organization administrator, register a **private GitHub App owned by the same organization**. Install it on **All repositories** (current and future) so a repository can be enrolled or removed solely by Git Source selection. This grants broad App authority; the worker narrows each write token to the source repo plus one validated target. Required App permissions:

- Repository: **Contents — Read and write**. Metadata read is implicit.
- Organization: **Private registries — Read** and **Custom properties — Read and write** (organization custom properties for repositories, not repository Custom properties).
- No Pull requests, Actions, Workflows, Administration or webhook permissions are needed. Disable the App webhook: Actions schedules the worker.

Record the numeric App ID and installation ID. Generate an App PEM private key; it will be stored as a **repository Actions secret**, not committed to Git. If you change App permissions after installing, accept the updated grants on the Installed GitHub Apps settings page. Branch protections/rulesets can reject direct writes despite Contents permission; grant a deliberate narrow App exception if appropriate, rather than weakening organization-wide rules.

The organization needs a non-required Text custom property named `github-codeql-config-file`. If it already exists, inspect its definition and current values. It may remain non-editable by repository actors: the App writes each value via the organization property endpoint, restricted to one validated repository per call.

### Recommended org-wide protection for managed paths

For organizations whose GitHub plan supports it, create an **organization-level push ruleset** targeting **All repositories**, with **Restrict file paths** for `.github/codeql/**/*`. This blocks ordinary pushes that change files under `.github/codeql/`, including the managed config; push rulesets for private/internal repositories also apply across their fork networks. Add **only this GitHub App** to the ruleset's bypass list so its direct create/update/delete commits can proceed. With the ruleset active, **only this App can push changes under `.github/codeql/` unless you explicitly add another bypass actor to that ruleset**; ordinary users and other Apps are blocked. Do not grant a broad owner/admin/team bypass merely for convenience. Preview the ruleset if your plan supports evaluation, then validate: a normal user's push changing `.github/codeql/config.yml` is blocked, while a manual `apply=true` worker run can create/update the file and a deselection can delete it. Confirm the rule's path pattern covers the immediate file as well as nested files in your GitHub UI. This ruleset protects a path on push; it does **not** prevent an authorized org admin from changing the ruleset or the App's credentials/permissions. GitHub documents push rulesets for private/internal repositories; check your plan and repository visibility rather than assuming this protection is available for every public repo. See [GitHub's organization ruleset guide](https://docs.github.com/en/organizations/managing-organization-settings/creating-rulesets-for-repositories-in-your-organization).

## 3. Configure the Git Source selection

In organization settings, create a **Git Source** private registry with URL exactly `https://github.com/<ORG>/<SOURCE_REPO>` and **Selected repositories** visibility. Record its name. The registry selected set is the enrollment switch; **do not** choose All repositories on this registry. Begin with one disposable `main`-branch target that has no human-owned `.github/codeql/config.yml` or conflicting CodeQL property. Do not select the central source as its own target. An incomplete/ambiguous registry response stops writes.

## 4. Configure Actions secrets and variables in the private source repository

In **Settings → Secrets and variables → Actions**:

- **Secret `SCALER_APP_PRIVATE_KEY`**: complete PEM generated for the App. Never commit or print it. Rotate it in GitHub App settings and replace this secret together if compromised.
- **Variable `SCALER_APP_ID`**: numeric App ID.
- **Variable `SCALER_INSTALLATION_ID`**: numeric installation ID.
- **Variable `GIT_SOURCE_REGISTRY`**: exact registry name from step 3.
- **Variable `SCALER_ENABLED`**: set to `true` only after the above are ready. Without it, both scheduled and manual jobs are skipped; this keeps the public upstream inert.
- **Variable `SCALER_SCHEDULE_APPLY`**: initially `false` (or absent), so scheduled runs preview only. Set to `true` after a successful manual preview and a reviewed write test.
- **Optional variable `SCALER_MAX_TARGETS`**: maximum selected/previously managed targets; default 100, valid 1–1000. The installed-repo inventory has a fail-closed 1,000-repo cap; size the installation and API budget accordingly.

The workflow's default `GITHUB_TOKEN` has only `contents: read` for its source checkout. It writes the App key to a mode-0600 temporary runner file, bind-mounts it read-only into a nonroot Docker container, then deletes the temporary file. The worker mints short-lived App installation tokens; each write token covers the source and one target. No static PAT is used.

## 5. Preview, start and observe

Open **Actions → Distribute CodeQL configuration → Run workflow** on the private source repository. Use `apply=false` and leave `adopt_repositories` empty. The job runs tests, builds the Dockerfile and prints a JSON preview with `installed_count`, `selected_count`, and per-target `UNCHANGED`, `INSTALL_OR_UPDATE` or `REMOVE`. A preview does not write. If it reports a conflict or failure, fix that before enabling writes. To prove direct writes, dispatch with `apply=true` and an empty adoption list, then verify the managed file, custom property and a CodeQL scan in the target.

Set `SCALER_SCHEDULE_APPLY=true` to enable scheduled writes. The cron expression is **`7,37 * * * *` UTC**: nominally minute 07 and 37 of each hour (approximately every 30 minutes), not an exact SLA. GitHub may delay or drop scheduled jobs, especially during load; scheduled workflows run only from the default branch and GitHub may disable them after inactivity. The workflow uses a concurrency group with `cancel-in-progress: false` to avoid overlapping runs *within this repository*. Check **Actions** for successful runs and alert on missed/failed cycles; the package does not configure an alert destination. Avoid a second writer in another host or repository. A manual dispatch has a separate `apply` toggle; it does not change `SCALER_SCHEDULE_APPLY`.

To stop writes quickly, set `SCALER_SCHEDULE_APPLY=false`; for complete suspension set `SCALER_ENABLED=false` or disable the workflow. Before relying on that, inspect whether a run is already queued/in progress. The container runs only for that job and is removed afterward; **do not run Docker Compose or a persistent server** for this installation.

## Enrollment, update, removal and optional adoption

- **Enroll:** Select a repo under the Git Source registry. The next successful apply cycle verifies the App installation, complete selected ID set, source bytes, target `main` branch, property and file. It commits the App-managed file with optimistic SHA, reads it back and only then sets the local CodeQL property. It does not silently overwrite a human-owned file.
- **Update:** Change central `config.yml` on `main`. The next cycle updates selected managed files; matching contents/property give `UNCHANGED` with no commit. The ownership marker includes a SHA-256 of the central bytes; edits to the target marker/body block writes.
- **Remove:** Deselect the target in Git Source while keeping App access. The worker confirms ownership, clears/verifies the property, then deletes the unchanged managed file. A bounded sweep of the App installation recovers an App-managed orphan if a prior removal was interrupted after the property reset. An unselected human file is not deleted.
- **One-time overwrite of human-owned YAML:** Default **off**. Review and preserve the existing target file (Git history retains it; export a separate backup if retention requires one). Manually dispatch `apply=false` with `adopt_repositories` set to an exact comma-separated list of **currently selected** repo names. The preview must show `ADOPT`; then manually dispatch `apply=true` with the same list. This replaces only those approved files using their observed blob SHA, records a visible adoption commit, reads back the new managed file, then sets the local property. A conflicting CodeQL property or an unlisted human file blocks the cycle. Scheduled runs always receive an empty adoption list. **After adoption, deselection will delete that now App-managed YAML**; recover the former human version from Git history to return to human ownership.

File and property writes are not atomic across a repository or across multiple targets. A file write followed by a failed property write leaves a managed file for the next run to retry. Failed removal may temporarily leave an orphan that the bounded next-cycle sweep will find; do not claim removal complete until both property and file are verified. A changed repo ID, blob, branch, selection, conflicting property, invalid marker, partial inventory or wrong registry URL/type fails closed. Direct default-branch writes can fail under repo rulesets; diagnose the precise rule rather than bypassing protections broadly. The installed-repo sweep can make roughly one Contents read per nonselected repo per cycle and may hit API limits in larger orgs; tune enrollment/API budgets and do not infer 20,000-repo capacity from these tests.

## Tests and publication checks

```bash
python3 -m unittest discover -s tests -v
docker build -t codeql-config-scaler:local .
docker run --rm codeql-config-scaler:local --help
```

Offline tests simulate GitHub responses for enrollment, idempotency, property-first removal, interrupted-removal recovery, repository ID pinning, human-file protection and opt-in adoption, denied property writes, invalid selection/marker and pagination. They do not prove your org's App grants, branch rules, schedule reliability, scan results or capacity. Review `LICENSE` (MIT), dependency/base-image updates, secret handling and your own config before deploying. The App registration, Git Source selection, Actions workflow and secret are all required; the public upstream is only a distributable template, not an active installation.
