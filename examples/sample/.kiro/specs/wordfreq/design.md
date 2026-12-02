# Design: wordfreq

One module, `src/wordfreq.py`, standard library only, with three pure functions.

- `tokenize(text) -> list[str]`: lowercase the text and split it on runs of characters that are not
  letters or digits (`re.findall(r"[a-z0-9]+", text.lower())` is enough).
- `count(words) -> dict[str, int]`: count occurrences of each word.
- `top_n(counts, n) -> list[tuple[str, int]]`: sort by count descending, then word ascending, and
  return the first `n` pairs. A non-positive `n` gives an empty list.

Tests use `unittest` in `tests/`, import the module with `from src import wordfreq`, and run offline from
the repo root with `python3 -m unittest discover`. `tests/test_smoke.py` is a baseline that checks the
module file exists, imports and has a docstring. It passes before task 1, so the check command finds
tests from the start. The three tasks add their own tests beside it.
