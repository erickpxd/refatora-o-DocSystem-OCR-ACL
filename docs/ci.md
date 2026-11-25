# Continuous integration

The pipeline lives in [`.gitlab-ci.yml`](../.gitlab-ci.yml) and has three stages.
A stage starts only when the previous one passed, so a lint or type error stops
the pipeline before any Docker work is done.

```
lint             build                                e2e
 ├─ ruff          ├─ hadolint                          ├─ e2e   (the real ACL against this commit)
 └─ mypy          └─ build-image  (build → smoke        └─ load  (scheduled or manual)
                       test → make test)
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
| build | `compose-config` | `docker compose config` on `docker-compose.yml` and with `docker-compose.debug.yml` (`make compose-check`) | either file is invalid |
| build | `build-image` | builds the production image like `make build`; `scripts/smoke.sh` starts it, waits for its own `HEALTHCHECK` to report `healthy`, checks `GET /health` (`status: ok`, Tesseract available, `contract_version: 1.0`) and that an unauthenticated `POST /api/v1/ocr/process` is refused with `401 application/problem+json`; then `make test` builds `Dockerfile.test` on top of the image and runs the unit and contract suite inside it | the build fails, the container never becomes healthy, a smoke check fails, a test fails (including `openapi.yaml` drifting from the app), or **coverage of `src/ocr_service` falls below the gate** (see below) |

The tests run in `Dockerfile.test`, i.e. on the production image with real
Tesseract and Poppler, so they exercise exactly what is deployed.
Tool versions are pinned (`requirements-lint.txt`, the `docker:27.5.1` and
`hadolint:v2.12.0` images) so a new release cannot turn the pipeline red on its
own. Bump them in a normal merge request.

`hadolint` ignores `DL3008` (unpinned `apt-get install` versions): the base image
is pinned to a Debian release and exact package pins would break the build when
the mirror drops a version and block security updates.

The `build-image` job uses Docker-in-Docker, so the GitLab runner must allow it
(privileged executor; the shared GitLab.com runners do).

The cross-repo interop suite (the real ACL client against this service) lives
in `capstone-paperless-ngx` and runs in that repository's pipeline. This repository's pipeline
cannot clone the monolith (its job token is not allowed there), so the `e2e` job runs a vendored
snapshot of the ACL client and of that suite (`e2e/vendor`), plus scenarios of its own, against
*this* commit; nothing outside this repository is needed. The snapshot, how to refresh it, the
`load` job, the schedule for the long load profile and the artifact are described in
[e2e-and-load.md](e2e-and-load.md). Locally: `make e2e`, `make load`.

## Reproduce it locally

```bash
pip install -r requirements.txt -r requirements-test.txt -r requirements-lint.txt

make lint        # ruff check + ruff format --check
make typecheck   # mypy --strict on src/
make smoke       # build the image, start it, check HEALTHCHECK, /health and auth
make test        # Docker: production image + the suite inside it, with the coverage gate
make e2e         # the monolith's ACL client (vendored) against this commit
make load        # load and concurrency smoke test; PROFILE=full|ratelimit|all
make check       # lint + typecheck + unit (unit needs Tesseract/Poppler on the host)
```

To fix lint findings automatically: `ruff check --fix . && ruff format .`.

## Tests and the coverage gate

`make test` runs the whole suite **inside the test image**, which has the real Tesseract (por,
eng) and Poppler, and measures coverage there with `pytest-cov` (statements and branches of
`src/ocr_service`). The pipeline fails if the total is below **`fail_under` in
`pyproject.toml`: 95%** (the suite measures about 98%; the issue that introduced the gate
suggested at least 80%). The report lists the lines each file misses, and GitLab reads the
`Total coverage: NN.NN%` line (the `coverage:` regex of `build-image`) for the job and merge
request badge.

Why the image and not a plain `pytest` on the runner: the tests that use the real engine
(`tests/test_real_engine_smoke.py` through the HTTP API, `tests/test_ocr_corpus.py` on the quality
corpus) skip when Tesseract is missing, so outside the image they do not run and the number
would be lower. A bare `make unit` therefore has no gate; to see coverage there:
`python -m pytest -q --cov --cov-report=term-missing`.

| Layer | Where | What it proves |
| --- | --- | --- |
| Real engine | `test_real_engine_smoke.py`, `test_ocr_corpus.py` | a PNG, a scanned PDF, a native PDF, accented Portuguese, a multi-frame TIFF and the searchable PDF go through the HTTP API and the real Tesseract and come out read, with their metadata |
| Error contract | `test_error_matrix.py`, `test_openapi_contract.py` | every status and error code, the page and size limits at their boundaries, health ok and degraded |
| Engine behaviour | `test_engine_quality.py`, `test_engine_failures.py`, `test_languages.py` | one Tesseract run per page, parallel pages in order, damaged documents as `invalid_document`, language fallback warnings |
| Cross-cutting | `test_auth_security.py`, `test_rate_limit.py`, `test_body_limit.py`, `test_access_log.py`, `test_metrics.py`, `test_tracing.py` | authentication, limits, logs, metrics and traces |

There are no async tests, so `pytest-asyncio` is not a dependency (it was installed, then
disabled with `-p no:asyncio`). Its removal and that of `httpx` from the production image,
where nothing imports it, are in the changelog.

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
