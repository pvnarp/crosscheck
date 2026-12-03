---
inclusion: always
---

# Tech: Crosscheck

- Language: Python 3.12, standard library only. Add no dependency. The page is a hand-written ES module.
- Tests: `unittest`, offline, from the repo root with `python3 -m unittest`. Write tests before code. Never
  edit a test to make it pass; stop and say why it looks wrong.
- Workers run tests from the repo root with `python3 -m unittest` (`/work/crosscheck` in the crew container).
  Workers cannot run
  `docker compose run --rm dev ...` (no Docker socket, no compose file there). The `dev` service is how Claude
  Code runs repo commands from the Mac. Do not run `local-ci/gate.sh`; Claude Code runs it on the Mac after
  committing.
- Tests must work with the repo at any path (the landing gate mounts it at `/snap`, no network). Use
  `__file__` and `tempfile`, never `/work/crosscheck`, a Mac path, `~` or a real sign-in file. The root of a
  script defaults to the repo it lives in (`--root` overrides; the guard also takes `--also-root DIR`).
- Never run `git commit`, `push`, `reset`, `rebase`, switch branches or use a force flag. Never read
  `~/.claude/.credentials.json`, `~/.codex/auth.json` or `~/.local/share/kiro-cli`. Write only under
  the repo root (and any `--also-root`). The guard in `crosscheck/guard.py` enforces this.
- Hooks: exit 2 with a reason on stderr denies a `PreToolUse` call. A `Stop` hook continues a turn by
  printing `{"decision": "block", "reason": "..."}` on stdout.
- Pin exact versions. Do not edit `.kiro/specs`, `container/` or `local-ci/gate.sh`.
- Crew docs: `/usr/local/lib/python3.12/site-packages/kiro_crew/docs`. App Kit: `local/reference/app-kit`.
- Design details: `.kiro/specs/crosscheck/design.md`.
