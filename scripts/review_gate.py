#!/usr/bin/env python3
"""Decide the keel/review commit status of a pull request's head (SPEC sections 6.1 and 9). Stub."""

from dataclasses import dataclass


class GateError(Exception):
    """Input the gate cannot read, so it writes no status."""


@dataclass(frozen=True)
class Status:
    """One commit status: its state, its one-line description, and the comment it rests on."""

    state: str
    description: str
    target_url: str | None = None


@dataclass(frozen=True)
class Comment:
    """One pull request comment as the gate reads it."""

    author: str | None
    editors: tuple
    edits_complete: bool
    body: str
    url: str

    @classmethod
    def from_node(cls, node):
        """Return the comment of one GraphQL comment node."""
        raise NotImplementedError


def read_pull_request(pages):
    """Return the head and the comments of the pages of the gate's GraphQL query."""
    raise NotImplementedError


def git_merge_check(repo_dir, default_ref):
    """Return a merge check over the repository at repo_dir."""
    raise NotImplementedError


def decide(head, comments, owners, merge_check):
    """Return the status of head."""
    raise NotImplementedError


def main(argv=None):
    """Write the status and print the head; return the exit code."""
    raise NotImplementedError
