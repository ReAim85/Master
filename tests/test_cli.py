"""The `master` command: setup, install and check, against a local bare origin and a local fake GitHub API."""

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from tests.gitrepo import GitRepo

MASTER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "master")
KEY = "AIza-test-secret-key-123"


def load_cli():
    loader = importlib.machinery.SourceFileLoader("master_cli", MASTER)
    spec = importlib.util.spec_from_loader("master_cli", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


cli = load_cli()


class FakeGitHub(BaseHTTPRequestHandler):
    """GET /repos/o/r/pulls/<n> and the open list from `pulls`; POST (the LLM) answers 401."""
    pulls: dict = {}
    auth_seen: list = []

    def log_message(self, *args):
        pass

    def _send(self, code, data):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/repos/o/r/pulls":
            return self._send(200, list(self.pulls.values()))
        number = path.rsplit("/", 1)[-1]
        if path.startswith("/repos/o/r/pulls/") and number.isdigit() and int(number) in self.pulls:
            return self._send(200, self.pulls[int(number)])
        self._send(404, {"message": "Not Found"})

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.auth_seen.append(self.headers.get("Authorization", ""))
        self._send(401, {"error": "bad key"})


class SetupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="master-cli-")
        self.path = os.path.join(self.tmp, "conf", "config.json")
        self.env = mock.patch.dict(os.environ, {"MASTER_CONFIG": self.path, "HOME": self.tmp})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def call(self, args, key=KEY, model=""):
        out = io.StringIO()
        with mock.patch.object(cli.getpass, "getpass", return_value=key), \
                mock.patch("builtins.input", return_value=model), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.main(args)
        return code, out.getvalue()

    def test_setup_saves_key_with_mode_600_and_never_echoes_it(self):
        code, out = self.call(["setup"])
        self.assertEqual(code, 0)
        self.assertIn("Saved. Run `master check <PR number>` inside a repo.", out)
        self.assertNotIn(KEY, out)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(self.path)).st_mode), 0o700)
        with open(self.path) as f:
            self.assertEqual(json.load(f), {"llm_api_key": KEY, "llm_model": "gemini-3.6-flash",
                                            "llm_base_url": cli.DEFAULT_BASE_URL})

        code, out = self.call(["setup"], key="second-key", model="gemini-other")
        self.assertEqual(code, 0)
        with open(self.path) as f:
            saved = json.load(f)
        self.assertEqual((saved["llm_api_key"], saved["llm_model"]), ("second-key", "gemini-other"))
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_show_never_prints_the_key(self):
        code, out = self.call(["setup", "--show"])
        self.assertIn("not set", out)
        self.call(["setup"])
        code, out = self.call(["setup", "--show"])
        self.assertEqual(code, 0)
        self.assertIn(self.path, out)
        self.assertIn("Gemini key: saved", out)
        self.assertNotIn(KEY, out)

    def test_empty_key_saves_nothing(self):
        code, out = self.call(["setup"], key="")
        self.assertEqual(code, 1)
        self.assertFalse(os.path.exists(self.path))

    def test_install_links_into_local_bin_and_refuses_a_stranger(self):
        with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):
            code, out = self.call(["install"])
            link = os.path.join(self.tmp, ".local", "bin", "master")
            self.assertEqual(code, 0)
            self.assertEqual(os.path.realpath(link), os.path.realpath(MASTER))
            self.assertIn('export PATH="$HOME/.local/bin:$PATH"', out)
            self.assertEqual(self.call(["install"])[0], 0)
            os.unlink(link)
            with open(link, "w") as f:
                f.write("other")
            code, out = self.call(["install"])
            self.assertEqual(code, 1)
            self.assertIn("already exists and is not this Master", out)


class OutputTest(unittest.TestCase):
    def test_parse_and_render(self):
        out = "\n".join([
            "[ticket] progress",
            "::error file=src/a.js::not counted: not part of the block before the summary",
            "[ticket] more progress",
            "::error file=server/x%2Cy.js,line=42::Missing%0Asecond line 100%25",
            "::warning::Heads-up",
            "::notice::Some notice",
            "::sandbox-summary::",
            "### Master · ticket", "", "**Ticket PLAY-4 is not done**", "",
            "::end-sandbox-summary::",
        ])
        result = cli.parse_output(out)
        self.assertEqual(result["verdict"], "Ticket PLAY-4 is not done")
        self.assertEqual([a["level"] for a in result["annotations"]], ["error", "warning", "notice"])
        self.assertEqual(result["annotations"][0]["file"], "server/x,y.js")
        self.assertEqual(result["annotations"][0]["message"], "Missing\nsecond line 100%")
        text = cli.render("Ticket", result)
        self.assertTrue(text.startswith("FAIL  Ticket       Ticket PLAY-4 is not done"), text)
        self.assertIn("      server/x,y.js:42  Missing\n        second line 100%", text)
        self.assertNotIn("Some notice", text)   # notices only when nothing else is said
        self.assertEqual(cli.total_line([result]), "1 problem, 1 warning")

    def test_check_env_keeps_secrets_where_they_belong(self):
        user = {"PATH": "/bin", "LLM_MODEL": "x", "LLM_API_KEY": "old", "CHAINGUARD_BASE_REVISION": "abc",
                "PR_HEAD": "abc", "BASE_REVISION": "abc", "GEMINI_API_KEY": "g", "TICKET_SOURCE": "jira"}
        with mock.patch.dict(os.environ, user, clear=True):
            env = cli.check_env("/nowhere", "b" * 40, 3, "T", "B", "o/r", "", "", {})
            self.assertNotIn("LLM_MODEL", env)
            self.assertNotIn("LLM_API_KEY", env)
            self.assertNotIn("GEMINI_API_KEY", env)
            self.assertNotIn("CHAINGUARD_BASE_REVISION", env)
            self.assertNotIn("PR_HEAD", env)
            self.assertEqual((env["BASE_REVISION"], env["PR_NUMBER"], env["GITHUB_REPO"]), ("b" * 40, "3", "o/r"))
            self.assertEqual(env["TICKET_SOURCE"], "jira")
            env = cli.check_env("/nowhere", "b" * 40, None, "T", "B", "", "", KEY, {"llm_model": "m"})
            self.assertEqual((env["LLM_API_KEY"], env["LLM_MODEL"]), (KEY, "m"))
            self.assertEqual(env["LLM_BASE_URL"], cli.DEFAULT_BASE_URL)


class CheckTest(unittest.TestCase):
    def setUp(self):
        self.repo = GitRepo()
        self.repo.commit("init", {"src/app.py": "x = 1\n", "tickets/PLAY-4.md": "# Export\n"})
        self.repo.branch("feature")
        self.pr = self.repo.commit("PLAY-4: change x", {"src/app.py": "x = 2\n"})
        self.repo.checkout("main")

        FakeGitHub.auth_seen = []
        FakeGitHub.pulls = {1: {"number": 1, "title": "PLAY-4: change x", "body": "Changes x.", "draft": False,
                                "state": "open", "base": {"ref": "main"},
                                "head": {"sha": self.pr, "ref": "feature"}, "user": {"login": "dev"}}}
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeGitHub)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.config = os.path.join(self.repo.tmp, "config.json")
        # Nothing from the developer's shell: no tokens, no LLM settings, no gh login (HOME is a temp folder).
        self.env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": self.repo.tmp, "LANG": "C.UTF-8",
                    "MASTER_CONFIG": self.config, "MASTER_CACHE_DIR": os.path.join(self.repo.tmp, "cache"),
                    "GITHUB_API_URL": self.url, "GITHUB_REPO": "o/r"}

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.repo.cleanup()

    def master(self, *args, cwd=None, env=None):
        return subprocess.run([sys.executable, MASTER, *args], cwd=cwd or self.repo.path,
                              env=dict(self.env, **(env or {})), capture_output=True, text=True, timeout=300)

    def assert_cleaned_up(self):
        worktrees = self.repo.git("worktree", "list", "--porcelain")
        self.assertEqual(worktrees.count("worktree "), 1, worktrees)
        self.assertEqual(self.repo.git("for-each-ref", "refs/master/"), "")

    def test_check_pr(self):
        self.repo.make_origin({1: self.pr})
        proc = self.master("check", "1")
        out = proc.stdout
        self.assertEqual(proc.returncode, 0, out + proc.stderr)
        lines = out.splitlines()
        self.assertEqual(lines[0], 'Master · PR #1 "PLAY-4: change x" · o/r')
        self.assertEqual(lines[1], "AI checks are off: run `master setup` to add your Gemini key.")
        self.assertTrue(any(line.startswith("PASS  Cross-PR     ") for line in lines), out)
        self.assertIn("PASS  Regression   No removed fixes or features found", lines)
        self.assertIn("PASS  Ticket       skipped: no LLM configured", lines)
        self.assertIn("      Ticket check skipped: no LLM configured (ticket PLAY-4 found)", lines)
        self.assertEqual(lines[-1], "All clear")
        self.assertNotIn("::", out)
        self.assert_cleaned_up()
        self.assertTrue(self.repo.git("for-each-ref", "refs/pr/1"))   # main.py's cache is left alone

    def test_saved_key_reaches_the_llm_and_is_never_printed(self):
        self.repo.make_origin({1: self.pr})
        with open(self.config, "w") as f:
            json.dump({"llm_api_key": KEY, "llm_model": "m", "llm_base_url": self.url + "/v1"}, f)
        proc = self.master("check", "1")
        self.assertNotIn(KEY, proc.stdout + proc.stderr)
        self.assertNotIn("AI checks are off", proc.stdout)
        self.assertIn(f"Bearer {KEY}", FakeGitHub.auth_seen)
        self.assert_cleaned_up()

    def test_conflict_with_base(self):
        self.repo.commit("main moves on", {"src/app.py": "x = 3\n"})
        self.repo.make_origin({1: self.pr})
        proc = self.master("check", "1")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("PR #1 conflicts with main: Git can't merge it, so there's nothing to check until the "
                      "conflict is fixed.", proc.stdout)
        self.assertIn("  src/app.py", proc.stdout)
        self.assert_cleaned_up()

    def test_check_current_branch(self):
        self.repo.make_origin({1: self.pr})
        self.repo.checkout("feature")
        proc = self.master("check")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        lines = proc.stdout.splitlines()
        self.assertEqual(lines[0], "Master · branch feature (not a PR yet)")
        self.assertIn('Using your last commit message as the PR title: "PLAY-4: change x"', proc.stdout)
        self.assertIn("PASS  Regression   No removed fixes or features found", lines)
        self.assert_cleaned_up()

    def test_failing_check_exits_1(self):
        self.repo.make_origin({1: self.pr})
        self.repo.checkout("feature")
        proc = self.master("check", env={"PR_TITLE": "no ticket key here", "NO_TICKET_KEY_MODE": "fail"})
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("FAIL  Ticket", proc.stdout)
        self.assertEqual(proc.stdout.splitlines()[-1], "1 problem")
        self.assertNotIn("Using your last commit message", proc.stdout)
        self.assert_cleaned_up()

    def test_raw_passes_main_output_through(self):
        self.repo.make_origin({1: self.pr})
        proc = self.master("check", "1", "--raw")
        self.assertEqual(proc.returncode, 0)
        for check in ("cross-pr", "regression", "ticket"):
            self.assertIn(f"### Master · {check}", proc.stdout)
        self.assertIn("::notice::Ticket check skipped", proc.stdout)
        self.assertNotIn("All clear", proc.stdout)
        self.assert_cleaned_up()

    def test_pr_not_found(self):
        self.repo.make_origin({1: self.pr})
        proc = self.master("check", "99")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("PR #99 wasn't found in o/r", proc.stderr)
        self.assert_cleaned_up()

    def test_not_in_a_git_repo(self):
        folder = tempfile.mkdtemp(prefix="master-nogit-")
        try:
            proc = self.master("check", "1", cwd=folder, env={"GIT_CEILING_DIRECTORIES": os.path.dirname(folder)})
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("This folder isn't inside a git repository", proc.stderr)


if __name__ == "__main__":
    unittest.main()
