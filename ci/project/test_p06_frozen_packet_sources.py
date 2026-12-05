# SPDX-License-Identifier: Apache-2.0
"""Pure historical byte-fixture checks, never admission or performance checks."""

import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zipfile

import p06_frozen_packet_sources_test_fixture as fixture


class HistoricalPacketBytesTests(unittest.TestCase):
    def test_every_original_descriptor_matches_and_only_caller_differs(self):
        profiles = {}
        for profile, (path, _, _) in fixture._PROOFS.items():
            rows = json.loads((fixture._REPO / path).read_bytes())["measurement_sources"]
            frozen = fixture.frozen_measurements_for_synthetic_packet(profile)
            self.assertEqual(len(rows), 69)
            self.assertEqual(set(frozen), {r["path"] for r in rows})
            for r in rows:
                with self.subTest(profile=profile, path=r["path"]):
                    body = frozen[r["path"]]
                    self.assertEqual((len(body), hashlib.sha256(body).hexdigest()),
                                     (r["size_bytes"], r["sha256"]))
            profiles[profile] = frozen
        self.assertEqual({k for k,v in profiles["warm"].items() if v != profiles["counter"][k]},
                         {fixture._CALLER})

    def test_uses_only_68_exact_archive_members_no_extraction(self):
        opened = []
        implementation = zipfile.ZipFile.open
        def remember(zf, row, *args, **kwargs):
            opened.append(row.filename)
            return implementation(zf, row, *args, **kwargs)
        with mock.patch.object(zipfile.ZipFile, "open", remember), \
             mock.patch.object(zipfile.ZipFile, "extractall", side_effect=AssertionError), \
             mock.patch.object(zipfile.ZipFile, "extract", side_effect=AssertionError):
            old = fixture._load(fixture._REPO)["counter"]
        self.assertCountEqual(opened, [fixture._PREFIX+p for p in old if p != fixture._RECIPE])

    def test_only_the_five_named_local_files_are_opened(self):
        opened = []
        original = fixture._file
        def remember(repo, name, size, digest):
            opened.append(name)
            return original(repo, name, size, digest)
        with mock.patch.object(fixture, "_file", remember):
            fixture._load(fixture._REPO)
        self.assertCountEqual(opened, [f[0] for f in fixture._PROOFS.values()] +
                              [fixture._FIXTURES+"dependency_model.mk.txt",
                               fixture._FIXTURES+"warm_preflight_main.cpp.txt",fixture._ARCHIVE[0]])

    def test_unrecognized_profile_and_path_cannot_select_files(self):
        for bad in ("current", "Warm", None, "", []):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                fixture.frozen_measurements_for_synthetic_packet(bad)
        old = fixture.frozen_measurements_for_synthetic_packet("counter")
        with self.assertRaises(KeyError):
            _ = old["ci/project/p06_qualified_warm_admission.py"]
        with self.assertRaises(TypeError):
            old[fixture._CALLER] = b""

    def test_wrong_size_digest_and_missing_input_never_fall_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            p = root/"evidence.txt"
            p.write_bytes(b"data")
            for size, expected in [(3, hashlib.sha256(b"data").hexdigest()), (4,"0"*64)]:
                with self.subTest(size=size), self.assertRaises(ValueError):
                    fixture._file(root, p.name, size, expected)
            with self.assertRaises(FileNotFoundError):
                fixture._file(root,"missing",4,"0"*64)

    def test_tampered_inputs_fail_before_returning_a_map(self):
        original = fixture._checked
        for filename in [r[0] for r in fixture._PROOFS.values()] + [
                fixture._ARCHIVE[0],fixture._FIXTURES+"dependency_model.mk.txt",
                fixture._FIXTURES+"warm_preflight_main.cpp.txt",fixture._PREFIX+"sim/simx/core.cpp"]:
            def changed(data,size,digest,label):
                if label == filename:
                    data = data[:-1] + bytes([data[-1] ^ 1])
                return original(data,size,digest,label)
            with self.subTest(filename=filename), mock.patch.object(fixture,"_checked",changed), \
                 self.assertRaisesRegex(ValueError,"historical fixture identity mismatch"):
                fixture._load(fixture._REPO)

    def test_protected_overlap_requires_current_bytes_and_keeps_nonmeasured_helpers(self):
        profile = "warm"
        frozen = fixture.frozen_measurements_for_synthetic_packet(profile)
        rows = json.loads((fixture._REPO / fixture._PROOFS[profile][0]).read_bytes())["measurement_sources"]
        # Both identities are real: ci/gen_config.py is a protected helper
        # that is also measured, while the replay helper is not measured.
        overlapping = "ci/gen_config.py"
        only_helper = "ci/project/p06_qualified_warm_replay.py"
        self.assertNotIn(only_helper, frozen)
        protected = {overlapping, only_helper}
        current = {overlapping: bytes(bytearray(frozen[overlapping])), only_helper: b"helper fixture"}
        with mock.patch.dict(current, {overlapping: b"changed in checkout"}):
            with self.assertRaisesRegex(ValueError,"current helper differs"):
                fixture.stage_inputs_for_synthetic_packet(profile, rows, protected, current.__getitem__)
        reader = mock.Mock(side_effect=current.__getitem__)
        staged = fixture.stage_inputs_for_synthetic_packet(profile, rows, protected, reader)
        self.assertEqual({call.args[0] for call in reader.call_args_list}, protected)
        self.assertEqual(reader.call_count, len(protected))
        self.assertIs(staged[overlapping], current[overlapping])
        self.assertEqual(staged[only_helper], current[only_helper])

    def test_staging_rejects_wrong_measurement_rows_before_using_current_reader(self):
        rows = json.loads((fixture._REPO / fixture._PROOFS["counter"][0]).read_bytes())["measurement_sources"]
        bad_hash = [dict(r) for r in rows]
        bad_hash[0]["sha256"] = "0"*64
        for bad in (rows[:-1], rows[:-1] + rows[:1], bad_hash):
            with self.subTest(shape=len(bad)), self.assertRaises(ValueError):
                fixture.stage_inputs_for_synthetic_packet("counter", bad, {"not read"},
                    lambda _: self.fail("read before proof-row check"))

    def test_wrong_cross_profile_caller_fails_inert_byte_check(self):
        for source, against in (("counter","warm"),("warm","counter")):
            body=fixture.frozen_measurements_for_synthetic_packet(source)[fixture._CALLER]
            size,digest=fixture._manifest(fixture._REPO,against)[fixture._CALLER]
            with self.subTest(source=source), self.assertRaises(ValueError):
                fixture._checked(body,size,digest,"opposite caller")

if __name__ == "__main__":
    unittest.main()
