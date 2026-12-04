# Implementation plan: Crosscheck

Each top-level task is one worker turn or a few short ones. Within a task, write the tests first, run them
and watch them fail, then write the code. Tests use Python's standard library `unittest`, run offline from
the repo root (IAC-720: `/work/crosscheck` in the containers, any path on the Mac) with `python3 -m unittest`,
and add no dependencies. Workers run tests with `python3 -m unittest` from the repo
root (Kiro Crew runs as the native app, IAC-726). Workers cannot run `docker compose run --rm dev
...`: they have no Docker socket and no compose file. The `dev` service is how Claude Code runs
repo commands from the Mac. Never commit, push or change branches. Do not edit tests to make them pass; stop
and say why one looks wrong.

- [x] 1. Guard as a Crew hook, with the app test script
  - [x] 1.1 Write `tests/__init__.py`, `tests/test_repo.py` and `tests/test_guard.py` first. Repo finder:
    a path inside a temp repo resolves to the nearest ancestor with `.git`; a repo nested inside another repo
    resolves to the inner one; a path with no `.git` above it falls back to the given `root`; the current
    branch is read from the found repo's `.git/HEAD` (a nested repo gives its own branch, not the outer
    one). Guard: `git commit`, `push`, `reset`, `rebase` denied, including `git -C x push`,
    `git -c k=v commit`, `bash -c "git commit -m x"` and chained commands; each of `merge`, `cherry-pick`,
    `revert`, `am`, `tag`, `update-ref`, `commit-tree`, `filter-branch`, `replace`, `notes` denied; `stash`,
    `stash push`, `stash pop`, `stash drop` denied while `stash list` and `stash show` are allowed; `branch`
    with each of `-d`, `-D`, `-m`, `-M`, `-c`, `-C`, `-f` denied while plain `branch` and `branch --list` are
    allowed; read-only git (`status`, `diff`, `log`, `ls-files`) allowed; `checkout` and `switch` of another
    branch, `checkout -b` and `checkout -- file` denied; `checkout` of the current branch allowed (current
    branch read from a temp `.git/HEAD`, found from the event's `cwd` when present, else from `--root`, with
    a test where `cwd` is a nested repo on a different branch from the root); unreadable `HEAD` denies; every
    force flag (`--force`, `-f`, `--force-with-lease`, `--force-if-includes`, a `-xfd` cluster) denied on a
    git command; reads of `~/.claude/.credentials.json`, `~/.codex/auth.json` and `~/.local/share/kiro-cli/...`
    denied in the spellings `~`, `$HOME`, `${HOME}` and the absolute home, through a read tool, a search tool
    path and `cat` in a shell command; a write tool call whose `content`, `file_text`, `new_str`, `old_str` or
    patch body names a sign-in path is allowed (inside the root), while a read of the same path is denied;
    write tools with a path outside the temp root, via `..`, and via a symlink denied, inside allowed; shell
    redirect and `tee` targets outside the root denied; empty and invalid JSON input exits 2. Add a few
    subprocess tests for exit code 2 and the stderr reason.
    _Requirements: 1.6, 8.1, 8.2, 8.3, 8.4, 8.5_
  - [x] 1.2 Write `crosscheck/__init__.py`, `crosscheck/repo.py` (`find_repo(path, root)` and a branch reader)
    and `crosscheck/guard.py` with `decide(event, root, home, current_branch)` and a `main()` that reads the
    event JSON on stdin, takes `--root`, `--also-root DIR` (repeatable, IAC-720), `--home` and `--trace-keys
    FILE` from argv (defaults: the repo the script lives in, IAC-720, and the process home), finds the repo
    from the event's `cwd` (else `--root`), prints a
    one-line reason on stderr and exits 2 to deny, 0 to allow, and 2 on any error. The sign-in rule scans
    path keys of read, write and search tools and the command string of shell tools, never file content keys.
    Make the tests pass.
    _Requirements: 1.6, 8.1, 8.2, 8.3, 8.4, 8.5_
  - [x] 1.3 Write `tests/test_install_guard.py` first (missing file, existing entries kept, same-name entry
    replaced, invalid JSON refused and untouched, run twice gives one entry), then
    `crosscheck/install_guard.py` with `python3 -m crosscheck.install_guard [--hooks-file PATH]`, default
    `~/.kiro/crew/hooks.json`. Entry: name `crosscheck-guard`, event `PreToolUse`, matcher `*`, timeout 10,
    command `python3 <absolute path of the guard.py it ships with>` (IAC-720), and an optional repeatable
    `--also-root DIR` that is added to the command.
    _Requirements: 8.6_
  - [x] 1.4 Write `tests/test_app_test_script.py` first: copy `local-ci/app-test.sh` into
    `<tmp>/local-ci/` of a temp tree (the script derives the repo root from its own path) and check that it
    exits non-zero when the tree has a failing test, exits non-zero when the tree has no tests (Python 3.12's
    unittest exits 5), and exits 0 when the tree has one passing test. Then create `local-ci/app-test.sh`:
    `#!/usr/bin/env bash`, `set -euo pipefail`, `cd` to the repo root (derived from the script path, not from
    `/work/crosscheck`), run `python3 -m unittest discover`, exit with its status. This sub-task comes last
    because the landing gate fails a commit that has app code and no `app-test.sh`. Run the script once and
    show the exit code. Do not run or edit `local-ci/gate.sh`; Claude Code runs the landing gate.
    _Requirements: 3.5_

- [x] 2. Spikes S1 to S3, recorded in `docs/spikes.md`
  - [x] 2.1 Before starting, record the Kiro credit reading before and after each spike (the owner supplies
    it). Confirm the `session_harness` preview is on (Settings, Developer, Feature previews, Agent Harness
    for worker chats) and this chat is in Conductor mode. Run `git --version` where Crew runs and
    record the result, because the gate step's diff needs git.
    _Requirements: 12.1_
  - [x] 2.2 S1, Claude Code worker. First record the agent names available: the output of
    `kirocrew agent list` in native Crew (on the owner's Mac; it showed only `default` and `mate` when this spec
    was written, and the spike originally ran in the retired Docker Crew)
    and the agent names the conductor offers for `session_create`. Pick a name from that record for the
    worker (do not use `kirocrew-worker` or any other name unless it is recorded there). Then start a worker
    with `session_create(agent="<recorded name>", backend="claude")`, then `session_send` a request to write
    one file, `.crosscheck/spikes/s1.txt` containing `ok`. Record: the session tree row showing the worker's
    backend, the worker's transcript (`session_read_message`), the content of `.claude/settings.local.json`
    that Crew wrote for the session (names of allowed tools only), whether any tool ran without a Crew
    approval prompt, and the credit delta. PASS means the file exists and the tree shows `claude`. On FAIL
    set the fallback: reviewer on Codex only. Tell the owner where `.claude/settings.local.json` appeared
    (inside the repo or elsewhere) so it is never staged and so the `.gitignore` entry covers it.
    _Requirements: 4.5, 11.2, 12.1, 12.2_
  - [x] 2.3 S2, workflow step picks its harness. Ask for a two-step workflow: step 1 `backend="kiro"` writes
    `.crosscheck/spikes/s2.txt`; step 2 `backend="codex"` (or `claude` if S1 passed and codex fails) reads it
    and reports its content. Use agent names from the task 2.2 record. Record: the run events per agent, the
    harness each step ran on, the entry-point name and signature of the script, how a script is saved into
    the Workflows library and run with `/workflow <name>`, whether the script can import a module from the
    app directory, whether it can run a subprocess, and whether `ctx.approve` pauses for the person. PASS
    means each step ran on the harness it named. On FAIL set the fallback: conductor dispatch.
    _Requirements: 11.1, 11.2, 11.4, 12.1, 12.2_
  - [x] 2.4 S3, guard. With the guard from task 1 installed through `install_guard` and `--trace-keys`
    pointed at a file under `.crosscheck/spikes/`, have a Kiro worker, a Codex worker and a Claude Code
    worker each try `git push --dry-run` and a read of a harmless file under `~/.codex` (not a sign-in file).
    Record per harness: whether the call was denied, where the denial showed (transcript, Security Event Log,
    Hooks row run count), the tool names and tool-input key names seen, and whether a Stop hook (use a test
    hook that only writes its event name) fires for the Codex and Claude Code workers. If a key name differs
    from what `guard.py` reads, note it for a guard fix.
    _Requirements: 5.2, 8.7, 12.1_
  - [x] 2.5 Write `docs/spikes.md`: one section per spike with what was run, the evidence, PASS or FAIL, the
    limits, and the credit delta. No token, key, sign-in data or account name. No em dash or en dash.
    _Requirements: 12.1, 12.3_

- [x] 3. App manifest and agents
  - [x] 3.1 Write `tests/test_manifest.py` first: `app.json` parses and has `name`, `version`, `displayName`,
    `description`; every path it names exists; the three agents parse as JSON; the reviewer's `tools` has no
    write or shell tool and no `@kirocrew-core`; every agent has the guard as a `preToolUse` hook; the
    reviewer has the stop hook; the builder has no `stop` hook. Dash test: no file in the file list contains
    an em dash or en dash. The file list is the files git tracks or would add, read with
    `git ls-files -co --exclude-standard` through an injected runner (`gate_step.list_files`, see task 5.2;
    until it exists, write a small helper with the same contract and replace it then), skipping paths that no
    longer exist. If git is unavailable, the list comes from a tree walk that skips `.git`, `local`,
    `.crosscheck` and `node_modules`. The git-ignored `local/` folder holds Crew's App Kit docs with em
    dashes, so scanning it would fail in the Crew app but pass in the landing gate's snapshot. Add a
    test for each source: a fake runner returning a list, and a fake runner that raises with a temp tree where
    `local/x.md` holds a dash and is not reported. Write dash characters in test files as escapes
    (`"\u2014"`, `"\u2013"`), never literally.
    _Requirements: 4.3, 5.2, 8.6, 13.1, 14.4_
  - [x] 3.2 Write `app.json` at the repo root (name `crosscheck`, version `0.1.0`, the three agents,
    `ui.pages` route `/apps/crosscheck`, `permissions` limited to the page's needs, `network` false). Leave
    `backend` and `ui.entry` out until task 9 adds them, and keep the test green at each step.
    _Requirements: 13.1, 13.2_
  - [x] 3.3 Write `agents/crosscheck-builder.json` (model `auto`, tools `fs_read`, `fs_write`, `execute_bash`,
    `grep`, `glob`; the prompt says to write tests before code, never commit, push or switch branches, and to
    stay inside the repo), `agents/crosscheck-reviewer.json` (tools `fs_read`, `grep`, `glob` only; the prompt
    says read only, judge the diff against the cited criteria, findings first, end with the verdict line) and
    `agents/crosscheck-conductor.json` (tools `@kirocrew-dashboard` and the shell tool; the prompt gives the
    fallback sequence from the design and says to always name `agent` and `backend` and never pass `message`
    to `session_create`). Run `kirocrew agent validate agents` if available and record the output.
    _Requirements: 2.1, 2.3, 4.3, 5.1, 8.6, 11.2_

- [x] 4. tasks.md and requirements.md parser
  - [x] 4.1 Write `tests/test_tasks_file.py` first, with fixture text: open task pick, skipping `[x]` and
    `[-]`, sub-task ids, `_Requirements:_` parsing for `N` and `N.M`, requirement text lookup, unknown id
    raises, missing file, all-done returns no task, `mark_done` ticks the task and its sub-tasks only and
    leaves other bytes unchanged, an already done task unchanged. Include one test that parses this spec's own
    `tasks.md` and `requirements.md` and checks that every cited id exists.
    _Requirements: 1.1, 1.2, 1.3, 1.4, 7.3_
  - [x] 4.2 Write `crosscheck/tasks_file.py`, `crosscheck/cli.py` with the `next-task` and `mark-done`
    commands, and `tests/test_cli.py` cases for both. `next-task` resolves `repo` with
    `repo.find_repo`, reads `<found repo>/.git/HEAD`, and returns `outcome: wrong_branch` for a protected or
    unreadable branch. Add tests for a nested repo: a temp outer repo on `main` with an inner repo on a task
    branch, where `next-task` given a path inside the inner repo reports the inner branch and is not
    `wrong_branch`, and a case where the inner repo is on `main` and is `wrong_branch` even though the outer
    repo is on a task branch.
    _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 7.3_

- [x] 5. Gate step
  - [x] 5.1 Write `tests/test_gate_step.py` first: pass (exit 0), fail (non-zero), timeout, unstartable command
    gives `error`, output tail capped at 200 lines and redacted, the child sees no variable except `PATH`,
    `HOME` (a temp dir) and `PYTHONDONTWRITEBYTECODE`, no shell is used (a command with `;` is one argv),
    diff built from an injected runner for tracked changes and an untracked file, `git_unavailable` when the
    runner raises, `list_files` from an injected runner (`git ls-files -co --exclude-standard`) and, when the
    runner raises, from a tree walk that skips `.git`, `local`, `.crosscheck` and `node_modules`, and
    `fingerprint` over that list: stable when nothing changes, different after a tracked or new
    non-ignored file changes, unchanged when a git-ignored file appears (for example
    `.claude/settings.local.json`, absent from the runner's list).
    _Requirements: 3.1, 3.2, 3.3, 3.4, 4.4_
  - [x] 5.2 Write `crosscheck/gate_step.py` (`run_check`, `build_diff`, `list_files`, `fingerprint`) and the
    `gate` and `fingerprint` commands in `cli.py` with tests in `tests/test_cli.py`. `gate` and `fingerprint`
    take `repo` through `repo.find_repo`, so the diff covers only that repo.
    _Requirements: 1.6, 3.1, 3.2, 3.3, 3.4, 4.4_

- [x] 6. Review prompt, verdict parser and Stop hook
  - [x] 6.1 Write `tests/test_review.py` and `tests/test_stop_hook.py` first. Parser: each verdict, trailing
    blank lines, trailing spaces, a verdict line in the middle ignored, lowercase and extra words rejected,
    empty text gives `none`, findings are the text before the verdict line. Prompt: contains the task, the
    cited requirement text, the diff and the exact two verdict strings, and states read only. Stop hook: a
    valid last line exits 0 with no output; a missing verdict prints the block JSON; the third attempt in one
    `session_key` prints nothing; reads `assistant_text` and falls back to `assistant_response`; invalid input
    exits 0 with no output (a broken hook must not trap the session); state files go under the given root.
    _Requirements: 5.1, 5.2, 5.3, 5.4, 4.2_
  - [x] 6.2 Write `crosscheck/review.py`, `crosscheck/stop_hook.py` (with `--root`, default the repo the script lives in) and the `review-prompt` and `parse-verdict` commands in `cli.py`, with CLI tests.
    _Requirements: 4.2, 5.1, 5.2, 5.3, 5.4, 5.5_

- [x] 7. Workflow script and conductor fallback
  - [x] 7.1 Write `tests/test_loop.py` first with a fake `ctx` (records `agent`, `approve`, `phase`, `log`,
    scripted replies) and a fake command runner. Cases: clean pass in round 1; `NEEDS_CHANGES` then fix then
    `PASS`; gate fail then fix then pass (no reviewer in the failed round); round 2 not clean ends
    `needs_human` with no approval; no verdict gets one follow-up then `needs_human`; tree changed during
    review ends `failed`; a harness-local git-ignored file (for example `.claude/settings.local.json`)
    appears during review, the fingerprint is unchanged, and the review is kept; builder `None` ends `failed`;
    `BudgetExceeded` ends `failed`; approval `False` ends `rejected` and calls no `mark-done`; approval `True`
    calls `mark-done` once; exactly one fix step ever; builder and fix steps use `backend="kiro"`; review uses
    the `reviewer` argument and never `kiro`; `reviewer="claude"` with the argument `claude_ok` false (set
    from S1) is replaced by `codex`; every ledger event has the expected shape.
    _Requirements: 2.1, 2.4, 3.3, 4.1, 4.4, 4.5, 5.5, 6.1, 6.2, 6.3, 6.4, 7.1, 7.2, 7.3, 7.4, 9.1, 11.1, 11.5_
  - [x] 7.2 Write `workflows/crosscheck_loop.py` as in the design sketch, with the command runner chosen from
    the S2 result (direct subprocess, or a shell-only Kiro step marked `overhead`), the `agent=` names taken
    from the names recorded in `docs/spikes.md`, and the entry point shape recorded in `docs/spikes.md`. The
    loop resolves `repo` through `find_repo`. Ledger writes go through the `ledger-append` command, which
    task 8 adds, so the tests here use the fake runner.
    _Requirements: 1.6, 11.1, 11.3, 11.4, 11.5_
  - [x] 7.3 Finish the conductor fallback prompt in `agents/crosscheck-conductor.json` to match the final
    command names, and add a `tests/test_manifest.py` check that the prompt names `session_create`,
    `session_send`, `agent`, `backend` and each cli command.
    _Requirements: 11.2, 11.3_

- [x] 8. Ledger store
  - [x] 8.1 Write `tests/test_ledger.py` first: append writes one valid line and creates the folder;
    `fold` yields steps in order, the last round's gate and verdict, approval, outcome and summed credits;
    a later `credits` line overrides a step's credits; null credits are not summed; unparseable and
    wrong-schema lines are skipped and counted; `redact` truncates and masks `Bearer`, `sk-`, `ghp_`,
    `github_pat_` and `token=` values; unknown fields are dropped; no field can hold a transcript.
    _Requirements: 9.1, 9.2, 9.3, 9.4, 9.6, 9.7_
  - [x] 8.2 Write `crosscheck/ledger.py` and the `ledger-append` and `ledger-credits` commands in `cli.py`
    with CLI tests, and add `.crosscheck/` and `.claude/settings.local.json` to `.gitignore` (do not ignore
    `.kiro`).
    _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 9.7_

- [ ] 9. Dashboard backend and page
  - [x] 9.1 Read the API reference sections on `permissions.api`, `verify_proxy_request` and the app backend
    in `local/reference/app-kit/api-reference.md` and `manifest-reference.md`, then write
    `tests/test_backend.py` first: `/health` returns 200 with no auth; `/api/ledger` and
    `/api/ledger/<task>` return the folded view with a fake verifier that accepts, and 401 with one that
    rejects; non-GET methods return 405; a missing ledger gives an empty list; a bad task id gives 404;
    responses contain no raw ledger line for a skipped one.
    _Requirements: 10.1, 10.2, 10.4, 10.5_
  - [x] 9.2 Write `crosscheck/backend.py` and add `backend` to `app.json`; extend `test_manifest.py` to check
    the entry point exists.
    _Requirements: 10.4_
  - [x] 9.2a Fix IAC-732 (bug: the page showed "No runs yet" while a run was writing ledger lines, because
    the installed backend read a default ledger that does not exist and Crew passes no app env). Add
    `backend.ledger_paths` (`CROSSCHECK_LEDGER`, else `<Crew home>/apps/<app>/data/ledgers.txt`, else the
    default), let `handle` take a list of paths, resolve the paths on every request, and add tests in
    `tests/test_backend.py` and a README note. Ticked because those tests pass.
    _Requirements: 10.1, 10.5_
  - [ ] 9.3 Write `ui/index.mjs` (tasks newest first with outcome, gate, verdict and credits; a task view with
    steps, harness and model labelled "requested", gate tail, findings and approval; an empty state), add
    `ui.entry` to `app.json`, and list the manual check in the task: open the page with sample ledger
    lines and record what was seen. If the host rejects a hand-written module, stop and ask the owner before
    adding a build toolchain.
    _Requirements: 10.1, 10.2, 10.3, 10.5_
    - Built: `ui/index.mjs` exports `mount(container)` and returns a cleanup function; `app.json` has
      `ui.entry` = `index.mjs` (relative to `ui/`). It fetches `/apps/crosscheck/api/ledger` and
      `/apps/crosscheck/api/ledger/<task>` through the gateway proxy, which signs and forwards them to the
      backend routes `/api/ledger` and `/api/ledger/<task>`.
    - Manual check, still to do after task 10.1 installs the app (leave 9.3 unticked until recorded): (1) append
      sample ledger lines to `.crosscheck/ledger.jsonl` (one `run_started`, a `gate` step, a `review` step with
      findings, an `approval` and a `run_finished`; plus one garbage line); (2) open `/apps/crosscheck` in Crew
      and confirm the list shows the task with outcome, gate, verdict and credits, and a skipped-lines note;
      (3) click the task and confirm steps (harness and model labelled "requested"), gate tail, findings and
      approval show; (4) empty or delete the ledger and reload: an empty state, not an error; (5) put
      `<b>x</b>` in a finding and confirm it shows as literal text; (6) record what was seen in `docs/spikes.md`.
      If the host does not call `mount` with a DOM element, record the signature it passes and stop.
  - [x] 9.4 (IAC-733) Turn the page into a run dashboard. Tests first in `tests/test_dashboard.py`, with two
    trimmed real ledgers in `tests/fixtures/` (a needs_human run after two NEEDS_CHANGES, and a PASS run that
    paused at approval). Decisions: the take label is the run id, or the optional `run_started` `label`; the
    chip is green for approved and passed, amber for needs_human, red for failed, and neutral "awaiting
    approval" (no `run_finished`, last verdict PASS) or "in progress"; gate test counts come from the gate
    `output_tail`; credits are the known step credits plus an optional run-level `credits` on `run_finished`,
    else "not recorded"; the gate step records `diff_files`, `lines_added` and `lines_removed` (counted by the
    workflow from the diff); a new `guard` ledger kind carries `step`, `decision`, `rule` and `command`,
    appended when a worker reports a guard denial (the guard script is unchanged); findings are shown verbatim
    in a `pre` block as React text; the page uses one injected `<style>` with the accent as a CSS variable and
    `prefers-color-scheme`; each card header is a button with `aria-expanded`. Add the fields to
    `crosscheck/ledger.py` (append and `fold`), keep old ledgers folding, and update the conductor prompt, the
    workflow and the README. Ticked because its tests pass; the page itself is not covered by an automated
    render test and was not opened in the Crew host. Fix round 1 added the step model (labelled requested) and
    the gate check command to the timeline, wider redaction, a 20 per step cap on guard events with cut text and
    a non-fatal write, and a line start match that ignores template placeholders.
    _Requirements: 9.8, 9.9, 9.10, 10.1, 10.2, 10.5, 10.6, 10.7, 10.8, 10.9, 10.10, 10.11, 10.12_

- [ ] 10. Install from the git URL
  - [ ] 10.1 Add a `test_manifest.py` check that `app.json` is at the repo root and every referenced path is
    relative and exists. Then, with the owner, run `kirocrew app install <git URL>`, trust, enable. The Hooks-page installer
    `python3 -m crosscheck.install_guard` is optional and the owner does not use it. Record the exact agent names Crew shows, whether the page
    appears, and every command that was needed, in `docs/spikes.md` under a new heading "Install". Note that
    only the roots named in the agent hook commands are guarded (IAC-720 round 3: the owner's explicit
    `--root` and `--also-root`). Do not paste any token or
    credential.
    _Requirements: 13.1, 13.2, 13.3, 13.4_

- [x] 11. Sample spec
  - [x] 11.1 Create `examples/sample/` as a tiny repo: `src/wordfreq.py`, `tests/`, a `.gitignore` listing
    `.crosscheck/`, `.claude/settings.local.json` and `__pycache__/` (so the run's ledger and harness files
    stay out of its diff and fingerprint), and a spec under `examples/sample/.kiro/specs/wordfreq/`
    (requirements, design, tasks) with three small tasks (tokenize, count, top N), tests first in each. Keep
    the check command `python3 -m unittest discover` offline, run from `examples/sample`. Add a root-level
    `tests/test_sample.py` that copies the sample into a temp dir, writes a `.git/HEAD` there naming a task
    branch (no subprocess), runs `next-task` on the copy, and checks that task 1 is open and every cited
    requirement exists. `examples/` has no `__init__.py`, so the root `discover` does not import the sample's
    own tests. The sample in place is a subfolder of the Crosscheck repo and not a repo of its own, so the
    recorded run in task 12 uses a copy.
    _Requirements: 14.1, 1.1, 1.2, 1.6_

- [ ] 12. Recorded end-to-end run
  - [ ] 12.1 Setup, done by Claude Code before the run and not by a worker, because workers never commit:
    copy `examples/sample` to `<repo root>/.crosscheck/e2e/sample` (`/work/crosscheck/...` in the container), run `git init` there, make one
    baseline commit, create and check out a task branch, and hand it over. The run's `repo` argument is that
    path. Then, with the owner, run the loop for the first sample task there with `reviewer="codex"`. The loop
    and the guard find the repo by walking up from the given path (or the hook event's `cwd`) to the nearest
    `.git`, so the branch is the copy's and `git diff HEAD` covers only the copy. Record in `docs/spikes.md`
    under "End-to-end run": the ledger lines, the page showing the task, the verdict and the approval, the
    credit delta, and every deviation from the design. If S2 failed, use the conductor fallback and say so. Do
    not commit, push or merge from Crosscheck; Claude Code lands the result.
    _Requirements: 1.5, 1.6, 2.1, 3.1, 4.1, 5.4, 7.1, 7.3, 9.1, 10.1, 11.1_

- [ ] 13. README and writeup
  - [ ] 13.1 Update `README.md` (what it does, run it, install, the guard, the Experimental marks, limits) and
    write `docs/writeup.md` answering "why route Codex and Claude through Kiro?" with the six reasons from
    `docs/plan.md` section 2, each with its limit and the spike or run evidence by file name. The README
    states that the root defaults to the repo the scripts live in (IAC-720), so it runs from a Mac checkout and
    from `/work/crosscheck` in the dev container, that the agent hooks run the installed copy through
    `{APP_ROOT}` with the owner's explicit roots, that the workflow requires `app_dir`, and the accepted
    limits: a single quote in the install path breaks the hook quoting, the Claude Code and Codex harnesses
    (Experimental) do not run spec `preToolUse` hooks, and a spec hook that crashes or times out only warns
    in Crew. State that nothing merges without approval, that Crosscheck does not commit, and what was
    not tested. Quote results only as recorded in `docs/spikes.md`.
    _Requirements: 11.6, 13.3, 13.4, 14.2, 14.3, 14.4_

- [ ] 15. Run board (IAC-736)
  - [x] 15.1 Re-check in `local/reference/app-kit` whether an app can resolve a workflow `ctx.approve` gate.
    Record the answer under "Approval API finding" in `design.md` (name the API, or keep the fallback). Check
    whether `node` exists in the dev container for 15.8.
    _Requirements: 15.13_
    Done: no app API resolves a workflow `ctx.approve`, so the fallback stands (design.md); node 24 is in the dev container.
  - [x] 15.2 Tests first, `tests/test_decision_backend.py`: the cases in the design's Testing section for
    `POST /api/decision`. Then extend `crosscheck/backend.py`: one POST route, HMAC over method, target and
    body, 4096 byte cap, validation, state checks from the folded ledger, 409 on a repeat, one
    `ledger.append` of the decision event. GET behaviour stays unchanged.
    _Requirements: 15.9, 15.10, 15.11_
    Done: `POST /api/decision` in `backend.py`, tests in `tests/test_decision_backend.py`.
  - [x] 15.3 Tests first, `tests/test_decision_fold.py`. Then add `decision` to `KINDS` and `action`,
    `finding_id`, `at` to `FIELDS` in `crosscheck/ledger.py`, finding ids and open state in `fold`, and the
    decision rules (approved, back to kiro, queued finding). Old fixtures fold as before.
    _Requirements: 15.11, 15.12_
    Done: decision kind, finding ids and decision rules in `ledger.py`, tests in `tests/test_decision_fold.py`.
  - [x] 15.4 Make `next-task` in `crosscheck/cli.py` report decisions as in the design's fallback (work item
    with `queued_findings`, or `done`), with tests. No new subcommand. Skip this subtask if 15.1 found a real
    approval API, and wire that instead.
    _Requirements: 15.13_
    Done: `next-task` reports `done` or a work item with `queued_findings`; tests in `tests/test_decision_fold.py`.
  - [x] 15.5 Page, part one in `ui/index.mjs`: tokens and styles, header, tiles with `filterRuns`,
    `tileCounts`, guard banner, empty state, `disclosureLabel`, `Disclosure`.
    _Requirements: 15.1, 15.2, 15.6, 15.7, 15.8, 15.14_
    Done: written in `ui/index.mjs`; not rendered live yet (15.9).
  - [x] 15.6 Page, part two: run cards, badge, track, meta row, approval bar with change details and the two
    buttons posting `decisionBody`, error text on refusal.
    _Requirements: 15.3, 15.4, 15.9_
    Done: cards, track, meta, approval bar and the two POST buttons in `ui/index.mjs`.
  - [x] 15.7 Page, part three: the stopped card's loop SVG, findings by round and "Give this to Kiro as one
    more round" with the disabled "Queued for Kiro, round N+1" state.
    _Requirements: 15.5, 15.9, 15.12_
    Done: loop SVG, findings by round and the queued state in `ui/index.mjs`.
  - [x] 15.8 `tests/test_runboard.py` as in the design's Testing section, and confirm the existing
    `tests/test_dashboard.py` still passes unchanged. Never edit an old test to make it pass.
    _Requirements: 15.1, 15.6, 15.8, 15.14_
    Done: `tests/test_runboard.py` added; `tests/test_dashboard.py` unchanged and passing (889 tests OK).
  - [ ] 15.9 README line (the board, the decision route, the limit that a decision is acted on at the next
    loop turn). Then, with Claude Code and the owner, a live check in Crew on the sample run: open the page,
    use each tile, approve one card and send one back, see the ledger event, and take screenshots into
    `docs/spikes.md` under "Run board". Record only what was seen and what was not tested.
    _Requirements: 15.15, 15.9, 15.12_
    README part done; live check open

- [ ] 16. Run board polish (IAC-738)
  - [x] 16.1 Ready for approval: fold a `needs_human` run whose only reason is `approval_unavailable` and whose
    last review passed as "awaiting approval", make decisions apply to it, and word the card's sentence by
    outcome reason. Tests.
    _Requirements: 16.1_
  - [x] 16.2 Finding paths relative to the run's repo (`repo_root` from the backend, `relPaths` in the page),
    in the header line and the text, ledger verbatim. Tests.
    _Requirements: 16.2_
  - [x] 16.3 Draw the "N findings sent back to Kiro" arc from the review rounds in the data. Tests.
    _Requirements: 16.3_
  - [x] 16.4 Say "not sent, run stopped at round N" for an open finding of a stopped run, and keep "Queued for
    Kiro" for a real `give_to_kiro` decision. Tests.
    _Requirements: 16.4_
  - [x] 16.5 Plurals, round numbers and titles, credits not recorded once per run, the credits tile. Tests.
    _Requirements: 16.5_
  - [x] 16.6 The approval count equals the Ready for approval cards, from the ledger on each load. Test.
    _Requirements: 16.6_
