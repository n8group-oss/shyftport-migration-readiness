# Shyftport migration readiness

Plan a move to GitHub from **GitLab.com**, **Azure DevOps Services** or **Bitbucket Cloud**. Run the same free Python tool in a terminal or a GitHub Actions job. It reads repository metadata and produces an aggregate Markdown report. No cloning, source updates or Shyftport account required.

## Run locally

Use Python 3.10 or later. From a checkout run `python3 assess.py --help` or install the CLI in a virtual environment.

```sh
python3 -m pip install git+https://github.com/n8group-oss/shyftport-migration-readiness.git@v1.1.0
shyftport-readiness gitlab example/team --output gitlab.md
shyftport-readiness azure-devops "example/Project One" --output azure.md
shyftport-readiness bitbucket example-workspace --output bitbucket.md
```

Set only the selected provider's credentials through your secret manager. Each example writes a new file. Existing reports are never overwritten.

| Provider | Scope | Environment | Additional checks |
|---|---|---|---|
| `gitlab` | Group path including subgroups, excluding projects shared into the group | `GITLAB_TOKEN` with read API access | Archived and empty projects, LFS bytes when statistics are available |
| `azure-devops` | Organization or organization/project | `AZURE_DEVOPS_PAT` with Code Read | Disabled repositories reported by the API |
| `bitbucket` | Workspace slug | `BITBUCKET_TOKEN` with repository read access and `BITBUCKET_EMAIL` for an Atlassian API token. Omit email for a bearer access token | Repositories with a wiki enabled |

All providers count repositories at or above 1 GiB and missing sizes. Provider size metrics differ. Only visible repositories are included. Verify access before interpreting counts. LFS usage requires a separate check on Azure DevOps and Bitbucket. This is a first inventory, not a deep scan of pipelines or code. Self-managed servers are outside this release.

The default limit is 500 repositories. Use `--limit 1000` or the Action's `limit` input to adjust it up to 10000. GitLab makes one additional statistics request per project. An exceeded limit, empty inventory, HTTP error or repeated record stops discovery without a success report.

## Discover directly in GitHub Actions

Use a trusted private workflow. Supply the matching secret only to this step. Keep provider and scope under your control. No checkout or CSV is needed.

```yaml
name: Discover repositories
on: workflow_dispatch
permissions: {}
jobs:
  readiness:
    runs-on: ubuntu-latest
    steps:
      - uses: n8group-oss/shyftport-migration-readiness@v1.1.0
        id: scan
        with:
          provider: gitlab
          scope: example/team
        env:
          GITLAB_TOKEN: ${{ secrets.GITLAB_TOKEN }}
```

For Azure DevOps set `provider: azure-devops`, set the organization or project scope and replace the environment with `AZURE_DEVOPS_PAT: ${{ secrets.AZURE_DEVOPS_PAT }}`. For Bitbucket use `provider: bitbucket`, a workspace slug and the Bitbucket credentials above. Pin to a reviewed commit SHA for production.

The job summary and log contain aggregate counts. The `report` output points to a runner-local Markdown file. The tool sends requests only to the selected cloud provider and does not send results to N8 Group.

## Offline GitLab inventory

CSV mode needs no API token. Use it with [GitLab Discovery](https://github.com/n8group-oss/gl_discovery) or a compatible export. Keep real inventory files private.

## Try it locally

With Python 3.10 or later, run `python3 assess.py sample.csv` from this repository. The three synthetic projects include one archived project, one empty project and one active repository with LFS and open reviews. Run `python3 -m unittest` to check both input formats.

## CSV workflow

Generate the CSV in an earlier step or place it in a trusted private workspace. For a demo, copy [sample.csv](sample.csv) into your repository as `inventory.csv`.

```yaml
name: Migration assessment
on: workflow_dispatch
permissions:
  contents: read
jobs:
  readiness:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v6
        with:
          persist-credentials: false
      - uses: n8group-oss/shyftport-migration-readiness@v1.1.0
        id: readiness
        with:
          inventory: inventory.csv
      - uses: actions/upload-artifact@v4
        with:
          name: migration-readiness
          path: ${{ steps.readiness.outputs.report }}
          retention-days: 7
```

The required `inventory` input is a UTF-8 CSV inside the workspace. The `report` output is the absolute path of a Markdown file. The optional upload step stores only the report in GitHub. Omit that step if counts should stay in the job log and summary.

## Input and interpretation

| Source | Required columns | Optional checks |
|---|---|---|
| [GitLab Discovery](https://github.com/n8group-oss/gl_discovery) | `archived`, `empty_repo`, `repo_size_bytes` | `lfs_objects_size_bytes` |
| Extended inventory | `archived`, `empty_repo`, `repo_MB` | `lfs_MB`, `has_ci_file`, `has_submodules`, `mrs_open` |

Use one row per project. Extended sizes are whole MiB. A zero in this format can mean rounding or missing data. The report treats it as unconfirmed. The 1 GiB threshold is a planning heuristic. It is not a GitHub import limit. Scope counts prioritize archived over empty. Other checks overlap and include every row.

A CSV cannot verify Git objects, branch or tag parity, pipeline complexity or permission mappings. Rehearse a representative migration and verify each of those separately.

[Plan a GitLab to GitHub migration with Shyftport](https://shyftport.dev/en/gitlab-to-github-migration?utm_source=github&utm_medium=action&utm_campaign=readiness) · [Report an issue](https://github.com/n8group-oss/shyftport-migration-readiness/issues)

