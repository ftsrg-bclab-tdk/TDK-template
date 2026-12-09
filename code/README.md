# Research code

Implement the project's software in `src/` and tests in `tests/`. Formal models
belong in root `proof/`; measurement workloads and their reproduction evidence
belong in root `benchmark/`. Record exact commands, hardware, datasets, seeds,
versions and units alongside the measurements. Large inputs and outputs stay
outside tracked source.

The inherited `justfile` supplies recipe names for build, test, evaluation,
robustness, reproduction and demos. Those research recipes are unconfigured and
exit with an error until replaced. `just hygiene` checks this component's source
and imported history.

## Project checks

Root `project.json` declares this component's checks and leaves them disabled.
Root CI runs them once `components.code.enabled` is `true`:

- The `ordinary` profile runs on pull requests and default-branch pushes:
  `just build`, the test suite and `just reproduce --smoke`. The root `hygiene`
  workflow runs `scripts/hygiene.py` on every push whether or not the component is enabled.
- The `full` profile runs only when you start the *Project checks* workflow by
  hand with mode `full`: the test suite, `just evaluate` and `just robustness`.
  Performance measurements belong to root `benchmark/`, not to this component.

The inherited recipes exit with an error, so implement them and add real tests to
`tests/` before you enable the component. When a check does not apply, delete it
from the profile instead of leaving a recipe that fails. Every profile must keep the `tests` check. Each check stops after 600
seconds and the hosted CI job after 45 minutes; run longer measurements on
declared hardware as `benchmark/RUNBOOK.md` describes.

`scripts/run_tests.py` runs the `unittest` suite under `tests/` and writes a
`component-result/v1` report, the same structured result the proof and benchmark
adapters write. From this directory:

```sh
python3 scripts/run_tests.py --output results/tests.json
```

Test modules import project code relative to `code/`, for example
`from src.parser import parse`. Failures, errors and import errors make the
outcome `violated`. A suite that runs nothing reports `unknown`, which cannot pass
a check. The output path must be new.

When a suite uses another framework, keep the `tests` check and replace the runner
with one that writes the same `tests` counts. `project.py check` refuses to run over
earlier results. To rerun it locally, pass `--clean`, which deletes this profile's
declared outputs first, or delete `results/` yourself. Each rerun also needs a new
`--report-dir`, or the previous `.project/checks/` removed.

## Development container

From the monorepo root:

```sh
docker build --pull -t tdk-code-dev -f code/Dockerfile code
docker run --rm tdk-code-dev --list
```

The image installs the current Ubuntu packages and latest Just. Its default
command lists recipes. It does not reproduce a research result. The VS Code
configuration in `.devcontainer/` uses the same Dockerfile and a non-root user.
Record the resolved base image, installed versions and resulting image digest
when using a build as research evidence. A mutable image tag alone is insufficient.

When real reproduction is implemented, write outputs to a mounted directory:

```sh
mkdir -p code/out
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD/code/out:/out" tdk-code-dev reproduce
```

Document the paper's result-to-command mapping here once it exists, including
limits, special hardware and nondeterminism. Add DOI/citation links only after
publication is verified. Root `release-prepare.yml` and `publication.yml` select
and publish research packages. No workflow publishes this component's container
image.

## License

The inherited starter code is MIT; see `LICENSE`. Select and record an appropriate
license for new research code before publishing it.
