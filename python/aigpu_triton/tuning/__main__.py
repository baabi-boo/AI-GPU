# SPDX-License-Identifier: Apache-2.0
"""Run the measured JIT tuner as a Python module."""

from .cli import main


if __name__ == "__main__":
    raise SystemExit(main())
