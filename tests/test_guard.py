import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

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

    def test_trace_keys_records_tool_name_and_command_presence(self):
        trace = os.path.join(self.tmp, "trace2.log")
        secret = "VALUE-NOT-TO-LOG"
        ev = {"tool_name": "read", "tool_input": {"command": "echo " + secret, "cwd": self.root}}
        self.run_main(json.dumps(ev), "--trace-keys", trace)
        self.run_main(json.dumps({"tool_name": "fs_read", "tool_input": {"path": "a"}}), "--trace-keys", trace)
        with open(trace) as fh:
            lines = [json.loads(x) for x in fh.read().splitlines()]
        self.assertEqual(lines[0]["tool"], "read")
        self.assertIs(lines[0]["has_command"], True)
        self.assertIs(lines[1]["has_command"], False)
        self.assertNotIn(secret, json.dumps(lines))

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


def make_git(path, branch="other"):
    os.makedirs(os.path.join(path, ".git"), exist_ok=True)
    with open(os.path.join(path, ".git", "HEAD"), "w") as fh:
        fh.write("ref: refs/heads/%s\n" % branch)


class ReviewFixTest(Base):
    def out(self, name="o.txt"):
        return os.path.join(self.tmp, "elsewhere", name)

    def ev(self, cmd, cwd=None, tool="shell"):
        event = sh(cmd, tool)
        if cwd:
            event["cwd"] = cwd
        return event

    # 1
    def test_attached_redirects(self):
        out = self.out()
        inside = os.path.join(self.root, "o.txt")
        for c in ["echo x>" + out, "echo x>>" + out, "echo x>|" + out, "echo x >|" + out, "echo x&>" + out,
                  "echo x 2>" + out, "echo x >" + out + " 2>&1"]:
            with self.subTest(c=c):
                self.deny(sh(c))
        for c in ["echo x>" + inside, "echo x>>" + inside, "echo x>/dev/null", "echo x &>/dev/null",
                  "python3 t.py 2>&1", "echo x 2>&1 >" + inside, 'echo "a>b"', "echo 'a>/tmp/zz'",
                  "echo x &> " + inside]:
            with self.subTest(c=c):
                self.allow(sh(c))

    # 2
    def test_cd_changes_base(self):
        sub = os.path.join(self.root, "sub")
        for c in ["cd %s && echo x > a" % self.tmp, "pushd %s; echo x > a" % self.tmp, "cd .. && echo x > a",
                  'cd "$X" && echo x > a', "cd - && echo x > a", "cd %s && echo x | tee a" % self.tmp,
                  "cd $OTHER; echo x >> a.txt"]:
            with self.subTest(c=c):
                self.deny(sh(c))
        for c in ["cd %s && echo x > a" % sub, "cd sub && echo x > a", "cd - && echo x > %s/a" % self.root,
                  "cd %s && echo x | tee a" % sub]:
            with self.subTest(c=c):
                self.allow(sh(c))

    # 3
    def test_relative_signin_reads(self):
        for c in ["cd %s/.codex && cat auth.json" % self.home, "cd ~/.codex && cat auth.json",
                  "cd $HOME/.claude && cat .credentials.json", "cd %s/x && cd .. && cat .codex/auth.json" % self.home,
                  "bash -c 'cd ~/.codex && cat auth.json'"]:
            with self.subTest(c=c):
                self.deny(sh(c))
        for cwd, c in [(self.home + "/.codex", "cat auth.json"),
                       (self.home + "/.claude", "cat .credentials.json"),
                       (self.home + "/.local/share/kiro-cli", "cat data.sqlite3"),
                       (self.home, "cat .codex/auth.json")]:
            with self.subTest(cwd=cwd):
                self.deny(self.ev(c, cwd=cwd))
        self.allow(self.ev("cat README.md", cwd=self.root))
        self.allow(sh("cd ~ && cat .bashrc"))

    def test_sign_in_globs(self):
        for c in ["cat ~/.codex/*", "cat ~/.claude/.cred*", "cat $HOME/.local/share/kiro-cli/*",
                  "cat %s/.co*/auth.json" % self.home, "cat ${HOME}/.codex/au?h.json"]:
            with self.subTest(c=c):
                self.deny(sh(c))
        self.allow(sh("cat *.py"))
        self.allow(sh("ls %s/*" % self.root))

    # 4
    def test_attached_short_option_values(self):
        for c in ["git switch -ctask/123", "git checkout -bfeature/x", "git checkout -Bx", "git switch -Cx",
                  "git checkout -tfoo", "git switch -dmain"]:
            with self.subTest(c=c):
                self.deny(sh(c))
        self.allow(sh("git checkout -q main"))

    # 5
    def test_git_dash_c_uses_that_repo(self):
        inner = os.path.join(self.root, "inner")
        make_git(inner, "other")
        self.deny(sh("git -C inner checkout main"))
        self.deny(sh("git -C %s checkout main" % inner))
        self.allow(sh("git -C inner checkout other"))
        self.allow(sh("git -C %s switch other" % inner))
        os.remove(os.path.join(inner, ".git", "HEAD"))
        self.deny(sh("git -C inner checkout other"))

    def test_cd_into_repo_uses_that_repo(self):
        inner = os.path.join(self.root, "inner")
        make_git(inner, "other")
        self.deny(sh("cd inner && git checkout main"))
        self.allow(sh("cd inner && git checkout other"))
        self.deny(sh('cd "$X" && git checkout main'))

    # 6
    def test_unreadable_branch_denies_checkout_without_operands(self):
        for c in ["git checkout", "git switch", "git checkout -q"]:
            with self.subTest(c=c):
                self.deny(sh(c), branch=None)
        self.allow(sh("git checkout"))

    # 7
    def test_force_rule_scope(self):
        self.allow(sh("git grep -f pats.txt"))
        self.allow(sh("git grep -nf pats.txt"))
        self.allow(sh("git log --grep -f"))
        for c in ["git push -f", "git branch -f x", "git clean -fd", "git worktree remove -f x", "git add -f x",
                  "git rm -f x", "git fetch -f", "git submodule update -f", "git mv -f a b", "git checkout -f main",
                  "git switch -f main", "git reset --force", "git log --force", "git grep --force"]:
            with self.subTest(c=c):
                self.deny(sh(c))

    # 8
    def test_malformed_events_denied(self):
        for ev in [{}, {"tool_name": 42, "tool_input": {}}, {"tool_name": ""},
                   {"tool_name": "Bash", "tool_input": None},
                   {"tool_name": "Bash", "tool_input": {}},
                   {"tool_name": "Bash", "tool_input": {"command": 42}},
                   {"tool_name": "Bash", "tool_input": {"command": [1, 2]}},
                   {"tool_name": "Write", "tool_input": {"path": 42}},
                   {"tool_name": "Write", "tool_input": {"paths": [1]}},
                   {"tool_name": "Read", "tool_input": {"file_path": 3.5}},
                   {"tool_name": "Read", "tool_input": {"operations": [{"path": None}]}}]:
            with self.subTest(ev=ev):
                self.deny(ev)

    def test_list_command_is_checked(self):
        self.deny({"tool_name": "Bash", "tool_input": {"command": ["git", "push"]}})
        self.allow({"tool_name": "Bash", "tool_input": {"command": ["git", "status"]}})

    def test_main_exit_2_on_malformed(self):
        for text in ["{}", '{"tool_name": "Bash", "tool_input": null}',
                     '{"tool_name": "Write", "tool_input": {"path": 42}}']:
            with self.subTest(text=text):
                argv = ["--root", self.root, "--home", self.home]
                err = io.StringIO()
                self.assertEqual(guard.main(argv, stdin=io.StringIO(text), stderr=err), 2)
                self.assertTrue(err.getvalue().strip())

    # 9
    def test_trace_failure_denies(self):
        bad = os.path.join(self.tmp, "no", "such", "dir", "trace.log")
        argv = ["--root", self.root, "--home", self.home, "--trace-keys", bad]
        err = io.StringIO()
        code = guard.main(argv, stdin=io.StringIO(json.dumps(sh("git status"))), stderr=err)
        self.assertEqual(code, 2)
        self.assertTrue(err.getvalue().strip())

    # 10
    def test_read_of_unrelated_home_file_allowed(self):
        self.allow({"tool_name": "read", "tool_input": {"path": os.path.join(self.home, ".bashrc")}})
        self.allow({"tool_name": "read", "tool_input": {"operations": [{"mode": "Line", "path": "~/.bashrc"}]}})

    # 11
    def test_unknown_tools_are_checked(self):
        self.deny({"tool_name": "exec_command", "tool_input": {"command": "git commit -m x"}})
        self.deny({"tool_name": "run_it", "tool_input": {"cmd": "git push"}})
        self.deny({"tool_name": "run_it", "tool_input": {"cmd": ["git", "push"]}})
        self.allow({"tool_name": "exec_command", "tool_input": {"command": "git status"}})
        self.deny({"tool_name": "NotebookEdit", "tool_input": {"notebook_path": self.out("n.ipynb")}})
        self.allow({"tool_name": "NotebookEdit",
                    "tool_input": {"notebook_path": os.path.join(self.root, "n.ipynb")}})
        for tool in ["create_file", "move_file", "rename_path", "delete_thing", "apply_patch_v2", "file_edit"]:
            with self.subTest(tool=tool):
                self.deny({"tool_name": tool, "tool_input": {"path": self.out()}})
        self.allow({"tool_name": "@kirocrew-dashboard/session_create",
                    "tool_input": {"agent": "x", "backend": "y"}})
        self.allow({"tool_name": "mcp_thing", "tool_input": {"query": "x"}})


class ReviewRound2Test(Base):
    """Codex review round 2 on e2fbff7, plus the nesting depth fail-open."""

    def out(self, name="o.txt"):
        return os.path.join(self.tmp, "elsewhere", name)

    def ev(self, cmd, cwd=None):
        event = sh(cmd)
        event["cwd"] = cwd or self.root
        return event

    def git_repo(self, path, branch):
        os.makedirs(os.path.join(path, ".git"))
        with open(os.path.join(path, ".git", "HEAD"), "w") as fh:
            fh.write("ref: refs/heads/%s\n" % branch)

    # R2.1
    def test_redirect_attached_to_git_word(self):
        for c in ["git push>push.log", "git push>>push.log", "git push 2>err.log", "git push>/dev/null",
                  "git reset>r.log --hard"]:
            with self.subTest(c=c):
                self.deny(self.ev(c))
        self.allow(self.ev("git status>st.log"))
        self.allow(self.ev("git log --oneline>log.txt 2>&1"))

    # R2.2
    def test_short_value_options_not_force(self):
        for c in ["git log -Sfoo", "git log -1 -Sfoo --format=%h", "git log -Gfix", "git log -Sf",
                  "git log -L1,5:f.py"]:
            with self.subTest(c=c):
                self.allow(self.ev(c))
        for c in ["git log -f", "git log -nf", "git log -qf"]:
            with self.subTest(c=c):
                self.deny(self.ev(c))

    # R2.3
    def test_git_dir_and_work_tree_checkout_denied(self):
        self.git_repo(os.path.join(self.root, "inner"), "feature")
        for c in ["git --git-dir=inner/.git --work-tree=inner checkout main", "git --git-dir inner/.git checkout main",
                  "git --work-tree=inner switch main", "GIT_DIR=inner/.git git checkout main",
                  "GIT_WORK_TREE=inner git switch main", "env GIT_DIR=inner/.git git checkout main"]:
            with self.subTest(c=c):
                self.deny(self.ev(c), branch="main")
        self.allow(self.ev("git checkout main"), branch="main")
        self.allow(self.ev("git --git-dir=inner/.git log --oneline"), branch="main")

    # R2.4
    def test_tee_target_with_attached_redirect(self):
        for c in ["tee %s>/dev/null" % self.out(), "echo x | tee %s>/dev/null" % self.out(),
                  "echo x | tee -a %s 2>/dev/null" % self.out()]:
            with self.subTest(c=c):
                self.deny(self.ev(c))
        self.allow(self.ev("echo x | tee inside.txt>/dev/null"))

    # R2.5
    def test_subshell_cd_does_not_leak(self):
        os.makedirs(os.path.join(self.tmp, "elsewhere"))
        t = self.tmp
        for c in ["cd %s && (cd %s && pwd); echo done > report.txt" % (t, self.root),
                  "cd %s && echo $(cd %s); echo done > report.txt" % (t, self.root),
                  "cd %s && echo `cd %s`; echo done > report.txt" % (t, self.root)]:
            with self.subTest(c=c):
                self.deny(self.ev(c))
        # A cd in a pipeline runs in a subshell, so the parent directory is unknown afterwards.
        self.deny(self.ev("cd %s | true; echo x > r.txt" % self.root, cwd=t))
        self.allow(self.ev("(cd sub && echo x > a.txt); echo y > b.txt"))
        self.allow(self.ev("cd sub && echo x > a.txt"))

    # R2.6
    def test_tool_input_workdir(self):
        tool = "exec_command"
        base = {"cwd": self.root}
        self.deny(dict(base, tool_name=tool, tool_input={"cmd": "echo r > report.txt", "workdir": self.tmp}))
        self.deny(dict(base, tool_name=tool, tool_input={"cmd": "echo r > report.txt", "cwd": self.tmp}))
        self.deny(dict(base, tool_name=tool, tool_input={"cmd": "echo r > report.txt", "workdir": 42}))
        self.allow(dict(base, tool_name=tool, tool_input={"cmd": "echo r > report.txt", "workdir": self.root}))
        self.allow(dict(base, tool_name=tool, tool_input={"cmd": "echo r > report.txt", "workdir": "sub"}))

    # R2.7
    def test_any_tool_path_checked_for_sign_in(self):
        for tool in ["read_file", "view", "open_file", "cat_tool"]:
            for rel in SignInTest.PATHS:
                with self.subTest(tool=tool, rel=rel):
                    self.deny({"tool_name": tool, "tool_input": {"path": "~/" + rel}})
                    self.deny({"tool_name": tool, "tool_input": {"file_path": os.path.join(self.home, rel)}})
        self.allow({"tool_name": "read_file", "tool_input": {"path": os.path.join(self.root, "README.md")}})
        self.allow({"tool_name": "read_file", "tool_input": {"path": "/etc/hostname"}})

    # R2.8
    def test_patch_headers_checked(self):
        def patch(*lines):
            return "*** Begin Patch\n" + "\n".join(lines) + "\n*** End Patch\n"
        out = self.out()
        inside = os.path.join(self.root, "x.txt")
        for p in [patch("*** Add File: " + out, "+x"), patch("*** Update File: " + out, "@@", "-a", "+b"),
                  patch("*** Delete File: " + out), patch("*** Update File: x.txt", "*** Move to: " + out),
                  patch("*** Add File: x.txt", "+x", "*** Add File: " + out, "+y")]:
            with self.subTest(p=p):
                self.deny({"tool_name": "apply_patch", "tool_input": {"patch": p}, "cwd": self.root})
                self.deny({"tool_name": "apply_patch", "tool_input": {"input": p}, "cwd": self.root})
                self.deny({"tool_name": "apply_patch", "tool_input": p, "cwd": self.root})
        ok = patch("*** Add File: " + inside, "+see ~/" + SignInTest.PATHS[1])
        self.allow({"tool_name": "apply_patch", "tool_input": {"patch": ok}, "cwd": self.root})
        self.allow({"tool_name": "apply_patch", "tool_input": ok, "cwd": self.root})
        self.allow({"tool_name": "apply_patch", "tool_input": {"patch": patch("*** Add File: x.txt", "+x")},
                    "cwd": self.root})
        self.deny({"tool_name": "apply_patch", "tool_input": {"patch": "no headers here"}, "cwd": self.root})

    # R2.9
    def test_unusable_write_and_command_inputs(self):
        for ev in [{"tool_name": "exec_command", "tool_input": {"cmd": 42}},
                   {"tool_name": "exec_command", "tool_input": {"command": {"a": 1}}},
                   {"tool_name": "Write", "tool_input": {}},
                   {"tool_name": "Write", "tool_input": {"path": ""}},
                   {"tool_name": "fs_write", "tool_input": {"command": "create", "path": "", "file_text": "x"}},
                   {"tool_name": "delete_file", "tool_input": {}},
                   {"tool_name": "Edit", "tool_input": {"old_string": "a", "new_string": "b"}}]:
            with self.subTest(ev=ev):
                self.deny(ev)
        self.allow({"tool_name": "fs_write",
                    "tool_input": {"command": "create", "path": os.path.join(self.root, "a.md"), "file_text": "x"}})

    # Command substitution inside double quotes still runs.
    def test_substitution_inside_double_quotes(self):
        for c in ['echo "$(git commit -m x)"', 'echo "`git push`"', 'x="a $(git reset --hard) b"',
                  'echo "$(echo "$(git push)")"', 'echo "$(cd %s && echo y > r.txt)"' % self.tmp]:
            with self.subTest(c=c):
                self.deny(self.ev(c))
        for c in ['echo "$(git status)"', "echo '$(git push)'", 'echo "git push"', 'echo "a)b"']:
            with self.subTest(c=c):
                self.allow(self.ev(c))

    # R3.1 Input redirects attached to a git word.
    def test_input_redirect_attached_to_git_word(self):
        for c in ["git push<input.txt", "git commit -F-<msg.txt", "git push<<<x", "git push <in.txt",
                  "git push<>rw.txt"]:
            with self.subTest(c=c):
                self.deny(self.ev(c))
        self.deny(self.ev("echo x <>%s" % self.out()))
        self.allow(self.ev("git apply --check<p.diff"))
        self.allow(self.ev("python3 t.py <in.txt"))

    # R3.2 A cd after && or || may not run, so the directory after it is unknown.
    def test_conditional_cd_makes_base_unknown(self):
        t = self.tmp
        for c in ["cd %s && false && cd %s; echo ok > report.txt" % (t, self.root),
                  "cd %s; false || cd %s; echo ok > report.txt" % (t, self.root),
                  "cd %s; true && cd %s; echo ok > report.txt" % (t, self.root)]:
            with self.subTest(c=c):
                self.deny(self.ev(c))
        self.allow(self.ev("cd sub && echo ok > report.txt"))
        self.allow(self.ev("cd %s && echo ok > report.txt" % self.root, cwd=t))

    # When both possible directories are inside the repo, writes stay allowed, but a later relative
    # cd or a branch switch cannot be judged.
    def test_conditional_cd_inside_repo(self):
        self.allow(self.ev("mkdir -p tests && cd tests && echo x > t.txt"))
        self.allow(self.ev("git status && cd tests && cd %s && echo x > t.txt" % self.root))
        self.deny(self.ev("mkdir -p a && cd a && cd ../.. && echo x > t.txt"))
        self.deny(self.ev("true && cd sub && cd ../../home && cat " + SignInTest.PATHS[1]))
        self.deny(self.ev("true && cd sub && git checkout main"), branch="main")

    # R3.3 Unusable inputs that still exited 0.
    def test_more_unusable_inputs(self):
        for ev in [{"tool_name": "exec_command", "tool_input": {}},
                   {"tool_name": "Bash", "tool_input": {"cmd": []}},
                   {"tool_name": "Bash", "tool_input": {"command": "   "}},
                   {"tool_name": "Read", "tool_input": {"path": {}}},
                   {"tool_name": "Read", "tool_input": {"file_path": []}},
                   {"tool_name": "Read", "tool_input": {}},
                   {"tool_name": "fs_read", "tool_input": {"operations": []}}]:
            with self.subTest(ev=ev):
                self.deny(ev)
        self.allow({"tool_name": "Grep", "tool_input": {"pattern": "x"}})
        self.allow({"tool_name": "Glob", "tool_input": {"pattern": "*.py"}})

    # With the directory unknown, a relative path that ends like a sign-in file is denied.
    def test_signin_read_with_unknown_directory(self):
        codex, kiro = SignInTest.PATHS[1], "kiro-cli/data.sqlite3"
        for c in ['cd "$X" && cat ' + codex, "cat $X/" + codex, "cat ${X}/" + codex, "cd - && cat " + kiro,
                  'cd "$X" && cat ' + codex.split("/")[1], "true && cd .. && cat " + codex]:
            with self.subTest(c=c):
                self.deny(self.ev(c))
        for c in ['cd "$X" && ls', 'cd "$X" && ls *', "cat $X/notes.md", "echo $PATH"]:
            with self.subTest(c=c):
                self.allow(self.ev(c))

    # R4.1 Commands after && run only if the cd ran, so a cd into the repo holds for the rest of the chain.
    def test_cd_into_repo_holds_for_its_and_chain(self):
        t, r = self.tmp, self.root
        for c in ["test -d %s && cd %s && python3 -m unittest > results.txt" % (r, r),
                  "true && cd %s && echo x > a.txt && echo y > b.txt" % r,
                  "true && cd %s && (echo x > a.txt)" % r]:
            with self.subTest(c=c):
                self.allow(self.ev(c, cwd=t))
        for c in ["test -d %s && cd %s; echo x > a.txt" % (r, r), "true && cd %s || echo x > a.txt" % r,
                  "true && cd %s && true; echo x > a.txt" % r]:
            with self.subTest(c=c):
                self.deny(self.ev(c, cwd=t))

    # R4.2 to R4.4 More unusable inputs.
    def test_unusable_inputs_round4(self):
        for ev in [{"tool_name": "Bash", "tool_input": {"cmd": [""]}},
                   {"tool_name": "Bash", "tool_input": {"cmd": ["  ", "x"]}},
                   {"tool_name": "Read", "tool_input": {"paths": ["README.md", {}]}},
                   {"tool_name": "Bash", "cwd": [], "tool_input": {"cmd": "git status"}},
                   {"tool_name": "Bash", "cwd": 5, "tool_input": {"cmd": "git status"}},
                   {"tool_name": "Bash", "cwd": "", "tool_input": {"cmd": "git status"}}]:
            with self.subTest(ev=ev):
                self.deny(ev)
        self.allow({"tool_name": "Bash", "cwd": None, "tool_input": {"cmd": "git status"}})
        self.allow({"tool_name": "Bash", "tool_input": {"cmd": ["git", "status"]}})

    def test_main_denies_wrong_cwd_type(self):
        err = io.StringIO()
        rc = guard.main(["--root", self.root, "--home", self.home],
                        io.StringIO(json.dumps({"tool_name": "Bash", "cwd": [], "tool_input": {"cmd": "ls"}})), err)
        self.assertEqual(rc, 2)
        self.assertTrue(err.getvalue().strip())

    # R5.1 and R5.2 A cd can fail or be skipped, and the shell goes on in the old directory.
    def test_failed_or_skipped_cd_keeps_old_directory_possible(self):
        os.makedirs(os.path.join(self.root, "tests"))
        t, r = self.tmp, self.root
        for c, cwd in [("test -d missing && cd tests; python3 -m unittest > ../results.txt", r),
                       ("cd %s/missing; python3 -m unittest > results.txt" % r, t),
                       ("cd %s; echo x > a.txt" % r, t),
                       ("false || cd %s && echo x > a.txt" % r, t),
                       ("cd %s; cd tests && echo x > a.txt" % t, r),
                       ("cd tests; echo x > ../out.txt", r)]:
            with self.subTest(c=c):
                self.deny(self.ev(c, cwd=cwd))
        for c in ["cd tests; python3 -m unittest > out.txt", "cd tests && echo x > ../out.txt"]:
            with self.subTest(c=c):
                self.allow(self.ev(c, cwd=r))

    # R5.3 An && chain continues across a newline.
    def test_and_chain_continues_across_newline(self):
        t, r = self.tmp, self.root
        self.allow(self.ev("test -d %s && cd %s &&\npython3 -m unittest > results.txt" % (r, r), cwd=t))
        self.allow(self.ev("cd %s &&\n  echo x > a.txt" % r, cwd=t))
        self.deny(self.ev("git status &&\ngit push"))

    # R5.4 A comment is not a command.
    def test_comment_is_not_a_command(self):
        for c in ["python3 -m unittest # git commit is handled separately", "# git push\nls",
                  "ls  #git reset --hard"]:
            with self.subTest(c=c):
                self.allow(self.ev(c))
        for c in ["echo a#b; git push", "echo '# x'; git push", "ls # c\ngit push", "echo ${#x}; git push"]:
            with self.subTest(c=c):
                self.deny(self.ev(c))

    # R5.5 A value option consumes the next word.
    def test_value_option_consumes_force_word(self):
        for c in ["git grep -e --force", "git grep -e -f", "git log --grep --force", "git log --grep=--force"]:
            with self.subTest(c=c):
                self.allow(self.ev(c))
        self.deny(self.ev("git push --force"))
        self.deny(self.ev("git log --force"))

    # R5.6 An unbalanced quote is a parse error and denies.
    def test_unbalanced_quote_denies(self):
        for cmd in ["git status '", 'echo "a', "ls 'x"]:
            with self.subTest(cmd=cmd):
                self.deny({"tool_name": "Bash", "tool_input": {"cmd": cmd}})

    # R5.7 A tool name that normalizes to nothing denies.
    def test_empty_normalized_tool_name_denies(self):
        for name in ["Bash/", "/", "mcp__", "a/"]:
            with self.subTest(name=name):
                self.deny({"tool_name": name, "tool_input": {"cmd": ""}})

    # Heredoc bodies are file content, not commands, unless a shell reads them.
    def test_heredoc_body(self):
        for c in ["cat <<EOF > a.md\ngit push\nit's fine\nEOF", "cat <<'EOF' > a.md\n$(git push)\nEOF",
                  "cat <<-EOF > a.md\n\tgit push\n\tEOF\nls"]:
            with self.subTest(c=c):
                self.allow(self.ev(c))
        for c in ["bash <<EOF\ngit push\nEOF", "cat <<EOF > a.md\nx\nEOF\ngit push",
                  "cat <<EOF > %s\nx\nEOF" % self.out()]:
            with self.subTest(c=c):
                self.deny(self.ev(c))

    # R6.1 A here-string is not a heredoc.
    def test_here_string_does_not_hide_next_line(self):
        self.deny(self.ev("cat <<< hello\npython3 -m unittest > %s" % self.out()))
        self.deny(self.ev("cat <<<hello\ngit push"))
        self.allow(self.ev("python3 t.py <<< hello"))

    # R6.2 An unquoted heredoc body still runs $( ) and backticks.
    def test_unquoted_heredoc_body_substitutions(self):
        for c in ["cat <<EOF > report.md\n$(python3 -m unittest 2>%s)\nEOF" % self.out(),
                  "cat <<EOF > report.md\n`git push`\nEOF"]:
            with self.subTest(c=c):
                self.deny(self.ev(c))
        self.allow(self.ev("cat <<'EOF' > report.md\n$(git push)\nEOF"))
        self.allow(self.ev("cat <<EOF > report.md\n$(date)\nEOF"))

    # R6.3 A cd inside if, while or for may or may not run.
    def test_cd_inside_control_flow(self):
        t = self.tmp
        for c in ["if [ -d %s ]; then cd %s; fi\npython3 -m unittest > results.txt" % (t, t),
                  "if true; then cd sub; else cd %s; fi; echo x > r.txt" % t,
                  "for i in 1 2 3; do cd ..; done; echo x > r.txt",
                  "if true; then cd %s; fi; cat %s" % (self.home, SignInTest.PATHS[1])]:
            with self.subTest(c=c):
                self.deny(self.ev(c))
        self.allow(self.ev("if [ -d sub ]; then cd sub; fi; echo x > r.txt"))

    # R6.4 Only a command word decides that a heredoc body is code.
    def test_heredoc_code_only_for_command_words(self):
        self.allow(self.ev("mkdir -p examples/bash && cat > examples/bash/README.md <<'EOF'\nIt's a shell.\nEOF"))
        self.allow(self.ev("cat > run.sh <<'EOF'\ngit push\nEOF"))
        self.deny(self.ev("FOO=1 bash <<'EOF'\ngit push\nEOF"))
        self.deny(self.ev("cat x | sh <<'EOF'\ngit push\nEOF"))

    # R6.5 cd ... || exit stops the shell when the cd fails.
    def test_cd_or_exit(self):
        os.makedirs(os.path.join(self.root, "tests"))
        for c in ["cd tests || exit 1\npython3 -m unittest > ../results.txt", "cd tests || exit; echo x > ../r.txt"]:
            with self.subTest(c=c):
                self.allow(self.ev(c))
        # return at the top level of bash -c reports an error and the shell goes on.
        for c in ["cd tests || echo no; echo x > ../r.txt", "cd tests || return 1; echo x > ../r.txt"]:
            with self.subTest(c=c):
                self.deny(self.ev(c))

    # R6.6 A brace group opened after && runs only if the cd ran.
    # R8.1 env -C or --chdir starts the child command in another directory.
    def test_env_chdir_moves_child(self):
        os.makedirs(os.path.join(self.root, "tests"))
        t = self.tmp
        for c in ["env -C %s sh -c 'pwd > location.txt'" % t, "env --chdir=%s sh -c 'echo x > a.txt'" % t,
                  "env --chdir %s bash -c 'echo x > a.txt'" % t, "env -C%s sh -c 'echo x > a.txt'" % t,
                  "env -C %s tee a.txt" % t, "env -C tests sh -c 'echo x > ../../a.txt'"]:
            with self.subTest(c=c):
                self.deny(self.ev(c))
        self.allow(self.ev("env -C tests sh -c 'echo x > a.txt'"))
        self.allow(self.ev("env -C tests python3 -m unittest > results.txt"))

    # R8.2 builtin cd, command cd and VAR=x cd change the shell's directory too.
    def test_prefixed_cd(self):
        os.makedirs(os.path.join(self.root, "tests"))
        t = self.tmp
        for c in ["builtin cd %s && pwd > location.txt" % t, "command cd %s; echo x > a.txt" % t,
                  "FOO=1 cd %s; echo x > a.txt" % t, "builtin cd tests && echo x > ../../a.txt"]:
            with self.subTest(c=c):
                self.deny(self.ev(c))
        self.allow(self.ev("builtin cd tests && echo x > ../a.txt"))

    def test_brace_group_after_cd(self):
        self.allow(self.ev("cd tests && {\npython3 -m unittest > ../results.txt\n}"))
        self.deny(self.ev("cd tests && {\necho x > ../../r.txt\n}"))

    # R6.7 Switching to the current branch from either possible directory of the same repo.
    def test_switch_same_branch_from_possible_dirs(self):
        self.git_repo(self.root, "iac-696-guard")
        os.makedirs(os.path.join(self.root, "tests"))
        self.allow(self.ev("cd tests; git switch iac-696-guard"), branch="iac-696-guard")
        self.git_repo(os.path.join(self.root, "inner"), "other")
        self.deny(self.ev("cd inner; git switch iac-696-guard"), branch="iac-696-guard")

    # R6.8 and R6.9 Incomplete commands deny.
    def test_incomplete_commands_deny(self):
        for cmd in ["git status &&", "ls ||", "ls |", "python3 -m unittest >", "echo x >>", "echo x 2>"]:
            with self.subTest(cmd=cmd):
                self.deny({"tool_name": "Bash", "tool_input": {"cmd": cmd}})

    # R7.2 Any shell syntax error denies, checked with bash -n (which runs nothing).
    def test_syntax_errors_deny(self):
        for cmd in ["git status && || true", "(git status", "if true; then git status", "cat <", "for x in; do",
                    "echo $(ls", "case x in"]:
            with self.subTest(cmd=cmd):
                allow, reason = self.decide({"tool_name": "Bash", "tool_input": {"cmd": cmd}})
                self.assertFalse(allow)
                self.assertTrue(reason)
        marker = os.path.join(self.root, "ran.txt")
        self.deny({"tool_name": "Bash", "tool_input": {"cmd": "touch %s; (" % marker}})
        self.assertFalse(os.path.exists(marker), "the syntax check must not run the command")
        self.allow({"tool_name": "Bash", "tool_input": {"cmd": "if true; then echo ok; fi"}})

    # R7.3 Invalid JSON constants in the hook input deny.
    def test_main_denies_nan(self):
        for text in ['{"tool_name": "Bash", "tool_input": {"cmd": "pwd"}, "x": NaN}',
                     '{"tool_name": "Bash", "tool_input": {"cmd": "pwd"}, "x": Infinity}']:
            with self.subTest(text=text):
                err = io.StringIO()
                self.assertEqual(guard.main(["--root", self.root, "--home", self.home], io.StringIO(text), err), 2)
                self.assertTrue(err.getvalue().strip())

    # Nesting past the depth limit must deny, not allow.
    def test_deep_nesting_denied(self):
        import shlex
        c = "git push"
        for _ in range(8):
            c = "bash -c " + shlex.quote(c)
        self.deny(self.ev(c))
        self.allow(self.ev("bash -c " + shlex.quote("bash -c " + shlex.quote("git status"))))


class FailOpenTest(Base):
    """IAC-697: shell calls with no command, display titles that write, unrecognized tools with a path."""

    def out(self, name="o.txt"):
        return os.path.join(self.tmp, "elsewhere", name)

    def test_terminal_with_no_command_denies(self):
        for ev in [{"tool_name": "Terminal", "tool_input": {}},
                   {"tool_name": "Terminal"},
                   {"tool_name": "Terminal", "tool_input": None},
                   {"tool_name": "Terminal", "tool_input": {"command": "  "}}]:
            with self.subTest(ev=ev):
                allow, reason = self.decide(ev)
                self.assertFalse(allow)
                self.assertIn("could not read the command", reason)
        self.allow({"tool_name": "Terminal", "tool_input": {"command": "git status"}})
        self.deny({"tool_name": "Terminal", "tool_input": {"command": "git push"}})

    def test_display_titles_that_write_are_checked(self):
        inside = os.path.join(self.root, "sub", "a.txt")
        for title in ["Replace in File", "Creating s2.txt", "Write File", "Deleting a.txt"]:
            with self.subTest(title=title):
                self.deny({"tool_name": title, "tool_input": {"path": self.out()}})
                self.deny({"tool_name": title, "tool_input": {"file_path": "/tmp/x.txt"}})
                self.allow({"tool_name": title, "tool_input": {"path": inside}})
        self.deny({"tool_name": "Replace in File", "tool_input": {"path": "../escape.txt"}})

    def test_display_title_with_path_in_it(self):
        # The path in the title must not turn "Creating" into a read, or hide the verb behind a slash.
        self.deny({"tool_name": "Creating /tmp/x.txt", "tool_input": {"path": self.out()}})
        self.allow({"tool_name": "Read file '/etc/hostname'", "tool_input": {"path": "/etc/hostname"}})
        self.allow({"tool_name": "Read file '%s'" % os.path.join(self.root, "README.md"),
                    "tool_input": {"path": os.path.join(self.root, "README.md")}})

    def test_unrecognized_tool_with_path_is_checked_as_write(self):
        for tool in ["zap_file", "Frobnicate", "mcp__thing__sync"]:
            for key in ["path", "file_path", "filepath", "file", "paths"]:
                val = [self.out()] if key == "paths" else self.out()
                with self.subTest(tool=tool, key=key):
                    self.deny({"tool_name": tool, "tool_input": {key: val}})
        self.allow({"tool_name": "zap_file", "tool_input": {"path": os.path.join(self.root, "a.txt")}})
        self.deny({"tool_name": "zap_file", "tool_input": {"path": "~/.codex/auth.json"}})

    def test_reads_stay_allowed(self):
        for tool in ["read_file", "view", "Read", "fs_read", "Grep", "Glob"]:
            with self.subTest(tool=tool):
                self.allow({"tool_name": tool, "tool_input": {"path": os.path.join(self.root, "README.md")}})
        self.allow({"tool_name": "read_file", "tool_input": {"path": "/etc/hostname"}})

    def test_tools_without_a_path_stay_allowed(self):
        self.allow({"tool_name": "Frobnicate", "tool_input": {"query": "x"}})
        self.allow({"tool_name": "Frobnicate", "tool_input": {}})
        self.allow({"tool_name": "Creating s2.txt", "tool_input": {}})

    def test_cd_reason_names_the_cause_and_the_fix(self):
        event = sh('cd "$X"; echo x > a.txt')
        event["cwd"] = self.root
        allow, reason = self.decide(event)
        self.assertFalse(allow)
        self.assertIn("earlier cd that may fail", reason)
        self.assertIn("&&", reason)
        self.assertIn("absolute path", reason)

    def test_pathless_write_denies(self):
        # A write that names no target in its input or its title cannot be checked, so it denies.
        for ev in [{"tool_name": "Replace in File", "tool_input": {"old_str": "a", "new_str": "b"}},
                   {"tool_name": "save_note", "tool_input": {"text": "x"}},
                   {"tool_name": "Write File", "tool_input": {"content": "x"}},
                   {"tool_name": "Deleting things", "tool_input": {}}]:
            with self.subTest(ev=ev):
                allow, reason = self.decide(ev)
                self.assertFalse(allow)
                self.assertIn("could not read a target path", reason)
        # A path in the title is checked when the input names none.
        self.allow({"tool_name": "Creating s2.txt", "tool_input": {"content": "x"}})
        self.deny({"tool_name": "Creating %s" % self.out(), "tool_input": {"content": "x"}})

    def test_codex_replay_events_deny(self):
        # The events Codex's review replay showed as allowed.
        allow, reason = self.decide({"tool_name": "Creating /tmp/outside.txt", "tool_input": {}})
        self.assertFalse(allow)
        self.assertIn("outside the repo", reason)
        for ev in [{"tool_name": "Replace in File", "tool_input": {"old_str": "a", "new_str": "b"}},
                   {"tool_name": "zap_file", "tool_input": {"path": None}},
                   {"tool_name": "zap_file", "tool_input": {"paths": []}},
                   {"tool_name": "zap_file", "tool_input": "opaque"}]:
            with self.subTest(ev=ev):
                self.deny(ev)

    def test_unknown_tool_with_unreadable_path_denies(self):
        for tool_input in [{"path": None}, {"path": ""}, {"path": "  "}, {"paths": []}, {"path": 42},
                           {"file_path": ["a", 3]}, "opaque", None, ["a.txt"]]:
            with self.subTest(tool_input=tool_input):
                self.deny({"tool_name": "zap_file", "tool_input": tool_input})
        self.deny({"tool_name": "zap_file"})

    def test_git_write_reason_names_the_pr_flow(self):
        allow, reason = self.decide(sh("git commit -m x"))
        self.assertFalse(allow)
        self.assertIn("PR flow", reason)
        self.assertNotIn("Claude Code", reason)

    NAMESPACED = ["@kirocrew-dashboard/save_file", "mcp__fs__create_file", "@srv/get_and_save",
                  "mcp__notes__write_note"]

    def test_namespaced_write_word_tool_with_path_outside_denies(self):
        for tool in self.NAMESPACED:
            for key in ["path", "file_path", "paths"]:
                val = [self.out()] if key == "paths" else self.out()
                with self.subTest(tool=tool, key=key):
                    allow, reason = self.decide({"tool_name": tool, "tool_input": {key: val}})
                    self.assertFalse(allow)
                    self.assertIn("outside the repo", reason)
            with self.subTest(tool=tool, inside=True):
                self.allow({"tool_name": tool, "tool_input": {"path": os.path.join(self.root, "a.txt")}})

    def test_namespaced_write_word_tool_with_unreadable_path_denies(self):
        for tool in self.NAMESPACED:
            for tool_input in [{"path": None}, {"path": ""}, {"path": 42}, {"file_path": ["a", 3]},
                               {"paths": []}]:
                with self.subTest(tool=tool, tool_input=tool_input):
                    self.deny({"tool_name": tool, "tool_input": tool_input})

    def test_namespaced_tool_with_no_path_key_is_allowed(self):
        # Option A: a namespaced tool is a write only when it carries a known path key.
        self.allow({"tool_name": "@kirocrew-dashboard/session_create",
                    "tool_input": {"agent": "x", "backend": "y"}})
        self.allow({"tool_name": "mcp__notes__write_note", "tool_input": {"text": "x"}})

    def test_write_word_beats_read_word(self):
        for tool in ["get_and_save", "read_and_write", "fetch_then_edit", "Saving notes.md"]:
            with self.subTest(tool=tool):
                self.deny({"tool_name": tool, "tool_input": {"path": self.out()}})
                self.deny({"tool_name": tool, "tool_input": {"file_path": "/tmp/x.txt"}})
                self.allow({"tool_name": tool, "tool_input": {"path": os.path.join(self.root, "a.txt")}})


class GlobExpansionTest(Base):
    """IAC-720 round 4: a glob operand is expanded and every match is checked as a sign-in path."""

    def make_signin(self):
        kiro = os.path.join(self.home, ".local", "share", "kiro-cli")
        os.makedirs(kiro)
        with open(os.path.join(kiro, "fake.json"), "w") as fh:
            fh.write("{}")
        os.makedirs(os.path.join(self.home, ".codex"))
        auth = os.path.join(self.home, ".codex", "auth.json")
        with open(auth, "w") as fh:
            fh.write("{}")
        return kiro, auth

    def test_glob_through_symlink_to_signin_folder_denied(self):
        kiro, _ = self.make_signin()
        os.symlink(kiro, os.path.join(self.root, "cache"))
        for c in ["cat ca*/fake.json", "cat cache*/fake.*", "cat [c]ache/*", "cat c?che/fake.json"]:
            with self.subTest(c=c):
                self.deny(sh(c))

    def test_glob_to_hard_link_of_signin_file_denied(self):
        _, auth = self.make_signin()
        os.link(auth, os.path.join(self.root, "cached-auth"))
        self.deny(sh("cat cached-auth"))
        self.deny(sh("cat cached-*"))
        self.deny(sh("cat cached-?uth"))

    def test_plain_glob_without_alias_allowed(self):
        self.make_signin()
        with open(os.path.join(self.root, "a.txt"), "w") as fh:
            fh.write("x")
        os.makedirs(os.path.join(self.root, "sub"))
        self.allow(sh("cat *.txt"))
        self.allow(sh("cat s*/*"))
        self.allow(sh("ls [a-z]*"))

    def test_glob_over_cap_denied(self):
        for i in range(guard.MAX_GLOB_MATCHES + 1):
            open(os.path.join(self.root, "f%d.txt" % i), "w").close()
        allow, reason = self.decide(sh("cat f*.txt"))
        self.assertFalse(allow)
        self.assertIn("matches more than", reason)

    def test_glob_at_cap_allowed(self):
        for i in range(guard.MAX_GLOB_MATCHES):
            open(os.path.join(self.root, "g%d.txt" % i), "w").close()
        self.allow(sh("cat g*.txt"))

    def make_loop(self, n=3):
        """root holds n symlinks back to root, so every extra wildcard component multiplies the walk."""
        for i in range(n):
            os.symlink(self.root, os.path.join(self.root, "l%d" % i))

    def test_branching_walk_over_injected_entry_budget_denied(self):
        self.make_loop()
        with mock.patch.object(guard, "MAX_GLOB_ENTRIES", 100, create=True):
            allow, reason = self.decide(sh("cat " + "*/" * 6 + "nomatch"))
        self.assertFalse(allow)
        self.assertIn("too many to check", reason)

    def test_branching_walk_over_default_entry_budget_denied(self):
        self.make_loop()
        allow, reason = self.decide(sh("cat " + "*/" * 10 + "nomatch"))
        self.assertFalse(allow)
        self.assertIn("too many to check", reason)

    def test_walk_over_injected_time_budget_denied(self):
        os.makedirs(os.path.join(self.root, "sub"))
        with mock.patch.object(guard, "GLOB_SECONDS", 0, create=True):
            allow, reason = self.decide(sh("cat s*/*"))
        self.assertFalse(allow)
        self.assertIn("too many to check", reason)

    def make_wide(self, names=("a", "b", "c"), count=20):
        for name in names:
            os.makedirs(os.path.join(self.root, name))
            for i in range(count):
                open(os.path.join(self.root, name, "f%d" % i), "w").close()

    def test_entry_budget_is_shared_across_operands(self):
        self.make_wide()
        with mock.patch.object(guard, "MAX_GLOB_ENTRIES", 30, create=True):
            self.allow(sh("cat a/*"))
            allow, reason = self.decide(sh("cat a/* b/*"))
        self.assertFalse(allow)
        self.assertIn("too many to check", reason)

    def test_entry_budget_is_shared_across_segments_and_nested_analysis(self):
        self.make_wide()
        with mock.patch.object(guard, "MAX_GLOB_ENTRIES", 30, create=True):
            for c in ["cat a/*; cat b/*", "echo $(cat a/*) $(cat b/*)", "cat a/* && bash -c 'cat b/*'",
                      "(cat a/*) | cat b/*"]:
                with self.subTest(c=c):
                    allow, reason = self.decide(sh(c))
                    self.assertFalse(allow)
                    self.assertIn("too many to check", reason)

    def test_time_budget_is_shared_across_operands(self):
        self.make_wide(("a", "b"), 2)

        class Clock:
            now = 0.0

            @classmethod
            def monotonic(cls):
                cls.now += 0.6
                return cls.now

        self.allow(sh("cat a/*"))
        Clock.now = 0.0
        with mock.patch.object(guard, "time", Clock):
            self.allow(sh("cat a/*"))
            Clock.now = 0.0
            allow, reason = self.decide(sh("cat a/* b/*"))
        self.assertFalse(allow)
        self.assertIn("too many to check", reason)

    def test_git_write_denied_before_any_glob_expansion(self):
        self.make_wide()
        with mock.patch.object(guard, "MAX_GLOB_ENTRIES", 0, create=True):
            allow, reason = self.decide(sh("cat a/* b/*; git push"))
            self.assertFalse(allow)
            self.assertIn("git write", reason)
            self.assertNotIn("too many", reason)

    def test_outside_write_denied_before_any_glob_expansion(self):
        self.make_wide()
        with mock.patch.object(guard, "MAX_GLOB_ENTRIES", 0, create=True):
            allow, reason = self.decide(sh("cat a/* > /tmp/x"))
        self.assertFalse(allow)
        self.assertIn("write outside repo", reason)

    def test_posix_class_operand_denied(self):
        kiro, _ = self.make_signin()
        os.symlink(kiro, os.path.join(self.root, "cache"))
        for c in ["cat ca[[:alpha:]]*/fake.json", "cat docs/[[:upper:]]*.md", "cat a[[=b=]]c",
                  "cat a[[.hyphen.]]c", "cat a[![:digit:]]"]:
            with self.subTest(c=c):
                allow, reason = self.decide(sh(c))
                self.assertFalse(allow)
                self.assertIn("character class", reason)

    def test_plain_bracket_expression_still_allowed(self):
        self.make_signin()
        self.allow(sh("ls [a-z]* [!x]y []]z"))

    def test_walk_within_budget_allowed(self):
        os.makedirs(os.path.join(self.root, "sub"))
        with mock.patch.object(guard, "MAX_GLOB_ENTRIES", 100, create=True):
            self.allow(sh("cat s*/*"))

    def test_glob_then_dotdot_through_symlink_denied(self):
        kiro, _ = self.make_signin()
        os.symlink(kiro, os.path.join(self.root, "cache"))
        for c in ["cat ca*/../kiro-cli/fake.json", "cat cache/../kiro-cli/fake.json",
                  "cat c?che/../kiro-cli/fake.*", "cat ./ca*/../kiro-cli/*"]:
            with self.subTest(c=c):
                self.deny(sh(c))

    def test_dotdot_without_symlink_stays_allowed(self):
        self.make_signin()
        os.makedirs(os.path.join(self.root, "sub"))
        with open(os.path.join(self.root, "a.txt"), "w") as fh:
            fh.write("x")
        self.allow(sh("cat su*/../a.txt"))
        self.allow(sh("cat sub/../a.txt"))

    def test_glob_character_in_cwd_is_literal(self):
        _, auth = self.make_signin()
        cwd = os.path.join(self.root, "reports[1]")
        os.makedirs(cwd)
        os.link(auth, os.path.join(cwd, "cached-auth"))
        for c in ["cat cached-*", "cat cached-?uth"]:
            with self.subTest(c=c):
                event = sh(c)
                event["cwd"] = cwd
                self.deny(event)

    def test_plain_glob_in_cwd_with_glob_character_allowed(self):
        self.make_signin()
        cwd = os.path.join(self.root, "reports[1]")
        os.makedirs(cwd)
        with open(os.path.join(cwd, "a.txt"), "w") as fh:
            fh.write("x")
        event = sh("cat *.txt")
        event["cwd"] = cwd
        self.allow(event)

    def test_hidden_files_need_a_dot(self):
        _, auth = self.make_signin()
        os.link(auth, os.path.join(self.root, ".hidden-auth"))
        self.allow(sh("cat *-auth"))
        self.deny(sh("cat .hidden-*"))


class ShellShapeTest(Base):
    """IAC-724: a call whose input holds a command string is a shell call, whatever its tool name."""
    NAMES = ["read", "fs_read", "Read", "List Directory", "shell", "Terminal", "anything"]

    def kas(self, name, command, cwd=None):
        return {"tool_name": name, "cwd": self.root,
                "tool_input": {"command": command, "description": "d", "cwd": cwd or self.root,
                               "run_in_background": False}}

    def test_status_allowed_under_every_name(self):
        for name in self.NAMES:
            with self.subTest(name=name):
                self.allow(self.kas(name, "git status --short"))

    def test_git_push_denied_under_every_name(self):
        for name in self.NAMES:
            with self.subTest(name=name):
                allow, reason = self.decide(self.kas(name, "git push origin HEAD"))
                self.assertFalse(allow)
                self.assertNotIn("names no file", reason)

    def test_write_outside_denied_under_every_name(self):
        for name in self.NAMES:
            with self.subTest(name=name):
                self.deny(self.kas(name, "echo x > /private/tmp/crosscheck-x"))

    def test_tool_input_cwd_outside_roots_denies_relative_write(self):
        for name in self.NAMES:
            with self.subTest(name=name):
                self.deny(self.kas(name, "echo x > rel.txt", cwd=self.tmp))
                self.allow(self.kas(name, "echo x > rel.txt", cwd=self.root))

    def test_bad_tool_input_cwd_denied(self):
        ev = self.kas("read", "git status")
        ev["tool_input"]["cwd"] = ""
        self.deny(ev)

    def test_explicit_path_key_still_checked(self):
        ev = self.kas("fs_read", "git status")
        ev["tool_input"]["path"] = self.home + "/.codex/auth.json"
        self.deny(ev)

    def test_read_without_command_unchanged(self):
        self.allow({"tool_name": "read", "tool_input": {"path": self.root + "/a.md"}})
        for ev in [{"tool_name": "read", "tool_input": {"mode": "Line"}},
                   {"tool_name": "fs_read", "tool_input": {"command": "", "cwd": self.root}},
                   {"tool_name": "Read", "tool_input": {}}]:
            with self.subTest(ev=ev):
                allow, reason = self.decide(ev)
                self.assertFalse(allow)
                self.assertIn("the read names no file", reason)


class ShellShapeWriteTest(Base):
    """IAC-724 round 1: a write-named call that carries a command gets the shell analysis and every write check."""
    WRITE_NAMES = ["write", "fs_write", "Replace in File", "Creating {}"]

    def ev(self, name, target=None, command="true", **extra):
        tool_input = {"command": command, "content": "x"}
        tool_input.update(extra)
        if target:
            tool_input["path"] = target
        return {"tool_name": name, "cwd": self.root, "tool_input": tool_input}

    def test_title_path_outside_with_command_denied(self):
        self.deny({"tool_name": "Creating /tmp/outside.txt",
                   "tool_input": {"command": "true", "content": "x"}})

    def test_title_signin_path_with_command_denied(self):
        self.deny({"tool_name": "Creating " + self.home + "/.codex/auth.json",
                   "tool_input": {"command": "true", "content": "x"}})

    def test_no_target_with_command_denied(self):
        for name in self.WRITE_NAMES:
            with self.subTest(name=name):
                allow, reason = self.decide(self.ev(name.replace("{}", "")))
                self.assertFalse(allow)
                self.assertIn("could not read a target path", reason)

    def test_write_inside_root_with_command_allowed(self):
        for name in self.WRITE_NAMES:
            with self.subTest(name=name):
                self.allow(self.ev(name.replace("{}", "a.md"), self.root + "/a.md"))

    def test_write_with_command_still_shell_checked(self):
        for name in self.WRITE_NAMES:
            with self.subTest(name=name):
                self.deny(self.ev(name.replace("{}", "a.md"), self.root + "/a.md", command="git push origin HEAD"))


if __name__ == "__main__":
    unittest.main()
