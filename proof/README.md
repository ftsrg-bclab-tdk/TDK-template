# Formal verification

Keep models, claims, contracts and proof sources here. Reference implementation
files in `code/` explicitly and declare that dependency in `project.json`.
Choose a tool for the property being checked; no single prover is mandatory.

The [tool catalog](../docs/proof-tool-options.md) offers Lean, Tamarin, ProVerif,
TLA+, Verus/Kani for Rust, OpenJML/KeY for Java, Gobra for Go, and Solidity
SMTChecker/Certora. At present, **only the TLC profile below has an implemented
and exercised adapter**. The other entries document options and limitations;
they are not installed adapters or a claim of CI support.

## TLC finite-state invariant profile

Install Java 11+ and Python 3.11+, then run from `proof/`. Public tool
downloads do not require GitHub CLI authentication:

```sh
python3 tlc.py smoke --output results/adapter-smoke.json
python3 tlc.py check --model examples/tlc/Counter.tla \
  --config examples/tlc/Counter.cfg --output results/counter.json
python3 -B -m unittest discover -s . -p 'test_*.py'
```

Each invocation resolves the [latest stable TLA+ tools release](https://github.com/tlaplus/tlaplus/releases/latest)
once, downloads its `tla2tools.jar`, records release/asset IDs and SHA-256, and
uses that one JAR throughout the invocation. Smoke reuses it for both examples.
Download failure stops the run; there is no cached-version fallback. The runtime
JAR is removed afterwards for standalone commands; logs and result files remain.
Shared CI retains its single run-local resolution for all model commands. The [upstream command
documentation](https://github.com/tlaplus/tlaplus/blob/master/USE.md) describes
the native tools. No host package installer runs in this adapter.

The supported configuration subset contains `INIT`, `NEXT`, integer `CONSTANT`
assignments, and named state `INVARIANT` declarations. Unsupported constructs,
including state constraints, temporal properties and substitutions, are rejected
rather than omitted from the reported scope. Model dependencies must be sibling
`.tla` files or standard modules in the tools JAR. Expand the adapter and its
acceptance cases before claiming support for other TLC features.

The checked counter visits values 0 through 3. Its negative example has an
off-by-one transition that reaches 4 and violates `WithinBounds`; this is a real
counterexample, not a syntax error. Smoke reports adapter tests, not a verified
student project. The check result names the actual obligations, integer
constants, explored-state count, model/config hashes, Java version, tool identity
and raw process outcome. Timeout, parse failure, empty exploration or incomplete
search remains unknown and fails. Every output path must be new.

This is finite-state model checking for the supplied constants, not a proof of
every parameter value or an implementation. Read the model assumptions and TLC's
fingerprint-collision estimate in the preserved logs. One worker, a fixed seed
and fingerprint polynomial are used; Java heap is limited to 512 MiB and the
default process timeout is 60 seconds (`--timeout`, maximum 3600).

## Project configuration

Proof is disabled in the starter. To select the example, enable `components.proof`
in `project.json` and set `profiles.ordinary` to the following. Replace the model,
configuration and declared dependencies for your actual project:

```json
[{
  "name": "counter", "kind": "proof",
  "argv": ["python3", "tlc.py", "check", "--model", "examples/tlc/Counter.tla",
           "--config", "examples/tlc/Counter.cfg", "--output", "results/counter.json"],
  "timeout": 240,
  "outputs": ["results/counter.json", "results/counter.json.logs/Counter.stdout",
              "results/counter.json.logs/Counter.stderr"],
  "allow_empty_outputs": ["results/counter.json.logs/Counter.stderr"],
  "result_file": "results/counter.json"
}]
```

The shared dispatcher validates `component-result/v1` and binds execution to the
repository, source, configuration and runtime. Keep raw prover logs in evidence,
not tracked source. Unknown results cannot satisfy a required proof check.
Maintainer smoke coverage must include both acceptance examples whenever this
adapter is offered as supported.

`allow_empty_outputs` permits an empty declared diagnostic stream; result JSON and
stdout remain nonempty required outputs. All declared outputs must be absent before
the command starts. Shared CI resolves TLC and the Java executable once per run and
reuses the recorded paths and byte identities for every selected model command.

### Running the check locally

A TLC profile needs a runtime receipt that records the resolved TLC JAR and Java
executable. Without `--runtime`, `project.py check` stops with "TLC runtime receipt
missing". From the repository root, resolve once and pass the receipt:

```sh
python3 scripts/ci/runtime.py snapshot --component proof --out .project/proof-runtime.json
python3 scripts/project.py check --component proof --runtime .project/proof-runtime.json
```

The receipt is bound to the checked-out commit and `project.json`. After either
changes, the check fails with "Runtime identity differs from checked source/config".
That is a stale receipt, not a missing one. To
resolve again, delete `.project/proof-runtime.json` and `proof/.tools/`, then rerun
the snapshot. The snapshot downloads the latest TLC release from GitHub.

`project.py check` refuses to run over earlier results. To rerun it, pass `--clean`,
which deletes this profile's declared outputs first, or delete `proof/results/`
yourself. Each rerun also needs a new `--report-dir`, or the previous
`.project/checks/` removed.

Template maintainer source checks run `python3 proof/acceptance.py`, which resolves
the public release in a fresh Git fixture and exercises the documented dispatcher
profile, both native verdicts, an initial-state violation and shared runtime
receipts. This runs even while the student proof component is disabled.
