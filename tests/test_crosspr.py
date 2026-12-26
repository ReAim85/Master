import io
import os
import unittest

from tests.gitrepo import GitRepo

import config  # noqa: E402  (tools/crosscheck is on sys.path via tests.gitrepo)
import crosspr  # noqa: E402
import gitfacts  # noqa: E402
from report import Reporter  # noqa: E402

BASE_APP = "def load():\n    return read()\n\n\ndef save():\n    return write()\n"
Q_APP = "def load():\n    data = read()\n    validate(data)\n    return data\n\n\ndef save():\n    return write()\n"


class CrossPrTest(unittest.TestCase):
    def setUp(self):
        self.repo = GitRepo()
        self.old_cwd = os.getcwd()
        os.chdir(self.repo.path)
        self.base = self.repo.commit("base", {"src/app.py": BASE_APP, "src/other.py": "x = 1\n"})
        self.out = io.StringIO()
        self.reporter = Reporter("cross-pr", out=self.out)

    def tearDown(self):
        os.chdir(self.old_cwd)
        self.repo.cleanup()

    def branch(self, name, start, files):
        self.repo.checkout(start)
        self.repo.branch(name)
        sha = self.repo.commit(name, files)
        self.repo.checkout("main")
        return sha

    def run_check(self, p, others, available=True, parts=crosspr.ALL_PARTS, cfg=None):
        """Run like inside Checks: HEAD is this PR (#45) merged onto base."""
        head = self.repo.merge_commit(self.base, p)
        prs = [gitfacts.PullRequest(number=n, title=t, head_sha=sha, base_ref="main") for n, sha, t in others]
        facts = gitfacts.Facts(
            cfg=cfg or config.Config(), root=self.repo.path, slug="o/r", base=self.base, head=head, pr_head=p,
            merge_base=gitfacts.merge_base(self.base, p), this_pr=gitfacts.PullRequest(number=45, head_sha=p),
            others=prs if available else [], pr_list_available=available, in_checks=True)
        crosspr.run(facts, self.reporter, parts)
        self.assertEqual(self.reporter.finish(), 0)  # another PR never blocks
        self.assertFalse(any(a.level == "error" for a in self.reporter.annotations))
        return [a for a in self.reporter.annotations if a.level == "warning"]

    def q(self):
        return self.branch("q", self.base, {"src/app.py": Q_APP})

    # (a)
    def test_undo_when_p_rewrites_q_lines(self):
        q = self.q()
        p = self.branch("p", q, {"src/app.py": BASE_APP.replace("return read()", "return read_all()")})
        warnings = self.run_check(p, [(44, q, "PROJ-12: add validation")])
        undo = [w for w in warnings if w.message.startswith("This removes code")]
        self.assertEqual(len(undo), 1, warnings)
        self.assertEqual(undo[0].file, "src/app.py")
        self.assertEqual(undo[0].line, 2)
        self.assertIn("This removes code that #44 adds (PROJ-12)", undo[0].message)
        self.assertIn("lines 2-4 of src/app.py", undo[0].message)
        self.assertIn("| #44 | src/app.py | 2-4 |", self.out.getvalue())

    # (b)
    def test_no_undo_when_p_leaves_q_lines(self):
        q = self.q()
        p = self.branch("p", q, {"src/app.py": Q_APP.replace("return write()", "return write_all()")})
        warnings = self.run_check(p, [(44, q, "PROJ-12: add validation")])
        self.assertFalse([w for w in warnings if "removes code" in w.message], warnings)

    def test_unrelated_prs_give_nothing(self):
        q = self.q()
        p = self.branch("p", self.base, {"src/other.py": "x = 2\n"})
        warnings = self.run_check(p, [(44, q, "")])
        self.assertEqual(warnings, [])
        out = self.out.getvalue()
        for title in ("Undo check", "Future conflict check", "Merge order check"):
            self.assertIn(title, out)

    # (c)
    def test_conflict(self):
        q = self.branch("q", self.base, {"src/app.py": BASE_APP.replace("read()", "read_cached()")})
        p = self.branch("p", self.base, {"src/app.py": BASE_APP.replace("read()", "read_fast()")})
        warnings = self.run_check(p, [(44, q, "")])
        conflicts = [w for w in warnings if w.message.startswith("Conflicts with #44")]
        self.assertEqual(len(conflicts), 1, warnings)
        self.assertEqual((conflicts[0].file, conflicts[0].line), ("src/app.py", 2))
        self.assertIn("Whoever merges second will need to fix it.", conflicts[0].message)
        self.assertFalse([w for w in warnings if "removes code" in w.message])
        self.assertIn("both orders conflict", self.out.getvalue())

    # (d)
    def test_built_on_top(self):
        q = self.q()
        p = self.branch("p", q, {"src/other.py": "x = 2\n"})
        warnings = self.run_check(p, [(44, q, "PROJ-12: add validation")])
        order = [w for w in warnings if w.message.startswith("Merge #44 first: this PR is built on top of it.")]
        self.assertEqual(len(order), 1, warnings)
        self.assertIn("Order #44 -> #45 merges clean; #45 -> #44 merges clean.", order[0].message)
        self.assertEqual([w for w in warnings if w is not order[0]], [])

    # (e)
    def test_trivial_overlap_is_ignored(self):
        q = self.branch("q", self.base, {"src/app.py": BASE_APP + "\n}\n    pass\n"})
        p = self.branch("p", q, {"src/app.py": BASE_APP})
        warnings = self.run_check(p, [(44, q, "")], parts={"undo"})
        self.assertEqual(warnings, [])
        self.assertIn("No findings.", self.out.getvalue())

    def test_copied_block_from_q(self):
        block = "\n\ndef check(d):\n    assert d\n    return validate(d)\n"
        q = self.branch("q", self.base, {"src/app.py": BASE_APP + block})
        p = self.branch("p", self.base, {"src/app.py": BASE_APP + block, "src/other.py": "x = 2\n"})  # by hand
        warnings = self.run_check(p, [(44, q, "")])
        self.assertEqual(len(warnings), 1, warnings)
        w = warnings[0]
        self.assertEqual(w.message, "This PR contains code that #44 adds (lines 9-11). Merge #44 first, or drop the copy.")
        self.assertEqual((w.file, w.line, w.end_line), ("src/app.py", 9, 11))

    def test_pr_built_on_top_of_this_one_is_no_copy(self):
        # Q is built on top of P, so Q's diff holds P's lines: that must not read as "P contains Q's code".
        block = "\n\ndef check(d):\n    assert d\n    return validate(d)\n"
        p = self.branch("p", self.base, {"src/app.py": BASE_APP + block})
        q = self.branch("q", p, {"src/other.py": "x = 2\n"})
        self.assertEqual(self.run_check(p, [(45, q, "")]), [])
        self.assertIn("#45 is built on top of this PR: merge this PR first.", self.out.getvalue())

    def test_shared_trivial_line_only(self):
        q = self.branch("q", self.base, {"src/app.py": BASE_APP + "\n\ndef stub():\n    pass\n"})
        p = self.branch("p", self.base, {"src/app.py": BASE_APP.replace("def load():\n", "def load():\n    pass\n")})
        self.assertEqual(self.run_check(p, [(44, q, "")], cfg=config.Config(min_block_lines=1)), [])

    def test_no_pr_list(self):
        p = self.branch("p", self.base, {"src/other.py": "x = 2\n"})
        warnings = self.run_check(p, [], available=False)
        self.assertEqual(len(warnings), 1, warnings)  # once, from the cross-PR check, with the reason
        self.assertTrue(warnings[0].message.startswith("open PR list unavailable ("), warnings)
        self.assertEqual(self.out.getvalue().count("Open PR list unavailable"), 3)

    def test_no_other_prs(self):
        p = self.branch("p", self.base, {"src/other.py": "x = 2\n"})
        self.assertEqual(self.run_check(p, []), [])
        self.assertIn("No other open PRs", self.out.getvalue())

    def test_bad_pr_is_skipped(self):
        q = self.q()
        p = self.branch("p", q, {"src/app.py": BASE_APP})
        warnings = self.run_check(p, [(50, "0" * 40, ""), (44, q, "")])
        self.assertTrue(warnings[0].message.startswith("skipped #50: "), warnings)
        self.assertTrue(any("This removes code that #44 adds:" in w.message for w in warnings), warnings)


class MapLineTest(unittest.TestCase):
    def test_map_new_to_old(self):
        H = gitfacts.Hunk
        hunks = [H("f", "f", 3, 1, 3, 2), H("f", "f", 6, 2, 6, 0), H("f", "f", 10, 0, 10, 3)]
        # new 4 replaces old 3 too; old 6-7 deleted; new 10-12 added after old 10
        expected = {1: 1, 2: 2, 3: 3, 4: 3, 5: 4, 6: 5, 7: 8, 8: 9, 9: 10, 10: 10, 11: 10, 12: 10, 13: 11}
        self.assertEqual({n: crosspr._map_new_to_old(hunks, n) for n in expected}, expected)


if __name__ == "__main__":
    unittest.main()
