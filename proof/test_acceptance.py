"""Acceptance expectations must still reject bad evidence when Python strips asserts."""
from pathlib import Path
import subprocess
import sys
import unittest

# Each line breaks one acceptance expectation; every call must raise AcceptanceError.
PROBE = r"""
import acceptance
good_report = {'gate_outcome': 'pass', 'acceptance_eligible': True}
runtime = {'proof_tools': {'tlc': 'resolved'}}
example = lambda outcome: {'outcome': outcome, 'runtime': runtime['proof_tools']}
positive, smoke = example('verified'), {'examples': [example('verified'), example('violated')]}
acceptance.check_dispatcher_report(good_report)
acceptance.check_results(positive, smoke, runtime, 0)
acceptance.check_initial_state_run({'gate_outcome': 'fail'}, {'outcome': 'violated'}, '')
bad = [
    lambda: acceptance.check_dispatcher_report(dict(good_report, gate_outcome='fail')),
    lambda: acceptance.check_dispatcher_report(dict(good_report, acceptance_eligible=False)),
    lambda: acceptance.check_results(example('unknown'), smoke, runtime, 0),
    lambda: acceptance.check_results(positive, {'examples': [example('verified'), example('verified')]}, runtime, 0),
    lambda: acceptance.check_results(dict(positive, runtime={'tlc': 'other'}), smoke, runtime, 0),
    lambda: acceptance.check_results(positive, smoke, runtime, 12),
    lambda: acceptance.check_initial_state_run({'gate_outcome': 'pass'}, {'outcome': 'violated'}, ''),
    lambda: acceptance.check_initial_state_run({'gate_outcome': 'fail'}, {'outcome': 'unknown'}, ''),
]
rejected = 0
for case in bad:
    try:
        case()
    except acceptance.AcceptanceError:
        rejected += 1
print(rejected, len(bad))
"""


class AcceptanceOptimizedTests(unittest.TestCase):
    def test_checks_reject_bad_evidence_under_python_O(self):
        result = subprocess.run([sys.executable, "-O", "-B", "-c", PROBE], cwd=Path(__file__).resolve().parent,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split(), ["8", "8"])


if __name__ == "__main__":
    unittest.main()
