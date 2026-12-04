# Requirements: wordfreq

A tiny word frequency library, used as the sample spec for Crosscheck.

### Requirement 1: Tokenize

**User story:** As a user, I want text split into lowercase words, so that I can count them.

#### Acceptance criteria

1. WHEN given a string, THE tokenizer SHALL return its words as a list of lowercase strings in order.
2. THE tokenizer SHALL treat any run of characters other than letters and digits as a separator.
3. WHEN given an empty string or only separators, THE tokenizer SHALL return an empty list.

### Requirement 2: Count

**User story:** As a user, I want to know how often each word occurs, so that I can compare words.

#### Acceptance criteria

1. WHEN given a list of words, THE counter SHALL return a dict mapping each word to the number of times it occurs.
2. WHEN given an empty list, THE counter SHALL return an empty dict.

### Requirement 3: Top N

**User story:** As a user, I want the most common words, so that I can see what a text is about.

#### Acceptance criteria

1. WHEN given a counts dict and a number n, THE function SHALL return a list of at most n `(word, count)` pairs, highest count first.
2. WHEN two words have the same count, THE function SHALL order them alphabetically.
3. WHEN n is zero or negative, THE function SHALL return an empty list.
