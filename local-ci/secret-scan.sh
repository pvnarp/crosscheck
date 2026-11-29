#!/bin/bash
# Pattern scan for credentials and credential files.
# Usage:
#   local-ci/secret-scan.sh --staged      scan the git index (the pre-commit hook)
#   local-ci/secret-scan.sh --dir <path>  scan a tree (the gate, on a git archive snapshot)
# Exit 0: nothing found. Exit 1: a finding (paths only, never the matched text). Exit 2: bad usage.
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
  -e '"(access|refresh|id)_token" *: *"[^"]{16,}"'
)
# Names: .env files (not .env.example), key containers, harness sign-in files and databases.
names_re='(^|/)\.env($|\.)|\.(pem|key|p12|pfx|jks|keystore|sqlite3?|db)$|(^|/)(\.credentials\.json|auth\.json)$'

report() {
  local hits="$1" names="$2"
  if [ -n "$hits" ] || [ -n "$names" ]; then
    echo "secret-scan: secret-like content in: $(printf '%s' "$hits" | tr '\n' ' ')" >&2
    echo "secret-scan: secret-like file names: $(printf '%s' "$names" | tr '\n' ' ')" >&2
    return 1
  fi
  return 0
}

case "${1:-}" in
  --staged)
    hits="" names=""
    while IFS= read -r -d '' f; do
      if git show ":$f" 2>/dev/null | grep -a -q -E "${patterns[@]}"; then
        hits="$hits$f"$'\n'
      fi
      if printf '%s\n' "$f" | grep -q -E "$names_re" && ! printf '%s\n' "$f" | grep -q -E '(^|/)\.env\.example$'; then
        names="$names$f"$'\n'
      fi
    done < <(git diff --cached --name-only --diff-filter=ACMR -z)
    report "$hits" "$names"
    ;;
  --dir)
    dir="${2:?usage: secret-scan.sh --dir <path>}"
    [ -d "$dir" ] || { echo "secret-scan: no such folder: $dir" >&2; exit 2; }
    hits=$(cd "$dir" && grep -r -a -l -E "${patterns[@]}" . | sed 's|^\./||' | sort)
    names=$(cd "$dir" && find . -type f | sed 's|^\./||' | grep -E "$names_re" | grep -v -E '(^|/)\.env\.example$' | sort)
    report "$hits" "$names"
    ;;
  *)
    echo "usage: secret-scan.sh --staged | --dir <path>" >&2
    exit 2
    ;;
esac
