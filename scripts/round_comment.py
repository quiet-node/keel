#!/usr/bin/env python3
"""Validate, finish, and render the record of one Keel review round."""


class RecordError(Exception):
    """A round record that breaks the format."""


def validate(record):
    raise NotImplementedError


def compute_result(record):
    raise NotImplementedError


def finish(record):
    raise NotImplementedError


def render(record):
    raise NotImplementedError


def main(argv):
    raise NotImplementedError
