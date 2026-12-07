# GitHub Actions for Witness

These workflows use Linux and Python 3.12, install the locked dependencies with
uv, and need no SIE key or repository secret. They do not create or merge PRs.
`scan-repo.yml` needs B's completed `witness scan` command and A/C's scan modules
on the selected branch before it can perform a real scan.

## Scan a public Python repository

In **Actions → Scan a repo → Run workflow**, select the Witness branch to run and
fill in `repo` (for example `spulec/freezegun`) and the target `ref` (prefer a full
commit SHA). Optional inputs:

- `last_good`: a known good ancestor of the target commit. Without it, a flake
  cannot be concluded (D47); missing proof must not become quarantine.
- `tests`: space-separated exact pytest node IDs. Blank means run the suite.
  IDs containing spaces cannot be represented by this input; use the CLI's
  repeated `--test` options locally instead.
- `install`: an install command string that the CLI splits into an argument
  list. It is not a shell script; pipes, redirection and command chaining are
  not supported.
- `max_failures`: a positive integer, default 3.

The shell receives all user input through environment variables and builds an
argument array. Text such as `$()` is passed literally, never evaluated by the
workflow. The target's own install/test code still executes on the disposable
runner. Checkout credentials are not persisted and no secret is supplied.

The scan's Markdown report appears in the Actions run summary. Download
`witness-scan-<run ID>-<attempt>` for reports and available evidence, including
after a scan failure. Git metadata and target virtual environments are excluded
from this seven-day artifact. A missing report is explicitly reported; an
installation or runner failure is not a green test result. Scan artifacts are
not published to Pages.

### If the Run workflow button is missing

The owner should set **Settings → General → Default branch → main**. GitHub only
shows **Run workflow** for a workflow present on the default branch. Changing
the default branch alone does not register a file that exists only on `b/scan`.

Once GitHub has registered the workflow, this command selects the integration
branch even before the CLI is merged into `main`:

```bash
gh workflow run scan-repo.yml --ref b/scan \
  -f repo=spulec/freezegun \
  -f ref=b46da782a7a051081fd51577749cfc0074db0cc6 \
  -f max_failures=3
```

If GitHub returns 404/422 because the workflow is absent from the default
branch, the owner must first land/register its workflow descriptor there.
`--ref b/scan` does not bypass that GitHub requirement. No branch is merged or
repository setting changed by these instructions.

## CI

`ci.yml` runs on pushes to `main` and `b/**`, all pull requests, and manual
dispatch. `tests` runs the full suite with `-p no:randomly`; `demo` runs
`bash scripts/demo.sh --no-serve` then `uv run python scripts/export_static.py`.
The exporter fails before publishing output when broken links or privacy
matches are nonzero. A successful job uploads `site/` as `witness-demo-site`.
Both jobs have a 60-minute timeout and read-only repository permissions.

## GitHub Pages

The repository owner must select **Settings → Pages → Build and deployment →
Source → GitHub Actions**. The `github-pages` environment must allow deployment
from `main`; any configured environment approval remains in force.

`pages.yml` builds the same checked synthetic/demo site on a push to `main` or
manual dispatch. Only a run on `main` deploys; a manual feature-branch run can
build an artifact but does not change the live site. The build has read-only
permissions. Only the deploy job has `pages: write` and `id-token: write`, a
10-minute timeout, and the `github-pages` environment. Find the live URL in the
deployment output. The site is a static, scrubbed demo, not a live scan service.

GitHub references: [manual workflows](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow),
[Pages workflow configuration](https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages).
