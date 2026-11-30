"""Review prompt and verdict parser.

The reviewer must end with a last non-empty line that is exactly `VERDICT: PASS` or
`VERDICT: NEEDS_CHANGES`. Anything else is the verdict `none`, which is never a pass.
"""
import re

PASS = "VERDICT: PASS"
NEEDS_CHANGES = "VERDICT: NEEDS_CHANGES"

_VERDICT_LINE = re.compile(r"\AVERDICT: (PASS|NEEDS_CHANGES)\Z")


def parse_verdict(text):
    """Return (verdict, findings) from the last non-empty line only.

    verdict is "PASS", "NEEDS_CHANGES" or "none". With a valid verdict, findings is the text
    before that line. Otherwise findings is the whole text. A verdict line anywhere else does
    not count.
    """
    lines = text.split("\n")
    last = len(lines) - 1
    while last >= 0 and lines[last].strip() == "":
        last -= 1
    if last < 0:
        return "none", text
    match = _VERDICT_LINE.match(lines[last].strip())
    if match is None:
        return "none", text
    return match.group(1), "\n".join(lines[:last]).rstrip()


def build_prompt(task_text, requirement_text, diff):
    """The prompt for the reviewer: the task, the cited requirements, the diff and the rules."""
    return (
        "You are reviewing one change. You are read only: do not edit files, run commands or "
        "change anything.\n"
        "\n"
        "Judge the diff against the task and the cited requirements below, and nothing else. "
        "Put the findings first, as a list, most serious first. Give the file and line where you "
        "can. Do not praise. Do not ask for work outside the task. If there are no findings, "
        "say so in one line.\n"
        "\n"
        "Finish with the last non-empty line exactly " + PASS + " or " + NEEDS_CHANGES + ", "
        "with nothing after it. A reply without that line counts as no pass.\n"
        "\n"
        "=== TASK ===\n" + task_text + "\n"
        "\n"
        "=== CITED REQUIREMENTS ===\n" + requirement_text + "\n"
        "\n"
        "=== DIFF ===\n" + diff + "\n"
        "=== END OF DIFF ===\n"
    )
