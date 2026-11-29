#!/bin/bash
# Tests for the gate, the secret scan and the commit-msg hook, on throwaway git repos.
# Run from the repo root on the Mac: bash local-ci/gate.test.sh
# Needs bash, git and a POSIX userland. Docker is replaced by a stub, so nothing runs in a container.
set -u

here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d "${TMPDIR:-/tmp}/crosscheck-gate-test.XXXXXX") || exit 1
trap 'rm -rf "$work"' EXIT
pass=0 fail=0

ok() { pass=$((pass + 1)); echo "ok   $1"; }
bad() { fail=$((fail + 1)); echo "FAIL $1"; }
expect_exit() { # name want got; on a failed gate case, show the gate's output
  if [ "$2" = "$3" ]; then ok "$1"; else
    bad "$1 (wanted exit $2, got $3)"
    case "$1" in *gate*) [ -f "$work/out.txt" ] && sed 's/^/     /' "$work/out.txt" ;; esac
  fi
}
expect_fail() { # name check: the gate exits 1 and names that check as failed
  expect_exit "$1" 1 "$rc"
  if grep -q "^FAIL $2" "$work/out.txt"; then ok "  $1: FAIL $2"; else bad "  $1: no FAIL $2 line"; sed 's/^/     /' "$work/out.txt"; fi
}
expect_line() { # name pattern file
  if grep -q -E "$2" "$3"; then ok "$1"; else bad "$1 (no line matching '$2')"; sed 's/^/     /' "$3"; fi
}

# A stub docker that records each call and exits with $STUB_DOCKER_EXIT.
mkdir -p "$work/bin"
cat > "$work/bin/docker" <<'EOF'
#!/bin/bash
echo "$*" >> "$STUB_DOCKER_LOG"
exit "${STUB_DOCKER_EXIT:-0}"
EOF
chmod +x "$work/bin/docker"
export STUB_DOCKER_LOG="$work/docker.log"
export GATE_DOCKER="$work/bin/docker"
export GATE_INNER=1

# A fake GitHub token, built at run time so this file never holds one.
fake_ghp="ghp_$(printf 'A%.0s' $(seq 36))"

n=0
new_repo() { # make a repo holding the scripts under test, with one good commit
  n=$((n + 1))
  r="$work/repo$n"
  mkdir -p "$r"
  git -C "$r" init -q -b main
  git -C "$r" config user.name "Pavan Aripakula"
  git -C "$r" config user.email "36963345+pvnarp@users.noreply.github.com"
  mkdir -p "$r/local-ci" "$r/.githooks" "$r/.kiro/steering"
  cp "$here/local-ci/gate.sh" "$here/local-ci/secret-scan.sh" "$r/local-ci/"
  cp "$here/.githooks/commit-msg" "$r/.githooks/"
  cp "$here/.gitignore" "$r/.gitignore"
  echo "steering" > "$r/.kiro/steering/a.md"
  git -C "$r" add -A
  git -C "$r" commit -q -m "Start the test repo (IAC-1)"
  : > "$STUB_DOCKER_LOG"
}
commit_all() { # repo subject
  git -C "$1" add -A
  git -C "$1" commit -q -m "$2"
}
run_gate() { # repo -> exit code in $rc, output in $out
  out="$work/out.txt"
  (cd "$1" && bash local-ci/gate.sh) > "$out" 2>&1
  rc=$?
}

# 1. The baseline repo passes.
new_repo; run_gate "$r"
expect_exit "a clean repo passes the gate" 0 "$rc"

# 2. A nested local/ folder under .kiro is not hidden by .gitignore.
new_repo; echo "local/" >> "$r/.gitignore"; mkdir -p "$r/.kiro/specs/local"; echo x > "$r/.kiro/specs/local/tasks.md"
git -C "$r" add -f -A; git -C "$r" commit -q -m "Add a nested spec folder (IAC-1)"; run_gate "$r"
expect_fail "a .kiro path matched by .gitignore fails the gate" kiro

# 3. Ignoring .kiro itself fails the gate.
new_repo; echo ".kiro/" >> "$r/.gitignore"; commit_all "$r" "Ignore kiro (IAC-1)"; run_gate "$r"
expect_fail "ignoring .kiro fails the gate" kiro

# 4. The staged scan outside a git repo is an error, not a pass.
mkdir -p "$work/nogit"
(cd "$work/nogit" && bash "$here/local-ci/secret-scan.sh" --staged) >/dev/null 2>&1
expect_exit "the staged scan outside git exits 2" 2 "$?"

# 5. The directory scan flags camelCase OAuth token fields.
mkdir -p "$work/sso"; printf '{"accessToken": "%s"}\n' "abcdefghijklmnopqrstuvwx" > "$work/sso/cache.json"
bash "$here/local-ci/secret-scan.sh" --dir "$work/sso" >/dev/null 2>&1
expect_exit "a camelCase accessToken field is flagged" 1 "$?"

# 6. A credential added then deleted on the branch fails the gate.
new_repo; printf 'k = "%s"\n' "$fake_ghp" > "$r/k.txt"
commit_all "$r" "Add a key (IAC-1)"; git -C "$r" rm -q k.txt; git -C "$r" commit -q -m "Remove the key (IAC-1)"
run_gate "$r"
expect_fail "a credential in an earlier commit fails the gate" secrets

# 7. A credential in a commit message fails the gate.
new_repo; echo y > "$r/y.txt"; git -C "$r" add y.txt
git -C "$r" commit -q -m "Add y (IAC-1)" -m "token $fake_ghp"
run_gate "$r"
expect_fail "a credential in a commit message fails the gate" secrets

# 8. A wrong author name fails the gate.
new_repo; echo z > "$r/z.txt"; git -C "$r" add z.txt
git -C "$r" -c user.name="Someone Else" commit -q -m "Add z (IAC-1)"; run_gate "$r"
expect_fail "a wrong author name fails the gate" commits

# 9. A subject without a Linear id fails the gate.
new_repo; echo w > "$r/w.txt"; commit_all "$r" "Add w"; run_gate "$r"
expect_fail "a subject without a Linear id fails the gate" commits

# 10. A squash merge subject with the pull request number passes.
new_repo; echo v > "$r/v.md"; commit_all "$r" "Add v (IAC-2) (#3)"; run_gate "$r"
expect_exit "a squash merge subject passes the gate" 0 "$rc"

# 11. Code without local-ci/app-test.sh fails the gate.
new_repo; mkdir -p "$r/src"; echo "print(1)" > "$r/src/a.py"; commit_all "$r" "Add code (IAC-1)"; run_gate "$r"
expect_fail "code without app-test.sh fails the gate" app

# 12. When app-test.sh exists, the gate runs it in a container.
new_repo; mkdir -p "$r/src"; echo "print(1)" > "$r/src/a.py"; echo "exit 0" > "$r/local-ci/app-test.sh"
commit_all "$r" "Add code and tests (IAC-1)"; run_gate "$r"
expect_exit "code with app-test.sh passes" 0 "$rc"
expect_line "the app tests ran through docker" "app-test.sh" "$STUB_DOCKER_LOG"

# 13. A failing app test fails the gate.
new_repo; echo "exit 0" > "$r/local-ci/app-test.sh"; commit_all "$r" "Add tests (IAC-1)"
STUB_DOCKER_EXIT=1 run_gate "$r"
expect_fail "a failing app test fails the gate" app

# 14. App tests never run when the secret scan finds something.
new_repo; echo "exit 0" > "$r/local-ci/app-test.sh"; touch "$r/auth.json"
commit_all "$r" "Add tests and a sign-in file (IAC-1)"; run_gate "$r"
expect_fail "a sign-in file fails the gate" secrets
if [ -s "$STUB_DOCKER_LOG" ]; then bad "app tests did not run after a secret finding"; else ok "app tests did not run after a secret finding"; fi

# 15. A tracked file hidden from git archive by export-ignore fails the gate.
new_repo; echo "secret.txt export-ignore" > "$r/.gitattributes"; echo s > "$r/secret.txt"
commit_all "$r" "Add an export-ignored file (IAC-1)"; run_gate "$r"
expect_fail "an export-ignored tracked file fails the gate" snapshot

# 16. A staged symlink named like a sign-in file is flagged.
new_repo; ln -s /nonexistent "$r/auth.json"; git -C "$r" add auth.json
(cd "$r" && bash local-ci/secret-scan.sh --staged) >/dev/null 2>&1
expect_exit "a staged symlink named auth.json is flagged" 1 "$?"

# 17. The commit-msg hook: a comment line is still checked, plain prose passes, and a bad file fails.
printf 'Add x (IAC-1)\n\n# Generated by a tool\n' > "$work/m1"
bash "$here/.githooks/commit-msg" "$work/m1" 2>/dev/null
expect_exit "a signature on a comment line is refused" 1 "$?"
printf 'Document files generated by the schema compiler (IAC-694)\n' > "$work/m2"
bash "$here/.githooks/commit-msg" "$work/m2" 2>/dev/null
expect_exit "prose with 'generated by' mid-line passes" 0 "$?"
bash "$here/.githooks/commit-msg" "$work/missing-file" 2>/dev/null
expect_exit "an unreadable message file fails" 1 "$?"

echo "gate.test: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
