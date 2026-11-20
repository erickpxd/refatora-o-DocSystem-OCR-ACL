# Continuous integration

The pipeline lives in [`.gitlab-ci.yml`](../.gitlab-ci.yml) and has two stages.
A stage starts only when the previous one passed, so a lint or type error stops
the pipeline before any Docker work is done.

```
lint             build
 ├─ ruff          ├─ hadolint
 └─ mypy          └─ build-image  (build → smoke test → make test)
```

## When it runs

- on every push to a branch;
- on merge requests (a branch with an open merge request gets only the merge
  request pipeline, so the same commit is not tested twice);
- on tags.

## Jobs

| Stage | Job | What it checks | Fails when |
| --- | --- | --- | --- |
| lint | `ruff` | `ruff check .` (pycodestyle, pyflakes, isort, pyupgrade, bugbear) and `ruff format --check .` | a lint finding, or a file that `ruff format` would change |
| lint | `mypy` | `mypy` in `--strict` mode on `src/` (configured in `pyproject.toml`) | any type error |
| build | `hadolint` | lints `Dockerfile` and `Dockerfile.test` (rules in `.hadolint.yaml`) | a hadolint finding |
| build | `build-image` | builds the production image like `make build`; `scripts/smoke.sh` starts it, waits for its own `HEALTHCHECK` to report `healthy`, checks `GET /health` (`status: ok`, Tesseract available, `contract_version: 1.0`) and that an unauthenticated `POST /api/v1/ocr/process` is refused with `401 application/problem+json`; then `make test` builds `Dockerfile.test` on top of the image and runs the unit and contract suite inside it | the build fails, the container never becomes healthy, a smoke check fails, or a test fails (including `openapi.yaml` drifting from the app) |

The tests run in `Dockerfile.test`, i.e. on the production image with real
Tesseract, Ghostscript and Poppler, so they exercise exactly what is deployed.
Tool versions are pinned (`requirements-lint.txt`, the `docker:27.5.1` and
`hadolint:v2.12.0` images) so a new release cannot turn the pipeline red on its
own. Bump them in a normal merge request.

`hadolint` ignores `DL3008` (unpinned `apt-get install` versions): the base image
is pinned to a Debian release and exact package pins would break the build when
the mirror drops a version and block security updates.

The `build-image` job uses Docker-in-Docker, so the GitLab runner must allow it
(privileged executor; the shared GitLab.com runners do).

The cross-repo interop suite (the real ACL client against this service) lives
in `capstone-paperless-ngx` and runs in that repository's pipeline; locally, use
`make interop`.

## Reproduce it locally

```bash
pip install -r requirements.txt -r requirements-test.txt -r requirements-lint.txt

make lint        # ruff check + ruff format --check
make typecheck   # mypy --strict on src/
make smoke       # build the image, start it, check HEALTHCHECK, /health and auth
make test        # Docker: production image + the suite inside it
make check       # lint + typecheck + unit (unit needs Tesseract/Poppler on the host)
```

To fix lint findings automatically: `ruff check --fix . && ruff format .`.

## Merge rule: red pipelines do not merge

A job file cannot enforce this, so it is a project setting plus a team rule.
Maintainers configure it once under the GitLab project:

1. **Settings → Merge requests → Merge checks**: enable **Pipelines must
   succeed**. A failing `ruff`, `mypy`, `hadolint` or `build-image` job then
   disables the Merge button.
2. **Settings → Repository → Protected branches**: protect `main` and
   `develop`, with *Allowed to push and merge* set to **No one** for pushes
   and **Developers + Maintainers** for merges, so changes only enter through a
   merge request.

Team rule: a merge request is merged only with a green pipeline. Fix the cause
of a red job instead of re-running it until it passes. For an infrastructure
failure (runner or registry outage), retry the job and say so in the merge
request.

## Runtime

Measured locally on a fast connection, replaying the job commands: `ruff` and
`mypy` together about 40 s including `pip install`; a cold, uncached production
image build about 40 s, the test image 7 s, the smoke test 7 s, the suite 2 s.
On a shared runner, image builds dominate; the target is well under 10 minutes
for the whole pipeline (there is no load stage).
