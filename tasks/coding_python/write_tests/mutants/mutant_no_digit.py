"""Mutant of is_valid.py: silently drops the digit check (rule 2)."""


def is_valid_password(password: str) -> bool:
    if len(password) < 10:
        return False
    has_letter = any(ch.isalpha() and ch.isascii() for ch in password)
    return has_letter
