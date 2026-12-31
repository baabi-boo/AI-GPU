# SPDX-License-Identifier: Apache-2.0
"""Pinned measurement material for synthetic P06 tests, not execution evidence."""

import base64
import binascii
from functools import lru_cache
import hashlib
import json
from pathlib import PurePosixPath
import unittest

import p06_counter_qualification_contract as historical
import p06_qualified_warm_contract as qualified


ROOT = historical.ROOT
HISTORICAL = "historical"
QUALIFIED_WARM = "qualified_warm"
WARM_REVISION = "c0b44ce64665fe11895f869eea8c38c9b820d6f7"
SNAPSHOT = ROOT / "ci/project/fixtures/p06_pre_traceowner_measurements_v1.json"
SOFTWARE_SNAPSHOT = ROOT / "ci/project/fixtures/p06_pre_b2_software_measurements_v1.json"
OLD_CALLER = ROOT / "ci/project/fixtures/p06_counter_preflight_main_v1.cpp"
MAX_SNAPSHOT_BYTES = 160 * 1024
SNAPSHOT_BLOBS = {
    "sim/simx/core.cpp": "bfc689bb258a77f3cd85fa5ce864511d2a51075e",
    "sim/simx/core.h": "41db531a9f6c64c464f8422ffc0c2a0285196dcf",
    "sim/simx/lsu_unit.cpp": "837cb0f5c17af9503a7eac10565529a1938b693e",
}
SOFTWARE_BLOBS = {
    "configure": "dce21ed6d25f7716d166e2da0c32abf0870b19e1",
    "sim/simx/mem/local_mem.cpp": "69d3ee00d1126ac2231f95b8ba5e3abcdc92af43",
    "sim/simx/mem/memory.cpp": "50db7006ae1f881323b9f6c28dbac4a27e0c8326",
}


def descriptor(name, body):
    return {"path": name, "sha256": hashlib.sha256(body).hexdigest(), "size_bytes": len(body)}


@lru_cache(maxsize=2)
def _measurement_sources(route):
    if route == HISTORICAL:
        contract = historical
    elif route == QUALIFIED_WARM:
        contract = qualified
    else:
        raise ValueError("unknown P06 test fixture route")
    proof = contract.validate_proof((ROOT / contract.SOURCE_PROOF_PATH).read_bytes())
    return {row["path"]: row for row in proof["measurement_sources"]}


def _unique_object(pairs):
    value = {}
    for key, entry in pairs:
        if key in value:
            raise ValueError("duplicate P06 test snapshot key: " + key)
        value[key] = entry
    return value


def _decode_snapshot(data, *, blobs=SNAPSHOT_BLOBS):
    if len(data) > MAX_SNAPSHOT_BYTES:
        raise ValueError("P06 test snapshot exceeds its byte bound")
    manifest = json.loads(data, object_pairs_hook=_unique_object)
    if (type(manifest) is not dict or set(manifest) != {"schema_version", "source_revision", "entries"}
            or type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1
            or manifest["source_revision"] != WARM_REVISION
            or type(manifest["entries"]) is not list or len(manifest["entries"]) != len(blobs)):
        raise ValueError("unexpected P06 test snapshot envelope")
    old = _measurement_sources(HISTORICAL)
    warm = _measurement_sources(QUALIFIED_WARM)
    bodies = {}
    for entry in manifest["entries"]:
        if (type(entry) is not dict
                or set(entry) != {"path", "git_blob", "sha256", "size_bytes", "body_base64"}):
            raise ValueError("unexpected P06 test snapshot entry")
        name = entry["path"]
        if (type(name) is not str or name not in blobs or name in bodies
                or entry["git_blob"] != blobs[name]
                or type(entry["body_base64"]) is not str or type(entry["size_bytes"]) is not int):
            raise ValueError("unexpected P06 test snapshot path or blob")
        expected = old[name]
        if expected != warm[name] or any(entry[k] != expected[k] for k in expected):
            raise ValueError("P06 test snapshot disagrees with unchanged proofs at " + name)
        try:
            body = base64.b64decode(entry["body_base64"], validate=True)
        except (ValueError, binascii.Error) as error:
            raise ValueError("invalid P06 test snapshot base64 at " + name) from error
        if descriptor(name, body) != expected:
            raise ValueError("P06 test snapshot bytes differ at " + name)
        # The immutable Git blob identifies the selected history object; the
        # stronger SHA-256 and byte count above are the proof's actual pin.
        header = f"blob {len(body)}\0".encode("ascii")
        if hashlib.sha1(header + body, usedforsecurity=False).hexdigest() != entry["git_blob"]:
            raise ValueError("P06 test snapshot Git blob differs at " + name)
        bodies[name] = body
    return bodies


@lru_cache(maxsize=1)
def _snapshot_bodies():
    # Keep the original TraceOwner artifact immutable. Both sets are drawn
    # from the same warm revision and pinned in both measurement proofs.
    bodies = {}
    for path, blobs in ((SNAPSHOT, SNAPSHOT_BLOBS), (SOFTWARE_SNAPSHOT, SOFTWARE_BLOBS)):
        if bodies.keys() & blobs.keys():
            raise ValueError("overlapping P06 test snapshots")
        with path.open("rb") as handle:
            bodies.update(_decode_snapshot(handle.read(MAX_SNAPSHOT_BYTES + 1), blobs=blobs))
    return bodies


def source_body(name, *, route=HISTORICAL):
    """Get a measurement fixture, or the unchanged live helper for an unmeasured path."""
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or path.as_posix() != name:
        raise ValueError("noncanonical P06 test source path")
    expected = _measurement_sources(route).get(name)
    if name in SNAPSHOT_BLOBS or name in SOFTWARE_BLOBS:
        body = _snapshot_bodies()[name]
    elif route == HISTORICAL and name == qualified.CHANGED_SOURCE:
        body = OLD_CALLER.read_bytes()
    else:
        body = (ROOT / name).read_bytes()
    if expected is not None and descriptor(name, body) != expected:
        raise ValueError(f"{route} P06 test fixture differs from its frozen proof at {name}")
    return body


class PinnedMeasurementFixtureTests(unittest.TestCase):
    def test_each_route_verifies_every_measurement_body(self):
        for route in (HISTORICAL, QUALIFIED_WARM):
            expected = _measurement_sources(route)
            with self.subTest(route=route):
                self.assertEqual(len(expected), 69)
                self.assertEqual(
                    {name: descriptor(name, source_body(name, route=route)) for name in expected},
                    expected,
                )

    def test_snapshot_rejects_missing_aliased_and_duplicate_entries(self):
        original = json.loads(SNAPSHOT.read_bytes())
        for variation in ("missing", "alias", "duplicate", "revision"):
            document = json.loads(json.dumps(original))
            entries = document["entries"]
            if variation == "missing":
                entries.pop()
            elif variation == "alias":
                entries[0]["path"] = "../sim/simx/core.cpp"
            elif variation == "duplicate":
                entries[1] = entries[0]
            else:
                document["source_revision"] = "0" * 40
            with self.subTest(variation=variation), self.assertRaises(ValueError):
                _decode_snapshot(json.dumps(document).encode("utf-8"))

    def test_snapshot_rejects_changed_identity_and_payload(self):
        for key in ("sha256", "size_bytes", "git_blob", "body_base64"):
            document = json.loads(SNAPSHOT.read_bytes())
            row = document["entries"][0]
            if key == "size_bytes":
                row[key] += 1
            elif key == "body_base64":
                body = base64.b64decode(row[key])
                row[key] = base64.b64encode(bytes([body[0] ^ 1]) + body[1:]).decode("ascii")
            else:
                row[key] = "0" * len(row[key])
            with self.subTest(field=key), self.assertRaises(ValueError):
                _decode_snapshot(json.dumps(document).encode("utf-8"))

    def test_snapshot_rejects_outside_size_bound(self):
        with self.assertRaisesRegex(ValueError, "byte bound"):
            _decode_snapshot(b" " * (MAX_SNAPSHOT_BYTES + 1))

    def test_snapshot_domains_are_disjoint_and_cannot_be_swapped(self):
        self.assertTrue(SNAPSHOT_BLOBS.keys().isdisjoint(SOFTWARE_BLOBS))
        self.assertEqual(set(_snapshot_bodies()), SNAPSHOT_BLOBS.keys() | SOFTWARE_BLOBS.keys())
        with self.assertRaisesRegex(ValueError, "path or blob"):
            _decode_snapshot(SOFTWARE_SNAPSHOT.read_bytes())
        with self.assertRaisesRegex(ValueError, "path or blob"):
            _decode_snapshot(SNAPSHOT.read_bytes(), blobs=SOFTWARE_BLOBS)

    def test_software_snapshot_requires_proof_and_git_identity_for_every_body(self):
        for index in range(len(SOFTWARE_BLOBS)):
            for key in ("sha256", "size_bytes", "git_blob", "body_base64"):
                document = json.loads(SOFTWARE_SNAPSHOT.read_bytes())
                row = document["entries"][index]
                if key == "body_base64":
                    body = bytearray(base64.b64decode(row[key]))
                    body[-1] ^= 1
                    row[key] = base64.b64encode(body).decode("ascii")
                elif key == "size_bytes":
                    row[key] += 1
                else:
                    row[key] = "0" * len(row[key])
                with self.subTest(path=row["path"], field=key), self.assertRaises(ValueError):
                    _decode_snapshot(json.dumps(document).encode("utf-8"), blobs=SOFTWARE_BLOBS)
