import http.server
import io
import json
import os
import shutil
import tempfile
import threading
import unittest

from tests.gitrepo import GitRepo

import config  # noqa: E402  (tools/crosscheck is on sys.path via tests.gitrepo)
import gitfacts  # noqa: E402
from report import Reporter  # noqa: E402


class FakeGitHub:
    """A local http.server answering /repos/.../pulls from a script of (status, headers, body) answers."""

    def __init__(self):
        self.answers: list[tuple[int, dict, str]] = []
        self.requests: list[tuple[str, dict]] = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.requests.append((self.path, dict(self.headers)))
                status, headers, body = outer.answers.pop(0) if outer.answers else (500, {}, "no answer")
                data = body.encode()
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def pull(number, sha, title="", draft=False, base="main", ref="feature"):
    return {"number": number, "title": title, "body": None, "draft": draft, "base": {"ref": base},
            "head": {"sha": sha, "ref": ref}, "user": {"login": "dev"}, "labels": [{"name": "x"}],
            "html_url": f"https://github.com/o/r/pull/{number}"}


class GitTestCase(unittest.TestCase):
    def setUp(self):
        self.repo = GitRepo()
        self.old_cwd = os.getcwd()
        os.chdir(self.repo.path)
        gitfacts._PR_CACHE.clear()
        self.cache = tempfile.mkdtemp(prefix="master-cache-")
        self.old_env = {k: os.environ.get(k) for k in ("NO_PROXY", "no_proxy", "CHAINGUARD_BASE_REVISION")}
        os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
        os.environ.pop("CHAINGUARD_BASE_REVISION", None)
        self.out = io.StringIO()
        self.reporter = Reporter("test", out=self.out)

    def tearDown(self):
        os.chdir(self.old_cwd)
        self.repo.cleanup()
        for k, v in self.old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        gitfacts._PR_CACHE.clear()
        shutil.rmtree(self.cache, ignore_errors=True)

    def cfg(self, **kw):
        kw.setdefault("github_repo", "o/r")
        kw.setdefault("cache_dir", self.cache)
        kw.setdefault("github_api_url", "http://127.0.0.1:9")
        return config.Config(**kw)

    def warnings(self):
        return [a.message for a in self.reporter.annotations if a.level == "warning"]


class TestMergeTree(GitTestCase):
    def setUp(self):
        super().setUp()
        self.base = self.repo.commit("base", {"a.txt": "one\ntwo\nthree\n", "b.txt": "b\n"})

    def test_clean(self):
        self.repo.branch("x")
        x = self.repo.commit("x", {"a.txt": "ONE\ntwo\nthree\n"})
        self.repo.checkout("main")
        y = self.repo.commit("y", {"b.txt": "B\n"})
        result = gitfacts.merge_tree(x, y)
        self.assertTrue(result.clean)
        self.assertEqual(result.conflict_files, [])
        self.assertEqual(self.repo.git("cat-file", "-p", f"{result.tree}:a.txt"), "ONE\ntwo\nthree\n")
        self.assertEqual(self.repo.git("cat-file", "-p", f"{result.tree}:b.txt"), "B\n")

    def test_conflict(self):
        self.repo.branch("x")
        x = self.repo.commit("x", {"a.txt": "one\nTWO-x\nthree\n"})
        self.repo.checkout("main")
        y = self.repo.commit("y", {"a.txt": "one\nTWO-y\nthree\n"})
        result = gitfacts.merge_tree(x, y)
        self.assertFalse(result.clean)
        self.assertEqual(result.conflict_files, ["a.txt"])
        self.assertRegex(result.tree, r"^[0-9a-f]{40}$")
        self.assertIn("<<<<<<<", self.repo.git("cat-file", "-p", f"{result.tree}:a.txt"))

    def test_bad_revision_raises(self):
        with self.assertRaises(gitfacts.GitError):
            gitfacts.merge_tree(self.base, "no-such-ref")

    def test_commit_tree_ancestry(self):
        self.repo.branch("x")
        x = self.repo.commit("x", {"a.txt": "ONE\ntwo\nthree\n"})
        result = gitfacts.merge_tree(self.base, x)
        c = gitfacts.commit_tree(result.tree, [self.base, x])
        self.assertTrue(gitfacts.is_ancestor(x, c))
        self.assertTrue(gitfacts.is_ancestor(self.base, c))
        self.assertFalse(gitfacts.is_ancestor(c, x))
        self.assertEqual(gitfacts.merge_base(self.base, x), self.base)


class TestDiffHunks(GitTestCase):
    def test_add_remove_new_deleted(self):
        a = self.repo.commit("a", {"m.txt": "1\n2\n3\n4\n5\n", "gone.txt": "x\ny\n", "pkg.lock": "v1\n"})
        b = self.repo.commit("b", {"m.txt": "1\nTWO\n3\n5\nsix\n", "gone.txt": None, "new.txt": "n1\nn2\n",
                                   "pkg.lock": "v2\n"})
        hunks = gitfacts.diff_hunks(a, b, exclude=["*.lock"])
        by = {}
        for h in hunks:
            by.setdefault(h.path or h.old_path, []).append(h)
        self.assertNotIn("pkg.lock", by)
        m = by["m.txt"]
        self.assertEqual([(h.old_start, h.old_count, h.new_start, h.new_count) for h in m],
                         [(2, 1, 2, 1), (4, 1, 3, 0), (5, 0, 5, 1)])
        self.assertEqual((m[0].removed, m[0].added), (["2"], ["TWO"]))
        self.assertEqual((m[1].removed, m[1].added), (["4"], []))
        self.assertEqual((m[2].removed, m[2].added), ([], ["six"]))
        new = by["new.txt"][0]
        self.assertEqual((new.path, new.old_path, new.new_start, new.new_count, new.added), ("new.txt", "", 1, 2, ["n1", "n2"]))
        gone = by["gone.txt"][0]
        self.assertEqual((gone.path, gone.old_path, gone.old_start, gone.old_count, gone.removed),
                         ("", "gone.txt", 1, 2, ["x", "y"]))
        self.assertEqual(len(gitfacts.diff_hunks(a, b)), 6)
        self.assertEqual(len(gitfacts.diff_hunks(a, b, paths=["m.txt"])), 3)

    def test_no_newline_binary_and_dash_lines(self):
        with open(os.path.join(self.repo.path, "bin.dat"), "wb") as f:
            f.write(b"\x00\x01\x02")
        a = self.repo.commit("a", {"t.txt": "keep\n-- a/x\nend"})
        with open(os.path.join(self.repo.path, "bin.dat"), "wb") as f:
            f.write(b"\x00\x03\x04")
        b = self.repo.commit("b", {"t.txt": "keep\n++ b/y\nend\n"})
        hunks = gitfacts.diff_hunks(a, b)
        self.assertEqual([h.path for h in hunks], ["t.txt"])
        self.assertEqual(hunks[0].removed, ["-- a/x", "end"])
        self.assertEqual(hunks[0].added, ["++ b/y", "end"])

    def test_changed_files_and_diff_text(self):
        a = self.repo.commit("a", {"x.py": "a\n", "y.lock": "1\n"})
        b = self.repo.commit("b", {"x.py": "b\n", "y.lock": "2\n", "z.py": "z" * 500 + "\n"})
        self.assertEqual(gitfacts.changed_files(a, b), ["x.py", "y.lock", "z.py"])
        text, skipped = gitfacts.diff_text(a, b, ["*.lock"], 300)
        self.assertIn("+b", text)
        self.assertNotIn("y.lock", text)
        self.assertEqual(skipped, ["y.lock", "z.py"])


class TestOpenPrs(GitTestCase):
    def setUp(self):
        super().setUp()
        self.gh = FakeGitHub()

    def tearDown(self):
        self.gh.close()
        super().tearDown()

    def test_canned_list_and_cache(self):
        self.gh.answers.append((200, {}, json.dumps([pull(7, "a" * 40, "PROJ-1: thing", draft=True)])))
        cfg = self.cfg(github_api_url=self.gh.url, github_token="tok")
        prs = gitfacts.open_prs(cfg, self.reporter)
        self.assertEqual(len(prs), 1)
        pr = prs[0]
        self.assertEqual((pr.number, pr.title, pr.body, pr.draft, pr.base_ref, pr.head_sha, pr.head_ref, pr.author,
                          pr.labels, pr.ref), (7, "PROJ-1: thing", "", True, "main", "a" * 40, "feature", "dev", ["x"],
                                               "refs/pr/7"))
        path, headers = self.gh.requests[0]
        self.assertEqual(path, "/repos/o/r/pulls?state=open&per_page=50")
        self.assertEqual(headers["Accept"], "application/vnd.github+json")
        self.assertEqual(headers["User-Agent"], "master-crosscheck")
        self.assertEqual(headers["Authorization"], "Bearer tok")
        # Same run: memory. New run: the file cache. Neither calls the API again.
        self.assertIs(gitfacts.open_prs(cfg, self.reporter), prs)
        gitfacts._PR_CACHE.clear()
        self.assertEqual(gitfacts.open_prs(cfg, self.reporter)[0].number, 7)
        self.assertEqual(len(self.gh.requests), 1)

    def test_no_token_no_auth_header(self):
        self.gh.answers.append((200, {}, "[]"))
        self.assertEqual(gitfacts.open_prs(self.cfg(github_api_url=self.gh.url), self.reporter), [])
        self.assertNotIn("Authorization", self.gh.requests[0][1])

    def test_429_then_200(self):
        self.gh.answers += [(429, {"Retry-After": "0"}, "slow down"), (200, {}, json.dumps([pull(3, "b" * 40)]))]
        prs = gitfacts.open_prs(self.cfg(github_api_url=self.gh.url), self.reporter)
        self.assertEqual([p.number for p in prs], [3])
        self.assertEqual(len(self.gh.requests), 2)
        self.assertEqual(self.warnings(), [])

    def test_rate_limited_twice(self):
        self.gh.answers += [(403, {"Retry-After": "0"}, "no"), (403, {"Retry-After": "0"}, "no")]
        self.assertIsNone(gitfacts.open_prs(self.cfg(github_api_url=self.gh.url), self.reporter))
        self.assertEqual(len(self.gh.requests), 2)
        self.assertEqual(self.warnings(), [])  # logged only; the cross-PR check warns
        self.assertIn("403", gitfacts.PR_LIST_PROBLEM)

    def test_failure_returns_none(self):
        self.gh.answers.append((500, {}, "boom"))
        cfg = self.cfg(github_api_url=self.gh.url)
        self.assertIsNone(gitfacts.open_prs(cfg, self.reporter))
        self.assertIsNone(gitfacts.open_prs(cfg, self.reporter))  # remembered: no second call
        self.assertEqual(len(self.gh.requests), 1)
        self.assertEqual(self.warnings(), [])
        self.assertTrue(gitfacts.PR_LIST_PROBLEM)

    def test_unreachable_and_bad_json(self):
        self.assertIsNone(gitfacts.open_prs(self.cfg(github_api_url="http://127.0.0.1:1"), self.reporter))
        gitfacts._PR_CACHE.clear()
        self.gh.answers.append((200, {}, "{not json"))
        self.assertIsNone(gitfacts.open_prs(self.cfg(github_api_url=self.gh.url), self.reporter))
        self.assertEqual(self.warnings(), [])  # logged only; the cross-PR check warns
        self.assertTrue(gitfacts.PR_LIST_PROBLEM)


class TestRepoSlugAndFetch(GitTestCase):
    def test_slug(self):
        self.assertEqual(gitfacts.repo_slug(self.cfg(github_repo="a/b")), "a/b")
        self.assertIsNone(gitfacts.repo_slug(self.cfg(github_repo="")))
        self.repo.git("remote", "add", "origin", "/some/local/path")
        self.assertIsNone(gitfacts.repo_slug(self.cfg(github_repo="")))
        for url in ("https://github.com/own/rep.git", "git@github.com:own/rep.git", "ssh://git@github.com/own/rep"):
            self.repo.git("remote", "set-url", "origin", url)
            self.assertEqual(gitfacts.repo_slug(self.cfg(github_repo="")), "own/rep", url)

    def test_fetch_pr_refs(self):
        self.repo.commit("base", {"a": "1\n"})
        self.assertFalse(gitfacts.fetch_pr_refs(self.reporter))
        self.assertIn("no 'origin' remote", self.out.getvalue())
        self.repo.branch("x")
        x = self.repo.commit("x", {"a": "2\n"})
        self.repo.checkout("main")
        self.repo.make_origin({5: x})
        self.assertTrue(gitfacts.fetch_pr_refs(self.reporter))
        self.assertEqual(gitfacts.rev("refs/pr/5"), x)


class TestGather(GitTestCase):
    def setUp(self):
        super().setUp()
        self.gh = FakeGitHub()
        r = self.repo
        self.base = r.commit("base", {"app.py": "def a():\n    return 1\n", "other.py": "x = 1\n"})
        r.branch("p")
        self.p = r.commit("p", {"app.py": "def a():\n    return 2\n"})
        r.checkout("main")
        r.branch("q")
        self.q = r.commit("q", {"other.py": "x = 2\n"})
        r.checkout("main")
        r.branch("d")
        self.d = r.commit("draft", {"other.py": "x = 3\n"})
        r.checkout("main")
        r.branch("rel")
        self.rel = r.commit("release", {"other.py": "x = 4\n"})
        r.checkout("main")
        r.make_origin({10: self.p, 11: self.q, 12: self.d, 13: self.rel})
        self.gh.answers.append((200, {}, json.dumps([
            pull(13, self.rel, base="release"), pull(12, self.d, draft=True), pull(11, self.q, "PROJ-2: q"),
            pull(10, self.p, "PROJ-1: p"), pull(9, "f" * 40)])))

    def tearDown(self):
        self.gh.close()
        super().tearDown()

    def check(self, facts):
        self.assertEqual(facts.base, self.base)
        self.assertEqual(facts.pr_head, self.p)
        self.assertEqual(facts.merge_base, self.base)
        self.assertEqual(facts.this_pr.number, 10)
        self.assertEqual([p.number for p in facts.others], [11])  # not 13 (other base), 12 (draft), 9 (missing)
        self.assertTrue(facts.pr_list_available)
        self.assertFalse(facts.in_checks)
        self.assertEqual(facts.slug, "o/r")
        self.assertEqual(os.path.realpath(facts.root), os.path.realpath(self.repo.path))

    def test_two_parent_head(self):
        head = self.repo.merge_commit(self.base, self.p)
        facts = gitfacts.gather(self.cfg(github_api_url=self.gh.url, base_revision=self.base), self.reporter)
        self.assertEqual(facts.head, head)
        self.check(facts)

    def test_tree_match_fallback(self):
        tree = gitfacts.merge_tree(self.base, self.p).tree
        head = gitfacts.commit_tree(tree, [self.base], "squashed")
        self.repo.checkout(head)
        facts = gitfacts.gather(self.cfg(github_api_url=self.gh.url), self.reporter)  # base from origin/HEAD
        self.assertEqual(facts.head, head)
        self.check(facts)

    def test_no_pr_list(self):
        self.repo.checkout(self.p)
        facts = gitfacts.gather(self.cfg(github_api_url="http://127.0.0.1:1"), self.reporter)
        self.assertFalse(facts.pr_list_available)
        self.assertEqual(facts.others, [])
        self.assertIsNone(facts.this_pr)
        self.assertEqual(facts.pr_head, self.p)
        self.assertEqual(facts.base, self.base)

    def test_overrides_and_cap(self):
        self.repo.checkout(self.p)
        cfg = self.cfg(github_api_url=self.gh.url, pr_number=10, skip_drafts=False, max_open_prs=1,
                       pr_head=self.p, base_revision="main")
        facts = gitfacts.gather(cfg, self.reporter)
        self.assertEqual(facts.this_pr.title, "PROJ-1: p")
        self.assertEqual([p.number for p in facts.others], [12])
        os.environ["CHAINGUARD_BASE_REVISION"] = self.base
        self.assertTrue(gitfacts.gather(cfg, self.reporter).in_checks)


if __name__ == "__main__":
    unittest.main()
