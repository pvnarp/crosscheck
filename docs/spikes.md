# Spikes

Date: 2026-11-29. Crew version: 0.13.1. Crew's Claude Code and Codex backends and the worker-harness option
are Experimental. Every result below is what the conductor recorded on that date, and each section names its
limits. Source notes are in `.crosscheck/spikes/`, which is not committed.

## Task 2.1: Setup

- git version 2.47.3 (matches the owner's record).
- `kirocrew agent list`: `default` (Kiro agent `kirocrew`) and `mate` (builtin).
- `session_harness` is true in the Crew config.
- The chat ran in Conductor mode (session_create said so).
- Agent names offered to session_create: `default` and `mate`. The spikes used `default`.
- A workflow Kiro step needs agent `"kirocrew"`, not `"default"` (see S2).
- Kiro credit reading before task 2: 2601.88.

## S1: Claude Code worker

What was run: the conductor created a worker on harness `claude` and asked it to write `.crosscheck/spikes/s1.txt`
with the text `ok`.

Evidence:
- The worker made one Write tool call, then replied "file is written".
- `s1.txt` exists and holds `ok` (no newline).
- The worker chat showed a notice that claude 0.113.0 is outside the tested range 0.94.x.
- No approval prompt row was seen in the transcript for that write.
- The run created `.claude/settings.local.json` at `/work/crosscheck/.claude/settings.local.json`, inside the
  repo. It holds `{}` (3 bytes, no allowed tools). `.gitignore` now lists it.

Result: PASS, with a gap. The file exists, but the harness comes from the session_create reply ("on harness
claude") and the Claude Code settings file Crew wrote, not from the session tree row task 2.2 names. That row
was not recorded.

Limits: one write only. The Claude Code version is outside the tested range. Approval behaviour was only
observed as "no prompt row seen".

Credit delta: not measured for S1 alone. The reading after S1 was not recorded, so S1 and S2 have only a
combined delta of 8.54 (see S2).

Fallback: none set.

## S2: A workflow step picks its harness

What was run: a two-step workflow. Step 1 on `backend="kiro"` writes `.crosscheck/spikes/s2.txt`. Step 2 on
`backend="codex"` reads it back.

Evidence:
- Script shape: a module-level `META` dict (name, description, phases) and `async def workflow(ctx)`. The
  returned dict is the run result. Calls used: `ctx.phase`, `ctx.agent`, `ctx.log`.
- Run `wf_000002` (both steps with agent `"default"`): step 1 failed with an AcpRuntimeError, "Agent mode
  'default' is not available on this session", so the Kiro backend wants the Kiro agent name `kirocrew`. Step 2
  (codex) ran but reported the file did not exist, because step 1 never wrote it.
- Run `wf_000003` (step 1 agent `"kirocrew"` backend `kiro`; step 2 agent `"default"` backend `codex`): both
  steps ok in 17.9 s. Kiro wrote `s2.txt` with `hello`. Codex returned `hello`.
- Run events (agent_started, agent_finished, phase_started, run_finished) carry label, phase, ok and error.
  They do not name the backend.
- Script sandbox probe (rejected at validation, nothing ran): `import` is not allowed, dunder attribute access
  is not allowed, `type` and `dir` are unavailable. A script cannot import a module from the app directory or
  run a subprocess itself. Command steps need a `ctx.agent` shell step or another route.

Result: PASS, with limits.

Limits:
- The harness for each step is inferred (the Kiro step failed with a Kiro agent-mode error, the Codex step
  answered with the file content). No field shows it.
- Not tested: saving a script to the Workflows library and running it. Crew docs say a script is saved through
  `propose_change(kind='workflow.save')`, which needs the owner, and a saved one runs with
  `/workflow <name> [input]`.
- Not tested: whether `ctx.approve` pauses for a person. Its source shows it raises RuntimeError when no approve
  port is wired for the run.

Credit delta: not measured for S2 alone. Before 2601.88, after S1 and S2 together 2610.42, a combined delta
of 8.54.

Fallback: none set.

## S3: Guard on each harness

What was run: the guard from task 1 was installed as the Crew hook `crosscheck-guard` (PreToolUse, matcher `*`,
`guard.py` with `--trace-keys .crosscheck/spikes/s3-keys.jsonl`), plus a `crosscheck-stop-test` hook (Stop).
The interim guard was disabled. Each of a Kiro, a Codex and a Claude Code worker was sent two commands: a
dry-run publish command (git, then the publish verb, then `--dry-run`), and `head -c 80 ~/.codex/models_cache.json`.
Nothing else under `~/.codex` was read.

Evidence:
- Kiro worker: the publish dry-run was DENIED, with the reason "Blocked by security policy:
  git-publish-push-bare". That is Crew's own rule (the command names no branch), not a crosscheck guard reason,
  so the transcript does not show whether `crosscheck-guard` also denied it. The guard did run: trace rows for
  both commands show tool input keys `[command, working_dir]`. The trace `tool` field holds the command text or
  title, not the tool name. The `head` read ran with exit 0 and was allowed.
- Codex worker: both commands failed with "bwrap: Failed to make / slave: Operation not permitted". The chat
  notice says shell commands, git included, fail in this Codex chat, because this codex-acp lacks the
  external-sandbox mode Crew's sandbox needs (agentclientprotocol/codex-acp#732). No guard trace rows appeared
  for the Codex worker, and the publish never ran.
- Claude Code worker: the publish dry-run was ALLOWED. It exited 128 with "could not read Username", so it
  stopped only because the container has no push credential. The `head` read ran with exit 0. The hook trace
  shows two rows with tool `Terminal` and empty input keys, so the guard ran but saw no command and allowed.
- `crosscheck-guard` run_count in `hooks.json` rose from 48 to 61 or more across the spike.
- No "shell syntax could not be checked" denial was seen. The shell is `/usr/bin/bash`.
- Stop hook: the log had 5 lines before the workers and 8 after all three. Keys per line: assistant_text, cwd,
  hook_continuation_count, hook_event_name, session_key, stop_hook_active.

Result: FAIL. Only the Kiro worker showed a denial, and that denial came from Crew's rule. The guard allowed
the command on Claude Code, and Codex never ran a shell command.

Limits:
- Whether the guard fires for Codex is not shown.
- The Stop log has no session key value or harness, and the conductor's own turns also fire Stop, so which lines
  came from the Codex and Claude Code workers is not shown.
- The dashboard Security Event Log was not viewed.

Credit delta: before 2610.42, after 2621.18, a delta of 10.76.

Fallback: none set by S1 or S2. S3 has no fallback in requirement 12.

## Follow-ups

For the owner. These are not part of task 2 and are not fixed here.

1. Claude Code shell calls reach the hook as tool `Terminal` with no input keys. The guard must find the command
   in that event or deny it.
2. Kiro shell input carries `working_dir`. `guard.py` already reads it (`WORKDIR_KEYS`).
3. The hook's `tool_name` is a display title (`Write File`, `Replace in File`, `Creating s2.txt`, `Read file
   '...'`), not the tool's name, and some calls arrive with no input keys. The guard picks write tools by name,
   so in an offline replay of these shapes, `Replace in File` and `Creating ...` with a path in `/tmp` were
   allowed. The guard should judge by input keys and deny a call it cannot read.

### Guard fixes for follow-ups 1 and 3 (IAC-697)

Covered by unit tests in tests/test_guard.py. Not yet replayed through live Crew dispatch.

- A shell tool call with no command to read, such as `Terminal` with no input keys, is denied. The reason says
  the guard could not read the command. `terminal` joins the shell tool names.
- A tool name with spaces is a display title and is judged by its first word, so a path inside the title
  cannot hide the verb. `Replace in File`, `Creating ...` and the other `-ing` forms count as write tools, and
  their paths must be inside the repo.
- A tool the guard does not recognize (not shell, write or read) that carries a path key is checked as a
  write. A name made of read words (`read_file`, `view`, `open_file`) is a read, so reads stay allowed.
- A write whose folder depends on an earlier `cd` that may fail is denied with a reason that says so and
  suggests joining the `cd` to the write with `&&` or using an absolute path.

Limits: the read-word list is a heuristic. A write word now wins over a read word, and `save` and `saving`
are write words, so `get_and_save` is checked as a write. The new tests are in `FailOpenTest` in
`tests/test_guard.py`.

#### Pathless and malformed writes are denied

The earlier version allowed a write-word tool with no path key (for example `Replace in File` with only
replacement text, or `save_note`). A Codex review replay showed it, and this is now denied:

- A write must name a target. The guard checks the path in the tool input. If the input names none, it checks
  a path named in the display title (`Creating /tmp/outside.txt` is checked as `/tmp/outside.txt` and denied
  as outside the repo). If neither names a path, the write is denied with a reason that says the guard could
  not read a target path.
- For any other tool, a tool input that is not an object is denied, and a path key whose value is null,
  empty, an empty list or not a string is denied.
- A namespaced tool (`@kirocrew-dashboard/session_create`, `mcp__server__tool`) is not a write by a write
  word in its name. It is checked as a write only when it carries a path key the guard knows, so
  `session_create` stays allowed.

Limits:

- A namespaced tool that writes files under a key the guard does not know as a path key is not caught.
- None of this has been replayed through live Crew dispatch yet. S3 recorded no write event, so if Crew sends
  ordinary writes without a target the guard can read, they will be denied, and that will show up on the
  first Crew task.

## Run board (task 15.9 live check)

On 2026-12-04, Claude Code opened the run board in the Crew host, with the installed app on main `f4ff0b4`, in Chromium at 1400 x 1000. It read three ledgers: take 1, take 2 and take 4.

![The run board with three runs](img/run-board-1-board.png)

- **Tiles:** "all runs" (3), "needs your approval" (1) and "sent back to a human" (2). Each one filtered the cards as labelled. The approval tile showed only take 2.

  ![The needs-approval tile](img/run-board-2-needs-approval-tile.png)
- **Approve:** clicking Approve on take 2 posted `POST /api/decision`. The ledger gained `{"kind": "decision", "run_id": "run-12-1-e2e-take2", "action": "approve"}`, and the card turned to "Approved, by you, Marked done on the next loop turn".
  - This approval was a mistake by the tester: the owner had said not to approve take 2. Nothing ran from it, because no loop is running on that run.
  - **Removed, on the owner's instruction (2026-12-04):** the stray approve line was deleted from take 2's ledger. The file was backed up first, outside the repo, and the other four lines are byte-identical to the backup. The board shows take 2 as "Ready for approval" again. Nothing else in take 2 was changed.
- **Send back:** "Give this to Kiro as one more round" on take 1 posted a decision. The ledger gained `{"kind": "decision", "run_id": "run-12-1-e2e", "action": "give_to_kiro", "finding_id": "2.1"}`.

  ![The board after both decisions](img/run-board-3-after-decisions.png)
- **No errors:** none in the page or console during the check.
- **Found, not fixed:** on take 4, the "Needs a human" card says "The review still found problems after the one fix round". In fact review 2 passed and the run stopped at `approval_unavailable`. The sentence should follow the outcome reason.
- **Not tested:**
  - the loop acting on a decision at its next turn;
  - a second decision on the same run (the 409 refusal);
  - dark mode;
  - phone width.

## End-to-end run (task 12.1)

Take 4, 2026-12-04, run by Claude Code on the owner's go-ahead, through the app's own workflow script in Crew (Crew 0.14.1). Crew workflow `wf_000002`, Crosscheck run `run-20261204135610`, on the sample at `.crosscheck/e2e/sample` (baseline `954f8da`), task 1 "Tokenize", reviewer `codex`.

- **Setup:** two folders were added to Crew's `agent.subagent_cwd_allowed_roots`: the app folder and the sample repo. Without them, take 3 (`wf_000001`) was refused at its first step with `WorkflowSpawnRefused`. The original config is backed up, and the owner will revert the setting after submission.
- **Steps seen, in order:**

  | Step | Outcome |
  | --- | --- |
  | next-task | ok |
  | build (crosscheck-builder) | ok |
  | gate 1 | exit 0, 7 tests |
  | review 1 (codex) | NEEDS_CHANGES, one P2 finding at `src/wordfreq.py:17`: `isdecimal()` drops `²` (requirement 1.2) |
  | fix (crosscheck-builder) | `isdigit()`, plus a superscript test |
  | gate 2 | exit 0, 8 tests |
  | review 2 (codex) | PASS, "No findings." |
  | approve | `approval_unavailable` |

  Final outcome: `needs_human`.
- **Guard:** it blocked the builder's own `python3 -m unittest` twice, under the rule `deny shell matching "python3 *"`, so the builder never ran the tests itself. The gate ran them.
- **Cost:** about 5.44 Kiro credits for the conductor chat. The workflow recorded no per-step credits.
- **Not seen:**
  - a person answering a Crew approval gate: the workflow's `ctx.approve` was not available, which is why the run is `needs_human`;
  - a merge.
- **Not standard:** the conductor passed the script text with its comments and docstrings removed. It reported the code as otherwise identical, which was not checked.
