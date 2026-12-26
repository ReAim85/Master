import contextlib
import io
import os
import subprocess
import sys
import unittest
from unittest import mock

from tests.gitrepo import GitRepo

import main  # noqa: E402

MAIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "crosscheck", "main.py")


class MainTest(unittest.TestCase):
    def setUp(self):
        self.repo = GitRepo()
        self.repo.commit("init", {"src/app.py": "x = 1\n", "tickets/PLAY-4.md": "# Export\n"})
        self.repo.branch("p")
        self.repo.commit("PLAY-4: change", {"src/app.py": "x = 2\n"})
        # Only what main.py needs; no tokens, no GITHUB_* from the developer's shell, nothing on the network.
        self.env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": self.repo.tmp, "LANG": "C.UTF-8",
                    "MASTER_CACHE_DIR": os.path.join(self.repo.tmp, "cache"), "BASE_REVISION": "main"}

    def tearDown(self):
        self.repo.cleanup()

    def cli(self, *args):
        return subprocess.run([sys.executable, MAIN, *args], cwd=self.repo.path, env=self.env,
                              capture_output=True, text=True, timeout=120)

    def assert_summary_last(self, out):
        self.assertIn("::sandbox-summary::", out)
        self.assertTrue(out.rstrip().endswith("::end-sandbox-summary::"), out)
        tail = out[out.index("::sandbox-summary::"):]
        self.assertNotIn("\n[", tail)   # no progress line after the summary started

    def test_facts_and_cross_pr_exit_0(self):
        for command in ("facts", "cross-pr"):
            with self.subTest(command=command):
                proc = self.cli(command)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assert_summary_last(proc.stdout)
        self.assertIn("| Merge base |", self.cli("facts").stdout)

    def test_bad_command_exits_2(self):
        self.assertEqual(self.cli("nope").returncode, 2)
        self.assertEqual(self.cli("facts", "--bogus").returncode, 2)
        self.assertEqual(self.cli().returncode, 2)

    def run_in_process(self, command, env=None):
        out = io.StringIO()
        old = os.getcwd()
        os.chdir(self.repo.path)
        try:
            with mock.patch.dict(os.environ, dict(self.env, **(env or {})), clear=True), \
                    contextlib.redirect_stdout(out):
                code = main.run(command)
        finally:
            os.chdir(old)
        return code, out.getvalue()

    def test_exception_inside_a_check_is_a_warning(self):
        import crosspr
        with mock.patch.object(crosspr, "run", side_effect=RuntimeError("boom")):
            code, out = self.run_in_process("cross-pr")
        self.assertEqual(code, 0)
        self.assertIn("::warning::Master hit an internal error and skipped this check: RuntimeError: boom", out)
        self.assert_summary_last(out)

    def test_pr_title_env_feeds_the_ticket_check(self):
        code, out = self.run_in_process("ticket", {"PR_TITLE": "PLAY-4: export", "PR_BODY": "Adds export.",
                                                   "TICKET_SOURCE": "file"})
        self.assertEqual(code, 0)
        self.assertIn("no LLM configured (ticket PLAY-4 found)", out)

    def test_pr_title_env_beats_the_api_title(self):
        import gitfacts
        facts = gitfacts.Facts(cfg=None, root="", slug=None, base="", head="", pr_head="", merge_base="",
                               this_pr=gitfacts.PullRequest(number=3, title="old", body="old body"), others=[],
                               pr_list_available=True, in_checks=False)
        with mock.patch.dict(os.environ, {"PR_TITLE": "PLAY-4: new"}):
            os.environ.pop("PR_BODY", None)
            main.apply_pr_text(facts)
        self.assertEqual((facts.this_pr.title, facts.this_pr.body), ("PLAY-4: new", "old body"))


if __name__ == "__main__":
    unittest.main()


class DefaultFileTest(unittest.TestCase):
    """GitHub drops annotations without a file, so a finding without one lands on the PR's first changed file."""

    def test_fileless_annotation_gets_the_default_file(self):
        import io
        from report import Reporter
        out = io.StringIO()
        r = Reporter("cross-pr", out=out)
        r.default_file = "server/app.js"
        r.warning("Merge #4 first: this PR is built on top of it.")
        r.warning("Conflicts with #6 in this file.", file="src/db.py", line=12)
        r.finish()
        text = out.getvalue()
        self.assertIn("::warning file=server/app.js,line=1::Merge #4 first", text)
        self.assertIn("::warning file=src/db.py,line=12::Conflicts with #6", text)

    def test_no_default_file_leaves_it_alone(self):
        import io
        from report import Reporter
        out = io.StringIO()
        r = Reporter("ticket", out=out)
        r.warning("PR title has no ticket key")
        r.finish()
        self.assertIn("::warning::PR title has no ticket key", out.getvalue())
