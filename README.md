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

## The dashboard ledger list

The Crosscheck page reads the ledgers listed in `<Crew home>/apps/crosscheck/data/ledgers.txt`, one
absolute path per line (`#` lines and blanks are skipped, at most 50 paths), for example
`/Users/you/Projects/my-repo/.crosscheck/ledger.jsonl`. Crew passes the backend no app settings, so this file
is how the page finds a target repo's ledger. It is read on every request, so a new line shows without a
restart. `CROSSCHECK_LEDGER` still wins when set. Limit: `ledger.fold` groups events by run id and not by
task id, so two repos that both have a task `1.1` show two separate runs, each with that task id, and the task
view for `1.1` lists both. Two files that reuse one run id would merge into one run.

## The run dashboard

The Crosscheck page shows one card per run, labelled by the run id (or the optional `label` on the
`run_started` line), with a chip for the state (approved and passed green, needs_human amber, failed red,
and neutral "awaiting approval" or "in progress" for a run with no `run_finished` line) and the run's total
Kiro credits. Clicking a card header opens a timeline: builder, gate with test counts, the reviewer's
verdict with its findings verbatim, the fix round, and the final outcome. The card also shows the diff
summary (files changed, lines added and removed, from the latest gate) and the guard events. It follows the
light or dark colour scheme, draws no image and loads nothing from the network.

Limits:
- Kiro credits show "credits not recorded" unless a number was written: Crew 0.14.1 gives no per-step figure,
  so a reading comes from `ledger-credits` or a run-level `credits` on `run_finished`.
- Guard events are only as complete as the workers' reports. The guard script is unchanged and writes no
  ledger line. When a worker reports a denial, the workflow or the conductor appends one `guard` event, so a
  denial a worker did not mention is not shown. The Claude Code and Codex harnesses (Experimental) do not run
  the guard at all.
- Ledgers written before this page (no diff numbers, no test summary in the gate output tail) still show,
  with "not recorded" in place of those fields.
- Test counts come from the gate output tail ("Ran N tests" and OK or FAILED), so a check command that does not
  print a unittest summary shows its exit code only.
- The page was checked by text tests and one render with a stub of React, not in the Crew host.

## The run board

The Crosscheck page is a run board: one card per run, with a track of the steps and, on a run that waits
for a person, an approval bar. The bar has two buttons. Approve records your approval. "Give this to Kiro as
one more round" sends the reviewer's findings back to Kiro. Each button sends `POST /api/decision` to the
app backend, which checks the run's state in the ledger and appends one `decision` line. A second decision
on the same run is refused with 409.

Limit: a decision is acted on at the next loop turn, not at once. The button only writes the ledger line.
The loop reads it the next time it asks for the next task, and a queued round shows as "Queued for Kiro".
The page cannot approve a Crew workflow gate (no app API for it was found), so the ledger line is the
route. The Crew backends this loop can use, Claude Code and Codex, are Experimental. The board has been
checked by text tests, not yet in the Crew host.

## The dev container

Crew runs as the native Kiro Crew app, so there is no Crew container. `compose.yaml` has one `dev`
service for repo commands. It has no sign-ins, and it carries the image build that `local-ci/gate.sh`
uses (`crosscheck-crew:0.14.0-1`). Needs Docker (tested on OrbStack, Apple silicon).

    docker compose build dev
    docker compose run --rm dev python3 -m unittest

## Layout

- `container/`: the image (Kiro Crew 0.14.0 by digest, Node, Claude Code, Codex, ACP adapters) and
  Crew's seccomp profile.
  The container no longer runs Crew, so the profile is not a boundary around it.
- `.kiro/`: Kiro's spec, steering and agents.
- `local-ci/`: the gate (`gate.sh`, run on the Mac), its tests (`gate.test.sh`) and the secret
  scan. `.githooks/`: commit-msg and pre-commit hooks.
- `compose.yaml`: a `dev` service for repo commands, which has no sign-ins and builds the image.
- `docs/`: the plan and the owner's decisions.

## License

Apache-2.0: see `LICENSE`. `container/kirocrew-seccomp.json` is copied from Kiro Crew; see `container/NOTICE`.
