# CodeQL Config Scaler

Distribute one centrally maintained CodeQL `config.yml` to repositories selected by an organization's **Git Source private registry**. A GitHub App commits the App-managed file directly to each selected repository's `main` branch and sets `github-codeql-config-file=./.github/codeql/config.yml` after verifying the file. On deselection it clears that property first, then removes only a provably App-managed, unchanged file. No PRs, PAT, database, inbound webhook, or HTTP port are required.

**Status:** this is a self-hosted, single-organization release candidate. Keep the repository private until you review the code, permissions, operational gaps, and license. It does not configure CodeQL Default Setup itself or grant access to external query packs. No claim is made about production rate-limit savings or capacity. The current release supports only the source `config.yml`, target `.github/codeql/config.yml`, and `main` default branches.

## Requirements

- Organization administrator able to create a private GitHub App, an organization Git Source private registry, and a repository custom property.
- Docker Engine + Compose v2 on a host with **outbound HTTPS to `api.github.com`**. No inbound port or DNS name is needed.
- The source repository has a reviewed, nonempty `config.yml` on `main`. Ensure any external `queries: uses:` references are accessible to the consumer's CodeQL jobs; copying the YAML does not supply their credentials.
- Target repositories use `main` and permit the GitHub App to write `.github/codeql/config.yml` on the default branch. Branch protection/rulesets can reject direct writes. Grant a narrowly scoped App bypass where appropriate; do not disable protections organization-wide.
- The org custom property named `github-codeql-config-file` is a non-required Text property. It can remain **not editable by repository actors**: the App uses Organization Custom properties permission for a one-repository batch update. If GitHub already provides this property, inspect its existing definition and values rather than recreating it.

## 1. Prepare the central source and selection

1. Create a private source repo (for example `codeql-config-source`) with reviewed `config.yml` on `main`.
2. In your organization settings, create a **Git Source** private registry pointing at exactly `https://github.com/<ORG>/<SOURCE_REPO>`. Choose **Selected repositories**. Keep the name stable (for example `CODEQL_CONFIG_SOURCE`) and use no credentials if anonymous access is suitable for your environment. The registry selection is the enrollment switch; do **not** choose All repositories on this registry unless you intentionally want all repos enrolled (this release fails closed instead).
3. Select only a disposable `main`-branch test repo initially. Do not select the central source repo as a target. Test with a repo that has no human-managed `.github/codeql/config.yml` and no conflicting `github-codeql-config-file` value.

## 2. Register and install the GitHub App

Create a **private GitHub App owned by the same organization**. Set it to install on that organization and choose **All repositories** for installation. This gives it broad repository authority; selection in the Git Source registry, not App installation scope, gates writes. Required permissions:

- Repository: **Contents — Read and write** (direct commit/delete); Metadata read is implicit.
- Organization: **Organization private registries — Read**; **Custom properties — Read and write** (organization custom properties for repositories, not repository Custom properties). The latter is needed to change an org-owned CodeQL property even when repository actors cannot edit it.
- No Pull requests, Actions, Workflows, Administration, or webhook permission required. Disable the GitHub App webhook; this worker polls instead.

Record the numeric **App ID** and **installation ID**. Generate an App private key, transfer it to the worker host outside the repository and image, and set owner-only mode `0600`. Never commit the `.pem` or paste it into `.env`. Rotate/revoke it through GitHub App settings if exposed. The worker mints short-lived installation tokens and narrows each write token to the source repo plus one validated target; those tokens are not stored. Despite this token narrowing, the **App installation itself has Contents-write access to every current and future org repo**.

If a permission is added after installation, review and accept the installation's pending permission update in the org's Installed GitHub Apps settings before running the worker. Verify App installation scope and grants there.

## 3. Configure and run

```bash
cp .env.example .env
# Edit .env for your org/source/registry/App IDs, key absolute path, and key-owner UID.
chmod 600 /absolute/path/to/app.pem
docker compose build
# Read-only one-shot preview (no file/property changes):
docker compose run --rm scaler --once
# Inspect the target list and statuses. Only then start the 30-minute writer:
docker compose up -d scaler
docker compose logs --tail=50 scaler
```

Compose starts the worker with `--apply`, immediately reconciles once, then repeats every `POLL_SECONDS` (default **1800 seconds / 30 minutes**) measured after each run. `POLL_SECONDS` must be 300–86400; `MAX_TARGETS` defaults to 100 and is limited to 1–1000. A restart causes an immediate reconciliation; there is no durable queue and no inbound listener. The host key's numeric owner UID must equal `SCALER_UID` so the non-root container can read the mode-0600 mount. The container has a read-only filesystem, drops capabilities, and exposes no port. The base image is `python:3.13-alpine` plus OpenSSL for JWT signing; pin/review a digest for repeatable production builds.

To stop writes: `docker compose stop scaler`. For a dry-run while the daemon is active, use `docker compose run --rm scaler --once`; this starts a separate read-only process. Avoid concurrent `--apply` processes. Monitor logs and alert on `reconciliation failed:`; this package **does not provide an alert destination**. A failed cycle does not stop future 30-minute attempts. Monitor for missing success messages and error streaks; a monitoring integration is not bundled. Confirm the process is running (`docker compose ps`) and review the last successful cycle.

## 4. Enroll, update, and remove

- **Enroll:** Select a repo under the Git Source registry. On the next cycle, the worker verifies owner, source, full selected-ID set, target `main` branch, current property and file. It commits a managed file to `main`, reads it back, then sets the local CodeQL property. GitHub Default Setup should now read the local file; verify a scan on the target. **Existing configs are not adopted automatically**, including files created by an earlier prototype with a different ownership marker. If one exists, manually review its provenance/diff, remove or migrate it under your change controls, and then retry. Do not select multiple repos for migration until the conflicts are resolved.
- **Update:** Change central `config.yml` on `main`. The next cycle updates selected managed files. Matching source hashes and local property yield `UNCHANGED` with no commit. The worker never modifies an unowned/human file by default; an explicit per-repository adoption option below permits reviewed takeover.
- **Remove:** Deselect the repo in Git Source, **leave the App installed**, and allow a cycle. The worker confirms the file's ownership marker, clears and verifies the local property, then deletes the unchanged managed file from `main`. It will not delete a human-edited file. A selected repo inaccessible to the App fails the cycle without writes.

GitHub file commits and property values are the state; there is no database. File and property changes are **not atomic**. If a file write succeeds but property update fails, the file remains and a later cycle can retry. If removal clears the property and then fails before deletion, the bounded installed-repository sweep discovers the still App-managed file on the next cycle, even with no property, and retries deletion. A human-edited or invalid ownership marker is not removed. Do not claim removal complete until both property and file are verified. Changes can take up to 30 minutes plus cycle time; there is no Git Source selection webhook assumption.

## Explicit adoption of an existing human YAML

The default is **no overwrite**. If an enrolled repo already has a human-owned `.github/codeql/config.yml`, inspect its diff against the central source and preserve its previous version (Git history retains it; export a separate backup if retention requires one). Set `ADOPT_REPOSITORIES` to an exact comma-separated list of selected repo names for a **one-time** run. Example: `ADOPT_REPOSITORIES=example-consumer docker compose run --rm scaler --once` previews `ADOPT` without writes. To apply, run a separate one-shot container with the same env and `--apply`, after stopping the periodic writer to avoid overlap: `docker compose stop scaler`, then `ADOPT_REPOSITORIES=example-consumer docker compose run --rm scaler --once --apply`. Restart the periodic writer afterward with no adoption env. Do not set adoption as a permanent `.env` value. Unlisted human files and conflicting CodeQL property paths still block the cycle; allowlisted names must be currently Git Source-selected. Adoption uses the observed blob SHA, records a visible takeover commit, verifies the managed file, then sets the local property. **After adoption, deselection deletes that App-managed YAML** (property first). Recover the former human version from Git history if you want to return to human ownership. A later human edit invalidates the managed marker and blocks automatic changes/removal.

## Safety and verification

- Default CLI invocation (`python -m scaler --once`) is read-only. Only `--apply` writes. An invalid/missing selected-ID response, wrong registry URL/type, inventory pagination anomaly, over-limit target count, changed branch/blob/property/selection, conflicting human config, or invalid marker stops writes. The worker preflights all chosen targets before any mutation, including repository identity and managed-file ownership.
- Selected repos are bounded by `MAX_TARGETS`. App inventory is paginated and capped at 1,000 repos. Each cycle scans up to that many installed repositories' target paths to recover an App-managed orphan after an interrupted removal; budget roughly one Contents read per nonselected repository per cycle plus property/inventory reads. This is intentionally conservative and may hit API rate limits in large organizations. Lower scope or lengthen the poll interval rather than claiming scale this release has not measured. Unselected unrelated repositories are not written even though the App has org-wide Contents access. Each write token is source + one target. The org property batch is one target name. The source repo cannot be selected as its own target.
- An unselected repo with a human local property is not removed; only a verified managed file is eligible. A malformed managed marker blocks writes. Repository rulesets may block direct writes; diagnose the precise rule rather than bypassing broadly.
- The worker pins each repository ID across inventory, preflight, and just before mutation; a name reassignment aborts. Removal does not depend on central source availability. The worker does not make transactional guarantees across multiple repos. If one write fails after earlier target writes, inspect the partial state; the next cycle retries idempotent changes. Before broader rollout, add monitoring/alerting and rehearse a restore.

## Test and release checks

```bash
python3 -m unittest discover -s tests -v
docker compose config --quiet
docker compose build
```

The offline tests use fake GitHub responses to cover install, idempotency, property-first removal and interrupted-removal recovery, repository ID pinning, human-file protection, failed property writes, invalid registry selection, marker tampering and pagination. A read-only Docker smoke against a prototype installation with an **older ownership marker** correctly stopped with `manual review required; no targets changed`; no files or properties were changed. The tests do **not** prove GitHub organization permissions, branch/ruleset behavior, CodeQL scan outcomes, or scale on your org. Test those in a private installation before publication. Review `LICENSE` (MIT), dependencies/base image, and accidental secrets before making this repository public.
