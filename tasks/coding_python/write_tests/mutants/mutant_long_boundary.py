"""Password validation.

is_valid_password(password: str) -> bool

A password is valid if and only if ALL of the following hold:
  1. It has at least 10 characters (length >= 10).
  2. It contains at least one digit (0-9).
  3. It contains at least one ASCII letter (a-z or A-Z).

Any password missing one or more of these three properties is invalid.
"""


def is_valid_password(password: str) -> bool:
    if len(password) <= 10:
        return False
    has_digit = any(ch in "0123456789" for ch in password)
    has_letter = any(ch.isalpha() and ch.isascii() for ch in password)
    return has_digit and has_letter
