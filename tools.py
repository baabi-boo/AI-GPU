# SPDX-License-Identifier: Apache-2.0
"""Source-tree entry point for tools.aigpu_prof and tools.aigpu_dbg.

The hosted toolchain cache owns the whole top-level tools/ directory.
Search only the SDK developer tools so neither command needs the compiler
cache, an installed SDK, or the resident runtime.
"""

from pathlib import Path

__path__ = [str(Path(__file__).resolve().parent / "python" / "aigpu_sdk" / "devtools")]
if __spec__ is not None:
    __spec__.submodule_search_locations = __path__
