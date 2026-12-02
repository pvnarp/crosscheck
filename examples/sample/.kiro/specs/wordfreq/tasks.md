# Implementation plan: wordfreq

Run tests offline from the repo root with `python3 -m unittest discover`. Write the tests first, run them
and watch them fail, then write the code. Add no dependencies. Never commit, push or change branches. Do not
edit tests to make them pass. `tests/test_smoke.py` already exists as a baseline and stays unchanged.

- [ ] 1. Tokenize
  - [ ] 1.1 Write `tests/test_tokenize.py` first: words come back lowercase and in order, punctuation and
    spaces separate words, digits are kept, an empty string and a string of only separators give `[]`.
    _Requirements: 1.1, 1.2, 1.3_
  - [ ] 1.2 Write `tokenize(text)` in `src/wordfreq.py`. Make the tests pass.
    _Requirements: 1.1, 1.2, 1.3_

- [ ] 2. Count
  - [ ] 2.1 Write `tests/test_count.py` first: repeated words are summed, distinct words each count 1, an
    empty list gives `{}`.
    _Requirements: 2.1, 2.2_
  - [ ] 2.2 Write `count(words)` in `src/wordfreq.py`. Make the tests pass.
    _Requirements: 2.1, 2.2_

- [ ] 3. Top N
  - [ ] 3.1 Write `tests/test_top_n.py` first: highest count first, ties in alphabetical order, at most `n`
    pairs, fewer words than `n` returns all, `n` of 0 or below gives `[]`.
    _Requirements: 3.1, 3.2, 3.3_
  - [ ] 3.2 Write `top_n(counts, n)` in `src/wordfreq.py`. Make the tests pass.
    _Requirements: 3.1, 3.2, 3.3_
