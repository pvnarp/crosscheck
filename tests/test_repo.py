import os
import shutil
import tempfile
import unittest

from crosscheck import repo


def make_repo(path, head="ref: refs/heads/main\n"):
    os.makedirs(os.path.join(path, ".git"), exist_ok=True)
    with open(os.path.join(path, ".git", "HEAD"), "w") as fh:
        fh.write(head)
    return path


class RepoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_nearest_ancestor_with_git(self):
        r = make_repo(os.path.join(self.tmp, "r"))
        deep = os.path.join(r, "a", "b")
        os.makedirs(deep)
        self.assertEqual(repo.find_repo(deep, self.tmp), r)
        self.assertEqual(repo.find_repo(os.path.join(deep, "new.txt"), self.tmp), r)

    def test_nested_repo_resolves_to_inner(self):
        outer = make_repo(os.path.join(self.tmp, "outer"))
        inner = make_repo(os.path.join(outer, "sub", "inner"))
        self.assertEqual(repo.find_repo(os.path.join(inner, "x"), outer), inner)

    def test_no_git_falls_back_to_root(self):
        loose = os.path.join(self.tmp, "loose", "dir")
        os.makedirs(loose)
        root = os.path.join(self.tmp, "rootdir")
        os.makedirs(root)
        self.assertEqual(repo.find_repo(loose, root), root)

    def test_branch_read_from_head(self):
        r = make_repo(os.path.join(self.tmp, "r"), "ref: refs/heads/feature/x\n")
        self.assertEqual(repo.read_branch(r), "feature/x")

    def test_nested_repo_has_its_own_branch(self):
        outer = make_repo(os.path.join(self.tmp, "outer"), "ref: refs/heads/main\n")
        inner = make_repo(os.path.join(outer, "inner"), "ref: refs/heads/other\n")
        found = repo.find_repo(inner, outer)
        self.assertEqual(repo.read_branch(found), "other")
        self.assertEqual(repo.read_branch(outer), "main")

    def test_unreadable_or_detached_head_is_none(self):
        r = make_repo(os.path.join(self.tmp, "r"), "0123456789abcdef\n")
        self.assertIsNone(repo.read_branch(r))
        self.assertIsNone(repo.read_branch(os.path.join(self.tmp, "nothing")))
        os.remove(os.path.join(r, ".git", "HEAD"))
        self.assertIsNone(repo.read_branch(r))


if __name__ == "__main__":
    unittest.main()
