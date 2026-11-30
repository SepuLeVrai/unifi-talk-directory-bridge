"""Strict authentication policy parsing; invalid values fail closed."""
import os


def auth_required(variable):
    value = os.environ.get(variable, "1")
    if value not in ("0", "1"):
        raise ValueError(variable + " must be 0 or 1")
    return value == "1"
