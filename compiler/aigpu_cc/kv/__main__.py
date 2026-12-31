# SPDX-License-Identifier: Apache-2.0
"""Command-line entry point for explicit KV state workflows."""

from .cli import main


if __name__ == "__main__":
    raise SystemExit(main())
