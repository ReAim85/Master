import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools", "crosscheck"))

import config  # noqa: E402
import gitfacts  # noqa: E402
import tools  # noqa: E402
from report import Reporter  # noqa: E402

APP = "".join(f"line {n}: value_{n}\n" for n in range(1, 31)) + "def parse_config():\n    return 1\n"


def run_git(root, *args):
    return subprocess.run(["git", *args], cwd=root, env=gitfacts.git_env(), check=True, capture_output=True,
                          text=True).stdout.strip()


def make_repo():
    """Temp repo: main with two commits, a branch pushed to refs/pr/7, a file named --output=x."""
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="master-tools-"))
    root = os.path.join(tmp, "repo")
    os.makedirs(os.path.join(root, "src", "deep"))
    run_git(root, "init", "-q", "-b", "main")
    with open(os.path.join(root, "src", "app.py"), "w") as fh:
        fh.write(APP)
    with open(os.path.join(root, "src", "deep", "x.txt"), "w") as fh:
        fh.write("deep file\n")
    with open(os.path.join(root, "--output=x"), "w") as fh:
        fh.write("odd name\n")
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "-m", "first commit")
    with open(os.path.join(root, "src", "app.py"), "a") as fh:
        fh.write("SECRET_MARKER = 42\n")
    run_git(root, "commit", "-q", "-am", "add marker")
    base = run_git(root, "rev-parse", "HEAD")
    run_git(root, "checkout", "-q", "-b", "feature")
    with open(os.path.join(root, "src", "feature.py"), "w") as fh:
        fh.write("print('feature')\n")
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "-m", "feature work")
    run_git(root, "update-ref", "refs/pr/7", "HEAD")
    run_git(root, "checkout", "-q", "main")
    outside = os.path.join(tmp, "outside")
    os.makedirs(outside)
    with open(os.path.join(outside, "secret.txt"), "w") as fh:
        fh.write("do not read\n")
    os.symlink(outside, os.path.join(root, "link_out"))
    return tmp, root, base


class ToolsTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp, cls.root, cls.base = make_repo()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.cfg = config.Config(tool_output_chars=8000, tool_timeout=20)
        self.reporter = Reporter("test", out=io.StringIO())
        self.facts = gitfacts.Facts(cfg=self.cfg, root=self.root, slug="owner/repo", base=self.base,
                                    head=self.base, pr_head=self.base, merge_base=self.base, this_pr=None,
                                    others=[], pr_list_available=True, in_checks=False)
        # merge_base/open_prs come from another module's work: replace them here.
        self._saved = (getattr(gitfacts, "merge_base", None), getattr(gitfacts, "open_prs", None))
        gitfacts.merge_base = lambda a, b: run_git(self.root, "merge-base", a, b)
        gitfacts.open_prs = lambda cfg, reporter: [gitfacts.PullRequest(
            number=7, title="Feature", body="Body text", author="dev", base_ref="main", head_sha="f" * 40)]
        self.box = tools.ToolBox(self.cfg, self.reporter, self.facts)

    def tearDown(self):
        for name, value in zip(("merge_base", "open_prs"), self._saved):
            if value is None:
                if hasattr(gitfacts, name):
                    delattr(gitfacts, name)
            else:
                setattr(gitfacts, name, value)


class SafetyTests(ToolsTestBase):
    def test_path_escape_refused(self):
        for path in ("../outside/secret.txt", "/etc/passwd", "src/../../outside/secret.txt"):
            out = self.box.call("read_file", {"path": path})
            self.assertTrue(out.startswith("cwd: .\n"), out)
            self.assertIn("refused:", out)
            self.assertIn("outside the repository", out)

    def test_symlink_escape_refused(self):
        out = self.box.call("read_file", {"path": "link_out/secret.txt"})
        self.assertIn("refused:", out)
        self.assertNotIn("do not read", out)
        self.assertIn("refused:", self.box.call("list_files", {"path": "link_out"}))
        self.assertIn("refused:", self.box.call("grep", {"text": "read", "path": "link_out"}))
        self.assertIn("refused:", self.box.call("change_dir", {"path": "link_out"}))

    def test_revision_starting_with_dash_refused(self):
        out = self.box.call("git_show", {"commit": "--output=x"})
        self.assertIn("refused:", out)
        self.assertIn("may not start with '-'", out)
        self.assertIn("refused:", self.box.call("git_diff", {"from": "-p"}))
        self.assertIn("refused:", self.box.call("git_log", {"range": "HEAD..--all"}))
        self.assertIn("refused:", self.box.call("read_file", {"path": "src/app.py", "ref": "-O"}))
        self.assertIn("refused:", self.box.call("git_show", {"commit": "HEAD;rm"}))
        self.assertIn("not a known commit", self.box.call("git_show", {"commit": "nosuchbranch"}))
        self.assertFalse(os.path.exists(os.path.join(self.root, "x")))

    def test_output_option_as_path_stays_a_path(self):
        cwd_before = set(os.listdir(self.root))
        out = self.box.call("read_file", {"path": "--output=x"})
        self.assertIn("odd name", out)
        out = self.box.call("git_log", {"path": "--output=x"})
        self.assertIn("first commit", out)
        out = self.box.call("git_diff", {"from": "HEAD~1", "path": "--output=x"})
        self.assertIn("no differences", out)
        self.assertEqual(set(os.listdir(self.root)), cwd_before)
        self.assertFalse(os.path.exists(os.path.join(self.root, "x")))

    def test_search_text_that_looks_like_a_flag(self):
        out = self.box.call("grep", {"text": "--no-index"})
        self.assertIn("no matches", out)
        out = self.box.call("git_log", {"search": "--output=y"})
        self.assertIn("no commits found", out)
        self.assertFalse(os.path.exists(os.path.join(self.root, "y")))

    def test_git_dir_refused(self):
        self.assertIn("refused:", self.box.call("read_file", {"path": ".git/config"}))

    def test_unknown_tool_and_bad_args_never_raise(self):
        self.assertIn("refused: unknown tool", self.box.call("bash", {"cmd": "ls"}))
        self.assertIn("refused:", self.box.call("read_file", "not a dict"))
        self.assertIn("refused:", self.box.call("git_blame", {"path": "src/app.py", "start_line": "a",
                                                               "end_line": 2}))
        self.assertIn("refused:", self.box.call("submit_verdict", {}))

    def test_output_cut(self):
        self.cfg.tool_output_chars = 100
        out = self.box.call("read_file", {"path": "src/app.py"})
        self.assertIn("[output cut at 100 characters; narrow the request]", out)
        self.assertLess(len(out), 220)


class ToolBehaviourTests(ToolsTestBase):
    def test_grep_finds_text(self):
        out = self.box.call("grep", {"text": "SECRET_MARKER"})
        self.assertIn("src/app.py:33:SECRET_MARKER = 42", out)
        out = self.box.call("grep", {"text": "value_[0-9]+0$", "regex": True, "path": "src"})
        self.assertIn("src/app.py:10:", out)
        self.assertIn("src/app.py:30:", out)
        self.assertNotIn(self.base + ":", out)

    def test_grep_at_pr_ref(self):
        self.assertIn("no matches", self.box.call("grep", {"text": "feature"}))
        self.assertIn("src/feature.py:1:", self.box.call("grep", {"text": "feature", "ref": "pr/7"}))

    def test_read_file_line_numbers(self):
        out = self.box.call("read_file", {"path": "src/app.py", "start_line": 9, "end_line": 11})
        self.assertIn(" 9  line 9: value_9", out)
        self.assertIn("10  line 10: value_10", out)
        self.assertIn("11  line 11: value_11", out)
        self.assertNotIn("value_12", out)
        self.assertIn("lines 9-11 of 33", out)

    def test_read_file_at_old_revision(self):
        out = self.box.call("read_file", {"path": "src/app.py", "start_line": 33, "ref": "HEAD~1"})
        self.assertIn("past the end", out)

    def test_git_blame(self):
        short = self.base[:7]
        out = self.box.call("git_blame", {"path": "src/app.py", "start_line": 33, "end_line": 33})
        self.assertIn(short, out)
        self.assertIn("SECRET_MARKER", out)
        self.assertEqual(out.count("\n"), 2)

    def test_git_log_and_show(self):
        out = self.box.call("git_log", {"max_count": 5})
        self.assertIn("add marker", out)
        self.assertIn("first commit", out)
        self.assertIn("feature work", self.box.call("git_log", {"range": "main..pr/7"}))
        out = self.box.call("git_show", {"commit": "HEAD", "path": "src/app.py"})
        self.assertIn("+SECRET_MARKER = 42", out)
        self.assertIn("add marker", self.box.call("git_log", {"search": "SECRET_MARKER"}))

    def test_list_files_depth(self):
        out = self.box.call("list_files", {"depth": 1})
        self.assertIn("src/", out)
        self.assertNotIn("src/app.py", out)
        out = self.box.call("list_files", {"path": "src", "depth": 1})
        self.assertIn("src/app.py", out)
        self.assertIn("src/deep/", out)
        self.assertNotIn("src/deep/x.txt", out)

    def test_change_dir_confined(self):
        out = self.box.call("change_dir", {"path": "src"})
        self.assertTrue(out.startswith("cwd: src\n"), out)
        out = self.box.call("read_file", {"path": "app.py", "start_line": 1, "end_line": 1})
        self.assertTrue(out.startswith("cwd: src\n"))
        self.assertIn("line 1: value_1", out)
        self.assertIn("refused:", self.box.call("change_dir", {"path": "../.."}))
        self.assertIn("refused:", self.box.call("change_dir", {"path": "/tmp"}))
        self.assertTrue(self.box.call("git_log", {}).startswith("cwd: src\n"))
        self.assertIn("current directory is now .", self.box.call("change_dir", {"path": ".."}))

    def test_github_from_git(self):
        out = self.box.call("github", {"action": "get_pr_files", "number": 7})
        self.assertIn("src/feature.py", out)
        self.assertNotIn("app.py", out)
        self.assertIn("feature work", self.box.call("github", {"action": "get_pr_commits", "number": 7}))
        self.assertIn("+print('feature')", self.box.call("github", {"action": "get_pr_diff", "number": 7}))
        self.assertIn("refused:", self.box.call("github", {"action": "get_pr_diff", "number": 99}))
        self.assertIn("#7 'Feature' by dev", self.box.call("github", {"action": "list_open_prs"}))
        self.assertIn("Body text", self.box.call("github", {"action": "get_pr", "number": 7}))

    def test_github_get_issue_cached(self):
        hits = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append((self.path, self.headers.get("Authorization")))
                data = json.dumps({"title": "Login breaks", "state": "open", "user": {"login": "amy"},
                                   "body": "Steps to reproduce"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            self.cfg.github_api_url = f"http://127.0.0.1:{httpd.server_address[1]}"
            out = self.box.call("github", {"action": "get_issue", "number": 5})
            self.assertIn("Login breaks", out)
            self.assertIn("Steps to reproduce", out)
            self.box.call("github", {"action": "get_issue", "number": 5})
            self.assertEqual(hits, [("/repos/owner/repo/issues/5", None)])
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_text_mode_help_lists_tools(self):
        text = self.box.text_mode_help()
        for name in ("git_log", "read_file", "github", "submit_verdict"):
            self.assertIn(f"- {name}:", text)
        self.assertNotIn("- gh:", text)


class GhTests(ToolsTestBase):
    def test_gh_absent_when_not_allowed(self):
        names = [s["function"]["name"] for s in self.box.specs()]
        self.assertNotIn("gh", names)
        self.assertEqual(names[-1], "submit_verdict")
        self.assertIn("refused: unknown tool", self.box.call("gh", {"args": ["pr", "list"]}))

    def test_gh_needs_login_and_slug(self):
        orig = tools.ToolBox._gh_logged_in
        try:
            tools.ToolBox._gh_logged_in = lambda self: False
            box = tools.ToolBox(self.cfg, self.reporter, self.facts, allow_gh=True)
            self.assertNotIn("gh", [s["function"]["name"] for s in box.specs()])
            tools.ToolBox._gh_logged_in = lambda self: True
            box = tools.ToolBox(self.cfg, self.reporter, self.facts, allow_gh=True)
            self.assertIn("gh", [s["function"]["name"] for s in box.specs()])
            self.facts.slug = None
            box = tools.ToolBox(self.cfg, self.reporter, self.facts, allow_gh=True)
            self.assertNotIn("gh", [s["function"]["name"] for s in box.specs()])
        finally:
            tools.ToolBox._gh_logged_in = orig

    def refused(self, args):
        with self.assertRaises(tools.Refused):
            self.box.gh_argv(args)

    def test_gh_allowed_commands_pinned_to_repo(self):
        self.assertEqual(self.box.gh_argv(["pr", "view", "44", "--json", "title"]),
                         ["gh", "pr", "view", "44", "--json", "title", "--repo", "owner/repo"])
        self.assertEqual(self.box.gh_argv(["issue", "list", "--repo", "owner/repo"]),
                         ["gh", "issue", "list", "--repo", "owner/repo"])
        self.assertEqual(self.box.gh_argv(["search", "prs", "login"]),
                         ["gh", "search", "prs", "login", "repo:owner/repo"])
        self.assertEqual(self.box.gh_argv(["repo", "view"]), ["gh", "repo", "view", "owner/repo"])
        self.assertEqual(self.box.gh_argv(["api", "repos/owner/repo/pulls/1/comments"]),
                         ["gh", "api", "repos/owner/repo/pulls/1/comments"])
        self.assertEqual(self.box.gh_argv(["api", "-X", "GET", "repos/owner/repo/issues"]),
                         ["gh", "api", "-X", "GET", "repos/owner/repo/issues"])

    def test_gh_refusals(self):
        self.refused(["pr", "merge", "44"])
        self.refused(["pr", "comment", "44", "--body", "hi"])
        self.refused(["pr", "checkout", "44"])
        self.refused(["issue", "create"])
        self.refused(["auth", "token"])
        self.refused(["secret", "list"])
        self.refused(["api", "-X", "POST", "repos/owner/repo/issues"])
        self.refused(["api", "--method=DELETE", "repos/owner/repo/issues/1"])
        self.refused(["api", "-XPATCH", "repos/owner/repo/issues/1"])
        self.refused(["api", "repos/owner/repo/issues", "-f", "title=x"])
        self.refused(["api", "repos/owner/repo/issues", "--raw-field", "title=x"])
        self.refused(["api", "repos/owner/repo/issues", "--input", "file.json"])
        self.refused(["api", "-Ftitle=x", "repos/owner/repo/issues"])
        self.refused(["api", "graphql", "-f", "query=x"])
        self.refused(["api", "graphql"])
        self.refused(["api", "repos/other/repo/issues"])
        self.refused(["api", "repos/owner/repo/../../other/repo/issues"])
        self.refused(["api", "user"])
        self.refused(["pr", "list", "--repo", "other/repo"])
        self.refused(["pr", "list", "-R", "other/repo"])
        self.refused(["pr", "list", "--repo=other/repo"])
        self.refused(["pr", "view", "44", "--web"])
        self.refused(["repo", "view", "other/repo"])
        self.refused(["search", "issues", "repo:other/repo bug"])
        self.refused(["pr", "view", "https://github.com/other/repo/pull/1"])
        self.refused([])
        self.refused("pr list")

    def test_gh_call_refusal_is_text(self):
        self.box.gh_enabled = True
        out = self.box.call("gh", {"args": ["pr", "merge", "1"]})
        self.assertTrue(out.startswith("cwd: .\nrefused:"), out)
        self.assertIn("not allowed", out)


if __name__ == "__main__":
    unittest.main()
