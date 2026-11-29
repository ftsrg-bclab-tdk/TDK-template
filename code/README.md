# Research code

Implement the project's software in `src/` and tests in `tests/`. Formal models
belong in root `proof/`; measurement workloads and their reproduction evidence
belong in root `benchmark/`. Record exact commands, hardware, datasets, seeds,
versions and units alongside the measurements. Large inputs and outputs stay
outside tracked source.

The inherited `justfile` supplies recipe names for build, test, evaluation,
robustness, reproduction and demos. Those research recipes are unconfigured and
exit with an error until replaced. `just hygiene` checks this component's source
and imported history. The old workflows in `code/.github/workflows/` are retained
source, not active GitHub workflows.

## Project checks

Root `project.json` leaves code checks disabled. Enable them once `tests/` holds
real tests. `scripts/run_tests.py` runs the `unittest` suite under `tests/` and
writes a `component-result/v1` report, the same structured result the proof and
benchmark adapters write. From this directory:

```sh
python3 scripts/run_tests.py --output results/tests.json
```

Test modules import project code relative to `code/`, for example
`from src.parser import parse`. Failures, errors and import errors make the
outcome `violated`. A suite that runs nothing reports `unknown`, which cannot pass
a check. The output path must be new. To select the suite, set
`components.code.enabled` to `true` and its `profiles` to:

```json
{
  "ordinary": [{
    "name": "tests", "kind": "tests",
    "argv": ["python3", "scripts/run_tests.py", "--output", "results/tests.json"],
    "timeout": 600, "outputs": ["results/tests.json"], "result_file": "results/tests.json"
  }]
}
```

When a suite uses another framework, keep the profile and replace the runner with
one that writes the same `tests` counts. `project.py check` refuses to run over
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
publication is verified. The root selective-release tooling selects research
packages; the nested legacy release workflow is not the publication interface.

## License

The inherited starter code is MIT; see `LICENSE`. Select and record an appropriate
license for new research code before publishing it.
