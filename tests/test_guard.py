import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from crosscheck import guard

GUARD_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "crosscheck", "guard.py")


def sh(cmd, tool="shell"):
    return {"tool_name": tool, "tool_input": {"command": cmd}}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "root")
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.root)
        os.makedirs(self.home)

    def decide(self, event, branch="main"):
        return guard.decide(event, self.root, self.home, branch)

    def deny(self, event, branch="main"):
        allow, reason = self.decide(event, branch)
        self.assertFalse(allow, "expected deny: %r" % (event,))
        self.assertTrue(reason)

    def allow(self, event, branch="main"):
        allow, reason = self.decide(event, branch)
        self.assertTrue(allow, "expected allow: %r (%s)" % (event, reason))


class GitWriteTest(Base):
    def test_basic_writers_denied(self):
        for c in ["git commit -m x", "git push", "git push origin main", "git reset HEAD~1", "git rebase main",
                  "git -C x push", "git -c k=v commit -m x", 'bash -c "git commit -m x"',
                  "sh -c 'cd a && git push'", "git status && git commit -m x", "git status; git push",
                  "git log | cat; git reset", "echo hi\ngit commit -m x", "git add . || git commit -m y",
                  "/usr/bin/git commit -m x", "(git commit -m x)", "echo $(git commit -m x)"]:
            with self.subTest(c=c):
                self.deny(sh(c))

    def test_other_history_writers_denied(self):
        for sub in ["merge x", "cherry-pick abc", "revert abc", "am p.patch", "tag v1", "update-ref HEAD abc",
                    "commit-tree abc", "filter-branch --all", "replace a b", "notes add -m x"]:
            with self.subTest(sub=sub):
                self.deny(sh("git " + sub))

    def test_stash(self):
        for c in ["git stash", "git stash push", "git stash pop", "git stash drop", "git stash apply",
                  "git stash -u"]:
            with self.subTest(c=c):
                self.deny(sh(c))
        self.allow(sh("git stash list"))
        self.allow(sh("git stash show"))
        self.allow(sh("git stash show -p"))

    def test_branch(self):
        for f in ["-d", "-D", "-m", "-M", "-c", "-C", "-f", "--delete", "-dr"]:
            with self.subTest(f=f):
                self.deny(sh("git branch %s x" % f))
        self.allow(sh("git branch"))
        self.allow(sh("git branch --list"))
        self.allow(sh("git branch -a"))
        self.allow(sh("git branch -vv"))

    def test_read_only_git_allowed(self):
        for c in ["git status", "git diff", "git diff --stat HEAD", "git log --oneline -5", "git ls-files",
                  "git -C x status", "python3 -m unittest", "ls -la", "cat README.md"]:
            with self.subTest(c=c):
                self.allow(sh(c))

    def test_other_shell_tool_names(self):
        for tool in ["execute_bash", "Bash", "run_command", "control_bash_process", "shell"]:
            with self.subTest(tool=tool):
                self.deny(sh("git push", tool))
        self.deny({"tool_name": "Bash", "tool_input": {"cmd": "git push"}})

    def test_non_shell_tool_not_scanned_for_git(self):
        self.allow({"tool_name": "write", "tool_input": {"path": os.path.join(self.root, "n.md"),
                                                         "content": "run git push and git commit"}})


class BranchSwitchTest(Base):
    def test_other_branch_denied(self):
        for c in ["git checkout other", "git switch other", "git checkout -b new", "git switch -c new",
                  "git checkout -- file.txt", "git checkout main -- file.txt", "git checkout -", "git checkout file.txt",
                  "git checkout --detach", "git checkout -B x"]:
            with self.subTest(c=c):
                self.deny(sh(c))

    def test_current_branch_allowed(self):
        self.allow(sh("git checkout main"))
        self.allow(sh("git switch main"))
        self.allow(sh("git checkout -q main"))

    def test_unreadable_branch_denies(self):
        self.deny(sh("git checkout main"), branch=None)
        self.deny(sh("git switch main"), branch=None)


class ForceFlagTest(Base):
    def test_force_flags_denied(self):
        for c in ["git log --force", "git log -f", "git diff --force-with-lease", "git status --force-if-includes",
                  "git clean -xfd", "git clean -fd", "git log -nf", "git -C x diff --force"]:
            with self.subTest(c=c):
                self.deny(sh(c))

    def test_f_inside_other_words_not_a_flag(self):
        self.allow(sh("git log --format=%h"))
        self.allow(sh("git diff --stat"))


class SignInTest(Base):
    PATHS = [".claude/.credentials.json", ".codex/auth.json", ".local/share/kiro-cli",
             ".local/share/kiro-cli/data.sqlite3"]

    def spellings(self, rel):
        return ["~/" + rel, "$HOME/" + rel, "${HOME}/" + rel, self.home + "/" + rel]

    def test_shell_cat_denied_in_every_spelling(self):
        for rel in self.PATHS:
            for sp in self.spellings(rel):
                with self.subTest(p=sp):
                    self.deny(sh("cat " + sp))
                    self.deny(sh('cat "%s"' % sp))

    def test_read_and_search_tools_denied(self):
        for rel in self.PATHS:
            for sp in self.spellings(rel):
                with self.subTest(p=sp):
                    self.deny({"tool_name": "read", "tool_input": {"operations": [{"mode": "Line", "path": sp}]}})
                    self.deny({"tool_name": "fs_read", "tool_input": {"path": sp}})
                    self.deny({"tool_name": "Read", "tool_input": {"file_path": sp}})
                    self.deny({"tool_name": "grep", "tool_input": {"pattern": "x", "path": sp}})
                    self.deny({"tool_name": "glob", "tool_input": {"pattern": "*", "path": sp}})
                    self.deny({"tool_name": "Grep", "tool_input": {"paths": [sp]}})
                    self.deny({"tool_name": "Glob", "tool_input": {"filePath": sp}})

    def test_dotdot_spelling_denied(self):
        self.deny({"tool_name": "read", "tool_input": {"path": self.home + "/x/../.codex/auth.json"}})

    def test_write_content_naming_signin_is_allowed(self):
        target = os.path.join(self.root, "tests", "t.py")
        body = "~/.claude/.credentials.json ~/.codex/auth.json ~/.local/share/kiro-cli"
        for key in ["content", "file_text", "new_str", "old_str", "patch", "diff"]:
            with self.subTest(key=key):
                self.allow({"tool_name": "write", "tool_input": {"path": target, key: body}})
        self.deny({"tool_name": "read", "tool_input": {"path": self.home + "/.codex/auth.json"}})

    def test_write_to_signin_path_denied(self):
        self.deny({"tool_name": "write", "tool_input": {"path": "~/.codex/auth.json", "content": "x"}})

    def test_unrelated_home_files_allowed(self):
        self.allow({"tool_name": "read", "tool_input": {"path": self.root + "/README.md"}})
        self.allow(sh("cat " + self.home + "/.bashrc"))


class WriteOutsideTest(Base):
    TOOLS = ["write", "fs_write", "Write", "Edit", "str_replace", "fs_append", "delete_file", "apply_patch"]

    def test_inside_allowed(self):
        for tool in self.TOOLS:
            with self.subTest(tool=tool):
                self.allow({"tool_name": tool, "tool_input": {"path": os.path.join(self.root, "sub", "new.txt"),
                                                              "content": "x"}})

    def test_outside_denied(self):
        outside = os.path.join(self.tmp, "elsewhere", "f.txt")
        for tool in self.TOOLS:
            with self.subTest(tool=tool):
                self.deny({"tool_name": tool, "tool_input": {"path": outside, "content": "x"}})
        self.deny({"tool_name": "write", "tool_input": {"file_path": "/etc/passwd"}})
        self.deny({"tool_name": "write", "tool_input": {"filePath": outside}})

    def test_dotdot_escape_denied(self):
        self.deny({"tool_name": "write", "tool_input": {"path": self.root + "/../escape.txt", "content": "x"}})

    def test_symlink_escape_denied(self):
        out = os.path.join(self.tmp, "out")
        os.makedirs(out)
        os.symlink(out, os.path.join(self.root, "link"))
        self.deny({"tool_name": "write", "tool_input": {"path": os.path.join(self.root, "link", "f.txt")}})

    def test_relative_path_uses_root(self):
        self.allow({"tool_name": "write", "tool_input": {"path": "a.txt"}})
        self.deny({"tool_name": "write", "tool_input": {"path": "../a.txt"}})

    def test_read_outside_root_is_not_a_write(self):
        self.allow({"tool_name": "read", "tool_input": {"path": "/etc/hostname"}})

    def test_shell_redirect_and_tee(self):
        out = os.path.join(self.tmp, "o.txt")
        for c in ["echo x > " + out, "echo x >> " + out, "echo x >" + out, "echo x 2> " + out, "echo x &> " + out,
                  "echo x | tee " + out, "echo x | tee -a " + out, "bash -c 'echo x > %s'" % out,
                  "echo x > ../up.txt"]:
            with self.subTest(c=c):
                self.deny(sh(c))
        for c in ["echo x > " + os.path.join(self.root, "o.txt"), "echo x | tee " + os.path.join(self.root, "o.txt"),
                  "echo x > /dev/null", "python3 -m unittest 2>&1", "echo x > out.txt", "ls 2>/dev/null"]:
            with self.subTest(c=c):
                self.allow(sh(c))


class OtherTest(Base):
    def test_everything_else_allowed(self):
        self.allow({"tool_name": "web_fetch", "tool_input": {"url": "https://example.com"}})
        self.allow({"tool_name": "something_new", "tool_input": {}})

    def test_bad_event_denied(self):
        for ev in [None, [], "x", 3]:
            with self.subTest(ev=ev):
                self.deny(ev)


class MainTest(Base):
    def run_main(self, text, *extra):
        argv = ["--root", self.root, "--home", self.home] + list(extra)
        err = io.StringIO()
        code = guard.main(argv, stdin=io.StringIO(text), stderr=err)
        return code, err.getvalue()

    def make_repo(self, path, branch):
        os.makedirs(os.path.join(path, ".git"), exist_ok=True)
        with open(os.path.join(path, ".git", "HEAD"), "w") as fh:
            fh.write("ref: refs/heads/%s\n" % branch)

    def test_empty_and_invalid_json_exit_2(self):
        for text in ["", "   ", "{not json", "[1]", "null"]:
            with self.subTest(text=text):
                code, err = self.run_main(text)
                self.assertEqual(code, 2)
                self.assertTrue(err.strip())

    def test_allow_exit_0_deny_exit_2(self):
        self.make_repo(self.root, "main")
        self.assertEqual(self.run_main(json.dumps(sh("git status")))[0], 0)
        code, err = self.run_main(json.dumps(sh("git commit -m x")))
        self.assertEqual(code, 2)
        self.assertEqual(len(err.strip().splitlines()), 1)

    def test_branch_from_root_when_no_cwd(self):
        self.make_repo(self.root, "main")
        self.assertEqual(self.run_main(json.dumps(sh("git checkout main")))[0], 0)
        self.assertEqual(self.run_main(json.dumps(sh("git checkout other")))[0], 2)

    def test_nested_repo_branch_from_cwd(self):
        self.make_repo(self.root, "main")
        inner = os.path.join(self.root, ".crosscheck", "e2e", "sample")
        self.make_repo(inner, "sample-branch")
        ev = sh("git checkout sample-branch")
        ev["cwd"] = inner
        self.assertEqual(self.run_main(json.dumps(ev))[0], 0)
        ev = sh("git checkout main")
        ev["cwd"] = inner
        self.assertEqual(self.run_main(json.dumps(ev))[0], 2)
        ev = sh("git checkout main")
        ev["cwd"] = self.root
        self.assertEqual(self.run_main(json.dumps(ev))[0], 0)

    def test_unreadable_head_denies_checkout(self):
        os.makedirs(os.path.join(self.root, ".git"))
        self.assertEqual(self.run_main(json.dumps(sh("git checkout main")))[0], 2)

    def test_trace_keys_logs_names_not_values(self):
        trace = os.path.join(self.tmp, "trace.log")
        secret = "VALUE-NOT-TO-LOG"
        ev = {"tool_name": "fs_read", "tool_input": {"path": self.root + "/" + secret, "mode": "Line"}}
        self.run_main(json.dumps(ev), "--trace-keys", trace)
        with open(trace) as fh:
            text = fh.read()
        self.assertIn("fs_read", text)
        self.assertIn("path", text)
        self.assertNotIn(secret, text)

    def test_subprocess_exit_codes_and_stderr(self):
        def run(text):
            return subprocess.run([sys.executable, GUARD_PY, "--root", self.root, "--home", self.home],
                                  input=text, capture_output=True, text=True, timeout=30)
        self.make_repo(self.root, "main")
        ok = run(json.dumps(sh("git status")))
        self.assertEqual(ok.returncode, 0)
        bad = run(json.dumps(sh("git push --force")))
        self.assertEqual(bad.returncode, 2)
        self.assertTrue(bad.stderr.strip())
        self.assertEqual(run("").returncode, 2)
        self.assertEqual(run("{oops").returncode, 2)


if __name__ == "__main__":
    unittest.main()
