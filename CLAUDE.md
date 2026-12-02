# Crosscheck

@AGENTS.md

Claude Code reviews and researches only. Since 2026-11-30 (owner decision), Kiro CLI runs git and the
whole pull request flow (branch, commit, push, `gh pr create`, the Codex review run, merge), the gate,
and writes review fixes, gate fixes and small follow-ups. Each fix starts with a failing test that
reproduces the finding. A fix that needs spec text to change stops and goes to the owner, since Kiro
writes all spec text.
