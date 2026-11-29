#!/bin/bash
# The landing gate. Run from the repo root on a clean tree, on the committed branch head:
#   bash local-ci/gate.sh
# It checks a `git archive` snapshot of HEAD, so untracked and ignored files never count.
# Exit 0: every check passed. Exit 1: a check failed. Exit 2: refused (dirty tree, no HEAD).
set -u

owner_email="36963345+pvnarp@users.noreply.github.com"
image="crosscheck-crew:0.13.1-1"

git rev-parse --verify -q HEAD >/dev/null || { echo "gate: no HEAD" >&2; exit 2; }
if [ -n "$(git status --porcelain --untracked-files=normal)" ]; then
  echo "gate: the tree is dirty; commit or stash first" >&2
  exit 2
fi

snap=$(mktemp -d "${TMPDIR:-/tmp}/crosscheck-gate.XXXXXX") || exit 1
trap 'rm -rf "$snap"' EXIT
git archive HEAD | tar -x -C "$snap" || { echo "gate: snapshot of HEAD failed" >&2; exit 1; }

check_dashes() {
  local em en hits
  em=$(printf '\342\200\224'); en=$(printf '\342\200\223')
  hits=$(cd "$snap" && grep -r -I -l -F -e "$em" -e "$en" . | sed 's|^\./||' | sort)
  [ -z "$hits" ] || { echo "em or en dash in: $(printf '%s' "$hits" | tr '\n' ' ')"; return 1; }
}

check_secrets() {
  bash "$snap/local-ci/secret-scan.sh" --dir "$snap" 2>&1
}

check_commits() {
  local sha bad="" msg
  msg=$(mktemp "${TMPDIR:-/tmp}/crosscheck-msg.XXXXXX") || return 1
  for sha in $(git rev-list HEAD); do
    [ "$(git log -1 --format=%ae "$sha")" = "$owner_email" ] || bad="$bad ${sha:0:8}(author)"
    git log -1 --format=%B "$sha" > "$msg"
    bash "$snap/.githooks/commit-msg" "$msg" 2>/dev/null || bad="$bad ${sha:0:8}(message)"
  done
  rm -f "$msg"
  [ -z "$bad" ] || { echo "commits that break the identity or message rules:$bad"; return 1; }
}

check_kiro() {
  # The contest disqualifies an entry whose .gitignore hides .kiro.
  if git check-ignore -q --no-index .kiro .kiro/specs/x .kiro/steering/x .kiro/hooks/x .kiro/agents/x 2>/dev/null; then
    echo ".gitignore ignores .kiro or a path under it"
    return 1
  fi
}

check_app() {
  # App tests run in the crew image with the snapshot mounted read only and no home volume,
  # so they never see a sign-in. local-ci/app-test.sh is wired in with the first app code.
  if [ ! -f "$snap/app.json" ] && [ ! -d "$snap/app" ]; then
    echo "no app code yet"
    return 0
  fi
  [ -f "$snap/local-ci/app-test.sh" ] || { echo "app code without local-ci/app-test.sh"; return 1; }
  docker run --rm --network none --entrypoint bash -v "$snap:/snap:ro" -w /snap "$image" local-ci/app-test.sh 2>&1 | tail -20
  return "${PIPESTATUS[0]}"
}

fail=0
for c in dashes secrets commits kiro app; do
  out=$("check_$c" 2>&1); rc=$?
  if [ "$rc" -eq 0 ]; then echo "PASS $c${out:+: $out}"; else echo "FAIL $c: $out"; fail=1; fi
done
echo "gate: $(git rev-parse --short HEAD) $([ "$fail" -eq 0 ] && echo passed || echo failed)"
exit "$fail"
