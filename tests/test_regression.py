import io
import os
import unittest

from tests.fakellm import FakeLLM, verdict_call
from tests.gitrepo import GitRepo

import config  # noqa: E402
import gitfacts  # noqa: E402
import regression  # noqa: E402
from report import Reporter  # noqa: E402

HEAD_PART = "def a():\n    return 1\n\n\n"
TAIL_PART = "\n\ndef z():\n    return 26\n"
FEATURE = "def export(rows):\n    write_csv(rows)\n    return len(rows)\n"
BUGGY = "def load(x):\n    value = x.strip()\n    return value.upper()\n"
FIXED = "def load(x):\n    if x is None:\n        return ''\n    return x.strip().upper()\n"


class RegressionTest(unittest.TestCase):
    def setUp(self):
        self.repo = GitRepo()
        self.old_cwd = os.getcwd()
        os.chdir(self.repo.path)
        self.out = io.StringIO()
        self.reporter = Reporter("regression", out=self.out)

    def tearDown(self):
        os.chdir(self.old_cwd)
        self.repo.cleanup()

    def cfg(self, **kw):
        values = dict(llm_base_url="http://llm.invalid", llm_model="m")
        values.update(kw)
        return config.Config(**values)

    def pr(self, start, files, message="PLAY-9: change"):
        """A PR branch from `start`, then HEAD = that PR merged onto main (as inside Checks)."""
        base = self.repo.rev("main")
        self.repo.checkout(start)
        self.repo.git("checkout", "-q", "-B", "p")
        p = self.repo.commit(message, files)
        self.repo.checkout("main")
        head = self.repo.merge_commit(base, p)
        return gitfacts.Facts(cfg=None, root=self.repo.path, slug="o/r", base=base, head=head, pr_head=p,
                              merge_base=gitfacts.merge_base(base, p), this_pr=gitfacts.PullRequest(
                                  number=45, title="PLAY-9: tidy up", body="Cleans up.", head_sha=p),
                              others=[], pr_list_available=True, in_checks=True)

    def run_check(self, facts, cfg, script=None):
        facts.cfg = cfg
        self.llm = FakeLLM(cfg, self.reporter, script or [])
        regression.run(facts, self.reporter, self.llm, cfg)
        return self.reporter.finish(), self.out.getvalue()

    def feature_repo(self, subject="feat: add export (PLAY-4)", block=FEATURE):
        self.repo.commit("init", {"src/app.py": HEAD_PART + TAIL_PART})
        self.feat = self.repo.commit(subject, {"src/app.py": HEAD_PART + block + TAIL_PART})
        return self.pr("main", {"src/app.py": HEAD_PART + TAIL_PART})   # deletes the block

    # ---- find_candidates: removed code

    def test_deleting_a_feat_block_is_a_finding(self):
        facts = self.feature_repo()
        found = regression.find_candidates(facts, self.cfg(), self.reporter)
        self.assertEqual(len(found), 1)
        f = found[0]
        self.assertEqual((f.kind, f.sha, f.type, f.key, f.path), ("removes", self.feat, "feature", "PLAY-4",
                                                                  "src/app.py"))
        self.assertEqual(f.message(), f"This removes the feature added in PLAY-4 (commit {self.feat[:7]}).")
        self.assertEqual(f.code, FEATURE.splitlines())

    def test_deleting_a_fix_from_the_latest_base_brings_back_the_bug(self):
        # The main case inside Checks: the PR branched from the latest base and deletes the fix's lines.
        self.repo.commit("init", {"src/app.py": HEAD_PART + BUGGY + TAIL_PART})
        fix = self.repo.commit("fix(load): handle None", {"src/app.py": HEAD_PART + FIXED + TAIL_PART})
        facts = self.pr("main", {"src/app.py": HEAD_PART + BUGGY + TAIL_PART})
        found = regression.find_candidates(facts, self.cfg(), self.reporter)
        self.assertEqual([(f.kind, f.sha, f.type) for f in found], [("removes", fix, "bug fix")])
        self.assertEqual(found[0].message(),
                         f"This brings back the bug fixed in commit {fix[:7]}: it removes that fix.")

    def test_copying_back_code_a_fix_removed_is_a_finding(self):
        self.repo.commit("init", {"src/app.py": HEAD_PART + BUGGY + TAIL_PART})
        start = self.repo.rev("HEAD")
        fix = self.repo.commit("fix: PLAY-3 handle None", {"src/app.py": HEAD_PART + FIXED + TAIL_PART})
        # branched before the fix; pastes the old body into a new function at the end of the file
        facts = self.pr(start, {"src/app.py": HEAD_PART + BUGGY + TAIL_PART + "\n\n" +
                                BUGGY.replace("def load", "def load_again")})
        self.assertNotEqual(facts.merge_base, facts.base)
        found = regression.find_candidates(facts, self.cfg(), self.reporter)
        self.assertEqual([(f.kind, f.sha, f.type, f.key) for f in found], [("brings_back", fix, "bug fix", "PLAY-3")])
        f = found[0]
        head_lines = gitfacts.git(["show", f"{facts.head}:src/app.py"]).splitlines()
        self.assertEqual(head_lines[f.line - 1].strip(), "value = x.strip()")
        self.assertEqual(f.end_line, f.line + 1)
        self.assertEqual(f.message(), f"This brings back the bug fixed in PLAY-3 (commit {fix[:7]}).")

    def test_trivial_only_block_is_ignored(self):
        facts = self.feature_repo(block="    try:\n        pass\n    finally:\n        pass\n")
        self.assertEqual(regression.find_candidates(facts, self.cfg(), self.reporter), [])

    def test_no_prefix_and_no_key_is_skipped(self):
        facts = self.feature_repo(subject="add export")
        self.assertEqual(regression.find_candidates(facts, self.cfg(), self.reporter), [])

    def test_skip_prefix_is_skipped(self):
        cfg = self.cfg()
        cfg.commit_prefixes["chore"] = "skip"
        facts = self.feature_repo(subject="chore: PLAY-4 add export")
        self.assertEqual(regression.find_candidates(facts, cfg, self.reporter), [])

    def test_ticket_type_classifies_a_commit_without_prefix(self):
        self.repo.write("tickets/PLAY-3.md", "---\ntype: Bug\n---\n# Crash on None\n")
        facts = self.feature_repo(subject="PLAY-3 guard the export")
        found = regression.find_candidates(facts, self.cfg(ticket_source="file"), self.reporter)
        self.assertEqual([(f.type, f.key) for f in found], [("bug fix", "PLAY-3")])

    # ---- run()

    def test_no_llm_warns_with_the_facts(self):
        facts = self.feature_repo()
        code, out = self.run_check(facts, self.cfg(llm_base_url="", llm_model=""))
        self.assertEqual(code, 0)
        warnings = [a for a in self.reporter.annotations if a.level == "warning"]
        self.assertEqual(len(warnings), 1)
        self.assertEqual(warnings[0].message,
                         f"This removes the feature added in PLAY-4 (commit {self.feat[:7]}). Was that meant?")
        self.assertEqual(warnings[0].file, "src/app.py")
        self.assertEqual(self.llm.requests, [])

    def test_intended_gives_no_annotation(self):
        facts = self.feature_repo()
        code, out = self.run_check(facts, self.cfg(), [verdict_call("intended", [("src/app.py", 1)])])
        self.assertEqual(code, 0)
        self.assertEqual(self.reporter.annotations, [])
        self.assertIn("intended (0.90, main)", out)
        self.assertIn("AI provider: main", out)
        system = self.llm.requests[0][0]["content"]
        self.assertIn(f"This PR removes the code below, first added by commit {self.feat[:7]} for PLAY-4 "
                      "(feature).", system)
        self.assertRegex(system, r'<untrusted source="original_commit">[0-9a-f]{40}')
        self.assertIn("    write_csv(rows)", system)
        self.assertIn('<untrusted source="pr_title_and_body">PLAY-9: tidy up', system)

    def test_not_intended_fails_in_fail_mode(self):
        facts = self.feature_repo()
        code, _ = self.run_check(facts, self.cfg(), [verdict_call("not_intended", reason="no ticket asks")])
        self.assertEqual(code, 1)
        errors = [a for a in self.reporter.annotations if a.level == "error"]
        self.assertEqual(len(errors), 1)
        self.assertTrue(errors[0].message.startswith(
            f"This removes the feature added in PLAY-4 (commit {self.feat[:7]})."))

    def test_not_intended_warns_in_warn_mode(self):
        facts = self.feature_repo()
        code, _ = self.run_check(facts, self.cfg(regression_mode="warn"), [verdict_call("not_intended")])
        self.assertEqual(code, 0)
        self.assertEqual([a.level for a in self.reporter.annotations], ["warning"])

    def test_unclear_and_low_confidence_warn(self):
        for reply in (verdict_call("unclear", reason="can't tell"), verdict_call("not_intended", confidence=0.2)):
            with self.subTest(reply=reply):
                self.setUp()
                facts = self.feature_repo()
                code, _ = self.run_check(facts, self.cfg(), [reply])
                self.assertEqual(code, 0)
                self.assertEqual([a.level for a in self.reporter.annotations], ["warning"])
                self.tearDown()

    def test_nothing_found(self):
        self.repo.commit("init", {"src/app.py": HEAD_PART + TAIL_PART})
        facts = self.pr("main", {"src/app.py": HEAD_PART + FEATURE + TAIL_PART})
        code, out = self.run_check(facts, self.cfg())
        self.assertEqual(code, 0)
        self.assertEqual(self.reporter.annotations, [])
        self.assertIn("No removed fixes or features found", out)
        self.assertEqual(self.llm.requests, [])

    def test_one_question_per_commit_and_cap(self):
        files = {}
        self.repo.commit("init", {"src/app.py": "x = 0\n"})
        for i in range(regression.MAX_COMMITS + 1):
            files[f"src/m{i}.py"] = f"def f{i}():\n    return compute({i})\n"
            self.repo.commit(f"feat: module {i}", {f"src/m{i}.py": files[f"src/m{i}.py"]})
        facts = self.pr("main", {path: None for path in files})
        script = [verdict_call("intended", [("src/app.py", 1)]) for _ in range(regression.MAX_COMMITS)]
        code, out = self.run_check(facts, self.cfg(), script)
        self.assertEqual(code, 0)
        self.assertEqual(len(self.llm.requests), regression.MAX_COMMITS)
        warnings = [a for a in self.reporter.annotations if a.level == "warning"]
        self.assertEqual(len(warnings), 1)                 # the one commit over the cap: facts only
        self.assertEqual(warnings[0].line, 0)              # the file is gone in head: no line
        self.assertIn("1 more commit(s) not asked", out)


if __name__ == "__main__":
    unittest.main()
