# SPDX-License-Identifier: Apache-2.0
"""Keep the input to hosted toolchain relocation out of source control."""

import json
from pathlib import Path, PurePosixPath
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[2]


class HostedToolchainLayout(unittest.TestCase):
    def test_checkout_leaves_cache_root_untracked(self):
        # An ignored or freshly restored cache on a developer machine is fine.
        # Use the same pathspec as both hosted preparation helpers.
        tracked = subprocess.check_output(
            ["git", "ls-files", "-z", "--", "tools"], cwd=ROOT, timeout=10)
        if tracked:
            self.fail("tracked source would be moved with the toolchain: "
                      + repr(tracked.split(b"\0", 1)[0]))

    def test_planned_wave_sources_do_not_target_the_cache(self):
        ledger = json.loads((ROOT / "docs/project/b2_program_ledger.json").read_text())
        for wave in ledger["waves"]:
            for path in wave["owned_paths"]:
                with self.subTest(wave=wave["id"], path=path):
                    self.assertNotEqual(PurePosixPath(path).parts[0], "tools")


if __name__ == "__main__":
    unittest.main()
