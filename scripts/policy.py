"""Validation for model directory values."""
import re


class Invalid(ValueError):
    pass


def check(ok, message):
    if not ok:
        raise Invalid(message)


def model_id(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/+-]{0,159}", value))


def levels(values):
    return isinstance(values, list) and bool(values) and all(
        isinstance(v, str) and re.fullmatch("[a-z][a-z0-9_-]{0,30}", v) for v in values)


def positive(n):
    return type(n) is int and n > 0
