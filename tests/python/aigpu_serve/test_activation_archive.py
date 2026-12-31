# SPDX-License-Identifier: Apache-2.0
"""Moment persistence, exact capacities, metadata validation and end-to-end use."""

import hashlib
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_serve import InvalidModel, InvalidRequest, ResourceLimit
from aigpu_serve.quantize import (ArchiveLimits, Calibration, Moments, Recipe, Sample, calibrate,
                                   convert, load, save)
from model_fixture import base, export


def example():
    first = Moments(2, np.array([2., 10., 25.]), np.array([1., 3., 4.]))
    skipped = Moments(0, np.zeros(3), np.zeros(3))
    return Calibration("b" * 64, "c" * 64, (Sample("d" * 64, 1, 2),),
                       (("first.weight", first), ("skipped.weight", skipped)))


def rewrite(path, raw, data):
    head = struct.pack("<8sIQ", b"AIGCAL01", len(raw), len(data))
    body = head + raw + data
    path.write_bytes(body + hashlib.sha256(body).digest())


class CalibrationFile(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "moments.bin"
        self.profile = example()
        self.receipt = save(self.profile, self.path)

    def test_binary_contract(self):
        data = self.path.read_bytes()
        self.assertEqual(len(data), self.receipt.size)
        self.assertEqual(self.receipt.sha256, hashlib.sha256(data).hexdigest())
        self.assertEqual(data[-32:], hashlib.sha256(data[:-32]).digest())
        magic, length, size = struct.unpack("<8sIQ", data[:20])
        self.assertEqual((magic, size), (b"AIGCAL01", 96))
        self.assertEqual(length, self.receipt.header_bytes)
        raw = data[20 + length:-32]
        expected = (2., 10., 25., 1., 3., 4.) + (0.,) * 6
        self.assertEqual(struct.unpack("<12d", raw), expected)
        again = self.receipt.read()
        self.assertEqual(again.describe(detail=True), self.profile.describe(detail=True))
        other = save(again, self.root / "other")
        self.assertEqual(other.sha256, self.receipt.sha256)
        self.assertEqual(other.describe()["bytes"], len(data))

    def test_atomic_path(self):
        before = self.path.read_bytes()
        with self.assertRaises(FileExistsError):
            save(self.profile, self.path)
        self.assertEqual(self.path.read_bytes(), before)
        alias = self.root / "link"
        alias.symlink_to(self.path)
        with self.assertRaises(OSError):
            load(alias)
        with self.assertRaises(FileExistsError):
            save(self.profile, alias)
        self.assertEqual(list(self.root.glob(".activation-*")), [])

    def test_exact_limits_and_digest(self):
        limits = ArchiveLimits(header_bytes=self.receipt.header_bytes, moment_bytes=96, matrices=2, samples=1)
        self.receipt.read(limits=limits)
        for limit in (ArchiveLimits(header_bytes=self.receipt.header_bytes - 1),
                      ArchiveLimits(moment_bytes=95), ArchiveLimits(matrices=1)):
            with self.assertRaises(ResourceLimit):
                self.receipt.read(limits=limit)
            with self.assertRaises(ResourceLimit):
                save(self.profile, self.root / "small", limits=limit)
        with self.assertRaises(ResourceLimit):
            save(self.profile.merge(self.profile), self.root / "dup", limits=ArchiveLimits(samples=1))
        with self.assertRaises(InvalidModel):
            load(self.path, expected_sha256="e" * 64)
        with self.assertRaises(InvalidRequest):
            load(self.path, expected_sha256="wrong")
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_reshaped_views_cannot_change_serialized_dimensions(self):
        data = self.profile.projections["first.weight"]
        view = data.squared
        view.shape = (1, 3)
        peak = data.peak
        peak.dtype = np.uint8
        with self.assertRaises(ResourceLimit):
            save(self.profile, self.root / "short", limits=ArchiveLimits(moment_bytes=64))
        self.assertEqual(data.width, 3)
        self.assertEqual(data.peak.dtype, np.float64)
        receipt = save(self.profile, self.root / "again")
        self.assertEqual(receipt.size, receipt.path.stat().st_size)
        self.assertEqual(receipt.sha256, self.receipt.sha256)
        self.assertEqual(receipt.read().bytes, 96)

    def test_peaks_must_be_fp32_observations(self):
        with self.assertRaises(InvalidRequest):
            Moments(0, np.zeros(1), np.array([2. ** -600]))

    def test_corruption_and_truncation(self):
        data = self.path.read_bytes()
        for i in (0, 8, 12, len(data) - 41, len(data) - 1):
            altered = bytearray(data)
            altered[i] ^= 1
            self.path.write_bytes(altered)
            with self.subTest(position=i), self.assertRaises((InvalidModel, ResourceLimit)):
                load(self.path)
        for invalid in (data[:1], data[:-1], data + b"\x00", data[:40]):
            self.path.write_bytes(invalid)
            with self.assertRaises(InvalidModel):
                load(self.path)

    def test_inconsistent_but_checksummed(self):
        data = self.path.read_bytes()
        end = self.receipt.header_bytes + 20
        payload = data[end:-32]
        header = json.loads(data[20:end])
        records = header["projections"]
        for delta in ({"extra": 0}, {"projections": [records[0], records[0]]},
                      {"samples": [{}]}, {"execution": 1}, {"samples": False},
                      {"projections": [["only", 2, 6]]},
                      {"projections": [["other.weight", 2, 5]]},
                      {"projections": [["other.weight", 3, 6]]},
                      {"projections": [[{}, 0, 6]]}):
            rewrite(self.path, json.dumps({**header, **delta}).encode(), payload)
            with self.subTest(fields=delta.keys()), self.assertRaises(InvalidModel):
                load(self.path)
        for raw in (b"{", b"[]", b'{"a":1,"a":2}', b"\xff"):
            rewrite(self.path, raw, payload)
            with self.assertRaises(InvalidModel):
                load(self.path)
        for value in (float("inf"), float("nan"), -1., 4.):
            rewrite(self.path, data[20:end], struct.pack("<d", value) + payload[8:])
            with self.assertRaises(InvalidModel):
                load(self.path)

    def test_saved_profiles_drive_exact_conversion(self):
        source = self.root / "dense"
        export(source, base(num_hidden_layers=1))
        parts = [calibrate(source, [[1, 2, 3]]), calibrate(source, [[5, 6, 7, 9]])]
        profile = parts[0].merge(parts[1])
        receipt = save(profile, self.root / "profile.bin")
        restored = receipt.read()
        self.assertEqual((restored.tokens, restored.documents), (7, 2))
        self.assertEqual(restored.describe(detail=True), profile.describe(detail=True))
        recipe = Recipe(reorder=True, group_size=5, clip_steps=1)
        reference = convert(source, self.root / "a", recipe, calibration=profile)
        reloaded = convert(source, self.root / "b", recipe, calibration=restored)
        self.assertEqual(reference.weights.digests, reloaded.weights.digests)
        self.assertEqual(reference.describe(), reloaded.describe())
