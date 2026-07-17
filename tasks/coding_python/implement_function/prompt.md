# Task: Implement a word-frequency function

Create a single new file at the path `wordcount.py`, resolved relative to
your current working directory (do not use an absolute path, and do not
create it inside any subdirectory). It must expose exactly one public
function with this signature:

```python
def top_words(text: str, n: int) -> list[tuple[str, int]]:
    ...
```

## Behavior contract

- **Tokenization rule (exact):** first lowercase the entire `text`. Then
  extract words as maximal runs of characters from the set `a-z`, `0-9`,
  and the apostrophe `'`. Every other character (spaces, punctuation,
  newlines, anything else) is a separator only — it is discarded and never
  appears inside a word. Two words separated by any run of non-matching
  characters are distinct tokens.
- **Counting:** count how many times each resulting word occurs across the
  whole text.
- **Ranking:** return the `n` most frequent `(word, count)` pairs, sorted by
  count descending. **Ties in count are broken alphabetically** (ascending)
  among the tied words.
- **When `n` exceeds the number of distinct words:** return all distinct
  words (fewer than `n` pairs). Do not pad the result with placeholder
  entries, and do not raise an error.
- **Empty or whitespace/punctuation-only `text`:** return an empty list
  (`[]`).
- The function must not print anything, prompt for input, or perform any
  file or network I/O — it is a pure function of its two arguments.

## Acceptance criteria

- `wordcount.py` exists at the exact path above and defines `top_words`
  with the exact signature shown.
- Calling `top_words(text, n)` on the tokenization/counting/ranking rules
  above, for arbitrary `text` and `n >= 0`, returns the correct list.

## Constraints

- Standard library only — no third-party imports.
- Do not create, modify, or delete any other file.
- Do not add commentary, a README, a `if __name__ == "__main__":` demo
  block, or any file besides `wordcount.py`. Change nothing else.
