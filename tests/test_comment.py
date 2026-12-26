import http.server
import io
import json
import os
import threading
import unittest

from tests.gitrepo import GitRepo

import comment  # noqa: E402
import config  # noqa: E402
import gitfacts  # noqa: E402
from report import Reporter  # noqa: E402

APP = "def a():\n    return 1\n\n\n"
FEATURE = "def export(rows):\n    write_csv(rows)\n    return len(rows)\n"


class FakeGitHub:
    """Issue comments of one PR, in memory. Records (method, path, headers, body) of every request."""

    def __init__(self, fail_writes=False):
        self.comments = [{"id": 7, "body": "LGTM"}]
        self.requests = []
        self.fail_writes = fail_writes
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _answer(self, code, data):
                raw = json.dumps(data).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _record(self):
                size = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(size)) if size else None
                owner.requests.append((self.command, self.path, dict(self.headers), body))
                return body

            def do_GET(self):
                self._record()
                if self.path == "/repos/o/r/issues/45/comments?per_page=100":
                    return self._answer(200, owner.comments)
                self._answer(404, {"message": "Not Found"})

            def do_POST(self):
                body = self._record()
                if owner.fail_writes:
                    return self._answer(500, {"message": "boom"})
                if self.path != "/repos/o/r/issues/45/comments":
                    return self._answer(404, {})
                new = {"id": 100 + len(owner.comments), "body": body["body"]}
                owner.comments.append(new)
                self._answer(201, new)

            def do_PATCH(self):
                body = self._record()
                for c in owner.comments:
                    if self.path == f"/repos/o/r/issues/comments/{c['id']}":
                        c["body"] = body["body"]
                        return self._answer(200, c)
                self._answer(404, {})

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def writes(self):
        return [r for r in self.requests if r[0] != "GET"]


class CommentTest(unittest.TestCase):
    def setUp(self):
        self.repo = GitRepo()
        self.old_cwd = os.getcwd()
        os.chdir(self.repo.path)
        self.repo.commit("init", {"src/app.py": APP})
        self.feat = self.repo.commit("feat: add export (PLAY-4)", {"src/app.py": APP + FEATURE})
        self.gh = FakeGitHub()

    def tearDown(self):
        self.gh.close()
        os.chdir(self.old_cwd)
        self.repo.cleanup()

    def facts(self, cfg, files):
        base = self.repo.rev("main")
        self.repo.git("checkout", "-q", "-B", "p", base)
        p = self.repo.commit("PLAY-9: tidy", files)
        self.repo.checkout("main")
        head = self.repo.merge_commit(base, p)
        return gitfacts.Facts(cfg=cfg, root=self.repo.path, slug="o/r", base=base, head=head, pr_head=p,
                              merge_base=base, this_pr=gitfacts.PullRequest(number=45, title="PLAY-9: tidy"),
                              others=[], pr_list_available=False, in_checks=True)

    def run_check(self, cfg, files):
        out = io.StringIO()
        reporter = Reporter("comment", out=out)
        comment.run(self.facts(cfg, files), reporter, None, cfg)
        return reporter, reporter.finish(), out.getvalue()

    def cfg(self, token="t0k"):
        return config.Config(github_token=token, github_api_url=self.gh.url)

    def test_creates_then_updates_the_marked_comment(self):
        cfg = self.cfg()
        reporter, code, out = self.run_check(cfg, {"src/app.py": APP})            # deletes the feature
        self.assertEqual(code, 0)
        self.assertEqual([(m, p) for m, p, _, _ in self.gh.writes()], [("POST", "/repos/o/r/issues/45/comments")])
        method, _, headers, body = self.gh.writes()[0]
        self.assertEqual(headers.get("Authorization"), "Bearer t0k")
        self.assertEqual(headers.get("User-Agent"), "master-crosscheck")
        text = body["body"]
        self.assertTrue(text.startswith(comment.MARKER))
        self.assertIn("`PLAY-9` found in the PR title", text)
        self.assertIn(f"This removes the feature added in PLAY-4 (commit {self.feat[:7]}). Was that meant?", text)
        self.assertIn("Comment posted", out)

        reporter, code, out = self.run_check(cfg, {"src/app.py": APP + "x = 1\n"})   # a new push
        self.assertEqual(code, 0)
        writes = self.gh.writes()
        self.assertEqual(len(writes), 2)
        self.assertEqual((writes[1][0], writes[1][1]), ("PATCH", "/repos/o/r/issues/comments/101"))
        self.assertEqual(len(self.gh.comments), 2)          # the other comment is untouched, no second marker
        self.assertEqual(self.gh.comments[0]["body"], "LGTM")
        self.assertIn("Comment updated", out)

    def test_no_token_is_a_notice(self):
        reporter, code, out = self.run_check(self.cfg(token=""), {"src/app.py": APP})
        self.assertEqual(code, 0)
        self.assertEqual([a.level for a in reporter.annotations], ["notice"])
        self.assertIn("no GitHub token", reporter.annotations[0].message)
        self.assertEqual(self.gh.requests, [])

    def test_github_failure_only_warns(self):
        self.gh.fail_writes = True
        reporter, code, out = self.run_check(self.cfg(), {"src/app.py": APP})
        self.assertEqual(code, 0)
        self.assertEqual([a.level for a in reporter.annotations], ["warning"])
        self.assertIn("HTTP 500", reporter.annotations[0].message)
        self.assertLessEqual(len(self.gh.writes()), 3)


if __name__ == "__main__":
    unittest.main()
