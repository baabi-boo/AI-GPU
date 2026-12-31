# SPDX-License-Identifier: Apache-2.0
"""Command-line entry point for local B2 decoder workflows."""

from contextlib import redirect_stdout
import os
import sys

from .cli import main


def run():
    """Reserve the original stdout for JSON in this standalone process."""
    # Device libraries can use printf for asynchronous diagnostics and at
    # exit. Even a late buffered write must not corrupt the JSON stream.
    # Keep file descriptor 1 pointed at stderr until process exit. Library
    # users invoking cli.main() never change their process descriptors.
    sys.stdout.flush()
    with os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1) as output:
        os.dup2(2, 1)
        with redirect_stdout(output):
            return main()


if __name__ == "__main__":
    raise SystemExit(run())
