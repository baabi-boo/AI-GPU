# SPDX-License-Identifier: Apache-2.0
"""Cross-cache transfer tests, including partial I/O, truncation and rollback."""

from dataclasses import replace
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zlib

import numpy as np

from aigpu_serve import (Cache, Conflict, Decoder, InvalidRequest, ModelConfig,
                         ModelOptions, ResourceLimit, StateError)
from aigpu_serve.batch import Batch, Work
from aigpu_serve.kv_io import (InvalidArchive, Reader, TransferLimits, encode, load, open_archive,
                                receive, save, send)

from model_fixture import arrays, base
from test_cache import assert_matches, fixture, grow


class ShortIO(io.BytesIO):
    def read(self, size=-1):
        if not 0 <= size <= 1 << 20:
            raise AssertionError(size)
        return super().read(min(size, 5))

    def write(self, data):
        return super().write(data[:3])


DOMAIN = {"identity": "model-1", "namespace": "α"}


def example(dtype="f32", *, compression=0, count=10):
    with fixture(dtype) as cache:
        cache.create("x", namespace="α")
        if count:
            grow(cache, x=range(1, count + 1))
        out = io.BytesIO()
        receipt = send(out, cache, "x", identity="model-1", compression=compression)
    return out.getvalue(), receipt


def seal(payload):
    return payload + hashlib.sha256(payload).digest()


def parts(wire):
    magic, size, count = struct.unpack_from("<8sII", wire, 0)
    assert magic == b"AIGPKV1\n"
    start = 16 + size
    end = start + count * 4
    assert hashlib.sha256(wire[:end]).digest() == wire[end:end+32]
    return json.loads(wire[16:start]), wire[start:end], wire[end+32:-32]


def mutate_metadata(wire, fn):
    fields, ids, frames = parts(wire)
    fn(fields)
    encoded = json.dumps(fields, ensure_ascii=False, separators=(",", ":")).encode()
    preamble = struct.pack("<8sII", b"AIGPKV1\n", len(encoded), len(ids)//4)
    return seal(seal(preamble+encoded+ids) + frames)


class TransferTests(unittest.TestCase):
    def test_lossless_short_io_and_tail(self):
        for dtype in ("f32", "f16", "bf16", "i8"):
            for compression in (0, 6):
                with self.subTest(dtype=dtype, compression=compression), fixture(dtype) as left, \
                        fixture(dtype) as right:
                    left.create("base", namespace="α")
                    grow(left, base=range(13))
                    left.fork("base", "copy", 11)
                    # The last physical page still contains other owner's state.
                    sent = ShortIO()
                    before = left.pool.copies
                    receipt = send(sent, left, "copy", length=9, identity="model-1", compression=compression)
                    self.assertEqual(left.pool.copies, before)
                    self.assertEqual(receipt.wire_bytes, len(sent.getvalue()))
                    self.assertEqual(receipt.digest, hashlib.sha256(sent.getvalue()[:-32]).hexdigest())
                    self.assertEqual(receipt.manifest.pages, 3)
                    self.assertEqual(receipt.manifest.count, 9)
                    if compression:
                        self.assertGreater(receipt.compressed_pages, 0)
                    raw = ShortIO(sent.getvalue())
                    reader = Reader(raw, expected_digest=receipt.digest)
                    self.assertLess(raw.tell(), receipt.wire_bytes)
                    self.assertEqual(reader.manifest, receipt.manifest)
                    with self.assertRaises(StateError):
                        _ = reader.receipt
                    with self.assertRaises(InvalidArchive):
                        reader.restore(right, "new", prompt=[5, 2], **DOMAIN)
                    self.assertEqual(reader.restore(right, "new", prompt=range(20), **DOMAIN), receipt)
                    self.assertEqual(reader.bytes_read, receipt.wire_bytes)
                    with self.assertRaises(StateError):
                        reader.verify()
                    expected = left.checkpoint("copy")
                    actual = right.checkpoint("new")
                    self.assertEqual(actual.token_ids, tuple(range(9)))
                    for original, restored in zip(expected.pages, actual.pages, strict=True):
                        for field in ("keys", "values", "key_scales", "value_scales"):
                            a, b = getattr(original, field), getattr(restored, field)
                            if a is not None:
                                stop = 1 if restored is actual.pages[-1] else 4
                                np.testing.assert_array_equal(a[:, :stop], b[:, :stop])
                                self.assertTrue(np.all(b[:, stop:] == int("scales" in field)))
                    again = ShortIO()
                    same = encode(again, actual, identity="model-1", vocab=right.vocab, compression=compression)
                    self.assertEqual(same, receipt)
                    self.assertEqual(again.getvalue(), sent.getvalue())
                    grow(right, new=[9, 10])
                    for layer in range(2):
                        a = left.view("copy").materialize(layer)
                        b = right.view("new").materialize(layer)
                        np.testing.assert_array_equal(a.keys, b.keys)
                        np.testing.assert_array_equal(a.values, b.values)
                    right.audit()
                    left.audit()

    def test_exact_layout_independent_reader(self):
        wire, receipt = example("i8", count=3)
        fields, ids, frames = parts(wire)
        self.assertEqual(fields["geometry"]["dtype"], "i8")
        self.assertEqual(struct.unpack("<III", ids), (1, 2, 3))
        self.assertEqual(struct.unpack_from("<IBI", frames), (0, 0, 208))
        self.assertEqual(len(frames), 9 + receipt.manifest.resident)
        planes = frames[9:]
        # 2 layers × 4 positions × 2 heads × (3+2) INT8 values.
        self.assertEqual(planes[0:3], bytes([42, 85, 127]))
        self.assertEqual(struct.unpack_from("<2b", planes, 48), (-64, -127))
        self.assertAlmostEqual(struct.unpack_from("<f", planes, 80)[0], 3 / 127)
        self.assertAlmostEqual(struct.unpack_from("<f", planes, 144)[0], 2 / 127)
        self.assertEqual(receipt.as_record(include_tokens=True)["token_ids"], (1, 2, 3))

    def test_concatenation_and_empty_image(self):
        a, first = example(count=0)
        b, second = example(count=1)
        joined = ShortIO(a+b)
        with self.assertRaises(InvalidArchive):
            Reader(joined).verify()
        joined.seek(0)
        with fixture() as cache:
            self.assertEqual(receive(joined, cache, "empty", require_eof=False, **DOMAIN), first)
            self.assertEqual(joined.tell(), len(a))
            self.assertEqual(cache.length("empty"), 0)
            next_record = Reader(joined)
            cache.restore("new", next_record.decode())
            self.assertEqual(next_record.receipt, second)
            assert_matches(cache, "new", [1])
            cache.audit()

    def test_binding_checks_precede_reservation(self):
        raw, _ = example()
        with fixture() as cache:
            options = [dict(identity="other"), dict(namespace="printer"), dict(prompt=range(10))]
            for changes in options:
                with self.assertRaises(InvalidArchive):
                    receive(io.BytesIO(raw), cache, "new", **{**DOMAIN, **changes})
            for changes in ({"vocab": 8192}, {"context": 9},
                            {"geometry": replace(cache.geometry, key_width=4)}):
                config = {"geometry": cache.geometry, "vocab": cache.vocab, "context": cache.context}
                with Cache(pages=4, **{**config, **changes}) as other:
                    with self.assertRaises(InvalidArchive):
                        receive(io.BytesIO(raw), other, "bad", **DOMAIN)
                    self.assertEqual(other.pool.available, 4)
            self.assertEqual(cache.stats().page_pool.allocated, 0)

    def test_truncation_at_every_boundary(self):
        wire, _ = example("f16", count=5, compression=6)
        with fixture("f16") as cache:
            cache.create("retained")
            grow(cache, retained=[7, 2, 5, 3])
            for n in range(len(wire)):
                with self.assertRaises(InvalidArchive):
                    receive(io.BytesIO(wire[:n]), cache, "new", **DOMAIN)
                self.assertEqual(cache.pool.available, 7)
                self.assertEqual(cache.names, ("retained",))
            for pos in range(len(wire)):
                bad = bytearray(wire)
                bad[pos] ^= 0x20
                with self.assertRaises((InvalidArchive, ResourceLimit)):
                    receive(io.BytesIO(bad), cache, "new", **DOMAIN)
            with self.assertRaises(InvalidArchive):
                receive(io.BytesIO(wire), cache, "new", expected_digest="0"*64, **DOMAIN)
            with self.assertRaises(InvalidArchive):
                receive(io.BytesIO(wire + b"x"), cache, "new", **DOMAIN)
            self.assertEqual(cache.stats().restores, 0)
            cache.audit()
            assert_matches(cache, "retained", [7, 2, 5, 3])

    def test_metadata_admission(self):
        wire, _ = example()
        for mutate in (
            lambda m: m.update(extra=True),
            lambda m: m.update(identity=None),
            lambda m: m.update(vocab=5),
            lambda m: m.update(vocab=True),
            lambda m: m.update(geometry={}),
            lambda m: m["geometry"].update(layers=-1),
            lambda m: m["geometry"].update(heads=1.5),
            lambda m: m["geometry"].update(dtype="float"),
            lambda m: m.update(namespace=""),
            lambda m: m.update(identity="a\nb"),
        ):
            with self.assertRaises(InvalidArchive):
                Reader(io.BytesIO(mutate_metadata(wire, mutate)))
        huge = mutate_metadata(wire, lambda m: m["geometry"].update(value_width=65536, layers=4096))
        with self.assertRaises(ResourceLimit):
            Reader(io.BytesIO(huge))

    def test_frame_errors_after_valid_header(self):
        wire, receipt = example(count=3)
        _, _, page = parts(wire)
        head = wire[:-len(page)-32]
        length = receipt.manifest.geometry.page_bytes
        bad_padding = bytearray(page)
        bad_padding[9+3*2*3*4] = 77
        not_finite = page[:9] + struct.pack("<f", float("nan")) + page[13:]
        for mutated in (struct.pack("<I", 3)+page[4:], page[:4]+b"\x07"+page[5:],
                        page[:5]+b"\xff"*4+page[9:], bad_padding, not_finite):
            with self.assertRaises(InvalidArchive):
                Reader(io.BytesIO(seal(head+mutated))).verify()
        compressed = zlib.compress(bytes(length))
        for data in (compressed[:-2], compressed+compressed, zlib.compress(bytes(length-1)),
                     zlib.compress(bytes(length*30)), bytes(4)):
            packet = head + struct.pack("<IBI", 0, 1, len(data)) + data
            with self.assertRaises(InvalidArchive):
                Reader(io.BytesIO(seal(packet))).verify()

    def test_budget_failures_and_limits_at_exact_size(self):
        wire, receipt = example(count=10)
        m = receipt.manifest
        limits = TransferLimits(m.count, m.pages, m.geometry.page_bytes, m.resident, len(wire))
        self.assertEqual(Reader(ShortIO(wire), limits=limits).verify(), receipt)
        with fixture() as cache:
            cache.create("x", namespace="α")
            grow(cache, x=m.token_ids)
            for attr in ("max_tokens", "max_pages", "page_bytes", "wire_bytes", "cache_bytes"):
                with self.subTest(limit=attr):
                    tight = replace(limits, **{attr: getattr(limits, attr)-1})
                    with self.assertRaises(ResourceLimit):
                        receive(ShortIO(wire), cache, "new", limits=tight, **DOMAIN)
                    with self.assertRaises(ResourceLimit):
                        send(ShortIO(), cache, "x", identity="model-1", limits=tight)
                    self.assertNotIn("new", cache)
                    cache.audit()
        with fixture(count=2, prefix=0) as small, self.assertRaises(ResourceLimit):
            receive(io.BytesIO(wire), small, "bad", **DOMAIN)

    def test_io_errors_and_reentry(self):
        raw, _ = example()
        with fixture() as cache:
            cache.create("a")
            grow(cache, a=range(4))
            for value in (-1, 0, True, 99999, None):
                with patch.object(io.BytesIO(), "write", return_value=value) as bad:
                    with self.assertRaises(OSError):
                        send(bad, cache, "a", identity="M")
            with cache.snapshot_pages("a") as (_, ids, pages):
                self.assertEqual(ids, tuple(range(4)))
                with self.assertRaises(Conflict):
                    cache.truncate("a", 1)
            self.assertEqual(list(pages), [])
            reader = Reader(io.BytesIO(raw))
            store = reader._source.stream

            def broken(size):
                cache.audit()
                self.assertEqual(cache.stats().reserved_pages, 3)
                with self.assertRaises(Conflict):
                    cache.close()
                raise OSError("simulated interruption")

            with patch.object(store, "read", side_effect=broken), self.assertRaises(OSError):
                reader.restore(cache, "b", **DOMAIN)
            self.assertEqual(cache.pool.available, 7)
            with self.assertRaises(StateError):
                reader.verify()
            cache.audit()

    def test_stream_length_and_late_failure(self):
        wire, _ = example()
        cp = Reader(io.BytesIO(wire)).decode()
        with fixture() as cache:
            def failing():
                yield from cp.pages
                raise OSError("late trailer failure")

            for pages in (cp.pages[:-1], cp.pages + cp.pages, (None,), failing()):
                with self.assertRaises((InvalidRequest, OSError)):
                    cache.restore_pages("b", cp.namespace, cp.token_ids, pages)
                self.assertNotIn("b", cache)
                self.assertEqual(cache.pool.available, 8)
                cache.audit()

    def test_private_atomic_file(self):
        with TemporaryDirectory() as folder, fixture() as cache:
            dest = Path(folder) / "state.kv"
            cache.create("a", namespace="α")
            grow(cache, a=[1, 2])
            first = save(dest, cache, "a", identity="model-1", durable=True)
            self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o600)
            with open_archive(dest) as pinned:
                grow(cache, a=[9] * 12)
                with self.assertRaises(FileExistsError):
                    save(dest, cache, "a", identity="model-1")
                with self.assertRaises(ResourceLimit):
                    save(dest, cache, "a", identity="M", replace=True, limits=TransferLimits(wire_bytes=512))
                self.assertEqual(load(dest, cache, "first", **DOMAIN), first)
                second = save(dest, cache, "a", identity="model-1", replace=True, compression=1)
                self.assertEqual(pinned.verify(), first)
                self.assertNotEqual(second.digest, first.digest)
            # Original four-page sequence plus one restored old page
            # leave only three pages free in this eight-page arena.
            with self.assertRaises(ResourceLimit):
                load(dest, cache, "second", **DOMAIN)
            self.assertNotIn("second", cache)
            cache.release("first")
            self.assertEqual(load(dest, cache, "second", expected_digest=second.digest, **DOMAIN), second)
            self.assertEqual(sorted(os.listdir(folder)), [dest.name])
            self.assertEqual(cache.ids("second"), cache.ids("a"))
            with self.assertRaises(ResourceLimit):
                with open_archive(dest, limits=TransferLimits(wire_bytes=32)):
                    self.fail("should not read the header")
            link = dest.with_suffix(".link")
            link.symlink_to(dest)
            with self.assertRaises(OSError):
                load(link, cache, "bad", **DOMAIN)
            with self.assertRaises(InvalidRequest):
                save(link, cache, "a", identity="model-1", replace=True)
            pipe = dest.with_suffix(".fifo")
            os.mkfifo(pipe)
            with self.assertRaises(InvalidArchive):
                load(pipe, cache, "bad", **DOMAIN)


class DecoderTransferTests(unittest.TestCase):
    def test_resume_real_prefix_without_replaying_prompt(self):
        for family in ("llama", "deepseek_v2"):
            for dtype in ("f32", "f16", "bf16", "i8"):
                config = ModelConfig.from_dict(base(family))
                data = arrays(config)
                options = ModelOptions(page_size=3, cache_dtype=dtype, latent_cache=family == "deepseek_v2")
                prompt = (1, 5, 3, 4, 18, 16, 0, 3, 2, 5, 6)
                with self.subTest(family=family, dtype=dtype), \
                        Decoder.from_arrays(config, data, options=options) as first, \
                        Decoder.from_arrays(config, data, options=options) as second:
                    expected = first.logits(prompt, chunk=7)[7:]
                    wire = io.BytesIO()
                    with Cache(first.geometry, 3, vocab=config.vocab, context=32) as cache:
                        cache.create("x", namespace="α")
                        with cache.begin({"x": prompt[:7]}) as transaction:
                            work = Work("x", prompt[:7], prefill=True, predict=False)
                            first.forward(Batch(transaction, (work,)))
                        send(wire, cache, "x", identity="model-1", compression=3)
                    with Cache(second.geometry, 4, vocab=config.vocab, context=32) as cache:
                        wire.seek(0)
                        receive(wire, cache, "y", prompt=prompt, **DOMAIN)
                        with cache.begin({"y": prompt[7:]}) as transaction:
                            work = Work("y", prompt[7:], prefill=True, predict=True)
                            actual = second.forward(Batch(transaction, (work,)), all_rows=True)
                    np.testing.assert_array_equal(actual, expected)
                    self.assertEqual(second.processed, 4)


if __name__ == "__main__":
    unittest.main()
