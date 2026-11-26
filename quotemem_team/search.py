"""Tokenization shared by selection and conservative invalidation."""


import re


def terms(value):
    return set(re.findall(r"\w+", value.casefold()))


def score(query_terms, key, assertion):
    return len(query_terms & terms(f"{key} {assertion}"))
