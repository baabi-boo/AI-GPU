# SPDX-License-Identifier: Apache-2.0
"""Run the RV64 compiler front end with python -m aigpu_cc.rv64."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
