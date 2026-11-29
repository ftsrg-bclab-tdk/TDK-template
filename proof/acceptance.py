#!/usr/bin/env python3
"""Bounded real TLC/JVM/dispatcher acceptance, independent of student selection."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import project
from ci.config import load_project
from ci.runtime import snapshot
from ci.evidence import verify_report


class AcceptanceError(Exception):
    """An acceptance expectation failed; unlike assert, this survives python -O."""


def require(condition, message):
    if not condition:
        raise AcceptanceError(message)


def check_dispatcher_report(report):
    require(report['gate_outcome'] == 'pass', 'Dispatcher gate did not pass: ' + json.dumps(report, default=str)[:4000])
    require(report['acceptance_eligible'], 'Dispatcher report is not acceptance eligible')


def check_results(positive, smoke_result, runtime, counter_stderr_bytes):
    require(positive['outcome'] == 'verified', 'Counter model was not verified: ' + str(positive['outcome']))
    require([r['outcome'] for r in smoke_result['examples']] == ['verified', 'violated'],
            'Smoke examples did not yield verified then violated')
    for result in [positive, *smoke_result['examples']]:
        require(result['runtime'] == runtime['proof_tools'], 'Commands did not reuse identical TLC/JVM resolution')
    require(counter_stderr_bytes == 0, 'Counter stderr is not empty')


def check_initial_state_run(result, initial, stdout):
    require(result['gate_outcome'] == 'fail', 'Initial-state violation passed the gate: ' + json.dumps(result, default=str)[:4000])
    require(initial['outcome'] == 'violated', 'Initial-state violation was not reported as violated: ' + stdout[-4000:])


def main():
    with tempfile.TemporaryDirectory(prefix='tdk-proof-acceptance-') as directory:
        root = Path(directory)
        shutil.copytree(ROOT / 'scripts', root / 'scripts', ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copytree(ROOT / 'proof', root / 'proof', ignore=shutil.ignore_patterns('.tools', 'results', '__pycache__'))
        config = json.loads((ROOT / 'project.json').read_text())
        for component in config['components'].values():
            component.update(enabled=False, profiles={})
        step = {'name': 'counter', 'kind': 'proof', 'argv': ['python3', 'tlc.py', 'check', '--model', 'examples/tlc/Counter.tla', '--config', 'examples/tlc/Counter.cfg', '--output', 'results/counter.json'],
                'timeout': 90, 'result_file': 'results/counter.json',
                'outputs': ['results/counter.json', 'results/counter.json.logs/Counter.stdout', 'results/counter.json.logs/Counter.stderr'],
                'allow_empty_outputs': ['results/counter.json.logs/Counter.stderr']}
        smoke = {'name': 'smoke', 'kind': 'tests', 'argv': ['python3', 'tlc.py', 'smoke', '--output', 'results/smoke.json'],
                 'timeout': 90, 'result_file': 'results/smoke.json', 'outputs': ['results/smoke.json']}
        config['components']['proof'].update(enabled=True, depends_on=[], profiles={'ordinary': [step, smoke]})
        (root / 'project.json').write_text(json.dumps(config))
        (root / '.gitignore').write_text('.project/\nproof/results/\nproof/.tools/\n__pycache__/\n')
        for args in (['init', '-q'], ['add', '.'], ['-c', 'user.email=acceptance@example.invalid', '-c', 'user.name=Acceptance', 'commit', '-qm', 'fixture']):
            subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
        config, sha = load_project(root)
        args = argparse.Namespace(head=None, base=None, scope='all', component=None, mode='ordinary', profile=None, draft=False)
        plan = project.make_plan(root, config, sha, args)
        runtime = snapshot(root, 'project.json', 'proof')
        report = project.check(root, config, sha, plan, root / '.project/checks', runtime)
        check_dispatcher_report(report)
        verify_report(root / '.project/checks/report.json', repository=config['repository'],
                      tested_sha=plan['source']['tested_sha'], config_sha256=sha, required_components=['proof'])
        positive = json.loads((root / 'proof/results/counter.json').read_text())
        smoke_result = json.loads((root / 'proof/results/smoke.json').read_text())
        check_results(positive, smoke_result, runtime,
                      (root / 'proof/results/counter.json.logs/Counter.stderr').stat().st_size)
        # Exercise TLC's distinct initial-state invariant diagnostic through the adapter.
        model = root / 'proof/examples/tlc/Counter.tla'
        model.write_text(model.read_text().replace('Init == value = 0', 'Init == value = Limit + 1'))
        negative = dict(step, name='initial', argv=[a.replace('results/counter.json', 'results/initial.json') for a in step['argv']],
                        result_file='results/initial.json', outputs=['results/initial.json'], allow_empty_outputs=[])
        result = project.run_check(root, config['components']['proof'], negative, root / '.project/initial', False, runtime=runtime)
        check_initial_state_run(result, json.loads((root / 'proof/results/initial.json').read_text()),
                                (root / 'proof/results/initial.json.logs/Counter.stdout').read_text())
        print('PASS: real positive/negative/initial-state TLC, empty stderr, shared resolution, dispatcher acceptance')


if __name__ == '__main__':
    try:
        main()
    except AcceptanceError as exc:
        print('FAIL: ' + str(exc), file=sys.stderr)
        sys.exit(1)
