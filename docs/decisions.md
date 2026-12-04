# Owner decisions

Newest first. Each entry gives the date and the owner's words.

## 2026-11-28: Start Crosscheck (IAC-520)

After the Nov 28 Crew test came back GO, the owner said: "Start Crosscheck (IAC-520). Go-ahead to
spend roughly 300 to 400 Kiro credits on the build; if it looks like it will pass 400, stop and tell
me before going further."

- **Repo:** "Separate repo for the Crew bonus, created private; it goes public only at submission
  after a secrets check."
- **Container:** "Everything runs in an OrbStack container (new one from the kirocrew 0.13.1 image
  still on disk); nothing installed on the host."
- **Who builds:** "Kiro does the crucial work: specs, spec tasks, and Crew orchestration through a
  dashboard chat in Conductor mode with the session_harness preview. Fixes, review follow-ups and
  gate failures go to you, not Kiro, to save credits."
- **Guard and spikes:** "Rebuild the guard as a Crew hook, since Crew ignores repo .kiro/hooks.
  Cover the two untested conditions early: a Claude Code worker and a workflow step that picks its
  harness."
- **Story:** "The app's story: why route Codex and Claude through Kiro instead of running them
  directly, answered with real reasons."
- **Hard stops:** "any spend beyond Kiro credits, new API keys, host installs, force-push or history
  rewrite, missing Verified, secrets."

## 2026-11-28: License and the submission rule (IAC-695)

The owner said: "License: Apache-2.0 for crosscheck. The Kiroween rules require the main submission
repo to be "public and open source by including an open source license file" detectable in the
About section; check coldspot meets that too before submission."

- Crosscheck ships the Apache-2.0 text as `LICENSE`. The text matches Crew's own license and the
  seccomp profile vendored from Crew (see `container/NOTICE`).
- Coldspot already has a `LICENSE` that GitHub detects as GPL-3.0. Its repo is still private and
  must be made public before submission.

## 2026-12-02: Configurable root, native Crew (IAC-720)

The owner ordered that Kiro Crew now runs as the native macOS app and the Docker Crew is being retired, so
Crosscheck must run from the Mac checkout and still work in the dev container at /work/crosscheck.

- The root of the guard, the stop hook and the ledger defaults to the repo the scripts live in. --root
  overrides it. The guard takes --also-root DIR (repeatable) so one Crew hook can also guard Coldspot.
- Agent files use commands relative to the session cwd. The installed hook uses the absolute guard path.
  (Superseded in round 1 and round 3: the agent hooks run the installed copy through `{APP_ROOT}`.)
- The crew service stays in compose.yaml until the local compose.override.yaml is removed (removed in IAC-726).

### Review fix round 1 (IAC-720)

- Agent hooks no longer use paths relative to the session cwd, which run a target repo's own scripts. (Round 3
  reversed the guard part: the agents carry a preToolUse guard again, see below.)
  The reviewer keeps its stop hook as `python3 {APP_ROOT}/crosscheck/stop_hook.py --root {APP_DATA}`. Crew
  fills both placeholders at registration, so the trusted installed copy runs and the retry counts live in the
  app data folder, not in the installed copy or the target repo. The stop hook uses its root only for those
  counts and fails open.
- Sign-in checks ignore letter case when the home filesystem does (probed, never assumed on Linux).
- The workflow requires `app_dir`; a missing one ends `needs_human` with reason `app_dir_required`.
- Superseded in round 3: the global hook with `--only-in-roots --session-map`, and its command, are removed.

### Review fix round 2 (IAC-720)

- Superseded in round 3: the session map and `--only-in-roots` scope are removed.
- On a case-insensitive filesystem, sign-in paths and roots fold with NFD, casefold, NFD, and an existing path
  is also compared with `os.path.samefile` against each existing sign-in path. Case-sensitive stays exact.
- The stop hook quoting of this round (double quotes) is superseded by round 3 (single quotes).

### Review fix round 3 (IAC-720)

The owner's decision, 2026-12-02 evening, in his words: "drop the global hook and the session map. Put the
guard back as per-agent preToolUse hooks on the three Crosscheck agents, pointing at the installed copy, with
Crosscheck and Coldspot as explicit roots."

- `--only-in-roots`, `--session-map`, the session cwd base and the git worktree exemption are deleted from
  `guard.py` and `install_guard.py`, with their tests. The guard keeps `--root`, `--also-root`, the default
  root and every other rule. The event cwd stays the base for relative paths.
- Each agent has one preToolUse hook:
  `python3 '{APP_ROOT}/crosscheck/guard.py' --root '/Users/pvnarp/Documents/Projects/crosscheck' --also-root '/Users/pvnarp/Documents/Projects/hackathon-kiroween-2026'`.
  The reviewer keeps `python3 '{APP_ROOT}/crosscheck/stop_hook.py' --root '{APP_DATA}'`.
- The two roots are the owner's Mac paths. Another machine must edit them in the three agent files.
- Crew substitutes JSON-escaped values into the agent JSON, decodes it, and runs the command with `/bin/sh -c`.
  Single quotes keep a space, `$VAR`, `$(cmd)` and a backtick in the installed path literal. Limit: a single
  quote in the installed path breaks the sh syntax. The guard hook then exits non-zero and denies (fails
  closed), and the stop hook gives no verdict block.
- A glob under an alias of a sign-in folder is denied: the literal ancestors of a globbed path get the same
  samefile and folded check. Limit: only the ancestors before the first glob character.

### Review fix round 4 (IAC-720)

- Every path operand with a glob character (`*`, `?`, `[`) is expanded with the standard library `glob`
  module against the same base the guard uses for relative paths. (Round 5 replaced `glob` with the guard's
  own expansion, see below.) A dot name matches only a dot pattern, as in
  the shell, and `**` is not recursive. Each match gets the folded and `samefile` sign-in checks, so
  `cat ca*/fake.json` through an alias folder and `cat cached-*` onto a hard link are denied.
- More than 1000 matches is denied with a reason (fail closed). A pattern that cannot be expanded keeps the
  earlier decision. The ancestor check stays.
- Accepted quoting limit (owner's conductor decision, P3): the agent hook paths are single quoted, and an
  install path that itself holds a single quote can break out of the quotes. Crew computes `{APP_ROOT}` and
  `{APP_DATA}` from the app name (`~/.kiro/crew/apps/crosscheck`), so an agent cannot choose that path.

### Review fix round 5 (IAC-720)

- The guard expands a glob operand itself, component by component with `os.scandir` and `fnmatch`, from the
  original operand. `..` is not normalized away: it goes through the real, possibly symlinked, folder a
  wildcard matched, as the shell does, so `ca*/../kiro-cli/fake.json` and `cache/../kiro-cli/fake.json` are
  denied. A relative operand starts at the literal base, so a cwd named `reports[1]` is not a pattern.
- Budgets, fail closed with a reason: 1000 matches, 20000 directory entries listed, 2 seconds of expansion.
  Crew's default spec hook timeout is 30 seconds (`HOOK_TIMEOUT_DEFAULT` in `kiro_crew/hooks.py`, maximum 300)
  and the agent files set none. A call goes through when a spec hook times out, so the guard stops itself first.
  Broad legitimate patterns can be denied. A single `scandir` call on a stalled filesystem is not bounded.
- Spec text (design, requirements, tasks) and the README now describe the final design: per-agent hooks that
  run the installed copy through `{APP_ROOT}` with explicit roots, stop hook state under `{APP_DATA}`,
  `app_dir` required. Accepted limits: a single quote in the install path, the Claude Code and Codex
  harnesses (Experimental) do not run spec `preToolUse` hooks, and a spec hook crash or timeout only warns in
  Crew.

### Shell call shape (IAC-724, conductor's call, 2026-12-02)

- Evidence: the stored trace hook saw the tool name "List Directory", which the guard allows. Crew 0.14.1
  hands a per-agent (spec) hook the tool named in kiro-cli's vocabulary, not the display title
  (`kiro_crew/hook_runtime/script_hooks.py`, `kiro_crew/agent_sdk/spec_hooks.py`: `execute_bash` is `shell`,
  `fs_read` is `read`, `fs_write` is `write`). The live deny "guard input: the read names no file" matches a
  `read` or `fs_read` name carrying the KAS shell input.
- Call: KAS's working-directory permission for a shell call reaches the agent guard named as a read, carrying
  `{command, description, cwd, run_in_background}`. The live retest after merge is the proof.
- Rule: a tool call whose `tool_input` holds a non-empty string `command` is analysed as a shell call,
  whatever its tool name or title. The "the read names no file" denial applies only when there is no command.
  Explicit path keys in the input are still checked, and a `tool_input` cwd is handled as before.
- `--trace-keys` now also records `has_command`, never any value, so a live test can confirm the name.
- Known gap, not fixed here: shell analysis treats only redirects and `tee` as writes, so `touch`, `cp`,
  `mv`, `rm`, `mkdir` and similar outside the roots are not denied. Filed as a separate Backlog issue (IAC-725).
- `.kiro/specs/crosscheck/design.md` (tool classification text) is not edited here: the rules bar Claude Code
  from editing `.kiro/specs`, so Kiro owes that text.

## 2026-12-02: Drop the crew service from compose (IAC-726, step 2 of the Crew migration)

The owner's order: "Drop the Crew service from Crosscheck's compose only if nothing else needs it." His
conductor deleted the local compose.override.yaml and the Docker Crew container and volumes, so nothing
extends the service any more.

- compose.yaml loses the `crew` service and the `crew-home` volume. The image build (`build: context:
  container`, image `crosscheck-crew:0.14.0-1`) moves to `dev`, so `docker compose build dev` builds the same
  image under the same tag and `local-ci/gate.sh` needs no change. The `dev` profile still works.
- README.md, AGENTS.md rules 3 and 6, steering tech.md and the spec text no longer tell the reader to start or
  exec into a crew container. Crew runs as the native Kiro Crew app.
- `tests/test_compose.py` checks that compose.yaml has no crew service or volume, that `dev` carries the build
  and the image, and that gate.sh uses the same tag.
