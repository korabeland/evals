"""Mutant of is_valid.py: silently drops the letter check (rule 3)."""


def is_valid_password(password: str) -> bool:
    if len(password) < 10:
        return False
    has_digit = any(ch in "0123456789" for ch in password)
    return has_digit
