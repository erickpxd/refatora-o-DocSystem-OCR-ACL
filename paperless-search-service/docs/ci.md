# Continuous integration

The pipeline lives in [`.gitlab-ci.yml`](../.gitlab-ci.yml) and has three
stages. A stage starts only when the previous one passed, so a lint failure
stops the pipeline before any Docker work is done.

```
lint            test            build
 ├─ ruff         ├─ pytest        ├─ hadolint
 └─ mypy         └─ load-smoke    ├─ compose-config
                                  ├─ e2e
                                  └─ build-image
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
| test | `pytest` | the whole suite, including the OpenAPI contract and behaviour tests (they fail when `openapi.yaml` is stale or a limit/status/auth outcome drifts), on Python 3.12 (the production runtime), with branch coverage of `src/`; publishes a JUnit report, `coverage.xml` (Cobertura, shown on the merge request) and the `htmlcov/` report as artifacts | a failing test, or coverage under the threshold |
| test | `load-smoke` | 5 s of concurrent queries and backfill batches against the real app (`benchmarks/load_test.py`, same as `make load-smoke`), see [load-testing](load-testing.md) | an error rate above 1% or a p95 above 2 s |
| build | `hadolint` | lints `Dockerfile` and `Dockerfile.test` | a hadolint finding |
| build | `compose-config` | `docker compose --env-file .env.example config --quiet` for `docker-compose.yml`, and again with `docker-compose.debug.yml` and with `docker-compose.tracing.yml` layered on top (`make compose-check` runs the same locally) | a Compose file that does not resolve with the documented defaults, for example a missing required variable in `.env.example` |
| build | `e2e` | `make e2e`: starts the Compose service and plays the monolith scenario (seed, filtered queries, create/update/delete events, rollback) against it, see the [README](../README.md#end-to-end-scenario-make-e2e); keeps `evidence/` as an artifact | any failed check, or the service not becoming healthy |
| build | `build-image` | builds the production image like `make build`, starts it and waits for its own `HEALTHCHECK` to report `healthy`, then runs `make test` (builds `Dockerfile.test` on top of the image and runs the suite inside it, with the same coverage gate) | the build fails, the container never becomes healthy, a test fails in the image, or coverage is under the threshold |

Tool versions are pinned (`requirements-lint.txt`, the `docker:27.5.1` and
`hadolint:v2.12.0` images) so a new release cannot turn the pipeline red on its
own. Bump them in a normal merge request.

The `build-image` job uses Docker-in-Docker, so the GitLab runner must allow it
(privileged executor; the shared GitLab.com runners do).

## Coverage gate

`pytest --cov` measures **branch** coverage of `src/search_service` (settings in
`[tool.coverage.*]` of `pyproject.toml`) and fails the run when the total is
under `fail_under`, currently **90%**; the suite is at about 99%. The same gate
applies to the `pytest` job, to `make coverage` and to `make test` (the suite
inside the Docker image). Raise the threshold as the suite grows; do not lower
it to make a build pass. Tests use a temporary database each and no live
monolith, so the report is deterministic.

To see what is missing: `make coverage`, then open `htmlcov/index.html` (also
downloadable from the `pytest` job's artifacts).

## Reproduce it locally

```bash
pip install -r requirements.txt -r requirements-test.txt -r requirements-lint.txt

make lint        # ruff check + ruff format --check
make typecheck   # mypy --strict on src/
make unit        # pytest
make coverage    # pytest + the coverage gate; writes coverage.xml and htmlcov/
make openapi-check  # openapi.yaml matches the app (`make openapi` regenerates it)
make check       # lint + typecheck + openapi-check + coverage
make test        # Docker: production image + the suite inside it
make e2e         # Docker Compose: the monolith scenario against the service
```

To fix lint findings automatically: `ruff check --fix . && ruff format .`.

## Merge rule: red pipelines do not merge

A job file cannot enforce this, so it is a project setting plus a team rule.
Maintainers configure it once under the GitLab project:

1. **Settings → Merge requests → Merge checks**: enable **Pipelines must
   succeed**. A failing `ruff`, `mypy`, `pytest`, `hadolint` or `build-image` job
   then disables the Merge button.
2. **Settings → Repository → Protected branches**: protect `main` and
   `develop`, with *Allowed to push and merge* set to **No one** for pushes
   and **Developers + Maintainers** for merges, so changes only enter through a
   merge request.

Team rule: a merge request is merged only with a green pipeline. Fix the
cause of a red job instead of re-running it until it passes. For an
infrastructure failure (runner or registry outage), retry the job and say so in
the merge request.

## Pipeline status

The badges in the [README](../README.md) show the latest pipeline of `main` and
`develop`; the full history is under **Build → Pipelines** in GitLab.

## Runtime

Replayed locally with the exact job scripts (Python 3.12 container, warm Docker
cache): `ruff` + `mypy` + `pytest` took about 35 s including `pip install`, and
the `build-image` job about 30 s. A cold runner also pays for pulling base images and
installing dependencies, so the expected total is **3 to 5 minutes**. Every job
has a 10 minute `timeout`, and there are no load tests in the pipeline, which
keeps it well inside the budget for a sprint demo. A shared pip download cache
(`pip-python-3.12`) keeps repeat runs short.

These timings were measured outside GitLab; the first pipeline on a real runner
will show the actual figures.

## Not in the pipeline (yet)

- Pushing the image to the GitLab Container Registry on `main`/`develop`.
- Coverage reporting (needs `pytest-cov` and a coverage regex).
- Load or latency checks: `benchmarks/bench_query.py` is run by hand.
