#!/bin/bash
# The landing gate. Run on the Mac from the repo root, on a clean tree, on the committed branch head:
#   bash local-ci/gate.sh
# It checks one commit, captured once: a `git archive` snapshot of it and its full history.
# Exit 0: every check passed. Exit 1: a check failed. Exit 2: refused (dirty tree, no HEAD).
# Tests: bash local-ci/gate.test.sh
set -u

owner_name="Pavan Aripakula"
owner_email="36963345+pvnarp@users.noreply.github.com"
# GitHub made the repo's first commit, so it is the one commit without a Linear id.
initial_commit="d7aef657e8ae7dd850174a0d26efc3ff03458cea"
subject_re='\((IAC|[A-Z]+)-[0-9]+\)( \(#[0-9]+\))?$'
image="crosscheck-crew:0.13.1-1"
docker_bin="${GATE_DOCKER:-docker}"

sha=$(git rev-parse --verify -q 'HEAD^{commit}') || { echo "gate: no HEAD" >&2; exit 2; }
st=$(git status --porcelain --untracked-files=normal) || { echo "gate: git status failed" >&2; exit 2; }
[ -z "$st" ] || { echo "gate: the tree is dirty; commit or stash first" >&2; exit 2; }

tmp=$(mktemp -d "${TMPDIR:-/tmp}/crosscheck-gate.XXXXXX") || exit 1
trap 'rm -rf "$tmp"' EXIT
snap="$tmp/snap" policy="$tmp/policy"
mkdir -p "$snap" "$policy"
git archive "$sha" | tar -x -C "$snap"
ps=("${PIPESTATUS[@]}")
[ "${ps[0]}" -eq 0 ] && [ "${ps[1]}" -eq 0 ] || { echo "gate: snapshot of $sha failed" >&2; exit 1; }

# The checks run the scan and the message hook from main when main has them, so a branch
# cannot approve itself by changing them. local-ci/gate.test.sh tests a branch's own copies.
policy_rev="$sha"
if git rev-parse -q --verify 'origin/main^{commit}' >/dev/null && git cat-file -e origin/main:local-ci/secret-scan.sh 2>/dev/null; then
  policy_rev="origin/main"
fi
git show "$policy_rev:local-ci/secret-scan.sh" > "$policy/secret-scan.sh" &&
  git show "$policy_rev:.githooks/commit-msg" > "$policy/commit-msg" ||
  { echo "gate: cannot read the policy scripts from $policy_rev" >&2; exit 1; }

check_snapshot() {
  # git archive drops export-ignore paths; every tracked file must be in the snapshot.
  local missing=""
  git ls-tree -r -z --name-only "$sha" > "$tmp/tree" || { echo "cannot list $sha"; return 1; }
  while IFS= read -r -d '' p; do
    [ -e "$snap/$p" ] || [ -L "$snap/$p" ] || missing="$missing $p"
  done < "$tmp/tree"
  [ -z "$missing" ] || { echo "tracked files missing from the snapshot (export-ignore?):$missing"; return 1; }
}

check_dashes() {
  local em en rc
  em=$(printf '\342\200\224'); en=$(printf '\342\200\223')
  (cd "$snap" && grep -r -I -l -F -e "$em" -e "$en" .) > "$tmp/dashes"; rc=$?
  [ "$rc" -le 1 ] || { echo "cannot read the snapshot"; return 1; }
  [ "$rc" -eq 1 ] || { echo "em or en dash in: $(sed 's|^\./||' "$tmp/dashes" | tr '\n' ' ')"; return 1; }
}

check_secrets() {
  local rc=0
  bash "$policy/secret-scan.sh" --dir "$snap" 2>&1 || rc=1
  bash "$policy/secret-scan.sh" --range "$sha" 2>&1 || rc=1
  return "$rc"
}

check_commits() {
  local c bad=""
  git rev-list "$sha" > "$tmp/commits" || { echo "cannot list commits"; return 1; }
  while IFS= read -r c; do
    [ "$(git log -1 --format=%an "$c")" = "$owner_name" ] || bad="$bad ${c:0:8}(author name)"
    [ "$(git log -1 --format=%ae "$c")" = "$owner_email" ] || bad="$bad ${c:0:8}(author email)"
    if [ "$c" != "$initial_commit" ] && ! git log -1 --format=%s "$c" | grep -q -E "$subject_re"; then
      bad="$bad ${c:0:8}(no Linear id in the subject)"
    fi
    git log -1 --format=%B "$c" > "$tmp/msg" || { echo "cannot read the message of $c"; return 1; }
    bash "$policy/commit-msg" "$tmp/msg" 2>/dev/null || bad="$bad ${c:0:8}(message)"
  done < "$tmp/commits"
  [ -z "$bad" ] || { echo "commits that break the identity or message rules:$bad"; return 1; }
}

check_kiro() {
  # The contest disqualifies an entry whose .gitignore hides .kiro or anything under it.
  local p rc bad=""
  for p in .kiro .kiro/x .kiro/specs/x/tasks.md .kiro/specs/local/tasks.md .kiro/steering/x.md \
           .kiro/hooks/x.json .kiro/agents/x.json .kiro/settings/mcp.json; do
    git check-ignore -q --no-index "$p"; rc=$?
    case "$rc" in
      0) bad="$bad $p" ;;
      1) ;;
      *) echo "git check-ignore failed on $p"; return 1 ;;
    esac
  done
  git ls-files -c -i --exclude-standard -- .kiro > "$tmp/ign" || { echo "git ls-files failed"; return 1; }
  while IFS= read -r p; do bad="$bad $p"; done < "$tmp/ign"
  [ -z "$bad" ] || { echo ".gitignore ignores .kiro paths:$bad"; return 1; }
}

has_code() {
  # Anything tracked outside the docs, the container recipe, the gate, the hooks and Kiro's
  # spec and steering counts as code.
  git ls-tree -r --name-only "$sha" | grep -v -E \
    '^(docs/|container/|local-ci/|\.githooks/|\.kiro/specs/|\.kiro/steering/)|^[^/]+\.md$|^(\.gitignore|\.gitattributes|compose\.yaml|LICENSE|NOTICE)$' \
    | grep -q .
}

check_app() {
  # App tests run in the crew image with the snapshot mounted read only, no network and no home
  # volume, so they never see a sign-in.
  if [ ! -f "$snap/local-ci/app-test.sh" ]; then
    if has_code; then echo "code without local-ci/app-test.sh"; return 1; fi
    echo "no app code yet"
    return 0
  fi
  "$docker_bin" run --rm --network none --entrypoint bash -v "$snap:/snap:ro" -w /snap "$image" local-ci/app-test.sh > "$tmp/app" 2>&1
  local rc=$?
  tail -20 "$tmp/app"
  return "$rc"
}

check_gatetests() {
  # The branch's own gate, scan and hook, tested on throwaway repos with a stub Docker.
  # gate.test.sh sets GATE_INNER=1 for the gates it runs, so they do not recurse.
  if [ "${GATE_INNER:-0}" = 1 ]; then echo "skipped inside gate.test.sh"; return 0; fi
  [ -f "$snap/local-ci/gate.test.sh" ] || { echo "local-ci/gate.test.sh is missing"; return 1; }
  bash "$snap/local-ci/gate.test.sh" > "$tmp/gatetests" 2>&1
  local rc=$?
  tail -1 "$tmp/gatetests"
  [ "$rc" -eq 0 ] || grep '^FAIL' "$tmp/gatetests"
  return "$rc"
}

fail=0 secrets_ok=1
for c in snapshot dashes secrets commits kiro gatetests app; do
  if [ "$c" = app ] && [ "$secrets_ok" -eq 0 ]; then
    echo "FAIL app: not run, because the secrets check failed"
    fail=1
    continue
  fi
  out=$("check_$c" 2>&1); rc=$?
  if [ "$rc" -eq 0 ]; then
    echo "PASS $c${out:+: $out}"
  else
    echo "FAIL $c: $out"
    fail=1
    [ "$c" = secrets ] && secrets_ok=0
  fi
done
[ "$policy_rev" = "$sha" ] || echo "note: the scan and message hook came from $policy_rev"

now=$(git rev-parse --verify -q 'HEAD^{commit}')
if [ "$now" != "$sha" ]; then
  echo "gate: HEAD moved during the run (was ${sha:0:8}, now ${now:0:8}); no result" >&2
  exit 1
fi
echo "gate: ${sha:0:8} $([ "$fail" -eq 0 ] && echo passed || echo failed)"
exit "$fail"
