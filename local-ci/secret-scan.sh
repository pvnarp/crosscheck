#!/bin/bash
# Pattern scan for credentials and credential files.
# Usage:
#   local-ci/secret-scan.sh --staged        the git index (the pre-commit hook)
#   local-ci/secret-scan.sh --dir <path>    a folder (the gate, on a git archive snapshot)
#   local-ci/secret-scan.sh --range <revs>  every commit message and every blob a commit adds or
#                                           changes, for `git rev-list <revs>` (the gate: full history)
# Exit 0: nothing found. Exit 1: a finding (names only, never the matched text).
# Exit 2: bad usage, or the scan could not read what it was asked to scan.
# Pattern based: a pass does not prove a tree is free of secrets.
set -u

# Content: private key headers, common API key shapes, JWTs and OAuth token fields.
# Each regex is written so it does not match its own text.
patterns=(
  -e 'BEGIN [A-Z ]*PRIVATE KEY'
  -e 'AKIA[0-9A-Z]{16}'
  -e 'gh[pousr]_[A-Za-z0-9]{36}'
  -e 'github_pat_[A-Za-z0-9_]{22,}'
  -e 'sk-[A-Za-z0-9_-]{32,}'
  -e 'AIza[0-9A-Za-z_-]{35}'
  -e 'xox[baprs]-[0-9A-Za-z-]{10,}'
  -e 'eyJ[A-Za-z0-9_-]{16,}\.eyJ[A-Za-z0-9_-]{16,}\.'
  -e '"(access_token|refresh_token|id_token|accessToken|refreshToken|idToken)" *: *"[^"]{16,}"'
)
# Names: .env files (not .env.example), key containers, harness sign-in files and databases.
names_re='(^|/)\.env($|\.)|\.(pem|key|p12|pfx|jks|keystore|sqlite3?|db)$|(^|/)(\.credentials\.json|auth\.json)$'

hits="" names=""
die() { echo "secret-scan: $1" >&2; exit 2; }

name_check() { # path
  if printf '%s\n' "$1" | grep -q -E "$names_re" && ! printf '%s\n' "$1" | grep -q -E '(^|/)\.env\.example$'; then
    names="$names $1"
  fi
}
content_check() { # label file: 0 clean or hit recorded, exits 2 on a read error
  grep -a -q -E "${patterns[@]}" "$2"
  case $? in
    0) hits="$hits $1" ;;
    1) ;;
    *) die "cannot read $1" ;;
  esac
}
report() {
  if [ -n "$hits" ] || [ -n "$names" ]; then
    echo "secret-scan: secret-like content in:${hits:- none}" >&2
    echo "secret-scan: secret-like file names:${names:- none}" >&2
    exit 1
  fi
  exit 0
}

tmp=$(mktemp -d "${TMPDIR:-/tmp}/secret-scan.XXXXXX") || die "cannot make a temp folder"
trap 'rm -rf "$tmp"' EXIT

case "${1:-}" in
  --staged)
    git rev-parse --git-dir >/dev/null 2>&1 || die "not in a git repository"
    git diff --cached --name-only --diff-filter=ACMRT --no-renames -z > "$tmp/list" || die "cannot list staged files"
    while IFS= read -r -d '' f; do
      name_check "$f"
      git cat-file blob ":$f" > "$tmp/blob" 2>/dev/null || die "cannot read staged $f"
      content_check "$f" "$tmp/blob"
    done < "$tmp/list"
    report
    ;;
  --dir)
    dir="${2:-}"
    [ -n "$dir" ] && [ -d "$dir" ] || die "usage: secret-scan.sh --dir <existing folder>"
    (cd "$dir" && find . \( -type f -o -type l \) -print) > "$tmp/list" || die "cannot list $dir"
    while IFS= read -r f; do name_check "${f#./}"; done < "$tmp/list"
    (cd "$dir" && grep -r -a -l -E "${patterns[@]}" .) > "$tmp/hits"
    rc=$?
    [ "$rc" -le 1 ] || die "cannot read every file in $dir"
    while IFS= read -r f; do hits="$hits ${f#./}"; done < "$tmp/hits"
    report
    ;;
  --range)
    [ -n "${2:-}" ] || die "usage: secret-scan.sh --range <revs>"
    git rev-list "$2" > "$tmp/commits" || die "cannot list commits for $2"
    while IFS= read -r c; do
      git log -1 --format=%B "$c" > "$tmp/msg" || die "cannot read the message of $c"
      content_check "message of ${c:0:8}" "$tmp/msg"
      git diff-tree -r --root --no-commit-id --no-renames --diff-filter=ACMRT -z "$c" > "$tmp/diff" || die "cannot read the changes in $c"
      # Records are ":<modes> <old blob> <new blob> <status>" then the path, NUL separated.
      while IFS= read -r -d '' meta && IFS= read -r -d '' path; do
        blob=$(printf '%s\n' "$meta" | awk '{print $4}')
        name_check "$path"
        [ "$(printf '%s\n' "$meta" | awk '{print $2}')" = "160000" ] && continue
        git cat-file blob "$blob" > "$tmp/blob" 2>/dev/null || die "cannot read $path in $c"
        content_check "$path@${c:0:8}" "$tmp/blob"
      done < "$tmp/diff"
    done < "$tmp/commits"
    report
    ;;
  *)
    die "usage: secret-scan.sh --staged | --dir <path> | --range <revs>"
    ;;
esac
