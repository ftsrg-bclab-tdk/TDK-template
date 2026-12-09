import argparse
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import project
from ci.config import load_project
from ci.evidence import verify_report
from ci.results import interpret
from ci.run import merge_reports


class ResultTests(unittest.TestCase):
    def test_writing_findings_advisory_and_submit_strict(self):
        native = {"ok": False, "rules": [{"rule": "outline", "status": "fix"}], "findings": [{"msg": "write this"}]}
        self.assertEqual(interpret("writing", 1, native)["gate_outcome"], "pass")
        self.assertEqual(interpret("writing", 1, native, strict=True)["gate_outcome"], "fail")

    def test_lint_crash_invalid_json_and_nonzero_are_not_advice(self):
        native = {"ok": False, "rules": [{"rule": "outline", "status": "error"}], "findings": []}
        self.assertEqual(interpret("writing", 1, native)["gate_outcome"], "fail")
        self.assertEqual(interpret("writing", 2, native)["gate_outcome"], "fail")
        with self.assertRaises(ValueError):
            interpret("writing", 0, {})

    def test_unknown_and_empty_proof_cannot_pass(self):
        native = {"schema": "component-result/v1", "kind": "proof", "outcome": "unknown",
                  "obligations": [{"id": "safety", "outcome": "unknown"}], "bounds": {"depth": 10}, "assumptions": []}
        self.assertEqual(interpret("proof", 0, native)["gate_outcome"], "fail")
        native["outcome"] = "verified"
        with self.assertRaisesRegex(ValueError, "disagrees"):
            interpret("proof", 0, native)
        native["obligations"] = []
        with self.assertRaisesRegex(ValueError, "no declared"):
            interpret("proof", 0, native)

    def test_test_and_benchmark_evidence_is_not_just_exit(self):
        tests = {"schema": "component-result/v1", "kind": "tests", "outcome": "pass", "tests": {"passed":0,"failed":0,"skipped":3}}
        with self.assertRaisesRegex(ValueError, "No executed"):
            interpret("tests", 0, tests)
        benchmark = {"schema": "component-result/v1", "kind": "benchmark", "outcome": "pass", "mode": "smoke", "parameters": {}, "measurements": [{"name":"latency","value":float('nan'),"unit":"s"}]}
        with self.assertRaisesRegex(ValueError, "Invalid benchmark"):
            interpret("benchmark", 0, benchmark)


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = json.loads((Path(__file__).resolve().parents[2] / "project.json").read_text())
        for c in self.config["components"].values():
            c["enabled"] = False
            c["profiles"] = {}
        paper = self.config["components"]["paper"]
        paper["enabled"] = True
        paper["profiles"] = {"ordinary": [{"name":"fixture", "kind":"build", "argv":[sys.executable,"build.py"], "outputs":["built.txt"], "timeout":10}]}
        (self.root / "paper").mkdir()
        (self.root / "paper/build.py").write_text("from pathlib import Path\nPath('built.txt').write_text('tested bytes')\n")
        (self.root / "project.json").write_text(json.dumps(self.config))
        (self.root / ".gitignore").write_text(".project/\npaper/built.txt\n")
        for args in (["init","-q"],["add","project.json","paper/build.py",".gitignore"],["-c","user.email=test@example.com","-c","user.name=Fixture","commit","-qm","fixture"]):
            subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)
        self.args = argparse.Namespace(head=None, base=None, scope="all", component=None, mode="ordinary", profile=None, draft=False)

    def run_report(self, directory="checks"):
        config, sha = load_project(self.root)
        plan = project.make_plan(self.root, config, sha, self.args)
        runtime = {"schema":"runtime-resolution/v1", "source_sha":plan["source"]["tested_sha"], "project_config_sha256":sha, "components":["paper"], "tools":{name:sys.version for name in ("python", "git", "tex", "latexmk", "inkscape", "pdfinfo", "python_packages")}}
        report = project.check(self.root, config, sha, plan, self.root / ".project" / directory, runtime)
        return report

    def verify(self, directory="checks", **kwargs):
        config, sha = load_project(self.root)
        return verify_report(self.root / ".project" / directory / "report.json", repository=config["repository"],
                             tested_sha=project.git(self.root,"rev-parse","HEAD").strip(), config_sha256=sha,
                             required_components=["paper"], **kwargs)

    def test_real_command_portable_files_and_verifier(self):
        result = self.run_report()
        self.assertEqual(result["gate_outcome"], "pass")
        self.assertEqual(result["components"]["code"]["outcome"], "not_configured")
        self.assertTrue(result["acceptance_eligible"])
        self.verify()
        (self.root / ".project/checks/paper/files/fixture/built.txt").write_text("tampered")
        with self.assertRaisesRegex(ValueError, "size|digest"):
            self.verify()

    def test_stale_ignored_binary_fails_noop_build(self):
        (self.root / "paper/built.txt").write_text("old binary")
        (self.root / "paper/build.py").write_text("pass\n")
        report = self.run_report()
        self.assertEqual(report["gate_outcome"], "fail")
        self.assertIn("Stale required output", report["components"]["paper"]["checks"][0]["reason"])

    def test_postrun_identity_and_future_completion_rejected(self):
        report = self.run_report()
        path = self.root / ".project/checks/report.json"
        for field, value in (("tested_sha", "a" * 40), ("source_sha", "b" * 40), ("repository", "another/repository")):
            changed = copy.deepcopy(report)
            changed["source_after"][field] = value
            path.write_text(json.dumps(changed))
            with self.assertRaisesRegex(ValueError, "Post-run"):
                self.verify()
        report["execution"]["completed_at"] = "2999-01-01T00:00:00+00:00"
        path.write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError, "interval"):
            self.verify()

    def test_aggregate_rejects_postrun_revision_and_runtime_receipt(self):
        report = self.run_report()
        config, sha = load_project(self.root)
        for mutation in (lambda r: r["source_after"].update(tested_sha="a" * 40),
                         lambda r: r.update(runtime=None),
                         lambda r: r.update(runtime_sha256="b" * 64)):
            changed = copy.deepcopy(report)
            mutation(changed)
            with self.assertRaisesRegex(ValueError, "identity|digest"):
                merge_reports(report["plan"], {"paper": changed}, self.root / ".project/checks", config, sha,
                              report["execution"]["started_at"])

    def test_tlc_execution_requires_nested_tlc_and_jvm_identities(self):
        report = self.run_report()
        report["components"]["paper"]["checks"][0]["argv"] = ["python3", "tlc.py", "check"]
        path = self.root / ".project/checks/report.json"
        for proof in (None, {}, {"tlc": {}, "java": {}}):
            report["runtime"]["proof_tools"] = proof
            report["runtime_sha256"] = project.digest(report["runtime"])
            path.write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError, "component runtime"):
                self.verify()

    def test_nested_runtime_missing_wrong_or_empty_rejected(self):
        report = self.run_report()
        path = self.root / ".project/checks/report.json"
        original = report["runtime"]
        for nested in (None, {}, dict(original, source_sha="a" * 40), dict(original, project_config_sha256="b" * 64), dict(original, tools={})):
            report["runtime"] = {"schema": "runtime-resolution/v1", "source_sha": original["source_sha"],
                                 "project_config_sha256": original["project_config_sha256"], "components": {"paper": nested}}
            report["runtime_sha256"] = project.digest(report["runtime"])
            path.write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError, "component runtime"):
                self.verify()

    def test_missing_output_fails_even_exit_zero(self):
        (self.root / "paper/build.py").write_text("pass\n")
        report = self.run_report()
        self.assertEqual(report["gate_outcome"], "fail")

    def test_timeout_kills_command_and_preserves_log(self):
        config = self.config
        config["components"]["paper"]["profiles"]["ordinary"][0]["timeout"] = 1
        (self.root / "project.json").write_text(json.dumps(config))
        (self.root / "paper/build.py").write_text("import time\nprint('before timeout',flush=True)\ntime.sleep(60)\n")
        report = self.run_report()
        step = report["components"]["paper"]["checks"][0]
        self.assertEqual(step["raw_exit"],124)
        self.assertEqual(step["gate_outcome"],"fail")
        self.assertIn("before timeout", (self.root / ".project/checks/paper/fixture.stdout").read_text())

    def test_draft_and_requested_disabled_are_incomplete(self):
        self.args.draft = True
        self.assertEqual(self.run_report()["gate_outcome"], "incomplete")
        self.args.draft = False
        self.args.component = ["code"]
        self.assertEqual(self.run_report("disabled")["gate_outcome"], "fail")

    def test_incomplete_diff_and_actual_rename(self):
        self.args.scope = "affected"
        self.args.base = "missing-ref"
        config, sha = load_project(self.root)
        plan = project.make_plan(self.root, config, sha, self.args)
        self.assertFalse(plan["diff_complete"])
        self.assertTrue(plan["components"]["paper"]["selected"])
        self.args.base = project.git(self.root, "rev-parse", "HEAD").strip()
        subprocess.run(["git", "-C", str(self.root), "mv", "paper/build.py", "paper/renamed.py"], check=True)
        subprocess.run(["git", "-C", str(self.root), "-c","user.email=test@example.com","-c","user.name=Fixture","commit","-qm","rename"], check=True)
        plan = project.make_plan(self.root, config, sha, self.args)
        self.assertEqual(plan["changed_paths"], ["paper/build.py", "paper/renamed.py"])

    def test_wrong_sha_stale_time_missing_runtime_and_deferred_evidence_rejected(self):
        report = self.run_report()
        with self.assertRaisesRegex(ValueError, "predates"):
            self.verify(after="2999-01-01T00:00:00+00:00")
        path = self.root / ".project/checks/report.json"
        report["runtime"] = None
        path.write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError, "runtime"):
            self.verify()

    def test_cli_on_fresh_git_fixture(self):
        script = Path(project.__file__)
        result = subprocess.run([sys.executable, str(script), "check", "--root", str(self.root)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(json.loads(result.stdout)["acceptance_eligible"])

    def enable_code_runner(self, test_body="        self.assertTrue(True)\n"):
        """Enable code exactly as code/README.md documents, with a one-test suite."""
        source = Path(__file__).resolve().parents[2] / "code/scripts/run_tests.py"
        (self.root / "code/scripts").mkdir(parents=True)
        (self.root / "code/tests").mkdir()
        (self.root / "code/scripts/run_tests.py").write_bytes(source.read_bytes())
        (self.root / "code/tests/test_fixture.py").write_text(
            "import unittest\n\nclass Fixture(unittest.TestCase):\n    def test_fixture(self):\n" + test_body)
        self.config["components"]["code"].update(enabled=True, profiles={"ordinary": [{
            "name": "tests", "kind": "tests",
            "argv": [sys.executable, "scripts/run_tests.py", "--output", "results/tests.json"],
            "timeout": 60, "outputs": ["results/tests.json"], "result_file": "results/tests.json"}]})
        (self.root / "project.json").write_text(json.dumps(self.config))
        (self.root / ".gitignore").write_text(".project/\npaper/built.txt\ncode/results/\n")
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.root), "-c", "user.email=test@example.com", "-c", "user.name=Fixture",
                        "commit", "-qm", "enable code"], check=True)
        self.args.component = ["code"]

    def check_code(self, directory, clean=False):
        config, sha = load_project(self.root)
        plan = project.make_plan(self.root, config, sha, self.args)
        return project.check(self.root, config, sha, plan, self.root / ".project" / directory, clean=clean)

    def test_code_runner_result_passes_dispatcher_and_rerun_needs_clean(self):
        self.enable_code_runner()
        first = self.check_code("first")["components"]["code"]
        self.assertEqual(first["gate_outcome"], "pass", first)
        self.assertEqual(first["checks"][0]["outcome"], "pass")
        stale = self.check_code("stale")["components"]["code"]["checks"][0]
        self.assertIn("Stale adapter result", stale["reason"])
        (self.root / "code/results/unrelated.txt").write_text("kept")
        cleaned = self.check_code("cleaned", clean=True)["components"]["code"]
        self.assertEqual(cleaned["gate_outcome"], "pass", cleaned)
        self.assertEqual(cleaned["cleaned"], ["results/tests.json"])
        self.assertEqual((self.root / "code/results/unrelated.txt").read_text(), "kept")
        with self.assertRaisesRegex(ValueError, "Report directory already exists.*--report-dir"):
            self.check_code("first", clean=True)

    def test_full_mode_selects_full_profile_only_where_declared(self):
        self.enable_code_runner()
        self.args.mode = "full"
        self.assertEqual(self.check_code("fallback")["components"]["code"]["profile"], "ordinary")
        code = self.config["components"]["code"]
        code["profiles"]["full"] = [dict(code["profiles"]["ordinary"][0], name="full-tests",
                                         argv=[sys.executable, "scripts/run_tests.py", "--output", "results/full.json"],
                                         outputs=["results/full.json"], result_file="results/full.json")]
        (self.root / "project.json").write_text(json.dumps(self.config))
        subprocess.run(["git", "-C", str(self.root), "-c", "user.email=test@example.com", "-c", "user.name=Fixture",
                        "commit", "-qam", "add full profile"], check=True)
        full = self.check_code("full")["components"]["code"]
        self.assertEqual(full["profile"], "full")
        self.assertEqual([c["name"] for c in full["checks"]], ["full-tests"])

    def test_failing_code_test_fails_gate(self):
        self.enable_code_runner("        self.assertTrue(False)\n")
        result = self.check_code("failing")["components"]["code"]
        self.assertEqual(result["gate_outcome"], "fail")
        self.assertEqual(result["checks"][0]["outcome"], "violated")

    def test_clean_prunes_emptied_log_directory_and_refuses_tracked_or_escaping_outputs(self):
        component = {"cwd": "paper"}
        logs = self.root / "paper/results/model.json.logs"
        logs.mkdir(parents=True)
        (logs / "Model.stdout").write_text("old")
        (self.root / "paper/results/model.json").write_text("{}")
        step = {"outputs": ["results/model.json", "results/model.json.logs/Model.stdout"], "result_file": "results/model.json"}
        self.assertEqual(project.clean_outputs(self.root, component, [step]),
                         ["results/model.json", "results/model.json.logs/Model.stdout"])
        self.assertFalse((self.root / "paper/results").exists())
        self.assertTrue((self.root / "paper/build.py").is_file())
        with self.assertRaisesRegex(ValueError, "tracked"):
            project.clean_outputs(self.root, component, [{"outputs": ["build.py"]}])
        self.assertTrue((self.root / "paper/build.py").is_file())
        with self.assertRaisesRegex(ValueError, "safe project-relative"):
            project.clean_outputs(self.root, component, [{"outputs": ["../project.json"]}])
        (self.root / "outside").mkdir()
        (self.root / "paper/link").symlink_to(self.root / "outside")
        with self.assertRaisesRegex(ValueError, "Symlink"):
            project.clean_outputs(self.root, component, [{"outputs": ["link/file"]}])

    def test_tlc_profile_without_receipt_says_missing_not_mismatch(self):
        (self.root / "proof").mkdir()
        self.config["components"]["proof"].update(enabled=True, profiles={"ordinary": [{
            "name": "counter", "kind": "proof", "argv": ["python3", "tlc.py", "check"], "timeout": 10,
            "outputs": ["results/counter.json"], "result_file": "results/counter.json"}]})
        (self.root / "project.json").write_text(json.dumps(self.config))
        subprocess.run(["git", "-C", str(self.root), "-c", "user.email=test@example.com", "-c", "user.name=Fixture",
                        "commit", "-qam", "enable proof"], check=True)
        self.args.component = ["proof"]
        config, sha = load_project(self.root)
        plan = project.make_plan(self.root, config, sha, self.args)
        missing = project.check(self.root, config, sha, plan, self.root / ".project/missing")["components"]["proof"]
        self.assertIn("TLC runtime receipt missing", missing["reason"])
        self.assertIn("scripts/ci/runtime.py snapshot --component proof", missing["reason"])
        stale = {"schema": "runtime-resolution/v1", "source_sha": "a" * 40, "project_config_sha256": sha}
        with self.assertRaisesRegex(ValueError, "differs from checked source"):
            project.check(self.root, config, sha, plan, self.root / ".project/stale", stale)
        current = dict(stale, source_sha=plan["source"]["tested_sha"], tools={}, components=["paper"])
        wrong = project.check(self.root, config, sha, plan, self.root / ".project/wrong", current)["components"]["proof"]
        self.assertNotIn("missing", wrong["reason"])

    def test_full_request_rejects_successful_smoke_result(self):
        native={"schema":"component-result/v1","kind":"benchmark","outcome":"pass","mode":"smoke","parameters":{},
                "measurements":[{"name":"time","value":1.0,"unit":"s"}]}
        (self.root/"paper/build.py").write_text("from pathlib import Path\nPath('benchmark.json').write_text("+repr(json.dumps(native))+")\n")
        step={"name":"bench","kind":"benchmark","argv":[sys.executable,"build.py"],"timeout":10,"outputs":[],"result_file":"benchmark.json"}
        result=project.run_check(self.root,{"cwd":"paper"},step,self.root/".project/mode",False,"full")
        self.assertEqual(result["raw_exit"],0)
        self.assertEqual(result["gate_outcome"],"fail")
        self.assertIn("mode differs",result["reason"])


if __name__ == "__main__":
    unittest.main()
