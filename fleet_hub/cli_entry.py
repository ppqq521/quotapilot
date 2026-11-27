"""Packaged console entrypoint for Google AI Pro Maximizer."""

from __future__ import annotations


def main() -> int:
    from .cli import main as cli_main

    return int(cli_main())
