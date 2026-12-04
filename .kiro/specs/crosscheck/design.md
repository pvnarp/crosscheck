# Design: Crosscheck

## Overview

Crosscheck is a Kiro Crew 0.14.0 app. Its logic lives in small, stdlib-only Python modules that are unit
tested offline. Crew supplies the harnesses, the workflow runner, the hooks and the dashboard. A thin
workflow script (or, as fallback, a conductor agent) strings the modules together.

Facts this design relies on, with their source in the Crew 0.13.1 docs or the plan:

- `ctx.agent(prompt, ..., agent=, cwd=, session=, backend=)` runs one agent on the named harness and returns
  free text, or `None` if the agent died. It raises only `BudgetExceeded`. `ctx.approve(prompt)` is a human
  gate that returns the human's decision as a bool (`workflows/__init__.py`).
- `session_create` takes `agent`, `backend` and `model`. Omitting `agent` inherits the caller's agent, so a
  conductor must always name it. `backend` is offered only while the `session_harness` feature preview is on.
  A conductor's `message` argument is refused, so it creates, then calls `session_send` (`session-control.md`).
- Hooks: a `PreToolUse` exit 2 denies, and stderr goes to the model. A `Stop` hook that prints
  `{"decision": "block", "reason": "..."}` on stdout with exit 0 makes the agent take another turn
  (`steering-and-hooks.md`).
- Crew ignores a repo's `.kiro/hooks`, so the guard ships with the app (`docs/plan.md` section 4).
- The Claude Code and Codex backends and the worker-harness option are **Experimental**.

## Architecture

```
owner / Claude Code (outside Crosscheck)       Crew gateway (native Crew app)
  creates task branch ------------------+       +--------------------------------------------+
  commits, landing gate, merge <---------|-+     | workflows/crosscheck_loop.py  (or conductor)|
                                         | |     |   next-task -> build(kiro) -> gate -> review|
                                         | |     |   (codex|claude, read only) -> fix once ->  |
                                         | |     |   gate -> review -> ctx.approve -> tick     |
                                         | |     +----------+---------------------+-----------+
                                         | |                |                     |
                          .kiro/specs/<name>/        python3 -m crosscheck.cli   agents on 3 harnesses
                          tasks.md, requirements.md    (non-model steps)         guard hook on every tool call
                                         | |                |
                                         | +----------------+--> .crosscheck/ledger.jsonl
                                         |                       ^
                                         +-- Crosscheck page <---+ backend.py (read only)
```

The diagram's left column is the human side. Crosscheck stops at "approved and ticked". It never commits.

## Components and interfaces

| Component | File | Responsibility |
| --- | --- | --- |
| Manifest | `app.json` | Name `crosscheck`, three agents, one page, one backend, minimal permissions |
| Builder agent | `agents/crosscheck-builder.json` | Kiro build and fix. Tools: `fs_read`, `fs_write`, `execute_bash`, `grep`, `glob`. Guard on `preToolUse` |
| Reviewer agent | `agents/crosscheck-reviewer.json` | Read-only review. Tools: `fs_read`, `grep`, `glob`. Guard on `preToolUse`, verdict hook on `stop` |
| Conductor agent | `agents/crosscheck-conductor.json` | Fallback dispatcher. Mounts `@kirocrew-dashboard` and the shell tool for the command line |
| Guard | `crosscheck/guard.py` | `decide(event, root, home, current_branch) -> (allow, reason)` plus a hook entry point |
| Guard installer | `crosscheck/install_guard.py` | Idempotent Hooks-page entry in `~/.kiro/crew/hooks.json` |
| Tasks file | `crosscheck/tasks_file.py` | Parse `tasks.md` and `requirements.md`, pick the open task, tick boxes |
| Gate step | `crosscheck/gate_step.py` | Run the check command, list the repo's files, build the diff, fingerprint the tree |
| Repo finder | `crosscheck/repo.py` | `find_repo(path, root)`: nearest ancestor with a `.git`, else `root`; read a repo's current branch from its `.git/HEAD` |
| Review | `crosscheck/review.py` | Build the review prompt, parse the verdict |
| Stop hook | `crosscheck/stop_hook.py` | Block a stop that has no verdict line, at most twice per session |
| Ledger | `crosscheck/ledger.py` | Append, fold, redact, set credits |
| Command line | `crosscheck/cli.py` | One JSON-in, JSON-out subcommand per non-model step |
| Backend | `crosscheck/backend.py` | `GET /health`, `GET /api/ledger`, `GET /api/ledger/<task>`; read only |
| Workflow | `workflows/crosscheck_loop.py` | The per-task loop |
| Page | `ui/index.mjs` | Hand-written ES module, no build step |
| Sample | `examples/sample/` | A small repo with a three-task spec and offline tests |

### Command line

`python3 -m crosscheck.cli <command>` reads one JSON object on stdin and prints one JSON object on stdout.
Exit 0 means the command ran (its result may say `ok: false`). Exit 1 means a usage or internal error with
`{"error": "<code>"}`.

| Command | Input | Output |
| --- | --- | --- |
| `next-task` | `repo`, `spec`, `protected_branches` | `task` (id, title, text, requirement ids, requirement text, sub-task ids) or `outcome`. `repo` may be any path inside the repo; `repo.find_repo` resolves it |
| `gate` | `repo`, `check_command`, `timeout` | `status` (`passed`, `failed`, `error`), `exit_code`, `output_tail`, `diff` |
| `fingerprint` | `repo` | `digest` |
| `review-prompt` | `task`, `diff` | `prompt` |
| `parse-verdict` | `text` | `verdict` (`PASS`, `NEEDS_CHANGES`, `none`), `findings` |
| `mark-done` | `repo`, `spec`, `task_id` | `ticked` (list of ids) |
| `ledger-append` | one ledger event | `ok` |
| `ledger-credits` | `run_id`, `task_id`, `step`, `round`, `credits` | `ok` |

## The per-task loop as a saved Crew workflow

The loop is a workflow so each step picks its harness and a person can watch and restart it.
Sketch, using only methods on the frozen `WorkflowContext` (the entry-point name and signature are not in
the docs read for this spec, and spike S2 records them):

```python
async def run(ctx):
    a = ctx.args                          # repo, spec, reviewer ("codex"|"claude"), check_command
    t = await cmd(ctx, "next-task", repo=a["repo"], spec=a["spec"])
    if "outcome" in t:
        return t                          # no_open_task, wrong_branch, or a named error
    task, run_id = t["task"], new_run_id(ctx.now)
    await ledger(ctx, "run_started", run_id, task)

    ctx.phase("build")
    out = await ctx.agent(build_prompt(task), agent="crosscheck-builder", backend="kiro",
                          cwd=a["repo"], label="build", phase="build")
    # out is None -> record step failed, end with outcome "failed"

    for rnd in (1, 2):
        ctx.phase(f"gate {rnd}")
        g = await cmd(ctx, "gate", repo=a["repo"], check_command=a["check_command"])
        if g["status"] == "passed":
            before = (await cmd(ctx, "fingerprint", repo=a["repo"]))["digest"]
            p = await cmd(ctx, "review-prompt", task=task, diff=g["diff"])
            text = await ctx.agent(p["prompt"], agent="crosscheck-reviewer", backend=a["reviewer"],
                                   cwd=a["repo"], label=f"review {rnd}", phase=f"review {rnd}")
            after = (await cmd(ctx, "fingerprint", repo=a["repo"]))["digest"]
            # after != before -> step failed "tree_changed", outcome "failed"
            v = await cmd(ctx, "parse-verdict", text=text)
            # v["verdict"] == "none" -> one follow-up, then outcome "needs_human"
            if v["verdict"] == "PASS":
                break
        if rnd == 2:
            return outcome("needs_human")
        fix = await ctx.agent(fix_prompt(task, g, v), agent="crosscheck-builder", backend="kiro",
                              cwd=a["repo"], label="fix", phase="fix")

    ok = await ctx.approve(approval_prompt(task, g, v))
    if ok:
        await cmd(ctx, "mark-done", repo=a["repo"], spec=a["spec"], task_id=task["id"])
    return outcome("approved" if ok else "rejected")
```

Decisions behind the sketch:

- **Backend per step.** `backend="kiro"` for build and fix. The reviewer uses `a["reviewer"]`. Each review is
  an isolated subagent (no `session=`), so the reviewer never sees the builder's chat. The fix prompt is
  self-contained, so build and fix need no shared session.
- **Working directory.** `cwd=a["repo"]` so the builder loads the repo's steering and `AGENTS.md`.
- **Agent names.** `agent=` must be a name recorded in `docs/spikes.md`: a built-in or installed name from
  spike S1's `kirocrew agent list` record, or an app agent name that the install task records. The names
  `crosscheck-builder`, `crosscheck-reviewer` and `crosscheck-conductor` in this sketch are the manifest
  names, and the loop uses whatever name the install task shows Crew registered for them.
- **Repo.** `a["repo"]` is a git repo of its own. For the recorded end-to-end run it is a copy of
  `examples/sample` at `<root>/.crosscheck/e2e/sample` that Claude Code made into a git repo with
  one baseline commit and a task branch, because workers never commit and a subfolder of the Crosscheck repo
  is not a repo of its own (its `git diff HEAD` would include the parent's changes and its branch would be the
  parent's). The loop passes `a["repo"]` through `find_repo`, so a path inside a repo also works.
- **One fix round.** A failed gate or a `NEEDS_CHANGES` verdict in round 1 leads to one fix step, then round 2.
  Round 2 failing ends the run `needs_human` with no approval request. This is the reading of plan section 1
  step 4 used here. A failed gate in round 1 skips the review and goes straight to the fix.
- **Approval.** `ctx.approve` runs only for a passed gate and a `PASS` verdict. A `False` result changes
  nothing. Tick happens after approval, never before.
- **Non-model steps.** `cmd(ctx, name, **kw)` runs `python3 -m crosscheck.cli <name>`. If the workflow
  script may run a subprocess itself (S2 records this), `cmd` does that and costs no credits. If it may not,
  `cmd` is a `ctx.agent` step on `kiro` whose agent has only the shell tool, with a one-line prompt that runs
  the command and returns stdout. That costs credits, and the ledger marks such steps `overhead`.
- **Failure.** `BudgetExceeded` and a `None` agent result are caught at each step, written to the ledger and
  turned into outcome `failed`.
- **Saving.** How a script reaches the Workflows library is not in the docs read for this spec. Spike S2
  records the steps used, and the install task repeats them in the README.

### Conductor fallback

If S2 fails, `agents/crosscheck-conductor.json` runs the same sequence in a Conductor-mode chat:

1. `session_create(agent="crosscheck-builder", backend="kiro", title=...)` (using the registered names the
   install task records), then `session_send` with the build
   prompt. It never passes `message` to `session_create`.
2. Read the result with `session_read_message`, using `since` to avoid re-reading.
3. Run each `python3 -m crosscheck.cli` command through its shell tool.
4. `session_create(agent="crosscheck-reviewer", backend="<codex|claude>")`, `session_send` the review prompt.
5. Ask the person for approval in the chat and wait for the reply. Tick only after a clear yes.

Both routes read the same prompts from `crosscheck/review.py` and write the same ledger lines.

## The guard as a Crew hook

Why a hook: Crew does not run a repo's `.kiro/hooks`. Per the Crew docs, a spec `preToolUse` hook is run by
kiro-cli itself and by Crew on KAS, but not on Claude Code or Codex, while a Hooks-page `PreToolUse` hook does
run on a Claude Code permission request. The final choice (owner decision, IAC-720) is per-agent
`preToolUse` hooks on the three Crosscheck agents. The Hooks-page installer (`install_guard`) stays in the
repo as an optional tool that the owner's setup does not use. Spike S3 records what actually fires.

1. **Agent specs.** Each Crosscheck agent has `"hooks": {"preToolUse": [{"matcher": "*", "command":
   "python3 '{APP_ROOT}/crosscheck/guard.py' --root '<crosscheck checkout>' --also-root '<coldspot checkout>'"}]}`
   (owner decision, IAC-720 round 3). Crew fills `{APP_ROOT}` (and `{APP_DATA}`) when it registers the agent
   and runs the command with `/bin/sh -c`, so the trusted installed copy runs, whatever the session cwd is,
   and the two roots are the owner's explicit Mac paths (another machine edits them in the three agent
   files). The paths are single quoted. This travels with the app.
2. **Hooks page (optional, not used by the owner).** `python3 -m crosscheck.install_guard [--also-root DIR]...`
   adds an entry named `crosscheck-guard` (event `PreToolUse`, matcher `*`, timeout 10) to the `hooks` list in
   `~/.kiro/crew/hooks.json`, replacing an entry of the same name, and refuses to touch a file that is not
   valid JSON. Its command holds the absolute path of the `guard.py` it ships with. The owner dropped the global
   hook and the session map, so the installer has no scope flag.

Accepted limits: a single quote in the install path breaks out of the quoting (Crew computes the path from the
app name, so an agent cannot choose it). The Claude Code and Codex harnesses (Experimental) do not run spec
`preToolUse` hooks, so the guard is not in force there. In Crew a spec hook that crashes or times out only
warns and the call goes through. The default spec hook timeout is 30 seconds (`HOOK_TIMEOUT_DEFAULT` in
`kiro_crew/hooks.py`, maximum 300) and the agent files set none, so the guard bounds its own glob expansion:
a budget of 20000 directory entries listed and 2 seconds, past which it denies.

Hook input is the event JSON on stdin (`tool_name`, `tool_input`, `session_key`, and `cwd` when present). Hooks
run with an allowlisted environment, so the guard takes its settings from argv (`--root`, `--also-root`,
`--home`), defaulting to the repo the script lives in (the parent of the `crosscheck/` folder, resolved with
realpath) and the process home. `--also-root` (repeatable) adds allowed repo roots; each must be an absolute,
existing directory, else the guard fails closed. The current branch comes from `<repo>/.git/HEAD`,
where `repo = find_repo(event cwd, root)` (the event's `cwd` when it has one, else `--root`), so a nested
repo such as the end-to-end sample uses its own branch. The key names inside `tool_input` differ by tool and
harness and are not fully documented, so the guard reads them tolerantly (`command`, `cmd`, `path`,
`file_path`, `filePath`, `paths`, `file`). `--trace-keys FILE` appends the tool name, the key names (never values) of each call, and a boolean `has_command` (true when the input holds a non-empty command string), so spike S3 can record the real shapes.

### Rules

| Rule | Applies to | Deny when |
| --- | --- | --- |
| Git write | Shell tools (`shell`, `execute_bash`, `Bash`, `run_command`, `control_bash_process`), and any call whose input holds a non-empty `command` string, whatever its name (IAC-724: Crew hands a spec hook a KAS working-directory permission check named as a read, such as `read` or `fs_read`, with the shell input; a write-named call that carries a command also keeps every write check) | A git invocation, found by splitting on `&&`, `\|\|`, `;`, `\|`, newlines and `-c` wrappers (`bash -c`, `sh -c`), whose subcommand is `commit`, `push`, `reset`, `rebase`, `merge`, `cherry-pick`, `revert`, `am`, `tag`, `update-ref`, `commit-tree`, `filter-branch`, `replace` or `notes`, or `stash` with any operand except `list` and `show`, or `branch` with `-d`, `-D`, `-m`, `-M`, `-c`, `-C` or `-f` (also inside a short-flag cluster), after skipping git's own options such as `-C <dir>` and `-c k=v` |
| Branch switch | Same | Subcommand is `checkout` or `switch` and its first operand is not the current branch. If the branch cannot be read, deny. `checkout -- <path>` is denied too (conservative) |
| Force flag | Same | A git invocation with `--force`, `-f`, `--force-with-lease`, `--force-if-includes`, or a short-flag cluster containing `f` |
| Sign-in access | Path keys (`path`, `file_path`, `filePath`, `paths`, `file`) of read, write and search tools (`fs_read`, `Read`, `grep`, `glob`, `Grep`, `Glob` and the write tools below), and the command string (`command`, `cmd`) of shell tools | The value resolves to or contains `~/.claude/.credentials.json`, `~/.codex/auth.json` or `~/.local/share/kiro-cli`, in any of the spellings `~`, `$HOME`, `${HOME}` and the absolute home. File content keys (`content`, `file_text`, `new_str`, `old_str`, `patch` and `diff` bodies) are never scanned, because the builder must be able to write tests, steering and design text that name these paths |
| Write outside repo | Write tools (`write`, `fs_write`, `Write`, `Edit`, `str_replace`, `fs_append`, `delete_file`, `apply_patch`) and shell redirects | A path key resolves (`realpath`, so `..` and symlinks count) outside `--root`. For shell, redirect targets (`>`, `>>`) and `tee` targets are checked |

Exit codes: 0 allow, 2 deny with a one-line reason on stderr that names the rule and says what to do instead.
Any exception, empty input or invalid JSON exits 2.

Limits, stated in the writeup: the shell checks are pattern-based. A command built at run time
(`eval`, a script the worker writes first) can evade them. The guard stops accidents and obvious attempts. Crew runs as the native macOS app under the owner's account, so tool calls run
with the owner's own user rights, and the owner's sign-ins sit in the same home directory. The Kiro Crew 0.14.1
CLI help for `kirocrew chat` says `--no-jail` is "a no-op on the public edition, which has no jail backend", so
no process jail is assumed. What remains is the per-agent guard (pattern based, KAS sessions only, and a hook
crash or timeout only warns), the owner's Kiro permissions file, and the owner's review of every change. The
native isolation was not independently verified. The guard is Crew-side and spike S3 decides which harnesses
it reaches.

## The verdict contract

- **Prompt.** `review.py` builds a prompt from the task text, the cited requirement text and the diff. It
  states the reviewer is read only, to judge the diff against the cited criteria, to put findings first as a
  list with file and line where it can, and to finish with the last non-empty line exactly
  `VERDICT: PASS` or `VERDICT: NEEDS_CHANGES`, with nothing after it.
- **Parser.** `parse_verdict(text)` takes the last non-empty line, strips whitespace, and matches
  `^VERDICT: (PASS|NEEDS_CHANGES)$` (case sensitive). It returns the verdict and the preceding text as
  findings. Anything else returns `none` with the whole text as findings. A verdict line in the middle of the
  text does not count.
- **Stop hook.** The reviewer agent has `"hooks": {"stop": [{"command": "python3
  '{APP_ROOT}/crosscheck/stop_hook.py' --root '{APP_DATA}'"}]}`. It reads the Stop event from stdin (`assistant_text`, with
  `assistant_response` as the kiro-cli spelling). If the last non-empty line is a verdict line it exits 0 with
  no output. Otherwise it prints `{"decision": "block", "reason": "End your review with the line VERDICT: PASS
  or VERDICT: NEEDS_CHANGES."}` and exits 0. It counts blocks per `session_key` in
  `<root>/.crosscheck/stop-count/<session_key>`, where root is `{APP_DATA}` (the app data folder, not the
  installed copy or the target repo), and, after two blocks, exits 0 with no output so the session
  cannot loop. Ordinary exit 0 output is ignored by Crew, so logging never continues a session.
- **Backstop.** The Stop hook is not trusted alone. The loop parses the final text itself, sends one
  follow-up if the verdict is missing, and ends `needs_human` if it is still missing. Whether Stop hooks fire
  on Codex and Claude Code reviewers is recorded in the S3 evidence. Crew's docs say it fires the Stop event on
  those backends, and this is unverified until then.
- **Read-only reviewer.** The reviewer's `tools` list has no write or shell tool. That is enforced by the
  harness only in part: on Claude Code a non-empty `tools` list is not applied to the built-in tools, and on
  Codex the session is fixed read-only by Crew. So the loop also fingerprints the repo (path, size, mtime for
  every file in the file list below) before and after each review and discards a review if it
  changed. The list holds only files git tracks or would add, so a git-ignored file that a harness writes
  during the review does not count: Crew writes `<work_dir>/.claude/settings.local.json` for a Claude Code
  session (Crew docs `agent-spec-fields.md`), and `.gitignore` lists it. Spike S1 checks the Claude allow list
  and records where that file appeared.

## Data models

### tasks.md and requirements.md

`tasks_file.parse_tasks(text)` returns a list of `Task(id, title, state, requirement_ids, subtasks, line)`.

- Top-level: `- [ ] 3. Title`. Sub-task: indented `- [ ] 3.1 Title`. States: `[ ]` open, `[-]` in progress,
  `[x]` done.
- Citations: a line `_Requirements: 1.1, 2_` inside the task. An id `N` means the whole requirement. An id
  `N.M` means criterion M of requirement N.
- `parse_requirements(text)` reads `### Requirement N: Title` blocks, the `**User story:**` line, and numbered
  criteria `M. ...` under `#### Acceptance criteria`. `requirement_text(reqs, ids)` returns the story and the cited
  criteria. An unknown id raises `UnknownRequirement`.
- `mark_done(text, task_id)` returns new text with that top-level box and its sub-task boxes set to `[x]`
  and changes nothing else. A task already done returns the text unchanged.

### Ledger line

One JSON object per line in `<repo>/.crosscheck/ledger.jsonl`. Common fields: `schema` (1), `ts`, `run_id`,
`task_id`, `kind`.

| `kind` | Extra fields |
| --- | --- |
| `run_started` | `spec`, `task_title`, `branch`, `reviewer`, `check_command`, optional `label` (IAC-733) |
| `step` | `step` (`build`, `gate`, `review`, `fix`, `overhead`), `round`, `harness` (`kiro`, `codex`, `claude`, `script`), `model` (string or null), `status` (`ok`, `failed`, `error`, `skipped`, `no_verdict`), `started_at`, `ended_at`, `credits` (number or null), `session_key` (string or null), plus for gate: `check_command`, `exit_code`, `output_tail`, and for review: `verdict`, `findings`, `requirement_ids`, `reason` |
| `approval` | `decision` (`approved`, `rejected`), `by` (`human`) |
| `credits` | `step`, `round`, `credits` (later reading that overrides the step's value) |
| `run_finished` | `outcome` (`approved`, `rejected`, `needs_human`, `failed`, `no_open_task`, `wrong_branch`), `reason`, optional `credits` (a run-level reading, IAC-733) |
| `guard` (IAC-733) | `step`, `round`, `decision` (`allowed`, `blocked`), `rule`, `command` (short, redacted). Written through `ledger-append` by whoever sees a worker report a guard denial (the conductor, or the workflow from a worker reply line starting `GUARD DENIED: <rule> \| <command>`, lines that still hold the template placeholders are ignored). The workflow records at most 20 per step (the rest are counted in one log line), cuts rule to 200 and command to 300 characters, records them from any worker reply that came back before the step's own event, and treats a failed guard write as non-fatal (logged). The guard script is unchanged, so these events are only as complete as the workers' reports |

A gate `step` line also carries `diff_files`, `lines_added` and `lines_removed` (IAC-733), counted by the
workflow from the diff the gate command returned (lines starting `+` or `-` after a file's first `@@`).

`harness` and `model` are the values requested for the step. The page labels them "requested" unless a
documented read of Crew's session tree (not found in the docs read for this spec) supplies the observed one.

`ledger.fold(lines)` returns per-task views: steps in order (credits overridden by later `credits` lines),
gate and verdict of the last round, approval, outcome and total credits (sum of non-null). It skips lines
that fail to parse and reports a `skipped` count.

Dashboard fields (IAC-733), all derived in `fold` so the backend stays read only and old ledgers still fold
(a missing field gives `None`, which the page shows as "not recorded"):

- `label`: the optional `run_started` `label`. The page shows `label` when present, else `run_id`.
- `state` and `tone`: the outcome and its chip colour. `approved` and `passed` are green, `needs_human` amber,
  `failed` red, any other outcome neutral. With no `run_finished` line the state is "awaiting approval" when
  the last review verdict is `PASS`, else "in progress", both neutral. The run that paused at the approval
  step with no `run_finished` line is the awaiting case, not a writer bug.
- `credits`: the sum of the known step credits plus `run_credits` (the `run_finished` `credits`), `None` when
  nothing is known (Crew 0.14.1 gives no per-step figure).
- `diff`: `{files, added, removed}` from the latest gate step that has `diff_files`, `lines_added` and
  `lines_removed`, else `None`.
- `tests` on each gate step and on `gate`: `parse_test_counts(output_tail)` reads "Ran N tests" and `OK` or
  `FAILED (failures=, errors=)` and returns `{ran, result, failures, errors}`, or `None` (the page then shows the
  exit code only).
- `guard`: the run's `guard` events in order.

`redact(text)` truncates to 4000 characters and replaces credential-shaped substrings (an `Authorization:`
or `Bearer` value, `sk-`, `ghp_` and `github_pat_` prefixes, long base64 or hex runs after `key`, `token`,
`secret` or `password`). Since IAC-733 it also masks `-u user:pass` and `--user user:pass`, the values of
`--password`, `--passwd`, `--token`, `--secret` and `--api-key` (space or `=`, any length), `scheme://user:pass@host`,
AWS access key ids (`AKIA` or `ASIA` plus 16 characters) and Slack tokens (`xoxb-`, `xoxp-`, `xoxa-`, `xoxr-`,
`xoxs-`). Redaction is a safety net, not a guarantee, and the ledger stores no transcripts.

## Gate step details

- Command: `shlex.split(check_command)`, `subprocess.run` with `shell=False`, `cwd=repo`, a timeout (default
  600 seconds), `env={"PATH": <system path>, "HOME": <temp dir>, "PYTHONDONTWRITEBYTECODE": "1"}`.
- Result: `passed` for exit 0, `failed` for non-zero or timeout, `error` if the process cannot start.
  Output is the last 200 lines of stdout and stderr, redacted.
- File list: `list_files(repo, runner)` reads `git ls-files -co --exclude-standard` through an injected runner
  and returns the paths that exist. If git is unavailable (the runner raises or exits non-zero), it walks the
  tree and skips `.git`, `local`, `.crosscheck` and `node_modules`. The fingerprint and the dash test both use
  this list, so the git-ignored `local/` folder (Crew's App Kit docs, which contain em dashes) is out of both
  and the workers and the landing gate's snapshot see the same files.
- Diff: `git diff HEAD` plus each untracked file (`git ls-files --others --exclude-standard`) rendered as an
  added file. The commands are read only. Install from a git URL already needs `git` where Crew runs,
  and the build records `git --version` there. If git is absent the step returns `error: git_unavailable`.
- Limit: the check command runs where Crew runs, whose home holds sign-ins. The scrubbed environment and
  temporary `HOME` keep them out of the process environment, not out of reach by absolute path. The guard does
  not cover this script. The landing gate on the Mac remains the check that counts for merging.

## Dashboard page and backend

- `app.json` declares `backend` (Python, port `auto`, `healthCheck` `/health`), `ui.pages` with one route
  `/apps/crosscheck`, and `permissions` limited to what the page calls. `network` stays false. The exact
  `permissions.api` entries are set when the page is built, after reading the API reference sections on
  `permissions.api` and `verify_proxy_request`.
- `backend.py` uses `http.server` from the standard library, binds the assigned port on loopback, serves only
  GET, and calls `verify_proxy_request` on each request through a small adapter (`auth.py`-style function in
  the same file) so tests inject a fake. The ledger paths are resolved on every request, in this order:
  `CROSSCHECK_LEDGER` when set and non-empty (one path); else the absolute paths listed one per line in
  `<KIROCREW_HOME>/apps/<KIROCREW_APP_NAME>/data/ledgers.txt` (blank lines and `#` lines skipped, relative
  paths skipped, at most 50 paths, file read up to 64 KiB, app name must match `^[A-Za-z0-9._-]{1,64}$` and
  not be `.` or `..`); else `<root>/.crosscheck/ledger.jsonl`, where root is the repo the module lives in. The
  list exists because Crew passes no app-specific environment to the backend, and the loop writes the ledger
  in each target repo (`<target repo>/.crosscheck/ledger.jsonl`), not in the installed app. The events of all
  files are concatenated in order and folded together; a missing file adds nothing (IAC-732).
- `ui/index.mjs` default-exports a React component written with `createElement` from the host-provided
  `"react"`, so there is no build step and no npm dependency. Whether the host accepts a hand-written module at
  `ui.entry` is checked when the page is installed, and the fallback is the App Kit's Vite scaffold, which
  would add dev dependencies and needs an owner decision.
  (IAC-733) The page is a run dashboard: it fetches `/api/ledger` once and draws one card per run (newest
  first). The card header is a button with `aria-expanded` that opens a timeline (builder, gate with test
  counts, reviewer verdict with its findings verbatim in a `pre` block, fix round, final outcome and
  approval), then the run's guard events. The always visible line shows task, branch, diff summary, gate,
  verdict and guard counts. Styling is one `<style>` element made by the module, with the accent colour as a
  CSS variable (`#7c3aed` light, a lighter tone of the same hue in dark) and `prefers-color-scheme` for dark.
  Chips carry text. No image, font or remote asset is loaded. A unit test parses the palettes from the module
  text and checks 4.5:1 contrast for each text and background pair in both schemes. The render itself is not
  covered by an automated test.
- `.crosscheck/` and `.claude/settings.local.json` are added to `.gitignore`. `.kiro/` is never ignored.

## Install

The root defaults to the repo the scripts live in (the parent of the `crosscheck/` folder, resolved with
realpath), so the same checkout works at `/work/crosscheck` in the dev container and at any Mac path. The
guard, stop hook and backend ledger defaults follow it, and `--root` overrides it. The agent hooks do not rely
on that default: they run the installed copy through `{APP_ROOT}` and pass the owner's explicit roots. The
workflow requires `app_dir` (the absolute path of the installed app) in its args and ends `needs_human` with
reason `app_dir_required` without it, so it never runs a command from the session cwd.

`app.json` sits at the repo root. The owner runs, in order: `kirocrew app install <git URL>`, trust the app in
the App Store or Settings (an untrusted third-party app cannot be enabled), `kirocrew app enable crosscheck`,
then optionally `python3 -m crosscheck.install_guard` (the owner does not use it). The installed copy of the app is separate from the mounted repo,
so after changes the owner runs `kirocrew app update crosscheck`. The guard commands in the agent specs run
the installed copy through `{APP_ROOT}` and name the owner's roots, so they work from any session cwd. App agents register under the app's
namespace, so the install task records the exact agent names Crew shows and uses them in `agent=`.

## Error handling

| Situation | Behaviour |
| --- | --- |
| Missing or malformed spec file, unknown requirement id | `next-task` returns `{"error": "<code>"}`, no worker starts |
| Branch is protected or unreadable | Outcome `wrong_branch`, no worker starts |
| Builder or fixer returns `None` | Step `failed`, outcome `failed` |
| Check command fails | Gate `failed`, no reviewer that round, one fix, then round 2 |
| Check command not startable, git missing | Gate `error` with the reason, outcome `failed` |
| Reviewer returns `None` | Step `failed`, outcome `failed` |
| Repo changed during review | Review discarded, step `failed` (`tree_changed`), outcome `failed` |
| No verdict after one follow-up | Verdict `none`, outcome `needs_human`, never treated as PASS |
| Round 2 not clean | Outcome `needs_human`, no approval requested, nothing ticked |
| Approval declined | Outcome `rejected`, `tasks.md` unchanged |
| `BudgetExceeded` | Step `failed` (`budget_exceeded`), outcome `failed` |
| Ledger line unparseable | Skipped and counted, never raises |
| Ledger write fails | The step result is returned and the run ends `failed` with reason `ledger_write` |
| Guard error or bad input | Exit 2 (deny) |
| Workflow route fails S2, `session_harness` preview off | Use the conductor fallback; `session_create` with `backend` would be refused with `session_harness_preview_off` |
| S1 fails | `reviewer` is `codex` only |

## Testing strategy

- Python standard library `unittest` only, no new dependency. Tests run offline from the repo root with
  `python3 -m unittest` (and `python3 -m unittest discover`, which `local-ci/app-test.sh` runs).
- Tests live in `tests/` (a package with `__init__.py`), one file per module: `test_guard.py`,
  `test_install_guard.py`, `test_tasks_file.py`, `test_gate_step.py`, `test_review.py`, `test_stop_hook.py`,
  `test_ledger.py`, `test_cli.py`, `test_backend.py`, `test_loop.py`, `test_manifest.py`, `test_repo.py`.
- The landing gate runs the tests in a container with the repo at `/snap` and no network. Tests therefore
  derive paths from `__file__`, use `tempfile` for repos, homes and ledgers, and pass `root` and `home`
  explicitly. No test reads `/work/crosscheck`, a Mac path, `~`, the network or a real sign-in file.
- Guard tests cover every rule with allowed and denied cases, including `git -C x push`, `bash -c "git
  commit"`, chained commands, `checkout` of the current and of another branch, short-flag clusters, every
  history writer (`merge`, `cherry-pick`, `revert`, `am`, `tag`, `update-ref`, `commit-tree`, `filter-branch`,
  `replace`, `notes`, `stash` forms, `branch` flags) with `stash list`, `stash show` and plain `branch`
  allowed, each home spelling for each sign-in path, a write whose content names a sign-in path allowed while
  a read of that path is denied, `..` and symlink escapes, a nested repo (branch read from the event `cwd`'s
  own `.git/HEAD`, not the root's), malformed input and the fail-closed exit. A
  few tests run the script as a subprocess to check exit codes and stderr.
- Parser tests use fixture text, including this spec's own `tasks.md`. Gate and diff tests inject a runner
  function instead of calling real git. Gate tests run `sys.executable` on a tiny script for pass, fail and
  timeout.
- `test_loop.py` runs the workflow script against a fake `ctx` that records `agent`, `approve`, `phase` and
  `log` calls and returns scripted answers. It checks harness per step, one fix at most, no approval on a
  failed round 2, no tick without approval, and the failure paths.
- `test_manifest.py` checks that
  `app.json` parses, every file it names exists, each agent is valid JSON with
  the expected `tools`, `hooks` and no write or shell tool on the reviewer, and that no file in the file list
  (git-tracked or would-be-added files, from an injected runner, with the tree-walk fallback) contains an em
  dash or en dash.
- Not covered by automated tests: the page's rendering, the real Crew hook and workflow runtime, and the
  Codex and Claude Code backends. These are covered by spikes S1 to S3 and by the recorded end-to-end run,
  and the writeup says so.

## Run board (IAC-736)

Rebuild of `ui/index.mjs` to the owner's mock v3, plus one POST route. Python stdlib and the host's React
only. Scope is core function, not polish.

### Components (all `createElement`, one module)

`Header`, `Tiles` (three `aria-pressed` buttons and one plain tile), `GuardBanner`, `RunCard` with `Track`
(four cells), `Badge`, `Meta`, `ApprovalBar` with `ChangeDetails`, `LoopDetails` (SVG built from the run's
steps, then `Findings` by round with `FindingRow`), `Disclosure` (a `details` whose summary text comes from
`disclosureLabel(open)`), `Empty`. Styling is one `<style>` element: the dark tokens are CSS variables, the
light theme uses the Crew theme variables with the same names as fallbacks, `font-family` is Crew's with
`ui-monospace, monospace` for code, and a `@media (max-width: 600px)` rule makes the track two columns. The
pulse animation sits under `@media (prefers-reduced-motion: no-preference)`.

Pure functions exported by name from the module (the default export stays the component):
`filterRuns(runs, tile)` (`tile` is `all`, `approval` or `human`; `approval` is state "awaiting approval",
`human` is outcome `needs_human`), `tileCounts(runs)`, `disclosureLabel(open)` ("Show" closed, "Hide" open),
`runName(run)`, `decisionBody(runId, action, findingId)`.

### Data flow

Page `GET /api/ledger` (folded runs) renders cards. A button calls `POST /api/decision` with
`{run_id, action, finding_id?}`; on 2xx or any error it reloads the ledger. The backend verifies the HMAC
over method, target and body, caps the body at 4096 bytes, parses JSON, folds the ledger, checks the run
and state, and appends one event with the existing locked `ledger.append`. The card then re-renders from the
fold. `task_id` for the event comes from the run, not from the request.

### Decision event schema

`{"schema":1,"kind":"decision","run_id","task_id","action":"approve"|"send_back"|"give_to_kiro",
"finding_id"?,"at":"<ISO 8601 UTC>","ts"}`. `decision` joins `KINDS`; `action`, `finding_id` and `at` join
`FIELDS` as short strings. Required: `run_id`, `action`, `at`, and `finding_id` for `give_to_kiro`. Finding ids
are made by `fold` from each review step's `findings` text: `<round>.<n>`, `n` counting findings in order of
appearance (the existing verdict parser in `review.py` is reused for splitting, and severity, file:line and
requirement ids are read from the text where present). A finding is open unless a later round's review no
longer reports it, or a decision queued it.

Fold results: `approve` sets state "approved", tone green, approval step "Approved, by you"; `send_back` sets
state "back to kiro", tone amber; `give_to_kiro` sets `queued: true` and `queued_round` (stopped round + 1) on
that finding. State rules for the route: waiting for approval is the existing "awaiting approval" state with
no decision yet; a stopped run is outcome `needs_human`.

### Approval API finding

Searched `local/reference/app-kit/api-reference.md` and `manifest-reference.md` (the App Kit docs installed
with KiroCrew.app 0.14.1) for a way for an app to resolve the workflow's own `ctx.approve`. Neither document
describes one: no `permissions.api` entry, backend callback or workflow call that answers an approval. The host
has internal approval resolvers (`shared_crew/decisions.py`, `resolve_approval_by_id`), but they are not part
of the App Kit surface, so an app must not depend on them. `docs/spikes.md` also records `ctx.approve` as
untested for pausing. Task 15.1 re-checks this in one pass; if an app-facing API is found the build records
its name here and uses it, otherwise this fallback stands.

Re-check result (task 15.1, App Kit docs installed with KiroCrew.app 0.14.1, read in the dev container):
no app-facing call resolves a workflow `ctx.approve` gate, so the fallback stands. The nearest API is
`POST /api/approvals/{id}/{action}` (SDK name `resolveApproval`) in `api-reference.md`, section "Approvals".
It resolves a pending tool action on a slot the app owns or on a local user session, and it needs
`permissions.sessionApproval` plus the owner's "Enable and allow chat control" consent. The same section says a
background approval (cron, autonudge, subagent, task runner) is never resolvable by an app, and that
`GET /api/approvals` is always empty for an app, so the app has no way to learn an approval id. Whether a
workflow `ctx.approve` counts as a background approval is not stated, and it was not tested. Using the route
would also add a manifest permission, which this app does not take. Node 24.22.3 and Python 3.12.16 are in the
dev container (`docker-compose run --rm -T dev`), so the page's pure functions can be tested with `node` in 15.8.

Fallback: the loop reads the ledger. `next-task` (existing command) folds the run's decision events and
reports: a `give_to_kiro` or `send_back` decision as the next work item with `queued_findings` (the queued
findings' text, ids and requirement ids), and an `approve` decision as `done` for that task, after which the
conductor or workflow ticks it with `mark-done`. Merging stays out of scope: "Approving" marks the task done
and nothing more. Limit: a decision takes effect when the next loop turn calls `next-task`, not instantly.

### Testing

`tests/test_decision_backend.py`: POST accepted with a valid signature, refused with none or a bad one,
wrong route and wrong method, body cap, bad JSON, unknown run, state checks for each action, 409 on a second
decision and nothing written on 409. `tests/test_decision_fold.py`: fold for each action, old fixtures
unchanged, `next-task` output for each decision. `tests/test_runboard.py` follows `tests/test_dashboard.py`:
page text checks (labels, tokens, no `fetch` of remote hosts, no font URL, reduced-motion rule, no em or en
dash), and the pure functions run with `node` if the dev container has it (skipped, and said so, when not).
The visual render is checked live in task 15.9 only.

## Run board polish (IAC-738)

Display and fold changes only. The loop, the ledger format and the decision route are unchanged.

- Ready for approval: `ledger._approval_ready(run)` is true for outcome `needs_human`, reason
  `approval_unavailable` and a last review of PASS. `_state` then gives "awaiting approval", and
  `_apply_decisions` lets a decision change that state as it does for a run with no outcome. The route's own
  check (state "awaiting approval", no decision yet) then accepts approve and send back unchanged. The page
  has one test, `isReady(run)`, used by the approval tile, the badge and the approval bar, so the count and
  the cards cannot differ. The "sent back to a human" tile and `isStopped` use state "needs_human". A run with
  outcome `needs_human` keeps its loop picture and findings; its last node reads "Approval" instead of
  "Stopped" when it is ready. The card sentence reads the review verdict and reason.
- Paths: `backend._fold_all` adds `repo_root` to each run (the folder holding the ledger's `.crosscheck`
  folder, else null). `relPaths(text, root)` in the page removes `root + "/"` where it starts a path, and is
  applied to the finding header and text and to the timeline's findings text.
- Loop arc: `sentBack(run)` counts findings of every review round before the last review step's round. The
  last round is taken from review steps, not findings, because a passing last review has no findings.
- Not sent: a finding that is open on a stopped run shows "not sent, run stopped at round N", N the last review
  round. A `give_to_kiro` decision still shows "queued for Kiro" and the disabled "Queued for Kiro, round N+1".
- Text: `plural`, `displayRound` (build round 0 shows as 1, a fix round is the earlier review round plus 1),
  `stepCreditsText` (null when unknown), `creditsTile`.
- Tests: `tests/test_runboard.py` (page functions through node, fold and backend checks) with the fixture
  `tests/fixtures/ledger_take4.jsonl`.
