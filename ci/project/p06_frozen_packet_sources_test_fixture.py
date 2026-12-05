# SPDX-License-Identifier: Apache-2.0
"""Frozen source bytes for explicitly synthetic P06 packet fixtures only.

Do not use this module for current-checkout projection, admission, readiness,
release, measurement or hosted replay. It reads inert tracked data; no fallback
to live sources, Git, a network service or an executable is provided.
"""

from functools import lru_cache
import hashlib
import io
import json
from pathlib import Path
import stat
from types import MappingProxyType
import zipfile


_REPO = Path(__file__).resolve().parents[2]
_PREFIX = "native-lifetime/artifacts/source/"
_FIXTURES = "ci/project/fixtures/p06_frozen_packet_sources/"
_CALLER = "tests/regression/ai_counter_preflight/main.cpp"
_RECIPE = "tests/regression/ai_counter_preflight/dependency_model.mk"
_ARCHIVE = (
    "docs/project/evidence/p06-native-lifetime/native/"
    "b4127b19-run45130300651-attempt1/original.zip",
    9_086_055, "3d4879f73c197352689d65feb56e73f537701fc1411e55bf53c92b1b41e13db3",
)
_PROOFS = {
    "counter": ("ci/project/p06_counter_qualification_proof.json", 123_781,
                "d12718e9b182a3c93eab346901b380031516d556dd823017a63831d4a0304b4e"),
    "warm": ("ci/project/p06_qualified_warm_proof.json", 21_505,
             "172721c671ddaa79541dde9c37c154b5ab5a99b8abb0caabf2e07036dd429efb"),
}


def _checked(data, size, digest, label):
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("historical fixture identity mismatch: " + label)
    return data


def _file(repo, name, size, digest):
    # Only literal repo-relative paths supplied by this module reach this helper.
    path = repo / name
    if path.resolve(strict=True) != path or not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("expected plain historical fixture file: " + name)
    if path.stat().st_size != size:
        raise ValueError("historical fixture size mismatch: " + name)
    with path.open("rb") as src:
        return _checked(src.read(size + 1), size, digest, name)


def _manifest(repo, profile):
    rows = json.loads(_file(repo, *_PROOFS[profile]))["measurement_sources"]
    values = {r["path"]: (r["size_bytes"], r["sha256"]) for r in rows}
    # The SHA above fixes the complete JSON proof; don't infer a drifting set
    # of filenames (or read paths outside it) from the archive.
    if len(rows) != 69 or len(values) != len(rows):
        raise ValueError("unexpected historical manifest population")
    return values


def _zip_source(zf, path, size, digest):
    name = _PREFIX + path
    row = zf.getinfo(name)
    if (row.is_dir() or row.filename != name or row.file_size != size or
            row.flag_bits & 1 or stat.S_IFMT(row.external_attr >> 16) not in (0, stat.S_IFREG) or
            row.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
        raise ValueError("unexpected retained source member: " + path)
    with zf.open(row) as src:
        return _checked(src.read(size + 1), size, digest, name)


def _load(repo):
    old = _manifest(repo, "counter")
    warm = _manifest(repo, "warm")
    if old.keys() != warm.keys() or {p for p in old if old[p] != warm[p]} != {_CALLER}:
        raise ValueError("unexpected counter-to-warm source transition")
    recipe = _file(repo, _FIXTURES + "dependency_model.mk.txt", *old[_RECIPE])
    caller = _file(repo, _FIXTURES + "warm_preflight_main.cpp.txt", *warm[_CALLER])
    # Bind the retained archive as a whole before opening its directory. Only
    # the 68 selected source members are decompressed (not the producer output).
    raw = _file(repo, *_ARCHIVE)
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        names = zf.namelist()
        if len(names) != 1264 or len(set(names)) != len(names):
            raise ValueError("unexpected retained archive directory")
        counter = {p: recipe if p == _RECIPE else _zip_source(zf, p, *record)
                   for p, record in old.items()}
    # The old/warm descriptors above coincide everywhere else. These maps and
    # all the bytes they contain are immutable, including the per-process cache.
    return MappingProxyType({"counter": MappingProxyType(counter),
                             "warm": MappingProxyType({**counter, _CALLER: caller})})


@lru_cache(maxsize=1)
def _profiles():
    return _load(_REPO)


def frozen_measurements_for_synthetic_packet(profile):
    """Return the exact 69 measured inputs for one named, synthetic profile."""
    if type(profile) is not str or profile not in _PROOFS:
        raise ValueError("select exactly the historical counter or warm packet profile")
    return _profiles()[profile]


def stage_inputs_for_synthetic_packet(profile, measurement_rows, protected_names, read_current):
    """Make invented packet inputs; overlapping helper identities must be live and match."""
    frozen = frozen_measurements_for_synthetic_packet(profile)
    if len(measurement_rows) != len(frozen) or {r["path"] for r in measurement_rows} != set(frozen):
        raise ValueError("synthetic measurement fixture and packet proof disagree")
    for row in measurement_rows:
        _checked(frozen[row["path"]], row["size_bytes"], row["sha256"], row["path"])
    result = dict(frozen)
    for name in protected_names:
        # Real runner/admission helpers, source manifests and other protected
        # metadata take precedence even if the measured list also names them.
        # Never repair a changed helper by silently installing its frozen copy.
        current = read_current(name)
        if name in frozen and current != frozen[name]:
            raise ValueError("current helper differs from historical measurement input: " + name)
        result[name] = current
    return result
