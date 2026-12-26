"""Throwaway git repositories for the tests: a work repo plus an optional bare "origin" with refs/pull/N/head."""

import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "crosscheck"))

import gitfacts  # noqa: E402


class GitRepo:
    def __init__(self):
        self.tmp = tempfile.mkdtemp(prefix="master-test-")
        self.path = os.path.join(self.tmp, "work")
        os.makedirs(self.path)
        self.git("init", "-q", "-b", "main")
        self.git("config", "commit.gpgsign", "false")
        self.origin = ""

    def git(self, *args: str) -> str:
        return gitfacts.git(list(args), cwd=self.path)

    def write(self, path: str, text: str) -> None:
        full = os.path.join(self.path, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)

    def remove(self, path: str) -> None:
        self.git("rm", "-q", path)

    def commit(self, message: str, files: dict | None = None) -> str:
        """Write `files` ({path: text, or None to delete}), commit everything, return the new SHA."""
        for path, text in (files or {}).items():
            if text is None:
                self.remove(path)
            else:
                self.write(path, text)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.rev("HEAD")

    def rev(self, ref: str) -> str:
        return self.git("rev-parse", ref).strip()

    def branch(self, name: str, start: str = "HEAD") -> None:
        self.git("checkout", "-q", "-b", name, start)

    def checkout(self, ref: str) -> None:
        self.git("checkout", "-q", ref)

    def merge_commit(self, a: str, b: str) -> str:
        """A two-parent commit of a and b (like the merge Checks tests), checked out detached."""
        self.checkout(a)
        self.git("merge", "-q", "--no-ff", "--no-edit", b)
        return self.rev("HEAD")

    def make_origin(self, prs: dict[int, str] | None = None) -> str:
        """A bare origin holding main and refs/pull/<n>/head for each {n: sha}; returns its path."""
        self.origin = os.path.join(self.tmp, "origin.git")
        gitfacts.git(["init", "-q", "--bare", self.origin])
        self.git("remote", "add", "origin", self.origin)
        self.git("push", "-q", "origin", "main")
        for number, sha in (prs or {}).items():
            self.git("push", "-q", "origin", f"{sha}:refs/pull/{number}/head")
        self.git("fetch", "-q", "origin")
        self.git("remote", "set-head", "origin", "main")
        return self.origin

    def cleanup(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)
