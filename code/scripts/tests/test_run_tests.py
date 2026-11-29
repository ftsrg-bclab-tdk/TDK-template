"""The code test runner reports what unittest executed as component-result/v1."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "run_tests.py"


class RunTestsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.code = Path(self.tmp.name) / "code"
        (self.code / "scripts").mkdir(parents=True)
        (self.code / "tests").mkdir()
        (self.code / "src").mkdir()
        shutil.copy2(SOURCE, self.code / "scripts/run_tests.py")
        (self.code / "src/answer.py").write_text("VALUE = 42\n")

    def write_test(self, body):
        (self.code / "tests/test_sample.py").write_text(
            "import unittest\nfrom src.answer import VALUE\n\n"
            "class Sample(unittest.TestCase):\n" + body)

    def run_cli(self, output="results/tests.json"):
        result = subprocess.run([sys.executable, "-B", "scripts/run_tests.py", "--output", output],
                                cwd=self.code, capture_output=True, text=True)
        path = self.code / output
        return result, json.loads(path.read_text()) if path.is_file() else {}

    def test_passing_suite_counts_and_refuses_overwrite(self):
        self.write_test("    def test_value(self):\n        self.assertEqual(VALUE, 42)\n"
                        "    @unittest.skip('not yet')\n    def test_later(self):\n        pass\n")
        result, report = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(report["schema"], "component-result/v1")
        self.assertEqual(report["kind"], "tests")
        self.assertEqual(report["outcome"], "pass")
        self.assertEqual(report["tests"], {"passed": 1, "failed": 0, "skipped": 1})
        before = (self.code / "results/tests.json").read_bytes()
        again, _ = self.run_cli()
        self.assertEqual(again.returncode, 2)
        self.assertIn("already exists", again.stderr)
        self.assertEqual((self.code / "results/tests.json").read_bytes(), before)

    def test_failures_and_import_errors_are_violations(self):
        self.write_test("    def test_value(self):\n        self.assertEqual(VALUE, 41)\n")
        (self.code / "tests/test_broken.py").write_text("import missing_module\n")
        result, report = self.run_cli()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(report["outcome"], "violated")
        self.assertEqual(report["tests"]["failed"], 2)
        self.assertEqual({p["outcome"] for p in report["problems"]}, {"failed", "error"})

    def test_empty_suite_is_unknown(self):
        result, report = self.run_cli()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(report["outcome"], "unknown")
        self.assertEqual(report["tests"], {"passed": 0, "failed": 0, "skipped": 0})


if __name__ == "__main__":
    unittest.main()
