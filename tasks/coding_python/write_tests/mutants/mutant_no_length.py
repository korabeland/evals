"""Mutant of is_valid.py: silently drops the length check (rule 1)."""


def is_valid_password(password: str) -> bool:
    has_digit = any(ch in "0123456789" for ch in password)
    has_letter = any(ch.isalpha() and ch.isascii() for ch in password)
    return has_digit and has_letter
