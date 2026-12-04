# Requirements: Crosscheck

## Introduction

Crosscheck is a Kiro Crew app (Crew 0.14.0) that runs a repo's Kiro spec one task at a time. For the next
open task in `tasks.md`, a Kiro worker builds it on a task branch, a script runs the repo's check command,
and a worker on another lab's harness (Codex or Claude Code) reviews the diff against the task, read only.
The review ends with a verdict. If the verdict asks for changes, Kiro fixes them once and the gate step and
review run again. A person approves before anything is marked done or merged. A ledger records which
harness and model did each step, and a dashboard page shows it.

Scope is the loop in section 1 of `docs/plan.md` and nothing beyond it. Crosscheck never commits, pushes or
merges: the owner and Claude Code land changes outside Crosscheck, behind the landing gate.

Crew's Claude Code and Codex backends and its worker-harness option (the `session_harness` feature preview)
are Experimental. Every requirement that depends on them names the fallback.

## Glossary

- **Crosscheck app**: the Crew app this spec describes, installed with `kirocrew app install`.
- **Spec**: a folder under `.kiro/specs/<name>/` holding `requirements.md`, `design.md` and `tasks.md`.
- **Task**: a top-level checkbox item in `tasks.md`, with its sub-tasks as one unit of work.
- **Open task**: the first top-level task whose checkbox is empty (`[ ]`).
- **Task branch**: the git branch the owner has checked out for the task. Crosscheck never creates or
  switches branches.
- **Check command**: the command the gate step runs to test the repo. Default `python3 -m unittest discover`.
- **Gate step**: the Crosscheck script that runs the check command. It calls no model. Not the same as the
  **landing gate** (`local-ci/gate.sh`), which runs on the Mac after Claude Code commits.
- **Harness**: the agent runtime a worker runs on: `kiro`, `codex` or `claude`.
- **Builder**: the Kiro worker (`crosscheck-builder`) that builds and fixes a task.
- **Reviewer**: the worker (`crosscheck-reviewer`) on Codex or Claude Code that reviews a task read only.
- **Verdict**: the last line of a review, exactly `VERDICT: PASS` or `VERDICT: NEEDS_CHANGES`.
- **Findings**: the review text before the verdict line.
- **Guard**: the Crew hook script that denies git writes, reads of sign-in files and writes outside the repo.
- **Ledger**: Crosscheck's append-only record of runs, steps, gate results, verdicts and approvals.
- **Workflow**: a saved Crew workflow whose steps call `ctx.agent(..., backend=...)` and `ctx.approve(...)`.
- **Conductor fallback**: the same loop run by a Conductor-mode chat that dispatches workers with
  `session_create`, used when the workflow route fails spike S2.
- **Spike**: a recorded check (S1 to S3 in `docs/plan.md` section 3) of an untested Crew route.
- **Experimental**: a Crew feature the Crew docs or the plan mark as a preview.

## Requirements

### Requirement 1: Pick the next open task

**User story:** As the owner, I want Crosscheck to read a repo's spec and pick the next open task, so that
each run works on exactly one task.

#### Acceptance criteria

1. WHEN a run starts with a spec folder, THE Crosscheck app SHALL parse that folder's `tasks.md` and select the
   first top-level task whose checkbox is `[ ]`.
2. WHEN the selected task cites requirement numbers, THE Crosscheck app SHALL read the cited requirements and
   criteria from the same spec's `requirements.md`.
3. IF every top-level task is checked, THEN THE Crosscheck app SHALL end the run with outcome `no_open_task`
   and start no worker.
4. IF `tasks.md` or `requirements.md` is missing, or a cited requirement number does not exist, THEN THE
   Crosscheck app SHALL end the run with a named error and start no worker.
5. IF the repo's current branch is unreadable or is a protected branch (default `main`), THEN THE Crosscheck
   app SHALL end the run with outcome `wrong_branch` and start no worker.
6. THE Crosscheck app SHALL find the repo by walking up from the given path, or from the hook event's `cwd`
   when the hook input has one, to the nearest directory that has a `.git`, and SHALL use the `--root` path
   when none is found. A repo nested inside another repo is its own repo, and its branch is read from its
   own `.git/HEAD`.

### Requirement 2: Build the task with a Kiro worker

**User story:** As the owner, I want a Kiro worker to build the task with the repo's steering loaded, so that
the plan stays inside Kiro.

#### Acceptance criteria

1. WHEN a task is selected, THE Crosscheck app SHALL start a builder on the `kiro` harness with the repo as its
   working directory, so the repo's steering and `AGENTS.md` load.
2. THE Crosscheck app SHALL give the builder the task text, the cited requirements and the instruction to
   write tests before code.
3. THE Crosscheck app SHALL NOT let the builder commit, push or change branches.
4. IF the builder step ends with no result, THEN THE Crosscheck app SHALL record the step as `failed` and end
   the run with outcome `failed`.

### Requirement 3: Run the check command in a gate step

**User story:** As the owner, I want a script to run the repo's tests after each build, so that review time and
credits are not spent on code that fails its own tests.

#### Acceptance criteria

1. WHEN the builder or a fix step finishes, THE Crosscheck app SHALL run the check command from the repo root
   in a script step that calls no model.
2. THE Crosscheck app SHALL run the check command with no shell, a scrubbed environment, a temporary `HOME`
   and a timeout, and SHALL record the exit code and the last 200 lines of output.
3. IF the check command exits non-zero or times out, THEN THE Crosscheck app SHALL record the gate result as
   `failed` and SHALL NOT start a reviewer for that round.
4. IF the check command cannot be started, THEN THE Crosscheck app SHALL record the gate result as `error`
   with the reason.
5. THE Crosscheck app SHALL provide `local-ci/app-test.sh`, which runs `python3 -m unittest discover` from the
   repo root and exits non-zero on failure or when no tests run.

### Requirement 4: Review on another lab's harness, read only

**User story:** As the owner, I want a reviewer from a different lab than the builder, so that I get an
independent second opinion.

#### Acceptance criteria

1. WHEN the gate result is `passed`, THE Crosscheck app SHALL start a reviewer on the harness named by the run's
   `reviewer` argument, which SHALL be `codex` or `claude` and never `kiro`.
2. THE Crosscheck app SHALL give the reviewer only the task text, the cited requirements and the diff, and
   SHALL start the reviewer in a fresh session with no builder chat.
3. THE Crosscheck app SHALL start the reviewer with a read-only tool list that has no write or shell tool.
4. WHEN a review step ends, THE Crosscheck app SHALL compare a fingerprint of the repo files that git tracks or
   would add (not git-ignored files) taken before the review with one taken after, and IF they differ, THEN THE Crosscheck app SHALL discard the review, record
   the step as `failed` with reason `tree_changed`, and end the run with outcome `failed`.
5. IF the `reviewer` argument is `claude` and spike S1 failed, THEN THE Crosscheck app SHALL refuse the
   argument and use `codex`.

### Requirement 5: Verdict contract

**User story:** As the owner, I want every review to end in a machine-readable verdict, so that the loop never
guesses whether a review passed.

#### Acceptance criteria

1. THE Crosscheck app SHALL instruct the reviewer to end with a last non-empty line that is exactly
   `VERDICT: PASS` or `VERDICT: NEEDS_CHANGES`.
2. WHEN the reviewer's turn ends and its last non-empty line is not a verdict line, THE Crosscheck app SHALL
   block the stop through the reviewer's `Stop` hook with a reason that asks for the verdict line.
3. IF the `Stop` hook has blocked twice in one reviewer session, THEN THE Crosscheck app SHALL allow the stop
   so the session cannot loop.
4. WHEN a review ends, THE Crosscheck app SHALL parse the verdict from the last non-empty line only and keep
   the text before it as findings.
5. IF a review ends with no valid verdict line, THEN THE Crosscheck app SHALL send one follow-up asking for
   the verdict line, and IF the second reply still has none, THEN THE Crosscheck app SHALL record the
   verdict as `none` and end the run with outcome `needs_human`. A missing verdict SHALL NOT count as PASS.

### Requirement 6: One fix round

**User story:** As the owner, I want Kiro to fix review findings once, with a failing test first, so that
review feedback is acted on without an open-ended loop.

#### Acceptance criteria

1. WHEN round 1 ends with a failed gate result or a verdict of `NEEDS_CHANGES`, THE Crosscheck app SHALL start
   a fix step on the `kiro` harness with the failing output or the findings, and the instruction to write a
   failing test first.
2. WHEN the fix step ends, THE Crosscheck app SHALL run the gate step and, if it passed, the review once more
   as round 2.
3. THE Crosscheck app SHALL run at most one fix step per task.
4. IF round 2 ends with a failed gate result, a verdict of `NEEDS_CHANGES` or no verdict, THEN THE Crosscheck
   app SHALL end the run with outcome `needs_human`, mark nothing done, and ask for no approval.

### Requirement 7: A person approves before anything is marked done

**User story:** As the owner, I want nothing to be marked done or merged without my approval, so that I stay
in control of landing.

#### Acceptance criteria

1. WHEN the gate result is `passed` and the verdict is `PASS`, THE Crosscheck app SHALL ask the person for
   approval through `ctx.approve`, with a prompt that shows the task, gate result, verdict and findings.
2. WHILE approval is pending, THE Crosscheck app SHALL NOT change `tasks.md`.
3. WHEN the person approves, THE Crosscheck app SHALL tick the task's checkbox and its sub-task checkboxes in
   `tasks.md`, record the approval in the ledger, and end the run with outcome `approved`.
4. WHEN the person declines, THE Crosscheck app SHALL leave `tasks.md` unchanged, record the decision, and
   end the run with outcome `rejected`.
5. THE Crosscheck app SHALL NOT commit, push, merge or open a pull request. Landing is done by the owner and
   Claude Code outside Crosscheck.

### Requirement 8: Guard as a Crew hook

**User story:** As the owner, I want the guard to ship with the app as a Crew hook, so that workers cannot
commit, leak sign-ins or write outside the repo, even though Crew ignores a repo's `.kiro/hooks`.

#### Acceptance criteria

1. WHEN a tool call is about to run, THE guard SHALL deny it with exit code 2 and a reason on stderr if it is
   a git commit, push, reset, rebase, merge, cherry-pick, revert, am, tag, update-ref, commit-tree,
   filter-branch, replace or notes, a git stash in any form except `list` and `show`, a git branch with `-d`,
   `-D`, `-m`, `-M`, `-c`, `-C` or `-f`, a git checkout or switch of a branch other than the current one, or
   any git command carrying a force flag.
2. THE guard SHALL deny, with exit code 2 and a reason, a read, write or search tool call whose path argument
   names `~/.claude/.credentials.json`, `~/.codex/auth.json` or a path under `~/.local/share/kiro-cli`, and a
   shell tool call whose command string names one, in any spelling of the home directory. THE guard SHALL NOT
   scan file content (`content`, `file_text`, `new_str`, `old_str` or patch bodies), so a worker can write
   tests and docs that mention these paths.
3. THE guard SHALL deny, with exit code 2 and a reason, a file write whose resolved path is outside
   the repo root (the repo the guard script lives in by default, `--root` overrides) or an extra root given
   with `--also-root`, including paths that escape through `..` or a symlink. Each extra root SHALL be an
   absolute, existing directory, else THE guard SHALL exit 2.
4. THE guard SHALL exit 0 for every other tool call.
5. IF the guard cannot parse its input or hits an internal error, THEN THE guard SHALL exit 2 (fail closed).
6. THE Crosscheck app SHALL attach the guard as a `preToolUse` hook on each of its agents. The command SHALL run
   the installed copy through `{APP_ROOT}` and name the owner's explicit roots with `--root` and
   `--also-root`. THE app MAY also provide an installer that adds the guard as a Hooks-page entry in
   `~/.kiro/crew/hooks.json`, which the owner's setup does not use (owner decision, IAC-720 round 3).
7. THE Crosscheck app SHALL record, in `docs/spikes.md`, whether the guard fires for Kiro, Codex and Claude
   Code workers (spike S3), and the writeup SHALL state the result as found.

### Requirement 9: Ledger

**User story:** As the owner, I want one ledger across harnesses, so that I can see who did what for each task.

#### Acceptance criteria

1. WHEN a run starts, a step ends, an approval is decided or a run ends, THE Crosscheck app SHALL append one
   JSON line to the ledger.
2. THE Crosscheck app SHALL record for each step its name, round, harness, model, status, start and end time,
   and Kiro credits (null until supplied).
3. THE Crosscheck app SHALL record for a gate step the check command, exit code and output tail, and for a
   review step the verdict, findings and the requirement numbers it cited.
4. THE Crosscheck app SHALL truncate stored text to a fixed limit and redact credential-shaped strings before
   writing.
5. THE Crosscheck app SHALL provide a command that sets a step's Kiro credits from a reading the owner or
   Claude Code supplies, because the Crew docs read for this spec give no per-step credit figure.
6. WHEN a ledger line cannot be parsed, THE Crosscheck app SHALL skip it, count it, and keep reading.
7. THE Crosscheck app SHALL NOT store chat transcripts, tokens or sign-in data in the ledger.
8. (IAC-733) THE Crosscheck app SHALL record for a gate step the diff numbers computed from the diff it
   reviews: `diff_files`, `lines_added` and `lines_removed` (lines that start with `+` or `-` inside a hunk,
   not the file headers). `run_started` MAY carry a `label`, and `run_finished` MAY carry run-level `credits`.
9. (IAC-733) WHEN a worker reports that the guard denied a tool call, THE Crosscheck app SHALL append one
   ledger line of kind `guard` with `step`, `decision` (`allowed` or `blocked`), `rule` and `command`, the
   command truncated and redacted like other text. The guard script is not changed. Guard events are only as
   complete as the workers' reports.
10. (IAC-733) A ledger written before these fields existed SHALL still fold and render: a missing field
    reads as "not recorded", never as an error or as zero.

### Requirement 10: Dashboard page

**User story:** As the owner, I want a page that shows each task's ledger, so that I can read a run without
opening the files.

#### Acceptance criteria

1. WHEN the owner opens the Crosscheck page, THE Crosscheck app SHALL list tasks newest first with outcome,
   gate result, verdict and Kiro credits.
2. WHEN the owner opens a task, THE Crosscheck app SHALL show its steps with harness and model per step, the
   gate output tail, the findings and the approval decision.
3. THE Crosscheck app SHALL label harness and model as requested values, unless a documented read of Crew's
   session tree supplies the observed backend.
4. THE Crosscheck app SHALL serve the page data from a read-only backend that verifies each request with
   `verify_proxy_request` and declares only the permissions it uses.
5. IF the ledger file is missing or empty, THEN THE Crosscheck app SHALL show an empty state, not an error.
6. (IAC-733) THE Crosscheck page SHALL show one card per run, newest first, headed by the run's label (the
   `label` field when present, else the run id) and showing a chip with the run's state as text and the
   run's total Kiro credits. The chip is green for `approved` and `passed`, amber for `needs_human` and red
   for `failed`. A run with no `run_finished` line is "awaiting approval" when its last review verdict is
   `PASS`, else "in progress", both in a neutral chip. Other outcomes (`rejected`, `no_open_task`,
   `wrong_branch`) use the neutral chip with the outcome as text. This replaces the task list and task view
   of criteria 10.1 and 10.2 and keeps every field they showed.
7. (IAC-733) WHEN the owner activates a card header (a button with `aria-expanded`), THE page SHALL expand a
   timeline of its steps: builder, gate with the test counts, the reviewer's verdict, the fix round, and the
   final outcome with the approval decision. Each step shows its Kiro credits when known, else "credits not
   recorded". The total is the sum of the known step credits plus any run-level credits, and "credits not
   recorded" when there are none.
8. (IAC-733) THE page SHALL show each review round's findings text verbatim in a preformatted block, as React
   text and never as HTML, so a `NEEDS_CHANGES` verdict explains itself.
9. (IAC-733) THE gate test counts SHALL be read from the gate step's `output_tail` ("Ran N tests" and `OK` or
   `FAILED (failures=, errors=)`); when absent the page shows the exit code only. THE page SHALL show the
   latest gate's diff numbers (files changed, lines added and removed) per run, or "not recorded".
10. (IAC-733) THE page SHALL list the run's guard events, `blocked` in red and `allowed` in neutral, or "none
    recorded". Each chip carries its state as text, so colour is never the only signal.
11. (IAC-733) THE page SHALL show a "Crosscheck for Kiro Crew" header with one purple accent colour defined
    once per colour scheme as a CSS variable, no logo image and no copied artwork, SHALL be readable in light
    and dark through `prefers-color-scheme` with text contrast of at least 4.5:1, and SHALL add no dependency
    and no build step.
12. (IAC-733) THE backend SHALL stay read only. Every derived field (state, tone, label, run credits, diff,
    guard events, test counts) SHALL come from `crosscheck/ledger.py` `fold`.

### Requirement 11: Run the loop as a Crew workflow, with a conductor fallback

**User story:** As the owner, I want the loop saved as a Crew workflow, so that each step picks its harness and
I can watch and restart it.

#### Acceptance criteria

1. WHEN spike S2 passes, THE Crosscheck app SHALL run the per-task loop as a saved workflow whose agent steps
   pass `backend=` (`kiro` for build and fix, `codex` or `claude` for review) and whose merge gate is
   `ctx.approve`.
2. WHEN spike S2 fails, THE Crosscheck app SHALL run the same loop from the `crosscheck-conductor` agent in a
   Conductor-mode chat, dispatching workers with `session_create` (always naming `agent` and `backend`) and
   `session_send`.
3. THE Crosscheck app SHALL run its non-model steps (next task, gate, review prompt, verdict parse, tick,
   ledger append) through one command line, `python3 -m crosscheck.cli`, in both routes.
4. IF the workflow script cannot run a subprocess itself, THEN THE Crosscheck app SHALL run each command line
   through a Kiro step restricted to the shell tool, and SHALL record that step's credits as overhead.
5. IF `ctx.agent` raises `BudgetExceeded`, THEN THE Crosscheck app SHALL record the step as `failed` with
   reason `budget_exceeded` and end the run with outcome `failed`.
6. THE Crosscheck app SHALL mark the worker-harness option and the Claude Code and Codex backends as
   Experimental in its README and writeup.

### Requirement 12: Spikes before the build

**User story:** As the owner, I want the two untested routes proven first, so that the design rests on
evidence.

#### Acceptance criteria

1. THE Crosscheck app SHALL record spikes S1, S2 and S3 in `docs/spikes.md`, each with what was run, the
   evidence, a PASS or FAIL, the limits of the result and the Kiro credit delta.
2. WHEN a spike fails, THE Crosscheck app SHALL apply its fallback: reviewer on Codex only for S1, conductor
   dispatch for S2.
3. THE spike record SHALL contain no token, key or sign-in data.

### Requirement 13: Install from a git URL

**User story:** As a Crew user, I want to install Crosscheck from its git URL, so that I can try it without
copying files.

#### Acceptance criteria

1. THE Crosscheck app SHALL keep a valid `app.json` at the repo root so that
   `kirocrew app install <git URL>` finds it.
2. WHEN the app is installed and trusted, THE Crosscheck app SHALL register its three agents and its page.
3. THE README SHALL list the install, trust, enable and guard-install commands in order, and name that the
   backend is third-party code that needs trust.
4. THE README SHALL state that the root defaults to the repo the scripts live in, so the app runs from a
   Mac checkout and from `/work/crosscheck` in the dev container, and that `--root` and `--also-root`
   change what the guard allows. Agent hook commands run the installed copy through `{APP_ROOT}` with the
   owner's explicit roots, so they do not depend on the session cwd, and the reviewer's stop hook keeps its
   retry counts under `{APP_DATA}`. The workflow SHALL require `app_dir` and end `needs_human` with reason
   `app_dir_required` without it. THE README SHALL state the accepted limits: a single quote in the install
   path breaks the hook quoting, the Claude Code and Codex harnesses do not run spec `preToolUse` hooks, and a
   spec hook that crashes or times out only warns in Crew, so the call goes through.

### Requirement 14: Sample spec, README and writeup

**User story:** As a judge or Crew user, I want a small sample spec and an honest writeup, so that I can run the
loop and judge the claims.

#### Acceptance criteria

1. THE Crosscheck app SHALL ship a sample repo under `examples/` with a three-task spec, offline tests and a
   check command.
2. THE writeup SHALL answer "why route Codex and Claude through Kiro?" with each reason in `docs/plan.md`
   section 2 and the limit beside it, and SHALL quote spike results only as recorded.
3. THE writeup SHALL state that nothing merges without approval, that Crosscheck does not commit, and what
   was not tested.
4. THE README and writeup SHALL contain no em dash, en dash, token, key or credential.

### Requirement 15: Run board with working decision buttons (IAC-736)

**User story:** As the person who approves each task, I want the page to show every run as a card with its
steps and findings, and I want its buttons to record my decision for real, so that the loop acts on what I
chose and nothing ships unapproved.

#### Acceptance criteria

1. THE page SHALL show a header (purple left rule, "Crosscheck" with "for Kiro Crew", and the subline
   "Kiro builds. Your tests gate it. A second model checks the diff. Nothing ships until you approve.") and a
   tile grid: "all runs", "needs your approval", "sent back to a human", each a button with `aria-pressed`,
   and a non-button tile "Kiro credits per run, avg". Exactly one button tile SHALL be pressed (default "all
   runs"). Clicking a tile SHALL filter the cards to that group; "all runs" shows every card.
2. WHEN the ledger holds a guard event, THE page SHALL show a red guard banner for the newest one: "Guard held.
   Kiro tried `COMMAND`, and guard.py blocked it at HH:MM:SS before it ran." WHEN it holds none, THE page SHALL
   show no banner.
3. THE page SHALL draw run cards newest first. Each card SHALL show the name ("Take N" from the run label,
   else the run id), a dim subtitle (task title and mode), a badge (Reviewing, Ready for approval, Needs a
   human, Approved, Back to Kiro), one sentence of verdict, a four-step track Build, Gate, Review, Approval
   (Outcome instead of Approval when the run stopped) whose cells have a coloured left bar (green ok, amber
   warn, purple running with a pulsing dot), a heading, a value and a note, and a meta row: branch, credits,
   check command, requirements, and "N files +A -D" only when the ledger has diff numbers. The pulse SHALL
   stop under `prefers-reduced-motion`.
4. A card waiting for approval SHALL have a green border, a details element "See the change before you
   approve" listing files with +/- counts when the ledger has them, and an actions bar reading "You're the
   last step. Approving marks the task done." with buttons "Send back to Kiro" and "Approve".
5. A stopped card SHALL have a details element, open by default, titled "How the loop ran, and N Codex
   findings verbatim", holding an SVG of the run's real steps (Build, Gate, Codex, Fix + Gate, Codex, Stopped,
   with a dashed amber arrow back labelled "N findings sent back to Kiro") and the findings grouped by round,
   each with severity, fixed or open, verbatim text, file:line and requirement ids. Each open finding SHALL
   have the button "Give this to Kiro as one more round".
6. Every details summary SHALL read "Show" when closed and "Hide" when open.
7. WHEN the ledger has no runs, THE page SHALL show "No runs yet", one sentence of explanation and the start
   command in a `pre` block.
8. THE page SHALL use the dark tokens of mock v3 (bg #111216, panel #181a20, panel2 #1f222a, line #2a2d36, ink
   #e9e9ee, dim #9a9caa, mute #6d7080, purple #a78bfa, green #4ade80, amber #f5a524, red #f87171), keep the
   light theme readable through the Crew theme, use Crew's fonts with a monospace fallback, load no web font,
   image or remote asset, add no dependency beyond the host's React, and show the track two by two at phone
   width.
9. WHEN a button is pressed, THE page SHALL send `POST /api/decision` through the Crew proxy with JSON
   `{run_id, action, finding_id}` where `action` is `approve`, `send_back` or `give_to_kiro` and `finding_id`
   is present only for `give_to_kiro`, then reload the ledger and show any error text from a refused call.
10. THE backend SHALL accept one POST route, `/api/decision`, verified with the same HMAC verifier as GET
    over method, target and body. It SHALL answer 4xx for any other method or route, a bad signature, a body
    over the cap (4096 bytes), invalid JSON, an unknown field, an unknown action or an unknown run (404),
    and 409 for a state that does not allow the action.
11. `approve` and `send_back` SHALL be allowed only for a run waiting for approval. `give_to_kiro` SHALL be
    allowed only for an open finding of a stopped run. A second decision on the same run (or the same finding)
    SHALL return 409 and write nothing. An allowed decision SHALL append exactly one ledger event
    `{"kind": "decision", run_id, action, finding_id?, at}` through the existing locked append.
12. `ledger.fold` SHALL apply decision events: `approve` gives the run state Approved with the approval step
    green "Approved, by you"; `send_back` gives "Back to Kiro", amber; `give_to_kiro` marks that finding
    "queued for Kiro" and the button becomes a disabled "Queued for Kiro, round N+1". A ledger with no
    decision event SHALL fold exactly as before.
13. THE loop SHALL honour decisions. IF Kiro Crew gives an app a way to resolve the workflow's `ctx.approve`
    gate, THE app SHALL use it. OTHERWISE `next-task` SHALL report a run with a `give_to_kiro` or `send_back`
    decision as the next work item with the queued findings attached, and a run with an `approve` decision as
    done. No new CLI subcommand, and no change to Kiro permissions, `guard.py` or `stop_hook.py`. The page
    SHALL NOT merge a branch.
14. THE tile filter and the Show/Hide label SHALL be pure functions exported from `ui/index.mjs` and unit
    tested. Existing ledger fixtures SHALL still render.
15. THE README SHALL name the board, the decision route and the limit that a decision is recorded in the
    ledger and acted on by the next loop turn.

### Requirement 16: Run board polish (IAC-738)

**User story:** As the person who approves each task, I want the run board to say what the ledger says, in
plain wording and with readable paths, so that no card contradicts its own review.

#### Acceptance criteria

1. WHEN a run's outcome is `needs_human` with the single reason `approval_unavailable` and its last review
   is PASS, THE fold SHALL give it the state "awaiting approval", and THE page SHALL show it as "Ready for
   approval" with "Send back to Kiro" and "Approve", like any other run waiting for approval. A decision on it
   SHALL change its state as for any run waiting for approval. A run that stopped with a failed review
   SHALL keep the "Needs a human" wording. The card's sentence SHALL follow the outcome reason. Nothing is
   written to a ledger to do this.
2. THE page SHALL show each finding's file path relative to the repo the run worked on, in the finding's
   header line and in the displayed finding text, by removing the run's repo root prefix when it is present.
   THE ledger text SHALL stay verbatim. THE backend SHALL add `repo_root` to each run for display, taken from
   the folder that holds the ledger's `.crosscheck` folder, and writes nothing.
3. THE loop picture SHALL draw the dashed "N findings sent back to Kiro" arc for every run whose earlier
   review rounds had findings, counted from the review rounds in the data, with the right singular or plural.
4. WHEN a run stopped and no `give_to_kiro` decision queued a finding, THE page SHALL say the finding was not
   sent because the run stopped at round N (the last review round). "Queued for Kiro, round N+1" SHALL show
   only for a finding that a `give_to_kiro` decision queued.
5. THE page SHALL use the singular for a count of one in every count label. Rounds SHALL be numbered from 1
   for every run, with a fix round following the round of the review before it, and a step title SHALL not
   repeat the word "round". "credits not recorded" SHALL show once per run, in its meta row. WHEN no run has
   credits, THE credits tile SHALL read "Kiro credits: not recorded" with no number.
6. THE "needs your approval" count SHALL equal the number of cards shown as Ready for approval, and SHALL be
   computed from the folded ledger on every load.
