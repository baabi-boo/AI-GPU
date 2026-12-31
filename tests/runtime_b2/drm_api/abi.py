# SPDX-License-Identifier: Apache-2.0
"""Require actual C clients for every host and software DRM export."""

from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "capi"))
import symbols


def main(public, library, base, *clients):
    index = clients.index("--")
    host = clients[index + 1:]
    programs = clients[:index]
    symbols.main(public, base, *host)
    version = "AIGPU_1.0"
    declarations = set()
    pattern = re.compile(r"^(?:aigpuResult|uint32_t|const aigpuDrmFailure\*)\s+(aigpuDrm\w+)\(", re.M)
    for stem in ("drm_client", "drm_policy", "drm_program", "drm_image"):
        header = Path(public) / "aigpu" / (stem + ".h")
        names = pattern.findall(header.read_text())
        if not names or len(names) != len(set(names)) or declarations.intersection(names):
            raise SystemExit(f"Missing or duplicate declarations in {header}")
        declarations.update(names)
    expected = symbols.symbols(base, "--defined-only")
    expected.update(f"{name}@@{version}" for name in declarations)
    symbols.expect(symbols.symbols(library, "--defined-only"), expected, "combined exports")
    used = set()
    for path in programs:
        used.update(name for name in symbols.symbols(path, "-u") if name.startswith("aigpuDrm"))
    symbols.expect(used, {f"{name}@{version}" for name in declarations}, "DRM C client references")
    print(f"runtime_b2 DRM C ABI: {len(declarations)} additional symbols,"
          f" {len(programs)} additional clients: PASS")


if __name__ == "__main__":
    main(*sys.argv[1:])
