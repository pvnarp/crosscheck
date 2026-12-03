# Crosscheck

A [Kiro Crew](https://github.com/kirodotdev/KiroCrew) app that runs a repo's Kiro spec task by task.
For each task, a Kiro worker builds it, a script runs the repo's gate, and a worker on another
lab's harness (Codex or Claude Code) reviews the diff against the task, read only. A person approves
every merge, and a ledger records which harness and model did each step.

**Status:** in development for Kiroween 2026. The app is not built yet; `docs/plan.md` is the plan.
Crew's Claude Code and Codex backends and its worker-harness option are Experimental.

## Run it

Kiro Crew runs as the native macOS app (the Docker Crew is retired). Run Crew from this checkout, for
example `/Users/pvnarp/Documents/Projects/crosscheck`. The scripts find their root from where they live,
so the same checkout works at any path. Run the tests with `python3 -m unittest` from the repo root, or
in the dev container with `docker compose run --rm dev python3 -m unittest discover` (the repo is at
`/work/crosscheck` there).

The guard denies writes outside its root, which is the repo the script lives in. `--root DIR` overrides
it, and `--also-root DIR` (repeatable) allows more repo roots, for example a Coldspot checkout beside this
one. `python3 -m crosscheck.install_guard [--also-root DIR]...` writes a global Crew hook with the absolute
path of this checkout's `guard.py`. It takes no scope flag.

The owner's setup does not use that global hook. Each of the three agent files (`agents/crosscheck-*.json`)
carries a `preToolUse` hook that runs the installed copy with explicit roots:

    python3 '{APP_ROOT}/crosscheck/guard.py' --root '/Users/pvnarp/Documents/Projects/crosscheck' --also-root '/Users/pvnarp/Documents/Projects/hackathon-kiroween-2026'

The two roots are the owner's Mac paths. On another machine, edit them in all three agent files. Crew fills in
`{APP_ROOT}` and `{APP_DATA}` when it registers the agents (JSON-escaped, before the JSON is decoded) and runs
each command with `/bin/sh -c`, so the paths are single quoted: a space, `$VAR`, `$(cmd)` or a backtick in the
installed path stays literal. Limit: a single quote in the installed path breaks the shell syntax. The guard
hook then exits non-zero and denies the call (fails closed), and the stop hook gives no verdict block.
The reviewer keeps a stop hook, `python3 '{APP_ROOT}/crosscheck/stop_hook.py' --root '{APP_DATA}'`. The
installed copy runs and its retry counts stay in the app data folder.

Limits: the Claude Code and Codex harnesses (Experimental) do not run spec `preToolUse` hooks, so the guard
is not in force for them. In Crew a spec hook that crashes or times out only warns and the call goes through.
Crew's default spec hook timeout is 30 seconds and the agent files set none, so the guard expands a glob
operand within a budget (1000 matches, 20000 directory entries, 2 seconds) and denies past it.

The workflow needs an explicit `app_dir` argument (the absolute path of the installed Crosscheck app). The
conductor must pass it. Without it the workflow ends `needs_human` (`app_dir_required`) before running a command.

## Run the container (legacy)

The `crew` service in `compose.yaml` is the retired Docker Crew. It stays until the local
`compose.override.yaml` is removed. Needs Docker (tested on OrbStack, Apple silicon).

    docker compose up -d crew

Sign in inside the container, each with your own account (no API keys):

    docker compose exec crew kiro-cli login --license free --use-device-flow
    docker compose exec crew claude auth login --claudeai
    docker compose exec crew codex login --device-auth

Open the dashboard with a short-lived link:

    docker compose exec crew kirocrew token --ttl 1h

## Layout

- `container/`: the image (Kiro Crew 0.14.0 by digest, Node, Claude Code, Codex, ACP adapters) and
  Crew's seccomp profile.
- `.kiro/`: Kiro's spec, steering and agents.
- `local-ci/`: the gate (`gate.sh`, run on the Mac), its tests (`gate.test.sh`) and the secret
  scan. `.githooks/`: commit-msg and pre-commit hooks.
- `compose.yaml`: the retired `crew` gateway, and a `dev` service for repo commands, which has no sign-ins.
- `docs/`: the plan and the owner's decisions.

## License

Apache-2.0: see `LICENSE`. `container/kirocrew-seccomp.json` is copied from Kiro Crew; see `container/NOTICE`.
