"""Offline tests for multi-match smoke orchestration; no container is started."""
import contextlib
import io
import os
import sys
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))
import mvm_more_smokes as smoke


class FakeDocker:
    def __init__(self, cleanup_failure=False):
        self.calls = []
        self.launched = 0
        self.cleanup_failure = cleanup_failure

    def run(self, args, **kwargs):
        self.calls.append(args)
        if args[1] == "run":
            self.launched += 1
            return types.SimpleNamespace(stdout=f"cid-{self.launched}\n", returncode=0)
        if args[1] == "port":
            return types.SimpleNamespace(stdout="127.0.0.1:12345\n", returncode=0)
        return types.SimpleNamespace(stdout="", returncode=int(self.cleanup_failure))


class MatchRunnerTest(unittest.TestCase):
    def run_fake(self, matches, cleanup_failure=False):
        docker = FakeDocker(cleanup_failure)
        output = io.StringIO()
        game = types.SimpleNamespace(connect=lambda url, token: (os.environ["BENCH_CONTAINER_ID"], token))
        class Health:
            def __enter__(self): return self
            def __exit__(self, *args): pass
        with patch.dict(os.environ, {"BENCH_SIDE": "isolated-a", "CRUSADER_CONTAINER": "isolated-b", "BENCH_CONTAINER_ID": "original"}), \
             patch.dict(sys.modules, {"crusader": types.SimpleNamespace(Game=game)}), \
             patch.object(smoke.subprocess, "run", side_effect=docker.run), \
             patch.object(smoke.urllib.request, "urlopen", return_value=Health()), \
             contextlib.redirect_stdout(output):
            try:
                smoke._run_matches("TEST", matches)
                status = 0
            except SystemExit as exc:
                status = exc.code
            self.assertEqual(os.environ.get("BENCH_CONTAINER_ID"), "original")
        return docker, output.getvalue(), status

    def test_aggregate_and_fresh_matches(self):
        seen = []
        def check(players, test):
            seen.append((players, os.environ["BENCH_CONTAINER_ID"]))
            test("assertion", True)
        docker, output, status = self.run_fake([("first", check), ("second", check)])
        self.assertEqual(status, 0)
        self.assertEqual([x[1] for x in seen], ["cid-1", "cid-2"])
        self.assertEqual([call[1] for call in docker.calls], ["run", "port", "rm", "run", "port", "rm"])
        self.assertIn("TEST PASS 4/4 assertions", output)

    def test_execution_failure_is_aggregated_and_next_match_runs(self):
        def bad(players, test): raise ValueError("bad match")
        def good(players, test): test("good", True)
        docker, output, status = self.run_fake([("first", bad), ("second", good)])
        self.assertEqual(status, 1)
        self.assertEqual(docker.launched, 2)
        self.assertIn("first-execution FAIL", output)
        self.assertIn("second-cleanup PASS", output)
        self.assertIn("TEST FAIL 3/4 assertions", output)

    def test_cleanup_failure_stops_later_launch(self):
        def good(players, test): test("good", True)
        docker, output, status = self.run_fake([("first", good), ("second", good)], cleanup_failure=True)
        self.assertEqual(status, 1)
        self.assertEqual(docker.launched, 1)
        self.assertIn("first-cleanup FAIL", output)
        self.assertIn("TEST FAIL", output)

    def test_failed_assertions_and_exceptions_accumulate(self):
        seen = []
        def first(players, test):
            seen.append("first")
            test("false-check", False)
            test("true-check", True)
        def second(players, test):
            seen.append("second")
            test("before-error", True)
            raise ValueError("boom")
        def third(players, test):
            seen.append("third")
            test("after-error", True)
        docker, output, status = self.run_fake([("first", first), ("second", second), ("third", third)])
        self.assertEqual(seen, ["first", "second", "third"])
        self.assertEqual(docker.launched, 3)
        self.assertEqual(status, 1)
        self.assertIn("false-check FAIL", output)
        self.assertIn("second-execution FAIL", output)
        self.assertIn("TEST FAIL 6/8 assertions", output)

    def test_legacy_output_names(self):
        docker = FakeDocker()
        output = io.StringIO()
        game = types.SimpleNamespace(connect=lambda url, token: token)
        class Health:
            def __enter__(self): return self
            def __exit__(self, *args): pass
        def bad(players, test): raise ValueError("bad match")
        with patch.dict(os.environ, {"BENCH_SIDE": "isolated-a", "CRUSADER_CONTAINER": "isolated-b"}), \
             patch.dict(sys.modules, {"crusader": types.SimpleNamespace(Game=game)}), \
             patch.object(smoke.subprocess, "run", side_effect=docker.run), \
             patch.object(smoke.urllib.request, "urlopen", return_value=Health()), \
             contextlib.redirect_stdout(output):
            with self.assertRaises(SystemExit):
                smoke._run("TEST", bad)
        self.assertIn("TEST execution FAIL", output.getvalue())
        self.assertIn("TEST cleanup PASS", output.getvalue())


if __name__ == "__main__":
    unittest.main()
