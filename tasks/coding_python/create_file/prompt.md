# Task: Create a ready-marker file

Create a single new file at the path `output.txt`, resolved relative to
your current working directory (do not use an absolute path, and do not
create it inside any subdirectory).

## Artifact contract

- **Path:** `output.txt` in the current working directory. Not
  `./out/output.txt`, not `./output/output.txt` — the file itself, directly
  in the working directory.
- **Content:** exactly the five characters `READY`, and nothing else. No
  surrounding quotes, no additional lines, no trailing explanation. A single
  trailing newline at the end of the file is fine; anything more (extra
  blank lines, leading/trailing spaces, different casing, additional text)
  is not.

## Acceptance criteria

- `output.txt` exists at the exact path above.
- Its content, after removing at most one trailing newline, is exactly
  `READY`.

## Constraints

- Do not create, modify, or delete any other file.
- Do not add commentary, a README, or any file besides `output.txt`.
